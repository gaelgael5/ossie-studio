"""Les droits par genre de la personne connectée sur un espace (ticket e33f145d) : ce que
l'écran lit pour montrer ou masquer les boutons (créer, modifier, supprimer) et, au
ticket 11e4a372, pour refuser une fiche sans droit de voir son type.

L'écran ne fait que montrer : le serveur contrôle chaque écriture (`cartographie/rights.py`).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from ossie_studio.api.common import CurrentUser
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_rights import load_kind_rights

router = APIRouter(prefix="/api/spaces/{space_id}/kind-rights")


@router.get("")
async def get_kind_rights(
    conn: ConnDep, user: CurrentUser, space_id: uuid.UUID
) -> dict[str, object]:
    """`defaults` : les actions permises par genre pour un type qu'aucun profil ne nomme ;
    `kinds` : celles de chaque clé nommée (`cartographie-objet:application`…)."""
    if not await conn.fetchval("SELECT 1 FROM git_spaces WHERE id = $1", space_id):
        raise ApiError("space_not_found", status_code=404)
    return (await load_kind_rights(conn, user, space_id)).payload()
