"""Adresse publique de l'application, réglée sur la page Réglages > Paramètres (Gael,
03/12/2026 : « bouge ce paramètre dans le menu Réglages / Paramètres » ; elle était sur
la page Inscriptions, ticket 8d42cd94). Elle sert aux liens des mails, à l'URL de retour
OIDC et à la surface MCP : un paramètre général, pas un réglage des inscriptions.

Elle reste rangée dans `signup_settings.public_url` (pas de migration). Elle n'entre pas
dans la table des paramètres entiers (`app_settings`) : c'est un texte, avec sa propre
validation et un effet immédiat sur la configuration en mémoire (`signup/public_url.py`).
Lecture : `settings:read` ; modification : `settings:write`, journalisée.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SettingsRead, SettingsWrite
from ossie_studio.api.signup_settings import _app_url, _public_base, public_url_state
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.signup import public_url
from ossie_studio.signup import settings as service

router = APIRouter(prefix="/api")


class PublicUrlBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Vide : la configuration du serveur (PUBLIC_BASE_URL) décide.
    public_url: str = Field(default="", max_length=300)


async def _state(request: Request, conn: Any) -> dict[str, str]:
    return public_url_state(
        await service.db_get(conn), _public_base(request), public_url.configured(request.app)
    )


@router.get("/public-url")
async def get_public_url(request: Request, conn: ConnDep, _user: SettingsRead) -> dict[str, str]:
    # Réglage enregistré avant qu'on relève l'adresse de l'application : l'administrateur
    # qui ouvre la page la fournit (repli des liens des mails).
    await service.db_heal_app_url(conn, _app_url(request))
    return await _state(request, conn)


@router.put("/public-url")
async def save_public_url(
    request: Request, conn: ConnDep, user: SettingsWrite, body: PublicUrlBody
) -> dict[str, str]:
    value = public_url.normalized(body.public_url)
    if value and not public_url.is_valid(value):
        # Même code de champ qu'avant le déplacement : le front le traduit déjà.
        raise ApiError("invalid_request", status_code=400, fields=["signup_public_url_invalid"])
    before = await service.db_get(conn)
    async with audited(
        conn, user, UPDATED, "app_setting", "public_url", "public_url",
        {"public_url": value, "previous": before.public_url},
    ) as entry:  # fmt: skip
        entry.skip = before.public_url == value
        await service.db_set_public_url(conn, value, user.id)
    # Effet immédiat, sans redémarrage : liens des mails, retour OIDC, surface MCP.
    public_url.apply(request.app, value)
    return await _state(request, conn)
