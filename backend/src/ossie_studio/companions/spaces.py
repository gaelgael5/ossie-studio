"""L'espace d'une conversation avec un compagnon (ticket b8198b6f, Gael 27/12/2026).

L'espace vient toujours d'ailleurs — du navigateur pour une conversation, de l'agent pour
une écriture — : il n'est jamais cru. Tout passe par ce que la personne voit, relu à chaque
fois : un accès retiré vaut dès la requête suivante, un accès rendu retrouve la conversation,
restée en base."""

from __future__ import annotations

import json
import uuid

import asyncpg

from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.companions import errors
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import ToolRequest
from ossie_studio.mcp_surface.branch import find_space
from ossie_studio.mcp_surface.core import PrimitiveError
from ossie_studio.models import GitSpace, User
from ossie_studio.remarks.service import db_remark_space
from ossie_studio.spaces.service import list_visible_spaces


async def resolve_space(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID | None
) -> GitSpace | None:
    """L'espace de la conversation demandée ; None : aucun espace choisi. Inconnu, supprimé
    ou caché à la personne : `SPACE_NOT_FOUND`, le même refus dans les trois cas."""
    if space_id is None:
        return None
    for space in await list_visible_spaces(conn, user):
        if space.id == space_id:
            return space
    raise CompanionError(errors.SPACE_NOT_FOUND)


def space_context(space: GitSpace | None) -> str:
    """L'espace tel que l'agent le lit en tête de chaque message : le slug, que ses outils
    attendent, et le nom, que la personne emploie."""
    if space is None:
        return "no space selected"
    return f"space {space.slug} (name {json.dumps(space.name, ensure_ascii=False)})"


async def resolve_other_space(
    conn: asyncpg.Connection, user_id: uuid.UUID, space_id: uuid.UUID | None, request: ToolRequest
) -> dict[str, str] | None:
    """L'espace que vise cette écriture, s'il n'est pas celui de la conversation
    (`space_id`) : slug et nom, pour la carte de confirmation. None : c'est le même, ou il
    n'est pas nommé à la personne — un espace qu'elle ne voit pas, que l'outil refusera."""
    user = await db_get_user_by_id(conn, user_id)
    if user is None:
        return None
    try:
        target = await _aimed_space(conn, user, request)
    except CompanionError:
        return None
    if target is None or target.id == space_id:
        return None
    return {"slug": target.slug, "name": target.name}


async def _aimed_space(
    conn: asyncpg.Connection, user: User, request: ToolRequest
) -> GitSpace | None:
    """Une écriture nomme son espace (`space`), ou une remarque, qui appartient au sien."""
    named = request.arguments.get("space")
    if isinstance(named, str):
        try:
            return await find_space(conn, user, named)
        except PrimitiveError:
            return None
    remark = request.arguments.get("remark")
    if isinstance(remark, str):
        try:
            remark_id = uuid.UUID(remark)
        except ValueError:
            return None
        return await resolve_space(conn, user, await db_remark_space(conn, remark_id))
    return None
