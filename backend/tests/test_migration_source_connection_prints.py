"""0157 (ticket 7ed258bb) : sur une base d'essai qui a des connexions d'espace, des connexions
personnelles déclarées dans un espace, des connexions personnelles sans espace et une
connexion de l'application (forges et bases), la migration passe sans rien réécrire. Elle
ajoute la table des empreintes, vide ; une empreinte part avec sa branche ou son espace."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import asyncpg
import pytest

from ossie_studio.db import create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, run_migrations
from tests.test_migration_personal_connection_space import _copy_until, _database, _forge, _secret
from tests.test_migration_personal_connection_space import _space as _bare_space

pytestmark = pytest.mark.base_vierge

TARGET = 157

_TABLES = ("connections", "db_connections", "secrets", "git_spaces", "space_branches")


async def _space(conn: asyncpg.Connection, name: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Un espace (et sa connexion de dépôt) avec sa branche de base."""
    space = await _bare_space(conn, name)
    branch: uuid.UUID = await conn.fetchval(
        "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
        "VALUES ($1, 'principale', 'principale', 'base', 'work/principale') RETURNING id",
        space,
    )
    return space, branch


async def _snapshot(conn: asyncpg.Connection) -> dict[str, list[asyncpg.Record]]:
    return {
        table: await conn.fetch(f"SELECT * FROM {table} ORDER BY id::text")  # noqa: S608
        for table in _TABLES
    }


async def test_la_reprise_garde_tout_et_ajoute_les_empreintes_vides(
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
            romans, romans_base = await _space(conn, "romans")
            gh = await _secret(conn, "gh-libraire", "github", owner=libraire)
            pg = await _secret(conn, "pg-libraire", "postgres", owner=libraire)
            # Personnelles sans espace (d'avant 0156), personnelles de l'espace, de
            # l'application, et une base de l'espace.
            await _forge(conn, "github", gh, owner=libraire)
            await _database(conn, "catalogue", pg, owner=libraire)
            await _forge(conn, "github-romans", gh, owner=libraire, space=romans, identity="r")
            await _database(conn, "catalogue-romans", pg, owner=libraire, space=romans)
            await _forge(conn, "appli", await _secret(conn, "gh-appli", "github"))
            await _database(
                conn, "stock", await _secret(conn, "pg-romans", "postgres", space=romans),
                space=romans,
            )  # fmt: skip
            before = await _snapshot(conn)

        shutil.copy(next(MIGRATIONS_DIR.glob(f"{TARGET:04d}_*.sql")), directory)
        assert await run_migrations(pool, directory) == TARGET

        async with pool.acquire() as conn:
            assert await _snapshot(conn) == before
            assert await conn.fetchval("SELECT count(*) FROM source_connection_prints") == 0
            relecteur = await conn.fetchval(
                "INSERT INTO users (email, role) VALUES ('relecteur@example.com', 'user') "
                "RETURNING id"
            )
            # Une empreinte par source, branche et valeur ; elle part avec sa branche.
            for digest in ("a" * 64, "b" * 64, "a" * 64):
                await conn.execute(
                    "INSERT INTO source_connection_prints (space_id, branch_id, source_slug, "
                    "digest, recorded_by) VALUES ($1, $2, 'catalogue', $3, $4) "
                    "ON CONFLICT DO NOTHING",
                    romans,
                    romans_base,
                    digest,
                    relecteur,
                )
            assert await conn.fetchval("SELECT count(*) FROM source_connection_prints") == 2
            await conn.execute("DELETE FROM users WHERE id = $1", relecteur)
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM source_connection_prints WHERE recorded_by IS NULL"
                )
                == 2
            )
            await conn.execute("DELETE FROM space_branches WHERE id = $1", romans_base)
            assert await conn.fetchval("SELECT count(*) FROM source_connection_prints") == 0
    finally:
        await pool.close()
