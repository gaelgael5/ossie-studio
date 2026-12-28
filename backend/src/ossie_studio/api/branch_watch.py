"""Surveillance des branches distantes (ticket ccb505f1) : le bloc « Surveillance » d'une
source Git et d'un espace, « Vérifier maintenant », la mise à jour d'un espace sur sa
base, et l'indicateur global de l'en-tête.

Les droits : lire le bloc avec la lecture de la source (ou de l'espace) ; le régler et
vérifier à la demande avec le droit de modifier la source (`sources:declare`) ou les
branches de l'espace (`spaces:branch`). Sans ce droit, le bloc est en lecture seule et le
badge reste visible. Aucune route ne rend la valeur d'un jeton.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import (
    CurrentUser,
    SourcesDeclare,
    SourcesRead,
    SpacesBranch,
    SpacesRead,
)
from ossie_studio.branch_watch.scheduler import utcnow
from ossie_studio.branch_watch.service import (
    KnownCommits,
    TargetError,
    check_watches,
    next_check,
    space_target,
    validate_settings,
    visible_outdated,
    watch_payload,
)
from ossie_studio.branch_watch.store import (
    KIND_SOURCE,
    KIND_SPACE,
    BranchWatch,
    db_align_known,
    db_get_watch,
    db_save_settings,
)
from ossie_studio.connections.space_connections import (
    db_space_connection_by_slug,
    db_space_repo_connection,
)
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir, get_http_client_factory
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.models import Connection, User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources import source_actions as actions
from ossie_studio.sources.connection_use import space_forge
from ossie_studio.sources.manifest import GIT_TYPE, SourceManifest
from ossie_studio.spaces.branch_service import db_get_base, db_get_branch
from ossie_studio.spaces.service import db_get_space
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter()

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
WorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]
HttpFactoryDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]


def get_known_commits(request: Request) -> KnownCommits:
    known: KnownCommits = request.app.state.branch_known
    return known


KnownDep = Annotated[KnownCommits, Depends(get_known_commits)]

_SOURCE = "/api/spaces/{space_id}/branches/{branch_id}/sources/{slug}/watch"
_SPACE = "/api/spaces/{space_id}/watch"


class WatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    interval_minutes: int = 240
    # Pas de jeton de flux : c'est celui de la connexion d'espace lue (ticket fd8c350e).


async def _can(conn: ConnDep, user: User, space_id: uuid.UUID, capability: str) -> bool:
    return capability in await load_capabilities(conn, user, space_id)


# --- Source Git ---------------------------------------------------------------------------


async def _git_manifest(
    conn: ConnDep,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> SourceManifest:
    """Le manifeste de la source Git, dans la vue de la personne."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    try:
        manifest = await actions.existing_manifest(
            conn, crypto, workdir, space_id, branch.git_ref, slug
        )
        if manifest.type != GIT_TYPE:
            raise ApiError("invalid_request", status_code=400, fields=["not_git_source"])
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return manifest


async def _connection_of(
    conn: ConnDep, space_id: uuid.UUID, connection_slug: str
) -> Connection | None:
    """La connexion citée, si c'est une connexion de l'espace (affichage)."""
    return await db_space_connection_by_slug(conn, space_id, connection_slug)


