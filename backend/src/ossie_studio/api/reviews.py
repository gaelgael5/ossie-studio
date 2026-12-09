"""La file des publications en attente et le traitement de la première (epic
« Publication par branche personnelle et pull requests », ticket 64a91c1c). Les règles
vivent dans `drafts/reviews.py`."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CurrentUser, SpacesRead
from ossie_studio.api.publish import _publish_error
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.drafts import reviews
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft/publications")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
DraftWorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]


@contextmanager
def _workdir_refusals() -> Iterator[None]:
    """Les refus de la copie de travail (forge injoignable, base occupée, quota…) sous
    leur code, avec les statuts de « Publier » (ticket f9816660) : sans traduction, une
    `WorkdirError` sortait en 500 et l'écran n'avait rien à expliquer. Traduits ici, route
    par route, et non par un traducteur global, qui changerait le statut d'autres routes."""
    try:
        yield
    except WorkdirError as exc:
        raise _publish_error(exc) from None


class RefuseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str = ""


@router.get("")
async def publication_queue(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """« Publications en attente sur <base> », dans l'ordre d'arrivée, et le traitement
    que la personne tient, s'il y en a un."""
    with _workdir_refusals():
        return await reviews.queue_payload(
            request.app.state, conn, crypto, workdir, user, space_id, branch_id
        )


@router.post("/review/heartbeat")
async def review_heartbeat(
    conn: ConnDep, _: SpacesRead, user: CurrentUser, space_id: uuid.UUID, branch_id: uuid.UUID
) -> dict[str, object]:
    await reviews.heartbeat(conn, user, branch_id)
    return {"ok": True}


@router.post("/review/release")
async def review_release(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    with _workdir_refusals():
        await reviews.release(request.app.state, conn, crypto, user, space_id, branch_id)
    return {"ok": True}


@router.get("/review/diff")
async def review_diff(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    path: str,
) -> dict[str, object]:
    with _workdir_refusals():
        return await reviews.diff(conn, crypto, workdir, user, space_id, branch_id, path)


@router.post("/review/commit")
async def review_commit(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les corrections du relecteur, commitées sur la branche de la publication."""
    with _workdir_refusals():
        count = await reviews.commit_corrections(
            request.app.state, conn, crypto, user, space_id, branch_id
        )
    return {"corrected": count}


@router.post("/review/accept")
async def review_accept(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """« Accepter et fusionner sur <base> »."""
    with _workdir_refusals():
        publication = await reviews.accept(
            request.app.state, conn, crypto, workdir, user, space_id, branch_id
        )
    return {"publication": publication.payload()}


@router.post("/review/refuse")
async def review_refuse(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: RefuseBody,
) -> dict[str, object]:
    with _workdir_refusals():
        publication = await reviews.refuse(
            request.app.state, conn, crypto, user, space_id, branch_id, body.comment
        )
    return {"publication": publication.payload()}


@router.post("/{publication_id}/review")
async def review_start(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    publication_id: uuid.UUID,
) -> dict[str, object]:
    """« Traiter » la première publication de la file."""
    with _workdir_refusals():
        await reviews.start(
            request.app.state, conn, crypto, user, space_id, branch_id, publication_id
        )
        return await reviews.queue_payload(
            request.app.state, conn, crypto, workdir, user, space_id, branch_id
        )
