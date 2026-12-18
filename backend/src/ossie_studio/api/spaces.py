from __future__ import annotations

import uuid
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import (
    CurrentUser,
    SpacesAdmin,
    SpacesCreate,
    SpacesDelete,
    SpacesRead,
)
from ossie_studio.audit.service import CREATED, DELETED, audited
from ossie_studio.authz.catalog import SPACE_PERSONAL_RIGHTS, SPACE_SCOPED
from ossie_studio.branch_watch.service import KnownCommits, badge_payload
from ossie_studio.branch_watch.store import (
    KIND_SPACE,
    BranchWatch,
    db_get_watch,
    db_list_watches,
)
from ossie_studio.connections import ownership
from ossie_studio.connections.service import db_get_connection, resolve_connection_token
from ossie_studio.connections.space_connections import db_count_space_connections
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import (
    ConnDep,
    GitProbe,
    get_crypto,
    get_current_user,
    get_git_probe,
    get_workdir_manager,
)
from ossie_studio.errors import ApiError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import GitSpace, SpaceBranch
from ossie_studio.profiles.service import is_admin, load_capabilities
from ossie_studio.slugs import free_slug, is_valid_slug, slugify
from ossie_studio.sources.download import SourceDownloader
from ossie_studio.spaces.branch_service import db_get_viewed_branch, db_list_branches
from ossie_studio.spaces.forms import (
    is_repo_under_connection,
    normalize_repo_url,
    validate_space,
)
from ossie_studio.spaces.git_probe import ProbeResult
from ossie_studio.spaces.railmap import RailMap
from ossie_studio.spaces.service import (
    SpaceNameTakenError,
    SpaceRepoTakenError,
    SpaceSlugTakenError,
    db_create_space,
    db_delete_space,
    db_get_space,
    db_space_on_same_repo,
    db_update_space_probe,
    list_visible_spaces,
)
from ossie_studio.spaces.user_rights import db_grant_creator_rights, db_personal_rights_by_space
from ossie_studio.spaces.workdir import WorkdirError, WorkdirManager

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
GitProbeDep = Annotated[GitProbe, Depends(get_git_probe)]
WorkdirDep = Annotated[WorkdirManager, Depends(get_workdir_manager)]
# Fenêtre maximale d'un appel au diagramme (bornée côté serveur de toute façon).
_RAILMAP_MAX = 5000


class SpaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    # Optionnel : l'écran le déduit du nom et le laisse corriger ; absent, le
    # serveur le déduit lui-même.
    slug: str = ""
    connection_id: str = ""
    repo_url: str = ""


def _payload(space: GitSpace) -> dict[str, object]:
    return {
        "id": str(space.id),
        "name": space.name,
        "slug": space.slug,
        "connection_id": str(space.connection_id),
        "repo_url": space.repo_url,
        "last_probe_status": space.last_probe_status,
        "last_probe_at": space.last_probe_at.isoformat() if space.last_probe_at else None,
    }


def _audit_detail(space: GitSpace) -> dict[str, object]:
    # Ticket 19a24032 : l'adresse repasse par `normalize_repo_url` — un espace enregistré
    # avant ce nettoyage peut garder un identifiant dans la sienne, et le journal ne doit
    # jamais en recopier un.
    return {
        "slug": space.slug,
        "repo_url": normalize_repo_url(space.repo_url),
        "connection_id": str(space.connection_id),
    }


def _probe_detail(result: ProbeResult) -> dict[str, object]:
    return {
        "ok": result.ok,
        "verify_branch": result.verify_branch,
        "verify_tag": result.verify_tag,
        "posed_main": result.posed_main,
        "has_sources": result.has_sources,
        "found_branches": result.found_branches,
        "found_tags": result.found_tags,
    }


async def _run_probe(
    conn: ConnDep,
    crypto: CryptoService,
    git_probe: GitProbe,
    connection_id: uuid.UUID,
    repo_url: str,
) -> ProbeResult:
    connection = await db_get_connection(conn, connection_id)
    if connection is None:
        raise ApiError("invalid_request", status_code=400, fields=["connection_required"])
    # Règle de sécurité (ticket d1a2c1c4) : contrôlé ici, avant de déchiffrer le jeton,
    # pour la création comme pour une nouvelle épreuve d'un espace déjà enregistré —
    # la sonde remettrait le jeton à l'hôte de `repo_url`. Champ dédié, avec l'adresse de
    # la connexion pour le message (décision de Gael du 11/12/2026, ticket e096c6c5) :
    # `repo_url_invalid` disait « doit être une URL http(s) » d'une adresse en https.
    if not is_repo_under_connection(repo_url, connection.url):
        raise ApiError(
            "invalid_request",
            status_code=400,
            fields=["repo_url_outside_connection"],
            connection_url=connection.url,
        )
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    username = get_strategy(connection.forge).git_username()
    return await git_probe(repo_url, username=username, token=token)


