"""Index de travail des collectes (`scan_files`), par (espace, source) depuis la décision de
Gael (ticket e59f8a26, migration 0097) : écriture, lecture, nettoyage, et la migration
devant une base où l'index était par branche."""

from __future__ import annotations

import uuid
from pathlib import Path

import asyncpg
import pytest
from fastapi import FastAPI

from ossie_studio.sources.collect import FileStatus
from ossie_studio.sources.scan_service import (
    db_delete_orphan_scan_files,
    db_list_scan_files,
    db_replace_scan_files,
)
from tests.test_raw_store import _space

MIGRATION = (
    Path(__file__).parents[1] / "src/ossie_studio/db/migrations/0097_scan_files_per_space.sql"
).read_text(encoding="utf-8")


@pytest.fixture
async def conn(app: FastAPI) -> asyncpg.Connection:
    async with app.state.pool.acquire() as connection:
        yield connection


def _files(*paths: str) -> list[FileStatus]:
    return [FileStatus(path=p, crc="c", cible="raw", statut="traite") for p in paths]


async def _paths(conn: asyncpg.Connection, space_id: uuid.UUID, slug: str) -> list[str]:
    return [f.path for f in await db_list_scan_files(conn, space_id=space_id, source_slug=slug)]


async def test_remise_a_plat_par_espace_la_derniere_collecte_remplace_l_index(
    conn: asyncpg.Connection,
) -> None:
    # `scan_files` n'a pas de clé étrangère vers l'espace : un identifiant suffit à l'autre.
    space_id, other = await _space(conn), uuid.uuid4()
    await db_replace_scan_files(conn, space_id=space_id, source_slug="api", files=_files("a", "b"))
    await db_replace_scan_files(conn, space_id=other, source_slug="api", files=_files("z"))
    # La collecte suivante, d'où qu'elle soit lancée, remplace l'index de l'espace.
    await db_replace_scan_files(conn, space_id=space_id, source_slug="api", files=_files("c"))
    assert await _paths(conn, space_id, "api") == ["c"]
    assert await _paths(conn, other, "api") == ["z"]  # un autre espace n'est pas touché
    assert await _paths(conn, space_id, "inconnue") == []  # rien trouvé


async def test_un_meme_chemin_deux_fois_pour_une_source_est_refuse_par_la_base(
    conn: asyncpg.Connection,
) -> None:
    """La clé (espace, source, chemin) est unique en base (migration 0097)."""
    space_id = await _space(conn)
    with pytest.raises(asyncpg.UniqueViolationError):
        await db_replace_scan_files(
            conn, space_id=space_id, source_slug="api", files=_files("a", "a")
        )


async def test_nettoyage_a_la_publication_garde_l_index_d_une_source_encore_collectee(
    conn: asyncpg.Connection,
) -> None:
    """La publication d'une suppression sur une branche (`forget_source`) n'efface que
    l'index resté sans raw : celui d'une recollecte venue d'une autre branche reste."""
    space_id = await _space(conn)
    await conn.execute(
        "INSERT INTO raw_collections (space_id, source_slug) VALUES ($1, 'api')", space_id
    )
    for slug in ("api", "orpheline"):
        await db_replace_scan_files(conn, space_id=space_id, source_slug=slug, files=_files("a"))
        await db_delete_orphan_scan_files(conn, space_id=space_id, source_slug=slug)
    assert await _paths(conn, space_id, "api") == ["a"]
    assert await _paths(conn, space_id, "orpheline") == []


# --- La migration 0097 devant un index par branche ----------------------------------------


async def _back_to_branch_key(conn: asyncpg.Connection) -> None:
    """Le schéma d'avant 0097, comme le trouve une base existante."""
    await conn.execute(
        """
        DROP INDEX scan_files_source_path;
        ALTER TABLE scan_files ADD COLUMN branch_slug text NOT NULL DEFAULT '';
        CREATE INDEX idx_scan_files_lookup
            ON scan_files (space_id, branch_slug, source_slug, path);
        ALTER TABLE raw_collections DROP COLUMN source_connection,
            DROP COLUMN source_parameters;
        """
    )


async def _old_row(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch: str, slug: str, path: str, age: int
) -> None:
    await conn.execute(
        "INSERT INTO scan_files (space_id, branch_slug, source_slug, path, crc, statut, "
        "scanned_at) VALUES ($1, $2, $3, $4, 'c', 'traite', now() - make_interval(mins => $5))",
        space_id,
        branch,
        slug,
        path,
        age,
    )


async def test_migration_garde_l_index_de_la_branche_de_la_derniere_collecte(
    conn: asyncpg.Connection,
) -> None:
    space_id = await _space(conn)
    await _back_to_branch_key(conn)
    await conn.execute(
        "INSERT INTO raw_collections (space_id, source_slug, branch_slug) VALUES "
        "($1, 'api', 'work/principale'), ($1, 'crm', 'work/absente'), ($1, 'erp', '')",
        space_id,
    )
    # api : la branche de la dernière collecte gagne, même plus ancienne qu'une autre.
    await _old_row(conn, space_id, "work/principale", "api", "Order.cs", 30)
    await _old_row(conn, space_id, "work/feature", "api", "Old.cs", 1)
    # crm : la branche notée n'a pas de lignes, la plus récemment collectée est gardée.
    await _old_row(conn, space_id, "work/a", "crm", "a.sql", 20)
    await _old_row(conn, space_id, "work/b", "crm", "b.sql", 5)
    # erp : aucune branche notée (collecte d'avant que la branche ne soit inscrite).
    await _old_row(conn, space_id, "work/c", "erp", "c.sql", 10)
    # Une source sans raw en base : son index ne décrit plus rien.
    await _old_row(conn, space_id, "work/principale", "partie", "x.cs", 1)
    await conn.execute(MIGRATION)

    assert await _paths(conn, space_id, "api") == ["Order.cs"]
    assert await _paths(conn, space_id, "crm") == ["b.sql"]
    assert await _paths(conn, space_id, "erp") == ["c.sql"]
    assert await _paths(conn, space_id, "partie") == []
    columns = {
        r["column_name"]
        for r in await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'scan_files'"
        )
    }
    assert "branch_slug" not in columns
    row = await conn.fetchrow(
        "SELECT source_connection, source_parameters FROM raw_collections "
        "WHERE space_id = $1 AND source_slug = 'api'",
        space_id,
    )
    assert (row["source_connection"], row["source_parameters"]) == ("", None)


async def test_migration_doublons_de_chemin_dans_la_branche_gardee(
    conn: asyncpg.Connection,
) -> None:
    """Deux lignes du même chemin dans la branche gardée (deux remises à plat concurrentes) :
    une seule reste, et l'index unique se crée. (La base vierge est celle du banc, qui
    rejoue toutes les migrations.)"""
    await _back_to_branch_key(conn)
    await conn.execute("DELETE FROM scan_files")
    space_id = await _space(conn)
    await conn.execute(
        "INSERT INTO raw_collections (space_id, source_slug, branch_slug) "
        "VALUES ($1, 'api', 'work/principale')",
        space_id,
    )
    await _old_row(conn, space_id, "work/principale", "api", "a.cs", 9)
    await _old_row(conn, space_id, "work/principale", "api", "a.cs", 1)
    await conn.execute(MIGRATION)
    (kept,) = await db_list_scan_files(conn, space_id=space_id, source_slug="api")
    assert kept.path == "a.cs"
    assert await conn.fetchval("SELECT count(*) FROM scan_files") == 1
