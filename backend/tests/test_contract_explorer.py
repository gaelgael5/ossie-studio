"""Page « Exploration des contrats » (ticket docflow 5f34499f) : un seul appel liste les
contrats trouvés et reconstruits de toutes les sources, avec leur exposition.

Exemples inventés : une librairie (`librairie`, un contrat OpenAPI trouvé) et une
boutique en ligne (`boutique`, deux contrats reconstruits depuis le code).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.sources.code_contracts import code_contract_file, file_contract_key
from ossie_studio.sources.contract_catalog import CatalogContract
from ossie_studio.sources.explorer import ExplorerContract, clear_caches
from tests.conftest import create_plain_user, login
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_FOUND = "openapi: 3.0.3\ninfo:\n  title: API Catalogue\n  version: 1.2.0\npaths: {}\n"
_BUILT = "openapi: 3.1.0\ninfo:\n  title: built\n  version: ''\npaths: {}\n"
_ORDERS = code_contract_file(file_contract_key("src/Shop/orders.py"))
_CARTS = code_contract_file(file_contract_key("src/Shop/carts.py"))
_PASSWORD = "mot-de-passe-de-test-assez-long"


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            **source_manifest("librairie"),
            **source_manifest("boutique"),
            **source_manifest("vide"),
        },
    )
    await store_source_raw(
        app,
        space.space_id,
        "librairie",
        raw_copies({"api/catalog.yaml": ("openapi", _FOUND)}, versions={}),
    )
    await store_source_raw(app, space.space_id, "boutique", {_ORDERS: _BUILT, _CARTS: _BUILT})
    await store_source_raw(app, space.space_id, "vide", {"docs/README.md": "# Vide\n"})
    return space


def test_nom_titre_sinon_fichier_et_chemin_d_exposition() -> None:
    found = ExplorerContract(
        "api/x/contrat.full.openapi.yaml", "api/catalog.yaml", "API Catalogue", "", 0
    )
    assert CatalogContract("librairie", "Librairie", found).name == "API Catalogue"
    assert CatalogContract("librairie", "Librairie", found).exposure_path == "api/catalog.yaml"
    built = ExplorerContract(_ORDERS, "src/Shop/orders.py", "", "", 0, origin="code")
    assert CatalogContract("boutique", "Boutique", built).exposure_path == _ORDERS
    assert CatalogContract("boutique", "Boutique", built).name == _ORDERS


def _url(space: ApiSpace) -> str:
    return f"{space.base}/raw-explorer/contracts"


async def test_liste_les_contrats_de_toutes_les_sources(space: ApiSpace) -> None:
    response = await space.client.get(_url(space))
    assert response.status_code == 200, response.text
    body = response.json()
    rows = [
        (r["source"], r["exposure_path"], r["name"], r["origin"], r["format"])
        for r in body["contracts"]
    ]
    # La source sans contrat ne donne aucune ligne. L'index des copies ne porte pas de
    # titre ici : le nom est alors celui du fichier.
    assert rows == [
        ("boutique", _CARTS, "carts.py", "code", "openapi"),
        ("boutique", _ORDERS, "orders.py", "code", "openapi"),
        ("librairie", "api/catalog.yaml", "catalog.yaml", "found", "openapi"),
    ]
    assert body["exposures_visible"] is True
    assert all(r["exposures"] == [] for r in body["contracts"])


async def test_une_ligne_exposee_porte_son_exposition(space: ApiSpace) -> None:
    exposed = await space.client.post(
        f"{space.base}/contrats/exposer",
        json={
            "key": "CTR-COMMANDES",
            "name": "Commandes",
            "create": True,
            "domain": "ventes",
            "version": "v1",
            "source": "boutique",
            "path": _ORDERS,
        },
    )
    assert exposed.status_code == 201, exposed.text
    rows = {
        r["exposure_path"]: r for r in (await space.client.get(_url(space))).json()["contracts"]
    }
    assert [e["contract_key"] for e in rows[_ORDERS]["exposures"]] == ["CTR-COMMANDES"]
    assert rows[_CARTS]["exposures"] == []


@asynccontextmanager
async def _person(app: FastAPI, email: str, caps: list[str]) -> AsyncIterator[AsyncClient]:
    await create_plain_user(app, email, _PASSWORD)
    async with app.state.pool.acquire() as conn:
        profile_id = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"profil-{email}",
            caps,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE email = $1", email, profile_id)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client, email, _PASSWORD)
        yield client


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    async with _person(app, "lecteur@example.org", ["spaces:read", "sources:read"]) as reader:
        body = (await reader.get(_url(space))).json()
        # Sans « Contrats : lire », pas d'exposition (ni badge, ni « non exposé »).
        assert body["exposures_visible"] is False
        assert len(body["contracts"]) == 3
        assert all(r["exposures"] is None for r in body["contracts"])
    async with _person(app, "rien@example.org", ["spaces:read"]) as nobody:
        assert (await nobody.get(_url(space))).status_code == 403