@router.get("")
async def list_spaces(request: Request, conn: ConnDep, user: CurrentUser) -> dict[str, object]:
    # `spaces:read` du profil de base → tous les espaces ; sinon, seulement ceux
    # où une équipe de la personne est rattachée avec ce droit (droits par espace).
    spaces = await list_visible_spaces(conn, user)
    # Droits de la personne sur chaque espace (ticket 19a24032) : l'écran ne montre
    # « Supprimer » qu'à qui tient `spaces:delete` ; la liste ne garde déjà que les espaces
    # vus, la seconde condition de la suppression. Le serveur refait le contrôle.
    admin = await is_admin(conn, user)
    personal = {} if admin else await db_personal_rights_by_space(conn, user.id)
    # Badge « À mettre à jour » de la surveillance de la base (ticket ccb505f1) ; une base
    # réalignée sur la forge depuis la vérification n'est plus signalée.
    known: KnownCommits = request.app.state.branch_known
    watches: dict[uuid.UUID, BranchWatch] = {}
    for watch in await db_list_watches(conn, kind=KIND_SPACE):
        if watch.outdated and await known.refresh(conn, watch):
            watch = await db_get_watch(conn, watch.space_id, KIND_SPACE) or watch
        watches[watch.space_id] = watch
    return {
        "spaces": [
            {
                **_payload(s),
                "watch": badge_payload(watches.get(s.id)),
                "my_rights": sorted(SPACE_PERSONAL_RIGHTS if admin else personal.get(s.id, set())),
            }
            for s in spaces
        ]
    }


@router.get("/{space_id}/me")
async def my_space_capabilities(
    conn: ConnDep, user: CurrentUser, space_id: uuid.UUID
) -> dict[str, object]:
    """Capacités de la personne sur cet espace (profil de base + équipes
    rattachées) : l'écran de l'espace s'en sert pour montrer ses gestes."""
    if await db_get_space(conn, space_id) is None:
        raise ApiError("space_not_found", status_code=404)
    caps = await load_capabilities(conn, user, space_id)
    # Les droits tenus par personne (administrer, supprimer ; ticket 19a24032) aussi :
    # la fiche de l'espace en dépend pour montrer la section des administrateurs.
    return {"capabilities": sorted(caps & (SPACE_SCOPED | SPACE_PERSONAL_RIGHTS))}


@router.post("", status_code=201)
async def create_space(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesCreate,
    git_probe: GitProbeDep,
    body: SpaceCreate,
) -> dict[str, object]:
    errors = validate_space(body.name, body.connection_id, body.repo_url)
    slug = body.slug.strip()
    if slug and not is_valid_slug(slug):
        errors.append("space_slug_invalid")
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    # Nom puis slug déjà pris : refusés AVANT l'épreuve des droits (pas
    # d'écriture inutile sur la forge).
    if await conn.fetchval("SELECT 1 FROM git_spaces WHERE name = $1", body.name.strip()):
        raise ApiError("space_name_taken", status_code=409)
    if not slug:
        slug = await free_slug(conn, "git_spaces", slugify(body.name, fallback="espace"))
    elif await conn.fetchval("SELECT 1 FROM git_spaces WHERE slug = $1", slug):
        raise ApiError("space_slug_taken", status_code=409, slug=slug)
    connection_id = uuid.UUID(body.connection_id)
    # Seule une connexion que la personne voit se choisit (connexions par personne,
    # 08/12/2026) ; une autre répond comme une connexion absente.
    chosen = await db_get_connection(conn, connection_id)
    who = await ownership.viewer(conn, user)
    if chosen is None or not ownership.can_see(chosen.owner_id, chosen.shared, who):
        raise ApiError("invalid_request", status_code=400, fields=["connection_required"])
    repo_url = normalize_repo_url(body.repo_url)
    # Ticket 921333b4 : la sonde ci-dessous ÉCRIT sur la forge (branche et commit
    # d'essai) ; un dépôt déjà rattaché est refusé avant elle, par une simple lecture.
    # Le contrôle sous verrou de `db_create_space` (2636e3cf) reste : lui seul tient
    # contre deux créations simultanées.
    taken = await db_space_on_same_repo(conn, connection_id, repo_url)
    if taken is not None:
        raise ApiError("space_repo_taken", status_code=409, space=taken)

    result = await _run_probe(conn, crypto, git_probe, connection_id, repo_url)
    if not result.ok:
        # Rien n'est enregistré ; le refus nomme le droit et sa cause.
        raise ApiError(
            "space_probe_failed",
            status_code=400,
            right=result.failed_right,
            cause=result.cause,
            residuals=result.residuals,
            verify_branch=result.verify_branch,
            verify_tag=result.verify_tag,
        )
    try:
        # Décision de Gael, ticket 19a24032 : le créateur administre l'espace et peut le
        # supprimer dès la création ; l'espace, ces droits et la ligne d'audit s'écrivent
        # dans une même transaction (jamais d'espace sans administrateur, ni de trace sans
        # acte). La sonde, qui écrit sur la forge, reste avant et hors de la transaction.
        async with audited(conn, user, CREATED, "space") as entry:
            space = await db_create_space(
                conn,
                name=body.name.strip(),
                connection_id=connection_id,
                repo_url=repo_url,
                probe_status="valid",
                slug=slug,
            )
            await db_grant_creator_rights(conn, space.id, user.id)
            entry.target(space.id, space.name)
            entry.detail = _audit_detail(space)
    except SpaceSlugTakenError:
        raise ApiError("space_slug_taken", status_code=409, slug=slug) from None
    except SpaceNameTakenError:
        raise ApiError("space_name_taken", status_code=409) from None
    except SpaceRepoTakenError as exc:
        raise ApiError("space_repo_taken", status_code=409, space=exc.existing_name) from None
    return {**_payload(space), "probe": _probe_detail(result)}


