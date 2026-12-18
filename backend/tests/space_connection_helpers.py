"""Connexions d'espace rangées directement pour les tests.

Depuis le ticket d6c0e8f2, une source ne cite qu'une connexion de son espace : un test qui
déclare ou collecte une source a besoin d'une connexion de cet espace. Ces fonctions la
rangent comme la route de création (`api/space_connections.py`), sans interroger la forge ni
la base : son secret est chiffré par le service de l'application et lui est propre.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI

from ossie_studio.connections.service import db_create_connection
from ossie_studio.connections.space_connections import db_create_space_secret
from ossie_studio.crypto import SecretValue
from ossie_studio.databases.registry import get_engine
from ossie_studio.databases.service import db_create_db_connection
from ossie_studio.forges.base import ForgeIdentity
from ossie_studio.models import Connection, DbConnection
from tests.fake_forge import GOOD_TOKEN


def _space(space_id: uuid.UUID | str) -> uuid.UUID:
    return space_id if isinstance(space_id, uuid.UUID) else uuid.UUID(space_id)


async def add_space_forge(
    app: FastAPI,
    space_id: uuid.UUID | str,
    *,
    slug: str = "github",
    label: str = "GitHub",
    forge: str = "github",
    url: str = "https://github.com",
    token: str = GOOD_TOKEN,
    identity: str = "octocat",
) -> Connection:
    """Une forge de l'espace `space_id`, valide, avec ce jeton."""
    async with app.state.pool.acquire() as conn, conn.transaction():
        secret = await db_create_space_secret(
            conn,
            _space(space_id),
            category=forge,
            label=label,
            value_encrypted=app.state.crypto.encrypt(SecretValue(token)),
        )
        return await db_create_connection(
            conn,
            label=label,
            forge=forge,
            url=url,
            secret_slug=secret,
            identity=ForgeIdentity(identity),
            slug=slug,
            space_id=_space(space_id),
        )


async def add_space_database(
    app: FastAPI,
    space_id: uuid.UUID | str,
    *,
    slug: str,
    engine: str,
    params: dict[str, Any],
    secret: str,
    label: str = "",
    identity: str = "ossie",
) -> DbConnection:
    """Une connexion de base (ou d'org Salesforce) de l'espace `space_id`, valide."""
    spec = get_engine(engine).form_spec()
    async with app.state.pool.acquire() as conn, conn.transaction():
        secret_slug = await db_create_space_secret(
            conn,
            _space(space_id),
            category=spec.secret_category,
            label=label or slug,
            value_encrypted=app.state.crypto.encrypt(SecretValue(secret)),
        )
        return await db_create_db_connection(
            conn,
            label=label or slug,
            engine=engine,
            target=str(params.get(spec.target_field, "")),
            params=params,
            secret_slug=secret_slug,
            identity=identity,
            server_version="",
            slug=slug,
            space_id=_space(space_id),
        )
