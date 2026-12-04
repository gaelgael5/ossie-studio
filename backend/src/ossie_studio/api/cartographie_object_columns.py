"""Colonnes et filtres avancés de la vue Objets (ticket 7cbf87be) : les propriétés de
tous les types et les valeurs de chaque objet, lues dans la vue de la personne. La
règle vit dans `cartographie/object_columns.py`."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.object_columns import object_columns
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")


@router.get("/objets-colonnes")
async def get_object_columns(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(lambda root: object_columns(root, read_cartographie(root)))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
