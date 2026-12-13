"""La description d'un type de la cartographie (Gael, 13/12/2026 : « j'ai besoin d'un champ
description sur les types »).

Mot-clé standard de JSON Schema (`description`), écrit après le titre ; absent quand il est
vide, pour qu'un type existant garde ses octets. Donnée à la création, changée avec le reste
du type, gardée par les autres écritures (ajout d'une propriété…).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.model import CartoType, dump_type, parse_type
from ossie_studio.cartographie.space import save_type
from tests.space_fixture import ApiSpace, forge_read, make_api_space, set_credential

APP = CartoType("application", "Application", "ApplicationComponent", trigram="APP")


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


def test_ecrite_apres_le_titre_absente_si_vide() -> None:
    assert dump_type(replace(APP, description="  ")).startswith("title: Application\nx-archimate:")
    assert dump_type(APP) == dump_type(parse_type("application", dump_type(APP)))
    described = replace(APP, description="Les applications du SI.")
    text = dump_type(described)
    assert text.startswith(
        "title: Application\ndescription: Les applications du SI.\n"
        "x-archimate: ApplicationComponent\n"
    )
    assert parse_type("application", text).description == "Les applications du SI."
    # Écrite à la main sous une autre forme : ce n'est pas une description.
    assert parse_type("application", "title: A\ndescription: [1]\n").description == ""


def test_gardee_par_les_autres_ecritures(tmp_path: Path) -> None:
    save_type(tmp_path, replace(APP, description="Les applications du SI."), create=True)
    saved = parse_type(
        "application", (tmp_path / "cartographie/types/application.schema.yaml").read_text()
    )
    changed = replace(saved, properties={"criticite": {"type": "string"}})
    save_type(tmp_path, changed, create=False)
    again = parse_type(
        "application", (tmp_path / "cartographie/types/application.schema.yaml").read_text()
    )
    assert again.description == "Les applications du SI."


async def test_api_creer_lire_modifier(app: FastAPI, space: ApiSpace) -> None:
    created = await space.client.post(
        _url(space, "/types"),
        json={
            "label": "Application",
            "slug": "application",
            "archimate": "ApplicationComponent",
            "trigram": "APP",
            "description": "  Les applications du SI.  ",
        },
    )
    assert created.status_code == 201, created.text
    detail = await space.client.get(_url(space, "/types/application"))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["description"] == "Les applications du SI."
    assert body["document"]["description"] == "Les applications du SI."

    # Modifiée avec le reste du type (l'écran envoie le document).
    document = {**body["document"], "description": "Applications et progiciels."}
    changed = await space.client.put(_url(space, "/types/application"), json={"schema": document})
    assert changed.status_code == 200, changed.text
    assert changed.json()["description"] == "Applications et progiciels."

    # Retirée : le document n'a plus la clé.
    cleared = {k: v for k, v in document.items() if k != "description"}
    removed = await space.client.put(_url(space, "/types/application"), json={"schema": cleared})
    assert removed.status_code == 200, removed.text
    assert removed.json()["description"] == ""
    assert "description" not in removed.json()["document"]

    put_back = await space.client.put(_url(space, "/types/application"), json={"schema": document})
    assert put_back.status_code == 200, put_back.text
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "type"})
    assert published.status_code == 200, published.text
    assert "description: Applications et progiciels.\n" in forge_read(
        space, "cartographie/types/application.schema.yaml"
    )
