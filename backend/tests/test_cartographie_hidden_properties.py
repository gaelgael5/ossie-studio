"""Propriétés masquées dans les grilles des objets (ticket docflow cfb749d4) : réglées
avec le type (section `masquees` du fichier d'extension), marquées `x-masquee` dans le
schéma de la fiche d'un objet ; les valeurs restent dans les objets."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import parse_type, type_path
from ossie_studio.cartographie.space import read_cartographie, save_type
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

APP = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  code_interne:\n    type: string\n  criticite:\n    type: string\n"
    "required:\n- criticite\n"
)
FILES = {
    type_path("app"): APP,
    "cartographie/objets/app/a1.yaml": (
        "cle: A1\ntype: app\nnom: Boutique\nproprietes:\n  code_interne: X-12\n  criticite: haute\n"
    ),
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def test_masquer_suivre_le_renommage_et_disparaitre(root: Path) -> None:
    save_type(root, parse_type("app", APP), create=False, hidden=["code_interne"])
    assert read_cartographie(root).hidden["app"] == ["code_interne"]
    # Sans liste envoyée : le masquage suit le renommage (même position, même définition).
    renamed = parse_type("app", APP.replace("code_interne", "code_si"))
    save_type(root, renamed, create=False)
    assert read_cartographie(root).hidden["app"] == ["code_si"]
    # La propriété retirée emporte son masquage.
    gone = parse_type("app", APP.replace("code_interne", "code_si"))
    gone.properties.pop("code_si")
    save_type(root, gone, create=False, drop_removed=True)
    assert "app" not in read_cartographie(root).hidden


def test_une_propriete_obligatoire_ne_se_masque_pas(root: Path) -> None:
    with pytest.raises(CartographieError) as exc:
        save_type(root, parse_type("app", APP), create=False, hidden=["criticite"])
    assert exc.value.code == "property_hidden_required"


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


async def test_par_l_api(api_space: ApiSpace) -> None:
    base = f"{api_space.base}/cartographie"
    document = (await api_space.client.get(f"{base}/types/app")).json()["document"]
    saved = await api_space.client.put(
        f"{base}/types/app", json={"schema": document, "hidden": ["code_interne"]}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["hidden"] == ["code_interne"]
    detail = (await api_space.client.get(f"{base}/objets/app/A1")).json()
    props = detail["schema"]["properties"]
    assert props["code_interne"]["x-masquee"] is True
    assert "x-masquee" not in props["criticite"]
    # La valeur reste dans l'objet.
    assert detail["properties"]["code_interne"] == "X-12"
    refused = await api_space.client.put(
        f"{base}/types/app", json={"schema": document, "hidden": ["criticite"]}
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "carto_property_hidden_required"
