"""Back-office des compagnons (`/api/admin/companions`, ticket b4ebfb45) : lister les
compagnons du catalogue, régler ce dont chacun a besoin au niveau de l'application,
l'accepter ou le refuser. Lecture : `companions:read` ; le reste : `companions:write`.

Le secret de l'application OAuth se choisit parmi les secrets de sa catégorie (slug),
comme sur la page du serveur de mail : sa valeur n'est jamais reçue ni rendue ici.
Chaque changement est une ligne du journal d'audit, sans clé « secret… ».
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
    CompanionSettings,
    db_get_settings,
    db_list_accepted,
    db_save_settings,
    resolve_missing_fields,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.guard import public_base
from ossie_studio.secretstore.service import db_list_secrets_by_category

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/companions", tags=["companions"])


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(default="", max_length=200)
    secret_slug: str | None = Field(default=None, max_length=200)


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
    }


async def _payload(conn: asyncpg.Connection, request: Request) -> dict[str, Any]:
    accepted = await db_list_accepted(conn)
    secrets = await db_list_secrets_by_category(conn, GITHUB_OAUTH_CATEGORY)
    return {
        "companions": [await _entry(conn, request, c, accepted) for c in CATALOG],
        # Les secrets à choisir : slug et libellé, jamais la valeur.
        "secrets": [{"slug": s.slug, "label": s.label} for s in secrets],
        "secret_category": GITHUB_OAUTH_CATEGORY,
    }


@router.get("")
async def list_companions(conn: ConnDep, request: Request, _user: CompanionsRead) -> dict[str, Any]:
    return await _payload(conn, request)


@router.put("/{companion_id}/settings")
async def save_settings(
    companion_id: str, body: SettingsBody, conn: ConnDep, request: Request, user: CompanionsWrite
) -> dict[str, Any]:
    companion = _companion(companion_id)
    settings = CompanionSettings(
        companion.id, body.client_id.strip(), (body.secret_slug or "").strip() or None
    )
    accepted = companion.id in await db_list_accepted(conn)
    # Un compagnon accepté le reste : son réglage ne peut pas redevenir incomplet.
    missing = await resolve_missing_fields(conn, companion, settings) if accepted else []
    if missing:
        raise ApiError("invalid_request", status_code=400, fields=missing)
    detail = {"client_id": settings.client_id}
    async with audited(conn, user, UPDATED, "companion", companion.id, companion.label, detail):
        await db_save_settings(conn, settings, user.id)
    return await _payload(conn, request)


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
    return await _payload(conn, request)
