"""Clé personnelle par connexion de modèles (epic « Compagnons — lot 3 », ticket
cbcd24b2 ; Gael : « soit en mettre une à tout le monde soit laisser la possibilité aux
utilisateurs de mettre la leur. ça reste l'admin qui choisit les plateformes possibles.
la clé personnelle prime. »).

Sur une connexion où l'administrateur permet les clés personnelles, chaque personne
enregistre la sienne. La clé est un secret du magasin dont la personne est propriétaire
(`secrets.owner_id`), de la catégorie `PERSONAL_KEY_CATEGORY` ; `companion_personal_keys`
relie la personne, la connexion et ce secret, avec le protocole et l'adresse de la
connexion au moment de la saisie.

Une clé enregistrée n'est **utilisable** que si, au moment où on la lit :
- la connexion existe et permet toujours les clés personnelles (l'administrateur peut
  retirer la permission : la clé reste enregistrée, ne sert plus, et ressert si la
  permission revient) ;
- la connexion a toujours le protocole et l'adresse de la saisie (`_USABLE_KEYS`) ;
- le secret appartient bien à la personne, et est de la bonne catégorie.

Toutes les fonctions prennent l'identifiant de la personne tel que la session de l'IHM,
ou la session de compagnon qui s'ouvre pour elle, le donne : aucune ne reçoit
l'identifiant d'un autre compte venu de l'extérieur. Aucune ne journalise la clé.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg
import structlog

from ossie_studio.companions.connections import PERSONAL_KEY_CATEGORY
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.models import Secret
from ossie_studio.secretstore.service import (
    db_create_secret,
    db_replace_secret_value,
    decrypt_secret,
)

log = structlog.get_logger(__name__)

# États d'une ligne de la section, pour l'écran.
STATE_NONE = "none"  # permise, aucune clé enregistrée
STATE_ACTIVE = "active"  # permise, clé enregistrée et utilisable
STATE_WITHDRAWN = "withdrawn"  # clé enregistrée, permission retirée par l'administrateur
STATE_ADDRESS_CHANGED = "address_changed"  # clé enregistrée pour une autre adresse

# Les clés utilisables d'une personne, écrites une seule fois : « Tester » (avec la clé
# enregistrée) et l'ouverture d'une session passent toutes deux par là ; la page calcule
# son état sur les mêmes colonnes (`db_list_personal_key_lines`). `$1` : la personne,
# `$2` : la catégorie. Des constantes du module seulement, aucune saisie : les valeurs
# passent toutes en paramètres.
#
# Règle de sécurité : la clé ne part que vers le protocole et l'adresse pour lesquels la
# personne l'a saisie. Sans cela, quiconque peut modifier la connexion ferait partir les
# clés des autres vers une adresse de son choix, et les lirait (« Interdit : permettre à
# quelqu'un d'utiliser la clé d'un autre ») — même règle que la clé commune
# (`connections.key_must_be_reentered`, ticket 4c851115).
_USABLE_KEYS = (
    "FROM companion_personal_keys k "
    "JOIN companion_connections c ON c.id = k.connection_id "
    "JOIN secrets s ON s.slug = k.secret_slug "
    "WHERE k.user_id = $1 AND c.personal_keys "
    "AND k.protocol = c.protocol AND k.base_url = c.base_url "
    "AND s.owner_id = $1 AND s.category = $2"
)
_RESOLVE_QUERY = "SELECT s.* " + _USABLE_KEYS + " AND k.connection_id = $3"
_USABLE_CONNECTIONS_QUERY = "SELECT k.connection_id " + _USABLE_KEYS


class PersonalKeysNotAllowedError(Exception):
    """La connexion ne permet pas (ou plus) les clés personnelles."""


class ConnectionGoneError(Exception):
    """La connexion n'existe pas, ou plus."""


@dataclass(frozen=True)
class PersonalKeyLine:
    """Une ligne de la section : une connexion qui permet les clés personnelles, ou sur
    laquelle la personne a encore une clé enregistrée. Jamais la clé ni son slug."""

    connection_id: uuid.UUID
    label: str
    protocol: str
    base_url: str
    allowed: bool
    has_key: bool
    state: str
    saved_at: datetime | None


@dataclass(frozen=True)
class SavedKey:
    slug: str
    label: str
    # Vrai à la première clé, faux quand elle remplace la précédente (audit).
    created: bool


def _state(allowed: bool, has_key: bool, same_address: bool) -> str:
    if not has_key:
        return STATE_NONE
    if not allowed:
        return STATE_WITHDRAWN
    return STATE_ACTIVE if same_address else STATE_ADDRESS_CHANGED


