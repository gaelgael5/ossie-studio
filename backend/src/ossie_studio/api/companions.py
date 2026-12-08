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
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CurrentUser
from ossie_studio.app_settings.service import COMPANION_ATTACHMENT_MAX_BYTES, value_of
from ossie_studio.companions import attachments as attached
from ossie_studio.companions import errors as companion_errors
from ossie_studio.companions.catalog import BY_ID, CATALOG
from ossie_studio.companions.conversation import (
    ReplyRecorder,
    db_add_message,
    db_clear_messages,
    db_list_messages,
    replay_prefix,
)
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import CompanionEvent
from ossie_studio.companions.sessions import CompanionSessions
from ossie_studio.companions.settings import db_list_accepted
from ossie_studio.deps import ConnDep, get_settings
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.guard import resource_url
from ossie_studio.mcp_surface.page_links import db_set_page, page_document
from ossie_studio.spaces.service import db_get_space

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


class ContextObject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(max_length=100)
    key: str = Field(max_length=500)


class MessageContext(BaseModel):
    """Ce que la personne regarde quand elle écrit : l'écran (chemin de l'IHM) et,
    s'il y en a un, l'objet sélectionné (type, clé ou chemin)."""

    model_config = ConfigDict(extra="forbid")
    screen: str = Field(max_length=500)
    object: ContextObject | None = None
    # L'espace regardé (choisi dans l'en-tête, absent du chemin) : la page regardée
    # (`get_current_page`) et les liens vers les documents le portent (08/12/2026).
    space_id: uuid.UUID | None = None


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Bornes vérifiées dans la route, pour un refus nommé (jamais une troncature).
    text: str
    context: MessageContext | None = None
    # Fichiers texte joints, lus par le navigateur (demande de Gael du 07/12/2026).
    attachments: list[attached.Attachment] = Field(default_factory=list)


def _sessions(request: Request) -> CompanionSessions:
    sessions: CompanionSessions = request.app.state.companion_sessions
    return sessions


def _companion_or_404(companion_id: str) -> None:
    if companion_id not in BY_ID:
        raise ApiError(companion_errors.COMPANION_UNKNOWN, status_code=404)


async def _remember_page(conn: ConnDep, user_id: uuid.UUID, context: MessageContext) -> None:
    """La page d'où la personne écrit, pour `get_current_page`. Un espace qu'elle ne voit
    plus (supprimé entre-temps) n'est pas gardé : la ligne reste, sans espace."""
    space_id = context.space_id
    if space_id is not None and await db_get_space(conn, space_id) is None:
        space_id = None
    selected = context.object.model_dump() if context.object is not None else None
    await db_set_page(conn, user_id, context.screen, space_id, selected)


def _prompt(body: MessageIn) -> str:
    """Le message tel que le compagnon le reçoit : précédé du contexte d'écran, puis des
    fichiers joints."""
    files = attached.prompt_block(body.attachments)
    if body.context is None:
        return files + body.text
    where = f"screen {body.context.screen}"
    # Le document que montre la page, nommé comme read_document l'attend (08/12/2026).
    shown = page_document(body.context.screen)
    if shown is not None:
        where += f" (document {shown['document_type']} {json.dumps(shown['identity'])})"
    if body.context.object is not None:
        where += f"; selected {body.context.object.type} {body.context.object.key}"
    return f"[Ossie-studio context: {where}]\n\n{files}{body.text}"


async def _attachment_max_bytes(conn: ConnDep, request: Request) -> int:
    return await value_of(conn, await get_settings(request), COMPANION_ATTACHMENT_MAX_BYTES)


def _check_message(body: MessageIn, max_bytes: int) -> None:
    """Refus nommés, jamais une troncature. Un message peut n'être que des fichiers."""
    if not body.text.strip() and not body.attachments:
        raise ApiError("invalid_request", status_code=400, fields=[attached.EMPTY])
    if len(body.text) > MAX_PROMPT_CHARS:
        raise ApiError("invalid_request", status_code=400, fields=["companion_message_too_long"])
    refused = attached.check(body.attachments, max_bytes)
    if refused is not None:
        raise ApiError(
            "invalid_request",
            status_code=400,
            fields=[refused],
            max_kb=max_bytes // 1024,
            max_files=attached.MAX_ATTACHMENTS,
        )


