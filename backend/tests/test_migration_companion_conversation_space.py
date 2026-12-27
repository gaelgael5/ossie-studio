"""0155 (ticket b8198b6f, Gael 27/12/2026) : sur une base qui a déjà des conversations avec
le compagnon, chacune est rattachée au dernier espace depuis lequel la personne a écrit ;
sans cet espace, elle est effacée ; la rejouer ne change rien de plus."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import asyncpg
import pytest

from ossie_studio.db import create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, run_migrations
from tests.space_connection_helpers import insert_space

# La reprise se joue sur une base arrêtée à la 0154 : base vide, migrée ici.
pytestmark = pytest.mark.base_vierge

TARGET = 155


def _copy_until(directory: Path, last: int) -> None:
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if int(path.name.split("_", 1)[0]) <= last:
            shutil.copy(path, directory / path.name)


async def _space(conn: asyncpg.Connection) -> uuid.UUID:
    await conn.execute(
        "INSERT INTO secrets (slug, label, category, value_encrypted) "
        "VALUES ('depot', 's', 'github', '\\x00')"
    )
    like = await conn.fetchval(
        "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status) "
        "VALUES ('depot', 'depot', 'github', 'https://example.org', 'depot', 'i', 'valid') "
        "RETURNING id"
    )
    return await insert_space(
        conn, name="Librairie", slug="librairie", like=like, repo_url="https://example.org/a/b"
    )


async def _person(conn: asyncpg.Connection, email: str) -> uuid.UUID:
    """Une personne qui a une conversation avec deux compagnons."""
    user_id: uuid.UUID = await conn.fetchval(
        "INSERT INTO users (email, role) VALUES ($1, 'user') RETURNING id", email
    )
    for companion in ("compagnon-x", "compagnon-y"):
        await conn.execute(
            "INSERT INTO companion_messages (user_id, companion_id, role, content) "
            "VALUES ($1, $2, 'user', 'bonjour')",
            user_id,
            companion,
        )
    await conn.execute(
        "INSERT INTO companion_journal (turn_id, user_id, companion_id, kind, content) "
        "VALUES (gen_random_uuid(), $1, 'compagnon-x', 'user', 'bonjour')",
        user_id,
    )
    return user_id


async def _stored(conn: asyncpg.Connection) -> set[tuple[uuid.UUID, str, uuid.UUID | None]]:
    rows = await conn.fetch("SELECT user_id, companion_id, space_id FROM companion_messages")
    return {(row["user_id"], row["companion_id"], row["space_id"]) for row in rows}


async def test_chaque_conversation_rejoint_le_dernier_espace_de_la_personne(
    tmp_path: Path, test_database: str
) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    _copy_until(directory, TARGET - 1)
    pool = await create_pool(test_database.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        assert await run_migrations(pool, directory) == TARGET - 1
        async with pool.acquire() as conn:
            space = await _space(conn)
            libraire = await _person(conn, "libraire@example.com")
            await conn.execute(
                "INSERT INTO companion_pages (user_id, path, space_id) VALUES ($1, '/', $2)",
                libraire,
                space,
            )
            # Son dernier espace a été supprimé depuis : la page l'a perdu (0088).
            parti = await _person(conn, "parti@example.com")
            await conn.execute(
                "INSERT INTO companion_pages (user_id, path) VALUES ($1, '/')", parti
            )
            # Aucune page connue : conversation d'avant la 0088.
            await _person(conn, "ancien@example.com")

        _copy_until(directory, TARGET)
        assert await run_migrations(pool, directory) == TARGET

        async with pool.acquire() as conn:
            attached = {(libraire, c, space) for c in ("compagnon-x", "compagnon-y")}
            assert await _stored(conn) == attached
            assert await conn.fetchval("SELECT count(*) FROM companion_journal") == 3

            # Rejouée après coup : une conversation sans espace écrite depuis est gardée, et
            # n'est pas rattachée.
            await conn.execute(
                "INSERT INTO companion_messages (user_id, companion_id, role, content) "
                "VALUES ($1, 'compagnon-x', 'user', 'sans espace')",
                libraire,
            )
            (script,) = directory.glob(f"{TARGET:04d}_*.sql")
            await conn.execute(script.read_text(encoding="utf-8"))
            assert await _stored(conn) == attached | {(libraire, "compagnon-x", None)}

            # L'espace supprimé emporte sa conversation, sans être retenu par elle.
            await conn.execute("DELETE FROM git_spaces WHERE id = $1", space)
            assert await _stored(conn) == {(libraire, "compagnon-x", None)}
    finally:
        await pool.close()