@router.post("/{space_id}/probe")
async def reprobe_space(
    conn: ConnDep, crypto: CryptoDep, _: SpacesAdmin, git_probe: GitProbeDep, space_id: uuid.UUID
) -> dict[str, object]:
    """La relance écrit une branche et un tag de vérification sur la forge avec le jeton de
    l'espace : décision de Gael du 11/12/2026 (ticket ff8b024b), elle exige `spaces:read`
    et `spaces:admin` sur cet espace, et non plus `spaces:create`."""
    space = await db_get_space(conn, space_id)
    if space is None:
        raise ApiError("space_not_found", status_code=404)
    result = await _run_probe(conn, crypto, git_probe, space.connection_id, space.repo_url)
    await db_update_space_probe(conn, space_id, "valid" if result.ok else "error")
    detail = _probe_detail(result)
    if not result.ok:
        detail["failed_right"] = result.failed_right
        detail["cause"] = result.cause
        detail["residuals"] = result.residuals
    return detail


@router.delete("/{space_id}", status_code=204)
async def delete_space(
    request: Request, conn: ConnDep, user: SpacesDelete, space_id: uuid.UUID
) -> None:
    """Supprimer un espace ne touche pas au dépôt, mais emporte les brouillons de tout le
    monde : la garde exige `spaces:read` ET `spaces:delete` sur cet espace, et non plus
    `spaces:create` (décision de Gael, ticket 19a24032), et la suppression est inscrite au
    journal d'audit."""
    async with audited(conn, user, DELETED, "space", space_id) as entry:
        # Relu dans la transaction : un espace supprimé entre-temps rend 404 sans ligne.
        space = await db_get_space(conn, space_id)
        # Ses connexions et leurs secrets partent avec lui (migration 0141, ticket
        # bafcd5de) : le journal en garde le nombre.
        connections = await db_count_space_connections(conn, space_id)
        if space is None or not await db_delete_space(conn, space_id):
            raise ApiError("space_not_found", status_code=404)
        entry.target(space.id, space.name)
        entry.detail = {**_audit_detail(space), "connections": connections}
    # Une fois la suppression validée seulement (ticket d26bd25a) : ses copies locales
    # quittent les volumes (clones et vues, code descendu des sources). Un retrait qui
    # échoue est journalisé sans faire échouer la suppression ; aucun lien n'est suivi.
    workdirs: WorkdirManager = request.app.state.workdir_manager
    downloader: SourceDownloader = request.app.state.source_downloader
    for volume, left in (
        ("work", await workdirs.remove_space(space_id)),
        ("sources", await downloader.remove_space(space_id)),
    ):
        if left:
            log.warning("space_copies_left", space_id=str(space_id), volume=volume, paths=left[:10])


