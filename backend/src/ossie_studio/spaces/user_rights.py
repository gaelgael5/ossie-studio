"""Droits tenus par personne sur un espace : l'administrer, le supprimer (décision de
Gael, ticket 19a24032 ; table `space_user_rights`, migration 0097).

La lecture qui décide d'un accès est dans `profiles/service.load_capabilities` ; ce
module porte les écritures et les listes que montrent l'écran et la liste des espaces."""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.authz.catalog import SPACE_PERSONAL_RIGHTS


async def db_grant_space_right(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    user_id: uuid.UUID,
    right: str,
    granted_by: uuid.UUID | None,
) -> bool:
    """Accorde le droit ; False s'il était déjà tenu (aucune écriture). L'idempotence
    tient à la clé primaire, pas à une lecture préalable."""
    assert right in SPACE_PERSONAL_RIGHTS
    inserted = await conn.fetchval(
        "INSERT INTO space_user_rights (space_id, user_id, right_key, granted_by) "
        "VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING RETURNING true",
        space_id,
        user_id,
        right,
        granted_by,
    )
    return bool(inserted)


async def db_grant_creator_rights(
    conn: asyncpg.Connection, space_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Le créateur administre l'espace et peut le supprimer dès la création (décision de
    Gael, ticket 19a24032), même s'il est administrateur global : la ligne lui garde ces
    droits s'il cesse de l'être."""
    for right in sorted(SPACE_PERSONAL_RIGHTS):
        await db_grant_space_right(conn, space_id, user_id, right, user_id)


async def db_revoke_space_right(
    conn: asyncpg.Connection, space_id: uuid.UUID, user_id: uuid.UUID, right: str
) -> bool:
    result: str = await conn.execute(
        "DELETE FROM space_user_rights WHERE space_id = $1 AND user_id = $2 AND right_key = $3",
        space_id,
        user_id,
        right,
    )
    return result != "DELETE 0"


async def db_list_space_user_rights(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> list[dict[str, object]]:
    """Les personnes qui tiennent un droit sur l'espace, chacune avec ses droits."""
    rows = await conn.fetch(
        "SELECT u.id, u.email, u.display_name, "
        "array_agg(r.right_key ORDER BY r.right_key) AS rights "
        "FROM space_user_rights r JOIN users u ON u.id = r.user_id "
        "WHERE r.space_id = $1 GROUP BY u.id, u.email, u.display_name ORDER BY u.email",
        space_id,
    )
    return [
        {
            "user_id": str(row["id"]),
            "email": row["email"],
            "display_name": row["display_name"],
            "rights": list(row["rights"]),
        }
        for row in rows
    ]


async def db_personal_rights_by_space(
    conn: asyncpg.Connection, user_id: uuid.UUID
) -> dict[uuid.UUID, set[str]]:
    rows = await conn.fetch(
        "SELECT space_id, right_key FROM space_user_rights WHERE user_id = $1", user_id
    )
    out: dict[uuid.UUID, set[str]] = {}
    for row in rows:
        out.setdefault(row["space_id"], set()).add(row["right_key"])
    return out


async def db_find_user_by_email(conn: asyncpg.Connection, email: str) -> asyncpg.Record | None:
    """La personne désignée par son adresse, sans tenir compte de la casse. Un
    administrateur d'espace n'a pas forcément `users:read` : il désigne par l'adresse,
    sans parcourir la liste des comptes.

    L'index unique `lower(email)` (migration 0094) n'est pas créé sur une base où deux
    adresses ne diffèrent que par la casse : l'adresse exacte l'emporte alors, et deux
    candidats sans adresse exacte ne désignent personne (jamais un compte au hasard)."""
    wanted = email.strip()
    rows = await conn.fetch("SELECT id, email FROM users WHERE lower(email) = lower($1)", wanted)
    exact = [row for row in rows if row["email"] == wanted]
    if exact:
        return exact[0]
    return rows[0] if len(rows) == 1 else None
