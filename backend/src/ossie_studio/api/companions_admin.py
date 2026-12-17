"""Back-office des compagnons (`/api/admin/companions`, ticket b4ebfb45) : lister les
compagnons du catalogue, régler ce dont chacun a besoin au niveau de l'application,
l'accepter ou le refuser. Lecture : `companions:read` ; le reste : `companions:write`.

Le secret de l'application OAuth se choisit parmi les secrets de sa catégorie (slug),
comme sur la page du serveur de mail : sa valeur n'est jamais reçue ni rendue ici.
Chaque changement est une ligne du journal d'audit, sans clé « secret… ».

Deux réglages de conversation s'y ajoutent pour chaque compagnon (ticket b44dd67c, Gael le
11/12/2026 : « paramétrages dans le compagnon ») : le délai sans activité d'un tour et le
nombre de messages en attente. Même droit que le reste du réglage (`companions:write`) ;
une valeur hors de ses bornes est refusée, nommée, sans rien enregistrer.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import structlog
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CompanionsRead, CompanionsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.companions.catalog import BY_ID, CATALOG, Companion
from ossie_studio.companions.service import db_accept, db_withdraw
from ossie_studio.companions.sessions import CompanionSessions
from ossie_studio.companions.settings import (
    GITHUB_OAUTH_CATEGORY,
    QUEUE_MAX,
    TURN_IDLE_MINUTES,
    CompanionSettings,
    app_secret_target,
    db_get_settings,
    db_list_accepted,
    db_save_settings,
    invalid_turn_fields,
    resolve_missing_fields,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.guard import public_base
from ossie_studio.models import User
from ossie_studio.secretstore.access import db_application_choices, db_application_secret

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/companions", tags=["companions"])


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(default="", max_length=200)
    secret_slug: str | None = Field(default=None, max_length=200)
    # Absents : la valeur enregistrée reste (appelants d'avant ces réglages). Bornes
    # vérifiées dans la route, pour un refus nommé avec elles.
    turn_idle_minutes: int | None = None
    queue_max: int | None = None


class AcceptanceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool


def _companion(companion_id: str) -> Companion:
    companion = BY_ID.get(companion_id)
    if companion is None:
        raise ApiError("companion_unknown", status_code=404)
    return companion


def callback_url(request: Request, companion_id: str) -> str:
    """Adresse de retour OAuth à déclarer chez le fournisseur (route : ticket 97a9e0c6)."""
    return f"{public_base(request)}/api/companions/{companion_id}/oauth/callback"


async def _entry(
    conn: asyncpg.Connection, request: Request, companion: Companion, accepted: set[str]
) -> dict[str, Any]:
    settings = await db_get_settings(conn, companion.id)
    return {
        "id": companion.id,
        "label": companion.label,
        "app_requires": list(companion.app_requires),
        "accepted": companion.id in accepted,
        "client_id": settings.client_id,
        "secret_slug": settings.secret_slug,
        "missing": await resolve_missing_fields(conn, companion, settings),
        "callback_url": callback_url(request, companion.id),
        "turn_idle_minutes": settings.turn_idle_minutes,
        "queue_max": settings.queue_max,
    }


async def _payload(conn: asyncpg.Connection, request: Request, user: User) -> dict[str, Any]:
    accepted = await db_list_accepted(conn)
    companions = [await _entry(conn, request, c, accepted) for c in CATALOG]
    return {
        "companions": companions,
        # Les secrets à choisir : slug et libellé, jamais la valeur. Ceux que `user` a
        # le droit de choisir (ticket 8b109524), et ceux déjà en place.
        "secrets": await db_application_choices(
            conn, user, GITHUB_OAUTH_CATEGORY, saved=[c["secret_slug"] for c in companions]
        ),
        "secret_category": GITHUB_OAUTH_CATEGORY,
        # Bornes et défauts des réglages de conversation, pour l'écran.
        "turn_bounds": {
            "turn_idle_minutes": TURN_IDLE_MINUTES.payload(),
            "queue_max": QUEUE_MAX.payload(),
        },
    }


@router.get("")
async def list_companions(conn: ConnDep, request: Request, user: CompanionsRead) -> dict[str, Any]:
    return await _payload(conn, request, user)


@router.put("/{companion_id}/settings")
async def save_settings(
    companion_id: str, body: SettingsBody, conn: ConnDep, request: Request, user: CompanionsWrite
) -> dict[str, Any]:
    companion = _companion(companion_id)
    slug = (body.secret_slug or "").strip() or None
    current = await db_get_settings(conn, companion.id)
    idle = current.turn_idle_minutes if body.turn_idle_minutes is None else body.turn_idle_minutes
    queue_max = current.queue_max if body.queue_max is None else body.queue_max
    invalid = invalid_turn_fields(idle, queue_max)
    if invalid:
        raise ApiError(
            "invalid_request",
            status_code=400,
            fields=invalid,
            min_minutes=TURN_IDLE_MINUTES.low,
            max_minutes=TURN_IDLE_MINUTES.high,
            min_messages=QUEUE_MAX.low,
            max_messages=QUEUE_MAX.high,
        )
    # Le secret déjà enregistré reste accepté ; un autre doit pouvoir être choisi par
    # l'appelant (ticket 8b109524). Sinon il compte comme absent, comme un slug inconnu :
    # il n'est pas enregistré. Partagé, il ne part que vers ses cibles (faille H4) : refus
    # nommé si la destination du compagnon n'en est pas une.
    saved = current.secret_slug
    if (
        slug
        and await db_application_secret(
            conn, user, slug, saved=saved, target=app_secret_target(companion.id)
        )
        is None
    ):
        slug = None
    settings = CompanionSettings(companion.id, body.client_id.strip(), slug, idle, queue_max)
    accepted = companion.id in await db_list_accepted(conn)
    # Un compagnon accepté le reste : son réglage ne peut pas redevenir incomplet.
    missing = await resolve_missing_fields(conn, companion, settings) if accepted else []
    if missing:
        raise ApiError("invalid_request", status_code=400, fields=missing)
    detail: dict[str, Any] = {
        "client_id": settings.client_id,
        "turn_idle_minutes": settings.turn_idle_minutes,
        "queue_max": settings.queue_max,
    }
    async with audited(conn, user, UPDATED, "companion", companion.id, companion.label, detail):
        await db_save_settings(conn, settings, user.id)
    return await _payload(conn, request, user)


@router.put("/{companion_id}/acceptance")
async def set_acceptance(
    companion_id: str,
    body: AcceptanceBody,
    conn: ConnDep,
    request: Request,
    user: CompanionsWrite,
) -> dict[str, Any]:
    companion = _companion(companion_id)
    if body.accepted:
        missing = await resolve_missing_fields(
            conn, companion, await db_get_settings(conn, companion.id)
        )
        if missing:
            raise ApiError("invalid_request", status_code=400, fields=missing)
    detail = {"accepted": body.accepted}
    async with audited(conn, user, UPDATED, "companion", companion.id, companion.label, detail):
        if body.accepted:
            await db_accept(conn, companion.id, user.id)
        else:
            await db_withdraw(conn, companion.id)
    if not body.accepted:
        # Les conversations en cours ne peuvent plus envoyer de message ; les liaisons
        # de compte des personnes sont gardées (une nouvelle acceptation les retrouve).
        sessions: CompanionSessions = request.app.state.companion_sessions
        await sessions.close_companion(companion.id)
    log.info("companion_acceptance", companion_id=companion.id, accepted=body.accepted)
    return await _payload(conn, request, user)
