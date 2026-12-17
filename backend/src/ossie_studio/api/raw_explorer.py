"""Explorateur raw : lecture seule de la couche raw d'un espace et d'une branche.

Découpage de l'API (latitude du ticket) : un résumé des sources, l'arbre des
dossiers d'une source, le contenu d'un dossier, une recherche. Un dossier se
charge seul : l'écran ne reçoit jamais toute une source d'un coup. Tout est
servi depuis l'index des documents et le raw en base (tickets ae14a99b et e9016242,
`sources/explorer_service.py`), recalculé seulement quand les fichiers des sources ou
de la gouvernance de la vue, ou le raw de l'espace (une collecte), ont changé. Les
contenus (schéma, module, contrat, diagramme, document) se lisent en base : raw n'est
plus lu dans le dépôt de travail (epic « Raw hors du dépôt de travail »).

Accès : capacité `sources:read` — l'explorateur est un onglet de la page
« Sources » et ne fait que lire ce que cette page déclare et collecte ; une
capacité distincte n'apporterait rien tant qu'il ne modifie rien.

Deux écritures, toutes deux du travail humain rangé hors de raw sous
`sources/<source>/views/` (ticket 1e5b3664), dans le brouillon de la personne —
capacité `sources:collect` (celle qui produit raw) :
- l'ancre d'un lien de la vue « Application » (ticket a1fd0663), dans le `.view.yaml` du
  module de départ ;
- la mise en page du diagramme de classes d'un objet (ticket d3011223), dans son
  `.class.yaml` (`sources/class_layouts.py`).
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.classification_rules import ClassificationRuleBody
from ossie_studio.api.classification_rules import parse_body as parse_classification_body
from ossie_studio.api.common import SourcesCollect, SourcesRead
from ossie_studio.api.relation_profiles import RelationProfileBody
from ossie_studio.api.relation_profiles import parse_body as parse_profile_body
from ossie_studio.api.tag_rules import TagRuleBody
from ossie_studio.connections.service import db_get_connection_by_slug
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.diagram_text import position_of
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.forges.links import forge_file_url
from ossie_studio.governance.classification_rules import (
    CLASSIFICATION_REMOVALS_FILE,
    parse_classification_removals,
)
from ossie_studio.governance.tag_rules import parse_rule
from ossie_studio.parsers.application import key_of
from ossie_studio.parsers.base import STATUT_ERREUR
from ossie_studio.parsers.conventions import ConventionError, SchemaReadError, load_schema
from ossie_studio.parsers.diagrams import FORMAT_PLANTUML
from ossie_studio.parsers.markdown import DOCS_DIR
from ossie_studio.parsers.openapi import OpenApiError, load_document, schema_files_of
from ossie_studio.parsers.openapi_full import CONTRACTS_DIR, readable_contract
from ossie_studio.read_timing import measured_read
from ossie_studio.sources.class_diagram import class_diagram, resolver_schema
from ossie_studio.sources.class_layouts import (
    LayoutUnreadable,
    Position,
    class_layout_path,
    is_external_key,
    layout_keys_in,
    merged_layout,
    read_class_layout,
    store_class_layout,
)
from ossie_studio.sources.code_contracts import ORIGIN as CODE_ORIGIN
from ossie_studio.sources.curation import is_schema_file
from ossie_studio.sources.diagrams import diagram_includes, diagram_raw_path, search_diagrams
from ossie_studio.sources.draft_changes import asset_names, group_changes
from ossie_studio.sources.explorer import (
    DEFAULT_MODE,
    FAMILIES,
    GIT_SOURCE_TYPE,
    MODES,
    SEARCH_LIMIT,
    ExplorerContract,
    ExplorerDiagram,
    ExplorerDocument,
    ExplorerObject,
    ObjectTag,
    SearchCriteria,
    SearchFacets,
    SourceEntries,
    SourceIndex,
    folder_item_count,
    index_from_entries,
    match_counts,
    object_folder,
    search_contracts,
    search_objects,
    sort_objects,
    subtree_file_counts,
)
from ossie_studio.sources.explorer_application import application_view, module_detail, module_files
from ossie_studio.sources.explorer_classes import classified_fields, field_counts, rule_usage
from ossie_studio.sources.explorer_detail import document_detail, object_detail
from ossie_studio.sources.explorer_history import collection_changes
from ossie_studio.sources.explorer_relations import resolve_source
from ossie_studio.sources.explorer_service import (
    ExplorerIndex,
    ensure_index,
    raw_text,
    raw_texts,
    reference_graph,
)
from ossie_studio.sources.explorer_tags import apply_tag_rules, dependents_losing, index_removals
from ossie_studio.sources.manifest import ManifestError, parse_manifest
from ossie_studio.sources.module_views import module_view_path, store_module_link
from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.sources.raw_store import db_get_raw_collection, db_get_raw_object
from ossie_studio.sources.scan_service import ScanFile, db_list_scan_files
from ossie_studio.sources.schema_bundle import standalone_schema
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/raw-explorer")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
# Copie vue par la personne connectée (avec son brouillon) : ce qu'elle vient de
# collecter sans l'avoir publié se voit dans l'explorateur.
WorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]


def _object_payload(obj: ExplorerObject) -> dict[str, object]:
    return {
        "file": obj.file,
        "title": obj.title,
        "kind": obj.kind,
        "fields": obj.fields,
        "origin": obj.origin,
        "parser": obj.parser,
        "badges": list(obj.badges),
        "excluded_by": obj.excluded_by,
        "visibility": obj.visibility,
        "visibility_source": obj.visibility_source,
        "tags": [_tag_payload(t) for t in obj.tags],
        "namespace": obj.namespace,
    }


def _tag_payload(tag: ObjectTag) -> dict[str, str]:
    return {
        "tag": tag.tag,
        "rule": tag.rule,
        "rule_name": tag.rule_name,
        "reason": tag.reason,
        "value": tag.value,
        "via": tag.via,
        "via_title": tag.via_title,
    }


def _document_payload(doc: ExplorerDocument) -> dict[str, object]:
    return {"path": doc.path, "title": doc.title, "sections": doc.sections}


def _contract_payload(contract: ExplorerContract) -> dict[str, object]:
    code = contract.origin == CODE_ORIGIN
    return {
        "path": contract.path,
        "source": contract.source,
        "title": contract.title,
        "version": contract.version,
        # Contrat reconstruit (ticket 4896fcb6) : nombre inconnu sans relire le fichier
        # (voir `explorer.code_contracts`) ; None plutôt qu'un zéro qui mentirait.
        "operations": None if code else contract.operations,
        "format": contract.format,
        # « code » pour un contrat reconstruit depuis le code, et le fichier schéma de
        # son module ("" hors module) : l'écran le nomme (ticket 4896fcb6).
        "origin": contract.origin,
        "module": contract.module,
        # Un contrat par contrôleur (ticket 15b74980) : la tuile est titrée de la classe
        # et sous-titrée du module, l'en-tête dit « depuis le contrôleur X du module Y ».
        "module_title": contract.module_title,
        "scope": contract.scope,
    }


def _diagram_payload(diagram: ExplorerDiagram) -> dict[str, object]:
    """Un diagramme collecté (ticket ee2949c2) : sa copie sous `raw/diagrams/`, son
    fichier d'origine et son rang, son format, son genre, son titre, ses éléments
    nommés (et les participants d'une séquence), l'erreur qui le rend mal formé."""
    return diagram.to_json()


def _workdir_error(exc: WorkdirError) -> ApiError:
    return ApiError(exc.code, status_code=404 if exc.code == "branch_not_found" else 502)


def _check_mode(mode: str) -> str:
    if mode not in MODES:
        raise ApiError("raw_explorer_mode_invalid", status_code=400, mode=mode)
    return mode


async def _branch_ref(conn: ConnDep, space_id: uuid.UUID, branch_id: uuid.UUID) -> str:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    return branch.git_ref


def _collect_state(files: list[ScanFile]) -> dict[str, object] | None:
    """État de la dernière collecte, d'après son index de travail (scan_files)."""
    if not files:
        return None
    errors = [f for f in files if f.statut == STATUT_ERREUR]
    return {
        "date": max(f.scanned_at for f in files).isoformat(),
        "files": len(files),
        "errors": len(errors),
    }


async def _scan(conn: ConnDep, space_id: uuid.UUID, slug: str) -> list[ScanFile]:
    """L'index de travail de la collecte qui a produit le raw affiché, par espace comme le
    raw (décision de Gael, ticket e59f8a26) : le même vu de toute branche, et c'est aussi
    celui d'une source déclarée dans le brouillon d'un autre (ticket 490a4b3c)."""
    return await db_list_scan_files(conn, space_id=space_id, source_slug=slug)


async def _ensure_index(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    *,
    everything: bool = True,
) -> tuple[ExplorerIndex, str]:
    """Les sources de l'Explorateur, à jour de l'index des documents, et la référence
    git de la branche (service partagé avec la surface MCP). Par défaut avec les
    sources collectées que la vue ne déclare pas (ticket 490a4b3c) : les routes de
    lecture les montrent à qui a `sources:read`. Une route qui écrit passe
    `everything=False` : elle ne doit trouver que les sources de la vue."""
    branch_ref = await _branch_ref(conn, space_id, branch_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        explorer = await ensure_index(
            conn, workdir, space, branch_ref, username, token, everything=everything
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return explorer, branch_ref


async def _read_index(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    mode: str,
) -> tuple[SourceIndex, list[ScanFile], ExplorerIndex]:
    if not is_valid_source_slug(slug):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    if entries is None:
        raise ApiError("source_not_found", status_code=404, slug=slug)
    scan = await _scan(conn, space_id, slug)
    error_origins = {f.path for f in scan if f.statut == STATUT_ERREUR}
    return index_from_entries(entries, mode, error_origins), scan, explorer


@router.get("")
async def list_explorer_sources(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les sources de la branche, avec ce que la couche raw en contient et l'état
    de leur dernière collecte."""
    # Une seule lecture mesurée (ticket 558ea09f) : l'index, puis l'index de travail de
    # chaque source (`_scan`).
    async with measured_read("explorer_index", space_id=str(space_id)):
        explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
        scans = {s.slug: await _scan(conn, space_id, s.slug) for s in explorer.summaries()}
    out: list[dict[str, object]] = []
    for source in explorer.summaries():
        scan = scans[source.slug]
        out.append(
            {
                "slug": source.slug,
                "label": source.label,
                "type": source.type,
                "collected": source.collected,
                "objects": source.objects,
                "documents": source.documents,
                "last_collect": _collect_state(scan),
                # Source que seule la base connaît (ticket 490a4b3c) : l'écran la marque
                # « collectée par …, pas encore publiée » et n'y propose aucune écriture.
                # Sauf en attente de publication (ticket 15183a72) : déclarée dans le
                # brouillon d'un autre, elle se cure (« Source en attente »).
                "declared": source.declared,
                "collected_by": source.collected_by,
                "pending": source.pending,
            }
        )
    return {"sources": out}


@router.get("/changes")
async def list_draft_changes(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Vue « Modifications » (ticket docflow aad1d3c6) : mon brouillon rangé par
    source — objets raw, assets, autres fichiers — avec les titres et dossiers
    de l'explorateur, plus les assets orphelins de ma vue.

    Raw n'est plus une modification du brouillon (epic « Raw hors du dépôt de
    travail ») : le groupe des objets raw ne montre que ce que la collecte recopie
    encore dans le brouillon jusqu'à la bascule (ticket 1e5b3664), qui le videra ;
    ce qui a changé à la dernière collecte se voit dans l'Explorateur (badges,
    onglet « Changements »)."""
    explorer, branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    graph = reference_graph(explorer, DEFAULT_MODE)
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    objects = await db_list_object_states(conn, draft.id) if draft is not None else []
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        assets = await workdir.read_branch(
            space.id, branch_ref, space.repo_url, username, token, asset_names
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    labels = {s.slug: s.label for s in explorer.summaries()}
    sources, outside = group_changes(objects, graph, labels, assets)
    return {
        "count": len(objects),
        "mode": DEFAULT_MODE,
        "sources": [asdict(s) for s in sources],
        "other": [asdict(f) for f in outside],
    }


@router.get("/{slug}/tree")
async def get_explorer_tree(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    mode: str = DEFAULT_MODE,
    family: str = "",
) -> dict[str, object]:
    """Les dossiers d'une source pour un mode d'affichage (sans leur contenu).
    `family` : compteurs restreints à un type (filtre « Type » de l'écran)."""
    index, scan, _key = await _read_index(
        conn, crypto, workdir, space_id, branch_id, slug, _check_mode(mode)
    )
    counts = subtree_file_counts(index, family if family in FAMILIES else "")
    return {
        "slug": index.slug,
        "label": index.label,
        "type": index.type,
        "mode": index.mode,
        "collected": index.collected,
        "objects": len(index.objects),
        "documents": len(index.documents),
        # Objets module (cartographie applicative) : rangés dans l'arbre sous leur
        # dossier (badge MOD) ; sans eux, la vue « Application » est grisée.
        "modules": [
            {"file": o.file, "title": o.title, "folder": path}
            for path, folder in sorted(index.folders.items())
            for o in sorted(folder.objects, key=lambda o: o.title.casefold())
            if o.module is not None
        ],
        "last_collect": _collect_state(scan),
        "folders": [
            {"path": path, "items": folder_item_count(folder), "files": counts[path]}
            for path, folder in sorted(index.folders.items())
        ],
    }


@router.get("/{slug}/folder")
async def get_explorer_folder(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    mode: str = DEFAULT_MODE,
    path: str = "",
) -> dict[str, object]:
    """Contenu d'un dossier : sous-dossiers, objets et documents."""
    index, _scan_files, explorer = await _read_index(
        conn, crypto, workdir, space_id, branch_id, slug, _check_mode(mode)
    )
    folder = index.folders.get(path)
    if folder is None:
        raise ApiError("raw_explorer_folder_not_found", status_code=404, path=path)
    counts = subtree_file_counts(index)
    # Compteur « référencé par » des vignettes : pris dans l'index inverse (en
    # cache par état de l'index), jamais calculé vignette par vignette.
    graph = reference_graph(explorer, mode)
    return {
        "path": path,
        "folders": [
            {"path": sub, "items": folder_item_count(index.folders[sub]), "files": counts[sub]}
            for sub in sorted(folder.folders, key=str.casefold)
        ],
        "objects": [
            {**_object_payload(o), "referenced_by": graph.incoming_count((slug, o.file))}
            for o in sort_objects(folder.objects)
        ],
        "documents": [_document_payload(d) for d in sorted(folder.documents, key=lambda d: d.path)],
        "contracts": [_contract_payload(c) for c in folder.contracts],
        "diagrams": [_diagram_payload(d) for d in folder.diagrams],
    }


@router.get("/diagrams")
async def search_explorer_diagrams(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    q: str = "",
    kind: str = "",
    format: str = "",
    source: str = "",
) -> dict[str, object]:
    """Les diagrammes collectés des sources de la branche (ticket ee2949c2), raw en
    base : `q` dans le titre, un élément nommé ou le texte (sans casse ni accents),
    filtres `kind` (genre : `sequence`…), `format` (`plantuml`, `mermaid`) et `source`.
    Le texte intégral d'un diagramme se lit par `/{slug}/diagram`."""
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    found = await search_diagrams(
        conn, space_id, explorer.sources, text=q[:200], kind=kind, fmt=format, source=source
    )
    return {"diagrams": [d.payload() for d in found[:SEARCH_LIMIT]], "total": len(found)}


@router.get("/search")
async def search_explorer(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    q: str = "",
    mode: str = DEFAULT_MODE,
    source: Annotated[list[str] | None, Query()] = None,
    path: str = "",
    tag: str = "",
    visibility: Annotated[list[str] | None, Query()] = None,
    kind: str = "",
    badge: str = "",
    hide_excluded: bool = False,
    changed: bool = False,
    family: str = "",
) -> dict[str, object]:
    """Recherche combinée de l'explorateur (ticket docflow be0f301c) : texte,
    sources, tag, visibilité, type et état, en ET, évalués avant la limite.

    Portée : les sources demandées (aucune : toutes celles de la branche ; une
    inconnue est ignorée). `path` (un dossier et ses sous-dossiers) ne vaut que
    pour une source seule : un même chemin n'a pas de sens d'une source à
    l'autre. `facets` : les valeurs présentes dans la portée, pour les listes
    déroulantes, même dans un dossier sans objet direct. `tree_counts` : par
    source cherchée, objets correspondants par dossier (sous-dossiers compris,
    toute la source), pour l'arbre filtré ; vide sans critère."""
    mode = _check_mode(mode)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    indexed = [s.slug for s in explorer.summaries()]
    wanted = [s for s in dict.fromkeys(source or []) if s in indexed] if source else indexed
    scope_path = path if len(wanted) == 1 else ""
    criteria = SearchCriteria(
        text=q[:200],
        tag=tag,
        visibilities=frozenset(visibility or []),
        kind=kind,
        badge=badge,
        hide_excluded=hide_excluded,
        changed=changed,
        family=family if family in FAMILIES else "",
    )
    graph = reference_graph(explorer, mode)
    facets = SearchFacets()
    results: list[dict[str, object]] = []
    # Arbre filtré : objets correspondants par dossier de chaque source cherchée.
    tree_counts: dict[str, dict[str, int]] = {}
    contracts: list[dict[str, object]] = []
    truncated = False
    for slug in wanted:
        entries = explorer.source(slug)
        if entries is None:
            continue
        scan = await _scan(conn, space_id, slug)
        errors = {f.path for f in scan if f.statut == STATUT_ERREUR}
        index = index_from_entries(entries, mode, errors)
        if criteria.active():
            tree_counts[slug] = match_counts(index, criteria)
        remaining = SEARCH_LIMIT - len(results)
        found = search_objects(index, criteria, scope_path, facets, limit=remaining + 1)
        if len(found) > remaining:
            truncated = True
            found = found[:remaining]
        results.extend(
            {
                "source": slug,
                "folder": folder,
                **_object_payload(obj),
                "referenced_by": graph.incoming_count((slug, obj.file)),
            }
            for folder, obj in found
        )
        # Contrats complets trouvés par le texte (noms d'origine, titres) : peu nombreux,
        # hors de la limite des objets. `in_source` : la source qui les porte (`source`
        # est déjà le contrat d'origine).
        contracts.extend(
            {**_contract_payload(contract), "folder": folder, "in_source": slug}
            for folder, contract in search_contracts(index, criteria, scope_path)
        )
    return {
        "results": results,
        "contracts": contracts,
        "truncated": truncated,
        "tree_counts": tree_counts,
        "facets": {
            "tags": sorted(facets.tags),
            "visibilities": sorted(facets.visibilities),
            "kinds": sorted(facets.kinds),
            "badges": sorted(facets.badges),
        },
    }


@router.get("/{slug}/descendants")
async def get_explorer_descendants(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
) -> dict[str, object]:
    """Enfants de `file` pour « créer un asset avec ses enfants » : les objets
    référencés par ses propriétés, récursivement, avec leur état (déjà retenu ?)."""
    if not is_valid_source_slug(slug):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    graph = reference_graph(explorer, DEFAULT_MODE)
    return {"descendants": graph.descendants((slug, file))}


@router.get("/{slug}/incoming")
async def get_explorer_incoming(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
    mode: str = DEFAULT_MODE,
) -> dict[str, object]:
    """Objets qui référencent `file` (menu déroulant d'une vignette) : léger, lu
    dans l'index inverse, sans relire le schéma de l'objet."""
    if not is_valid_source_slug(slug):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    graph = reference_graph(explorer, _check_mode(mode))
    return {"incoming": graph.incoming((slug, file))}


# --- Aperçu de l'élément sélectionné -------------------------------------------

# Résolveur des références de l'espace, gardé par (index, signature, mode) : tant
# que l'index ne change pas, un clic ne relit pas toutes les sources.
# --- Règles de tags : décompte et aperçu, calculés sur l'index -----------------

# Exemples montrés par l'aperçu d'une règle (latitude du ticket « écran des règles »).
TAG_RULE_EXAMPLES = 8


def _rule_objects(
    sources: list[SourceEntries], rule_id: str
) -> tuple[int, int, list[dict[str, object]]]:
    """(objets tagués, dont hérités, exemples) d'une règle dans des sources taguées."""
    count = inherited = 0
    examples: list[dict[str, object]] = []
    for entries in sources:
        for obj in entries.objects:
            own = [t for t in obj.tags if t.rule == rule_id]
            if not own:
                continue
            count += 1
            is_inherited = all(t.via for t in own)
            inherited += is_inherited
            if len(examples) < TAG_RULE_EXAMPLES:
                examples.append(
                    {
                        "slug": entries.slug,
                        "file": obj.file,
                        "title": obj.title,
                        "folder": object_folder(DEFAULT_MODE, entries, obj),
                        "inherited": is_inherited,
                    }
                )
    return count, inherited, examples


@router.get("/tag-rules/usage")
async def tag_rules_usage(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Pour chaque règle de tags, les objets qu'elle tague actuellement."""
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    sources = list(explorer.sources)
    rule_ids = sorted({t.rule for e in sources for o in e.objects for t in o.tags})
    out: dict[str, object] = {}
    for rule_id in rule_ids:
        count, inherited, examples = _rule_objects(sources, rule_id)
        out[rule_id] = {"objects": count, "inherited": inherited, "examples": examples}
    return {"rules": out}


@router.post("/tag-rules/preview")
async def tag_rule_preview(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: TagRuleBody,
) -> dict[str, object]:
    """Ce qu'une règle taguerait, avant de l'enregistrer : elle est appliquée
    seule (et active) aux objets de l'index, sans rien écrire."""
    preview_id = "preview"
    rule, errors = parse_rule(preview_id, {**body.model_dump(), "enabled": True})
    if rule is None:
        raise ApiError("tag_rule_invalid", status_code=400, fields=errors)
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = list(explorer.sources)
    # Les retraits déjà faits valent aussi pour l'aperçu (ils sont dans l'index).
    tagged = apply_tag_rules(entries, [rule], index_removals(entries))
    count, inherited, examples = _rule_objects(tagged, preview_id)
    return {"objects": count, "inherited": inherited, "examples": examples}


@router.post("/relation-profiles/preview")
async def relation_profile_preview(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: RelationProfileBody,
    source: str = Query(...),
) -> dict[str, object]:
    """Relations qu'un profil trouverait sur une source, avant de l'enregistrer
    (ticket b5f333b4) : trouvées, et colonnes reconnues dont la cible manque."""
    profile = parse_profile_body("preview", body)
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = next((e for e in list(explorer.sources) if e.slug == source), None)
    if entries is None:
        raise ApiError("source_not_found", status_code=404, slug=source)
    hits, unresolved = resolve_source(entries, [profile])
    return {
        "relations": len(hits),
        "examples": [asdict(h) for h in hits[:50]],
        "unresolved": len(unresolved),
        "unresolved_examples": [asdict(u) for u in unresolved[:50]],
    }


@router.get("/classification-rules/usage")
async def classification_rules_usage(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Nombre de champs classés par chaque règle de classification (ticket cfc33d51)."""
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    return {"rules": field_counts(list(explorer.sources))}


@router.get("/classification-rules/{rule_id}/fields")
async def classification_rule_fields(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    rule_id: str,
) -> dict[str, object]:
    """Champs classés actuellement par une règle (après arbitrage entre règles)."""
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = list(explorer.sources)

    def folder(source: SourceEntries, obj: ExplorerObject) -> str:
        return object_folder(DEFAULT_MODE, source, obj)

    return {"objects": rule_usage(entries, rule_id, folder)}


@router.post("/classification-rules/preview")
async def classification_rule_preview(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ClassificationRuleBody,
) -> dict[str, object]:
    """Ce qu'une règle classerait, avant de l'enregistrer : appliquée seule (et
    active) aux objets de l'index, sans rien écrire ni regarder les autres règles."""
    rule = parse_classification_body("preview", body.model_copy(update={"enabled": True}))
    explorer, _ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    objects: list[dict[str, object]] = []
    total = 0
    for entries in list(explorer.sources):
        for obj in entries.objects:
            fields = classified_fields(rule, obj)
            if fields:
                total += len(fields)
                objects.append(
                    {
                        "source": entries.slug,
                        "file": obj.file,
                        "title": obj.title,
                        "origin": obj.origin,
                        "folder": object_folder(DEFAULT_MODE, entries, obj),
                        "fields": fields,
                    }
                )
    return {"fields": total, "objects": objects[:PREVIEW_EXAMPLES], "object_count": len(objects)}


# Nombre d'objets montrés dans l'aperçu d'une règle (le total est donné à part).
PREVIEW_EXAMPLES = 50


def _json_object(text: str) -> dict[str, object]:
    """Un schéma illisible s'affiche vide plutôt que de faire échouer l'aperçu."""
    try:
        data = load_schema(text)
    except SchemaReadError:
        return {}
    return data if isinstance(data, dict) else {}


async def _forge_link(
    conn: ConnDep, manifest_text: str | None, path: str, line: int | None
) -> str | None:
    """« Ouvrir dans la forge » : seulement pour une source Git dont la
    connexion est connue (absent pour une base ou un contrat déposé)."""
    if not manifest_text or not path:
        return None
    try:
        manifest = parse_manifest(manifest_text)
    except ManifestError:
        return None
    if manifest.type != GIT_SOURCE_TYPE:
        return None
    connection = await db_get_connection_by_slug(conn, manifest.connection)
    if connection is None:
        return None
    return forge_file_url(
        connection.forge,
        connection.url,
        str(manifest.parameters.get("repository") or ""),
        str(manifest.parameters.get("branch") or ""),
        path,
        line,
    )


@router.get("/{slug}/object")
async def get_explorer_object(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
    mode: str = DEFAULT_MODE,
) -> dict[str, object]:
    """Détail d'un objet : son schéma (lu en base, celui de la dernière collecte) et
    ses références résolues dans tout l'espace ; le manifeste et l'asset (travail
    humain) se lisent dans la vue, sans la matérialiser."""
    if not is_valid_source_slug(slug) or not is_schema_file(file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    _check_mode(mode)
    explorer, branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    obj = next((o for o in entries.objects if o.file == file), None) if entries else None
    if entries is None or obj is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    text = await raw_text(conn, space_id, slug, file)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        manifest_text = await workdir.read_file(
            space.id, branch_ref, space.repo_url, username, token, f"sources/{slug}/manifest.yaml"
        )
        asset_text = await workdir.read_file(
            space.id, branch_ref, space.repo_url, username, token, f"sources/{slug}/assets/{file}"
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    if text is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    schema = _json_object(text)
    asset = _json_object(asset_text) if asset_text is not None else None
    graph = reference_graph(explorer, mode)
    detail = object_detail(schema, text, obj, entries, graph.space, asset)
    detail["incoming"] = graph.incoming((slug, file))
    # Un tag hérité ouvre la classe dont il vient (son dossier dépend du mode).
    detail["tags"] = [
        {
            **_tag_payload(t),
            "via_target": graph.target((t.via.split("/", 1)[0], t.via.split("/", 1)[1]))
            if "/" in t.via
            else None,
        }
        for t in obj.tags
    ]
    # Retirer un tag le retire aussi des classes qui ne le tiennent que de cet
    # objet : l'écran l'annonce avant de confirmer.
    detail["tag_dependents"] = {
        t.tag: dependents_losing(graph.sources, f"{slug}/{file}", t.tag) for t in obj.tags
    }
    detail["removed_tags"] = [_tag_payload(t) for t in obj.removed_tags]
    # Classifications retirées des champs de l'objet (ticket 77ce0d79), pour
    # « Rétablir » : lues dans le dépôt, sans matérialiser la vue.
    try:
        removals_text = await workdir.read_file(
            space.id, branch_ref, space.repo_url, username, token, CLASSIFICATION_REMOVALS_FILE
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    detail["removed_classes"] = [
        asdict(r)
        for r in parse_classification_removals(removals_text)
        if r.object == f"{slug}/{file}"
    ]
    origin = detail["origin"]
    detail["forge_url"] = await _forge_link(conn, manifest_text, obj.origin, origin["line"])
    return detail


@router.get("/{slug}/application")
async def get_explorer_application(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Vue « Application » d'une source (cartographie applicative, 0fa620be) : ses
    modules (nature, cibles, dépendances dans les deux sens, compteurs) et ses
    contrats OpenAPI. Calculée sur l'index, sans relire la branche."""
    if not is_valid_source_slug(slug):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    if entries is None:
        raise ApiError("source_not_found", status_code=404, slug=slug)
    return application_view(entries)


class AnchorBody(BaseModel):
    """Une ancre choisie : le côté du bloc et la position le long de ce côté."""

    model_config = ConfigDict(extra="forbid")
    side: Literal["top", "right", "bottom", "left"]
    at: float = Field(ge=0, le=1)


class LinkAnchorsBody(BaseModel):
    """Les deux ancres d'un lien (`auto` = calculée par la vue)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    module: str  # fichier du module de départ
    target: str  # `$id` du module d'arrivée
    start: AnchorBody | Literal["auto"] = Field(alias="from")
    end: AnchorBody | Literal["auto"] = Field(alias="to")


def _anchor(value: AnchorBody | Literal["auto"]) -> object:
    return value if value == "auto" else value.model_dump()


@router.put("/{slug}/module/link")
async def put_module_link(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: SourcesCollect,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: LinkAnchorsBody,
) -> dict[str, object]:
    """Ancres d'un lien de la vue « Application » (ticket a1fd0663) : écrites dans
    le `.view.yaml` du module de départ, dans le brouillon de la personne ; seule
    l'entrée de ce lien change. `auto` aux deux bouts = ancre calculée : le lien perd
    son entrée, et le fichier part quand il ne garde plus aucune ancre choisie. Ce
    fichier est du travail humain, hors de raw (`sources/<source>/views/`, ticket
    1e5b3664) ; les liens eux-mêmes se calculent depuis le module."""
    if not is_valid_source_slug(slug) or not is_schema_file(body.module):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=body.module)
    # Écriture dans le brouillon : seulement sur une source que la vue déclare. Une
    # source que seule la base connaît (ticket 490a4b3c) est introuvable ici, comme avant.
    explorer, branch_ref = await _ensure_index(
        conn, crypto, workdir, space_id, branch_id, everything=False
    )
    entries = explorer.source(slug)
    module = next(
        (o for o in (entries.objects if entries else []) if o.file == body.module and o.module),
        None,
    )
    if module is None or module.module is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=body.module)
    if body.target not in {target for _project, target in module.module.dependencies if target}:
        raise ApiError("module_link_not_found", status_code=404, target=body.target)
    path = module_view_path(slug, key_of(body.module))
    link = {"from": _anchor(body.start), "to": _anchor(body.end)}

    def write(root: Path) -> None:
        store_module_link(root, path, body.target, link)

    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        await workdir.commit_to_branch(
            space.id,
            branch_ref,
            space.repo_url,
            username,
            token,
            user.email,
            user.email,
            f"vue Application : ancres du lien {module.title} → {body.target}",
            write,
        )
    except ConventionError:
        raise ApiError("view_unreadable", status_code=409, file=path) from None
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return {"module": body.module, "target": body.target, **link}


@router.get("/{slug}/module")
async def get_explorer_module(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
) -> dict[str, object]:
    """Aperçu d'un module : fichier de projet, nature, cibles, dépendances, points
    d'entrée (verbe, route, méthode, état au contrat) et méthodes publiques par
    classe, lus dans les `.extend.yaml` du module et de ses objets (en base)."""
    if not is_valid_source_slug(slug) or not is_schema_file(file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    if entries is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    names = module_files(entries, file)
    if not names:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    texts = await raw_texts(conn, space_id, slug, names)
    detail = module_detail(entries, file, texts.get)
    if detail is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    return detail


# Pas d'onglet « Historique » ni de route `object/history` (décision de Gael, ticket
# 26d6e7a4) : il lisait le schéma dans Git, où le raw ne s'écrit plus depuis qu'il vit en
# base. L'écart avec la collecte d'avant, que la base garde, est l'onglet « Changements ».


@router.get("/{slug}/object/changes")
async def get_explorer_object_changes(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
) -> dict[str, object]:
    """Onglet « Changements » d'un objet (ticket e9016242) : ce que la dernière collecte
    de la source a changé dans son schéma, par rapport à la collecte d'avant (seule
    version précédente gardée, raw en base). `state` : `new` (tout est ajout),
    `modified`, ou `unchanged` (aucun changement) ; `collected_at` : la date de la
    dernière collecte de la source."""
    if not is_valid_source_slug(slug) or not is_schema_file(file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    if entries is None or not any(o.file == file for o in entries.objects):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    versions = await db_get_raw_object(conn, space_id, slug, file)
    collection = await db_get_raw_collection(conn, space_id, slug)
    if versions is None or collection is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    return {
        "file": file,
        "state": versions.current.state,
        "collected_at": collection.collected_at.isoformat(),
        "changes": collection_changes(versions.previous, versions.current.content),
    }


@router.get("/{slug}/object/standalone")
async def get_explorer_object_standalone(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
) -> dict[str, str]:
    """« Copier le schéma » (ticket ef6b04ca) : le schéma de l'objet rendu autonome,
    les schémas raw qu'il référence recopiés sous `$defs` (`schema_bundle.py`).
    Route à part, appelée au clic : la fermeture transitive peut lire beaucoup de
    schémas, l'ouverture de chaque fiche n'en paie pas le prix. Même droit que le
    détail."""
    if not is_valid_source_slug(slug) or not is_schema_file(file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    if entries is None or not any(o.file == file for o in entries.objects):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    text = await raw_text(conn, space_id, slug, file)
    if text is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    # Mêmes règles de résolution que les liens de la fiche (source de l'objet d'abord,
    # `x-ref-source` suivi dans la source nommée seulement) ; le mode ne change que les
    # dossiers, sans effet ici : celui par défaut réutilise le graphe en cache.
    space = reference_graph(explorer, DEFAULT_MODE).space

    def locate(ref: str, source: str, named: str) -> tuple[str, str] | None:
        target = space.by_ref(ref, source, named)
        return (target.slug, target.file) if target is not None else None

    async def load(source: str, names: list[str]) -> dict[str, str]:
        return await raw_texts(conn, space_id, source, names)

    return {"file": file, "text": await standalone_schema(text, slug, file, locate, load)}


@router.get("/{slug}/document")
async def get_explorer_document(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    path: str,
    mode: str = DEFAULT_MODE,
) -> dict[str, object]:
    """Un document de `raw/docs/` : titre, sections, objets cités."""
    if not is_valid_source_slug(slug):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    _check_mode(mode)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    doc = next((d for d in entries.documents if d.path == path), None) if entries else None
    if doc is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    return document_detail(doc, reference_graph(explorer, mode).space)


@router.get("/{slug}/contract")
async def get_explorer_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    path: str,
) -> dict[str, object]:
    """Contrat complet (ticket e79d008f) : sa copie intégrale telle quelle (`yaml`,
    le texte quel que soit le format) et, pour OpenAPI, sa vue lisible (opérations,
    ce qu'on donne, ce qu'on reçoit), chaque objet relié à son schéma découpé quand
    il existe. GraphQL et WSDL (ticket 072448de), Avro (ticket a4aa2865) : le texte
    brut seulement."""
    if not is_valid_source_slug(slug) or ".." in path.split("/") or path.startswith("/"):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    contract = next((c for c in entries.contracts if c.path == path), None) if entries else None
    if entries is None or contract is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    # Un contrat reconstruit depuis le code (ticket 4896fcb6) est à la racine de raw, à
    # côté des fichiers de sa classe (ticket 15b74980), pas sous `contracts/` (décision
    # de a3be8bb0).
    code = contract.origin == CODE_ORIGIN
    text = await raw_text(conn, space_id, slug, path if code else f"{CONTRACTS_DIR}/{path}")
    if text is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    if contract.format != "openapi":
        return {**_contract_payload(contract), "yaml": text, "readable": None}
    try:
        doc = load_document(text.encode("utf-8"))
    except OpenApiError:
        doc = None
    readable = None
    if doc is not None:
        present = {o.file for o in entries.objects}
        # Les objets d'un contrat reconstruit sont des copies des schémas raw, sous un
        # nom de composant : aucun découpage à retrouver, pas de lien vers un fichier.
        found = {} if code else schema_files_of(contract.source, doc)
        files = {name: file for name, file in found.items() if file in present}
        readable = readable_contract(doc, files)
    payload = _contract_payload(contract)
    if code and readable is not None:
        payload["operations"] = len(readable["operations"])
    return {**payload, "yaml": text, "readable": readable}


@router.get("/{slug}/diagram")
async def get_explorer_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    path: str,
) -> dict[str, object]:
    """Un diagramme collecté (ticket ee2949c2) : ses faits et son texte intégral (la
    copie telle quelle). Le rendu se fait dans le navigateur (Mermaid, moteur PlantUML) :
    aucun serveur de rendu n'est appelé. Un diagramme PlantUML porte aussi ses fichiers
    inclus collectés (`includes`, chemin dans la source → texte) et ceux qui manquent
    (`missing_includes`), que le moteur du navigateur demande (ticket eb301079)."""
    if not is_valid_source_slug(slug):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    try:
        rel = diagram_raw_path(path)
    except ValueError:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path) from None
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    diagram = next((d for d in entries.diagrams if d.path == path), None) if entries else None
    if diagram is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    text = await raw_text(conn, space_id, slug, rel)
    if text is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    if diagram.format != FORMAT_PLANTUML:
        return {**_diagram_payload(diagram), "text": text}
    included = await diagram_includes(conn, space_id, slug, diagram.origin, text)
    return {
        **_diagram_payload(diagram),
        "text": text,
        "includes": [{"path": p, "text": t} for p, t in sorted(included.files.items())],
        "missing_includes": [p for p, _by in included.missing],
    }


@router.get("/{slug}/graph")
async def get_explorer_graph(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
    depth: int = 1,
    mode: str = DEFAULT_MODE,
) -> dict[str, object]:
    """Graphe des références d'un objet (sortantes à droite, entrantes à gauche,
    toutes sources de l'espace), jusqu'à la profondeur demandée (1 à 3)."""
    if not is_valid_source_slug(slug) or not is_schema_file(file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    _check_mode(mode)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    graph = (reference_graph(explorer, mode)).build((slug, file), depth)
    if graph is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    return graph


@router.get("/{slug}/class-diagram")
async def get_explorer_class_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
    depth: int = 1,
    mode: str = DEFAULT_MODE,
) -> dict[str, object]:
    """Diagramme de classes d'un objet et de son voisinage (ticket 3e4c5040) : le graphe
    des références de la vue graphe (mêmes objets, même profondeur, même plafond, mêmes
    droits), écrit en `classDiagram` Mermaid pour le composant `<urban-class>`, chaque
    classe collectée étant une boîte par référence (annexe `extend`) : ses propriétés
    viennent de `…/class-diagram/schema`, demandé par le composant. Généré à la demande
    depuis l'index. La mise en page rangée pour l'objet (ticket d3011223, fichier
    `sources/<source>/views/<clé>.class.yaml` de la vue que lit la personne) est rejouée
    dans l'annexe : une boîte connue reprend sa place, les autres sont placées par le
    composant. Un fichier illisible n'empêche pas l'affichage."""
    if not is_valid_source_slug(slug) or not is_schema_file(file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    _check_mode(mode)
    explorer, branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    graph = reference_graph(explorer, mode).build((slug, file), depth)
    if graph is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    path = class_layout_path(slug, file)
    space, username, token = await space_credentials(conn, crypto, space_id)

    def read(root: Path) -> dict[str, Position]:
        try:
            return read_class_layout(root, path)
        except (LayoutUnreadable, OSError):
            return {}

    try:
        positions = await workdir.read_branch(
            space.id, branch_ref, space.repo_url, username, token, read
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return class_diagram(graph).payload(positions)


class ClassLayoutBody(BaseModel):
    """La mise en page du diagramme centré sur l'objet `file` (ticket d3011223) : les
    positions des boîtes, par clé de boîte (`place` de chaque classe du diagramme). Les
    valeurs sont laissées libres ici, vérifiées par la route pour un refus au code
    stable."""

    model_config = ConfigDict(extra="forbid")
    file: str
    positions: dict[str, Any]


@router.put("/{slug}/class-diagram/layout")
async def put_explorer_class_layout(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: SourcesCollect,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: ClassLayoutBody,
) -> dict[str, object]:
    """Range la mise en page du diagramme de classes centré sur l'objet `body.file`
    (ticket d3011223, décision de Gael du 11 décembre 2026) : dans
    `sources/<source>/views/<clé>.class.yaml`, dans le brouillon de la personne, comme
    les ancres des vues de module. Chaque position envoyée remplace celle de sa boîte ;
    les autres restent (boîte hors de la profondeur affichée), sauf celles d'un objet
    disparu de raw. Une position qui n'est pas `{x, y}` en nombres est refusée
    (`diagram_position_invalid`) sans rien écrire ; une clé qui ne désigne aucun objet
    de l'espace ni aucun type externe est ignorée (`ignored`). Un fichier illisible n'est
    jamais écrasé (`raw_class_layout_unreadable`)."""
    if not is_valid_source_slug(slug) or not is_schema_file(body.file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=body.file)
    explorer, branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    # Écriture dans le brouillon : seulement sur une source que la vue déclare. Une source
    # que seule la base connaît (ticket 490a4b3c) est introuvable ici, comme pour les
    # ancres des vues de module.
    entries = explorer.source(slug)
    center = (
        next((o for o in entries.objects if o.file == body.file), None)
        if entries is not None and entries.declared
        else None
    )
    if center is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=body.file)
    sent: dict[str, Position] = {}
    for key, value in body.positions.items():
        position = position_of(value)
        if position is None:
            raise ApiError("diagram_position_invalid", status_code=400, detail=key)
        sent[key] = position
    # Les voisins peuvent venir d'autres sources, y compris d'une source que la vue ne
    # déclare pas : toutes les sources lues comptent.
    known = layout_keys_in(explorer.sources)

    def exists(key: str) -> bool:
        return key in known or is_external_key(key)

    kept = {key: value for key, value in sent.items() if exists(key)}
    ignored = sorted(key for key in sent if key not in kept)
    path = class_layout_path(slug, body.file)
    done: list[dict[str, Position]] = []

    def write(root: Path) -> None:
        merged = merged_layout(read_class_layout(root, path), kept, exists)
        store_class_layout(root, path, merged)
        done.append(merged)

    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        await workdir.commit_to_branch(
            space.id,
            branch_ref,
            space.repo_url,
            username,
            token,
            user.email,
            user.email,
            f"diagramme de classes raw : mise en page de {center.title}",
            write,
        )
    except LayoutUnreadable:
        raise ApiError("raw_class_layout_unreadable", status_code=409, file=path) from None
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    log.info("raw_class_layout_written", source=slug, file=body.file, boxes=len(done[0]))
    return {"positions": done[0], "ignored": ignored}


@router.get("/{slug}/class-diagram/schema")
async def get_explorer_class_schema(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    file: str,
) -> dict[str, object]:
    """Le contenu d'une classe du diagramme (ticket 3e4c5040) : le JSON Schema que le
    délégué `schemaResolver` du composant rend pour la boîte qui référence l'objet
    (`reference.cle` = `<source>/<fichier>`). Lu en base, celui de la dernière collecte ;
    un schéma illisible donne une boîte sans attribut."""
    if not is_valid_source_slug(slug) or not is_schema_file(file):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    obj = next((o for o in entries.objects if o.file == file), None) if entries else None
    text = await raw_text(conn, space_id, slug, file) if obj is not None else None
    if obj is None or text is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=file)
    try:
        schema = load_schema(text)
    except SchemaReadError:
        schema = None
    return resolver_schema(schema if isinstance(schema, dict) else None, obj.title)


@router.get("/{slug}/document/content")
async def get_explorer_document_content(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    path: str,
) -> dict[str, object]:
    """Texte Markdown d'un document de `raw/docs/` (rendu sûr côté écran) et ses
    ressources non copiées (signalées par l'index)."""
    if not is_valid_source_slug(slug) or ".." in path.split("/") or path.startswith("/"):
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    explorer, _branch_ref = await _ensure_index(conn, crypto, workdir, space_id, branch_id)
    entries = explorer.source(slug)
    doc = next((d for d in entries.documents if d.path == path), None) if entries else None
    if doc is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    text = await raw_text(conn, space_id, slug, f"{DOCS_DIR}/{path}")
    if text is None:
        raise ApiError("raw_explorer_object_not_found", status_code=404, file=path)
    return {"path": doc.path, "title": doc.title, "markdown": text}
