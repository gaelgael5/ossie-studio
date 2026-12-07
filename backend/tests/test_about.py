"""Page « À propos » (Gael, 07/12/2026) : la branche, le commit et la date de
construction de l'image, lus dans la configuration posée au build ; route publique."""

from __future__ import annotations

from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api.about import REPOSITORY_URL


async def test_hors_image_les_valeurs_sont_vides(client: AsyncClient) -> None:
    answer = await client.get("/api/about")
    assert answer.status_code == 200
    assert answer.json() == {
        "branch": "",
        "commit": "",
        "built_at": "",
        "repository_url": REPOSITORY_URL,
    }


async def test_rend_l_origine_de_l_image_sans_session(app: FastAPI, client: AsyncClient) -> None:
    app.state.settings.build_branch = "main"
    app.state.settings.build_commit = "351e09f9d487eee492a6b53ef9be7675bec522ac"
    app.state.settings.build_date = "2026-12-07T07:10:40Z"
    answer = await client.get("/api/about")
    assert answer.json() == {
        "branch": "main",
        "commit": "351e09f9d487eee492a6b53ef9be7675bec522ac",
        "built_at": "2026-12-07T07:10:40Z",
        "repository_url": "https://github.com/gaelgael5/ossie-studio",
    }
