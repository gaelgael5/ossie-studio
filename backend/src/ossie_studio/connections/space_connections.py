"""Connexions d'espace (epic 20eafba0, ticket bafcd5de).

Décisions de Gael (17 et 18/12/2026) :

- une connexion d'espace — forge (`connections`), base ou org Salesforce
  (`db_connections`) — appartient à un **espace**, pas à une personne : elle survit au
  départ de qui l'a créée ;
- seuls l'administrateur global et un administrateur de l'espace (`spaces:admin` sur lui)
  la créent, la modifient, changent son secret et la suppriment ;
- qui déclare des sources dans l'espace (`sources:declare` sur lui) la voit et la teste,
  sans jamais voir son secret ;
- **étanchéité** : elle ne sert que dans son espace, pour tout le monde, administrateur
  global compris (`serves_space`).

Son secret lui est propre (`secrets.space_id`) : le serveur le crée avec elle à partir de
la valeur saisie, le remplace quand un administrateur de l'espace en saisit une autre, et
le supprime avec elle ; l'espace supprimé emporte l'une et l'autre (migration 0141). Il
n'est pas dans le coffre, personne ne le choisit pour un autre objet, aucune route ne rend
sa valeur.

Hors de ce module, une connexion d'espace n'existe pas : les lectures de
`connections/service.py` et `databases/service.py` l'ignorent, de sorte qu'aucune source,
surveillance ou page globale ne la trouve par son slug ou son identifiant.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import asyncpg
import structlog

from ossie_studio.models import Connection, DbConnection, GitSpace

log = structlog.get_logger(__name__)

FORGES = "connections"
DATABASES = "db_connections"
TABLES = (FORGES, DATABASES)


def serves_space(connection: Connection | DbConnection, space_id: uuid.UUID) -> bool:
    """La garde unique : cette connexion peut-elle servir dans l'espace `space_id` ?

    Oui pour une connexion de cet espace, et seulement pour elle. La réponse ne dépend de
    personne : l'administrateur global n'ouvre pas une connexion d'espace à un autre espace
    (décision de Gael, 17/12/2026 : « ça doit être étanche »). Les usages (sources, dépôt
    de l'espace, surveillance, imports) l'appellent à chaque fois qu'ils se servent d'une
    connexion, pas seulement au choix.

    Une connexion personnelle déclarée dans l'espace (ticket 88bc0595) n'est pas une
    connexion d'espace : elle a un propriétaire, et seul lui s'en sert. Cette garde exige
    donc l'absence de propriétaire, comme toutes les lectures de ce module."""
    return (
        connection.owner_id is None
        and connection.space_id is not None
        and connection.space_id == space_id
    )


# --- Lectures, toujours dans un espace --------------------------------------------------
#
# Chaque lecture, modification ou suppression d'ici exige `owner_id IS NULL` : une connexion
# personnelle porte aussi l'espace où son propriétaire l'a déclarée (ticket 88bc0595), et
# sans cette condition elle deviendrait une connexion de l'espace pour tout le monde. Seul
# le contrôle du slug (`db_space_slug_exists`) les compte toutes : le slug est unique dans
# l'espace, toutes connexions confondues.


async def db_list_space_connections(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> list[Connection]:
    rows = await conn.fetch(
        "SELECT * FROM connections WHERE space_id = $1 AND owner_id IS NULL ORDER BY label, slug",
        space_id,
    )
    return [Connection.from_row(row) for row in rows]


async def db_list_space_db_connections(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> list[DbConnection]:
    rows = await conn.fetch(
        "SELECT * FROM db_connections WHERE space_id = $1 AND owner_id IS NULL "
        "ORDER BY label, slug",
        space_id,
    )
    return [DbConnection.from_row(row) for row in rows]


async def db_get_space_connection(
    conn: asyncpg.Connection, space_id: uuid.UUID, connection_id: uuid.UUID
) -> Connection | None:
    """La connexion de forge `connection_id` de cet espace ; None pour une connexion
    inconnue comme pour celle d'un autre espace (son existence n'est pas révélée)."""
    row = await conn.fetchrow(
        "SELECT * FROM connections WHERE id = $1 AND space_id = $2 AND owner_id IS NULL",
        connection_id,
        space_id,
    )
    return Connection.from_row(row) if row is not None else None


async def db_space_repo_connection(conn: asyncpg.Connection, space: GitSpace) -> Connection | None:
    """La connexion du dépôt de l'espace (ticket fd8c350e) : une connexion de cet espace,
    jamais celle d'une personne. Toute opération Git du serveur sur le dépôt de l'espace et
    toute vérification de sa surveillance la lisent ici, garde comprise, avant de lire son
    secret. La base le garantit aussi (migration 0143) ; None si elle manque."""
    found = await db_get_space_connection(conn, space.id, space.connection_id)
    return found if found is not None and serves_space(found, space.id) else None


async def db_get_space_db_connection(
    conn: asyncpg.Connection, space_id: uuid.UUID, connection_id: uuid.UUID
) -> DbConnection | None:
    """Comme `db_get_space_connection`, pour une connexion de base ou Salesforce."""
    row = await conn.fetchrow(
        "SELECT * FROM db_connections WHERE id = $1 AND space_id = $2 AND owner_id IS NULL",
        connection_id,
        space_id,
    )
    return DbConnection.from_row(row) if row is not None else None


async def db_space_connection_by_slug(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str
) -> Connection | None:
    """La connexion de forge que cite le slug `slug` dans l'espace `space_id` : celle de
    l'espace, jamais une autre (garde appliquée par la requête et revérifiée)."""
    row = await conn.fetchrow(
        "SELECT * FROM connections WHERE space_id = $1 AND slug = $2 AND owner_id IS NULL",
        space_id,
        slug,
    )
    found = Connection.from_row(row) if row is not None else None
    return found if found is not None and serves_space(found, space_id) else None


async def db_space_db_connection_by_slug(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str
) -> DbConnection | None:
    """Comme `db_space_connection_by_slug`, pour une connexion de base ou Salesforce."""
    row = await conn.fetchrow(
        "SELECT * FROM db_connections WHERE space_id = $1 AND slug = $2 AND owner_id IS NULL",
        space_id,
        slug,
    )
    found = DbConnection.from_row(row) if row is not None else None
    return found if found is not None and serves_space(found, space_id) else None


async def db_space_slug_exists(
    conn: asyncpg.Connection, table: str, space_id: uuid.UUID, slug: str
) -> bool:
    """Le slug est-il déjà pris dans cet espace, par une connexion d'espace ou par une
    connexion personnelle déclarée dans l'espace (ticket 88bc0595 : le slug est la clé de
    citation d'un manifeste) ? Les autres espaces n'y changent rien."""
    assert table in TABLES
    return bool(
        await conn.fetchval(
            f"SELECT 1 FROM {table} WHERE space_id = $1 AND slug = $2",  # noqa: S608 — table fixe
            space_id,
            slug,
        )
    )


async def db_count_space_connections(conn: asyncpg.Connection, space_id: uuid.UUID) -> int:
    """Le nombre de connexions (forges et bases) de l'espace : ce que sa suppression
    emporte, pour le journal d'audit. Les connexions personnelles déclarées dans l'espace
    comptent aussi : elles partent avec lui (`ON DELETE CASCADE`)."""
    value = await conn.fetchval(
        "SELECT (SELECT count(*) FROM connections WHERE space_id = $1) "
        "+ (SELECT count(*) FROM db_connections WHERE space_id = $1)",
        space_id,
    )
    return int(value or 0)


# --- Le secret propre à la connexion -----------------------------------------------------


async def db_create_space_secret(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    *,
    category: str,
    label: str,
    value_encrypted: bytes,
) -> str:
    """Range le secret d'une nouvelle connexion d'espace ; rend son slug, tiré au hasard
    (personne ne le saisit ni ne le voit). À appeler dans la transaction qui crée la
    connexion."""
    slug = f"espace-{uuid.uuid4().hex[:24]}"
    await conn.execute(
        "INSERT INTO secrets (slug, label, category, value_encrypted, space_id) "
        "VALUES ($1, $2, $3, $4, $5)",
        slug,
        label,
        category,
        value_encrypted,
        space_id,
    )
    return slug


async def db_replace_space_secret(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, value_encrypted: bytes
) -> bool:
    """Remplace la valeur du secret d'une connexion de cet espace ; False s'il n'en est
    pas un (un secret du coffre, ou d'un autre espace, n'est jamais touché ici)."""
    result: str = await conn.execute(
        "UPDATE secrets SET value_encrypted = $3, updated_at = now() "
        "WHERE slug = $1 AND space_id = $2",
        slug,
        space_id,
        value_encrypted,
    )
    return result != "UPDATE 0"


async def db_put_space_feed_secret(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    connection: Connection,
    *,
    category: str,
    value_encrypted: bytes,
) -> None:
    """Pose ou remplace le jeton de flux d'une connexion de forge de l'espace (ticket
    fd8c350e) : son second secret, propre à elle comme le premier. À appeler dans la
    transaction qui modifie la connexion."""
    if connection.feed_secret_slug:
        await db_replace_space_secret(conn, space_id, connection.feed_secret_slug, value_encrypted)
        return
    slug = await db_create_space_secret(
        conn, space_id, category=category, label=connection.label, value_encrypted=value_encrypted
    )
    await conn.execute(
        "UPDATE connections SET feed_secret_slug = $3 "
        "WHERE id = $1 AND space_id = $2 AND owner_id IS NULL",
        connection.id,
        space_id,
        slug,
    )


async def db_remove_space_feed_secret(
    conn: asyncpg.Connection, space_id: uuid.UUID, connection: Connection
) -> bool:
    """Retire le jeton de flux de la connexion et supprime son secret ; False s'il n'y en
    avait pas. À appeler dans la transaction qui modifie la connexion."""
    if not connection.feed_secret_slug:
        return False
    await conn.execute(
        "UPDATE connections SET feed_secret_slug = NULL "
        "WHERE id = $1 AND space_id = $2 AND owner_id IS NULL",
        connection.id,
        space_id,
    )
    await conn.execute(
        "DELETE FROM secrets WHERE slug = $1 AND space_id = $2",
        connection.feed_secret_slug,
        space_id,
    )
    return True


# --- Écritures ------------------------------------------------------------------------


async def db_update_space_connection(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    label: str,
    url: str,
    identity: str,
) -> Connection | None:
    """Modifie libellé et adresse d'une connexion de forge de l'espace, DÉJÀ vérifiée
    auprès de la forge par l'appelant : l'état repasse « valide » avec l'identité rendue.
    Le slug et la forge sont figés. Doublon : `asyncpg.UniqueViolationError`."""
    row = await conn.fetchrow(
        "UPDATE connections SET label = $3, url = $4, identity = $5, last_status = 'valid', "
        "last_error_code = NULL, last_checked_at = $6 "
        "WHERE id = $1 AND space_id = $2 AND owner_id IS NULL RETURNING *",
        connection_id,
        space_id,
        label,
        url,
        identity,
        datetime.now(UTC),
    )
    return Connection.from_row(row) if row is not None else None


async def db_update_space_db_connection(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    label: str,
    target: str,
    params: dict[str, object],
    identity: str,
    server_version: str,
) -> DbConnection | None:
    """Modifie libellé et paramètres d'une connexion de base de l'espace, DÉJÀ vérifiée
    par l'appelant. Le slug et le moteur sont figés. Doublon :
    `asyncpg.UniqueViolationError`."""
    row = await conn.fetchrow(
        "UPDATE db_connections SET label = $3, target = $4, params = $5, identity = $6, "
        "server_version = $7, last_status = 'valid', last_error_code = NULL, "
        "last_checked_at = $8 WHERE id = $1 AND space_id = $2 AND owner_id IS NULL RETURNING *",
        connection_id,
        space_id,
        label,
        target,
        params,
        identity,
        server_version,
        datetime.now(UTC),
    )
    return DbConnection.from_row(row) if row is not None else None


async def db_delete_space_connection(
    conn: asyncpg.Connection, table: str, space_id: uuid.UUID, connection_id: uuid.UUID
) -> bool:
    """Supprime la connexion de l'espace, puis ses secrets (le sien et, pour une connexion
    Salesforce, le jeton rangé par le serveur ; pour une forge, son jeton de flux) : ils ne
    servaient qu'à elle. False si l'espace n'a pas cette connexion. À appeler dans une
    transaction."""
    assert table in TABLES
    tokens = (
        ", token_secret_slug" if table == DATABASES else ", feed_secret_slug AS token_secret_slug"
    )
    row = await conn.fetchrow(
        f"DELETE FROM {table} WHERE id = $1 AND space_id = $2 AND owner_id IS NULL "  # noqa: S608
        f"RETURNING secret_slug{tokens}",
        connection_id,
        space_id,
    )
    if row is None:
        return False
    await conn.execute(
        "DELETE FROM secrets WHERE space_id = $1 AND slug = ANY($2::text[])",
        space_id,
        [slug for slug in (row["secret_slug"], row["token_secret_slug"]) if slug],
    )
    log.info("space_connection_deleted", table=table, space_id=str(space_id))
    return True
