"""Copier un document de raw dans la Documentation, et le rafraîchir quand l'original
change (ticket docflow b390e4c0, epic « Documentation » 7609b4d5).

La copie se crée depuis l'Explorateur raw (`POST /copies`), garde la liaison avec son
original, reste en lecture seule ; l'arborescence dit quand l'original a changé ou
disparu ; `POST /rafraichissements` reprend l'original, à la demande.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import create_plain_user, login
from tests.raw_helpers import source_manifest, store_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
V1 = "# Guide du CRM\n\nVersion 1.\n"
V2 = "# Guide du CRM\n\nVersion 2.\n"
RAW = "sources/crm/raw/docs/guides/crm.md"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, source_manifest("crm"))
    await store_raw(app, api_space.space_id, {RAW: V1})
    return api_space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/documentation{rest}"


async def _draft(space: ApiSpace) -> dict[str, str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"]: o["state"] for o in draft["objects"]}


async def _copy(space: ApiSpace, slug: str, directory: str = "", **extra: Any) -> Any:
    body = {"source": "crm", "path": "guides/crm.md", "directory": directory, "slug": slug}
    return await space.client.post(_url(space, "/copies"), json={**body, **extra})


async def _states(space: ApiSpace) -> dict[str, str]:
    """L'état de l'original de chaque copie, par identité."""
    tree = (await space.client.get(_url(space))).json()
    return {d["id"]: d["origin"]["state"] for d in tree["documents"] if d["nature"] == "raw_copy"}


async def test_copier_un_document_de_raw(space: ApiSpace) -> None:
    """Critères 1 et 2 : la copie arrive dans le répertoire choisi, avec la nature
    « copie de raw » ; tant que l'original n'a pas changé, rien à signaler."""
    made = await space.client.post(_url(space, "/repertoires"), json={"slug": "guides"})
    assert made.status_code == 201, made.text
    copied = await _copy(space, "crm", "guides")
    assert copied.status_code == 201, copied.text
    copy = copied.json()
    assert (copy["id"], copy["nature"], copy["readonly"]) == ("guides/crm", "raw_copy", True)
    assert (copy["title"], copy["text"], copy["state"]) == ("Guide du CRM", V1, "created")
    assert copy["origin"] == {"source": "crm", "path": "guides/crm.md", "state": "current"}
    assert await _draft(space) == {
        "documentation/guides/repertoire.yaml": "created",
        "documentation/guides/crm.md": "created",
        "documentation/guides/crm.extend.yaml": "created",
    }
    # La copie ne s'édite pas.
    refused = await space.client.put(_url(space, "/documents/guides/crm"), json={"text": "x"})
    assert (refused.status_code, refused.json()["error"]) == (409, "documentation_readonly")


async def test_original_modifie_puis_rafraichi(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : une collecte modifie l'original, la copie le dit ; après Rafraîchir,
    son contenu est celui de l'original et il n'y a plus rien à signaler."""
    assert (await _copy(space, "crm")).status_code == 201
    assert await _states(space) == {"crm": "current"}
    await store_raw(app, space.space_id, {RAW: V2})
    assert await _states(space) == {"crm": "changed"}
    # Rien ne se met à jour seul : le texte est toujours celui de la copie.
    before = (await space.client.get(_url(space, "/documents/crm"))).json()
    assert (before["text"], before["origin"]["state"]) == (V1, "changed")
    refreshed = await space.client.post(_url(space, "/rafraichissements"), json={"id": "crm"})
    assert refreshed.status_code == 200, refreshed.text
    after = refreshed.json()
    assert (after["text"], after["origin"]["state"], after["nature"]) == (V2, "current", "raw_copy")
    assert await _states(space) == {"crm": "current"}


async def test_deux_copies_du_meme_original(app: FastAPI, space: ApiSpace) -> None:
    """Critère 4 : un original se copie deux fois ; rafraîchir une copie laisse l'autre
    signalée jusqu'à son propre rafraîchissement."""
    await space.client.post(_url(space, "/repertoires"), json={"slug": "archives"})
    assert (await _copy(space, "crm")).status_code == 201
    assert (await _copy(space, "crm", "archives")).status_code == 201
    await store_raw(app, space.space_id, {RAW: V2})
    assert await _states(space) == {"crm": "changed", "archives/crm": "changed"}
    one = await space.client.post(_url(space, "/rafraichissements"), json={"id": "crm"})
    assert one.status_code == 200, one.text
    assert await _states(space) == {"crm": "current", "archives/crm": "changed"}
    other = await space.client.post(_url(space, "/rafraichissements"), json={"id": "archives/crm"})
    assert other.status_code == 200, other.text
    assert await _states(space) == {"crm": "current", "archives/crm": "current"}


