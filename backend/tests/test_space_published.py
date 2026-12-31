"""« Cet espace a-t-il déjà été publié ? » (`GET /api/spaces/{id}/published`) : l'accueil
montre les étapes de départ jusqu'à la première publication fusionnée dans l'espace, quelle
que soit la personne qui l'a faite (décision de Gael, 30/12/2026)."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.db import create_pool
from ossie_studio.db.migrate import MIGRATIONS_DIR, run_migrations
from ossie_studio.drafts import settle
from tests import fake_forge
from tests.conftest import db_fetchval, wire_fake_idp
from tests.space_fixture import ApiSpace, draft_write, make_api_space, set_credential
from tests.test_migration_personal_connection_space import _copy_until, _space
from tests.test_publication_branches import OBJ, _caps, _draft_count, _forge_pulls, _publish

TARGET = 159


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
def forge(app: FastAPI, sp: ApiSpace) -> Any:
    fake = fake_forge.fake_github_app()
    wire_fake_idp(app, fake)
    return fake


@pytest.fixture(autouse=True)
def _reread_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settle, "RECONCILE_EVERY_SECONDS", 0)


async def _published(sp: ApiSpace) -> bool:
    response = await sp.client.get(f"/api/spaces/{sp.space_id}/published")
    assert response.status_code == 200, response.text
    body: dict[str, bool] = response.json()
    assert set(body) == {"published"}
    return body["published"]


async def _open_pr(app: FastAPI, sp: ApiSpace) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_open")
    response = await _publish(sp)
    assert response.status_code == 200 and response.json()["outcome"] == "pr", response.text


async def test_un_espace_neuf_puis_une_modification_ne_comptent_pas(
    app: FastAPI, sp: ApiSpace
) -> None:
    assert await _published(sp) is False
    await draft_write(app, sp, OBJ, {"a": 1})
    assert await _published(sp) is False


async def test_publication_fusionnee_tout_de_suite(app: FastAPI, sp: ApiSpace, forge: Any) -> None:
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    assert (await _publish(sp)).json()["outcome"] == "merged"
    assert await _published(sp) is True


async def test_en_attente_puis_fusionnee_directement_sur_la_forge(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Une PR ouverte ne compte pas. Fusionnée sur la forge, hors d'Ossie, elle compte dès
    la lecture suivante, sans passer par la page Publier."""
    await _open_pr(app, sp)
    assert await _published(sp) is False
    [pull] = _forge_pulls(forge)
    pull["state"], pull["merged"] = "closed", True
    assert await _published(sp) is True
    assert await _draft_count(sp) == 0


async def test_refusee_sur_la_forge_ne_compte_pas(app: FastAPI, sp: ApiSpace, forge: Any) -> None:
    await _open_pr(app, sp)
    [pull] = _forge_pulls(forge)
    pull["state"] = "closed"
    assert await _published(sp) is False


async def test_forge_injoignable_l_espace_reste_non_publie(
    app: FastAPI, sp: ApiSpace, forge: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _open_pr(app, sp)
    [pull] = _forge_pulls(forge)
    pull["state"], pull["merged"] = "closed", True
    monkeypatch.setattr(fake_forge, "READ_FAILURES", [503])
    assert await _published(sp) is False
    assert await _published(sp) is True


async def test_le_compte_de_l_auteur_supprime_l_espace_reste_publie(
    app: FastAPI, sp: ApiSpace, forge: Any
) -> None:
    """Les publications réglées partent avec le compte de leur auteur : l'espace, lui, a
    bien été publié, et les étapes de départ ne reviennent pas."""
    await draft_write(app, sp, OBJ, {"a": 1})
    await set_credential(app, sp)
    await _caps(app, "spaces:pr_merge")
    assert (await _publish(sp)).status_code == 200
    async with app.state.pool.acquire() as conn:
        author = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ('ana@example.org', 'user') RETURNING id"
        )
        await conn.execute("UPDATE publications SET user_id = $1", author)
        await conn.execute("DELETE FROM users WHERE id = $1", author)
    assert await db_fetchval(app, "SELECT count(*) FROM publications") == 0
    assert await _published(sp) is True


async def test_sans_droit_de_lire_l_espace_et_espace_inconnu(app: FastAPI, sp: ApiSpace) -> None:
    unknown = await sp.client.get(f"/api/spaces/{uuid.uuid4()}/published")
    assert unknown.status_code == 404 and unknown.json()["error"] == "space_not_found"
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('sans-espace', $1) RETURNING id",
            ["definitions:read"],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE is_bootstrap", profile)
    refused = await sp.client.get(f"/api/spaces/{sp.space_id}/published")
    assert refused.status_code == 403


@pytest.mark.base_vierge
async def test_les_espaces_deja_publies_sont_repris(tmp_path: Path, test_database: str) -> None:
    """Migration 0159 : un espace qui a une publication fusionnée est repris à la date de la
    première ; une publication en attente ou retirée ne compte pas."""
    directory = tmp_path / "migrations"
    directory.mkdir()
    _copy_until(directory, TARGET - 1)
    pool = await create_pool(test_database.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        assert await run_migrations(pool, directory) == TARGET - 1
        async with pool.acquire() as conn:
            person = await conn.fetchval(
                "INSERT INTO users (email, role) VALUES ('libraire@example.com', 'user') "
                "RETURNING id"
            )
            spaces = {name: await _space(conn, name) for name in ("romans", "poesie", "essais")}
            rows = [
                ("romans", "merged", "2026-12-10"),
                ("romans", "merged", "2026-12-08"),
                ("poesie", "pending", "2026-12-09"),
                ("poesie", "withdrawn", "2026-12-08"),
            ]
            for name, status, day in rows:
                branch = await conn.fetchval(
                    "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
                    "VALUES ($1, 'b', 'b', 'base', 'b') ON CONFLICT (space_id, slug) "
                    "DO UPDATE SET label = 'b' RETURNING id",
                    spaces[name],
                )
                await conn.execute(
                    "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, "
                    "target_ref, outcome, status, updated_at) "
                    "VALUES ($1, $2, $3, 'ossie/x/b', 'b', 'ready', $4, $5::text::timestamptz)",
                    spaces[name],
                    branch,
                    person,
                    status,
                    day,
                )

        shutil.copy(next(MIGRATIONS_DIR.glob(f"{TARGET:04d}_*.sql")), directory)
        assert await run_migrations(pool, directory) == TARGET
        async with pool.acquire() as conn:
            first = {
                r["name"]: r["day"]
                for r in await conn.fetch(
                    "SELECT name, first_published_at::date::text AS day FROM git_spaces"
                )
            }
        assert first == {"romans": "2026-12-08", "poesie": None, "essais": None}
    finally:
        await pool.close()
