from __future__ import annotations

import uuid
from datetime import UTC, datetime

import asyncpg
import structlog

from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.forges.base import ForgeIdentity
from ossie_studio.models import Connection
from ossie_studio.secretstore.service import db_get_secret, decrypt_secret
from ossie_studio.slugs import slugify

log = structlog.get_logger(__name__)


class ConnectionDuplicateError(Exception):
    """Une connexion existe déjà sur cette forge, cette URL et cette identité."""


class ConnectionSlugTakenError(Exception):
    """Le slug saisi désigne déjà une autre connexion."""


class ConnectionNotFoundError(Exception):
    pass


# Les lectures de ce module ne voient pas les connexions d'espace (ticket bafcd5de) : elles
# servent les connexions personnelles et de l'application. Une connexion d'espace ne se lit
# que par `connections/space_connections.py`, dans son espace : hors de lui, elle n'existe
# pas. Une connexion personnelle porte aussi un espace (ticket 88bc0595) : ce qui distingue
# une connexion d'espace est l'absence de propriétaire, d'où la condition `NOT_SPACE`.
NOT_SPACE = "(space_id IS NULL OR owner_id IS NOT NULL)"


async def db_list_connections(conn: asyncpg.Connection) -> list[Connection]:
    rows = await conn.fetch(
        f"SELECT * FROM connections WHERE {NOT_SPACE} ORDER BY label"  # noqa: S608
    )
    return [Connection.from_row(row) for row in rows]


async def db_get_connection(
    conn: asyncpg.Connection, connection_id: uuid.UUID
) -> Connection | None:
    row = await conn.fetchrow(
        f"SELECT * FROM connections WHERE id = $1 AND {NOT_SPACE}",  # noqa: S608
        connection_id,
    )
    return Connection.from_row(row) if row is not None else None


async def db_get_connection_by_slug(conn: asyncpg.Connection, slug: str) -> Connection | None:
    """La connexion sans espace (de l'application, ou personnelle à rattacher) de ce slug :
    le slug n'est unique qu'entre elles."""
    row = await conn.fetchrow(
        "SELECT * FROM connections WHERE slug = $1 AND space_id IS NULL", slug
    )
    return Connection.from_row(row) if row is not None else None


async def db_connection_slug_exists(
    conn: asyncpg.Connection, slug: str, space_id: uuid.UUID | None
) -> bool:
    """Le slug est-il pris parmi les connexions de l'espace `space_id`, toutes confondues
    (d'espace et personnelles, ticket 88bc0595), ou parmi celles sans espace (None) ?"""
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM connections WHERE slug = $1 AND space_id IS NOT DISTINCT FROM $2",
            slug,
            space_id,
        )
    )


async def _free_connection_slug(
    conn: asyncpg.Connection, base: str, space_id: uuid.UUID | None = None
) -> str:
    """Rend un slug libre, en suffixant d'un compteur au besoin : parmi les connexions de
    l'espace `space_id`, ou parmi celles qui ne sont à aucun espace."""
    slug = base
    counter = 2
    while await conn.fetchval(
        "SELECT 1 FROM connections WHERE slug = $1 AND space_id IS NOT DISTINCT FROM $2",
        slug,
        space_id,
    ):
        slug = f"{base}-{counter}"
        counter += 1
    return slug


