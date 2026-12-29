"""Styles de couleur (Gael, 28/12/2026).

- Réglages : la liste se lit avec `settings:read`, s'écrit avec `settings:write`.
- Fiche d'un espace : son administrateur choisit un style parmi ceux des réglages, sans
  avoir besoin du droit de lire les réglages.
- Tout le monde reçoit le style de ses espaces avec leur liste (`GET /api/spaces`).

Chaque changement est noté au journal d'audit, dans la même transaction."""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SettingsRead, SettingsWrite, SpacesAdmin
from ossie_studio.app_settings import color_styles
from ossie_studio.app_settings.color_styles import ColorStyle, ColorStyleError
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.spaces.service import db_get_space, list_visible_spaces

router = APIRouter(prefix="/api/settings/color-styles")
space_router = APIRouter(prefix="/api/spaces/{space_id}/color-style")

AUDIT_TYPE = "color_style"


class StyleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Bornes larges : au-delà d'elles, la requête n'est pas un style ; en deçà, chaque
    # défaut a son message (`color_styles.check`).
    name: str = Field("", max_length=1000)
    bar: str = Field("", max_length=100)
    accent: str = Field("", max_length=100)
    button: str = Field("", max_length=100)


class ChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    style_id: uuid.UUID | None


def _invalid(exc: ColorStyleError) -> ApiError:
    return ApiError("color_style_invalid", status_code=400, fields=exc.fields)


def _not_found() -> ApiError:
    return ApiError("color_style_not_found", status_code=404)


def _checked(body: StyleBody) -> tuple[str, str, str, str]:
    try:
        return color_styles.check(body.name, body.bar, body.accent, body.button)
    except ColorStyleError as exc:
        raise _invalid(exc) from None


async def _listing(conn: asyncpg.Connection, user: User) -> dict[str, Any]:
    """Les styles et les espaces qui les portent. Un espace que la personne ne voit pas est
    compté, jamais nommé : le droit de lire les réglages ne donne pas celui de voir tous
    les espaces."""
    names = {space.id: space.name for space in await list_visible_spaces(conn, user)}
    seen: dict[uuid.UUID, list[str]] = {}
    hidden: dict[uuid.UUID, int] = {}
    for space_id, style in (await color_styles.db_styles_by_space(conn)).items():
        if space_id in names:
            seen.setdefault(style.id, []).append(names[space_id])
        else:
            hidden[style.id] = hidden.get(style.id, 0) + 1
    return {
        "styles": [
            {
                **style.payload(),
                "spaces": sorted(seen.get(style.id, []), key=str.casefold),
                "hidden_spaces": hidden.get(style.id, 0),
            }
            for style in await color_styles.db_list_styles(conn)
        ]
    }


@router.get("")
async def list_styles(conn: ConnDep, user: SettingsRead) -> dict[str, Any]:
    return await _listing(conn, user)


@router.post("", status_code=201)
async def create_style(conn: ConnDep, user: SettingsWrite, body: StyleBody) -> dict[str, str]:
    values = _checked(body)
    try:
        async with audited(conn, user, CREATED, AUDIT_TYPE) as entry:
            style = await color_styles.db_create_style(conn, values, user.id)
            entry.target(style.id, style.name)
            entry.detail = {"colors": style.audit_colors()}
    except ColorStyleError as exc:
        raise _invalid(exc) from None
    return style.payload()


@router.put("/{style_id}")
async def update_style(
    conn: ConnDep, user: SettingsWrite, style_id: uuid.UUID, body: StyleBody
) -> dict[str, str]:
    values = _checked(body)
    try:
        async with audited(conn, user, UPDATED, AUDIT_TYPE, style_id) as entry:
            before = await color_styles.db_get_style(conn, style_id)
            style = await color_styles.db_update_style(conn, style_id, values, user.id)
            if before is None or style is None:
                raise _not_found()
            entry.target(style.id, style.name)
            entry.detail = {"colors": style.audit_colors(), "previous": before.audit_colors()}
            if before.name != style.name:
                entry.detail["previous_name"] = before.name
            entry.skip = before == style
    except ColorStyleError as exc:
        raise _invalid(exc) from None
    return style.payload()


@router.delete("/{style_id}", status_code=204)
async def delete_style(conn: ConnDep, user: SettingsWrite, style_id: uuid.UUID) -> None:
    """Les espaces qui le portent reprennent les couleurs d'Ossie (clé étrangère)."""
    async with audited(conn, user, DELETED, AUDIT_TYPE, style_id) as entry:
        style = await color_styles.db_get_style(conn, style_id)
        if style is None or not await color_styles.db_delete_style(conn, style_id):
            raise _not_found()
        entry.target(style.id, style.name)
        entry.detail = {"colors": style.audit_colors()}


def _choice(styles: list[ColorStyle], current: ColorStyle | None) -> dict[str, Any]:
    return {
        "styles": [style.payload() for style in styles],
        "style_id": str(current.id) if current else None,
    }


@space_router.get("")
async def space_style(conn: ConnDep, _: SpacesAdmin, space_id: uuid.UUID) -> dict[str, Any]:
    if await db_get_space(conn, space_id) is None:
        raise ApiError("space_not_found", status_code=404)
    return _choice(
        await color_styles.db_list_styles(conn), await color_styles.db_space_style(conn, space_id)
    )


@space_router.put("")
async def choose_space_style(
    conn: ConnDep, user: SpacesAdmin, space_id: uuid.UUID, body: ChoiceBody
) -> dict[str, Any]:
    async with audited(conn, user, UPDATED, "space", space_id) as entry:
        space = await db_get_space(conn, space_id)
        if space is None:
            raise ApiError("space_not_found", status_code=404)
        chosen = None
        if body.style_id is not None:
            chosen = await color_styles.db_get_style(conn, body.style_id)
            if chosen is None:
                raise _not_found()
        before = await color_styles.db_space_style(conn, space_id)
        try:
            await color_styles.db_set_space_style(conn, space_id, body.style_id)
        except asyncpg.ForeignKeyViolationError:  # supprimé depuis la lecture ci-dessus
            raise _not_found() from None
        entry.target(space.id, space.name)
        # Vide : les couleurs d'Ossie.
        entry.detail = {
            "color_style": chosen.name if chosen else "",
            "previous_color_style": before.name if before else "",
        }
        entry.skip = (before.id if before else None) == body.style_id
    return _choice(await color_styles.db_list_styles(conn), chosen)
