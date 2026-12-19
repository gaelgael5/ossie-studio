"""Colonnes et filtres de la liste du glossaire : les propriétés ajoutées aux définitions
(ticket docflow ab5251cb, epic « Définitions d'entreprise » b4ec4298).

Exemples inventés : le glossaire d'une librairie en ligne.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.definitions.columns import definition_columns
from ossie_studio.definitions.format import Definition, dump_definition, save_definition
from ossie_studio.definitions.model import save_model
from ossie_studio.definitions.values import MODEL_PATH
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

SOURCE = {"type": "string", "title": "Source réglementaire"}
STATUT = {"type": "string", "title": "Statut", "enum": ["brouillon", "valide"]}
MODEL: dict[str, Any] = {
    "type": "object",
    "properties": {"source_reglementaire": SOURCE, "statut": STATUT},
}
EBOOK = Definition("livre-numerique", "Livre numérique", "Ouvrage diffusé en fichier.\n")
POCHE = Definition("livre-de-poche", "Livre de poche", "Ouvrage au format réduit.\n")


def _with(definition: Definition, **values: Any) -> Definition:
    return Definition(**{**definition.__dict__, "properties": values})


def test_sans_modele_aucune_colonne(tmp_path: Path) -> None:
    save_definition(tmp_path, EBOOK, create=True)
    assert definition_columns(tmp_path) == {"properties": [], "values": {}}


def test_proprietes_du_modele_et_valeurs_par_definition(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    save_definition(
        tmp_path, _with(EBOOK, statut="valide", source_reglementaire="Code du livre"), create=True
    )
    save_definition(tmp_path, POCHE, create=True)
    found = definition_columns(tmp_path)
    assert [
        (p["name"], p["title"], p["kind"], p["enum"], p["types"]) for p in found["properties"]
    ] == [
        ("source_reglementaire", "Source réglementaire", "text", None, []),
        ("statut", "Statut", "list", ["brouillon", "valide"], []),
    ]
    # Une définition sans valeur n'a pas d'entrée : sa cellule reste vide à l'écran.
    assert found["values"] == {
        "livre-numerique": {"statut": "valide", "source_reglementaire": "Code du livre"}
    }


def test_valeur_d_une_propriete_retiree_du_modele_ignoree(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    path = tmp_path / "definitions/livre-numerique.yaml"
    path.write_text(
        dump_definition(EBOOK) + "proprietes:\n  statut: valide\n  ancienne: x\n",
        encoding="utf-8",
    )
    assert definition_columns(tmp_path)["values"] == {"livre-numerique": {"statut": "valide"}}


def test_modele_illisible_ne_casse_pas_la_liste(tmp_path: Path) -> None:
    (tmp_path / MODEL_PATH).parent.mkdir(parents=True)
    (tmp_path / MODEL_PATH).write_text("properties: [\n", encoding="utf-8")
    assert definition_columns(tmp_path) == {"properties": [], "values": {}}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_colonnes_par_l_api(space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            "definitions/livre-numerique.yaml": (
                "cle: livre-numerique\nterme: Livre numérique\ndefinition: x\n"
                "proprietes:\n  statut: valide\n"
            ),
            MODEL_PATH: (
                "type: object\nproperties:\n  statut:\n    type: string\n"
                "    enum: [brouillon, valide]\n"
            ),
        },
    )
    response = await space.client.get(f"{space.base}/definitions/-/modele/colonnes")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [p["name"] for p in body["properties"]] == ["statut"]
    assert body["values"] == {"livre-numerique": {"statut": "valide"}}
