"""Connexions d'espace rangées directement pour les tests.

Depuis le ticket d6c0e8f2, une source ne cite qu'une connexion de son espace : un test qui
déclare ou collecte une source a besoin d'une connexion de cet espace. Ces fonctions la
rangent comme la route de création (`api/space_connections.py`), sans interroger la forge ni
la base : son secret est chiffré par le service de l'application et lui est propre.

Depuis le ticket fd8c350e, la connexion du dépôt d'un espace est aussi une connexion de cet
espace, et la base le vérifie (migration 0143) : un espace rangé directement par un test
passe par `insert_space`, qui lui donne la copie d'une connexion existante.

Depuis le ticket 06e4a2f2, un import par API cite une connexion d'API de son espace (adresse
de base, mode d'authentification et secret) et un chemin : `add_api_connection` la range.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
from fastapi import FastAPI

from ossie_studio.connections import api_connections as apis
from ossie_studio.connections.service import db_create_connection
from ossie_studio.connections.space_connections import (
    db_create_space_secret,
    db_get_space_connection,
    db_put_space_feed_secret,
)
from ossie_studio.crypto import SecretValue
from ossie_studio.databases.registry import get_engine
from ossie_studio.databases.service import db_create_db_connection
from ossie_studio.forges.base import ForgeIdentity
from ossie_studio.imports.api_target import check_base_url
from ossie_studio.models import ApiConnection, Connection, DbConnection
from tests.fake_forge import GOOD_TOKEN


def _space(space_id: uuid.UUID | str) -> uuid.UUID:
    return space_id if isinstance(space_id, uuid.UUID) else uuid.UUID(space_id)


async def insert_space(
    conn: asyncpg.Connection,
    *,
    name: str,
    repo_url: str,
    like: uuid.UUID | str,
    slug: str | None = None,
    probe_status: str = "valid",
) -> uuid.UUID:
    """Un espace rangé directement, avec sa connexion de dépôt : une copie de la connexion
    `like` (forge, adresse, compte, libellé, slug et valeur du jeton) qui appartient au
    nouvel espace, comme le fait la création par l'API (ticket fd8c350e)."""
    connection_id = uuid.uuid4()
    secret = f"espace-{uuid.uuid4().hex[:24]}"
    async with conn.transaction():
        # L'espace naît sur `like`, puis passe sur sa copie : chaque étape respecte les clés
        # étrangères, aussi au schéma d'avant 0143 où elles ne sont pas différées (une
        # archive d'un schéma plus ancien, test_restore).
        space_id: uuid.UUID = await conn.fetchval(
            "INSERT INTO git_spaces (name, slug, connection_id, repo_url, last_probe_status) "
            "VALUES ($1, COALESCE($2, gen_random_uuid()::text), $3, $4, $5) RETURNING id",
            name,
            slug,
            _space(like),
            repo_url,
            probe_status,
        )
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted, space_id) "
            "SELECT $1, s.label, s.category, s.value_encrypted, $2 FROM secrets s "
            "JOIN connections c ON c.secret_slug = s.slug WHERE c.id = $3",
            secret,
            space_id,
            _space(like),
        )
        await conn.execute(
            "INSERT INTO connections (id, label, slug, forge, url, secret_slug, identity, "
            "last_status, space_id) SELECT $1, label, slug, forge, url, $2, identity, "
            "'valid', $3 FROM connections WHERE id = $4",
            connection_id,
            secret,
            space_id,
            _space(like),
        )
        await conn.execute(
            "UPDATE git_spaces SET connection_id = $1 WHERE id = $2", connection_id, space_id
        )
    return space_id


