"""Profils de parsing, sur la page « Réglages » (Gael, 08/12/2026). Lecture : qui lit
les plugins de parsing ou les sources (le formulaire d'une source Git les propose) ;
écriture : `parsing:manage`, comme les paramètres des plugins."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import ParsingManage, require_capability_anywhere
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.parsers.profiles import (
    ProfileError,
    db_create_profile,
    db_delete_profile,
    db_list_profiles,
    db_update_profile,
)

router = APIRouter(prefix="/api/parsing/profiles")

# `sources:read` gagné sur un seul espace suffit (ticket aa688624) : le formulaire d'une
# source en a besoin, et la liste ne révèle rien d'un espace.
ProfilesRead = Annotated[User, Depends(require_capability_anywhere("parsing:read", "sources:read"))]


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field("", max_length=200)
    parsers: list[str] = Field(default_factory=list, max_length=100)


class NewProfileBody(ProfileBody):
    slug: str = Field("", max_length=100)


def _error(exc: ProfileError) -> ApiError:
    return ApiError(exc.code, status_code=exc.status, **exc.detail)


@router.get("")
async def list_profiles(conn: ConnDep, _: ProfilesRead) -> dict[str, Any]:
    return {"profiles": [p.payload() for p in await db_list_profiles(conn)]}


@router.post("", status_code=201)
async def create_profile(conn: ConnDep, _: ParsingManage, body: NewProfileBody) -> dict[str, Any]:
    try:
        profile = await db_create_profile(conn, body.slug.strip(), body.label, body.parsers)
    except ProfileError as exc:
        raise _error(exc) from None
    return profile.payload()


@router.put("/{slug}")
async def update_profile(
    conn: ConnDep, _: ParsingManage, slug: str, body: ProfileBody
) -> dict[str, Any]:
    try:
        profile = await db_update_profile(conn, slug, body.label, body.parsers)
    except ProfileError as exc:
        raise _error(exc) from None
    return profile.payload()


@router.delete("/{slug}", status_code=204)
async def delete_profile(conn: ConnDep, _: ParsingManage, slug: str) -> None:
    try:
        await db_delete_profile(conn, slug)
    except ProfileError as exc:
        raise _error(exc) from None
