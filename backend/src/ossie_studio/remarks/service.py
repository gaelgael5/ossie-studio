"""Lectures et écritures des remarques en base (tables de la migration 0150).

Aucune fonction ici ne touche l'espace Git : une remarque n'est pas du contenu du modèle.
Les droits se décident dans l'API (`api/remarks.py`) avec `remarks/policy.py` ; les
lectures ne rendent que ce que la personne voit (`VISIBLE_SQL`).
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from ossie_studio.models import User
from ossie_studio.remarks.policy import VISIBLE_SQL


def person_label(user: User) -> str:
    """Le nom montré d'une personne, figé dans la remarque et ses messages."""
    return user.display_name.strip() or user.email


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


async def db_create_remark(
    conn: asyncpg.Connection,
    *,
    space_id: uuid.UUID,
    path: str,
    property_path: str | None,
    visibility: str,
    author: User,
    body: str,
    recipient_ids: list[uuid.UUID],
) -> uuid.UUID:
    """Crée la remarque, son premier message (son texte) et ses destinataires, d'un bloc."""
    label = person_label(author)
    async with conn.transaction():
        remark_id: uuid.UUID = await conn.fetchval(
            "INSERT INTO remarks (space_id, path, property_path, visibility, author_id, "
            "author_label) VALUES ($1, $2, $3, $4, $5, $6) RETURNING id",
            space_id,
            path,
            property_path,
            visibility,
            author.id,
            label,
        )
        await conn.execute(
            "INSERT INTO remark_messages (remark_id, author_id, author_label, body) "
            "VALUES ($1, $2, $3, $4)",
            remark_id,
            author.id,
            label,
            body,
        )
        if recipient_ids:
            await conn.executemany(
                "INSERT INTO remark_recipients (remark_id, user_id) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                [(remark_id, user_id) for user_id in recipient_ids],
            )
    return remark_id


async def db_add_message(
    conn: asyncpg.Connection,
    remark_id: uuid.UUID,
    author: User,
    body: str,
    *,
    agent_label: str | None = None,
) -> dict[str, Any]:
    """Ajoute un message à la conversation et date l'activité de la remarque.
    `agent_label` : le message est écrit par cet agent pour le compte de `author`
    (primitive MCP `reply_remark`) ; absent, par la personne elle-même (l'écran)."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "INSERT INTO remark_messages "
            "(remark_id, author_id, author_label, by_agent, agent_label, body) "
            "VALUES ($1, $2, $3, $4, $5, $6) RETURNING *",
            remark_id,
            author.id,
            person_label(author),
            agent_label is not None,
            agent_label,
            body,
        )
        await conn.execute(
            "UPDATE remarks SET last_activity_at = $2 WHERE id = $1", remark_id, row["created_at"]
        )
    return _message_payload(row)


def _message_payload(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "author": {
            "id": str(row["author_id"]) if row["author_id"] else None,
            "label": row["author_label"],
        },
        "by_agent": row["by_agent"],
        # L'agent qui a écrit pour le compte de l'auteur ; None : l'auteur lui-même.
        "agent_label": row["agent_label"],
        "body": row["body"],
        "created_at": _iso(row["created_at"]),
    }


_SUMMARY_SQL = (
    "SELECT r.*, "
    "(SELECT count(*) FROM remark_messages m WHERE m.remark_id = r.id) AS message_count, "
    "(SELECT m.body FROM remark_messages m WHERE m.remark_id = r.id "
    " ORDER BY m.created_at, m.id LIMIT 1) AS text "
    "FROM remarks r "
)


async def _recipients(
    conn: asyncpg.Connection, remark_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    rows = await conn.fetch(
        "SELECT rr.remark_id, u.id, u.email, u.display_name FROM remark_recipients rr "
        "JOIN users u ON u.id = rr.user_id WHERE rr.remark_id = ANY($1::uuid[]) "
        "ORDER BY rr.added_at, lower(u.email)",
        remark_ids,
    )
    out: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(row["remark_id"], []).append(person_payload(row))
    return out


def person_payload(row: asyncpg.Record) -> dict[str, Any]:
    """Une personne (destinataire, personne proposée) : `id`, `label`, `email`."""
    return {
        "id": str(row["id"]),
        "label": (row["display_name"] or "").strip() or row["email"],
        "email": row["email"],
    }


def _summary(row: asyncpg.Record, recipients: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "space_id": str(row["space_id"]),
        "path": row["path"],
        "property_path": row["property_path"],
        "visibility": row["visibility"],
        "author": {
            "id": str(row["author_id"]) if row["author_id"] else None,
            "label": row["author_label"],
        },
        "created_at": _iso(row["created_at"]),
        "last_activity_at": _iso(row["last_activity_at"]),
        "resolved_at": _iso(row["resolved_at"]),
        "recipients": recipients,
        "message_count": row["message_count"],
        "text": row["text"],
    }


async def db_list_remarks(
    conn: asyncpg.Connection, space_id: uuid.UUID, path: str, user_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Les remarques d'un objet que la personne voit, la plus récemment active d'abord."""
    rows = await conn.fetch(
        _SUMMARY_SQL + f"WHERE {VISIBLE_SQL} AND r.space_id = $2 AND r.path = $3 "
        "ORDER BY r.last_activity_at DESC, r.id",
        user_id,
        space_id,
        path,
    )
    recipients = await _recipients(conn, [row["id"] for row in rows])
    return [_summary(row, recipients.get(row["id"], [])) for row in rows]


