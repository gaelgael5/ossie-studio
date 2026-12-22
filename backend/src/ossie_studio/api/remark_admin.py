"""L'administration des remarques d'un espace (epic « Remarques », ticket 5), dans la page
« Réglages » : les remarques de l'espace, orphelines comprises, et le geste de les résoudre.

Décisions de Gael (22/12/2026) :
- réservé à qui administre l'espace (`spaces:admin`, droit tenu par personne sur lui) ;
  le droit « Remarques » n'est pas exigé ;
- l'administrateur lit tout, remarques privées comprises ;
- il peut résoudre une remarque (orpheline, abandonnée) : le geste s'inscrit dans la
  conversation comme une résolution ordinaire, à son nom. Il ne rouvre pas : rouvrir reste
  à l'auteur et aux personnes taguées.

Routes, sous `/api/spaces/{space_id}/remarks-admin` :
- `GET ?state=` : les remarques de l'espace (`open`, `orphan`, `resolved`, `all`) ;
- `GET /{id}` : la remarque et sa conversation ;
- `POST /{id}/resolve` : la résoudre (sans effet si elle l'est déjà).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Query

from ossie_studio.api.common import require_all_capabilities
from ossie_studio.authz.catalog import SPACE_ADMIN
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.remarks.service import (
    STATE_SQL,
    db_admin_get_remark,
    db_admin_list_remarks,
    db_set_resolved,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/remarks-admin")

AdminUser = Annotated[User, Depends(require_all_capabilities(SPACE_ADMIN))]

# Une page d'administration, pas un export : au-delà, l'écran le dit.
LIST_LIMIT = 500


@router.get("")
async def list_space_remarks(
    conn: ConnDep,
    _user: AdminUser,
    space_id: uuid.UUID,
    state: str = Query("all", pattern="^(" + "|".join(STATE_SQL) + ")$"),
) -> dict[str, object]:
    remarks = await db_admin_list_remarks(conn, space_id, state, LIST_LIMIT + 1)
    return {"remarks": remarks[:LIST_LIMIT], "truncated": len(remarks) > LIST_LIMIT}


async def _remark(conn: ConnDep, space_id: uuid.UUID, remark_id: uuid.UUID) -> dict[str, Any]:
    remark = await db_admin_get_remark(conn, space_id, remark_id)
    if remark is None:
        raise ApiError("remark_not_found", status_code=404)
    return remark


@router.get("/{remark_id}")
async def get_space_remark(
    conn: ConnDep, _user: AdminUser, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, Any]:
    return await _remark(conn, space_id, remark_id)


@router.post("/{remark_id}/resolve")
async def resolve_space_remark(
    conn: ConnDep, user: AdminUser, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, Any]:
    await _remark(conn, space_id, remark_id)
    if await db_set_resolved(conn, remark_id, user, True):
        log.info("remark_resolved_by_admin", remark_id=str(remark_id), space_id=str(space_id))
    return await _remark(conn, space_id, remark_id)
