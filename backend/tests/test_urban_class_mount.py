"""Raccord du composant `urban-class` (ticket d06d6ace, epic dfd37035).

Le paquet PyPI porte le module du composant et sa feuille ; l'application les sert sous
`/api/class`, comme les autres composants urban-*. Ce que la page charge : le module, qui
déclare l'élément `<urban-class>` à son import, et la feuille.

Le paquet porte aussi le parseur en lecture (`urban_class.parse`) : chaque fichier d'or des
textes qu'Ossie génère est lu par lui, pour que le générateur et le composant ne puissent
pas diverger sans qu'un test le dise.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import urban_class
from httpx import AsyncClient

from ossie_studio.diagram_text import CLASS_EDITOR_PATH

GOLDEN = Path(__file__).parent / "fixtures" / "urban_class"


async def test_le_module_est_servi_et_declare_l_element(client: AsyncClient) -> None:
    response = await client.get(f"{CLASS_EDITOR_PATH}/urban-class.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    # Le module se suffit : à son import, il déclare l'élément (une seule fois).
    assert 'customElements.define("urban-class"' in response.text
    assert 'customElements.get("urban-class")' in response.text


async def test_la_feuille_est_servie(client: AsyncClient) -> None:
    response = await client.get(f"{CLASS_EDITOR_PATH}/urban-class.css")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")


def test_le_chemin_est_celui_du_paquet_par_defaut() -> None:
    # `urban_class.mount(app)` monte sous `/api/class` : Ossie garde ce chemin.
    assert CLASS_EDITOR_PATH == "/api/class"
    assert (Path(urban_class.STATIC_DIR) / "urban-class.js").is_file()


def _golden(genre: str) -> list[Path]:
    return sorted((GOLDEN / genre).glob("*.mmd"))


def _parsed(path: Path) -> dict[str, Any]:
    model: dict[str, Any] = urban_class.parse(path.read_text(encoding="utf-8"))
    return model


def test_il_y_a_des_fichiers_d_or_des_deux_genres() -> None:
    assert _golden("er") and _golden("class")


@pytest.mark.parametrize("path", _golden("er"), ids=lambda p: p.stem)
def test_un_fichier_d_or_entite_relation_est_lu_par_le_parseur_du_paquet(path: Path) -> None:
    model = _parsed(path)
    assert model["genre"] == "er"
    ids = {box["id"] for box in model["boxes"]}
    assert all(box["kind"] == "entity" for box in model["boxes"])
    for relation in model["relations"]:
        # Une relation relie deux entités du diagramme, et porte l'identifiant écrit par Ossie.
        assert {relation["from"], relation["to"]} <= ids
        assert relation["id"].startswith("r-")
        assert f"%% @{relation['id']}" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", _golden("class"), ids=lambda p: p.stem)
def test_un_fichier_d_or_de_classes_est_lu_par_le_parseur_du_paquet(path: Path) -> None:
    model = _parsed(path)
    assert model["genre"] == "class"
    ids = {box["id"] for box in model["boxes"]}
    assert ids
    assert all(box["kind"] == "class" for box in model["boxes"])
    for relation in model["relations"]:
        assert {relation["from"], relation["to"]} <= ids
