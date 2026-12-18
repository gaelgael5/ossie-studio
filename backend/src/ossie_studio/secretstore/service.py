"""Accès base des secrets.

Propriétaire (ticket 8b109524) : un secret appartient à une personne (`owner_id`) ou à
personne (`owner_id` nul : secret de l'administrateur). Le slug reste **unique dans toute
la table** : les objets qui désignent un secret le font par son slug seul. Les écritures
(`db_replace_secret_value`, `db_update_secret_label`, `db_delete_secret`,
`db_set_secret_shared`) prennent le propriétaire attendu : le secret d'un autre répond
comme un slug inconnu, sans rien révéler. Qui peut choisir ou utiliser un secret :
`secretstore/access.py`.

Le secret d'une connexion d'espace (`space_id`, ticket bafcd5de) n'est pas dans le coffre :
les lectures et écritures du coffre l'ignorent, comme un slug inconnu. Seul
`connections/space_connections.py` le crée, le remplace et le supprime, avec sa connexion.
"""

from __future__ import annotations

import re
import uuid

import asyncpg
import structlog

from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.models import Secret
from ossie_studio.secretstore.targets import require_target

log = structlog.get_logger(__name__)

SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class SecretSlugTakenError(Exception):
    """Un secret porte déjà ce slug."""


class SecretNotFoundError(Exception):
    def __init__(self, slug: str) -> None:
        super().__init__(f"Aucun secret ne porte le slug « {slug} »")
        self.slug = slug


async def db_list_secrets(
    conn: asyncpg.Connection, owner_id: uuid.UUID | None = None, category: str = ""
) -> list[Secret]:
    """Les secrets d'une personne, ou — `owner_id` nul — les secrets sans propriétaire
    (ceux de l'administrateur). `category` vide : toutes les catégories."""
    rows = await conn.fetch(
        "SELECT * FROM secrets WHERE owner_id IS NOT DISTINCT FROM $1 AND space_id IS NULL "
        "AND ($2 = '' OR category = $2) ORDER BY slug",
        owner_id,
        category,
    )
    return [Secret.from_row(row) for row in rows]


async def db_get_secret(conn: asyncpg.Connection, slug: str) -> Secret | None:
    """Le secret qui porte ce slug, quel que soit son propriétaire : lecture du serveur
    pour lui-même. Une route qui reçoit un slug d'un appelant passe par
    `secretstore/access.py`."""
    row = await conn.fetchrow("SELECT * FROM secrets WHERE slug = $1", slug)
    return Secret.from_row(row) if row is not None else None


async def db_get_owned_secret(
    conn: asyncpg.Connection, slug: str, owner_id: uuid.UUID | None
) -> Secret | None:
    """Le secret de ce slug s'il appartient à `owner_id` (nul : s'il est sans
    propriétaire) ; None sinon, comme pour un slug inconnu."""
    row = await conn.fetchrow(
        "SELECT * FROM secrets WHERE slug = $1 AND owner_id IS NOT DISTINCT FROM $2 "
        "AND space_id IS NULL",
        slug,
        owner_id,
    )
    return Secret.from_row(row) if row is not None else None


async def db_create_secret(
    conn: asyncpg.Connection,
    slug: str,
    label: str,
    category: str,
    value_encrypted: bytes,
    owner_id: uuid.UUID | None = None,
) -> Secret:
    """Insère le secret (`owner_id` nul : secret de l'administrateur, non partagé) ;
    l'unicité du slug, dans toute la table, est tranchée par la base."""
    try:
        row = await conn.fetchrow(
            "INSERT INTO secrets (slug, label, category, value_encrypted, owner_id) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING *",
            slug,
            label,
            category,
            value_encrypted,
            owner_id,
        )
    except asyncpg.UniqueViolationError as exc:
        raise SecretSlugTakenError from exc
    return Secret.from_row(row)


async def db_replace_secret_value(
    conn: asyncpg.Connection,
    slug: str,
    value_encrypted: bytes,
    owner_id: uuid.UUID | None = None,
) -> Secret:
    row = await conn.fetchrow(
        "UPDATE secrets SET value_encrypted = $2, updated_at = now() "
        "WHERE slug = $1 AND owner_id IS NOT DISTINCT FROM $3 AND space_id IS NULL RETURNING *",
        slug,
        value_encrypted,
        owner_id,
    )
    if row is None:
        raise SecretNotFoundError(slug)
    return Secret.from_row(row)


