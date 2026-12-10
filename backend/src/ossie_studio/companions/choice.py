"""Le moteur choisi par une personne dans le volet (ticket 9ab86ed6) : Copilot, ou une
connexion de modèles et un modèle.

Le choix est rangé en base, une ligne par personne : il survit au rechargement de la page
et au redémarrage du serveur (décision 6). Il n'est jamais cru sur parole : à chaque
ouverture et à chaque tour, `resolve_connection_target` le revérifie contre la liste des
connexions que la personne peut utiliser et contre les modèles autorisés. Une connexion
supprimée, une clé disparue ou un modèle retiré rendent `COMPANION_CHOICE_REQUIRED` : le
volet demande de choisir, la session ne s'ouvre pas (contrainte « le refus est côté
serveur »).
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field

import asyncpg

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import BY_ID
from ossie_studio.companions.connections import (
    UsableConnection,
    resolve_connection_key,
    resolve_usable_connections,
)
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import SessionConnection
from ossie_studio.crypto import CryptoService, SecretValue

# Une valeur d'en-tête HTTP ordinaire : l'e-mail de la personne d'ordinaire. Un e-mail qui
# n'y tient pas (caractères accentués) laisse place à l'identifiant de son compte.
_HEADER_SAFE = re.compile(r"^[\x21-\x7e]{1,320}$")


@dataclass(frozen=True)
class EngineChoice:
    companion_id: str
    connection_id: uuid.UUID | None = None
    model: str = ""


async def db_get_choice(conn: asyncpg.Connection, user_id: uuid.UUID) -> EngineChoice | None:
    row = await conn.fetchrow(
        "SELECT companion_id, connection_id, model FROM companion_choices WHERE user_id = $1",
        user_id,
    )
    if row is None:
        return None
    return EngineChoice(row["companion_id"], row["connection_id"], row["model"])


async def db_save_choice(
    conn: asyncpg.Connection, user_id: uuid.UUID, choice: EngineChoice
) -> None:
    await conn.execute(
        "INSERT INTO companion_choices (user_id, companion_id, connection_id, model) "
        "VALUES ($1, $2, $3, $4) ON CONFLICT (user_id) DO UPDATE SET "
        "companion_id = EXCLUDED.companion_id, connection_id = EXCLUDED.connection_id, "
        "model = EXCLUDED.model, updated_at = now()",
        user_id,
        choice.companion_id,
        choice.connection_id,
        choice.model,
    )


async def db_identity(conn: asyncpg.Connection, user_id: uuid.UUID) -> str:
    """Ce qui désigne la personne dans la console de la passerelle (décision 5) : son
    e-mail, lisible par un administrateur ; à défaut, l'identifiant de son compte."""
    email = await conn.fetchval("SELECT email FROM users WHERE id = $1", user_id)
    if isinstance(email, str) and _HEADER_SAFE.fullmatch(email):
        return email
    return str(user_id)


@dataclass(frozen=True)
class ConnectionTarget:
    """Ce qu'une session d'un moteur sur connexion reçoit : la connexion, la clé retenue,
    le modèle. `binding` change dès que l'un d'eux change : la session ouverte n'est plus
    la bonne et se rouvre (`sessions.py`)."""

    connection: SessionConnection
    key: SecretValue = field(repr=False)
    model: str

    @property
    def binding(self) -> str:
        c = self.connection
        parts = (str(c.connection_id), c.base_url, c.identity_header, c.identity_value)
        digest = hashlib.sha256("\x00".join((*parts, self.model)).encode())
        # La clé entre dans l'empreinte (une clé remplacée rouvre la session), jamais en clair.
        digest.update(b"\x00" + self.key.reveal().encode())
        return digest.hexdigest()


def protocol_of(companion_id: str) -> str:
    """Le protocole des connexions d'un moteur ; vide : le moteur n'en utilise pas."""
    companion = BY_ID.get(companion_id)
    return companion.protocol if companion is not None else ""


async def resolve_choice_option(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user_id: uuid.UUID,
    choice: EngineChoice,
) -> UsableConnection:
    """La connexion choisie, si la personne peut encore l'utiliser avec ce modèle ; sinon
    `COMPANION_CHOICE_REQUIRED`. Même règle à l'enregistrement du choix et à l'ouverture."""
    protocol = protocol_of(choice.companion_id)
    if not protocol or choice.connection_id is None:
        raise CompanionError(errors.COMPANION_CHOICE_REQUIRED)
    usable = await resolve_usable_connections(conn, crypto, user_id, protocol)
    chosen = next((u for u in usable if u.connection.id == choice.connection_id), None)
    if chosen is None or not chosen.allows(choice.model):
        raise CompanionError(errors.COMPANION_CHOICE_REQUIRED)
    return chosen


async def resolve_connection_target(
    conn: asyncpg.Connection, crypto: CryptoService, user_id: uuid.UUID, companion_id: str
) -> ConnectionTarget:
    """La connexion, la clé et le modèle d'une session de ce moteur pour cette personne,
    revérifiés maintenant. Lève `COMPANION_CHOICE_REQUIRED` : rien de choisi pour ce
    moteur, ou le choix n'est plus utilisable."""
    choice = await db_get_choice(conn, user_id)
    if choice is None or choice.companion_id != companion_id:
        raise CompanionError(errors.COMPANION_CHOICE_REQUIRED)
    chosen = await resolve_choice_option(conn, crypto, user_id, choice)
    key = await resolve_connection_key(conn, crypto, user_id, chosen.connection)
    if key is None:  # clé retirée entre la liste et maintenant
        raise CompanionError(errors.COMPANION_CHOICE_REQUIRED)
    connection = chosen.connection
    identity = await db_identity(conn, user_id) if connection.identity_header else ""
    return ConnectionTarget(
        SessionConnection(connection.id, connection.base_url, connection.identity_header, identity),
        key.value,
        choice.model,
    )
