"""Une connexion de base **enregistrée** : la vérifier, lire sa structure, la tester.

Partagé par les connexions personnelles (`api/db_connections.py`) et les connexions
d'espace (`api/space_connections.py`, ticket bafcd5de) : un test fait la même chose des deux
côtés, et n'appelle que la cible enregistrée dans la connexion.
"""

from __future__ import annotations

import asyncio

import asyncpg

from ossie_studio.crypto import CryptoService
from ossie_studio.databases.base import VERIFY_TIMEOUT_SECONDS, DbEngineError, DbIdentity, DbTable
from ossie_studio.databases.registry import get_engine, secret_target
from ossie_studio.databases.salesforce import ENGINE as SALESFORCE
from ossie_studio.databases.salesforce_service import (
    db_record_identity,
    list_connection_objects,
    verify_connection,
)
from ossie_studio.databases.service import db_update_db_connection_status
from ossie_studio.models import DbConnection
from ossie_studio.secretstore.service import resolve_secret_value


def str_params(params: dict[str, object]) -> dict[str, str]:
    return {k: str(v) for k, v in params.items()}


async def verify_saved(
    conn: asyncpg.Connection, crypto: CryptoService, c: DbConnection
) -> DbIdentity:
    """Vérifie une connexion enregistrée. Une connexion Salesforce a ses propres secrets
    (jeton de rafraîchissement, remplacé à l'usage) : elle passe par son service, et ce
    que la vérification apprend (org, version d'API) est inscrit dans la connexion."""
    if c.engine == SALESFORCE:
        found = await verify_connection(conn, crypto, c)
        await db_record_identity(conn, c, found)
        return found.as_db_identity()
    # Les paramètres enregistrés peuvent avoir changé depuis le choix du secret : la
    # cible est relue à chaque envoi (faille H4).
    secret_value = (
        await resolve_secret_value(
            conn, crypto, c.secret_slug, target=secret_target(c.engine, c.params)
        )
    ).reveal()
    return await get_engine(c.engine).verify(str_params(c.params), secret_value)


async def saved_structure(
    conn: asyncpg.Connection, crypto: CryptoService, c: DbConnection, database: str
) -> list[DbTable]:
    """Les objets visibles d'une connexion enregistrée (structure seulement). Pour
    Salesforce, les « schémas » sont les familles d'objets."""
    if c.engine == SALESFORCE:
        return await list_connection_objects(conn, crypto, c)
    params = str_params(c.params)
    if database:
        params["database"] = database
    secret_value = (
        await resolve_secret_value(
            conn, crypto, c.secret_slug, target=secret_target(c.engine, params)
        )
    ).reveal()
    return await get_engine(c.engine).list_structure(params, secret_value)


async def check_saved_db_connection(
    conn: asyncpg.Connection, crypto: CryptoService, c: DbConnection
) -> None:
    """Le bouton « Tester » : vérifie la connexion, dans un délai, et inscrit le résultat
    (état, identité, version du serveur). Un refus du serveur n'est pas une erreur de la
    requête : il est noté dans la connexion."""
    try:
        identity = await asyncio.wait_for(
            verify_saved(conn, crypto, c), timeout=VERIFY_TIMEOUT_SECONDS + 2
        )
    except (DbEngineError, TimeoutError) as exc:
        code = exc.code if isinstance(exc, DbEngineError) else "db_host_unreachable"
        await db_update_db_connection_status(
            conn, c.id, status="error", identity=None, server_version=None, error_code=code
        )
        return
    try:
        await db_update_db_connection_status(
            conn,
            c.id,
            status="valid",
            identity=identity.username,
            server_version=identity.server_version,
            error_code=None,
        )
    except asyncpg.UniqueViolationError:
        # Le compte derrière la connexion a changé chez le serveur (Salesforce :
        # l'utilisateur d'exécution du compte technique) et c'est désormais celui d'une
        # autre connexion : on le dit, sans réécrire l'identité.
        await db_update_db_connection_status(
            conn,
            c.id,
            status="error",
            identity=None,
            server_version=None,
            error_code="db_connection_duplicate",
        )
