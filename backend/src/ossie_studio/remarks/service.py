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
from ossie_studio.remarks.policy import (
    REOPENED,
    RESOLVED,
    STATE_OPEN,
    STATE_ORPHAN,
    STATE_RESOLVED,
    VISIBLE_SQL,
    RemarkParties,
    remark_state,
)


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
    object_kinds: list[str] | None = None,
) -> uuid.UUID:
    """Crée la remarque, son premier message (son texte) et ses destinataires, d'un bloc.
    `object_kinds` : les types qui montrent l'objet (`SpaceReading.kinds`)."""
    label = person_label(author)
    async with conn.transaction():
        remark_id: uuid.UUID = await conn.fetchval(
            "INSERT INTO remarks (space_id, path, property_path, visibility, author_id, "
            "author_label, object_kinds) VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
            space_id,
            path,
            property_path,
            visibility,
            author.id,
            label,
            object_kinds,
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
        # `message` : un message écrit ; `resolved` / `reopened` : un message système (la
        # remarque résolue ou rouverte par `author`), sans texte.
        "kind": row["kind"],
        "body": row["body"],
        "created_at": _iso(row["created_at"]),
    }


_SUMMARY_SQL = (
    "SELECT r.*, "
    "(SELECT count(*) FROM remark_messages m WHERE m.remark_id = r.id "
    " AND m.kind = 'message') AS message_count, "
    "(SELECT m.body FROM remark_messages m WHERE m.remark_id = r.id AND m.kind = 'message' "
    " ORDER BY m.created_at, m.id LIMIT 1) AS text, "
    "(SELECT u.display_name FROM users u WHERE u.id = r.resolved_by) AS resolved_by_name, "
    "(SELECT u.email FROM users u WHERE u.id = r.resolved_by) AS resolved_by_email "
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
        # Ticket 5 : orpheline depuis cette date (l'objet n'est plus trouvé dans le contenu
        # publié) ; `state` : `open`, `resolved` ou `orphan` (`remark_state`).
        "orphaned_at": _iso(row["orphaned_at"]),
        "state": remark_state(row),
        # Qui a résolu : None si la remarque est ouverte, ou si le compte a disparu.
        "resolved_by": (
            {
                "id": str(row["resolved_by"]),
                "label": (row["resolved_by_name"] or "").strip() or row["resolved_by_email"],
            }
            if row["resolved_by"] is not None
            else None
        ),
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
    return None if row is None else await _with_messages(conn, row)


async def db_admin_get_remark(
    conn: asyncpg.Connection, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, Any] | None:
    """Pour l'administration de l'espace : la remarque et sa conversation, privée ou non
    (décision de Gael, 22/12/2026) ; None si elle n'est pas dans cet espace."""
    row = await conn.fetchrow(
        _SUMMARY_SQL + "WHERE r.space_id = $1 AND r.id = $2", space_id, remark_id
    )
    return None if row is None else await _with_messages(conn, row)


async def db_admin_list_remarks(
    conn: asyncpg.Connection, space_id: uuid.UUID, state: str, limit: int
) -> list[dict[str, Any]]:
    """Pour l'administration de l'espace : toutes ses remarques dans cet état (`STATE_SQL`),
    privées comprises, la plus récemment active d'abord."""
    rows = await conn.fetch(
        _SUMMARY_SQL + f"WHERE r.space_id = $1 AND {STATE_SQL[state]} "
        "ORDER BY r.last_activity_at DESC, r.id LIMIT $2",
        space_id,
        limit,
    )
    recipients = await _recipients(conn, [row["id"] for row in rows])
    return [_summary(row, recipients.get(row["id"], [])) for row in rows]


async def _with_messages(conn: asyncpg.Connection, row: asyncpg.Record) -> dict[str, Any]:
    remark_id = row["id"]
    recipients = await _recipients(conn, [remark_id])
    messages = await conn.fetch(
        "SELECT * FROM remark_messages WHERE remark_id = $1 ORDER BY created_at, id", remark_id
    )
    return {
        **_summary(row, recipients.get(remark_id, [])),
        "messages": [_message_payload(m) for m in messages],
    }


async def db_parties(conn: asyncpg.Connection, remark_id: uuid.UUID) -> RemarkParties:
    """L'auteur et les destinataires de la remarque, pour `may_resolve`."""
    author_id = await conn.fetchval("SELECT author_id FROM remarks WHERE id = $1", remark_id)
    recipients = await conn.fetch(
        "SELECT user_id FROM remark_recipients WHERE remark_id = $1", remark_id
    )
    return RemarkParties(author_id, frozenset(row["user_id"] for row in recipients))


async def db_set_resolved(
    conn: asyncpg.Connection, remark_id: uuid.UUID, user: User, resolved: bool
) -> bool:
    """Résout (`resolved`) ou rouvre la remarque, et l'inscrit dans la conversation par un
    message système. Rend False, sans rien écrire, si la remarque est déjà dans cet état
    (deux clics, deux onglets). Re-résoudre une remarque rouverte prend la date du jour :
    le délai de purge repart de la dernière résolution."""
    async with conn.transaction():
        if resolved:
            changed = await conn.fetchval(
                "UPDATE remarks SET resolved_at = now(), resolved_by = $2 "
                "WHERE id = $1 AND resolved_at IS NULL RETURNING id",
                remark_id,
                user.id,
            )
        else:
            changed = await conn.fetchval(
                "UPDATE remarks SET resolved_at = NULL, resolved_by = NULL "
                "WHERE id = $1 AND resolved_at IS NOT NULL RETURNING id",
                remark_id,
            )
        if changed is None:
            return False
        created_at = await conn.fetchval(
            "INSERT INTO remark_messages (remark_id, author_id, author_label, kind, body) "
            "VALUES ($1, $2, $3, $4, '') RETURNING created_at",
            remark_id,
            user.id,
            person_label(user),
            RESOLVED if resolved else REOPENED,
        )
        await conn.execute(
            "UPDATE remarks SET last_activity_at = $2 WHERE id = $1", remark_id, created_at
        )
    return True


async def db_purge_resolved_remarks(conn: asyncpg.Connection, days: int) -> int:
    """Supprime définitivement les remarques résolues depuis plus de `days` jours,
    conversation et destinataires compris (cascade). Une remarque ouverte n'est jamais
    touchée ; relancer la purge ne fait rien de plus. Rend le nombre supprimé.

    Chaque remarque purgée laisse une trace (`remark_purges` : identifiant, espace, date,
    rien de son contenu), pour qu'une lecture par identifiant dise « purgée » plutôt
    qu'« introuvable » (ticket 6)."""
    result: str = await conn.execute(
        "WITH purged AS (DELETE FROM remarks WHERE resolved_at IS NOT NULL "
        "AND resolved_at < now() - make_interval(days => $1) RETURNING id, space_id) "
        "INSERT INTO remark_purges (remark_id, space_id) SELECT id, space_id FROM purged "
        "ON CONFLICT DO NOTHING",
        days,
    )
    return int(result.split()[-1])


async def db_purged_remark_space(
    conn: asyncpg.Connection, remark_id: uuid.UUID
) -> uuid.UUID | None:
    """L'espace d'une remarque purgée, d'après sa trace ; None si elle n'a pas été purgée."""
    space_id: uuid.UUID | None = await conn.fetchval(
        "SELECT space_id FROM remark_purges WHERE remark_id = $1", remark_id
    )
    return space_id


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


# L'état d'une remarque, tel que les lectures le filtrent (primitive MCP `list_remarks`),
# même règle que `remark_state` : résolue d'abord, puis orpheline (ticket 5), sinon
# ouverte. `all` : toutes.
STATE_SQL: dict[str, str] = {
    STATE_OPEN: "(r.resolved_at IS NULL AND r.orphaned_at IS NULL)",
    STATE_RESOLVED: "r.resolved_at IS NOT NULL",
    STATE_ORPHAN: "(r.resolved_at IS NULL AND r.orphaned_at IS NOT NULL)",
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
