"""API de la page « Curation » : assets retenus et rédaction de leurs descriptions.

Lecture seule ici : l'écriture des descriptions passe par la route existante de
l'enrichissement (`PUT …/sources/{slug}/curation/enrich`, mêmes droits, même
journal), pour ne pas dupliquer la règle (ticket docflow aeb2e429).
Accès : `curation:read`, comme l'enrichissement.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import CurationRead
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.governance.classification_resolve import classify, scheme_payload
from ossie_studio.governance.repo import Cert, Scheme, read_certs
from ossie_studio.governance.usage import certification_of
from ossie_studio.parsers.enum_members import enum_members_of
from ossie_studio.sources.asset_files import extend_name
from ossie_studio.sources.curation import is_schema_file
from ossie_studio.sources.curation_assets import (
    AssetSummary,
    RuleValues,
    asset_view,
    read_curation_view,
    rule_values,
    summarize,
)
from ossie_studio.sources.explorer import DEFAULT_MODE
from ossie_studio.sources.explorer_graph import ReferenceGraph
from ossie_studio.sources.explorer_service import ensure_index, reference_graph
from ossie_studio.sources.paths import ASSETS_DIR, is_valid_source_slug, source_rel_dir
from ossie_studio.sources.raw_reads import RawState, db_raw_texts
from ossie_studio.sources.referentiel_links import LinkTarget, read_targets
from ossie_studio.sources.referentiel_values import cited_paths, value_checks
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/curation-assets")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
WorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]

# Commits montrés dans l'onglet Historique d'un asset.
HISTORY_LIMIT = 20


def _workdir_error(exc: WorkdirError) -> ApiError:
    return ApiError(exc.code, status_code=404 if exc.code == "branch_not_found" else 502)


AssetMap = dict[tuple[str, str], dict[str, Any]]


async def _load(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> tuple[AssetMap, ReferenceGraph, list[Scheme], dict[str, LinkTarget]]:
    """Assets du brouillon de la personne, graphe de l'explorateur, schémas de
    classification et référentiels (même vue)."""
    assets, graph, schemes, targets, _more = await _load_with(
        conn, crypto, workdir, space_id, branch_id, None
    )
    return assets, graph, schemes, targets


async def _load_with(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    extra: Callable[[Path, AssetMap, dict[str, LinkTarget]], Any] | None,
) -> tuple[AssetMap, ReferenceGraph, list[Scheme], dict[str, LinkTarget], Any]:
    """`_load`, plus `extra(root, assets, référentiels)` lu dans la même vue (None
    sans `extra`)."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)

    def read(root: Path) -> tuple[AssetMap, list[Scheme], dict[str, LinkTarget], Any]:
        assets, schemes, targets = read_curation_view(root)
        return assets, schemes, targets, extra(root, assets, targets) if extra else None

    try:
        explorer = await ensure_index(conn, workdir, space, branch.git_ref, username, token)
        assets, schemes, targets, more = await workdir.read_branch(
            space.id, branch.git_ref, space.repo_url, username, token, read
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return assets, reference_graph(explorer, DEFAULT_MODE), schemes, targets, more


async def _read_view[T](
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    fn: Callable[[Path], T],
) -> T:
    """`fn` lu dans la vue de la personne sur la branche."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        return await workdir.read_branch(space.id, branch.git_ref, space.repo_url, username,
                                         token, fn)  # fmt: skip
    except WorkdirError as exc:
        raise _workdir_error(exc) from None


def _summary_payload(summary: AssetSummary) -> dict[str, object]:
    return asdict(summary)


@router.get("")
async def list_curation_assets(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    assets, graph, schemes, targets, certs = await _load_with(
        conn, crypto, workdir, space_id, branch_id, lambda root, _a, _t: read_certs(root)
    )
    labels = {s.slug: s.label for s in graph.sources}
    summaries = summarize(assets, graph, schemes, targets)
    sources = sorted({s.source for s in summaries})
    return {
        "sources": [{"slug": slug, "label": labels.get(slug) or slug} for slug in sources],
        "assets": [
            {**_summary_payload(s), **_certification(assets[(s.source, s.path)], certs)}
            for s in summaries
        ],
        # Schémas de classification, pour les badges et le filtre par niveau.
        "schemes": [scheme_payload(sc) for sc in schemes],
        # Niveaux de certification, pour le badge, le filtre et le choix (bee7bfb1).
        "certifications": [_cert_choice(c) for c in sorted(certs, key=lambda c: c.rank)],
    }


def _certification(asset: dict[str, Any], certs: list[Cert]) -> dict[str, object]:
    """Le niveau de certification de l'asset (ticket bee7bfb1), None sans niveau."""
    found = certification_of(asset, certs)
    return {"certification": asdict(found) if found else None}


def _cert_choice(cert: Cert) -> dict[str, object]:
    return {
        "id": cert.id,
        "name": cert.name,
        "rank": cert.rank,
        "icon": cert.icon,
        "tag": cert.tag,
        "restricted": cert.restricted,
        "description": cert.description,
    }


@router.get("/referentiels")
async def list_link_targets(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les référentiels de la branche auxquels lier une propriété (ticket
    8269c642) : chemin du fichier de schéma, clé, propriétés simples ; et
    `readonly` si la branche est la racine du dépôt (liens en lecture seule)."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        targets = await workdir.read_branch(
            space.id, branch.git_ref, space.repo_url, username, token, read_targets
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return {
        "referentiels": [t.payload() for t in targets.values()],
        # Jamais en lecture seule à cause de la racine (bug e7deb2b9) : les
        # liaisons vont dans le brouillon de la personne. Champ gardé pour l'écran.
        "readonly": False,
    }


def _check(source: str, path: str) -> None:
    if not is_valid_source_slug(source) or not is_schema_file(path):
        raise ApiError("asset_not_retained", status_code=404, path=path)


@router.get("/asset")
async def get_curation_asset(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source: str,
    path: str,
) -> dict[str, object]:
    _check(source, path)

    def checks(root: Path, assets: AssetMap, targets: dict[str, LinkTarget]) -> Any:
        # Valeurs déclarées dans raw comparées aux référentiels liés (ticket 4cbb5f50),
        # et niveaux de certification (ticket bee7bfb1). Une énumération citée vit dans
        # le raw de l'espace, en base (ticket 8e38a05e) : elle est lue d'abord, la
        # comparaison suit ; sans énumération citée, elle se fait ici.
        found = assets.get((source, path))
        cited = cited_paths(found, targets) if found is not None else set()
        values = value_checks(root, source, found, targets) if found and not cited else {}
        return values, cited, read_certs(root)

    assets, graph, schemes, targets, (found_checks, cited, certs) = await _load_with(
        conn, crypto, workdir, space_id, branch_id, checks
    )
    asset = assets.get((source, path))
    if asset is None:
        raise ApiError("asset_not_retained", status_code=404, path=path)
    if cited:
        raw = RawState(texts=await db_raw_texts(conn, space_id, {source: cited}))
        found_checks = await _read_view(
            conn, crypto, workdir, space_id, branch_id,
            lambda root: value_checks(root, source, asset, targets, raw=raw.text),
        )  # fmt: skip
    view = asset_view((source, path), asset, assets, graph, targets, found_checks)
    return {
        **_summary_payload(summarize({(source, path): asset}, graph, schemes, targets)[0]),
        "description": view.description,
        "source_description": view.source_description,
        "business_name": view.business_name,
        "properties": [asdict(p) for p in view.properties],
        # Membres d'une enum (ticket a972e813) : l'enum n'a pas de propriété, ses
        # valeurs sont ce que la Curation montre à la place.
        "enum_members": enum_members_of(asset),
        "governance": _classification_payload(asset, schemes, rule_values(graph, (source, path))),
        **_certification(asset, certs),
        "certifications": [_cert_choice(c) for c in sorted(certs, key=lambda c: c.rank)],
    }


def _classification_payload(
    asset: dict[str, Any], schemes: list[Scheme], rules: RuleValues | None = None
) -> dict[str, object]:
    """Onglet « Gouvernance » de l'asset (ticket 5e8680d7) : par schéma, la
    valeur effective de l'asset (déclarée ou dérivée, « +N », écart) et les
    valeurs effectives de chaque champ — déclarées, ou posées par une règle
    (`rules`, marquées « par règle » : ticket 568a0547)."""
    c = classify(asset, schemes, rules)
    props = asset.get("properties")
    names = [n for n, p in props.items() if isinstance(p, dict)] if isinstance(props, dict) else []
    return {
        "schemes": [scheme_payload(sc) for sc in schemes],
        "object": [
            {
                "scheme": v.scheme,
                "values": list(v.values),
                "declared": v.declared,
                "declared_value": list(v.declared_value),
                "extra": v.extra,
                "derived_from": list(v.derived_from),
                "gap": asdict(v.gap) if v.gap else None,
                "invalid": v.invalid,
            }
            for v in c.object
        ],
        "fields": [
            {
                "name": n,
                "values": {sc: list(vals) for sc, vals in c.fields.get(n, {}).items()},
                # Schéma → règle, pour les valeurs posées par règle (aucune
                # déclaration ne les remplace).
                "rules": {
                    sc: {"rule": rv.rule, "rule_name": rv.rule_name}
                    for sc, rv in c.by_rule.get(n, {}).items()
                },
            }
            for n in names
        ],
        "invalid": [asdict(i) for i in c.invalid],
    }


@router.get("/asset/history")
async def get_curation_asset_history(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source: str,
    path: str,
) -> dict[str, object]:
    """Commits publiés de la branche qui ont touché l'asset (un brouillon n'a
    pas d'histoire), du plus récent au plus ancien."""
    _check(source, path)
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    rel = str(Path(source_rel_dir(source)) / ASSETS_DIR / path)
    # Le travail humain est dans le `.extend.yaml` voisin (ticket 7a284e55) :
    # l'histoire de l'asset est celle des deux fichiers.
    rels = [rel, str(Path(source_rel_dir(source)) / ASSETS_DIR / extend_name(path))]
    try:
        commits = await workdir.file_history(
            space.id, branch.git_ref, space.repo_url, username, token, rels, HISTORY_LIMIT
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return {
        "commits": [
            {"sha": c.sha, "author": c.author, "date": c.date, "message": c.message}
            for c in commits
        ]
    }