async def db_create_connection(
    conn: asyncpg.Connection,
    *,
    label: str,
    forge: str,
    url: str,
    secret_slug: str,
    identity: ForgeIdentity,
    slug: str = "",
    owner_id: uuid.UUID | None = None,
    space_id: uuid.UUID | None = None,
    connection_id: uuid.UUID | None = None,
) -> Connection:
    """Enregistre la connexion, qui désigne un secret existant par son slug (de
    la catégorie de la forge). La valeur du jeton n'est jamais touchée ici : elle
    vit dans la table des secrets. Doublon (forge, url, identité) → rien n'est
    écrit. La clé étrangère garantit que le secret existe. `space_id` : connexion
    d'espace (`connections/space_connections.py`), sans propriétaire. `connection_id` :
    l'identifiant déjà promis à l'espace qui la cite comme connexion de dépôt (ticket
    fd8c350e) ; tiré par la base sinon."""
    # Slug saisi : pris tel quel (déjà validé et vérifié libre par l'appelant ;
    # une course est rattrapée par l'index unique). Absent : déduit du libellé
    # et rendu libre par suffixe — compatibilité des appels sans slug.
    if not slug:
        slug = await _free_connection_slug(conn, slugify(label, fallback="connexion"), space_id)
    try:
        row = await conn.fetchrow(
            "INSERT INTO connections (id, label, slug, forge, url, secret_slug, identity, "
            "last_status, last_checked_at, owner_id, space_id) "
            "VALUES (COALESCE($10, gen_random_uuid()), $1, $2, $3, $4, $5, $6, 'valid', $7, "
            "$8, $9) RETURNING *",
            label,
            slug,
            forge,
            url,
            secret_slug,
            identity.username,
            datetime.now(UTC),
            owner_id,
            space_id,
            connection_id,
        )
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name in ("uq_connection_slug", "uq_space_connection_slug"):
            raise ConnectionSlugTakenError from exc
        raise ConnectionDuplicateError from exc
    log.info("connection_created", forge=forge, identity=identity.username)
    return Connection.from_row(row)


async def db_update_connection(
    conn: asyncpg.Connection,
    connection_id: uuid.UUID,
    *,
    label: str,
    url: str,
    secret_slug: str,
    identity: ForgeIdentity,
) -> Connection | None:
    """Modifie libellé, URL et jeton d'une connexion DÉJÀ vérifiée auprès de la
    forge par l'appelant. Le slug et la forge sont figés (le slug est une
    référence stable ; changer de forge, c'est une autre connexion). L'état
    repasse « valide » avec l'identité rendue par la vérification."""
    try:
        row = await conn.fetchrow(
            "UPDATE connections SET label = $2, url = $3, secret_slug = $4, identity = $5, "  # noqa: S608
            "last_status = 'valid', last_error_code = NULL, last_checked_at = $6 "
            f"WHERE id = $1 AND {NOT_SPACE} RETURNING *",
            connection_id,
            label,
            url,
            secret_slug,
            identity.username,
            datetime.now(UTC),
        )
    except asyncpg.UniqueViolationError as exc:
        raise ConnectionDuplicateError from exc
    if row is None:
        return None
    log.info("connection_updated", forge=row["forge"], identity=identity.username)
    return Connection.from_row(row)


async def db_update_connection_status(
    conn: asyncpg.Connection,
    connection_id: uuid.UUID,
    *,
    status: str,
    identity: str | None,
    error_code: str | None,
) -> None:
    await conn.execute(
        "UPDATE connections SET last_status = $2, last_error_code = $3, "
        "identity = COALESCE($4, identity), last_checked_at = $5 WHERE id = $1",
        connection_id,
        status,
        error_code,
        identity,
        datetime.now(UTC),
    )


async def db_delete_connection(conn: asyncpg.Connection, connection_id: uuid.UUID) -> str | None:
    """Supprime la seule connexion ; rend le slug de son secret (pour que
    l'appelant décide s'il faut aussi le supprimer). None si elle n'existe pas.
    Le secret n'est jamais supprimé ici."""
    connection = await db_get_connection(conn, connection_id)
    if connection is None:
        return None
    await conn.execute("DELETE FROM connections WHERE id = $1", connection_id)
    log.info("connection_deleted", forge=connection.forge)
    return connection.secret_slug


async def resolve_connection_token(
    conn: asyncpg.Connection, crypto: CryptoService, connection: Connection
) -> SecretValue:
    """Le jeton de la connexion, pour l'envoyer à sa forge. Toutes les voies vers la forge
    passent ici (listes, sonde et copies des espaces, sources, passes de validation)."""
    secret = await db_get_secret(conn, connection.secret_slug)
    if secret is None:
        raise ConnectionNotFoundError
    return decrypt_secret(crypto, secret)
