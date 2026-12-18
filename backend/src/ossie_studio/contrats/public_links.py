"""Liens publics des contrats (ticket docflow a5207031) : créer, retrouver, désactiver.

Le secret d'un lien : 32 octets aléatoires, en base64 pour URL (43 caractères), impossible à
deviner. Il n'est écrit qu'en base, jamais dans le dépôt Git : son empreinte SHA-256 pour
retrouver le lien depuis l'adresse, et le secret chiffré pour que la fiche le recopie.
Réactiver crée un nouveau lien (décision de Gael) : l'adresse d'un lien désactivé ne
revit jamais. Voir la migration 0093."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from ossie_studio.audit.service import actor_label
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.models import User

# Préfixe de l'adresse publique, relayé au serveur par le front (`frontend/nginx.conf`).
PUBLIC_PREFIX = "/public/contrats"

_SECRET_BYTES = 32
# La forme d'un secret : une adresse d'une autre forme ne cherche même pas en base.
_SECRET_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")


@dataclass(frozen=True)
class PublicLink:
    id: uuid.UUID
    space_id: uuid.UUID
    contract_key: str
    created_by_label: str
    created_at: datetime

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> PublicLink:
        return cls(
            id=row["id"],
            space_id=row["space_id"],
            contract_key=row["contract_key"],
            created_by_label=row["created_by_label"],
            created_at=row["created_at"],
        )


def public_path(secret: str) -> str:
    """L'adresse du lien, sans l'origine (l'écran ajoute la sienne)."""
    return f"{PUBLIC_PREFIX}/{secret}"


def _digest(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("ascii")).digest()


async def db_active_link(
    conn: asyncpg.Connection, space_id: uuid.UUID, contract_key: str
) -> PublicLink | None:
    row = await conn.fetchrow(
        "SELECT * FROM contract_public_links"
        " WHERE space_id = $1 AND lower(contract_key) = lower($2) AND revoked_at IS NULL",
        space_id,
        contract_key,
    )
    return PublicLink.from_row(row) if row else None


async def db_active_link_keys(
    conn: asyncpg.Connection, space_id: uuid.UUID, contract_keys: list[str]
) -> list[str]:
    """Les clés, parmi `contract_keys`, qui ont un lien actif (l'étape « Associer » les
    montre : leur lien servira le contrat gardé, `format.replacing_contract`)."""
    rows = await conn.fetch(
        "SELECT contract_key FROM contract_public_links"
        " WHERE space_id = $1 AND lower(contract_key) = ANY($2::text[]) AND revoked_at IS NULL"
        " ORDER BY contract_key",
        space_id,
        [k.lower() for k in contract_keys],
    )
    return [row["contract_key"] for row in rows]


async def db_link_secret(
    conn: asyncpg.Connection, crypto: CryptoService, link_id: uuid.UUID
) -> str:
    """Le secret d'un lien, déchiffré (pour qui a le droit de diffuser)."""
    blob: bytes = await conn.fetchval(
        "SELECT secret_encrypted FROM contract_public_links WHERE id = $1", link_id
    )
    return crypto.decrypt(blob).reveal()


async def db_link_by_secret(conn: asyncpg.Connection, secret: str) -> PublicLink | None:
    """Le lien **actif** de ce secret ; None pour un secret inventé, modifié ou désactivé."""
    if not _SECRET_SHAPE.fullmatch(secret):
        return None
    row = await conn.fetchrow(
        "SELECT * FROM contract_public_links WHERE secret_hash = $1 AND revoked_at IS NULL",
        _digest(secret),
    )
    return PublicLink.from_row(row) if row else None


async def db_create_link(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    space_id: uuid.UUID,
    contract_key: str,
    user: User,
) -> PublicLink:
    """Un nouveau lien actif pour le contrat (l'appelant a vérifié qu'il n'y en a pas)."""
    secret = secrets.token_urlsafe(_SECRET_BYTES)
    row = await conn.fetchrow(
        """
        INSERT INTO contract_public_links
            (space_id, contract_key, secret_hash, secret_encrypted, created_by, created_by_label)
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING *
        """,
        space_id,
        contract_key,
        _digest(secret),
        crypto.encrypt(SecretValue(secret)),
        user.id,
        actor_label(user),
    )
    return PublicLink.from_row(row)


async def db_revoke_link(conn: asyncpg.Connection, link_id: uuid.UUID, user: User) -> None:
    await conn.execute(
        "UPDATE contract_public_links SET revoked_at = now(), revoked_by = $2"
        " WHERE id = $1 AND revoked_at IS NULL",
        link_id,
        user.id,
    )
