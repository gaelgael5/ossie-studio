"""L'aperçu d'un type au survol de sa vignette (Gael, 13/12/2026) : description, sources et
destinations possibles selon la règle effective (ArchiMate, moins les couples désactivés,
plus les couples ajoutés)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.type_overview import type_overview
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

TYPES = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\ndescription: Les applications du SI.\n"
        "x-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/types/processus.schema.yaml": (
        "title: Processus\nx-archimate: BusinessProcess\ntype: object\n"
    ),
    "cartographie/types/sert.schema.yaml": "title: Sert\nx-archimate: Serving\ntype: object\n",
}


def _write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")


def test_relation_sources_et_destinations(tmp_path: Path) -> None:
    _write(tmp_path, TYPES)
    overview = type_overview(tmp_path)
    sert = overview["sert"]
    assert sert["relation"] is True
    # Une application sert un processus (ArchiMate 3.2).
    assert "application" in sert["sources"]
    assert "processus" in sert["destinations"]
    # Les extrémités sont des types d'objet, jamais des relations.
    assert "sert" not in sert["sources"] + sert["destinations"]


def test_objet_avec_les_relations_qui_le_permettent(tmp_path: Path) -> None:
    _write(tmp_path, TYPES)
    application = type_overview(tmp_path)["application"]
    assert application["relation"] is False
    assert application["description"] == "Les applications du SI."
    assert {"type": "processus", "relations": ["sert"]} in application["destinations"]
    processus = type_overview(tmp_path)["processus"]
    assert {"type": "application", "relations": ["sert"]} in processus["sources"]


def test_un_couple_desactive_disparait(tmp_path: Path) -> None:
    disabled = TYPES["cartographie/types/application.schema.yaml"] + (
        "x-relations:\n  desactivees:\n  - relation: sert\n    cibles:\n    - processus\n"
    )
    _write(tmp_path, {**TYPES, "cartographie/types/application.schema.yaml": disabled})
    overview = type_overview(tmp_path)
    assert not any(d["type"] == "processus" for d in overview["application"]["destinations"])
    assert not any(s["type"] == "application" for s in overview["processus"]["sources"])


def test_verrous_du_type_pour_le_cadenas(tmp_path: Path) -> None:
    """Gael (13/12/2026) : « un petit cadenas pour identifier les objets lockés »."""
    _write(
        tmp_path,
        {
            **TYPES,
            "cartographie/types/application.extend.yaml": "verrous:\n  objets_importes: true\n",
            "cartographie/types/processus.extend.yaml": "verrous: [casse\n",
        },
    )
    overview = type_overview(tmp_path)
    assert overview["application"]["locks"] == {"imported": True, "creation": False}
    assert overview["sert"]["locks"] == {"imported": False, "creation": False}
    # Une extension illisible ne fait pas tomber l'aperçu.
    assert overview["processus"]["locks"] == {"imported": False, "creation": False}


def test_type_illisible_et_espace_vide(tmp_path: Path) -> None:
    assert type_overview(tmp_path) == {}
    _write(tmp_path, {**TYPES, "cartographie/types/casse.schema.yaml": "title: [non ferme\n"})
    assert set(type_overview(tmp_path)) == {"application", "processus", "sert"}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_route(space: ApiSpace) -> None:
    forge_edit(space, TYPES)
    answer = await space.client.get(f"{space.base}/cartographie/types/-/survol")
    assert answer.status_code == 200, answer.text
    types = answer.json()["types"]
    assert types["application"]["description"] == "Les applications du SI."
    assert "processus" in types["sert"]["destinations"]
