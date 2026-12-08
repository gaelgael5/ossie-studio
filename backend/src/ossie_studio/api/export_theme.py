"""Page « Couleurs des exports » des réglages (Gael, 08/12/2026) : les couleurs des exports
Mermaid, le thème d'Ossie par défaut (`cartographie/export_theme.py`). Lecture :
`settings:read` ; modification et retour au thème d'Ossie : `settings:write`, chaque
changement noté au journal d'audit."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import SettingsRead, SettingsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.cartographie import export_theme
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError

router = APIRouter(prefix="/api/settings/export-theme")

AUDIT_TYPE = "export_theme"


class ThemeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    colors: dict[str, str]


def _payload(changed: dict[str, str]) -> dict[str, Any]:
    return {
        "colors": export_theme.merged(changed),
        "defaults": export_theme.OSSIE_THEME,
        "changed": sorted(changed),
    }


@router.get("/mermaid")
async def get_theme(conn: ConnDep, _user: SettingsRead) -> dict[str, Any]:
    return _payload(await export_theme.db_changed(conn))


@router.put("/mermaid")
async def set_theme(conn: ConnDep, user: SettingsWrite, body: ThemeBody) -> dict[str, Any]:
    try:
        changed = export_theme.check(body.colors)
    except export_theme.ThemeError as exc:
        raise ApiError("export_theme_invalid", status_code=400, fields=exc.fields) from None
    before = await export_theme.db_changed(conn)
    async with audited(conn, user, UPDATED, AUDIT_TYPE, "mermaid", label="mermaid") as entry:
        # L'audit n'admet que des textes ou des listes de textes : « clé=#couleur ».
        entry.detail = {
            "changed": [f"{k}={v}" for k, v in sorted(changed.items())],
            "previous": [f"{k}={v}" for k, v in sorted(before.items())],
        }
        entry.skip = before == changed
        await export_theme.db_set(conn, changed, user.id)
    return _payload(changed)


@router.delete("/mermaid")
async def reset_theme(conn: ConnDep, user: SettingsWrite) -> dict[str, Any]:
    before = await export_theme.db_changed(conn)
    async with audited(conn, user, UPDATED, AUDIT_TYPE, "mermaid", label="mermaid") as entry:
        entry.detail = {"reset": True, "previous": [f"{k}={v}" for k, v in sorted(before.items())]}
        entry.skip = not await export_theme.db_reset(conn)
    return _payload({})
