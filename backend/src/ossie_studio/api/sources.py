from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import SourcesCollect, SourcesDeclare, SourcesRead
from ossie_studio.api.domains import domain_api_error
from ossie_studio.authz.kind_rights import DATASET, UPDATE
from ossie_studio.branch_watch.service import badge_payload
from ossie_studio.branch_watch.store import KIND_SOURCE, db_list_watches
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.connections.service import (
    resolve_connection_token,
)
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import (
    ConnDep,
    get_crypto,
    get_draft_workdir,
    get_http_client_factory,
    get_source_collector,
    get_source_downloader,
)
from ossie_studio.domains.documents import DomainError
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.parsers.profiles import db_list_profiles, effective_parsers
from ossie_studio.profiles.kind_guard import require_kind
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.repo_files import DiskFiles
from ossie_studio.sources import source_actions as actions
from ossie_studio.sources.collect import CollectionError, SourceCollector
from ossie_studio.sources.connection_use import (
    administers,
    check_may_modify,
    connection_problem,
    connection_shown,
    db_space_connection_index,
    edit_locked,
    forge_for_source,
    record_access_print,
)
from ossie_studio.sources.contract_catalog import db_contract_catalog
from ossie_studio.sources.contract_naming import (
    NamingRule,
    duplicate_keys,
    preset_missing,
    propose,
    section_rule,
)
from ossie_studio.sources.curation_assets import source_classifications
from ossie_studio.sources.download import SourceDownloader
from ossie_studio.sources.explorer import DEFAULT_MODE
from ossie_studio.sources.explorer_service import ensure_index, reference_graph
from ossie_studio.sources.jobs import DONE, FAILED, RUNNING, CollectJobs
from ossie_studio.sources.manifest import (
    GIT_TYPE,
)
from ossie_studio.sources.naming_presets import presets_from
from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.sources.pending import db_pending_sources
from ossie_studio.sources.scan_service import (
    ScanFile,
    db_list_scan_files,
)
from ossie_studio.sources.service import (
    SourceAssetUnknownError,
    SourceEntry,
    SourceExistsError,
    SourceNotFoundError,
    declare_source,
    delete_source,
    list_orphan_assets,
    remove_orphan_assets,
    update_source,
)
from ossie_studio.sources.source_error import SourceError
from ossie_studio.sources.source_impacts import source_impacts
from ossie_studio.sources.source_owner import owner_problem
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/sources")


async def source_error_handler(_: Request, exc: Exception) -> JSONResponse:
    """Un refus du service des sources (`source_actions`, ticket 1920df67) rendu comme
    tout refus de l'écran : le code et ses détails, avec son statut HTTP."""
    assert isinstance(exc, SourceError)
    error = ApiError(exc.code, status_code=exc.status, **exc.args_dict)
    return JSONResponse({"error": error.code, "error_args": error.args_dict}, error.status_code)


CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
# Copie vue par la personne connectée : lectures avec son brouillon, écritures
# dans son brouillon (jamais de commit).
WorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]
DownloaderDep = Annotated[SourceDownloader, Depends(get_source_downloader)]
CollectorDep = Annotated[SourceCollector, Depends(get_source_collector)]
HttpFactoryDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]


class SourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = ""
    label: str = ""
    type: str = ""
    connection: str = ""  # identifiant de la connexion (forge ou base)
    parameters: dict[str, Any] = {}
    # Règle de nommage des contrats (ticket 02db8d37) : `template`, `remove_words`, et
    # `key_template` facultatif (ticket 9b83d39f).
    contract_naming: dict[str, Any] | None = None
    # Propriétaire (ticket 83d5fc46) : « type/CLÉ » d'un objet de la cartographie ; vide : aucun.
    owner: str = ""
    # Domaine par défaut des contrats exposés (slug d'un domaine de l'espace Contrats) ;
    # vide : aucun.
    contract_domain: str = ""


class SourceUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    connection: str = ""
    parameters: dict[str, Any] = {}
    # Absente : la règle en place est gardée (un appel qui ne la connaît pas ne l'efface
    # pas) ; un gabarit vide la retire.
    contract_naming: dict[str, Any] | None = None
    # Même règle pour le propriétaire (ticket 83d5fc46) : absent, gardé ; vide, retiré.
    owner: str | None = None
    # Même règle pour le domaine des contrats exposés : absent, gardé ; vide, retiré.
    contract_domain: str | None = None


class NamingPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le libellé en cours de saisie, pour `{source}`.
    label: str = ""
    contract_naming: dict[str, Any] = {}


def _workdir_http_error(exc: WorkdirError) -> ApiError:
    return ApiError(exc.code, status_code=404 if exc.code == "branch_not_found" else 502)


async def _branch_slug(conn: ConnDep, space_id: uuid.UUID, branch_id: uuid.UUID) -> str:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    return branch.git_ref


def _read_listing(
    root: Path, reads_cartographie: bool
) -> tuple[list[SourceEntry], dict[str, NamingRule], dict[str, str | None]]:
    """Les sources de la vue, les préréglages de nommage, et ce qui ne va plus avec le
    propriétaire de chaque source (ticket 83d5fc46). La cartographie n'est lue que si une
    source a un propriétaire."""
    entries = actions.read_entries(root)
    owned = [e for e in entries if e.manifest is not None and e.manifest.owner]
    problems: dict[str, str | None] = {}
    if reads_cartographie and owned:
        space = read_cartographie(root)
        problems = {e.slug: owner_problem(space, e.manifest.owner) for e in owned if e.manifest}
    # Sans le droit, rien n'est signalé : l'écran montre la seule référence.
    return entries, presets_from(DiskFiles(root)), problems


@router.get("")
async def list_branch_sources(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    slug = await _branch_slug(conn, space_id, branch_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    # Le propriétaire signalé (ticket 83d5fc46) dirait quels objets n'existent plus : seulement
    # pour qui lit la cartographie, comme le choix du propriétaire.
    reads_cartographie = "cartographie:read" in await load_capabilities(conn, user, space_id)
    try:
        # La même lecture que le type de document « source » de l'agent (29e685a2), et
        # les préréglages de nommage pour signaler une source dont le préréglage manque
        # (ticket 369cfbd2), dans la même lecture de la vue.
        entries, presets, owner_problems = await workdir.read_branch(
            space.id,
            slug,
            space.repo_url,
            username,
            token,
            lambda root: _read_listing(root, reads_cartographie),
        )
        # Niveau de classification de chaque source, dérivé de ses assets
        # (ticket 5e8680d7, critère 9), valeurs posées par règle comprises
        # (ticket 568a0547) : lues dans l'index de l'explorateur, à jour.
        explorer = await ensure_index(conn, workdir, space, slug, username, token)
        graph = reference_graph(explorer, DEFAULT_MODE)
        levels = await workdir.read_branch(
            space.id,
            slug,
            space.repo_url,
            username,
            token,
            lambda root: source_classifications(root, graph),
        )
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None
    # Badge « À mettre à jour » de la surveillance des branches (ticket ccb505f1).
    watches = {
        w.source_slug: w for w in await db_list_watches(conn, kind=KIND_SOURCE, space_id=space_id)
    }
    # Les parseurs en vigueur, profil de parsing résolu (Gael, 08/12/2026) : l'écran
    # n'a pas à connaître les profils pour savoir si un parseur tourne sur la source.
    profiles = {p.slug: p for p in await db_list_profiles(conn)}
    # Les connexions de l'espace et les empreintes de la branche, lues une fois pour toute
    # la liste (tickets 1744d1c0 et 7ed258bb) : même règle que l'agent pour dire quelle
    # source ne peut pas servir.
    connections = await db_space_connection_index(conn, space_id, branch_id)
    admin = await administers(conn, user, space_id)
    sources: list[dict[str, object]] = []
    for entry in entries:
        manifest = entry.manifest
        connection = (
            connection_shown(connections, manifest.type, manifest.connection)
            if manifest is not None
            else None
        )
        problem = (
            connection_problem(
                connections,
                manifest.type,
                manifest.connection,
                manifest.slug,
                manifest.parameters,
            )
            if manifest is not None
            else None
        )
        sources.append(
            {
                **actions.entry_payload(entry, connection, problem),
                # La source cite la connexion personnelle d'une autre personne : l'écran
                # l'ouvre en lecture seule (ticket 7ed258bb) ; le serveur refuse de même.
                "edit_locked": manifest is not None
                and edit_locked(connections, user.id, admin, manifest.type, manifest.connection),
                **(
                    {"parsers": effective_parsers(profiles, entry.manifest.parameters)}
                    if entry.manifest is not None and entry.manifest.type == "git"
                    else {}
                ),
                "classification": levels.get(entry.slug, []),
                "watch": badge_payload(watches.get(entry.slug)),
                "naming_preset_missing": entry.manifest is not None
                and preset_missing(entry.manifest.contract_naming, presets),
                # `unknown` ou `type_not_allowed` : le propriétaire en place est signalé.
                "owner_problem": owner_problems.get(entry.slug),
            }
        )
    return {"sources": sources}


@router.get("/orphan-assets")
async def list_branch_orphan_assets(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SourcesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les assets restés sous une source qui n'existe plus (ticket 014d0d80), dans la
    vue de l'utilisateur : un dossier par source, avec ses fichiers. Une source en
    attente de publication (déclarée dans le brouillon d'une autre personne, ticket
    15183a72) n'a pas disparu : ses assets ne sont pas orphelins."""
    slug = await _branch_slug(conn, space_id, branch_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        orphans = await list_orphan_assets(workdir, space, slug, username, token)
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None
    pending = await db_pending_sources(conn, space_id, branch_id, workdir.user_id)
    return {
        "sources": [
            {"source": o.source, "files": list(o.files)} for o in orphans if o.source not in pending
        ]
    }


@router.delete("/orphan-assets/{slug}", status_code=204)
async def delete_branch_orphan_assets(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> None:
    """Retire, dans le brouillon, le dossier d'une source supprimée qui ne garde que
    ses assets ; refus `source_not_found` si la source existe (dans la vue, ou en attente
    de publication : ticket 15183a72) ou n'a pas d'orphelins."""
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    if not is_valid_source_slug(slug) or slug in await db_pending_sources(
        conn, space_id, branch_id, workdir.user_id
    ):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        await remove_orphan_assets(
            workdir, space, branch_slug, username, token, user.email, user.email, slug
        )
    except SourceNotFoundError:
        raise ApiError("source_not_found", status_code=404, slug=slug) from None
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None


@router.post("", status_code=201)
async def declare_branch_source(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: WorkdirDep,
    http_client_factory: HttpFactoryDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: SourceBody,
) -> dict[str, object]:
    slug = await _branch_slug(conn, space_id, branch_id)
    manifest, connection = await actions.prepare_manifest(
        conn,
        crypto,
        http_client_factory,
        user=user,
        space_id=space_id,
        slug=body.slug.strip(),
        label=body.label,
        source_type=body.type,
        connection=body.connection,
        parameters=body.parameters,
        contract_naming=body.contract_naming,
        owner=body.owner,
        contract_domain=body.contract_domain,
    )
    reads_cartographie = "cartographie:read" in await load_capabilities(conn, user, space_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        # Même nom, autres réglages qu'une source déjà collectée dans l'espace : refusé,
        # le raw est commun (décision de Gael, ticket e59f8a26). Même règle pour l'agent.
        await actions.check_declaration_matches_collected(
            conn, workdir, space, slug, username, token, manifest
        )
        await declare_source(
            workdir, space, slug, username, token, user.email, user.email, manifest,
            reads_cartographie=reads_cartographie,
        )  # fmt: skip
    except SourceExistsError:
        raise ApiError("source_slug_taken", status_code=409, slug=manifest.slug) from None
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None
    # Enregistrée par Ossie, par une personne autorisée : l'empreinte de ce qu'elle lit.
    await record_access_print(conn, user, space_id, branch_id, manifest)
    return actions.entry_payload(SourceEntry(manifest.slug, manifest, None), connection)


@router.put("/{slug}")
async def update_branch_source(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: WorkdirDep,
    http_client_factory: HttpFactoryDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: SourceUpdateBody,
) -> dict[str, object]:
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    existing = await actions.existing_manifest(conn, crypto, workdir, space_id, branch_slug, slug)
    # La connexion personnelle d'une autre personne : seuls les administrateurs modifient.
    await check_may_modify(conn, user, space_id, existing)
    manifest, connection = await actions.prepare_manifest(
        conn,
        crypto,
        http_client_factory,
        user=user,
        kept=existing.connection,
        space_id=space_id,
        slug=slug,
        label=body.label,
        source_type=existing.type,
        connection=body.connection,
        parameters=body.parameters,
        # Les règles de tri se gèrent à part : une édition de source les préserve.
        triage=existing.triage,
        contract_naming=(
            existing.contract_naming if body.contract_naming is None else body.contract_naming
        ),
        owner=existing.owner if body.owner is None else body.owner,
        contract_domain=(
            existing.contract_domain if body.contract_domain is None else body.contract_domain
        ),
    )
    reads_cartographie = "cartographie:read" in await load_capabilities(conn, user, space_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        await update_source(
            workdir, space, branch_slug, username, token, user.email, user.email, manifest,
            reads_cartographie=reads_cartographie,
        )  # fmt: skip
    except SourceNotFoundError:
        raise ApiError("source_not_found", status_code=404, slug=slug) from None
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None
    await record_access_print(conn, user, space_id, branch_id, manifest)
    return actions.entry_payload(SourceEntry(manifest.slug, manifest, None), connection)


@router.post("/{slug}/contract-naming/preview")
async def preview_contract_naming(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SourcesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: NamingPreviewBody,
) -> dict[str, object]:
    """Aperçu de l'onglet « Nommage des contrats » (ticket 02db8d37) : nom et clé que la
    règle en cours de saisie donne aux contrats déjà collectés de la source, et les clés
    en double. Rien n'est écrit : lecture, au droit de lire les sources. Le calcul est
    celui de l'exposition (`contract_naming.propose`).

    La section peut référencer un préréglage (`{preset: <slug>}`, ticket 369cfbd2) :
    l'aperçu montre alors ce qu'il donne pour cette source (`section_rule`, comme
    l'exposition) ; un préréglage absent est signalé (`preset_missing`) et l'aperçu est
    celui de la proposition actuelle."""
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    actions.check_contract_naming(body.contract_naming)
    if not is_valid_source_slug(slug):
        # Déclaration en cours, slug pas encore valable : rien de collecté sous ce nom.
        return {"contracts": [], "duplicates": 0, "preset_missing": False}
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        presets = await workdir.read_branch(
            space.id,
            branch_slug,
            space.repo_url,
            username,
            token,
            lambda root: presets_from(DiskFiles(root)),
        )
        found = await db_contract_catalog(
            conn, workdir, space, branch_slug, username, token, only=slug
        )
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None
    rule = section_rule(body.contract_naming, presets)
    label = body.label.strip() or None
    proposals = [propose(rule, item.naming_input(label)) for item in found]
    twice = duplicate_keys(proposals)
    return {
        "contracts": [
            {
                "path": item.contract.path,
                "exposure_path": item.exposure_path,
                "title": item.name,
                "origin": "code" if item.code else "found",
                "name": proposal.name,
                "key": proposal.key,
                "by_rule": proposal.by_rule,
                "duplicate": proposal.key in twice,
            }
            for item, proposal in zip(found, proposals, strict=True)
        ],
        "duplicates": len(twice),
        "preset_missing": preset_missing(body.contract_naming, presets),
    }


@router.get("/{slug}/impacts")
async def source_deletion_impacts(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SourcesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Ce qui dépend d'une source, dans la vue de la personne, à montrer avant de la
    supprimer (ticket 298a55a5). Lecture seule ; sert l'écran et un agent."""
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    if not is_valid_source_slug(slug):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        impacts = await workdir.read_branch(
            space.id,
            branch_slug,
            space.repo_url,
            username,
            token,
            lambda root: source_impacts(root, slug),
        )
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None
    return impacts.payload()


class SourceDeleteBody(BaseModel):
    """Corps facultatif de la suppression (ticket f131a8a5) : les assets (relatifs à
    `assets/`) dont les datasets de domaine deviennent des datasets manuels."""

    model_config = ConfigDict(extra="forbid")

    convert_assets: list[str] = []


@router.delete("/{slug}", status_code=204)
async def delete_branch_source(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: WorkdirDep,
    downloader: DownloaderDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: SourceDeleteBody | None = None,
) -> None:
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    if not is_valid_source_slug(slug):
        raise ApiError("source_not_found", status_code=404, slug=slug)
    convert = frozenset(body.convert_assets) if body else frozenset()
    if convert:
        # Convertir modifie des domaines : même droit que toute écriture d'un dataset
        # (`api/domains.py`), contrôlé ici au serveur, avant d'écrire. Le droit de
        # déclarer des sources ne suffit pas ; l'écran masque les cases sans ce droit,
        # mais ce masquage n'est pas la protection.
        await require_kind(conn, user, space_id, DATASET, UPDATE)
    # Mêmes droits que la modification (ticket 7ed258bb).
    await actions.check_source_modifiable(conn, crypto, workdir, user, space_id, branch_slug, slug)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        await delete_source(
            workdir, space, branch_slug, username, token, user.email, user.email, slug, convert
        )
        # Raw retiré de la base, avec son index de travail (ticket e59f8a26), et code
        # descendu supprimé tout de suite (1e5b3664) ; publiée, sa surveillance reste
        # jusqu'à la publication (822c2080).
        await actions.after_source_deleted(
            conn, downloader, workdir, space, branch_slug, username, token, slug
        )
    except SourceNotFoundError:
        raise ApiError("source_not_found", status_code=404, slug=slug) from None
    except SourceAssetUnknownError as exc:
        raise ApiError("asset_not_retained", status_code=404, path=exc.path) from None
    except DomainError as exc:
        # Un domaine refusé à la conversion (fichier écrit à la main invalide…) :
        # rien n'est enregistré, la source n'est pas supprimée. Mêmes codes que l'écran
        # des domaines.
        raise domain_api_error(exc) from None
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None


COLLECT_WAIT_SECONDS = 20.0
# Attente de la fin d'une collecte arrêtée : le temps de tuer git et de rendre ce qu'elle
# tient. Au-delà (parseur dans un fil, qui ne s'interrompt pas), l'état en cours est rendu.
STOP_WAIT_SECONDS = 10.0


@router.post("/{slug}/collect")
async def collect_branch_source(
    request: Request,
    response: Response,
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesCollect,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    force: bool = False,
) -> dict[str, object]:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    job = actions.start_collect(
        request.app.state, crypto, user, space_id, branch_id, branch.git_ref, slug, force
    )
    assert job.task is not None
    # asyncio.wait n'annule pas la tâche si le client se déconnecte.
    await asyncio.wait({job.task}, timeout=COLLECT_WAIT_SECONDS)
    if job.state == DONE and job.report is not None:
        return job.report
    if job.state == FAILED and job.error is not None:
        raise ApiError(
            str(job.error["error"]),
            status_code=int(str(job.error["status"])),
            **dict(job.error["error_args"]),  # type: ignore[call-overload]
        )
    if job.state != RUNNING:
        # Arrêtée pendant l'attente (ticket 3abe7ca7) : l'état final, pas « en cours ».
        return job.payload()
    response.status_code = 202
    return job.payload()


@router.post("/{slug}/collect/stop")
async def stop_collect(
    request: Request,
    user: SourcesCollect,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Arrête la collecte de cette source par cette personne (décision de Gael, ticket
    3abe7ca7). Même droit que pour la lancer ; la clé d'une tâche porte la personne, on
    n'arrête que la sienne. Rend l'état une fois la tâche déroulée : « arrêtée », verrou de
    la source et connexion rendus, rien d'inscrit. Sans collecte en cours, rend l'état tel
    quel ; refus `collect_stop_too_late` si l'inscription a commencé."""
    jobs: CollectJobs = request.app.state.collect_jobs
    job = jobs.stop(actions.job_key(space_id, branch_id, user, slug))
    if job is None:
        return {"state": "idle"}
    if job.task is not None and job.state == RUNNING:
        # asyncio.wait n'annule rien et ne relance pas l'annulation de la tâche.
        await asyncio.wait({job.task}, timeout=STOP_WAIT_SECONDS)
    return job.payload()


@router.get("/{slug}/collect")
async def collect_status(
    request: Request,
    user: SourcesCollect,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """État de la dernière collecte de cette source par cette personne."""
    jobs: CollectJobs = request.app.state.collect_jobs
    job = jobs.get(actions.job_key(space_id, branch_id, user, slug))
    return job.payload() if job is not None else {"state": "idle"}


async def _repo_search(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, Any]:
    """Ce qu'il faut pour descendre le dépôt d'une source Git comme la collecte
    (« Rechercher les contrats », « Rechercher les diagrammes ») : refus si la source
    n'est pas Git ou sa connexion invalide."""
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    manifest = await actions.existing_manifest(conn, crypto, workdir, space_id, branch_slug, slug)
    if manifest.type != GIT_TYPE:
        raise ApiError("invalid_request", status_code=400, fields=["not_git_source"])
    space, _username, _token = await space_credentials(conn, crypto, space_id)
    # Ces recherches descendent le dépôt avec le jeton de la connexion, comme une collecte :
    # même garde (tickets d6c0e8f2 et 7ed258bb), avant de lire ce jeton — la forge est
    # cherchée dans l'espace de la source, et une connexion personnelle demande son
    # propriétaire et l'empreinte des paramètres.
    connection = await forge_for_source(conn, space_id, branch_id, manifest)
    strategy = get_strategy(connection.forge)
    source_token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    return {
        "space": space,
        "source_slug": slug,
        "source_clone_url": strategy.git_clone_url(
            connection.url, str(manifest.parameters.get("repository", ""))
        ),
        "source_branch": str(manifest.parameters.get("branch", "")),
        "source_username": strategy.git_username(),
        "source_token": source_token,
        "directories": actions.str_list(manifest.parameters.get("directories")),
        "exclusions": actions.str_list(manifest.parameters.get("exclusions")),
    }


@router.post("/{slug}/openapi-search")
async def search_branch_source_contracts(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesCollect,
    workdir: WorkdirDep,
    collector: CollectorDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """« Rechercher les contrats » d'une source Git (ticket 56be38c6) : les
    contrats OpenAPI que la collecte prendrait, sans rien écrire dans le
    brouillon. Le dépôt est descendu (ou mis à jour) sur le volume des sources,
    comme pour une collecte : d'où la capacité de collecter."""
    args = await _repo_search(conn, crypto, workdir, space_id, branch_id, slug)
    try:
        found = await collector.find_contracts(**args)
    except CollectionError as exc:
        raise actions.collect_error(exc.code) from None
    return {
        "contracts": [
            {
                "path": c.path,
                "status": c.status,
                "title": c.title,
                "version": c.version,
                "openapi": c.openapi,
                "error": c.error,
                "format": c.format,
            }
            for c in found
        ]
    }


@router.post("/{slug}/diagrams-search")
async def search_branch_source_diagrams(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesCollect,
    workdir: WorkdirDep,
    collector: CollectorDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """« Rechercher les diagrammes » d'une source Git (ticket ee2949c2) : les
    diagrammes PlantUML et Mermaid que la collecte prendrait, un par diagramme, sans
    rien écrire dans le brouillon (même principe que « Rechercher les contrats »)."""
    args = await _repo_search(conn, crypto, workdir, space_id, branch_id, slug)
    try:
        found = await collector.find_diagrams(**args)
    except CollectionError as exc:
        raise actions.collect_error(exc.code) from None
    return {
        "diagrams": [
            {
                "path": d.path,
                "block": d.block,
                "line": d.line,
                "format": d.format,
                "kind": d.kind,
                "title": d.title,
                "elements": d.elements,
                "status": d.status,
                "error": d.error,
                "detail": d.detail,
            }
            for d in found
        ]
    }


# Pas de route d'historique des collectes (décision de Gael, ticket 26d6e7a4) : elle lisait
# les commits de `sources/<slug>/` dans Git, où les collectes ne s'écrivent plus depuis que
# le raw vit en base, qui ne garde que la dernière (`raw_collections`).


def _scan_payload(scan: ScanFile) -> dict[str, object]:
    return {
        "path": scan.path,
        "crc": scan.crc,
        "cible": scan.cible,
        "statut": scan.statut,
        "message": scan.message,
        "scanned_at": scan.scanned_at.isoformat(),
    }


@router.get("/{slug}/scan")
async def list_source_scan(
    conn: ConnDep,
    _: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Index de travail de la dernière collecte : un fichier source par ligne,
    avec son empreinte, sa cible et son statut de traitement."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    # Celui de la collecte qui a produit le raw de l'espace, quelle que soit la branche
    # d'où elle a été lancée (`scan_files` par espace, décision de Gael, ticket e59f8a26).
    files = await db_list_scan_files(conn, space_id=space_id, source_slug=slug)
    return {"fichiers": [_scan_payload(f) for f in files]}
