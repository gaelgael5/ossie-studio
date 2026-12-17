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
    same_address,
)
from ossie_studio.connections.service import db_get_connection, db_get_connection_by_slug
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir, get_http_client_factory
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources import source_actions as actions
from ossie_studio.sources.connection_use import check_connection_use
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
    # GitLab : le slug du secret « Jeton de flux GitLab » ; jamais sa valeur.
    feed_secret_slug: str | None = None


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
    *,
    watched_by: User | None = None,
) -> SourceManifest:
    """Le manifeste de la source Git, dans la vue de la personne. `watched_by` : la
    personne qui en règle la surveillance."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    try:
        manifest = await actions.existing_manifest(
            conn, crypto, workdir, space_id, branch.git_ref, slug
        )
        if manifest.type != GIT_TYPE:
            raise ApiError("invalid_request", status_code=400, fields=["not_git_source"])
        if watched_by is not None:
            # Ticket 3bd09538 : le flux enregistré fait interroger la forge par le
            # travailleur avec la connexion du manifeste — même garde que la collecte,
            # sinon un manifeste de brouillon ferait suivre le dépôt privé d'un autre.
            space, username, token = await space_credentials(conn, crypto, space_id)
            await check_connection_use(
                conn, watched_by, workdir, space, branch.git_ref, username, token, manifest
            )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return manifest


def _saved_feed_secret(current: BranchWatch | None, target_url: str | None) -> str | None:
    """Le jeton de flux en place, accepté tel quel au réenregistrement : seulement si la
    connexion visée a l'adresse à laquelle il a été confié (barre finale près). Ticket
    ef4ca39b, même règle que 381fa462 : vers une autre adresse, le jeton en place doit
    pouvoir être choisi par la personne, sinon la vérification suivante l'enverrait chez
    l'opérateur de l'autre connexion. Ticket e88b2f7b : comparé à l'adresse retenue au
    réglage (`feed_url`), la même connexion pouvant avoir changé d'adresse."""
    if current is None or not current.feed_secret_slug or target_url is None:
        return None
    return current.feed_secret_slug if same_address(current.feed_url, target_url) else None


async def _forge_of(conn: ConnDep, connection_slug: str) -> str | None:
    connection = await db_get_connection_by_slug(conn, connection_slug)
    return connection.forge if connection else None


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
    return await watch_payload(
        conn,
        watch,
        forge=await _forge_of(conn, manifest.connection),
        can_edit=await _can(conn, user, space_id, "sources:declare"),
        user=user,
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
    manifest = await _git_manifest(
        conn, crypto, workdir, space_id, branch_id, slug, watched_by=user
    )
    target = await db_get_connection_by_slug(conn, manifest.connection)
    forge = target.forge if target else None
    target_url = target.url if target else None
    current = await db_get_watch(conn, space_id, KIND_SOURCE, slug)
    feed_secret = await validate_settings(
        conn,
        user,
        enabled=body.enabled,
        interval_minutes=body.interval_minutes,
        feed_secret_slug=body.feed_secret_slug,
        saved_feed_secret_slug=_saved_feed_secret(current, target_url),
        forge=forge,
        url=target_url,
    )
    watch = await db_save_settings(
        conn,
        space_id=space_id,
        kind=KIND_SOURCE,
        source_slug=slug,
        label=manifest.label,
        enabled=body.enabled,
        interval_minutes=body.interval_minutes,
        feed_secret_slug=feed_secret,
        # Ticket e88b2f7b : l'adresse à laquelle le jeton est confié par ce réglage.
        feed_url=target_url,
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
    return await watch_payload(conn, watch, forge=forge, can_edit=True, user=user)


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
    return await watch_payload(
        conn, watch, forge=await _forge_of(conn, watch.connection_slug), can_edit=True, user=user
    )


# --- Espace (sa branche de base) --------------------------------------------------------


async def _space_forge(conn: ConnDep, space_id: uuid.UUID) -> str | None:
    space = await db_get_space(conn, space_id)
    if space is None:
        raise ApiError("space_not_found", status_code=404)
    connection = await db_get_connection(conn, space.connection_id)
    return connection.forge if connection else None


@router.get(_SPACE)
async def get_space_watch(
    conn: ConnDep, user: SpacesRead, known: KnownDep, space_id: uuid.UUID
) -> dict[str, object]:
    forge = await _space_forge(conn, space_id)
    watch = await db_get_watch(conn, space_id, KIND_SPACE)
    if watch is not None and await known.refresh(conn, watch):
        watch = await db_get_watch(conn, space_id, KIND_SPACE)
    return await watch_payload(
        conn,
        watch,
        forge=forge,
        can_edit=await _can(conn, user, space_id, "spaces:branch"),
        user=user,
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
    forge = connection.forge
    current = await db_get_watch(conn, space_id, KIND_SPACE)
    feed_secret = await validate_settings(
        conn,
        user,
        enabled=body.enabled,
        interval_minutes=body.interval_minutes,
        feed_secret_slug=body.feed_secret_slug,
        # Ticket e88b2f7b : la connexion de l'espace a pu changer d'adresse (ou l'espace
        # de connexion) depuis le réglage ; même règle que pour une source.
        saved_feed_secret_slug=_saved_feed_secret(current, connection.url),
        forge=forge,
        url=connection.url,
    )
    watch = await db_save_settings(
        conn,
        space_id=space_id,
        kind=KIND_SPACE,
        source_slug="",
        label=space.name,
        enabled=body.enabled,
        interval_minutes=body.interval_minutes,
        feed_secret_slug=feed_secret,
        feed_url=connection.url,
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
    return await watch_payload(conn, watch, forge=forge, can_edit=True, user=user)


@router.post(f"{_SPACE}/check")
async def check_space_watch(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesBranch,
    http_factory: HttpFactoryDep,
    known: KnownDep,
    space_id: uuid.UUID,
) -> dict[str, object]:
    forge = await _space_forge(conn, space_id)
    watch = await _check_one(
        conn, crypto, http_factory, known, await db_get_watch(conn, space_id, KIND_SPACE)
    )
    return await watch_payload(conn, watch, forge=forge, can_edit=True, user=user)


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
    forge = await _space_forge(conn, space_id)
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
    return await watch_payload(conn, watch, forge=forge, can_edit=True, user=user)


# --- Indicateur global --------------------------------------------------------------------


@router.get("/api/watches/outdated")
async def list_outdated_watches(
    conn: ConnDep, user: CurrentUser, known: KnownDep
) -> dict[str, object]:
    """Les branches à mettre à jour, pour l'indicateur de l'en-tête : celles que la
    personne a le droit de voir, avec de quoi ouvrir chacune."""
    watches = await visible_outdated(conn, user, known)
    return {"count": len(watches), "watches": watches}