async def db_update_secret_label(
    conn: asyncpg.Connection, slug: str, label: str, owner_id: uuid.UUID | None = None
) -> Secret:
    row = await conn.fetchrow(
        "UPDATE secrets SET label = $2, updated_at = now() "
        "WHERE slug = $1 AND owner_id IS NOT DISTINCT FROM $3 AND space_id IS NULL RETURNING *",
        slug,
        label,
        owner_id,
    )
    if row is None:
        raise SecretNotFoundError(slug)
    return Secret.from_row(row)


async def db_set_secret_shared(conn: asyncpg.Connection, slug: str, shared: bool) -> Secret:
    """Partage, ou retire le partage, d'un secret **sans propriétaire** (le secret d'une
    personne ne se partage pas : il répond comme un slug inconnu)."""
    row = await conn.fetchrow(
        "UPDATE secrets SET shared = $2, updated_at = now() "
        "WHERE slug = $1 AND owner_id IS NULL AND space_id IS NULL RETURNING *",
        slug,
        shared,
    )
    if row is None:
        raise SecretNotFoundError(slug)
    return Secret.from_row(row)


async def db_set_secret_targets(conn: asyncpg.Connection, slug: str, targets: list[str]) -> Secret:
    """Pose les cibles autorisées d'un secret **sans propriétaire** (faille H4,
    `secretstore/targets.py`) ; le secret d'une personne répond comme un slug inconnu.
    `targets` : déjà sous leur forme comparable (`targets.normalized_targets`)."""
    row = await conn.fetchrow(
        "UPDATE secrets SET allowed_targets = $2::text[], updated_at = now() "
        "WHERE slug = $1 AND owner_id IS NULL AND space_id IS NULL RETURNING *",
        slug,
        targets,
    )
    if row is None:
        raise SecretNotFoundError(slug)
    return Secret.from_row(row)


async def db_delete_secret(
    conn: asyncpg.Connection, slug: str, owner_id: uuid.UUID | None = None
) -> bool:
    """Supprime le secret ; False si aucun secret de ce propriétaire ne porte ce slug."""
    result: str = await conn.execute(
        "DELETE FROM secrets WHERE slug = $1 AND owner_id IS NOT DISTINCT FROM $2 "
        "AND space_id IS NULL",
        slug,
        owner_id,
    )
    return result != "DELETE 0"


async def resolve_secret_value(
    conn: asyncpg.Connection, crypto: CryptoService, slug: str, *, target: str | None
) -> SecretValue:
    """Rend la valeur d'un secret, sous le type opaque, pour l'envoyer vers `target`.

    Slug inconnu → erreur explicite, jamais une valeur vide. Le déchiffrement
    qui échoue est journalisé sans la moindre donnée chiffrée ni claire.

    Résolution **pour l'application** : celle des objets réglés en administration
    (connexions, connecteurs OIDC, serveur de mail…), qui servent tout le monde et
    tournent sans personne au nom de qui agir. Un usage fait au nom d'une personne
    passe par `access.resolve_secret_value_for` (ticket 8b109524).

    `target` : où part la valeur (`secretstore/targets.py`), exigé de chaque appelant ;
    un secret partagé hors de ses cibles est refusé (`SecretTargetRefusedError`) avant
    d'être déchiffré, même si l'objet a été réglé quand la cible était permise.
    """
    secret = await db_get_secret(conn, slug)
    if secret is None:
        raise SecretNotFoundError(slug)
    return decrypt_secret_to(crypto, secret, target)


def decrypt_secret(crypto: CryptoService, secret: Secret) -> SecretValue:
    """La valeur d'un secret déjà lu ; l'échec est journalisé sans donnée du secret."""
    try:
        return crypto.decrypt(secret.value_encrypted)
    except DecryptionFailedError:
        log.warning("secret_decrypt_failed", slug=secret.slug)
        raise


def decrypt_secret_to(crypto: CryptoService, secret: Secret, target: str | None) -> SecretValue:
    """La valeur d'un secret déjà lu, pour l'envoyer vers `target` : un secret partagé
    hors de ses cibles est refusé avant tout déchiffrement (`targets.require_target`)."""
    require_target(secret, target)
    return decrypt_secret(crypto, secret)