async def insert_connection(
    conn: asyncpg.Connection,
    *,
    secret_slug: str,
    owner_email: str | None = None,
    label: str = "GitHub",
    slug: str = "github",
    forge: str = "github",
    url: str = "https://github.com",
    identity: str = "octocat",
    space_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Une connexion de forge rangée directement, sans interroger la forge : personnelle
    (`owner_email`, et son espace `space_id`, ou sans espace comme celles d'avant le
    ticket 88bc0595) ou de l'application. Pour les tests qui ont besoin d'une connexion à
    copier dans un espace avant qu'aucun espace n'existe (la création par l'API exige
    désormais un espace)."""
    value: uuid.UUID = await conn.fetchval(
        "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status, "
        "last_checked_at, owner_id, space_id) VALUES ($1, $2, $3, $4, $5, $6, 'valid', now(), "
        "(SELECT id FROM users WHERE email = $7), $8) RETURNING id",
        label,
        slug,
        forge,
        url,
        secret_slug,
        identity,
        owner_email,
        space_id,
    )
    return value


async def insert_bare_space(
    conn: asyncpg.Connection,
    name: str,
    *,
    repo_url: str | None = None,
    space_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Un espace rangé directement, sans connexion à copier : sa connexion de dépôt est
    créée avec lui, sur un jeton de test. Pour les tests qui n'ont besoin que d'un espace
    où déclarer une connexion personnelle (ticket 88bc0595), sans dépôt réel."""
    space_id = space_id or uuid.uuid4()
    connection_id = uuid.uuid4()
    secret = f"espace-{uuid.uuid4().hex[:24]}"
    async with conn.transaction():
        await conn.execute(
            "INSERT INTO git_spaces (id, name, slug, connection_id, repo_url, last_probe_status) "
            "VALUES ($1, $2, $3, $4, $5, 'valid')",
            space_id,
            name,
            f"espace-{space_id.hex[:12]}",
            connection_id,
            repo_url or f"https://github.com/acme/{space_id.hex[:12]}.git",
        )
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted, space_id) "
            "VALUES ($1, 'Jeton', 'github', '\\x00'::bytea, $2)",
            secret,
            space_id,
        )
        await conn.execute(
            "INSERT INTO connections (id, label, slug, forge, url, secret_slug, identity, "
            "last_status, space_id) VALUES ($1, 'Dépôt', 'depot', 'github', "
            "'https://github.com', $2, 'depot', 'valid', $3)",
            connection_id,
            secret,
            space_id,
        )
    return space_id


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
    feed_token: str | None = None,
) -> Connection:
    """Une forge de l'espace `space_id`, valide, avec ce jeton ; `feed_token` : son jeton de
    flux GitLab, second secret de la connexion (ticket fd8c350e)."""
    async with app.state.pool.acquire() as conn, conn.transaction():
        secret = await db_create_space_secret(
            conn,
            _space(space_id),
            category=forge,
            label=label,
            value_encrypted=app.state.crypto.encrypt(SecretValue(token)),
        )
        created = await db_create_connection(
            conn,
            label=label,
            forge=forge,
            url=url,
            secret_slug=secret,
            identity=ForgeIdentity(identity),
            slug=slug,
            space_id=_space(space_id),
        )
        if feed_token is None:
            return created
        await db_put_space_feed_secret(
            conn,
            _space(space_id),
            created,
            category="gitlab_feed",
            value_encrypted=app.state.crypto.encrypt(SecretValue(feed_token)),
        )
        found = await db_get_space_connection(conn, _space(space_id), created.id)
        assert found is not None
        return found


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


async def add_api_connection(
    app: FastAPI,
    space_id: uuid.UUID | str,
    *,
    base_url: str,
    slug: str = "api-pays",
    label: str = "API Pays",
    mode: str = "bearer",
    value: str = "",
    auth: dict[str, Any] | None = None,
) -> ApiConnection:
    """Une connexion d'API de l'espace `space_id`, valide, sans appel à l'API : `value` est
    la valeur rangée du secret (`identifiant:secret` en Basic et OAuth2), absente en mode
    `none` ; `auth`, les réglages non secrets du mode (nom de la clé, adresse du jeton…)."""
    settings = apis.check_auth(mode, auth)
    category = apis.secret_category(mode)
    async with app.state.pool.acquire() as conn, conn.transaction():
        secret_slug = (
            await db_create_space_secret(
                conn,
                _space(space_id),
                category=category,
                label=label,
                value_encrypted=app.state.crypto.encrypt(SecretValue(value)),
            )
            if category is not None
            else None
        )
        return await apis.db_create_api_connection(
            conn,
            _space(space_id),
            label=label,
            slug=slug,
            base_url=check_base_url(base_url),
            auth_mode=mode,
            auth=apis.auth_stored(settings),
            secret_slug=secret_slug,
            status=apis.VALID,
            error_code=None,
        )
