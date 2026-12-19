"""0146 (ticket 5f912462, Gael 19/12/2026 : « Garder le journal ») : sur une base qui a déjà
des échanges au journal du compagnon, la migration fige l'adresse de chaque personne sur
ses lignes, et supprimer un compte n'efface plus ses échanges."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ossie_studio.db import create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, run_migrations

# La reprise se joue sur une base arrêtée à la 0145 : base vide, migrée ici.
pytestmark = pytest.mark.base_vierge

TARGET = 146


def _copy_until(directory: Path, last: int) -> None:
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if int(path.name.split("_", 1)[0]) <= last:
            shutil.copy(path, directory / path.name)


async def test_les_echanges_gardent_leur_adresse_et_survivent_au_compte(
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
            lecteur = await conn.fetchval(
                "INSERT INTO users (email, role) VALUES ('lecteur@example.org', 'user') "
                "RETURNING id"
            )
            for user, kind in ((libraire, "user"), (libraire, "assistant"), (lecteur, "user")):
                await conn.execute(
                    "INSERT INTO companion_journal (turn_id, user_id, companion_id, kind) "
                    "VALUES (gen_random_uuid(), $1, 'compagnon-x', $2)",
                    user,
                    kind,
                )

        _copy_until(directory, TARGET)
        assert await run_migrations(pool, directory) == TARGET

        async with pool.acquire() as conn:
            labels = await conn.fetch(
                "SELECT user_label, count(*) AS n FROM companion_journal "
                "GROUP BY user_label ORDER BY user_label"
            )
            assert [(row["user_label"], row["n"]) for row in labels] == [
                ("lecteur@example.org", 1),
                ("libraire@example.com", 2),
            ]
            # Plus de clé étrangère : le compte part, ses échanges restent.
            await conn.execute("DELETE FROM users WHERE id = $1", libraire)
            kept = await conn.fetch(
                "SELECT user_id, user_label FROM companion_journal WHERE user_id = $1",
                libraire,
            )
            assert [(row["user_id"], row["user_label"]) for row in kept] == [
                (libraire, "libraire@example.com"),
                (libraire, "libraire@example.com"),
            ]
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM pg_constraint "
                    "WHERE conrelid = 'companion_journal'::regclass AND contype = 'f'"
                )
                == 0
            )
    finally:
        await pool.close()