async def db_list_personal_key_lines(
    conn: asyncpg.Connection, user_id: uuid.UUID
) -> list[PersonalKeyLine]:
    """Les connexions qui permettent les clés personnelles, et celles où cette personne
    a encore une clé enregistrée alors que la permission a été retirée : la page le dit,
    et la personne peut la supprimer (écueil du ticket)."""
    rows = await conn.fetch(
        "SELECT c.id, c.label, c.protocol, c.base_url, c.personal_keys, "
        "k.updated_at AS saved_at, (s.slug IS NOT NULL) AS has_key, "
        "(k.protocol = c.protocol AND k.base_url = c.base_url) AS same_address "
        "FROM companion_connections c "
        "LEFT JOIN companion_personal_keys k ON k.connection_id = c.id AND k.user_id = $1 "
        "LEFT JOIN secrets s ON s.slug = k.secret_slug AND s.owner_id = $1 "
        "AND s.category = $2 "
        "WHERE c.personal_keys OR s.slug IS NOT NULL ORDER BY lower(c.label), c.id",
        user_id,
        PERSONAL_KEY_CATEGORY,
    )
    return [
        PersonalKeyLine(
            connection_id=row["id"],
            label=row["label"],
            protocol=row["protocol"],
            base_url=row["base_url"],
            allowed=row["personal_keys"],
            has_key=row["has_key"],
            state=_state(row["personal_keys"], row["has_key"], bool(row["same_address"])),
            saved_at=row["saved_at"] if row["has_key"] else None,
        )
        for row in rows
    ]


async def db_save_personal_key(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    key: str,
) -> SavedKey:
    """Enregistre la clé de la personne sur la connexion, ou remplace celle en place (même
    secret, nouvelle valeur), et la lie au protocole et à l'adresse actuels de la
    connexion. Lève ConnectionGoneError, PersonalKeysNotAllowedError."""
    async with conn.transaction():
        # Verrou sur la connexion : deux enregistrements simultanés de la même personne
        # ne créent pas deux secrets, et l'administrateur ne retire pas la permission ni
        # ne change l'adresse entre la vérification et l'écriture.
        connection = await conn.fetchrow(
            "SELECT label, protocol, base_url, personal_keys FROM companion_connections "
            "WHERE id = $1 FOR NO KEY UPDATE",
            connection_id,
        )
        if connection is None:
            raise ConnectionGoneError
        if not connection["personal_keys"]:
            raise PersonalKeysNotAllowedError
        encrypted = crypto.encrypt(SecretValue(key))
        label = f"Clé personnelle — {connection['label']}"
        slug = await conn.fetchval(
            "SELECT secret_slug FROM companion_personal_keys "
            "WHERE user_id = $1 AND connection_id = $2",
            user_id,
            connection_id,
        )
        created = slug is None
        if created:
            slug = f"companion-personal-key-{secrets.token_hex(8)}"
            await db_create_secret(
                conn, slug, label, PERSONAL_KEY_CATEGORY, encrypted, owner_id=user_id
            )
        else:
            await db_replace_secret_value(conn, slug, encrypted, user_id)
        await conn.execute(
            "INSERT INTO companion_personal_keys "
            "(user_id, connection_id, secret_slug, protocol, base_url) "
            "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (user_id, connection_id) DO UPDATE SET "
            "protocol = EXCLUDED.protocol, base_url = EXCLUDED.base_url, updated_at = now()",
            user_id,
            connection_id,
            slug,
            connection["protocol"],
            connection["base_url"],
        )
    return SavedKey(slug, label, created)


async def db_delete_personal_key(
    conn: asyncpg.Connection, user_id: uuid.UUID, connection_id: uuid.UUID
) -> str | None:
    """Supprime la clé de la personne sur la connexion (permise ou non) ; rend le slug du
    secret supprimé, ou None s'il n'y en avait pas. Supprimer le secret emporte la ligne
    de lien (clé étrangère en cascade). Le filtre sur le propriétaire est le second
    verrou : la clé d'une autre personne ne part jamais par ici."""
    slug: str | None = await conn.fetchval(
        "DELETE FROM secrets WHERE owner_id = $1 AND category = $3 AND slug = "
        "(SELECT secret_slug FROM companion_personal_keys "
        "WHERE user_id = $1 AND connection_id = $2) RETURNING slug",
        user_id,
        connection_id,
        PERSONAL_KEY_CATEGORY,
    )
    return slug


async def resolve_personal_key(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> SecretValue | None:
    """La clé personnelle utilisable de cette personne sur cette connexion, sous le type
    opaque ; None s'il n'y en a pas (aucune clé, permission retirée, adresse changée,
    connexion inconnue). C'est la fonction à appeler à l'ouverture d'une session du
    compagnon : « la clé personnelle prime » sur la clé commune.

    Relue en base à chaque appel, jamais mise en cache : retirer la permission doit
    valoir dès la session suivante, et la remettre aussi."""
    row = await conn.fetchrow(
        _RESOLVE_QUERY,
        user_id,
        PERSONAL_KEY_CATEGORY,
        connection_id,
    )
    if row is None:
        return None
    return decrypt_secret(crypto, Secret.from_row(row))


async def db_connections_with_personal_key(
    conn: asyncpg.Connection, user_id: uuid.UUID
) -> frozenset[uuid.UUID]:
    """Les connexions où cette personne a une clé personnelle utilisable : une connexion
    sans clé commune devient ainsi utilisable par elle. Relu à chaque appel."""
    rows = await conn.fetch(
        _USABLE_CONNECTIONS_QUERY,
        user_id,
        PERSONAL_KEY_CATEGORY,
    )
    return frozenset(row["connection_id"] for row in rows)
