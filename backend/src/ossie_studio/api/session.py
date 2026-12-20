from __future__ import annotations

import structlog
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import user_payload
from ossie_studio.auth.forms import parse_credentials
from ossie_studio.auth.login_guard import LoginBusyError, LoginGuard
from ossie_studio.auth.service import (
    BootstrapConflictError,
    db_count_users,
    db_get_user_by_email,
    resolve_bootstrap_admin,
    resolve_login,
)
from ossie_studio.auth.sessions import close_session, open_session
from ossie_studio.client_address import client_ip
from ossie_studio.deps import ConnDep, bootstrap_is_done, get_current_user
from ossie_studio.errors import ApiError
from ossie_studio.models import OidcConnector
from ossie_studio.oidc.forms import email_domain
from ossie_studio.oidc.service import db_connectors_for_domain, db_list_unrouted_connectors
from ossie_studio.profiles.service import is_admin, load_capabilities, load_capabilities_by_space
from ossie_studio.users.service import (
    LEGACY_CULTURES,
    SUPPORTED_CULTURES,
    culture_of,
    db_set_language,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api")


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = ""
    password: str = ""


class EmailBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = ""


class LanguageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: str = ""


class CultureBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    culture: str = ""


@router.get("/session")
async def session_state(request: Request, conn: ConnDep) -> dict[str, object]:
    """État d'amorçage et d'authentification, pour le routage côté SPA."""
    user = await get_current_user(request, conn)
    bootstrap_done = await bootstrap_is_done(request.app)
    capabilities = sorted(await load_capabilities(conn, user)) if user is not None else []
    # Capacités gagnées sur au moins un espace par rattachement d'équipe : le menu
    # montre « Espaces » à qui n'a ce droit que par une équipe.
    space_capabilities: set[str] = set()
    if user is not None:
        for caps in (await load_capabilities_by_space(conn, user.id)).values():
            space_capabilities |= caps
    # Culture enregistrée sur le compte (ticket 27392178) et la langue qui s'en déduit ;
    # une ancienne langue (`fr`, `en`) se relit comme sa culture ; une valeur inconnue → ""
    # (l'interface garde alors celle du navigateur).
    culture = culture_of(user.language) if user is not None else ""
    return {
        "bootstrap_required": not bootstrap_done,
        "authenticated": user is not None,
        "user": user_payload(user) if user is not None else None,
        "capabilities": capabilities,
        "space_capabilities": sorted(space_capabilities),
        # Ce qui n'est ouvert qu'aux administrateurs (journal du compagnon, 08/12/2026).
        "is_admin": await is_admin(conn, user) if user is not None else False,
        "culture": culture,
        "language": culture.split("-")[0] if culture else "",
    }


@router.put("/session/language")
async def set_language(request: Request, conn: ConnDep, body: LanguageBody) -> dict[str, bool]:
    # Un utilisateur ne modifie que la langue de SON compte (celui de la session).
    user = await get_current_user(request, conn)
    if user is None:
        raise ApiError("unauthenticated", status_code=401)
    # Ancienne route (avant le ticket 27392178) : la langue devient sa culture.
    if body.language not in LEGACY_CULTURES:
        raise ApiError("invalid_request", status_code=400, fields=["language_invalid"])
    await db_set_language(conn, user.id, LEGACY_CULTURES[body.language])
    return {"ok": True}


@router.put("/session/culture")
async def set_culture(request: Request, conn: ConnDep, body: CultureBody) -> dict[str, bool]:
    """Enregistre la culture du compte de la session (ticket 27392178)."""
    user = await get_current_user(request, conn)
    if user is None:
        raise ApiError("unauthenticated", status_code=401)
    if body.culture not in SUPPORTED_CULTURES:
        raise ApiError("invalid_request", status_code=400, fields=["culture_invalid"])
    await db_set_language(conn, user.id, body.culture)
    return {"ok": True}


@router.post("/setup")
async def setup(request: Request, conn: ConnDep, body: Credentials) -> dict[str, object]:
    # Dès qu'un compte existe, l'amorçage n'est plus possible.
    if await db_count_users(conn) > 0:
        raise ApiError("admin_already_exists", status_code=409)
    form = parse_credentials(body.email, body.password)
    if form.errors:
        raise ApiError("invalid_request", status_code=400, fields=form.errors)
    try:
        user = await resolve_bootstrap_admin(conn, form.email, form.password)
    except BootstrapConflictError:
        raise ApiError("admin_already_exists", status_code=409) from None
    request.app.state.bootstrap_done = True
    open_session(request, user.id)
    return {"user": user_payload(user)}


def _refuse_if_throttled(guard: LoginGuard, email: str, client: str) -> None:
    seconds = guard.retry_after(email, client)
    if seconds is not None:
        log.warning(
            "login_throttled", email=guard.key(email)[:320], client=client, retry_after=seconds
        )
        raise ApiError("login_throttled", status_code=429, seconds=seconds)


@router.post("/login")
async def login(request: Request, body: Credentials) -> dict[str, object]:
    """Connexion par mot de passe, derrière la garde du ticket c47365dc : pas de
    connexion à la base tenue pendant le calcul argon2 (d'où l'absence de `ConnDep`),
    calculs simultanés bornés, essais limités par compte et par adresse IP du client,
    chaque échec journalisé (sans le mot de passe)."""
    guard: LoginGuard = request.app.state.login_guard
    email = body.email.strip()
    client = client_ip(request)
    _refuse_if_throttled(guard, email, client)
    try:
        async with guard.verifying():
            # Revu une fois la place obtenue : les essais qui attendaient pendant les
            # échecs précédents ne passent pas.
            _refuse_if_throttled(guard, email, client)
            user = await resolve_login(request.app.state.pool, email, body.password)
    except LoginBusyError:
        log.warning("login_busy")
        raise ApiError("login_busy", status_code=429) from None
    if user is None:
        failures = guard.record_failure(email, client)
        log.warning(
            "login_failed",
            email=guard.key(email)[:320],
            client=client,
            failures=failures,
        )
        raise ApiError("invalid_credentials", status_code=401)
    guard.record_success(email)
    open_session(request, user.id)
    log.info("login_succeeded", user_id=str(user.id))
    return {"user": user_payload(user)}


@router.post("/logout")
async def logout(request: Request, conn: ConnDep) -> dict[str, bool]:
    """Ferme la session côté serveur (ticket M2) : une copie du cookie n'est plus reconnue."""
    await close_session(request, conn)
    return {"ok": True}


@router.get("/auth/connectors")
async def public_connectors(conn: ConnDep) -> list[dict[str, str]]:
    """Connecteurs proposés sur l'écran de connexion : libellé seulement, jamais de
    secret, et jamais un connecteur qui a un domaine (ticket 4cdd787d : il se choisit
    par l'adresse saisie, jamais dans la liste)."""
    connectors = await db_list_unrouted_connectors(conn)
    return [_public(c) for c in connectors]


def _public(c: OidcConnector) -> dict[str, str]:
    return {"id": str(c.id), "label": c.label, "prompt": c.login_prompt}


@router.post("/auth/login/analyze")
async def analyze_login_email(conn: ConnDep, body: EmailBody) -> dict[str, object]:
    """Premier temps de la connexion (ticket 145b1414) : d'après l'email, dire à
    l'écran quoi demander ensuite.

    - domaine inconnu → « password », que le compte existe ou non : l'écran ne
      doit pas révéler qui a un compte (l'erreur reste générique à la saisie du
      mot de passe) ; avec la liste des connecteurs SANS domaine (ticket 4cdd787d),
      la même pour toutes les adresses ;
    - domaine d'un connecteur, compte sans mot de passe local → « oidc » ;
    - domaine d'un connecteur ET compte avec mot de passe local (ex. le premier
      administrateur) → « password_oidc » : formulaire du mot de passe, avec les
      phrases des connecteurs dessous.

    Écart assumé, décidé par Gael : dans un domaine fédéré, la réponse distingue
    les comptes qui ont un mot de passe local. Ce sont des comptes de secours,
    rares, et la connexion par mot de passe garde son temps constant.
    """
    connectors = await db_connectors_for_domain(conn, email_domain(body.email))
    if not connectors:
        listed = await db_list_unrouted_connectors(conn)
        return {"next": "password", "connectors": [_public(c) for c in listed]}
    user = await db_get_user_by_email(conn, body.email.strip())
    has_password = user is not None and bool(user.password_hash)
    return {
        "next": "password_oidc" if has_password else "oidc",
        "connectors": [_public(c) for c in connectors],
    }