async def test_original_disparu(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : l'original disparaît de raw ; la copie reste lisible, l'état le dit,
    et le rafraîchissement est refusé."""
    assert (await _copy(space, "crm")).status_code == 201
    await store_raw(app, space.space_id, {RAW: None})
    assert await _states(space) == {"crm": "missing"}
    read = (await space.client.get(_url(space, "/documents/crm"))).json()
    assert (read["text"], read["origin"]["state"]) == (V1, "missing")
    refused = await space.client.post(_url(space, "/rafraichissements"), json={"id": "crm"})
    assert (refused.status_code, refused.json()["error"]) == (409, "documentation_original_missing")
    assert (await space.client.get(_url(space, "/documents/crm"))).json()["text"] == V1


async def test_refus(space: ApiSpace) -> None:
    """Un document absent de raw, un objet qui n'est pas un document, une source
    inconnue, un slug pris ; rafraîchir ce qui n'est pas une copie."""
    for body in (
        {"path": "guides/absent.md"},
        {"path": "../contracts/openapi/api.yaml"},
        {"source": "inconnue"},
        {"source": "Pas Un Slug"},
        {"path": ""},
    ):
        gone = await _copy(space, "x", **body)
        assert (gone.status_code, gone.json()["error"]) == (
            404,
            "documentation_original_missing",
        ), body
    assert (await _copy(space, "crm")).status_code == 201
    taken = await _copy(space, "crm")
    assert (taken.status_code, taken.json()["error"]) == (409, "documentation_document_exists")
    bad = await _copy(space, "Pas Un Slug")
    assert (bad.status_code, bad.json()["error"]) == (422, "documentation_id_invalid")
    local = await space.client.post(_url(space, "/documents"), json={"slug": "note"})
    assert local.status_code == 201, local.text
    not_copy = await space.client.post(_url(space, "/rafraichissements"), json={"id": "note"})
    assert (not_copy.status_code, not_copy.json()["error"]) == (422, "documentation_not_raw_copy")
    absent = await space.client.post(_url(space, "/rafraichissements"), json={"id": "absent"})
    assert (absent.status_code, absent.json()["error"]) == (404, "documentation_not_found")


async def test_source_retiree_de_la_vue(space: ApiSpace) -> None:
    """La source n'est plus dans la vue : son raw ne se copie plus, et une copie déjà
    faite dit que son original a disparu."""
    assert (await _copy(space, "crm")).status_code == 201
    forge_edit(space, {"sources/crm/manifest.yaml": None})
    assert await _states(space) == {"crm": "missing"}
    again = await _copy(space, "autre")
    assert (again.status_code, again.json()["error"]) == (404, "documentation_original_missing")
    refused = await space.client.post(_url(space, "/rafraichissements"), json={"id": "crm"})
    assert (refused.status_code, refused.json()["error"]) == (409, "documentation_original_missing")


async def _as(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            email,
            capabilities,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(client, email, PASSWORD)
    return client


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Copier demande d'écrire la Documentation ET de lire les sources."""
    body = {"source": "crm", "path": "guides/crm.md", "directory": "", "slug": "crm"}
    for email, capabilities in (
        ("ana@example.org", ["spaces:read", "documentation:read", "sources:read"]),
        ("bob@example.org", ["spaces:read", "documentation:read", "documentation:write"]),
    ):
        person = await _as(app, email, capabilities)
        try:
            assert (await person.post(_url(space, "/copies"), json=body)).status_code == 403
        finally:
            await person.aclose()
    reader = await _as(app, "eve@example.org", ["spaces:read", "documentation:read"])
    try:
        refused = await reader.post(_url(space, "/rafraichissements"), json={"id": "crm"})
        assert refused.status_code == 403
    finally:
        await reader.aclose()
