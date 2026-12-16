"""Restaurer l'instance depuis une archive envoyée (epic 83f763af, ticket 2f779193).

Même capacité que la sauvegarde (`backup:admin`) : sans elle, 403. Trois temps :
1. `POST /upload` : l'archive, en flux, écrite sur le disque du volume de travail ; le
   contrôle tourne ensuite en tâche de fond (pièges 4 et 5) ;
2. `GET /status` : l'avancement et, une fois contrôlée, ce que la restauration remplacera ;
3. `POST /start` : la restauration, après le mot de confirmation.
"""

from __future__ import annotations

import asyncio
import errno
import shutil
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from ossie_studio.api.backup import BACKUP_CAPABILITY
from ossie_studio.api.common import require_capability
from ossie_studio.backup.restore import CONFIRMATION_WORDS, DISK_MARGIN_BYTES, RestoreRefused
from ossie_studio.backup.restore_job import (
    INSPECTING,
    READY,
    TOKEN_HEADER,
    RestoreState,
    acquire_locks,
    begin,
    inspect,
    new_token,
    public_status,
    token_matches,
)
from ossie_studio.errors import ApiError
from ossie_studio.models import User

router = APIRouter(prefix="/api/admin/restore")


def _state(request: Request) -> RestoreState:
    state: RestoreState = request.app.state.restore
    return state


async def _admin(request: Request) -> User:
    # Connexion prise et rendue tout de suite : l'envoi peut durer des minutes, il ne doit
    # pas tenir une connexion du pool.
    async with request.app.state.pool.acquire() as conn:
        user: User = await require_capability(BACKUP_CAPABILITY)(request, conn)
    return user


def _busy(state: RestoreState) -> bool:
    return state.running or (state.task is not None and not state.task.done())


@router.get("/status")
async def restore_status(request: Request) -> dict[str, Any]:
    """L'avancement. Avec le jeton de la restauration (en-tête `X-Restore-Token`), sans
    session : la restauration a révoqué toutes les sessions (piège 12), et la personne
    doit pourtant lire l'issue et ce qu'il faut revoir."""
    state = _state(request)
    data = state.status()
    if token_matches(data, request.headers.get(TOKEN_HEADER)):
        return public_status(data)
    if state.blocked():
        # Pool fermé pendant la restauration : les droits ne se relisent pas.
        raise ApiError("restore_in_progress", status_code=503)
    await _admin(request)
    return public_status(data)


@router.post("/upload", status_code=202)
async def upload_archive(request: Request) -> dict[str, Any]:
    """Reçoit l'archive en flux (jamais en mémoire), puis lance le contrôle. Une archive
    envoyée remplace celle d'avant qui n'a pas été restaurée."""
    user = await _admin(request)
    state = _state(request)
    if _busy(state):
        raise ApiError("restore_in_progress", status_code=409)
    state.directory.mkdir(parents=True, exist_ok=True)
    state.discard_upload()
    # Une taille annoncée qui ne tient pas sur le disque est refusée avant d'écrire.
    announced = request.headers.get("content-length", "")
    free = shutil.disk_usage(state.directory).free
    if announced.isdigit() and int(announced) + DISK_MARGIN_BYTES > free:
        raise ApiError(
            "restore_disk_space",
            status_code=507,
            needed=int(announced) + DISK_MARGIN_BYTES,
            free=free,
        )
    state.status_file.unlink(missing_ok=True)
    token = new_token()
    size = 0
    try:
        with state.partial.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                await asyncio.to_thread(out.write, chunk)
    except OSError as exc:
        state.partial.unlink(missing_ok=True)
        if exc.errno == errno.ENOSPC:
            raise ApiError("restore_disk_space", status_code=507, needed=size, free=0) from None
        raise
    except BaseException:
        # Piège 21 : un envoi interrompu ne laisse rien sur le disque.
        state.partial.unlink(missing_ok=True)
        raise
    state.partial.replace(state.upload)
    state.set_status(id=token, state=INSPECTING, step="checking", done=0, total=size)
    state.task = asyncio.create_task(inspect(state, token, user))
    return public_status(state.status())


class StartBody(BaseModel):
    token: str
    confirmation: str


@router.post("/start", status_code=202)
async def start_restore(body: StartBody, request: Request) -> dict[str, Any]:
    user = await _admin(request)
    state = _state(request)
    data = state.status()
    if _busy(state):
        raise ApiError("restore_in_progress", status_code=409)
    if data.get("state") != READY or not token_matches(data, body.token):
        # L'archive confirmée n'est plus celle-là (une autre a été envoyée, ou elle a
        # expiré) : rien n'est lancé sur une archive que la personne n'a pas vue.
        raise ApiError("restore_not_found", status_code=409)
    if body.confirmation.strip().upper() not in CONFIRMATION_WORDS:
        raise ApiError("restore_confirmation_required", status_code=400)
    try:
        locks = await acquire_locks(request.app.state.settings)
    except RestoreRefused as exc:
        raise ApiError(exc.code, status_code=409) from None
    begin(request.app, state, body.token, user, locks)
    return public_status(state.status())


@router.delete("", status_code=204)
async def discard_archive(request: Request) -> Response:
    """Abandonne l'archive envoyée (avant la restauration) : elle est supprimée."""
    await _admin(request)
    state = _state(request)
    if state.running:
        raise ApiError("restore_in_progress", status_code=409)
    if state.task is not None and not state.task.done():
        state.task.cancel()
    state.discard_upload()
    state.status_file.unlink(missing_ok=True)
    return Response(status_code=204)
