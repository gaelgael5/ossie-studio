"""Journal des échanges avec le compagnon, pour l'améliorer (Gael, 08/12/2026). Lecture
par les administrateurs seulement (décision de Gael : pas de capacité réglable)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query

from ossie_studio.api.common import AdminUser
from ossie_studio.companions import journal
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError

router = APIRouter(prefix="/api/companion-journal")

EXPORT_MAX_TURNS = 2000


def _filter(
    email: str, companion: str, text: str, errors: bool, since: str, until: str
) -> journal.TurnFilter:
    def when(value: str, field: str) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            raise ApiError("invalid_request", status_code=400, fields=[field]) from None

    return journal.TurnFilter(
        email=email.strip(),
        companion_id=companion.strip(),
        text=text.strip(),
        errors_only=errors,
        since=when(since, "since"),
        until=when(until, "until"),
    )


@router.get("")
async def list_turns(
    conn: ConnDep,
    _admin: AdminUser,
    email: str = "",
    companion: str = "",
    text: str = "",
    errors: bool = False,
    since: str = "",
    until: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """Les tours, du plus récent au plus ancien, filtrés (personne, compagnon, texte cherché
    partout, erreurs seulement, période)."""
    found = _filter(email, companion, text, errors, since, until)
    turns, total = await journal.list_turns(conn, found, limit=limit, offset=offset)
    return {"turns": turns, "total": total}


@router.get("/export")
async def export_turns(
    conn: ConnDep,
    _admin: AdminUser,
    email: str = "",
    companion: str = "",
    text: str = "",
    errors: bool = False,
    since: str = "",
    until: str = "",
) -> dict[str, Any]:
    """Les tours filtrés, complets, pour une analyse hors de l'application (au plus
    2 000 tours, les plus récents)."""
    found = _filter(email, companion, text, errors, since, until)
    return {"turns": await journal.export_turns(conn, found, EXPORT_MAX_TURNS)}


@router.get("/{turn_id}")
async def get_turn(turn_id: uuid.UUID, conn: ConnDep, _admin: AdminUser) -> dict[str, Any]:
    found = await journal.get_turn(conn, turn_id)
    if found is None:
        raise ApiError("not_found", status_code=404)
    return found
