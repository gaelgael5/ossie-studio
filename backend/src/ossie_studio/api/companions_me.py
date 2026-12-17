"""Relier son compte à un compagnon et choisir le profil agent qu'on lui accorde
(ticket 97a9e0c6 ; Gael : « chacun vient avec sa licence. L'agent a les droits que
l'utilisateur laissera dans la partie profil. Il choisit. »).

Toujours pour la personne connectée : aucun paramètre ne désigne un autre compte.
Le jeton GitHub obtenu est chiffré en base et jamais renvoyé au navigateur.

Le flux OAuth (départ, retour) est une suite de navigations du navigateur, pas des
appels JSON : il finit toujours par un retour sur la page personnelle, avec un
message (`companion_linked` ou `companion_error`). Un refus, un abandon ou un compte
sans licence n'enregistre rien.

À côté de la liaison : la personnalisation du compagnon (ticket 89ec7140 ; Gael : « Un
utilisateur choisit un rôle. Dans sa page de personnalisation il voit en lecture seule
le rôle qu'il a choisi et peut ajouter une personnalisation. »). Elle aussi est celle
de la personne connectée, et rien d'autre. Les skills publiques qu'elle coche pour son
compagnon (ticket e79a0079) en font partie : même page, même enregistrement.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlencode

import asyncpg
import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CurrentUser
from ossie_studio.api.companions_admin import callback_url
from ossie_studio.api.oauth import usable_profile, usable_profiles
from ossie_studio.companions import errors
from ossie_studio.companions.catalog import BY_ID, CATALOG, Companion
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.personalization import (
    FIELD_PERSONAL_INSTRUCTIONS_TOO_LONG,
    PERSONAL_INSTRUCTIONS_MAX,
    PersonalizationChange,
    RoleGoneError,
    db_get_personalization,
    db_save_personalization,
)
from ossie_studio.companions.roles import clean_instructions, db_list_roles
from ossie_studio.companions.service import (
    db_delete_link,
    db_ensure_link,
    db_get_link,
    db_save_token,
    db_set_agent_profile,
)
from ossie_studio.companions.sessions import CompanionSessions
from ossie_studio.companions.settings import (
    app_secret_target,
    db_get_settings,
    db_list_accepted,
    resolve_missing_fields,
)
from ossie_studio.companions.skills import SkillError, db_list_public
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.forges.github_copilot import authorize_url, check_copilot_access, exchange_code
from ossie_studio.models import User
from ossie_studio.secretstore.service import resolve_secret_value

log = structlog.get_logger(__name__)

router = APIRouter(tags=["companions"])

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]

# Page personnelle où vit la liaison (« Mes connexions d'agents ») : le volet y renvoie.
PROFILE_PAGE = "/agent-connections"
_FLOW_KEY = "companion_oauth"


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Vide ou absent : aucun profil, donc aucun accès MCP.
    agent_profile_id: str | None = Field(default=None, max_length=64)


def _back(**params: str) -> RedirectResponse:
    return RedirectResponse(f"{PROFILE_PAGE}?{urlencode(params)}", status_code=303)


def _sessions(request: Request) -> CompanionSessions:
    sessions: CompanionSessions = request.app.state.companion_sessions
    return sessions


async def _accepted(conn: asyncpg.Connection, companion_id: str) -> Companion:
    """Seuls les compagnons acceptés en back-office se relient."""
    companion = BY_ID.get(companion_id)
    if companion is None:
        raise CompanionError(errors.COMPANION_UNKNOWN)
    if companion.id not in await db_list_accepted(conn):
        raise CompanionError(errors.COMPANION_NOT_ACCEPTED)
    return companion


# --- Mes compagnons ---------------------------------------------------------------------


async def _entry(
    conn: asyncpg.Connection, crypto: CryptoService, user: User, companion: Companion
) -> dict[str, Any]:
    link = await db_get_link(conn, crypto, user.id, companion.id)
    return {
        "id": companion.id,
        "label": companion.label,
        # Claude (ticket 9ab86ed6) : aucun compte à relier, seulement le profil à accorder.
        "needs_account": companion.needs_account,
        "linked": not companion.needs_account or (link is not None and link.token is not None),
        "provider_login": link.provider_login if link else "",
        "agent_profile_id": str(link.agent_profile_id) if link and link.agent_profile_id else None,
    }


@router.get("/api/me/companions")
async def my_companions(conn: ConnDep, crypto: CryptoDep, user: CurrentUser) -> dict[str, Any]:
    accepted = await db_list_accepted(conn)
    return {
        "companions": [await _entry(conn, crypto, user, c) for c in CATALOG if c.id in accepted],
        # Les mêmes profils que sur l'écran de consentement d'un client MCP : ceux dont
        # au moins une primitive est utilisable par la personne.
        "agent_profiles": await usable_profiles(conn, user),
    }


@router.put("/api/me/companions/{companion_id}/agent-profile")
async def choose_profile(
    companion_id: str,
    body: ProfileBody,
    conn: ConnDep,
    crypto: CryptoDep,
    request: Request,
    user: CurrentUser,
) -> dict[str, Any]:
    """Change le profil accordé : pris en compte dès le prochain appel d'outil du
    compagnon (le résolveur MCP relit la liaison), sans relancer la conversation."""
    try:
        companion = await _accepted(conn, companion_id)
    except CompanionError as exc:
        raise ApiError(exc.code, status_code=404) from exc
    raw = (body.agent_profile_id or "").strip()
    profile_id = (await usable_profile(conn, user, raw)).id if raw else None
    if not companion.needs_account:
        # Pas de compte à relier (Claude, ticket 9ab86ed6) : la liaison qui porte le profil
        # se crée au premier choix, au lieu d'un refus « compte non relié ».
        await db_ensure_link(conn, user.id, companion_id)
    if not await db_set_agent_profile(conn, user.id, companion_id, profile_id):
        raise ApiError(errors.COMPANION_TOKEN_MISSING, status_code=409)
    log.info("companion_profile_chosen", companion_id=companion_id, has_profile=bool(profile_id))
    return await my_companions(conn, crypto, user)


@router.delete("/api/me/companions/{companion_id}", status_code=204)
async def unlink(companion_id: str, conn: ConnDep, request: Request, user: CurrentUser) -> None:
    """Délie : le jeton est supprimé et la session en cours fermée."""
    await db_delete_link(conn, user.id, companion_id)
    await _sessions(request).reset(user.id, companion_id)
    log.info("companion_unlinked", companion_id=companion_id)


# --- Ma personnalisation ----------------------------------------------------------------

PERSONALIZATION = "/api/me/companion-personalization"


class PersonalizationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Un champ absent reste tel qu'il est : changer de rôle ne touche pas aux consignes
    # personnelles, et inversement. `role_id` nul : aucun rôle.
    role_id: uuid.UUID | None = None
    # Borne vérifiée dans la route, pour un refus nommé et traduit (jamais une troncature).
    personal_instructions: str | None = None
    # Les skills publiques cochées (ticket e79a0079) : la liste complète, vide pour n'en
    # garder aucune. Absente ou nulle : elles restent telles qu'elles sont.
    skill_ids: list[uuid.UUID] | None = Field(default=None, max_length=1_000)


async def _personalization(conn: asyncpg.Connection, user: User) -> dict[str, Any]:
    mine = await db_get_personalization(conn, user.id)
    roles = await db_list_roles(conn)
    return {
        # Nul : aucun rôle choisi, ou rôle supprimé par un administrateur — la page
        # invite alors à en choisir un.
        "role_id": str(mine.role_id) if mine.role_id in {r.id for r in roles} else None,
        "personal_instructions": mine.personal_instructions,
        # Le catalogue où choisir, sans restriction par profil. Les consignes d'un rôle
        # se lisent ici, jamais ne s'y modifient ; le nombre de personnes qui l'ont
        # choisi reste une information du back-office.
        "roles": [
            {
                "id": str(r.id),
                "label": r.label,
                "description": r.description,
                "instructions": r.instructions,
            }
            for r in roles
        ],
        # Les skills cochées (ticket e79a0079) : seulement celles qui sont encore
        # publiques — une skill retirée du catalogue n'est plus cochée ni proposée.
        "skill_ids": [str(skill_id) for skill_id in mine.skill_ids],
        # Le catalogue des skills publiques, où cocher : le nom et la description (ce
        # que le compagnon lit pour décider d'utiliser une skill).
        "skills": [
            {"id": str(s.id), "name": s.name, "description": s.description}
            for s in await db_list_public(conn)
        ],
        "limits": {"personal_instructions": PERSONAL_INSTRUCTIONS_MAX},
    }


@router.get(PERSONALIZATION)
async def my_personalization(conn: ConnDep, user: CurrentUser) -> dict[str, Any]:
    return await _personalization(conn, user)


@router.patch(PERSONALIZATION)
async def save_my_personalization(
    body: PersonalizationBody, conn: ConnDep, user: CurrentUser
) -> dict[str, Any]:
    """Choisit un rôle, enregistre ses consignes personnelles, coche ses skills, ou tout
    à la fois. Aucune session en cours n'est fermée ni modifiée : consignes et skills se
    lisent à l'ouverture d'une session, le changement vaut donc pour la prochaine."""
    personal = body.personal_instructions
    if personal is not None:
        personal = clean_instructions(personal)
        if len(personal) > PERSONAL_INSTRUCTIONS_MAX:
            raise ApiError(
                "invalid_request", status_code=400, fields=[FIELD_PERSONAL_INSTRUCTIONS_TOO_LONG]
            )
    change = PersonalizationChange(
        set_role="role_id" in body.model_fields_set,
        role_id=body.role_id,
        personal_instructions=personal,
        skill_ids=tuple(body.skill_ids) if body.skill_ids is not None else None,
    )
    try:
        await db_save_personalization(conn, user.id, change)
    except RoleGoneError:
        # Rôle inconnu, ou supprimé pendant que la page était ouverte : rien n'est écrit.
        raise ApiError("companion_role_not_found", status_code=409) from None
    except SkillError as exc:
        # Skill inconnue, retirée pendant que la page était ouverte, ou simple
        # proposition (même la sienne) : rien n'est écrit non plus.
        raise ApiError(exc.code, status_code=409) from None
    log.info(
        "companion_personalization_saved",
        role_changed=change.set_role,
        has_role=change.role_id is not None,
        instructions_changed=personal is not None,
        skills_changed=change.skill_ids is not None,
    )
    return await _personalization(conn, user)


# --- Flux OAuth -------------------------------------------------------------------------


@router.get("/api/companions/{companion_id}/oauth/start")
async def oauth_start(
    companion_id: str, conn: ConnDep, request: Request, _user: CurrentUser
) -> RedirectResponse:
    try:
        companion = await _accepted(conn, companion_id)
    except CompanionError as exc:
        return _back(companion_error=exc.code)
    if not companion.needs_account:
        # Claude (ticket 9ab86ed6) n'a pas de compte à relier : aucun flux OAuth à lancer.
        return _back(companion_error=errors.COMPANION_UNKNOWN)
    settings = await db_get_settings(conn, companion.id)
    if await resolve_missing_fields(conn, companion, settings):
        return _back(companion_error=errors.COMPANION_NOT_ACCEPTED)
    state = secrets.token_urlsafe(32)
    # État transitoire du flux, dans le cookie de session signé (comme le flux OIDC).
    request.session[_FLOW_KEY] = {"companion_id": companion.id, "state": state}
    url = authorize_url(settings.client_id, callback_url(request, companion.id), state)
    return RedirectResponse(url, status_code=303)


@router.get("/api/companions/{companion_id}/oauth/callback")
async def oauth_callback(
    companion_id: str,
    conn: ConnDep,
    crypto: CryptoDep,
    http: HttpDep,
    request: Request,
    user: CurrentUser,
    code: str = "",
    state: str = "",
    error: str = "",
) -> RedirectResponse:
    flow = request.session.pop(_FLOW_KEY, None)
    # L'état protège contre un retour forgé ou rejoué ; il est consommé dans tous les cas.
    expected = isinstance(flow, dict) and flow.get("companion_id") == companion_id
    if not expected or not state or not secrets.compare_digest(str(flow["state"]), state):
        return _back(companion_error=errors.COMPANION_OAUTH_FAILED)
    if error or not code:
        log.info("companion_oauth_denied", companion_id=companion_id, reason=error or "no_code")
        return _back(companion_error=errors.COMPANION_OAUTH_DENIED)
    try:
        login = await _link(conn, crypto, http, request, user, companion_id, code)
    except CompanionError as exc:
        log.info("companion_link_refused", companion_id=companion_id, code=exc.code)
        return _back(companion_error=exc.code)
    await _sessions(request).reset(user.id, companion_id)
    log.info("companion_linked", companion_id=companion_id)
    return _back(companion_linked=companion_id, login=login)


async def _link(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http: Callable[[], httpx.AsyncClient],
    request: Request,
    user: User,
    companion_id: str,
    code: str,
) -> str:
    """Échange le code, vérifie la licence, puis seulement enregistre le jeton."""
    companion = await _accepted(conn, companion_id)
    settings = await db_get_settings(conn, companion.id)
    if settings.secret_slug is None:
        raise CompanionError(errors.COMPANION_NOT_ACCEPTED)
    # Partagé, le secret de l'application ne part que vers ses cibles (faille H4).
    secret = await resolve_secret_value(
        conn, crypto, settings.secret_slug, target=app_secret_target(companion.id)
    )
    redirect_uri = callback_url(request, companion.id)
    grant = await exchange_code(http, settings.client_id, secret, code, redirect_uri)
    login = await check_copilot_access(http, grant.token)
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=grant.expires_in) if grant.expires_in else None
    # Jeton de renouvellement (ticket b0c3d25b) : gardé seulement avec un jeton d'accès qui
    # expire — sans échéance, il n'y a rien à renouveler. Son échéance, quand GitHub la
    # donne, évite de le présenter une fois mort.
    refresh = grant.refresh_token if expires_at is not None else None
    refresh_expires_at = (
        now + timedelta(seconds=grant.refresh_expires_in)
        if refresh is not None and grant.refresh_expires_in
        else None
    )
    await db_save_token(
        conn,
        crypto,
        user.id,
        companion.id,
        grant.token,
        expires_at,
        login,
        refresh=refresh,
        refresh_expires_at=refresh_expires_at,
    )
    return login
