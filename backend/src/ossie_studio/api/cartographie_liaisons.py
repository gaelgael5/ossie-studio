"""Page « Liaisons » de la cartographie (ticket 12fd37ad) : ce que permet ArchiMate entre
les types de l'espace, et ce que la cartographie relie réellement.

Lecture seule, avec « Cartographie : lire ». Comme les autres écrans de la cartographie,
elle voit la vue de la personne (publié + son brouillon) ; le calcul est celui de
`cartographie.liaisons`, qui s'appuie sur les règles déjà en place (table d'Archi et
règle effective), jamais refaites ici.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.liaisons import liaisons
from ossie_studio.cartographie.visibility import CartoVisibility, space_lookup
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")


@router.get("/liaisons")
async def get_liaisons(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, Any]:
    """Les types d'objet de l'espace (axes de la matrice), les relations ArchiMate avec les
    types de relation de l'espace qui les spécialisent, les couples que les règles
    permettent et les relations existantes par couple (vue de la personne)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await load_kind_rights(conn, user, space_id)
    try:
        space = await target.cartographie()
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    visibility = CartoVisibility(rights, space_lookup(space))
    return liaisons(space, visible=visibility.ref)
