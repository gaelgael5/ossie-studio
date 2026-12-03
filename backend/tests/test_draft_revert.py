"""Ticket 0016cb80 : annuler des modifications du brouillon — un objet, un dossier
(toute une source), ou tout le brouillon. L'objet annulé redevient la version publiée."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.drafts.revert import Selection, plan_revert
from ossie_studio.drafts.store import DraftObject
from ossie_studio.errors import ApiError
from ossie_studio.sources.explorer import clear_caches
from tests.conftest import ADMIN_EMAIL
from tests.space_fixture import ApiSpace, draft_write, forge_edit, forge_read, make_api_space
from tests.test_curation_assets import _files

OBJ = "sources/s/raw/O.schema.yaml"
NEW = "sources/s/raw/N.schema.yaml"


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _draft(sp: ApiSpace) -> dict[str, str]:
    body = (await sp.client.get(f"{sp.base}/draft")).json()
    return {o["path"]: o["state"] for o in body["objects"]}


async def _revert(sp: ApiSpace, **body: object) -> dict[str, object]:
    answer = await sp.client.post(f"{sp.base}/draft/revert", json=body)
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


def test_selection_dossier_chemin_ou_tout() -> None:
    objects = [
        DraftObject("sources/app/manifest.yaml", "b1", None),
        DraftObject("sources/app/raw/x.yaml", None, b"x"),
        DraftObject("sources/application/manifest.yaml", "b2", b"y"),
    ]
    reverted, kept = plan_revert(objects, Selection(prefixes=("sources/app/",)))
    assert reverted.paths == ["sources/app/manifest.yaml", "sources/app/raw/x.yaml"]
    assert reverted.created_lost == ["sources/app/raw/x.yaml"]
    # « sources/app/ » ne prend pas « sources/application/ ».
    assert [o.path for o in kept] == ["sources/application/manifest.yaml"]
    assert plan_revert(objects, Selection(everything=True))[1] == []
    with pytest.raises(ApiError):
        Selection()
    with pytest.raises(ApiError):
        Selection(prefixes=("sources/app",))


async def test_annuler_la_suppression_d_une_source(sp: ApiSpace) -> None:
    forge_edit(sp, _files())
    assert (await sp.client.delete(f"{sp.base}/sources/app")).status_code == 204
    assert (await sp.client.get(f"{sp.base}/sources")).json()["sources"] == []
    result = await _revert(sp, prefixes=["sources/app/"])
    assert "sources/app/manifest.yaml" in result["reverted"]  # type: ignore[operator]
    assert result["created_lost"] == []
    sources = (await sp.client.get(f"{sp.base}/sources")).json()["sources"]
    assert [s["slug"] for s in sources] == ["app"]
    assert await _draft(sp) == {}
    # La forge n'a jamais bougé.
    assert forge_read(sp, "sources/app/manifest.yaml") is not None


async def test_annuler_un_objet_modifie_puis_un_objet_cree(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(sp, {OBJ: '{"a": 1}'})
    await draft_write(app, sp, OBJ, {"a": 2})
    await draft_write(app, sp, NEW, {"n": 1})
    assert await _draft(sp) == {OBJ: "modified", NEW: "created"}
    assert await _revert(sp, paths=[OBJ]) == {"reverted": [OBJ], "created_lost": []}
    assert await _draft(sp) == {NEW: "created"}
    assert await _revert(sp, paths=[NEW]) == {"reverted": [NEW], "created_lost": [NEW]}
    assert await _draft(sp) == {}
    # Rejouer : rien à annuler, rien ne change.
    assert await _revert(sp, paths=[NEW]) == {"reverted": [], "created_lost": []}


async def test_tout_annuler(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(sp, {OBJ: '{"a": 1}'})
    await draft_write(app, sp, OBJ, None)
    await draft_write(app, sp, NEW, {"n": 1})
    result = await _revert(sp, all=True)
    assert result == {"reverted": sorted([OBJ, NEW]), "created_lost": [NEW]}
    body = (await sp.client.get(f"{sp.base}/draft")).json()
    assert body["count"] == 0


async def test_refuse_pendant_une_publication_en_attente(app: FastAPI, sp: ApiSpace) -> None:
    await draft_write(app, sp, NEW, {"n": 1})
    async with app.state.pool.acquire() as conn:
        admin = await conn.fetchval("SELECT id FROM users WHERE email = $1", ADMIN_EMAIL)
        await conn.execute(
            "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, "
            "target_ref, outcome, status) VALUES ($1, $2, $3, 'ossie/admin/x', "
            "'work/principale', 'pr', 'pending')",
            uuid.UUID(sp.space_id),
            uuid.UUID(sp.branch_id),
            admin,
        )
    refused = await sp.client.post(f"{sp.base}/draft/revert", json={"all": True})
    assert (refused.status_code, refused.json()["error"]) == (
        409,
        "draft_revert_publication_pending",
    )
    assert await _draft(sp) == {NEW: "created"}


async def test_demande_vide_ou_dossier_mal_forme(sp: ApiSpace) -> None:
    empty = await sp.client.post(f"{sp.base}/draft/revert", json={})
    assert (empty.status_code, empty.json()["error"]) == (400, "draft_revert_empty")
    bad = await sp.client.post(f"{sp.base}/draft/revert", json={"prefixes": ["sources/app"]})
    assert bad.json()["error"] == "draft_revert_prefix_invalid"
