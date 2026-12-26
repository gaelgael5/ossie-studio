"""Supprimer un espace emporte tout ce que la base range pour lui.

L'index des documents en fait partie : ses fichiers citent leurs contenus sans effacement en
cascade, et la base refusait de supprimer un espace dont des documents étaient indexés."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.doc_index.store import ViewKey, db_ensure_view
from ossie_studio.spaces.service import db_delete_space
from tests.conftest import db_fetchrow, db_fetchval
from tests.space_connection_helpers import add_api_connection, insert_space
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space

BRANCH = "work/principale"
INDEX = ("doc_index_view", "doc_index_content")
CONNECTIONS = ("connections", "db_connections", "api_connections", "secrets")


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/objets/application/app-01.yaml": (
                "cle: APP-01\ntype: application\nnom: Caisse\n"
            ),
        },
    )
    return api_space


async def _index(app: FastAPI, space: ApiSpace) -> int:
    """Indexe la branche publiée et le brouillon ; rend le nombre de fichiers rangés."""
    workdir = await admin_workdir(app, space)
    await workdir.compare_index(uuid.UUID(space.space_id), BRANCH, space.url, "x", None)
    count = await db_fetchval(app, "SELECT count(*) FROM doc_index_file")
    assert isinstance(count, int)
    return count


async def _left(app: FastAPI, table: str, space_id: str) -> int:
    count = await db_fetchval(
        app,
        f"SELECT count(*) FROM {table} WHERE space_id = $1",  # noqa: S608
        uuid.UUID(space_id),
    )
    assert isinstance(count, int)
    return count


async def _other_space(app: FastAPI) -> uuid.UUID:
    """Un second espace, avec une vue et un contenu indexé, qui doit rester intact."""
    async with app.state.pool.acquire() as conn:
        like = await conn.fetchval("SELECT id FROM connections WHERE space_id IS NULL LIMIT 1")
        other = await insert_space(
            conn, name="autre", repo_url="https://github.com/acme/autre", like=like
        )
        branch = await conn.fetchval(
            "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
            "VALUES ($1, 'Principale', 'principale', 'work', 'work/principale') RETURNING id",
            other,
        )
        await _index_one_file(conn, ViewKey(other, branch))
    return other


async def _index_one_file(conn: asyncpg.Connection, key: ViewKey) -> None:
    view = await db_ensure_view(conn, key)
    content = await conn.fetchval(
        "INSERT INTO doc_index_content (space_id, path, blob, indexer_version) "
        "VALUES ($1, 'a.yaml', 'aa', 1) RETURNING id",
        key.space_id,
    )
    await conn.execute(
        "INSERT INTO doc_index_file (view_id, path, content_id) VALUES ($1, 'a.yaml', $2)",
        view.id,
        content,
    )


async def test_un_espace_indexe_se_supprime(app: FastAPI, space: ApiSpace) -> None:
    assert await _index(app, space) > 0
    other = await _other_space(app)

    response = await space.client.delete(f"/api/spaces/{space.space_id}")

    assert response.status_code == 204, response.text
    for table in INDEX:
        assert await _left(app, table, space.space_id) == 0, table
        assert await _left(app, table, str(other)) == 1, table
    assert await db_fetchval(app, "SELECT count(*) FROM doc_index_file") == 1
    audit = await db_fetchrow(
        app, "SELECT object_id FROM audit_log WHERE object_type = 'space' AND action = 'deleted'"
    )
    assert audit is not None
    assert audit["object_id"] == space.space_id


async def test_un_espace_avec_une_connexion_d_api_se_supprime(
    app: FastAPI, space: ApiSpace
) -> None:
    await add_api_connection(
        app, space.space_id, base_url="https://api.example.com", value="jeton-de-test"
    )
    assert await _left(app, "api_connections", space.space_id) == 1

    response = await space.client.delete(f"/api/spaces/{space.space_id}")

    assert response.status_code == 204, response.text
    for table in CONNECTIONS:
        assert await _left(app, table, space.space_id) == 0, table


async def test_suppression_pendant_une_indexation(app: FastAPI, space: ApiSpace) -> None:
    """Un fichier en cours de rangement dans l'index : la suppression l'attend, puis
    l'emporte avec le reste."""
    key = ViewKey(uuid.UUID(space.space_id), uuid.UUID(space.branch_id))
    async with app.state.pool.acquire() as writer:
        writing = writer.transaction()
        await writing.start()
        await _index_one_file(writer, key)
        deletion = asyncio.create_task(space.client.delete(f"/api/spaces/{space.space_id}"))
        done, _ = await asyncio.wait({deletion}, timeout=0.5)
        assert not done
        await writing.commit()
    response = await asyncio.wait_for(deletion, 10)

    assert response.status_code == 204, response.text
    for table in INDEX:
        assert await _left(app, table, space.space_id) == 0, table


async def test_espace_absent(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        assert await db_delete_space(conn, uuid.uuid4()) is False


async def test_les_liens_qui_peuvent_bloquer_sont_tous_connus(app: FastAPI) -> None:
    """Un lien sans cascade entre deux tables qui partent avec un espace peut faire refuser sa
    suppression, sauf si la table qui cite est rattachée elle-même à l'espace : ses lignes
    partent alors avant le contrôle. Un nouveau lien trouvé ici se traite dans
    `db_delete_space`."""
    async with app.state.pool.acquire() as conn:
        links = await conn.fetch(
            """
            SELECT conrelid::regclass::text AS child, confrelid::regclass::text AS parent,
                   confdeltype::text AS on_delete, condeferred AS deferred
            FROM pg_constraint WHERE contype = 'f'
            """
        )
    cascades = {(k["child"], k["parent"]) for k in links if k["on_delete"] == "c"}
    leaving = {"git_spaces"}
    while new := {child for child, parent in cascades if parent in leaving} - leaving:
        leaving |= new
    blocking = {
        (k["child"], k["parent"])
        for k in links
        if {k["child"], k["parent"]} <= leaving
        and k["on_delete"] in ("a", "r")
        and not k["deferred"]
        and (k["child"], "git_spaces") not in cascades
    }
    assert blocking == {("doc_index_file", "doc_index_content")}