def _railmap_payload(rm: RailMap) -> dict[str, object]:
    return {
        "lines": [
            {
                "ref": ln.ref,
                "name": ln.name,
                "slug": ln.slug,
                "kind": ln.kind,
                "lane": ln.lane,
                "shape": ln.shape,
            }
            for ln in rm.lines
        ],
        "nodes": [
            {
                "sha": n.sha,
                "short": n.short,
                "lane": n.lane,
                "row": n.row,
                "kind": n.kind,
                "subject": n.subject,
                "author": n.author,
                "date": n.date,
                "is_switch": n.is_switch,
                "is_merge": n.is_merge,
                "number": n.number,
                "label": n.label,
                "version_author": n.version_author,
            }
            for n in rm.nodes
        ],
        "edges": [
            {
                "child": e.child,
                "parent": e.parent,
                "from_lane": e.from_lane,
                "to_lane": e.to_lane,
                "from_row": e.from_row,
                "to_row": e.to_row,
                "kind": e.kind,
            }
            for e in rm.edges
        ],
        "total": rm.total,
        "offset": rm.offset,
        "limit": rm.limit,
        "has_more": rm.has_more,
    }


async def _shown_branch(
    request: Request,
    conn: ConnDep,
    space_id: uuid.UUID,
    branch_rows: list[SpaceBranch],
    branch_id: uuid.UUID | None,
) -> str | None:
    """La référence git de la branche dont l'historique montre les commits non publiés.
    La branche passée par l'écran, celle qu'il montre (ticket 37b89b0f, Gael le
    11/12/2026), doit être une branche de l'espace ; sans elle, la branche regardée
    enregistrée, ou aucune."""
    if branch_id is not None:
        shown = next((b.git_ref for b in branch_rows if b.id == branch_id), None)
        if shown is None:
            raise ApiError("branch_not_found", status_code=404)
        return shown
    user = await get_current_user(request, conn)
    assert user is not None
    viewed_id = await db_get_viewed_branch(conn, user.id, space_id)
    return next((b.git_ref for b in branch_rows if b.id == viewed_id), None)


@router.get("/{space_id}/railmap")
async def get_railmap(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    limit: int = 200,
    offset: int = 0,
    branch_id: uuid.UUID | None = None,
) -> dict[str, object]:
    space, username, token = await space_credentials(conn, crypto, space_id)
    branch_rows = await db_list_branches(conn, space_id)
    branches = [(b.git_ref, b.slug, b.kind) for b in branch_rows]
    viewed_slug = await _shown_branch(request, conn, space_id, branch_rows, branch_id)
    window = max(1, min(limit, _RAILMAP_MAX))
    start = max(0, offset)
    try:
        rm = await workdir.railmap(
            space_id,
            space.repo_url,
            username,
            token,
            branches,
            viewed_slug,
            offset=start,
            limit=window,
        )
    except WorkdirError as exc:
        status = 503 if exc.code == "repo_access_lost" else 502
        raise ApiError(exc.code, status_code=status) from None
    payload = _railmap_payload(rm)
    # Au plafond, rien de plus ne sera dessiné (ticket df547680) : l'écran redemande tout
    # depuis le début avec une limite plus grande, ramenée au plafond ; `has_more` vrai y
    # faisait relire tout le dépôt pour le même dessin, sans fin. `total` dit toujours le
    # nombre réel de commits : l'écran peut savoir que l'historique est tronqué.
    if start + window >= _RAILMAP_MAX:
        payload["has_more"] = False
    return payload


@router.get("/{space_id}/commits/{sha}")
async def get_commit(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    sha: str,
    branch_id: uuid.UUID | None = None,
) -> dict[str, object]:
    """Le détail d'un commit du diagramme des versions (Gael, 08/12/2026)."""
    space, username, token = await space_credentials(conn, crypto, space_id)
    branch_rows = await db_list_branches(conn, space_id)
    viewed_slug = await _shown_branch(request, conn, space_id, branch_rows, branch_id)
    try:
        found = await workdir.commit_details(
            space_id, space.repo_url, username, token, viewed_slug, sha.lower()
        )
    except WorkdirError as exc:
        status = 503 if exc.code == "repo_access_lost" else 502
        raise ApiError(exc.code, status_code=status) from None
    if found is None:
        raise ApiError("commit_not_found", status_code=404, sha=sha)
    return {
        "sha": found.sha,
        "short": found.sha[:8],
        "parents": list(found.parents),
        "author": found.author,
        "date": found.date,
        "committer": found.committer,
        "committed": found.committed,
        "subject": found.subject,
        "body": found.body,
        "files": [
            {"status": f.status, "path": f.path, "additions": f.additions, "deletions": f.deletions}
            for f in found.files
        ],
        "files_total": found.files_total,
    }
