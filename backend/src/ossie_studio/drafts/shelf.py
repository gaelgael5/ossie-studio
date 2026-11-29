"""Mettre de côté et rappeler ses modifications (epic « Publication par branche
personnelle et pull requests », ticket e1825225).

Décisions de Gael (28 novembre 2026) :
- pendant qu'une publication est en attente, « Publier » est désactivé et « Mettre de
  côté » est actif ;
- après la fusion, la personne **rappelle** ses modifications : la mise de côté est
  recomparée à la nouvelle base ; ce qui y est déjà identique en sort, les conflits se
  règlent avec les outils de fusion existants, le reste redevient son brouillon ;
- publication refusée, fermée ou retirée : le contenu publié revient dans le
  brouillon, avec la mise de côté par-dessus. Rien n'est perdu.

Le brouillon d'une personne dont la publication est en attente est figé : il contient
ce qui a été publié (avec la base de départ), plus ce qu'elle a modifié depuis. Ce
module ne fait que des calculs sur des objets ; l'écriture passe par
`DraftWorkdir.replace_objects` (index des documents tenu à jour) et les fonctions
`db_*` ci-dessous.

Règles retenues :
- **mettre de côté** prend ce qui diffère de « base + publication en attente » : un
  objet publié modifié depuis part dans la mise de côté et le contenu publié revient
  au brouillon ; un objet hors publication part et sort du brouillon. Un objet publié
  que la personne avait retiré de son brouillon y revient (la publication le
  contient). La vue repart ainsi de la base, ou de la base + la branche publiée ;
- mettre de côté deux fois **ajoute** : pour un même chemin, le plus récent l'emporte ;
- au **rappel**, la base retenue d'un objet modifié par-dessus sa publication est le
  blob publié si la publication a été fusionnée (la vue de départ est dans la base),
  sa base Git de départ sinon. Un objet identique à la base du moment sort ; un objet
  dont la base a changé depuis reste au brouillon, signalé « changé côté publié » :
  la fenêtre de fusion existante le règle ;
- au rappel, un objet que la personne a modifié **après** la mise de côté (son
  brouillon diffère du contenu publié) est plus récent : il l'emporte, comme pour deux
  mises de côté de suite, et le rappel le dit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

import asyncpg
import structlog

from ossie_studio.drafts.publications import MERGED
from ossie_studio.drafts.store import DraftObject, git_blob_sha

log = structlog.get_logger(__name__)


def blob_of(content: bytes | None) -> str | None:
    return git_blob_sha(content) if content is not None else None


@dataclass(frozen=True)
class ShelfObject:
    path: str
    base_blob: str | None
    content: bytes | None
    # Modifié par-dessus le contenu de cette publication (alors en attente).
    publication_id: uuid.UUID | None = None
    published_blob: str | None = None


@dataclass(frozen=True)
class Shelf:
    id: uuid.UUID
    count: int
    updated_at: datetime

    def payload(self) -> dict[str, object]:
        return {"count": self.count, "updated_at": self.updated_at.isoformat()}


# --- Calculs ----------------------------------------------------------------------------


@dataclass
class ShelvePlan:
    draft: list[DraftObject]  # le brouillon après la mise de côté
    shelved: list[ShelfObject]


def plan_shelve(
    draft: list[DraftObject], snapshot: list[DraftObject], publication_id: uuid.UUID | None
) -> ShelvePlan:
    """Sépare le brouillon : ce qui reste (le contenu de la publication en attente,
    `snapshot`, vide sans publication) et ce qui part dans la mise de côté."""
    published = {s.path: s for s in snapshot}
    kept: dict[str, DraftObject] = {}
    plan = ShelvePlan(draft=[], shelved=[])
    for obj in draft:
        sent = published.get(obj.path)
        if sent is None:
            plan.shelved.append(ShelfObject(obj.path, obj.base_blob, obj.content))
        elif obj.content == sent.content:
            kept[obj.path] = obj  # tel que publié (base éventuellement réalignée)
        else:
            plan.shelved.append(
                ShelfObject(
                    obj.path, sent.base_blob, obj.content, publication_id, blob_of(sent.content)
                )
            )
    plan.draft = [kept.get(s.path, s) for s in snapshot]
    return plan


@dataclass
class RecallPlan:
    draft: list[DraftObject]
    recalled: list[str] = field(default_factory=list)
    identical: list[str] = field(default_factory=list)
    kept_newer: list[str] = field(default_factory=list)
    changed_upstream: list[str] = field(default_factory=list)

    def payload(self) -> dict[str, object]:
        return {
            "recalled": self.recalled,
            "identical": self.identical,
            "kept_newer": self.kept_newer,
            "changed_upstream": self.changed_upstream,
        }


def plan_recall(
    shelf: list[ShelfObject],
    draft: list[DraftObject],
    statuses: dict[uuid.UUID, str],
    head_blobs: dict[str, str],
) -> RecallPlan:
    """La mise de côté recomparée à la base du moment (`head_blobs` : blob de chaque
    chemin à la tête de la branche, absent = n'y existe pas), par-dessus le brouillon."""
    current = {o.path: o for o in draft}
    plan = RecallPlan(draft=[])
    for obj in shelf:
        mine = current.get(obj.path)
        if mine is not None:
            # Le brouillon tient encore le contenu publié (publication refusée ou
            # retirée) : la mise de côté passe par-dessus, sur la même base. Sinon, il a
            # été modifié après la mise de côté : il est plus récent.
            if obj.publication_id is None or blob_of(mine.content) != obj.published_blob:
                plan.kept_newer.append(obj.path)
                continue
            base = mine.base_blob
        elif obj.publication_id is not None and statuses.get(obj.publication_id) == MERGED:
            base = obj.published_blob
        else:
            base = obj.base_blob
        head = head_blobs.get(obj.path)
        if blob_of(obj.content) == head:
            plan.identical.append(obj.path)
            current.pop(obj.path, None)
            continue
        current[obj.path] = DraftObject(obj.path, base, obj.content)
        plan.recalled.append(obj.path)
        if base != head:
            plan.changed_upstream.append(obj.path)
    plan.draft = sorted(current.values(), key=lambda o: o.path)
    return plan


def plan_merged(draft: list[DraftObject], snapshot: list[DraftObject]) -> list[DraftObject]:
    """Publication fusionnée : ce qui a été publié tel quel sort du brouillon (la base
    le contient, éventuellement corrigé par le relecteur) ; un objet modifié depuis
    reste, avec pour base le blob publié."""
    published = {s.path: s for s in snapshot}
    out: list[DraftObject] = []
    for obj in draft:
        sent = published.get(obj.path)
        if sent is None:
            out.append(obj)
        elif obj.content != sent.content:
            out.append(DraftObject(obj.path, blob_of(sent.content), obj.content))
    return out


def plan_returned(draft: list[DraftObject], snapshot: list[DraftObject]) -> list[DraftObject]:
    """Publication refusée, fermée ou retirée : le contenu publié revient au brouillon
    là où il n'y est plus ; ce que le brouillon tient l'emporte (plus récent)."""
    present = {o.path for o in draft}
    return sorted([*draft, *(s for s in snapshot if s.path not in present)], key=lambda o: o.path)


# --- Stockage ---------------------------------------------------------------------------


async def db_get_shelf(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID
) -> Shelf | None:
    row = await conn.fetchrow(
        "SELECT s.id, s.updated_at, count(o.path) AS count FROM shelves s "
        "LEFT JOIN shelf_objects o ON o.shelf_id = s.id "
        "WHERE s.user_id = $1 AND s.branch_id = $2 GROUP BY s.id",
        user_id,
        branch_id,
    )
    return Shelf(row["id"], row["count"], row["updated_at"]) if row else None


async def db_shelf_objects(conn: asyncpg.Connection, shelf_id: uuid.UUID) -> list[ShelfObject]:
    rows = await conn.fetch(
        "SELECT path, base_blob, content, publication_id, published_blob FROM shelf_objects "
        "WHERE shelf_id = $1 ORDER BY path",
        shelf_id,
    )
    return [
        ShelfObject(
            path=r["path"],
            base_blob=r["base_blob"],
            content=bytes(r["content"]) if r["content"] is not None else None,
            publication_id=r["publication_id"],
            published_blob=r["published_blob"],
        )
        for r in rows
    ]


async def db_add_to_shelf(
    conn: asyncpg.Connection,
    *,
    user_id: uuid.UUID,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    objects: list[ShelfObject],
) -> None:
    """Ajoute à la mise de côté (créée au besoin) ; un chemin déjà mis de côté prend la
    version la plus récente."""
    shelf_id = await conn.fetchval(
        "INSERT INTO shelves (user_id, space_id, branch_id) VALUES ($1, $2, $3) "
        "ON CONFLICT (user_id, branch_id) DO UPDATE SET updated_at = now() RETURNING id",
        user_id,
        space_id,
        branch_id,
    )
    await conn.executemany(
        "INSERT INTO shelf_objects (shelf_id, path, base_blob, content, publication_id, "
        "published_blob) VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT (shelf_id, path) DO UPDATE "
        "SET base_blob = EXCLUDED.base_blob, content = EXCLUDED.content, "
        "publication_id = EXCLUDED.publication_id, published_blob = EXCLUDED.published_blob, "
        "shelved_at = now()",
        [
            (shelf_id, o.path, o.base_blob, o.content, o.publication_id, o.published_blob)
            for o in objects
        ],
    )
    log.info("draft_shelved", shelf_id=str(shelf_id), objects=len(objects))


async def db_delete_shelf(conn: asyncpg.Connection, shelf_id: uuid.UUID) -> None:
    await conn.execute("DELETE FROM shelves WHERE id = $1", shelf_id)
