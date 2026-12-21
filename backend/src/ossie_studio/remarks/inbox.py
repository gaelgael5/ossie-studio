"""« Mes remarques » et l'enveloppe du menu utilisateur (epic « Remarques », ticket 4).

Une personne **taguée** (une ligne de `remark_recipients`) retrouve ses remarques, tous
espaces confondus. Une remarque est **non lue** pour elle quand elle est ouverte (pas
résolue) et qu'un message écrit par quelqu'un d'autre est arrivé depuis qu'elle l'a
ouverte (`read_at`, NULL : jamais ouverte). Ses propres réponses ne la rendent donc pas
non lue, sans rien écrire de plus à la réponse.

Pas d'envoi d'e-mail : l'enveloppe est un indicateur dans l'application.

Les droits se décident dans l'API (`api/remark_inbox.py`) : chaque remarque n'est
gardée que si la personne prend part sur son espace et son chemin (`may_take_part`).
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import urlencode

import asyncpg

from ossie_studio.mcp_surface.page_links import SPACE_PARAM, document_path

# Le paramètre d'adresse qui ouvre une remarque dans l'onglet « Remarques » de la fiche
# (lu par l'écran, `frontend/src/remarks/RemarksProvider.tsx`).
REMARK_PARAM = "remarque"

OPEN = "open"
RESOLVED = "resolved"
ORPHAN = "orphan"

# Non lue pour `$1` : ouverte, et un message d'un autre est arrivé depuis `read_at`.
UNREAD_SQL = (
    "(r.resolved_at IS NULL AND EXISTS (SELECT 1 FROM remark_messages um "
    "WHERE um.remark_id = r.id AND um.author_id IS DISTINCT FROM $1 "
    "AND (rr.read_at IS NULL OR um.created_at > rr.read_at)))"
)


def remark_state(row: asyncpg.Record) -> str:
    """Ouverte, résolue (ticket 3), ou orpheline (ticket 5, l'objet n'est plus trouvé).
    Une remarque résolue l'est d'abord, même orpheline."""
    if row["resolved_at"] is not None:
        return RESOLVED
    if row.get("orphaned_at") is not None:
        return ORPHAN
    return OPEN


async def db_tagged_unread(conn: asyncpg.Connection, user_id: uuid.UUID) -> list[asyncpg.Record]:
    """Les remarques non lues où la personne est taguée : `id`, `space_id`, `path`."""
    return list(
        await conn.fetch(
            # `UNREAD_SQL` est une constante du module, sans valeur venue de la requête.
            "SELECT r.id, r.space_id, r.path FROM remark_recipients rr "  # noqa: S608
            "JOIN remarks r ON r.id = rr.remark_id "
            f"WHERE rr.user_id = $1 AND {UNREAD_SQL}",
            user_id,
        )
    )


async def db_tagged_remarks(conn: asyncpg.Connection, user_id: uuid.UUID) -> list[asyncpg.Record]:
    """Toutes les remarques où la personne est taguée, la plus récemment active d'abord,
    avec l'espace, le texte (premier message), le nombre de messages et `unread`."""
    return list(
        await conn.fetch(
            "SELECT r.*, s.name AS space_name, rr.read_at, "  # noqa: S608
            f"{UNREAD_SQL} AS unread, "
            "(SELECT count(*) FROM remark_messages m WHERE m.remark_id = r.id) AS message_count, "
            "(SELECT m.body FROM remark_messages m WHERE m.remark_id = r.id "
            " ORDER BY m.created_at, m.id LIMIT 1) AS text "
            "FROM remark_recipients rr JOIN remarks r ON r.id = rr.remark_id "
            "JOIN git_spaces s ON s.id = r.space_id "
            "WHERE rr.user_id = $1 ORDER BY r.last_activity_at DESC, r.id",
            user_id,
        )
    )


async def db_mark_read(conn: asyncpg.Connection, remark_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """La personne a ouvert la remarque : lue jusqu'à maintenant. Sans effet si elle
    n'est pas taguée (l'auteur, ou un lecteur d'une remarque publique)."""
    await conn.execute(
        "UPDATE remark_recipients SET read_at = now() WHERE remark_id = $1 AND user_id = $2",
        remark_id,
        user_id,
    )


async def db_published_objects(
    conn: asyncpg.Connection, targets: list[tuple[uuid.UUID, str]]
) -> dict[tuple[uuid.UUID, str], dict[str, Any]]:
    """Le document que porte chaque fichier visé dans le contenu publié, d'après l'index
    des documents (cache dérivé de Git) : `document_type`, `identity`, `name`. Un fichier
    absent de toute branche publiée (supprimé, pas encore indexé) n'a pas d'entrée."""
    if not targets:
        return {}
    rows = await conn.fetch(
        "SELECT DISTINCT ON (f.path, v.space_id) v.space_id, f.path, c.documents "
        "FROM unnest($1::uuid[], $2::text[]) AS t(space_id, path) "
        "JOIN doc_index_view v ON v.space_id = t.space_id AND v.user_id IS NULL "
        "JOIN doc_index_file f ON f.view_id = v.id AND f.path = t.path "
        "JOIN doc_index_content c ON c.id = f.content_id "
        "ORDER BY f.path, v.space_id, f.updated_at DESC",
        [space_id for space_id, _ in targets],
        [path for _, path in targets],
    )
    found: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
    for row in rows:
        documents = row["documents"]
        if isinstance(documents, str):
            documents = json.loads(documents)
        if documents:
            found[(row["space_id"], row["path"])] = documents[0]
    return found


def object_link(
    space_id: uuid.UUID, remark_id: uuid.UUID, document: dict[str, Any] | None
) -> dict[str, Any] | None:
    """L'objet visé par une remarque : son nom et l'adresse de sa fiche, qui ouvre
    l'espace (`?espace=`) et la remarque dans l'onglet « Remarques » (`?remarque=`).
    None si l'objet n'est plus trouvé ou n'a pas de page : la remarque s'ouvre quand même
    dans « Mes remarques »."""
    if not document:
        return None
    try:
        path = document_path(str(document["document_type"]), dict(document["identity"]))
    except (KeyError, TypeError):
        path = None
    if path is None:
        return None
    params = urlencode({SPACE_PARAM: str(space_id), REMARK_PARAM: str(remark_id)})
    return {
        "name": str(document.get("name") or ""),
        "url": path + ("&" if "?" in path else "?") + params,
    }
