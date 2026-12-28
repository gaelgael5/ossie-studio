"""Une connexion personnelle est déclarée dans un espace (epic deaa6d1c, ticket 88bc0595).

Décisions de Gael (24/12/2026) : « une connexion appartient à une personne, mais n'est
valable que pour un espace ». La règle vaut pour les forges (`connections`) comme pour les
bases et les orgs Salesforce (`db_connections`) :

- **déclarer** : une personne déclare une connexion personnelle dans un espace où elle a
  `sources:declare` ou `spaces:admin`. L'espace est obligatoire. Un espace inconnu, ou un
  espace où elle n'a pas ces droits, est refusé de la même façon (`SPACE_FORBIDDEN`), sans
  rien écrire ;
- **rattacher** : une connexion personnelle d'avant ce ticket n'a pas d'espace. Elle ne
  sert dans aucune source tant que son propriétaire, ou un administrateur global, ne lui
  en a pas choisi un, une fois, parmi les espaces où le **propriétaire** a ces droits ;
- **slug** : unique dans l'espace, toutes connexions confondues (d'espace et
  personnelles). L'index unique de la base fait foi (migration 0141).

Retirer à une personne ses droits sur l'espace ne supprime pas sa connexion : elle reste
à elle, et l'usage dans une source vérifie ses droits à chaque fois (ticket 7ed258bb).
"""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.models import Connection, DbConnection, GitSpace, User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.service import db_get_space, db_list_spaces

# Les droits sur un espace qui permettent d'y déclarer une connexion personnelle.
DECLARE_RIGHTS = frozenset({"sources:declare", "spaces:admin"})
# Refus unique : espace inconnu, ou sans les droits ci-dessus (son existence n'est pas
# révélée).
SPACE_FORBIDDEN = "connection_space_forbidden"
# Une connexion qui a déjà son espace n'en change pas.
SPACE_ALREADY_SET = "connection_space_already_set"

FORGES = "connections"
DATABASES = "db_connections"
TABLES = (FORGES, DATABASES)


async def can_declare_in(conn: asyncpg.Connection, person: User, space_id: uuid.UUID) -> bool:
    """`person` peut-elle déclarer une connexion personnelle dans cet espace ? Faux pour un
    espace inconnu."""
    if await db_get_space(conn, space_id) is None:
        return False
    return bool(DECLARE_RIGHTS & await load_capabilities(conn, person, space_id))


def parse_space_id(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


async def db_declarable_spaces(conn: asyncpg.Connection, person: User) -> list[GitSpace]:
    """Les espaces où `person` peut déclarer une connexion personnelle, par nom."""
    return [
        space
        for space in await db_list_spaces(conn)
        if DECLARE_RIGHTS & await load_capabilities(conn, person, space.id)
    ]


async def db_attach_space(
    conn: asyncpg.Connection, table: str, connection_id: uuid.UUID, space_id: uuid.UUID
) -> bool:
    """Donne son espace à une connexion personnelle qui n'en a pas ; False si elle en a
    déjà un (ou n'est pas personnelle). Un slug déjà pris dans l'espace, ou un doublon,
    lève `asyncpg.UniqueViolationError` : l'appelant le traduit."""
    assert table in TABLES
    result: str = await conn.execute(
        f"UPDATE {table} SET space_id = $2 "  # noqa: S608 — table fixe
        "WHERE id = $1 AND space_id IS NULL AND owner_id IS NOT NULL",
        connection_id,
        space_id,
    )
    return result != "UPDATE 0"


async def db_owner_labels(
    conn: asyncpg.Connection, owner_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Le nom affiché (ou l'adresse) de chaque propriétaire : ce que voit l'administrateur
    global dans la liste des connexions personnelles de tout le monde."""
    if not owner_ids:
        return {}
    rows = await conn.fetch(
        "SELECT id, COALESCE(NULLIF(display_name, ''), email) AS label FROM users "
        "WHERE id = ANY($1::uuid[])",
        list(owner_ids),
    )
    return {row["id"]: str(row["label"]) for row in rows}


async def db_space_names(
    conn: asyncpg.Connection, space_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not space_ids:
        return {}
    rows = await conn.fetch(
        "SELECT id, name FROM git_spaces WHERE id = ANY($1::uuid[])", list(space_ids)
    )
    return {row["id"]: str(row["name"]) for row in rows}


# --- Une connexion personnelle citée par une source de son espace (ticket 7ed258bb) ------
#
# Ces lectures exigent un propriétaire ET l'espace : une connexion personnelle sans espace,
# ou déclarée dans un autre espace, n'est jamais trouvée. Elles ne remplacent pas les
# lectures « connexions d'espace » (`space_connections.py`), qui restent scellées par
# `owner_id IS NULL` : une source les appelle en plus, et la garde de
# `sources/connection_use.py` contrôle ensuite le propriétaire et l'empreinte.


async def db_personal_forge_in_space(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str
) -> Connection | None:
    row = await conn.fetchrow(
        "SELECT * FROM connections WHERE space_id = $1 AND slug = $2 AND owner_id IS NOT NULL",
        space_id,
        slug,
    )
    return Connection.from_row(row) if row is not None else None


async def db_personal_db_in_space(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str
) -> DbConnection | None:
    row = await conn.fetchrow(
        "SELECT * FROM db_connections WHERE space_id = $1 AND slug = $2 AND owner_id IS NOT NULL",
        space_id,
        slug,
    )
    return DbConnection.from_row(row) if row is not None else None


async def db_list_personal_forges_in_space(
    conn: asyncpg.Connection, space_id: uuid.UUID, owner_id: uuid.UUID | None = None
) -> list[Connection]:
    """Les forges personnelles déclarées dans l'espace ; d'une seule personne avec
    `owner_id`."""
    rows = await conn.fetch(
        "SELECT * FROM connections WHERE space_id = $1 AND owner_id IS NOT NULL "
        "AND ($2::uuid IS NULL OR owner_id = $2) ORDER BY label, slug",
        space_id,
        owner_id,
    )
    return [Connection.from_row(row) for row in rows]


async def db_list_personal_dbs_in_space(
    conn: asyncpg.Connection, space_id: uuid.UUID, owner_id: uuid.UUID | None = None
) -> list[DbConnection]:
    rows = await conn.fetch(
        "SELECT * FROM db_connections WHERE space_id = $1 AND owner_id IS NOT NULL "
        "AND ($2::uuid IS NULL OR owner_id = $2) ORDER BY label, slug",
        space_id,
        owner_id,
    )
    return [DbConnection.from_row(row) for row in rows]


async def db_own_forge_in_space(
    conn: asyncpg.Connection, owner_id: uuid.UUID, space_id: uuid.UUID, connection_id: uuid.UUID
) -> Connection | None:
    """La forge personnelle `connection_id` de `owner_id`, déclarée dans cet espace : ce
    que le formulaire d'une source explore pour son propriétaire, et pour lui seul."""
    row = await conn.fetchrow(
        "SELECT * FROM connections WHERE id = $1 AND space_id = $2 AND owner_id = $3",
        connection_id,
        space_id,
        owner_id,
    )
    return Connection.from_row(row) if row is not None else None


async def db_own_db_in_space(
    conn: asyncpg.Connection, owner_id: uuid.UUID, space_id: uuid.UUID, connection_id: uuid.UUID
) -> DbConnection | None:
    row = await conn.fetchrow(
        "SELECT * FROM db_connections WHERE id = $1 AND space_id = $2 AND owner_id = $3",
        connection_id,
        space_id,
        owner_id,
    )
    return DbConnection.from_row(row) if row is not None else None
