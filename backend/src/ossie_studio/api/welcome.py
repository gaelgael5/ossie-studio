"""Page de bienvenue (epic 0b93ce3a, ticket def81316) : son état pour le compte de la
session, et « vue » à la fin. Toujours le compte de la session : aucune route ne lit ni
n'écrit l'état d'un autre compte."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ossie_studio.api.common import CurrentUser
from ossie_studio.deps import ConnDep
from ossie_studio.users.welcome import db_mark_welcome_seen, resolve_welcome

router = APIRouter(prefix="/api/me/bienvenue")


@router.get("")
async def get_welcome(conn: ConnDep, user: CurrentUser) -> dict[str, Any]:
    """À montrer ou non ; le domaine de l'adresse s'il a une règle ; les espaces ouverts."""
    return await resolve_welcome(conn, user)


@router.post("/vue")
async def mark_welcome_seen(conn: ConnDep, user: CurrentUser) -> dict[str, bool]:
    """« Continuer » : la page ne revient plus, sur aucun poste."""
    await db_mark_welcome_seen(conn, user.id)
    return {"ok": True}
