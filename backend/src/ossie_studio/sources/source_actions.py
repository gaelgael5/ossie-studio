"""Service des sources, commun à l'écran et à l'agent (ticket docflow 1920df67).

Décidé par Gael le 22 novembre 2026 (« 1 maintenant. créé un ticket pour après pour
l'option 2 »), lancé le 28 novembre : la logique des sources sort des routes de
`api/sources.py` pour que l'écran **et** les primitives MCP appellent les mêmes
fonctions — une validation n'existe qu'à un endroit.

Ce service ne connaît ni FastAPI ni MCP. Ses refus sont des `SourceError` (code,
statut, détails), que chaque appelant traduit : l'écran en `ApiError` (gestionnaire
d'erreurs de l'application), l'agent en refus nommé. Les exceptions des couches du
dessous (`SourceExistsError`, `SourceNotFoundError`, `WorkdirError`) passent telles
quelles : chaque appelant les traduit comme avant.

Le dépôt de contrats n'est plus une affaire de source : il se fait dans l'espace
Contrats (ticket e3ea0336).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import structlog

from ossie_studio.api.branches import space_credentials
from ossie_studio.branch_watch.store import db_delete_source_watch, db_record_collect
from ossie_studio.connections.personal import db_owner_labels
from ossie_studio.connections.service import resolve_connection_token
from ossie_studio.crypto import CryptoService
from ossie_studio.databases.base import CATALOG_TIMEOUT, DbEngineError
from ossie_studio.databases.dbt_cloud import DbtAccess
from ossie_studio.databases.registry import get_engine
from ossie_studio.databases.salesforce import SESSION_REFUSED, TOKEN_REVOKED
from ossie_studio.databases.salesforce_service import open_session
from ossie_studio.databases.service import db_update_db_connection_status
from ossie_studio.db.text import is_storable
from ossie_studio.doc_index.queue import COLLECT, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.forges.base import ForgeError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import Connection, GitSpace, User
from ossie_studio.parsers.params_service import db_get_plugin_params
from ossie_studio.parsers.profiles import ProfileError, db_get_profile, resolve_source_parsers
from ossie_studio.parsers.registry import conflicting_glob, unknown_code_parseur
from ossie_studio.secretstore.service import resolve_secret_value
from ossie_studio.sources.collect import (
    RAW_REMOVED,
    SOURCE_CHANGED,
    CollectionError,
    CollectReport,
    SourceCollector,
    SourceMeta,
)
from ossie_studio.sources.collected_settings import settings_differences
from ossie_studio.sources.connection_use import (
    NOT_IN_SPACE,
    Cited,
    check_may_modify,
    chosen_connection,
    connection_payload,
    database_for_source,
    forge_for_source,
)
from ossie_studio.sources.contract_naming import template_problem
from ossie_studio.sources.dbt_cloud_env import NOT_APPLIED
from ossie_studio.sources.download import SourceDownloader
from ossie_studio.sources.jobs import CollectJob, CollectJobs, JobKey
from ossie_studio.sources.manifest import (
    DB_TYPES,
    DBT_CLOUD_TYPE,
    GIT_TYPE,
    MANIFEST_VERSION,
    SALESFORCE_TYPE,
    SOURCE_TYPES,
    ManifestError,
    SourceManifest,
    dbt_environment_id,
    manifest_from_mapping,
)
from ossie_studio.sources.naming_presets import PresetFile, preset_users, read_preset_files
from ossie_studio.sources.org_links import db_relink_space
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR, is_valid_source_slug
from ossie_studio.sources.progress import CollectProgress
from ossie_studio.sources.raw_store import db_get_raw_collection
from ossie_studio.sources.salesforce_org import DEFAULT_RESERVE_PERCENT
from ossie_studio.sources.scan_service import db_delete_orphan_scan_files
from ossie_studio.sources.service import SourceEntry, list_sources, read_sources_tree
from ossie_studio.sources.source_error import SourceError
from ossie_studio.spaces.workdir import WorkdirManager

log = structlog.get_logger(__name__)


def str_list(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return [str(v) for v in value]
    return None


# --- Déclarer et modifier une source -------------------------------------------------------


def check_source_type(source_type: str) -> None:
    if source_type not in SOURCE_TYPES:
        raise SourceError("invalid_request", 400, fields=["type_unknown"])


async def resolve_connection(
    conn: asyncpg.Connection,
    user: User,
    space_id: uuid.UUID,
    source_type: str,
    connection: str,
    *,
    kept: str | None = None,
) -> tuple[dict[str, object], Cited]:
    """Vérifie que `user` peut faire citer cette connexion (désignée par son slug) à une
    source de l'espace `space_id` de ce type (tickets d6c0e8f2 et 7ed258bb,
    `connection_use.chosen_connection`), et rend de quoi l'afficher avec la connexion.
    `kept` : la connexion que la source citait déjà, en modification."""
    slug = connection.strip()
    if not slug:
        raise SourceError("invalid_request", 400, fields=["connection_required"])
    if not is_storable(slug):
        # Ticket aba7b174 : le même refus que la validation du manifeste, avant que le
        # slug ne serve de paramètre à la recherche de la connexion (la base le refuserait).
        raise SourceError("invalid_request", 400, fields=["connection_unstorable"])
    # Type Git : une forge ; type base ou org Salesforce : une connexion de base du même
    # moteur.
    found = await chosen_connection(conn, user, space_id, source_type, slug, kept=kept)
    owner = (await db_owner_labels(conn, {found.owner_id})) if found.owner_id else {}
    return connection_payload(found, owner.get(found.owner_id) if found.owner_id else None), found


async def build_manifest(
    conn: asyncpg.Connection,
    user: User,
    space_id: uuid.UUID,
    slug: str,
    label: str,
    source_type: str,
    connection: str,
    parameters: dict[str, Any],
    triage: list[dict[str, Any]] | None = None,
    contract_naming: dict[str, Any] | None = None,
    owner: str = "",
    contract_domain: str = "",
    *,
    kept: str | None = None,
) -> tuple[SourceManifest, dict[str, object], Cited]:
    if not is_valid_source_slug(slug):
        raise SourceError("invalid_request", 400, fields=["slug_invalid"])
    check_contract_naming(contract_naming)
    connection_info, found = await resolve_connection(
        conn, user, space_id, source_type, connection, kept=kept
    )
    try:
        manifest = manifest_from_mapping(
            {
                "version": MANIFEST_VERSION,
                "slug": slug,
                "label": label,
                "type": source_type,
                "connection": connection_info["slug"],
                "parameters": parameters,
                "triage": triage or [],
                **({"contract_naming": contract_naming} if contract_naming is not None else {}),
                **({"owner": owner} if owner else {}),
                **({"contract_domain": contract_domain} if contract_domain else {}),
            }
        )
    except ManifestError as exc:
        raise SourceError("invalid_request", 400, fields=exc.fields) from None
    return manifest, connection_info, found


def check_contract_naming(value: dict[str, Any] | None) -> None:
    """Refuse un gabarit de nommage dont une variable est inconnue ou mal écrite, en la
    nommant (ticket 02db8d37 : « refusée à l'enregistrement, message lisible »). La
    validation du manifeste refuse aussi, mais sans dire quel morceau est en cause. Le
    gabarit de clé (ticket 9b83d39f) est vérifié de même, sous le même motif : la personne
    voit le morceau fautif, qui suffit à retrouver le champ."""
    for field in ("template", "key_template"):
        template = value.get(field) if isinstance(value, dict) else None
        problem = template_problem(template) if isinstance(template, str) else None
        if problem is not None:
            raise SourceError("contract_naming_template_invalid", 400, variable=problem)


async def check_git_parsers(conn: asyncpg.Connection, manifest: SourceManifest) -> None:
    """Refuse un profil de parsing inconnu, un parseur inconnu (en le nommant) ou deux
    parseurs qui se disputent le même motif (en nommant le motif). Les parseurs d'un
    profil ont été vérifiés à son enregistrement."""
    profile = manifest.parameters.get("parsing_profile")
    if isinstance(profile, str) and profile:
        if await db_get_profile(conn, profile) is None:
            raise SourceError("parsing_profile_not_found", 400, slug=profile)
        return
    parsers = str_list(manifest.parameters.get("parsers")) or []
    unknown = unknown_code_parseur(parsers)
    if unknown is not None:
        raise SourceError("parseur_unknown", 400, id=unknown)
    conflict = conflicting_glob(parsers)
    if conflict is not None:
        raise SourceError("parseur_conflict", 400, pattern=conflict)


async def validate_git_branch(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http_client_factory: Callable[[], httpx.AsyncClient],
    connection: Connection,
    repository: str,
    branch: str,
) -> None:
    """Une source Git suit une **branche** du dépôt source : on refuse une branche
    inexistante (et donc un nom de tag ou de commit). `connection` : la forge de l'espace,
    déjà autorisée par `connection_use.chosen_connection`."""
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    strategy = get_strategy(connection.forge)
    async with http_client_factory() as client:
        try:
            branches = await strategy.list_branches(client, connection.url, token, repository)
        except ForgeError as exc:
            # Même raison toujours présente que la liste des branches (ticket 35a8631e).
            raise SourceError(exc.code, 400, reason=exc.reason) from None
    if branch not in branches:
        raise SourceError("invalid_request", 400, fields=["branch_not_found"])


async def prepare_manifest(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http_client_factory: Callable[[], httpx.AsyncClient],
    *,
    user: User,
    space_id: uuid.UUID,
    slug: str,
    label: str,
    source_type: str,
    connection: str,
    parameters: dict[str, Any],
    triage: list[dict[str, Any]] | None = None,
    contract_naming: dict[str, Any] | None = None,
    owner: str = "",
    contract_domain: str = "",
    kept: str | None = None,
) -> tuple[SourceManifest, dict[str, object] | None]:
    """Le manifeste d'une déclaration ou d'une modification par `user`, validé : type,
    slug, connexion, paramètres ; pour une source Git, ses parseurs et sa branche.

    La connexion est une connexion de l'espace `space_id`, ou l'une des connexions
    personnelles de `user` déclarées dans cet espace ; en modification, un administrateur
    garde aussi celle que la source citait (`kept`, ticket 7ed258bb). Toute autre est
    refusée (`source_connection_not_in_space`). L'appelant vérifie d'abord, en
    modification, que `user` peut modifier la source (`check_may_modify`), et pose ensuite
    l'empreinte (`record_access_print`)."""
    check_source_type(source_type)
    # Le propriétaire (ticket 83d5fc46) n'est contrôlé qu'à l'écriture, avec la
    # cartographie de la vue (`source_owner.check_source_owner`).
    manifest, connection_info, found = await build_manifest(
        conn, user, space_id, slug, label, source_type, connection, parameters, triage,
        contract_naming, owner.strip(), contract_domain.strip(), kept=kept,
    )  # fmt: skip
    if manifest.type == GIT_TYPE:
        await check_git_parsers(conn, manifest)
        # La forge autorisée ci-dessus sonde la branche avec son jeton.
        assert isinstance(found, Connection)
        await validate_git_branch(
            conn,
            crypto,
            http_client_factory,
            found,
            str(manifest.parameters["repository"]),
            str(manifest.parameters["branch"]),
        )
    return manifest, connection_info


async def check_declaration_matches_collected(
    conn: asyncpg.Connection,
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    manifest: SourceManifest,
) -> None:
    """Refuse de déclarer une source dont le nom a déjà été collecté dans l'espace avec
    d'autres réglages (décision de Gael, ticket e59f8a26) : le raw est commun à l'espace,
    une autre collecte l'écraserait pour toutes les branches. Appelée par l'écran et par
    l'agent avant `declare_source`, qui élague déjà ce raw selon les exclusions déclarées.
    Seule la déclaration est contrôlée : modifier la source qui a été collectée reste
    possible, sa collecte suivante inscrit ses nouveaux réglages."""
    collected = await db_get_raw_collection(conn, space.id, manifest.slug)
    differ = settings_differences(collected, manifest) if collected is not None else []
    if not differ:
        return
    # Déjà déclarée sur cette branche : le refus habituel garde sa priorité.
    entries = await list_sources(workdir, space, branch_slug, username, token)
    if any(e.slug == manifest.slug for e in entries):
        raise SourceError("source_slug_taken", 409, slug=manifest.slug)
    log.info(
        "source_declaration_refused",
        space_id=str(space.id),
        slug=manifest.slug,
        fields=differ,
    )
    raise SourceError(
        "source_collected_with_other_settings", 409, slug=manifest.slug, fields=", ".join(differ)
    )


# --- Lectures (ticket 29e685a2) ----------------------------------------------------------
# « Il faut que le validateur appelle la même méthode » : l'écran des sources et le
# type de document `source` de l'agent lisent par ces fonctions. La
# lecture par l'index des documents (agent) applique la même règle d'entrée
# (`sources.service.entry_of`).


def read_entries(root: Path) -> list[SourceEntry]:
    """Les sources d'une vue : chaque répertoire `sources/<slug>/`, avec son manifeste
    ou le motif de son refus."""
    return read_sources_tree(root)


def entry_payload(
    entry: SourceEntry, connection: dict[str, object] | None, problem: str | None = None
) -> dict[str, object]:
    if entry.manifest is None:
        return {"slug": entry.slug, "ok": False, "error": entry.error}
    manifest = entry.manifest
    shown: dict[str, object] = connection or {"slug": manifest.connection, "kind": "missing"}
    return {
        "slug": manifest.slug,
        "ok": True,
        "label": manifest.label,
        "type": manifest.type,
        "connection": shown,
        # Ce qui empêche la source de servir (`connection_use.connection_problem`) ; None
        # sans problème, et pour une source qu'on vient d'enregistrer.
        "connection_problem": problem if connection is not None else NOT_IN_SPACE,
        "parameters": manifest.parameters,
        # Nombre de règles de tri : la liste des sources les montre, comme les
        # répertoires exclus (elles se règlent dans la configuration de la source).
        "triage_count": len(manifest.triage),
        # Règle de nommage des contrats (ticket 02db8d37), ou référence d'un préréglage
        # `{preset: <slug>}` (ticket 369cfbd2) ; None : pas de règle.
        "contract_naming": manifest.contract_naming,
        # Propriétaire (ticket 83d5fc46) : « type/CLÉ » d'un objet de la cartographie ; None :
        # aucun. Ce qui ne va plus avec lui est ajouté par la liste (`owner_problem`).
        "owner": manifest.owner or None,
        # Domaine des contrats exposés depuis la source (slug) ; None : aucun.
        "contract_domain": manifest.contract_domain or None,
    }


# --- Préréglages de nommage des contrats (ticket 369cfbd2), communs à l'écran et à l'agent


def naming_by_source(root: Path) -> list[tuple[str, dict[str, Any] | None]]:
    """(slug, section `contract_naming`) de chaque source lisible de la vue."""
    return [(e.slug, e.manifest.contract_naming) for e in read_sources_tree(root) if e.manifest]


def preset_payload(file: PresetFile, used_by: list[str]) -> dict[str, object]:
    preset = file.preset
    return {
        "slug": file.slug,
        "path": file.path,
        "label": preset.label if preset else file.slug,
        # `template` toujours rendu, vide compris : un préréglage à mots seuls (ticket
        # d24ccd99) n'en a pas dans son fichier, l'écran lit le champ sans le deviner.
        "template": "",
        **(preset.rule.to_mapping() if preset else {}),
        "errors": list(file.errors),
        # Les sources qui le référencent : « Modifier le préréglage » les annonce avant
        # d'écrire, la suppression est refusée tant qu'il y en a.
        "used_by": used_by,
    }


def naming_presets_listing(root: Path) -> list[dict[str, object]]:
    """Les préréglages de la vue, triés par slug, avec les sources qui les référencent.
    Un fichier illisible est listé avec ses motifs (`errors`), jamais tu."""
    naming = naming_by_source(root)
    return [preset_payload(f, preset_users(naming, f.slug)) for f in read_preset_files(root)]


async def existing_manifest(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_slug: str,
    slug: str,
) -> SourceManifest:
    space, username, token = await space_credentials(conn, crypto, space_id)
    entries = await list_sources(workdir, space, branch_slug, username, token)
    for entry in entries:
        if entry.slug == slug and entry.manifest is not None:
            return entry.manifest
    raise SourceError("source_not_found", 404, slug=slug)


async def check_source_modifiable(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_slug: str,
    slug: str,
) -> None:
    """Supprimer une source suit les droits de sa modification (ticket 7ed258bb) : refus
    403 si elle cite la connexion personnelle d'une autre personne et que `user`
    n'administre pas l'espace. Une source absente ou illisible n'est pas refusée ici : la
    suppression dit ce qu'il en est."""
    space, username, token = await space_credentials(conn, crypto, space_id)
    entries = await list_sources(workdir, space, branch_slug, username, token)
    entry = next((e for e in entries if e.slug == slug and e.manifest is not None), None)
    if entry is not None and entry.manifest is not None:
        await check_may_modify(conn, user, space_id, entry.manifest)


async def forget_source(
    conn: asyncpg.Connection,
    downloader: SourceDownloader,
    space_id: uuid.UUID,
    branch_slug: str,
    slug: str,
) -> None:
    """Une source a quitté la branche : le code descendu sur le volume des sources et
    sa surveillance (ticket ccb505f1, le flux suivait la copie descendue) partent avec
    elle. Jamais appelée à la suppression d'une source publiée, qui n'existe encore que
    dans un brouillon (ticket 822c2080) : la surveillance est partagée par la branche et
    attend la publication. Son raw, lui, a quitté la base dès la suppression dans le
    brouillon (`delete_source`, ticket 1e5b3664), avec l'index de travail de sa
    collecte (par espace, décision de Gael, ticket e59f8a26)."""
    await downloader.remove(space_id, slug)
    # L'index est par espace et part avec le raw (`db_delete_raw`, ticket e59f8a26) : seul
    # un index resté sans raw s'efface ici, jamais celui d'une recollecte d'une autre branche.
    await db_delete_orphan_scan_files(conn, space_id=space_id, source_slug=slug)
    await db_delete_source_watch(conn, space_id, slug)


def removed_source_slugs(paths_deleted: Iterable[str]) -> list[str]:
    """Les sources dont un ensemble d'objets supprimés retire le manifeste."""
    out: set[str] = set()
    for path in paths_deleted:
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == SOURCES_DIR and parts[2] == MANIFEST_FILENAME:
            if is_valid_source_slug(parts[1]):
                out.add(parts[1])
    return sorted(out)


async def after_source_deleted(
    conn: asyncpg.Connection,
    downloader: SourceDownloader,
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    slug: str,
) -> bool:
    """À appeler juste après la suppression d'une source dans le brouillon, à la place
    de `forget_source` (ticket 822c2080). Son raw a quitté la base avec la suppression
    (`delete_source`) ; son code descendu quitte le volume des sources tout de suite
    aussi, publiée ou non (ticket 1e5b3664, décision de Gael : annuler la suppression
    demande une recollecte, qui redescend le code) ; l'index de travail est parti avec
    le raw (ticket e59f8a26). Jamais publiée : personne d'autre ne voit sa surveillance,
    elle part aussi. Publiée : elle attend la publication (`forget_published_removals`).
    Rend True si tout le nettoyage a eu lieu.

    Une org retirée de l'espace ne doit plus être visée (ticket 590c6db9) : les liens du code
    des autres sources se recalculent aussitôt. Un échec n'empêche pas le reste du nettoyage ;
    la collecte suivante de la source Git les recalcule de toute façon."""
    try:
        await db_relink_space(conn, space.id, asyncio.to_thread)
    except Exception:
        log.exception("org_links_relink_failed", space_id=str(space.id), slug=slug)
    manager = workdir.manager
    head = await manager.published_head(space.id, branch_slug, space.repo_url, username, token)
    rel = f"{SOURCES_DIR}/{slug}/{MANIFEST_FILENAME}"
    if await manager.local_file_at(space.id, branch_slug, head, rel) is not None:
        await downloader.remove(space.id, slug)
        log.info("source_forget_deferred", space_id=str(space.id), slug=slug)
        return False
    await forget_source(conn, downloader, space.id, branch_slug, slug)
    return True


async def forget_published_removals(
    conn: asyncpg.Connection,
    downloader: SourceDownloader,
    manager: WorkdirManager,
    *,
    space_id: uuid.UUID,
    branch_slug: str,
    repo_url: str,
    username: str,
    token: str | None,
    deleted_paths: Iterable[str],
) -> list[str]:
    """Après une publication arrivée sur la branche (fusion immédiate ou plus tard) :
    les sources dont elle retire le manifeste, et que la tête publiée n'a plus,
    quittent le volume et la surveillance (ticket 822c2080). Vérifier la tête et non le seul
    brouillon : une autre publication a pu redéclarer la source entre-temps. Rejouable :
    un nettoyage déjà fait ne fait rien."""
    slugs = removed_source_slugs(deleted_paths)
    if not slugs:
        return []
    head = await manager.published_head(space_id, branch_slug, repo_url, username, token)
    gone: list[str] = []
    for slug in slugs:
        rel = f"{SOURCES_DIR}/{slug}/{MANIFEST_FILENAME}"
        if await manager.local_file_at(space_id, branch_slug, head, rel) is None:
            await forget_source(conn, downloader, space_id, branch_slug, slug)
            gone.append(slug)
    if gone:
        log.info("published_sources_forgotten", space_id=str(space_id), slugs=gone)
    return gone


# --- Collecter -----------------------------------------------------------------------------


def job_key(space_id: uuid.UUID, branch_id: uuid.UUID, user: User, slug: str) -> JobKey:
    """La clé d'une collecte : la même pour l'écran et l'agent, si bien qu'une collecte
    lancée par l'un se voit chez l'autre, et qu'une collecte en cours n'est pas
    relancée."""
    return (space_id, branch_id, user.id, slug)


def collect_error(code: str) -> SourceError:
    if code in (TOKEN_REVOKED, SESSION_REFUSED):
        # Salesforce n'accepte plus le jeton de la connexion, même redemandé : rien
        # n'a été écrit, il faut reconnecter la connexion (ticket 8ee7db0e).
        return SourceError("sf_reconnect_required", 409)
    if code.startswith("dbt_"):
        # Refus de dbt Cloud ou environnement illisible (ticket 8871061f) : rien n'est écrit.
        return SourceError(code, 409 if code == NOT_APPLIED else 502)
    if code.startswith("sf_"):
        # Refus de Salesforce, que l'écran sait dire (quota épuisé, API refusée…).
        return SourceError(code, 502)
    if code == "source_not_found":
        # Supprimée dans le brouillon pendant la collecte (ticket 8d1c07a3).
        return SourceError("source_not_found", 404)
    if code == RAW_REMOVED:
        # Décision de Gael (ticket 4e64ba7b) : raw retiré pendant la collecte, qui a
        # abandonné sans rien écrire. Refus nommé, et non `collect_failed` (502).
        return SourceError("collect_raw_removed", 409)
    if code == SOURCE_CHANGED:
        # Fichier du code descendu disparu pendant la lecture (ticket 96ac63ca) : la
        # collecte s'arrête sans rien écrire plutôt que d'inscrire un raw tronqué.
        return SourceError("collect_source_changed", 409)
    if code == CATALOG_TIMEOUT:
        # Requête de catalogue d'une base sans réponse dans le délai (ticket 098123c3) :
        # rien n'est écrit, le verrou de la source est rendu.
        return SourceError(CATALOG_TIMEOUT, 504)
    if code == "branch_behind":
        return SourceError("collect_branch_behind", 409)
    if code == "branch_not_found":
        return SourceError("branch_not_found", 404)
    return SourceError("collect_failed", 502, cause=code)


def report_payload(report: CollectReport) -> dict[str, object]:
    return {
        "source_commit": report.source_commit,
        # Toujours null depuis la bascule (ticket 1e5b3664) : la collecte n'écrit plus
        # dans le brouillon, il n'y a plus de commit local. Gardé pour la forme de la
        # réponse (écran, agent).
        "local_commit": None,
        "added": report.added,
        "modified": report.modified,
        "deleted": report.deleted,
        "unchanged": report.unchanged,
        "read": report.read,
        "retained": report.retained,
        "duration_ms": report.duration_ms,
        "errors": [
            {"source": e.source, "cause": e.cause, "detail": e.detail} for e in report.errors
        ],
        # Avertissements (ticket e98c93a1) : fichiers traités, import ou type non suivi.
        "notes": [{"source": n.source, "cause": n.cause, "detail": n.detail} for n in report.notes],
        # Org Salesforce (ticket 8ee7db0e) : appels d'API consommés, quota restant, et
        # si la collecte s'est arrêtée pour le ménager. Absent des autres sources.
        **({"api_usage": report.api_usage} if report.api_usage is not None else {}),
    }


def start_collect(
    state: Any,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    branch_ref: str,
    slug: str,
    force: bool,
) -> CollectJob:
    """Lance la collecte en tâche de fond, rattachée à la personne (ou rend celle qui
    tourne déjà). `state` : l'état de l'application (pool, copies de travail,
    collecteur, tâches)."""

    async def run(progress: CollectProgress) -> dict[str, object]:
        def workdir(conn: asyncpg.Connection | None) -> DraftWorkdir:
            return DraftWorkdir(
                state.workdir_manager,
                state.draft_views,
                state.pool,
                user.id,
                branch_id,
                conn=conn,
            )

        report = await collect(
            state.pool,
            crypto,
            user,
            workdir,
            state.source_collector,
            space_id,
            branch_id,
            branch_ref,
            slug,
            force,
            progress,
        )
        # Fin d'une modification en masse : une passe de validation est demandée pour
        # le brouillon de la personne (enabler 6b171b74).
        async with state.pool.acquire() as conn:
            await request_pass(conn, ViewKey(space_id, branch_id, user.id), COLLECT)
        return report

    jobs: CollectJobs = state.collect_jobs
    return jobs.start(job_key(space_id, branch_id, user, slug), run)


# La collecte une fois préparée : lancée avec la vue de la personne, elle rend son compte
# rendu (ou lève le refus traduit).
_Launch = Callable[[DraftWorkdir], Awaitable[CollectReport]]


async def collect(
    pool: asyncpg.Pool,
    crypto: CryptoService,
    user: User,
    workdir: Callable[[asyncpg.Connection | None], DraftWorkdir],
    collector: SourceCollector,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    branch_slug: str,
    slug: str,
    force: bool,
    progress: CollectProgress,
) -> dict[str, object]:
    """La collecte elle-même (tâche de fond). Aucune connexion du pool n'est tenue pendant
    l'attente du verrou de la source, la descente du code, la lecture du catalogue ou le
    travail des parseurs (ticket 098123c3) : une connexion pour préparer, puis le
    collecteur et la vue en empruntent une brève à chaque lecture ou écriture en base.
    Dix collectes qui attendent ne privent donc pas les écrans du pool. `workdir` : la vue
    de la personne, sur une connexion donnée (ou sur le pool, `None`)."""
    async with pool.acquire() as conn:
        launch = await _prepare_collect(
            conn,
            pool,
            crypto,
            user,
            workdir(conn),
            collector,
            space_id,
            branch_id,
            branch_slug,
            slug,
            force,
            progress,
        )
    report = await launch(workdir(None))
    # L'index de travail (fichiers vus, statut de traitement) est inscrit par la collecte
    # avec le raw, dans la même transaction (tickets e59f8a26 et 3abe7ca7).
    return report_payload(report)


async def _prepare_collect(
    conn: asyncpg.Connection,
    pool: asyncpg.Pool,
    crypto: CryptoService,
    user: User,
    workdir: DraftWorkdir,
    collector: SourceCollector,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    branch_slug: str,
    slug: str,
    force: bool,
    progress: CollectProgress,
) -> _Launch:
    """Lit, sur `conn`, ce que la collecte demande (manifeste, droits, connexion, secrets)
    et rend de quoi la lancer sans connexion tenue."""
    space, space_username, space_token = await space_credentials(conn, crypto, space_id)
    entries = await list_sources(workdir, space, branch_slug, space_username, space_token)
    entry = next((e for e in entries if e.slug == slug and e.manifest is not None), None)
    if entry is None or entry.manifest is None:
        raise SourceError("source_not_found", 404, slug=slug)
    manifest = entry.manifest
    # Tickets d6c0e8f2 et 7ed258bb : la connexion de la source est cherchée dans son
    # espace, avant toute lecture de son jeton ou de son mot de passe (`forge_for_source`,
    # `database_for_source` ci-dessous). Une connexion d'un autre espace n'est pas trouvée ;
    # une connexion personnelle de l'espace sert à qui collecte, si son propriétaire en a
    # encore le droit et si les paramètres ont leur empreinte sur la branche — que le
    # manifeste soit au brouillon ou publié.
    plugin_params = await db_get_plugin_params(conn)
    common: dict[str, Any] = {
        "branch_slug": branch_slug,
        "branch_label": branch_slug,
        "space": space,
        "space_username": space_username,
        "space_token": space_token,
        "source_slug": slug,
        "author_email": user.email,
        "force": force,
        "progress": progress,
        # Source supprimée pendant la collecte : rien écrit (ticket 8d1c07a3).
        "require_manifest": True,
        "source_meta": _source_meta(manifest),
        # Le collecteur emprunte une connexion brève au pool à chaque étape en base.
        "conn": None,
    }
    if manifest.type == GIT_TYPE:
        connection = await forge_for_source(conn, space_id, branch_id, manifest)
        strategy = get_strategy(connection.forge)
        # Le profil de parsing est relu à chaque collecte : la source le suit (Gael,
        # 08/12/2026). Profil supprimé depuis : refus nommé, rien n'est collecté.
        try:
            parsers = await resolve_source_parsers(conn, manifest.parameters)
        except ProfileError as exc:
            raise SourceError(exc.code, 400, **exc.detail) from None
        source_token = (await resolve_connection_token(conn, crypto, connection)).reveal()

        async def launch_git(view: DraftWorkdir) -> CollectReport:
            try:
                report = await collector.collect(
                    workdir=view,
                    source_clone_url=strategy.git_clone_url(
                        connection.url, str(manifest.parameters.get("repository", ""))
                    ),
                    source_branch=str(manifest.parameters.get("branch", "")),
                    source_username=strategy.git_username(),
                    source_token=source_token,
                    parsers=parsers,
                    directories=str_list(manifest.parameters.get("directories")),
                    exclusions=str_list(manifest.parameters.get("exclusions")),
                    plugin_params=plugin_params,
                    **common,
                )
            except CollectionError as exc:
                raise collect_error(exc.code) from None
            # Surveillance (ticket ccb505f1) : la copie collectée est à la tête de la
            # branche, le signalement « À mettre à jour » tombe ; la cible suit le
            # manifeste collecté.
            async with pool.acquire() as done:
                await db_record_collect(
                    done,
                    space_id=space_id,
                    source_slug=slug,
                    commit=report.source_commit,
                    connection_slug=manifest.connection,
                    repository=str(manifest.parameters.get("repository", "")),
                    branch=str(manifest.parameters.get("branch", "")),
                )
            return report

        return launch_git
    if manifest.type in DB_TYPES:
        db = await database_for_source(conn, space_id, branch_id, manifest)
        db_params = {k: str(v) for k, v in db.params.items()}
        database = str(manifest.parameters.get("database", "") or db_params.get("database", ""))
        db_params["database"] = database
        secret_value = (await resolve_secret_value(conn, crypto, db.secret_slug)).reveal()
        engine = db.engine

        async def launch_sql(view: DraftWorkdir) -> CollectReport:
            try:
                return await collector.collect_sql(
                    workdir=view,
                    engine=get_engine(engine),
                    dialect=engine,
                    db_params=db_params,
                    secret_value=secret_value,
                    schemas=str_list(manifest.parameters.get("schemas")),
                    exclusions=str_list(manifest.parameters.get("exclusions")),
                    **common,
                )
            except CollectionError as exc:
                raise collect_error(exc.code) from None

        return launch_sql
    if manifest.type == SALESFORCE_TYPE:
        sf = await database_for_source(conn, space_id, branch_id, manifest)
        try:
            # Un jeton remplacé pendant la lecture de l'org est rangé par le pool : la
            # session survit à `conn`.
            session = await open_session(conn, crypto, sf, store=pool)
        except DbEngineError as exc:
            await _salesforce_refused(conn, sf.id, exc.code)
            raise collect_error(exc.code) from None
        reserve = manifest.parameters.get("quota_reserve_percent")
        sf_id = sf.id

        async def launch_salesforce(view: DraftWorkdir) -> CollectReport:
            try:
                return await collector.collect_salesforce(
                    workdir=view,
                    session=session,
                    reserve_percent=DEFAULT_RESERVE_PERCENT if reserve is None else int(reserve),
                    record_type_values=manifest.parameters.get("record_type_values") is not False,
                    **common,
                )
            except (CollectionError, DbEngineError) as exc:
                async with pool.acquire() as refused:
                    await _salesforce_refused(refused, sf_id, exc.code)
                raise collect_error(exc.code) from None

        return launch_salesforce
    if manifest.type == DBT_CLOUD_TYPE:
        dbt = await database_for_source(conn, space_id, branch_id, manifest)
        token = (await resolve_secret_value(conn, crypto, dbt.secret_slug)).reveal()
        try:
            access = DbtAccess.from_params(dbt.params, token)
        except DbEngineError as exc:
            raise collect_error(exc.code) from None
        environment_id = dbt_environment_id(manifest.parameters.get("environment_id"))

        async def launch_dbt_cloud(view: DraftWorkdir) -> CollectReport:
            try:
                return await collector.collect_dbt_cloud(
                    workdir=view, access=access, environment_id=environment_id, **common
                )
            except CollectionError as exc:
                raise collect_error(exc.code) from None

        return launch_dbt_cloud
    raise SourceError("invalid_request", 400, fields=["collect_unsupported"])


async def _salesforce_refused(conn: asyncpg.Connection, db_id: uuid.UUID, code: str) -> None:
    """Jeton révoqué : la connexion le dit aussi, pour que « Forges et connexions »
    propose « Se reconnecter » ; aucune collecte n'échoue en silence."""
    if code == TOKEN_REVOKED:
        await db_update_db_connection_status(
            conn,
            db_id,
            status="error",
            identity=None,
            server_version=None,
            error_code=TOKEN_REVOKED,
        )


def _source_meta(manifest: SourceManifest) -> SourceMeta:
    return SourceMeta(
        label=manifest.label,
        type=manifest.type,
        connection=manifest.connection,
        parameters=dict(manifest.parameters),
    )
