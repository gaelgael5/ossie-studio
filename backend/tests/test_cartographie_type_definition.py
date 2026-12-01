"""Définition propre à un type (ticket docflow 46a0d9b1) : section `definition` du
fichier d'extension, montrée par les fenêtres « Relier » à la place de celle du concept
ArchiMate ; vide, elle disparaît du fichier."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import type_path
from ossie_studio.cartographie.referentiel_links import extend_path
from ossie_studio.cartographie.space import read_cartographie, save_definition
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

FILES = {
    type_path("app"): "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
    type_path("flux"): "title: Flux\nx-archimate: Flow\ntype: object\n",
    "cartographie/objets/app/a1.yaml": "cle: A1\ntype: app\nnom: Boutique\n",
    "cartographie/objets/app/a2.yaml": "cle: A2\ntype: app\nnom: Caisse\n",
}
TEXT = "Échange de données entre deux applications."


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def test_enregistrer_puis_vider(root: Path) -> None:
    save_definition(root, "flux", f"  {TEXT}  ")
    assert read_cartographie(root).definitions["flux"] == TEXT
    save_definition(root, "flux", "")
    assert "flux" not in read_cartographie(root).definitions
    extend = root / extend_path("flux")
    assert not extend.exists() or "definition" not in extend.read_text(encoding="utf-8")


def test_refus_nommes(root: Path) -> None:
    with pytest.raises(CartographieError) as exc:
        save_definition(root, "flux", "x" * 501)
    assert exc.value.code == "type_definition_too_long"
    with pytest.raises(CartographieError) as exc:
        save_definition(root, "absent", TEXT)
    assert exc.value.code == "type_not_found"


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


async def test_par_l_api_et_dans_relier(api_space: ApiSpace) -> None:
    base = f"{api_space.base}/cartographie"
    saved = await api_space.client.put(f"{base}/types/flux/definition", json={"definition": TEXT})
    assert saved.status_code == 200, saved.text
    assert saved.json()["definition"] == TEXT
    assert (await api_space.client.get(f"{base}/types/flux")).json()["definition"] == TEXT
    choices = await api_space.client.get(
        f"{base}/objets/app/A1/relations-permises", params={"cible": "app/A2"}
    )
    assert choices.status_code == 200, choices.text
    flux = next(t for t in choices.json()["types"] if t["slug"] == "flux")
    assert flux["definition"] == TEXT
    refused = await api_space.client.put(
        f"{base}/types/flux/definition", json={"definition": "x" * 501}
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "carto_type_definition_too_long"
