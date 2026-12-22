"""La cartographie lue est gardée par vue (lenteur de la fiche d'un objet) : les routes
qu'ouvre une fiche ne relisent plus chacune toute la cartographie depuis les fichiers.
Elle est relue dès que la vue change.

Exemple inventé : une librairie en ligne, son catalogue et son stock."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie import service
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

APP = "cartographie/objets/application/app-catalogue.yaml"
FILES: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    APP: "cle: APP-CATALOGUE\ntype: application\nnom: Catalogue\n",
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(sp, FILES)
    app.state.workdir_manager.forget_alignment(uuid.UUID(sp.space_id), "work/principale")
    return sp


async def _open_object_page(sp: ApiSpace) -> str:
    """Les routes de la fiche d'un objet ; rend le nom lu."""
    obj = f"{sp.base}/cartographie/objets/application/APP-CATALOGUE"
    kind = f"{sp.base}/cartographie/types/application"
    for url in (f"{obj}/liens", f"{kind}/affichage", f"{kind}/referentiels/valeurs"):
        response = await sp.client.get(url)
        assert response.status_code == 200, (url, response.text)
    detail = await sp.client.get(obj)
    assert detail.status_code == 200, detail.text
    return str(detail.json()["name"])


async def test_une_fiche_lit_la_cartographie_une_fois(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[Path] = []

    def counting(root: Path, cat: object = None) -> Cartographie:
        reads.append(root)
        return read_cartographie(root)

    monkeypatch.setattr(service, "read_cartographie", counting)
    service.clear_cartographie_cache()
    assert await _open_object_page(space) == "Catalogue"
    assert len(reads) == 1
    # Rouvrir la fiche ne relit rien.
    await _open_object_page(space)
    assert len(reads) == 1

    # La branche bouge : la cartographie est relue, le nouveau nom se lit.
    forge_edit(space, {APP: "cle: APP-CATALOGUE\ntype: application\nnom: Catalogue des livres\n"})
    app.state.workdir_manager.forget_alignment(uuid.UUID(space.space_id), "work/principale")
    assert await _open_object_page(space) == "Catalogue des livres"
    assert len(reads) == 2