@router.get(_SOURCE)
async def get_source_watch(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    manifest = await _git_manifest(conn, crypto, workdir, space_id, branch_id, slug)
    watch = await db_get_watch(conn, space_id, KIND_SOURCE, slug)
    return watch_payload(
        watch,
        connection=await _connection_of(conn, space_id, manifest.connection),
        can_edit=await _can(conn, user, space_id, "sources:declare"),
    )


@router.put(_SOURCE)
async def save_source_watch(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: WatchBody,
) -> dict[str, object]:
    manifest = await _git_manifest(conn, crypto, workdir, space_id, branch_id, slug)
    # Ticket d6c0e8f2 : le flux enregistré fait interroger la forge par le travailleur
    # avec la connexion du manifeste : une connexion d'espace de l'espace de la source,
    # sinon refus nommé. Une connexion personnelle n'est pas suivie (epic deaa6d1c).
    target = await space_forge(conn, space_id, manifest.connection)
    current = await db_get_watch(conn, space_id, KIND_SOURCE, slug)
    validate_settings(
        enabled=body.enabled, interval_minutes=body.interval_minutes, connection=target
    )
    watch = await db_save_settings(
        conn,
        space_id=space_id,
        kind=KIND_SOURCE,
        source_slug=slug,
        label=manifest.label,
        enabled=body.enabled,
        interval_minutes=body.interval_minutes,
        connection_slug=manifest.connection,
        repository=str(manifest.parameters.get("repository", "")),
        branch=str(manifest.parameters.get("branch", "")),
        next_check_at=next_check(
            enabled=body.enabled,
            interval_minutes=body.interval_minutes,
            last_checked_at=current.last_checked_at if current else None,
            now=utcnow(),
        ),
    )
    return watch_payload(watch, connection=target, can_edit=True)


async def _check_one(
    conn: ConnDep,
    crypto: CryptoService,
    http_factory: Callable[[], httpx.AsyncClient],
    known: KnownCommits,
    watch: BranchWatch | None,
) -> BranchWatch:
    if watch is None:
        raise ApiError("invalid_request", status_code=400, fields=["watch_not_configured"])
    await check_watches(conn, crypto, http_factory, known, [watch], utcnow())
    checked = await db_get_watch(conn, watch.space_id, watch.kind, watch.source_slug)
    assert checked is not None
    return checked


@router.post(f"{_SOURCE}/check")
async def check_source_watch(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    http_factory: HttpFactoryDep,
    known: KnownDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """« Vérifier maintenant » : la vérification d'un flux à la demande. Jamais de collecte."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    watch = await _check_one(
        conn, crypto, http_factory, known, await db_get_watch(conn, space_id, KIND_SOURCE, slug)
    )
    return watch_payload(
        watch, connection=await _connection_of(conn, space_id, watch.connection_slug), can_edit=True
    )


# --- Espace (sa branche de base) --------------------------------------------------------


async def _space_connection(conn: ConnDep, space_id: uuid.UUID) -> Connection | None:
    """La connexion de dépôt de l'espace (une connexion de l'espace, ticket fd8c350e)."""
    space = await db_get_space(conn, space_id)
    if space is None:
        raise ApiError("space_not_found", status_code=404)
    return await db_space_repo_connection(conn, space)


@router.get(_SPACE)
async def get_space_watch(
    conn: ConnDep, user: SpacesRead, known: KnownDep, space_id: uuid.UUID
) -> dict[str, object]:
    connection = await _space_connection(conn, space_id)
    watch = await db_get_watch(conn, space_id, KIND_SPACE)
    if watch is not None and await known.refresh(conn, watch):
        watch = await db_get_watch(conn, space_id, KIND_SPACE)
    return watch_payload(
        watch,
        connection=connection,
        can_edit=await _can(conn, user, space_id, "spaces:branch"),
    )


@router.put(_SPACE)
async def save_space_watch(
    conn: ConnDep, user: SpacesBranch, space_id: uuid.UUID, body: WatchBody
) -> dict[str, object]:
    space = await db_get_space(conn, space_id)
    if space is None:
        raise ApiError("space_not_found", status_code=404)
    try:
        connection, repository, branch = await space_target(conn, space_id)
    except TargetError:
        raise ApiError(
            "invalid_request", status_code=400, fields=["watch_no_base_branch"]
        ) from None
    current = await db_get_watch(conn, space_id, KIND_SPACE)
    validate_settings(
        enabled=body.enabled, interval_minutes=body.interval_minutes, connection=connection
    )
    watch = await db_save_settings(
        conn,
        space_id=space_id,
        kind=KIND_SPACE,
        source_slug="",
        label=space.name,
        enabled=body.enabled,
        interval_minutes=body.interval_minutes,
        # Relue sur l'espace à chaque vérification ; gardée ici pour l'affichage.
        connection_slug=connection.slug,
        repository=repository,
        branch=branch,
        next_check_at=next_check(
            enabled=body.enabled,
            interval_minutes=body.interval_minutes,
            last_checked_at=current.last_checked_at if current else None,
            now=utcnow(),
        ),
    )
    return watch_payload(watch, connection=connection, can_edit=True)


@router.post(f"{_SPACE}/check")
async def check_space_watch(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesBranch,
    http_factory: HttpFactoryDep,
    known: KnownDep,
    space_id: uuid.UUID,
) -> dict[str, object]:
    connection = await _space_connection(conn, space_id)
    watch = await _check_one(
        conn, crypto, http_factory, known, await db_get_watch(conn, space_id, KIND_SPACE)
    )
    return watch_payload(watch, connection=connection, can_edit=True)


@router.post(f"{_SPACE}/update")
async def update_space_from_base(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesBranch,
    space_id: uuid.UUID,
) -> dict[str, object]:
    """Mettre l'espace à jour sur sa base : la copie de la branche de base rejoint la
    forge, geste volontaire (la surveillance ne le fait jamais seule). Le signalement
    tombe."""
    connection = await _space_connection(conn, space_id)
    base = await db_get_base(conn, space_id)
    if base is None:
        raise ApiError("invalid_request", status_code=400, fields=["watch_no_base_branch"])
    space, username, token = await space_credentials(conn, crypto, space_id)
    manager = request.app.state.workdir_manager
    manager.forget_alignment(space_id, base.git_ref)
    try:
        async with manager.read_copy(space_id, base.git_ref, space.repo_url, username, token) as (
            _copy,
            _env,
            head,
        ):
            pass
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    watch = await db_get_watch(conn, space_id, KIND_SPACE)
    if watch is not None and head:
        await db_align_known(conn, watch.id, head)
        watch = await db_get_watch(conn, space_id, KIND_SPACE)
    return watch_payload(watch, connection=connection, can_edit=True)


# --- Indicateur global --------------------------------------------------------------------


@router.get("/api/watches/outdated")
async def list_outdated_watches(
    conn: ConnDep, user: CurrentUser, known: KnownDep
) -> dict[str, object]:
    """Les branches à mettre à jour, pour l'indicateur de l'en-tête : celles que la
    personne a le droit de voir, avec de quoi ouvrir chacune."""
    watches = await visible_outdated(conn, user, known)
    return {"count": len(watches), "watches": watches}
