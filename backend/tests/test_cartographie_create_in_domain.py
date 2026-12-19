"""Créer un élément de la cartographie directement dans un domaine (Gael, 19/12/2026).

Les routes de création des modèles, séquences, processus et décisions acceptent `domain` :
la création et le rangement font une seule écriture. Avant, l'écran créait puis rangeait en
deux appels, et l'élément pouvait rester « sans domaine » si le second échouait.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_edit, make_api_space

VENTES = "cartographie/domaines/ventes.yaml"
MERMAID = "sequenceDiagram\n  Client->>Boutique: commande\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {VENTES: "libelle: Ventes\nmembres: []\n"})
    return space


async def _members(space: ApiSpace) -> dict[str, int]:
    listed = await space.client.get(f"{space.base}/cartographie/domaines")
    assert listed.status_code == 200, listed.text
    return next(d for d in listed.json()["domains"] if d["slug"] == "ventes")["counts"]


async def _post(space: ApiSpace, path: str, body: dict[str, Any]) -> Any:
    return await space.client.post(f"{space.base}/cartographie/{path}", json=body)


async def test_chaque_genre_cree_dans_le_domaine(space: ApiSpace) -> None:
    calls = (
        ("modeles", {"slug": "vue-client", "label": "Vue client"}),
        ("sequences", {"key": "SEQ-COMMANDE", "name": "Passer commande"}),
        ("sequences/importer", {"key": "SEQ-RETOUR", "name": "Retour", "content": MERMAID}),
        ("processus", {"key": "PRC-LIVRAISON", "name": "Livraison"}),
        ("decisions", {"key": "DMN-REMISE", "name": "Remise client"}),
    )
    for path, body in calls:
        created = await _post(space, path, {**body, "domain": "ventes"})
        assert created.status_code == 201, (path, created.text)
    assert await _members(space) == {
        "carto_modele": 1,
        "sequence": 2,
        "processus": 1,
        "decision": 1,
    }
    sequences = (await space.client.get(f"{space.base}/cartographie/sequences")).json()
    assert {s["key"]: s["domain"] for s in sequences["sequences"]} == {
        "SEQ-COMMANDE": "ventes",
        "SEQ-RETOUR": "ventes",
    }


async def test_sans_domaine_rien_n_est_range(space: ApiSpace) -> None:
    created = await _post(space, "sequences", {"key": "SEQ-COMMANDE", "name": "Commande"})
    assert created.status_code == 201, created.text
    assert await _members(space) == {
        "carto_modele": 0,
        "sequence": 0,
        "processus": 0,
        "decision": 0,
    }


async def test_domaine_inconnu_rien_n_est_ecrit(space: ApiSpace) -> None:
    refused = await _post(
        space, "sequences/importer",
        {"key": "SEQ-COMMANDE", "name": "Commande", "content": MERMAID, "domain": "absent"},
    )  # fmt: skip
    assert refused.status_code == 404, refused.text
    assert refused.json()["error"] == "carto_domain_not_found"
    sequences = (await space.client.get(f"{space.base}/cartographie/sequences")).json()
    assert sequences["sequences"] == []
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert [o["path"] for o in draft["objects"]] == []
