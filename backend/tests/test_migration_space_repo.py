"""0143 (ticket fd8c350e, critère 6) : sur une base d'essai avec des espaces et des
surveillances, chaque espace reçoit une connexion de dépôt qui lui appartient, faite de
celle qu'il citait ; la reprise ne fait pas d'erreur et rien ne reste sur une connexion de
personne."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import asyncpg
import pytest

from ossie_studio.connections.space_connections import db_space_repo_connection
from ossie_studio.db import create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, run_migrations
from ossie_studio.spaces.service import db_get_space

# La reprise se joue sur une base arrêtée à la 0142 : base vide, migrée ici.
pytestmark = pytest.mark.base_vierge

TARGET = 143


def _copy_until(directory: Path, last: int) -> None:
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if int(path.name.split("_", 1)[0]) <= last:
            shutil.copy(path, directory / path.name)


async def _secret(conn: asyncpg.Connection, slug: str, category: str, value: bytes) -> str:
    await conn.execute(
        "INSERT INTO secrets (slug, label, category, value_encrypted, shared) "
        "VALUES ($1, $1, $2, $3, false)",
        slug,
        category,
        value,
    )
    return slug


async def _give(conn: asyncpg.Connection, space: uuid.UUID, slug: str) -> None:
    await conn.execute("UPDATE secrets SET space_id = $1 WHERE slug = $2", space, slug)


async def _connection(
    conn: asyncpg.Connection,
    *,
    slug: str,
    forge: str,
    url: str,
    identity: str,
    secret: str,
    owner: uuid.UUID | None = None,
    space: uuid.UUID | None = None,
) -> uuid.UUID:
    value: uuid.UUID = await conn.fetchval(
        "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status, "
        "owner_id, space_id) VALUES ($1, $1, $2, $3, $4, $5, 'valid', $6, $7) RETURNING id",
        slug,
        forge,
        url,
        secret,
        identity,
        owner,
        space,
    )
    return value


async def _space(conn: asyncpg.Connection, name: str, connection: uuid.UUID, url: str) -> uuid.UUID:
    value: uuid.UUID = await conn.fetchval(
        "INSERT INTO git_spaces (name, slug, connection_id, repo_url, last_probe_status) "
        "VALUES ($1, $1, $2, $3, 'valid') RETURNING id",
        name,
        connection,
        url,
    )
    return value


async def test_chaque_espace_recoit_sa_connexion_de_depot(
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
            # Une connexion personnelle qui sert deux espaces, une de l'application.
            perso = await _connection(
                conn,
                slug="github",
                forge="github",
                url="https://github.example.com",
                identity="libraire",
                secret=await _secret(conn, "jeton-perso", "github", b"perso"),
                owner=libraire,
            )
            appli = await _connection(
                conn,
                slug="gitlab",
                forge="gitlab",
                url="https://gitlab.example.com",
                identity="robot",
                secret=await _secret(conn, "jeton-appli", "gitlab", b"appli"),
            )
            romans = await _space(conn, "romans", perso, "https://github.example.com/o/romans")
            poesie = await _space(conn, "poesie", perso, "https://github.example.com/o/poesie")
            essais = await _space(conn, "essais", appli, "https://gitlab.example.com/o/essais")
            # « romans » a déjà une connexion d'espace au slug « github », sur un autre
            # compte : la copie prend un autre slug. « poesie » en a une sur le même compte :
            # elle sert telle quelle.
            await _connection(
                conn,
                slug="github",
                forge="github",
                url="https://github.example.com",
                identity="autre",
                secret=await _secret(conn, "espace-romans", "github", b"autre"),
                space=romans,
            )
            await conn.execute(
                "UPDATE secrets SET space_id = $1 WHERE slug = $2", romans, "espace-romans"
            )
            deja = await _connection(
                conn,
                slug="depot",
                forge="github",
                url="https://github.example.com",
                identity="libraire",
                secret=await _secret(conn, "espace-poesie", "github", b"deja"),
                space=poesie,
            )
            await conn.execute(
                "UPDATE secrets SET space_id = $1 WHERE slug = $2", poesie, "espace-poesie"
            )
            # Identifiants personnels : celui de la connexion de dépôt suit, l'autre part.
            await conn.execute(
                "INSERT INTO personal_credentials (user_id, connection_id, value_encrypted, "
                "status) VALUES ($1, $2, 'cle', 'valide'), ($1, $3, NULL, 'a_saisir')",
                libraire,
                perso,
                await _connection(
                    conn,
                    slug="hors-depot",
                    forge="github",
                    url="https://github.example.com",
                    identity="hors",
                    secret=await _secret(conn, "jeton-hors", "github", b"hors"),
                    owner=libraire,
                ),
            )
            # Surveillances GitLab : celle de l'espace « essais » a son jeton de flux confié
            # à l'adresse de la connexion ; celle de la source à une autre adresse.
            flux = await _secret(conn, "flux-appli", "gitlab_feed", b"flux")
            source_conn = await _connection(
                conn,
                slug="forge-source",
                forge="gitlab",
                url="https://gitlab.example.com",
                identity="lecteur",
                secret=await _secret(conn, "espace-essais", "gitlab", b"lecteur"),
                space=essais,
            )
            await conn.execute(
                "UPDATE secrets SET space_id = $1 WHERE slug = $2", essais, "espace-essais"
            )
            await conn.execute(
                "INSERT INTO branch_watches (space_id, kind, source_slug, enabled, "
                "feed_secret_slug, feed_url, connection_slug) VALUES "
                "($1, 'space', '', true, $2, 'https://gitlab.example.com/', ''), "
                "($1, 'source', 'catalogue', true, $2, 'https://ailleurs.example.org', "
                "'forge-source')",
                essais,
                flux,
            )

        _copy_until(directory, TARGET)
        assert await run_migrations(pool, directory) == TARGET

        async with pool.acquire() as conn:
            for space_id in (romans, poesie, essais):
                space = await db_get_space(conn, space_id)
                assert space is not None
                repo = await db_space_repo_connection(conn, space)
                # L'espace s'ouvre : sa connexion de dépôt est la sienne, sans propriétaire.
                assert repo is not None and repo.space_id == space_id and repo.owner_id is None
                secret = await conn.fetchrow(
                    "SELECT space_id, owner_id FROM secrets WHERE slug = $1", repo.secret_slug
                )
                assert secret["space_id"] == space_id and secret["owner_id"] is None

            romans_repo = await db_space_repo_connection(conn, await db_get_space(conn, romans))
            poesie_repo = await db_space_repo_connection(conn, await db_get_space(conn, poesie))
            essais_repo = await db_space_repo_connection(conn, await db_get_space(conn, essais))
            assert romans_repo and poesie_repo and essais_repo
            # Une copie par espace, même jeton ; le slug pris dans « romans » est suffixé.
            assert romans_repo.slug == "github-2" and romans_repo.identity == "libraire"
            assert poesie_repo.id == deja
            assert essais_repo.forge == "gitlab" and essais_repo.identity == "robot"
            values = {
                row["slug"]: row["value_encrypted"]
                for row in await conn.fetch("SELECT slug, value_encrypted FROM secrets")
            }
            assert values[romans_repo.secret_slug] == b"perso"
            assert values[essais_repo.secret_slug] == b"appli"
            # Les connexions d'origine restent telles quelles.
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM connections WHERE id = ANY($1::uuid[]) "
                    "AND space_id IS NULL",
                    [perso, appli],
                )
                == 2
            )
            assert (
                await conn.fetchval("SELECT owner_id FROM connections WHERE id = $1", perso)
                == libraire
            )

            # L'identifiant personnel suit chaque connexion de dépôt ; l'autre est parti.
            creds = await conn.fetch(
                "SELECT connection_id, status, value_encrypted FROM personal_credentials"
            )
            assert {(r["connection_id"], r["status"]) for r in creds} == {
                (romans_repo.id, "valide"),
                (poesie_repo.id, "valide"),
            }

            # Le jeton de flux de l'espace passe sur sa connexion de dépôt, en copie de
            # l'espace ; celui confié à une autre adresse ne passe pas.
            assert essais_repo.feed_secret_slug is not None
            feed = await conn.fetchrow(
                "SELECT space_id, value_encrypted, category FROM secrets WHERE slug = $1",
                essais_repo.feed_secret_slug,
            )
            assert feed["space_id"] == essais and feed["value_encrypted"] == b"flux"
            assert feed["category"] == "gitlab_feed"
            assert (
                await conn.fetchval(
                    "SELECT feed_secret_slug FROM connections WHERE id = $1", source_conn
                )
                is None
            )
            columns = {
                row["column_name"]
                for row in await conn.fetch(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'branch_watches'"
                )
            }
            assert "feed_secret_slug" not in columns and "feed_url" not in columns

            # La base refuse désormais un espace sur une connexion qui n'est pas la sienne.
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                async with conn.transaction():
                    await conn.execute(
                        "UPDATE git_spaces SET connection_id = $1 WHERE id = $2", perso, romans
                    )
            # Supprimer un espace emporte sa connexion de dépôt.
            await conn.execute("DELETE FROM git_spaces WHERE id = $1", essais)
            assert (
                await conn.fetchval("SELECT count(*) FROM connections WHERE space_id = $1", essais)
                == 0
            )
    finally:
        await pool.close()
