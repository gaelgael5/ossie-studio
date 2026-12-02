"""Converser avec un compagnon (`/api/companions/{id}/…`).

Toujours pour la personne connectée : aucun paramètre ne désigne un autre compte,
et sa session de compagnon n'est jamais celle d'un autre. Aucune capacité n'est
exigée ici : ce que le compagnon peut faire est borné, appel par appel, par la
surface MCP (profil agent accordé ∩ capacités de la personne).

La réponse arrive en flux SSE (`text/event-stream`), un événement JSON par ligne
`data:`. Les refus connus avant la première ligne (compagnon inconnu, non accepté,
jeton, licence…) sont des réponses d'erreur ordinaires, avec leur code.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CurrentUser
from ossie_studio.companions import errors as companion_errors
from ossie_studio.companions.catalog import CATALOG
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import CompanionEvent
from ossie_studio.companions.sessions import CompanionSessions
from ossie_studio.companions.settings import db_list_accepted
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.guard import resource_url

router = APIRouter(prefix="/api/companions", tags=["companions"])

# Un message de conversation, pas un document : la borne évite qu'un envoi
# démesuré parte tel quel chez le fournisseur.
MAX_PROMPT_CHARS = 20_000

_STATUS = {
    companion_errors.COMPANION_UNKNOWN: 404,
    companion_errors.COMPANION_NOT_ACCEPTED: 403,
    companion_errors.COMPANION_TOKEN_MISSING: 409,
    companion_errors.COMPANION_TOKEN_EXPIRED: 409,
    companion_errors.COMPANION_TOKEN_REVOKED: 409,
    companion_errors.COMPANION_NO_LICENSE: 409,
    companion_errors.COMPANION_BUSY: 409,
    companion_errors.COMPANION_PROVIDER_UNAVAILABLE: 502,
    companion_errors.COMPANION_TURN_FAILED: 502,
}


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)


def _sessions(request: Request) -> CompanionSessions:
    sessions: CompanionSessions = request.app.state.companion_sessions
    return sessions


async def _sse(events: AsyncIterator[CompanionEvent]) -> AsyncIterator[str]:
    async for event in events:
        yield f"data: {json.dumps(event.payload(), ensure_ascii=False)}\n\n"


@router.get("")
async def list_available(conn: ConnDep, user: CurrentUser) -> list[dict[str, Any]]:
    """Les compagnons acceptés sur l'application, et si la personne y est reliée.
    Vide : le bouton du volet n'apparaît pas (ticket b4ebfb45)."""
    accepted = await db_list_accepted(conn)
    linked = {
        r["companion_id"]
        for r in await conn.fetch(
            "SELECT companion_id FROM companion_links "
            "WHERE user_id = $1 AND token_encrypted IS NOT NULL",
            user.id,
        )
    }
    return [
        {"id": c.id, "label": c.label, "linked": c.id in linked}
        for c in CATALOG
        if c.id in accepted
    ]


@router.post("/{companion_id}/messages")
async def send_message(
    companion_id: str, body: MessageIn, request: Request, user: CurrentUser
) -> StreamingResponse:
    try:
        events = await _sessions(request).stream(
            user.id, companion_id, body.text, resource_url(request)
        )
    except CompanionError as exc:
        raise ApiError(exc.code, status_code=_STATUS[exc.code]) from exc
    return StreamingResponse(
        _sse(events),
        media_type="text/event-stream",
        # Pas de mise en tampon par un relais : chaque fragment part aussitôt.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.delete("/{companion_id}/session", status_code=204)
async def end_session(companion_id: str, request: Request, user: CurrentUser) -> None:
    await _sessions(request).reset(user.id, companion_id)
