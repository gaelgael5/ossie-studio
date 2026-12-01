"""Aide d'une propriété (ticket docflow 77e13556, epic « Property grid - Aide sur une
propriété ») : le mot-clé standard `description` du JSON Schema, 300 caractères au plus,
mêmes règles pour un type de la cartographie et pour le modèle d'un référentiel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.model import parse_type, type_path
from ossie_studio.cartographie.space import read_cartographie, save_type
from ossie_studio.errors import ApiError
from ossie_studio.property_help import HELP_MAX, check_help
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, model_settings_after, values_path
from ossie_studio.referentiels.values import dump_values
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

HELP = "Niveau de risque métier, de 1 (faible) à 5 (critique)"
TOO_LONG = "x" * (HELP_MAX + 1)

APP = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  criticite:\n    type: integer\n  code:\n    type: string\n"
)


def _with_help(text: str) -> str:
    return APP.replace("    type: integer\n", f"    type: integer\n    description: {text}\n")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / type_path("app")).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / type_path("app")).write_text(APP, encoding="utf-8")
    return tmp_path


def test_regle() -> None:
    check_help({"p": {"type": "string", "description": "x" * HELP_MAX}})
    check_help({"p": {"type": "string"}})
    with pytest.raises(ApiError) as exc:
        check_help({"p": {"type": "string", "description": TOO_LONG}})
    assert exc.value.code == "property_help_too_long"
    assert exc.value.args_dict == {"property": "p", "max": HELP_MAX}


def test_seul_ce_que_l_enregistrement_change_est_verifie() -> None:
    """Une aide plus longue écrite avant la règle reste tant qu'on n'y touche pas."""
    old = {"p": {"type": "string", "description": TOO_LONG}}
    check_help(old, old)
    with pytest.raises(ApiError):
        check_help({"p": {"type": "string", "description": TOO_LONG + "y"}}, old)


def test_type_de_carto(root: Path) -> None:
    """Critères 1, 3 et 4 : l'aide est la `description` du schéma ; l'effacer la retire ;
    301 caractères sont refusés, rien n'est écrit."""
    save_type(root, parse_type("app", _with_help(HELP)), create=False)
    schema = read_cartographie(root).types["app"].properties["criticite"]
    assert schema["description"] == HELP
    save_type(root, parse_type("app", APP), create=False)
    assert "description" not in read_cartographie(root).types["app"].properties["criticite"]
    with pytest.raises(ApiError) as exc:
        save_type(root, parse_type("app", _with_help(TOO_LONG)), create=False)
    assert exc.value.code == "property_help_too_long"
    assert (root / type_path("app")).read_text(encoding="utf-8") == APP


NOTES: dict[str, Any] = {
    "title": "Notes",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "note": {"type": "integer"}},
}
REF_FILES = {
    model_path("notes"): dump_model(NOTES),
    values_path("notes"): dump_values(NOTES, [{"code": "a", "note": 4}]),
}


def _notes(help_text: str) -> dict[str, Any]:
    note = {"type": "integer", "description": help_text}
    return {**NOTES, "properties": {**NOTES["properties"], "note": note}}


def test_modele_de_referentiel(tmp_path: Path) -> None:
    for path, text in REF_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    model_settings_after(tmp_path, "notes", NOTES, _notes(HELP))
    with pytest.raises(ApiError) as exc:
        model_settings_after(tmp_path, "notes", NOTES, _notes(TOO_LONG))
    assert exc.value.code == "property_help_too_long"
    # Déjà là avant : on n'y touche pas, l'enregistrement passe.
    model_settings_after(tmp_path, "notes", _notes(TOO_LONG), _notes(TOO_LONG))


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {type_path("app"): APP, **REF_FILES})
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    """Critères 4 et 5 : le refus est nommé ; une aide présente est rendue dans le schéma."""
    base = f"{api_space.base}/cartographie"
    detail = (await api_space.client.get(f"{base}/types/app")).json()
    document = detail["document"]
    document["properties"]["criticite"]["description"] = HELP
    saved = await api_space.client.put(f"{base}/types/app", json={"schema": document})
    assert saved.status_code == 200, saved.text
    detail = (await api_space.client.get(f"{base}/types/app")).json()
    assert detail["document"]["properties"]["criticite"]["description"] == HELP
    document["properties"]["criticite"]["description"] = TOO_LONG
    refused = await api_space.client.put(f"{base}/types/app", json={"schema": document})
    assert refused.status_code == 400
    assert refused.json() == {
        "error": "property_help_too_long",
        "error_args": {"property": "criticite", "max": HELP_MAX},
    }

    refs = f"{api_space.base}/referentiels"
    model = await api_space.client.put(f"{refs}/notes/modele", json={"model": _notes(HELP)})
    assert model.status_code == 200, model.text
    refused = await api_space.client.put(f"{refs}/notes/modele", json={"model": _notes(TOO_LONG)})
    assert refused.status_code == 400
    assert refused.json()["error"] == "property_help_too_long"