async def _relay(
    request: Request,
    user_id: uuid.UUID,
    companion_id: str,
    events: AsyncIterator[CompanionEvent],
) -> AsyncIterator[str]:
    """Relaie la réponse en SSE et la stocke à la fin du tour, même interrompu."""
    recorder = ReplyRecorder()
    try:
        async for event in events:
            recorder.add(event)
            yield f"data: {json.dumps(event.payload(), ensure_ascii=False)}\n\n"
    finally:
        if recorder.content or recorder.tools or recorder.error:
            async with request.app.state.pool.acquire() as conn:
                await db_add_message(
                    conn,
                    user_id,
                    companion_id,
                    "assistant",
                    recorder.content,
                    recorder.tools,
                    recorder.error,
                )


@router.get("")
async def list_available(
    conn: ConnDep, request: Request, user: CurrentUser
) -> list[dict[str, Any]]:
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
    max_bytes = await _attachment_max_bytes(conn, request)
    return [
        {
            "id": c.id,
            "label": c.label,
            "linked": c.id in linked,
            "max_chars": MAX_PROMPT_CHARS,
            "max_attachment_bytes": max_bytes,
            "max_attachments": attached.MAX_ATTACHMENTS,
        }
        for c in CATALOG
        if c.id in accepted
    ]


@router.get("/{companion_id}/conversation")
async def get_conversation(companion_id: str, conn: ConnDep, user: CurrentUser) -> dict[str, Any]:
    _companion_or_404(companion_id)
    messages = await db_list_messages(conn, user.id, companion_id)
    return {"messages": [m.payload() for m in messages]}


@router.delete("/{companion_id}/conversation", status_code=204)
async def clear_conversation(
    companion_id: str, conn: ConnDep, request: Request, user: CurrentUser
) -> None:
    """« Nouvelle conversation » : vidée en base, et la session du moteur fermée pour
    que la suivante reparte sans les échanges précédents."""
    _companion_or_404(companion_id)
    await db_clear_messages(conn, user.id, companion_id)
    await _sessions(request).reset(user.id, companion_id)


@router.post("/{companion_id}/messages")
async def send_message(
    companion_id: str, body: MessageIn, conn: ConnDep, request: Request, user: CurrentUser
) -> StreamingResponse:
    _check_message(body, await _attachment_max_bytes(conn, request))
    history = await db_list_messages(conn, user.id, companion_id)
    try:
        events = await _sessions(request).stream(
            user.id, companion_id, _prompt(body), resource_url(request), replay_prefix(history)
        )
    except CompanionError as exc:
        raise ApiError(exc.code, status_code=_STATUS[exc.code]) from exc
    if body.context is not None:
        await _remember_page(conn, user.id, body.context)
    # Stocké tel que tapé (sans le contexte), une fois le tour accepté.
    await db_add_message(
        conn,
        user.id,
        companion_id,
        "user",
        body.text,
        attachments=attached.summary(body.attachments),
    )
    return StreamingResponse(
        _relay(request, user.id, companion_id, events),
        media_type="text/event-stream",
        # Pas de mise en tampon par un relais : chaque fragment part aussitôt.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool


@router.post("/{companion_id}/confirmations/{call_id}", status_code=204)
async def decide_write(
    companion_id: str, call_id: str, body: DecisionBody, request: Request, user: CurrentUser
) -> None:
    """« Accepter » ou « Refuser » une écriture demandée par SON compagnon (ticket
    33ce53bb). Plus rien n'attend sous ce numéro (déjà tranchée, tour terminé,
    session fermée) : 404, rien n'est écrit."""
    if not _sessions(request).resolve_confirmation(user.id, companion_id, call_id, body.accepted):
        raise ApiError("not_found", status_code=404)


@router.delete("/{companion_id}/session", status_code=204)
async def end_session(companion_id: str, request: Request, user: CurrentUser) -> None:
    await _sessions(request).reset(user.id, companion_id)
