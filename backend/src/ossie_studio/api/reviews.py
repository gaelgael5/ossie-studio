"""La file des publications en attente et le traitement de la première (epic
« Publication par branche personnelle et pull requests », ticket 64a91c1c). Les règles
vivent dans `drafts/reviews.py`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CurrentUser, SpacesRead
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.drafts import reviews
from ossie_studio.drafts.workdir import DraftWorkdir

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft/publications")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
DraftWorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]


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
    await reviews.start(request.app.state, conn, crypto, user, space_id, branch_id, publication_id)
    return await reviews.queue_payload(
        request.app.state, conn, crypto, workdir, user, space_id, branch_id
    )
