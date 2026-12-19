"""Le bouton « Tester » d'une connexion de forge **enregistrée**.

Partagé par les connexions personnelles (`api/connections.py`) et les connexions d'espace
(`api/space_connections.py`, ticket bafcd5de) : le test n'appelle que l'adresse enregistrée
dans la connexion, avec son jeton, et inscrit le résultat dans la connexion.
"""

from __future__ import annotations

from collections.abc import Callable

import asyncpg
import httpx

from ossie_studio.connections.service import db_update_connection_status, resolve_connection_token
from ossie_studio.crypto import CryptoService
from ossie_studio.forges.base import ForgeError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import Connection


async def check_saved_connection(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http_client_factory: Callable[[], httpx.AsyncClient],
    connection: Connection,
) -> None:
    """Vérifie la connexion auprès de sa forge et note l'état. Un refus de la forge n'est
    pas une erreur de la requête : il est noté dans la connexion."""
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    strategy = get_strategy(connection.forge)
    async with http_client_factory() as client:
        try:
            identity = await strategy.verify(client, connection.url, token)
        except ForgeError as exc:
            await db_update_connection_status(
                conn, connection.id, status="error", identity=None, error_code=exc.code
            )
            return
    try:
        await db_update_connection_status(
            conn, connection.id, status="valid", identity=identity.username, error_code=None
        )
    except asyncpg.UniqueViolationError:
        # Ticket 4d787096 : le jeton désigne désormais le compte d'une autre connexion du
        # même propriétaire, ou du même espace (unicité des migrations 0092 et 0141). On le
        # dit sans réécrire l'identité. Hors transaction : la connexion PostgreSQL reste
        # utilisable pour ce second UPDATE.
        await db_update_connection_status(
            conn, connection.id, status="error", identity=None, error_code="connection_duplicate"
        )
