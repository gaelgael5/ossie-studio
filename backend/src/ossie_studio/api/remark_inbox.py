"""« Mes remarques » et l'enveloppe du menu utilisateur (epic « Remarques », ticket 4).

Routes :
- `GET /api/me/remarks/unread` : le nombre de remarques non lues où l'on est tagué
  (l'enveloppe ; lu souvent, donc léger) ;
- `GET /api/me/remarks` : les remarques où l'on est tagué, tous espaces confondus, avec
  l'objet visé et l'adresse de sa fiche ;
- `POST /api/spaces/{space_id}/remarks/{remark_id}/read` : la remarque a été ouverte.

Le droit « Remarques » est déclinable par espace : les deux lectures s'ouvrent à qui le
tient sur au moins un espace, et chaque remarque n'est gardée que si la personne lit
l'objet visé, droits par type compris (`remarks/reading.py`, comme l'onglet). Une
personne retirée des destinataires n'a plus de ligne : la remarque ne lui est plus listée.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Depends, Response

from ossie_studio.api.common import require_all_capabilities, require_capability_anywhere
from ossie_studio.api.remarks import sees
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.remarks.inbox import (
    db_mark_read,
    db_published_objects,
    db_tagged_remarks,
    db_tagged_unread,
    object_link,
    remark_state,
)
from ossie_studio.remarks.policy import REMARKS, SPACE_READ
from ossie_studio.remarks.reading import SpaceReading
from ossie_studio.remarks.service import db_get_remark

router = APIRouter()

InboxUser = Annotated[User, Depends(require_capability_anywhere(REMARKS))]
RemarksUser = Annotated[User, Depends(require_all_capabilities(SPACE_READ, REMARKS))]


async def _taking_part(
    conn: asyncpg.Connection, user: User, rows: list[asyncpg.Record]
) -> list[asyncpg.Record]:
    """Les remarques dont la personne lit l'objet visé, ses droits relus une fois par
    espace."""
    caps: dict[uuid.UUID, set[str]] = {}
    readings: dict[uuid.UUID, SpaceReading] = {}
    kept = []
    for row in rows:
        space_id = row["space_id"]
        if space_id not in caps:
            caps[space_id] = await load_capabilities(conn, user, space_id)
            readings[space_id] = SpaceReading(conn, space_id)
        if await readings[space_id].sees(user, caps[space_id], row["path"]):
            kept.append(row)
    return kept


@router.get("/api/me/remarks/unread")
async def my_unread_count(conn: ConnDep, user: InboxUser) -> dict[str, int]:
    rows = await _taking_part(conn, user, await db_tagged_unread(conn, user.id))
    return {"count": len(rows)}


@router.get("/api/me/remarks")
async def my_remarks(conn: ConnDep, user: InboxUser) -> dict[str, object]:
    rows = await _taking_part(conn, user, await db_tagged_remarks(conn, user.id))
    objects = await db_published_objects(conn, [(r["space_id"], r["path"]) for r in rows])
    remarks: list[dict[str, Any]] = []
    for row in rows:
        remarks.append(
            {
                "id": str(row["id"]),
                "space": {"id": str(row["space_id"]), "name": row["space_name"]},
                "path": row["path"],
                "property_path": row["property_path"],
                "visibility": row["visibility"],
                "author": {
                    "id": str(row["author_id"]) if row["author_id"] else None,
                    "label": row["author_label"],
                },
                "created_at": row["created_at"].isoformat(),
                "last_activity_at": row["last_activity_at"].isoformat(),
                "resolved_at": row["resolved_at"].isoformat() if row["resolved_at"] else None,
                "state": remark_state(row),
                "unread": bool(row["unread"]),
                "message_count": row["message_count"],
                "text": row["text"],
                "object": object_link(
                    row["space_id"], row["id"], objects.get((row["space_id"], row["path"]))
                ),
            }
        )
    return {"remarks": remarks, "unread": sum(1 for r in remarks if r["unread"])}


@router.post("/api/spaces/{space_id}/remarks/{remark_id}/read", status_code=204)
async def mark_remark_read(
    conn: ConnDep, user: RemarksUser, space_id: uuid.UUID, remark_id: uuid.UUID
) -> Response:
    """Ouvrir une remarque la marque lue pour la personne. Une remarque qu'elle ne voit
    pas répond 404, comme une remarque inconnue."""
    remark = await db_get_remark(conn, space_id, remark_id, user.id)
    if remark is None or not await sees(conn, user, space_id, str(remark["path"])):
        raise ApiError("remark_not_found", status_code=404)
    await db_mark_read(conn, remark_id, user.id)
    return Response(status_code=204)
