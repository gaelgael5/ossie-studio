"""Mettre de côté, rappeler ses modifications, retirer sa publication (epic
« Publication par branche personnelle et pull requests », ticket e1825225). Les règles
vivent dans `drafts/shelf.py` et `drafts/settle.py` ; la page de publication lit l'état
dans `GET …/draft/readiness`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from ossie_studio.api.common import CurrentUser, SpacesPublish, SpacesRead
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.drafts import remerge, settle
from ossie_studio.drafts.shelf import db_get_shelf
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]


def _workdir_error(exc: WorkdirError) -> ApiError:
    return ApiError(exc.code, status_code=409 if exc.code == "worktree_busy" else 502)


@router.post("/shelve")
async def shelve(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """« Mettre de côté (N) » : actif quand une publication en attente (la sienne, ou
    la file à traiter) désactive « Publier »."""
    try:
        count = await settle.shelve(request.app.state, conn, crypto, user, space_id, branch_id)
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    shelf = await db_get_shelf(conn, user.id, branch_id)
    return {"shelved": count, "shelf": shelf.payload() if shelf else None}


@router.post("/recall")
async def recall(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """« Rappeler mes modifications » : la mise de côté, recomparée à la base du
    moment, redevient le brouillon."""
    try:
        result = await settle.recall(request.app.state, conn, crypto, user, space_id, branch_id)
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return result.payload()


@router.post("/publication/withdraw")
async def withdraw(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesPublish,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """« Retirer ma publication » : la PR est fermée (ou le « prête » retiré), et le
    contenu publié revient au brouillon."""
    try:
        publication = await settle.withdraw(
            request.app.state, conn, crypto, user, space_id, branch_id
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return {"publication": publication.payload()}


@router.post("/publication/merge")
async def merge_publication(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesPublish,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """« Fusionner maintenant » : la fusion de ma publication en attente est reproposée
    à la forge (Gael, 07/12/2026). Refusée par la forge : 200 avec la raison, la
    publication reste en attente."""
    try:
        return await remerge.merge_pending(
            request.app.state, conn, crypto, user, space_id, branch_id
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
