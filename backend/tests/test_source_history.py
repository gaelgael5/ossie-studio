"""Historique d'une source : plus de table `source_collections` (ticket 110ebaad), et plus
d'historique lu dans Git depuis que le raw vit en base (ticket 26d6e7a4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_edit, make_api_space


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_table_supprimee(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT to_regclass('source_collections')") is None
        assert await conn.fetchval("SELECT to_regclass('scan_files')") is not None


# Décision de Gael, ticket 26d6e7a4 : ces historiques lisaient dans Git ce qui ne s'y écrit
# plus depuis que le raw vit en base (« aucune collecte » sur une source tout juste
# collectée). Le panneau « Historique des collectes », l'onglet « Historique » d'un objet
# raw et leurs routes sont retirés ; l'onglet « Changements » (lu en base) reste.
@pytest.mark.parametrize(
    "route",
    [
        "sources/api/collections",
        "raw-explorer/api/object/history?file=a.schema.yaml",
        "sources/api/curation/review/history?path=a.schema.yaml",
        "sources/api/curation/review/raw-at?path=a.schema.yaml&sha=abcdef1",
    ],
)
async def test_historique_lu_dans_git_route_retiree_rend_404(sp: ApiSpace, route: str) -> None:
    # Le dépôt porte encore un raw d'avant la bascule : il n'est plus montré (critère 3).
    forge_edit(sp, {"sources/api/raw/a.schema.yaml": "{}"})
    response = await sp.client.get(f"{sp.base}/{route}")
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Not Found"}  # aucune route ne répond plus
