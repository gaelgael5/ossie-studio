"""Les branches de publication abandonnées sur la forge, dans les réglages de l'espace
(tickets 66f3d824 et 05058285) : réservées à l'administrateur de l'espace
(`spaces:admin`, décision de Gael). Le calcul est dans `spaces/abandoned_branches.py`."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import SpacesAdmin
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.spaces.abandoned_branches import abandoned_branches, delete_abandoned_branch

router = APIRouter(prefix="/api/spaces/{space_id}/abandoned-branches")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]


@router.get("")
async def list_abandoned_branches(
    request: Request, conn: ConnDep, crypto: CryptoDep, _: SpacesAdmin, space_id: uuid.UUID
) -> dict[str, Any]:
    return await abandoned_branches(request.app.state, conn, crypto, space_id)


class DeleteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le nom de la branche porte des « / » : il passe dans le corps, pas dans le chemin.
    branch: str


@router.post("/delete")
async def delete_branch(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesAdmin,
    space_id: uuid.UUID,
    body: DeleteBody,
) -> dict[str, Any]:
    """Ferme la PR encore ouverte et supprime la branche, avec le jeton personnel de
    l'administrateur qui agit (ticket 05058285)."""
    return await delete_abandoned_branch(
        request.app.state, conn, crypto, user, space_id, body.branch
    )
