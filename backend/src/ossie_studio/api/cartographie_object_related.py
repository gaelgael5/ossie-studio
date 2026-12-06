"""Objets reliés à des objets de la cartographie, pour la recherche dans un diagramme
(Ctrl/Commande + F) : un objet d'un diagramme se trouve aussi par le nom d'un objet que
la cartographie lui relie. À part de `cartographie_objects` (déjà long). Droit :
`cartographie:read` — rien n'est écrit ; `POST` seulement pour porter la liste des
objets, qui ne tiendrait pas toujours dans une adresse.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.indexed import load as indexed_load
from ossie_studio.cartographie.related import related_objects, resolve_designation
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/objets")

# Bien au-delà des objets d'un diagramme : borne une requête mal formée.
MAX_REFS = 5000


class RelatedBody(BaseModel):
    """Les objets dont on veut les objets reliés, tels qu'un diagramme les désigne :
    `type/CLÉ`, ou la clé seule."""

    model_config = ConfigDict(extra="forbid")
    refs: list[str] = Field(min_length=1, max_length=MAX_REFS)


@router.post("/relies")
async def related_objects_route(
    body: RelatedBody,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Pour chaque objet demandé (sous la désignation reçue), les objets qu'une relation
    lui attache, dans la vue de la personne : `ref`, `key`, `name`, `type_title`. Un
    objet introuvable, ou une clé seule portée par plusieurs types, n'a aucun objet
    relié."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space = await indexed_load(conn, await target.indexed_view())
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    related: dict[str, object] = {}
    for given in dict.fromkeys(body.refs):
        ref = resolve_designation(space, given)
        related[given] = related_objects(space, ref) if ref is not None else []
    return {"related": related}
