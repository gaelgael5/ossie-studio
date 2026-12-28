"""0156 (ticket 88bc0595) : sur une base d'essai qui a des connexions d'espace, des
connexions de l'application et des connexions personnelles sans espace (forges et bases),
la migration passe sans rien réécrire ; ensuite, une connexion personnelle porte un
espace, sans jamais devenir la connexion de dépôt d'un espace ni porter de jeton de flux."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import asyncpg
import pytest

from ossie_studio.db import create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, run_migrations

pytestmark = pytest.mark.base_vierge

TARGET = 156


def _copy_until(directory: Path, last: int) -> None:
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if int(path.name.split("_", 1)[0]) <= last:
            shutil.copy(path, directory / path.name)


async def _secret(
    conn: asyncpg.Connection,
    slug: str,
    category: str,
    *,
    owner: uuid.UUID | None = None,
    space: uuid.UUID | None = None,
) -> str:
    await conn.execute(
        "INSERT INTO secrets (slug, label, category, value_encrypted, owner_id, space_id) "
        "VALUES ($1, $1, $2, '\\x00'::bytea, $3, $4)",
        slug,
        category,
        owner,
        space,
    )
    return slug


async def _forge(
    conn: asyncpg.Connection,
    slug: str,
    secret: str,
    *,
    owner: uuid.UUID | None = None,
    space: uuid.UUID | None = None,
    identity: str = "libraire",
    connection_id: uuid.UUID | None = None,
) -> uuid.UUID:
    value: uuid.UUID = await conn.fetchval(
        "INSERT INTO connections (id, label, slug, forge, url, secret_slug, identity, "
        "last_status, owner_id, space_id) VALUES (COALESCE($6, gen_random_uuid()), $1, $1, "
        "'github', 'https://github.example.com', $2, $3, 'valid', $4, $5) RETURNING id",
        slug,
        secret,
        identity,
        owner,
        space,
        connection_id,
    )
    return value


async def _database(
    conn: asyncpg.Connection,
    slug: str,
    secret: str,
    *,
    owner: uuid.UUID | None = None,
    space: uuid.UUID | None = None,
) -> uuid.UUID:
    value: uuid.UUID = await conn.fetchval(
        "INSERT INTO db_connections (label, slug, engine, target, params, secret_slug, "
        "identity, server_version, last_status, owner_id, space_id) VALUES ($1, $1, "
        "'postgres', '192.0.2.10', '{}'::jsonb, $2, 'lecteur', '', 'valid', $3, $4) "
        "RETURNING id",
        slug,
        secret,
        owner,
        space,
    )
    return value


async def _space(conn: asyncpg.Connection, name: str) -> uuid.UUID:
    """Un espace et sa connexion de dépôt, une connexion de l'espace (migration 0143)."""
    space = uuid.uuid4()
    repo = uuid.uuid4()
    async with conn.transaction():
        await conn.execute(
            "INSERT INTO git_spaces (id, name, slug, connection_id, repo_url, "
            "last_probe_status) VALUES ($1, $2, $2, $3, $4, 'valid')",
            space,
            name,
            repo,
            f"https://github.example.com/acme/{name}.git",
        )
        secret = await _secret(conn, f"espace-{name}", "github", space=space)
        await _forge(conn, "depot", secret, space=space, identity="robot", connection_id=repo)
    return space


async def test_la_reprise_garde_tout_et_ouvre_l_espace_aux_connexions_personnelles(
    tmp_path: Path, test_database: str
) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    _copy_until(directory, TARGET - 1)
    pool = await create_pool(test_database.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        assert await run_migrations(pool, directory) == TARGET - 1
        async with pool.acquire() as conn:
            libraire = await conn.fetchval(
                "INSERT INTO users (email, role) VALUES ('libraire@example.com', 'user') "
                "RETURNING id"
            )
            romans = await _space(conn, "romans")
            poesie = await _space(conn, "poesie")
            # Connexions personnelles d'avant, sans espace ; une de l'application ; une
            # base de l'espace « romans ».
            gh = await _secret(conn, "gh-libraire", "github", owner=libraire)
            pg = await _secret(conn, "pg-libraire", "postgres", owner=libraire)
            perso_forge = await _forge(conn, "github", gh, owner=libraire)
            perso_base = await _database(conn, "catalogue", pg, owner=libraire)
            await _forge(conn, "appli", await _secret(conn, "gh-appli", "github"))
            await _database(
                conn, "stock", await _secret(conn, "pg-romans", "postgres", space=romans),
                space=romans,
            )  # fmt: skip
            before_forges = await conn.fetch(
                "SELECT id, slug, owner_id, space_id FROM connections ORDER BY id"
            )
            before_bases = await conn.fetch(
                "SELECT id, slug, owner_id, space_id FROM db_connections ORDER BY id"
            )

        shutil.copy(next(MIGRATIONS_DIR.glob(f"{TARGET:04d}_*.sql")), directory)
        assert await run_migrations(pool, directory) == TARGET

        async with pool.acquire() as conn:
            # Rien n'est réécrit : les connexions sans espace le restent, à leur propriétaire.
            assert (
                await conn.fetch("SELECT id, slug, owner_id, space_id FROM connections ORDER BY id")
                == before_forges
            )
            assert (
                await conn.fetch(
                    "SELECT id, slug, owner_id, space_id FROM db_connections ORDER BY id"
                )
                == before_bases
            )
            # La connexion de dépôt de chaque espace reste la sienne.
            assert await conn.fetchval(
                "SELECT count(*) FROM git_spaces s JOIN connections c "
                "ON c.id = s.connection_id AND c.repo_space_id = s.id"
            ) == 2  # fmt: skip

            # Une connexion personnelle prend son espace ; la même dans deux espaces aussi.
            await conn.execute(
                "UPDATE connections SET space_id = $2 WHERE id = $1", perso_forge, romans
            )
            await conn.execute(
                "UPDATE db_connections SET space_id = $2 WHERE id = $1", perso_base, romans
            )
            await _forge(conn, "github", gh, owner=libraire, space=poesie)
            await _database(conn, "catalogue", pg, owner=libraire, space=poesie)
            # Le slug reste unique dans l'espace, toutes connexions confondues.
            with pytest.raises(asyncpg.UniqueViolationError):
                await _forge(conn, "depot", gh, owner=libraire, space=romans, identity="x")
            with pytest.raises(asyncpg.UniqueViolationError):
                await _database(conn, "stock", pg, owner=libraire, space=romans)
            # Elle ne devient jamais la connexion de dépôt d'un espace…
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                async with conn.transaction():
                    await conn.execute(
                        "UPDATE git_spaces SET connection_id = $1 WHERE id = $2",
                        perso_forge,
                        romans,
                    )
            # … ni ne porte un jeton de flux, second secret d'une connexion d'espace.
            feed = await _secret(conn, "flux", "gitlab_feed", owner=libraire)
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    "UPDATE connections SET feed_secret_slug = $2 WHERE id = $1",
                    perso_forge,
                    feed,
                )
    finally:
        await pool.close()