async def db_get_remark(
    conn: asyncpg.Connection, space_id: uuid.UUID, remark_id: uuid.UUID, user_id: uuid.UUID
) -> dict[str, Any] | None:
    """La remarque et sa conversation, ou None si elle n'existe pas dans cet espace ou si
    la personne ne la voit pas (les deux cas se confondent : rien n'est révélé)."""
    row = await conn.fetchrow(
        _SUMMARY_SQL + f"WHERE {VISIBLE_SQL} AND r.space_id = $2 AND r.id = $3",
        user_id,
        space_id,
        remark_id,
    )
    if row is None:
        return None
    recipients = await _recipients(conn, [remark_id])
    messages = await conn.fetch(
        "SELECT * FROM remark_messages WHERE remark_id = $1 ORDER BY created_at, id", remark_id
    )
    return {
        **_summary(row, recipients.get(remark_id, [])),
        "messages": [_message_payload(m) for m in messages],
    }


async def db_users_by_email(conn: asyncpg.Connection, emails: list[str]) -> list[asyncpg.Record]:
    """Les comptes actifs dont l'adresse est dans `emails` (casse ignorée), dans l'ordre
    de `emails`."""
    if not emails:
        return []
    rows = await conn.fetch(
        "SELECT id, email, display_name FROM users "
        "WHERE lower(email) = ANY($1::text[]) AND disabled_at IS NULL",
        [e.lower() for e in emails],
    )
    by_email = {row["email"].lower(): row for row in rows}
    return [by_email[e.lower()] for e in emails if e.lower() in by_email]


async def db_users_by_id(
    conn: asyncpg.Connection, user_ids: list[uuid.UUID]
) -> list[asyncpg.Record]:
    rows = await conn.fetch(
        "SELECT id, email, display_name FROM users "
        "WHERE id = ANY($1::uuid[]) AND disabled_at IS NULL ORDER BY lower(email)",
        user_ids,
    )
    return list(rows)


# L'état d'une remarque, tel que les lectures le filtrent (primitive MCP `list_remarks`).
# `all` : toutes. L'état « orpheline » (ticket 5) s'ajoutera ici.
STATE_SQL: dict[str, str] = {
    "open": "r.resolved_at IS NULL",
    "resolved": "r.resolved_at IS NOT NULL",
    "all": "TRUE",
}


async def db_find_remarks(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    space_ids: list[uuid.UUID],
    *,
    path: str | None,
    state: str,
    tagged: bool,
) -> list[asyncpg.Record]:
    """Les remarques que la personne voit (`VISIBLE_SQL`) dans ces espaces, la plus
    récemment active d'abord : `id`, `space_id`, `path` seulement, pour que l'appelant
    écarte celles dont il ne voit pas le domaine avant d'en lire le résumé
    (`db_remark_summaries`). `tagged` : seulement celles où la personne est destinataire."""
    clauses = [VISIBLE_SQL, "r.space_id = ANY($2::uuid[])", STATE_SQL[state]]
    params: list[Any] = [user_id, space_ids]
    if path is not None:
        params.append(path)
        clauses.append(f"r.path = ${len(params)}")
    if tagged:
        clauses.append(
            "EXISTS (SELECT 1 FROM remark_recipients t WHERE t.remark_id = r.id AND t.user_id = $1)"
        )
    # Les clauses sont des constantes de ce module ; les valeurs passent en paramètres.
    sql = "SELECT r.id, r.space_id, r.path FROM remarks r WHERE " + " AND ".join(clauses)  # noqa: S608
    return list(await conn.fetch(sql + " ORDER BY r.last_activity_at DESC, r.id", *params))


async def db_remark_summaries(
    conn: asyncpg.Connection, remark_ids: list[uuid.UUID]
) -> list[dict[str, Any]]:
    """Les résumés de ces remarques, dans l'ordre de `remark_ids`. La visibilité a été
    décidée avant (`db_find_remarks`)."""
    rows = await conn.fetch(_SUMMARY_SQL + "WHERE r.id = ANY($1::uuid[])", remark_ids)
    recipients = await _recipients(conn, remark_ids)
    by_id = {row["id"]: _summary(row, recipients.get(row["id"], [])) for row in rows}
    return [by_id[i] for i in remark_ids if i in by_id]


async def db_remark_space(conn: asyncpg.Connection, remark_id: uuid.UUID) -> uuid.UUID | None:
    """L'espace d'une remarque, quelle que soit sa visibilité (pour en lire les droits) ;
    None si elle n'existe pas."""
    space_id: uuid.UUID | None = await conn.fetchval(
        "SELECT space_id FROM remarks WHERE id = $1", remark_id
    )
    return space_id
