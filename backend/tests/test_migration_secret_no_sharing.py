"""0145 (ticket b8e6820c, critère 7) : sur une base d'essai qui a des secrets partagés et des
cibles autorisées, la migration passe ; le partage et les cibles disparaissent, chaque secret
garde sa valeur et sa sorte (personne, connexion d'espace, application), et le secret d'une
connexion d'espace ne peut toujours pas avoir de propriétaire."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import asyncpg
import pytest

from ossie_studio.db import create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, run_migrations

# La reprise se joue sur une base arrêtée à la 0144 : base vide, migrée ici.
pytestmark = pytest.mark.base_vierge

TARGET = 145


def _copy_until(directory: Path, last: int) -> None:
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if int(path.name.split("_", 1)[0]) <= last:
            shutil.copy(path, directory / path.name)


async def _secret(
    conn: asyncpg.Connection,
    slug: str,
    *,
    shared: bool = False,
    targets: list[str] | None = None,
    owner: uuid.UUID | None = None,
    space: uuid.UUID | None = None,
) -> None:
    await conn.execute(
        "INSERT INTO secrets (slug, label, category, value_encrypted, shared, allowed_targets, "
        "owner_id, space_id) VALUES ($1, $1, 'github', $2, $3, $4, $5, $6)",
        slug,
        slug.encode(),
        shared,
        targets or [],
        owner,
        space,
    )


async def test_le_partage_et_les_cibles_disparaissent(tmp_path: Path, test_database: str) -> None:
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
            # L'espace et sa connexion de dépôt se citent l'un l'autre : la clé de l'espace
            # vers sa connexion n'est vérifiée qu'à la fin de la transaction.
            connection = uuid.uuid4()
            async with conn.transaction():
                space = await conn.fetchval(
                    "INSERT INTO git_spaces (name, slug, connection_id, repo_url, "
                    "last_probe_status) VALUES ('romans', 'romans', $1, "
                    "'https://forge.example.com/o/romans', 'valid') RETURNING id",
                    connection,
                )
                await _secret(conn, "espace", space=space)
                await conn.execute(
                    "INSERT INTO connections (id, label, slug, forge, url, secret_slug, "
                    "identity, last_status, space_id) VALUES ($1, 'depot', 'depot', 'github', "
                    "'https://forge.example.com', 'espace', 'robot', 'valid', $2)",
                    connection,
                    space,
                )
            # À côté du secret de la connexion d'espace : un secret de l'administrateur
            # partagé avec deux cibles, un autre partagé sans cible, un secret de
            # l'application non partagé et un secret personnel.
            await _secret(
                conn,
                "partage-cible",
                shared=True,
                targets=["https://forge.example.com", "db.example.org:5432"],
            )
            await _secret(conn, "partage-seul", shared=True)
            await _secret(conn, "application", targets=["https://forge.example.com"])
            await _secret(conn, "personnel", owner=libraire)

        _copy_until(directory, TARGET)
        assert await run_migrations(pool, directory) == TARGET

        async with pool.acquire() as conn:
            columns = {
                row["column_name"]
                for row in await conn.fetch(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'secrets'"
                )
            }
            assert "shared" not in columns
            assert "allowed_targets" not in columns
            rows = {
                row["slug"]: row
                for row in await conn.fetch(
                    "SELECT slug, owner_id, space_id, value_encrypted FROM secrets"
                )
            }
            assert set(rows) == {
                "partage-cible",
                "partage-seul",
                "application",
                "personnel",
                "espace",
            }
            # Chaque secret garde sa valeur. Les secrets partagés deviennent de simples
            # secrets de l'application : ni propriétaire, ni espace.
            for slug, row in rows.items():
                assert bytes(row["value_encrypted"]) == slug.encode()
            for slug in ("partage-cible", "partage-seul", "application"):
                assert rows[slug]["owner_id"] is None and rows[slug]["space_id"] is None
            assert rows["personnel"]["owner_id"] == libraire
            assert rows["espace"]["space_id"] == space and rows["espace"]["owner_id"] is None

            # Le secret d'une connexion d'espace ne prend toujours pas de propriétaire.
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    "UPDATE secrets SET owner_id = $1 WHERE slug = 'espace'", libraire
                )
            # Un secret personnel n'a plus de contrainte de partage : il se crée sans.
            await conn.execute(
                "INSERT INTO secrets (slug, label, category, value_encrypted, owner_id) "
                "VALUES ('autre', 'autre', 'github', 'x', $1)",
                libraire,
            )
    finally:
        await pool.close()
