"""Page « Inscriptions » (epic « Inscription », ticket 1061cd69) et ce qu'en voit la page
de connexion. Lecture : `settings:read` ; modification : `settings:write`. La route
publique ne rend que deux booléens."""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import SettingsRead, SettingsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.deps import ConnDep
from ossie_studio.authz.catalog import space_write_capabilities
from ossie_studio.errors import ApiError
from ossie_studio.signup import public_url
from ossie_studio.signup import settings as service
from ossie_studio.signup.settings import SignupSettings

router = APIRouter(prefix="/api")


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # L'adresse publique n'est plus réglée ici mais sur la page Paramètres (Gael,
    # 03/12/2026) : route `/api/public-url` (`api/public_url.py`).
    signup_enabled: bool = False
    # « Domaines permis » : remplacé par les configurations d'inscription (ticket
    # 572f1c2e, route `/api/signup/configs`).
    profile_id: uuid.UUID | None = None
    reset_enabled: bool = False
    link_minutes: int = service.DEFAULT_MINUTES


def _public_base(request: Request) -> str:
    """L'adresse effective : celle des Paramètres, sinon PUBLIC_BASE_URL (ticket 8d42cd94)."""
    return str(getattr(request.app.state.settings, "public_base_url", "") or "")


def public_url_state(
    found: SignupSettings, public_base_url: str, configured: str
) -> dict[str, str]:
    """L'adresse publique : celle des Paramètres, celle de la configuration, celle qui sert
    aux liens et d'où elle vient (ticket 8d42cd94). La page Inscriptions la montre en
    lecture ; la page Paramètres la règle."""
    return {
        "public_url": found.public_url,
        "public_url_configured": configured,
        "public_url_effective": public_base_url or found.app_url,
        "public_url_source": "page"
        if found.public_url
        else "config"
        if configured
        else "relevee"
        if found.app_url
        else "none",
    }


async def _payload(
    conn: Any, found: SignupSettings, public_base_url: str, configured: str = ""
) -> dict[str, Any]:
    profiles = await conn.fetch("SELECT id, name, is_admin, capabilities FROM profiles ORDER BY lower(name)")
    offered = await service.offered(conn, found, public_base_url)
    return {
        "signup_enabled": found.signup_enabled,
        "profile_id": str(found.profile_id) if found.profile_id else None,
        "reset_enabled": found.reset_enabled,
        "link_minutes": found.link_minutes,
        **public_url_state(found, public_base_url, configured),
        # Les profils à attribuer : l'administrateur n'en fait pas partie.
        "profiles": [
            {
                "id": str(p["id"]),
                "name": p["name"],
                # Pour l'avertissement de l'écran : ce profil vaut sur tous les espaces.
                "space_writes": space_write_capabilities(p["capabilities"] or []),
            }
            for p in profiles
            if not p["is_admin"]
        ],
        "offered": {
            "signup": offered.signup,
            "reset": offered.reset,
            "suspended": offered.suspended,
        },
    }


@router.get("/signup/settings")
async def get_settings(request: Request, conn: ConnDep, _user: SettingsRead) -> dict[str, Any]:
    # Réglage enregistré avant qu'on relève l'adresse de l'application : l'administrateur
    # qui ouvre la page la fournit (liens des mails).
    await service.db_heal_app_url(conn, _app_url(request))
    return await _payload(
        conn, await service.db_get(conn), _public_base(request), public_url.configured(request.app)
    )


def _app_url(request: Request) -> str:
    """L'adresse de l'application telle que la voit l'administrateur (connecté) :
    l'origine de sa page, à défaut celle de la page d'où vient la requête."""
    for header in ("origin", "referer"):
        parts = urlsplit(request.headers.get(header, ""))
        if parts.scheme in ("http", "https") and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return ""


@router.put("/signup/settings")
async def save_settings(
    request: Request, conn: ConnDep, user: SettingsWrite, body: SettingsBody
) -> dict[str, Any]:
    current = await service.db_get(conn)
    wanted = SignupSettings(
        signup_enabled=body.signup_enabled,
        profile_id=body.profile_id,
        reset_enabled=body.reset_enabled,
        link_minutes=body.link_minutes,
        public_url=current.public_url,
    )
    errors = await service.check(conn, wanted, current)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    detail = {
        "signup_enabled": wanted.signup_enabled,
        "reset_enabled": wanted.reset_enabled,
        "link_minutes": wanted.link_minutes,
    }
    async with audited(
        conn, user, UPDATED, "signup_settings", "inscriptions", "Inscriptions", detail
    ):
        await service.db_save(conn, wanted, user.id, _app_url(request))
    return await _payload(
        conn, await service.db_get(conn), _public_base(request), public_url.configured(request.app)
    )


@router.get("/auth/signup-options")
async def public_options(request: Request, conn: ConnDep) -> dict[str, bool]:
    """Ce que propose la page de connexion, sans être connecté : deux booléens, jamais
    les domaines des configurations d'inscription."""
    offered = await service.offered(conn, None, _public_base(request))
    return {"inscription": offered.signup, "mot_de_passe_oublie": offered.reset}
