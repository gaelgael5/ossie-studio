"""Nom de l'application (Réglages > Paramètres, Gael, 10/12/2026).

Lecture publique, sans session : la barre de l'écran de connexion porte le nom, comme
celle de l'application. Il n'a rien de secret. Modification : `settings:write`, journalisée.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SettingsWrite
from ossie_studio.app_settings import app_title
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError

router = APIRouter(prefix="/api/app-title")


class AppTitleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Vide : le nom par défaut. La borne fine (après resserrement des blancs) est dans
    # `app_title.normalized` ; celle-ci n'arrête qu'un corps démesuré.
    title: str = Field(default="", max_length=1000)


@router.get("")
async def get_app_title(conn: ConnDep) -> dict[str, str]:
    return {"title": await app_title.db_get_title(conn)}


@router.put("")
async def save_app_title(conn: ConnDep, user: SettingsWrite, body: AppTitleBody) -> dict[str, str]:
    value = app_title.normalized(body.title)
    if value is None:
        raise ApiError("invalid_request", status_code=400, fields=["app_title_invalid"])
    before = await app_title.db_get_title(conn)
    async with audited(
        conn, user, UPDATED, "app_setting", "app_title", "app_title",
        {"title": value, "previous": before},
    ) as entry:  # fmt: skip
        entry.skip = before == value
        await app_title.db_set_title(conn, value, user.id)
    return {"title": value}
