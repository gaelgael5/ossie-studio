"""Résumé du brouillon, signal « a changé côté publié » objet par objet, et
lecture de la vue publiée (?view=published)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_edit, make_api_space

# Un objet que l'écran écrit sans réseau : un contrat de l'espace Contrats (la source
# `openapi` qui servait ici a quitté les Sources, ticket e3ea0336).
MANIFEST = "contrats/ctr-x/contrat.yaml"


def _manifest(key: str, name: str) -> str:
    return f"cle: {key}\nnom: {name}\nformat: openapi\n"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _declare(sp: ApiSpace, key: str = "CTR-X") -> None:
    body = {"key": key, "name": key, "format": "openapi"}
    response = await sp.client.post(f"{sp.base}/contrats", json=body)
    assert response.status_code == 201, response.text


async def _draft(sp: ApiSpace) -> dict[str, object]:
    response = await sp.client.get(f"{sp.base}/draft")
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


async def test_sans_brouillon_rien(sp: ApiSpace) -> None:
    assert await _draft(sp) == {
        "count": 0,
        "revision": 0,
        "changed_upstream_count": 0,
        "objects": [],
    }


async def test_brouillon_liste_ses_objets(sp: ApiSpace) -> None:
    await _declare(sp)
    draft = await _draft(sp)
    assert draft["objects"] == [{"path": MANIFEST, "state": "created", "changed_upstream": False}]
    assert draft["changed_upstream_count"] == 0


async def test_objet_publie_hors_brouillon_ne_signale_rien(sp: ApiSpace) -> None:
    await _declare(sp)
    forge_edit(sp, {"contrats/ailleurs.txt": "x"})
    assert (await _draft(sp))["changed_upstream_count"] == 0


async def test_meme_objet_publie_par_un_autre_signale(sp: ApiSpace) -> None:
    await _declare(sp)
    forge_edit(sp, {MANIFEST: _manifest("CTR-X", "AUTRE")})
    draft = await _draft(sp)
    assert draft["changed_upstream_count"] == 1
    assert draft["objects"][0]["changed_upstream"] is True  # type: ignore[index]


async def test_suppression_cote_publie_signalee(sp: ApiSpace) -> None:
    forge_edit(sp, {"contrats/ctr-y/contrat.yaml": _manifest("CTR-Y", "Y")})
    put = await sp.client.patch(f"{sp.base}/contrats/CTR-Y", json={"name": "Y modifié"})
    assert put.status_code == 200, put.text
    forge_edit(sp, {"contrats/ctr-y/contrat.yaml": None})
    draft = await _draft(sp)
    assert draft["objects"][0]["state"] == "modified"  # type: ignore[index]
    assert draft["objects"][0]["changed_upstream"] is True  # type: ignore[index]


async def test_vue_publiee_ignore_le_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    merged = (await sp.client.get(f"{sp.base}/contrats")).json()["contracts"]
    published = (await sp.client.get(f"{sp.base}/contrats", params={"view": "published"})).json()[
        "contracts"
    ]
    assert [c["key"] for c in merged] == ["CTR-X"]
    assert published == []
