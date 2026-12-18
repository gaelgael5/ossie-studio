"""Administrateurs d'un espace et droit de le supprimer, accordés par personne (décision
de Gael, ticket 19a24032) : « Il faut ajouter un droit administrateur d'un workspace.
C'est dans ce périmètre que l'on attribue le droit spaces:delete. [...] Pour les autres
il faut que l'admin global ou l'admin du workspace le lui accorde. »

Toutes ces routes exigent `spaces:admin` sur l'espace du chemin (l'administrateur global
le tient partout) et `spaces:read` sur lui. Ce n'est pas `profiles:write`, qui règle les
rattachements d'équipes (`api/space_teams.py`) : ces deux droits ne passent jamais par
un profil. Chaque attribution et chaque retrait sont inscrits au journal d'audit."""

from __future__ import annotations

import uuid
from typing import Literal

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import SpacesAdmin
from ossie_studio.audit.service import CREATED, DELETED, audited
from ossie_studio.authz.catalog import SPACE_PERSONAL_RIGHTS
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.user_rights import (
    LastSpaceAdminError,
    db_find_user_by_email,
    db_grant_space_right,
    db_list_space_user_rights,
    db_revoke_space_right,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/rights")

AUDIT_TYPE = "space_right"


class GrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    right: Literal["spaces:admin", "spaces:delete"]


async def _audit_target(
    conn: ConnDep, space_id: uuid.UUID, user_id: uuid.UUID, email: str, right: str
) -> tuple[str, str, dict[str, object]]:
    """Identifiant, libellé et détail de la ligne : figés, ils restent lisibles après la
    suppression de l'espace ou du compte."""
    space_name = str(await conn.fetchval("SELECT name FROM git_spaces WHERE id = $1", space_id))
    object_id = f"{space_id}:{user_id}:{right}"
    label = f"{space_name} · {email} · {right}"
    detail: dict[str, object] = {
        "space_id": str(space_id),
        "space": space_name,
        "user": email,
        "right": right,
    }
    return object_id, label, detail


@router.get("")
async def list_space_rights(
    conn: ConnDep, _: SpacesAdmin, space_id: uuid.UUID
) -> dict[str, object]:
    return {"rights": await db_list_space_user_rights(conn, space_id)}


@router.post("")
async def grant_space_right(
    conn: ConnDep, user: SpacesAdmin, space_id: uuid.UUID, body: GrantBody
) -> dict[str, object]:
    target = await db_find_user_by_email(conn, body.email)
    if target is None:
        raise ApiError("user_not_found", status_code=404)
    object_id, label, detail = await _audit_target(
        conn, space_id, target["id"], target["email"], body.right
    )
    async with audited(conn, user, CREATED, AUDIT_TYPE, object_id, label, detail) as entry:
        # Déjà tenu : rien n'a changé, pas de ligne.
        entry.skip = not await db_grant_space_right(
            conn, space_id, target["id"], body.right, user.id
        )
    log.info(
        "space_right_granted", space_id=str(space_id), right=body.right, changed=not entry.skip
    )
    return {"rights": await db_list_space_user_rights(conn, space_id)}


@router.delete("/{user_id}/{right}", status_code=204)
async def revoke_space_right(
    conn: ConnDep, user: SpacesAdmin, space_id: uuid.UUID, user_id: uuid.UUID, right: str
) -> None:
    if right not in SPACE_PERSONAL_RIGHTS:
        raise ApiError("not_found", status_code=404)
    email = str(await conn.fetchval("SELECT email FROM users WHERE id = $1", user_id) or "")
    object_id, label, detail = await _audit_target(conn, space_id, user_id, email, right)
    try:
        async with audited(conn, user, DELETED, AUDIT_TYPE, object_id, label, detail):
            if not await db_revoke_space_right(conn, space_id, user_id, right):
                raise ApiError("not_found", status_code=404)
    except LastSpaceAdminError:
        # Un espace garde toujours un administrateur nommé (ticket 3e06da82) : refus sans
        # écriture ni ligne d'audit, la transaction d'`audited` est annulée.
        raise ApiError("space_last_admin", status_code=409) from None
    log.info("space_right_revoked", space_id=str(space_id), right=right)
