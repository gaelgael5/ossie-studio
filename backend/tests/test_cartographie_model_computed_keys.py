"""Dessiner une relation dont le type a une clé calculée (bug D10, cb908ffc ; cause commune
n° 5, ticket b9423b1a) : la relation reçoit la clé calculée, comme créée sur sa fiche, et le
modèle enregistré cite cette clé partout où il citait la clé envoyée par l'écran.

Jeu de test : l'espace de `test_cartographie_diagram` (boutique en ligne) ; le type de
relation `acces` calcule sa clé `"ACC-" + $.nom` une seule fois, à la création."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ossie_studio.cartographie.diagram import read_diagram, save_drawing
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject, object_path
from ossie_studio.cartographie.space import save_object
from tests.test_cartographie_diagram import SLUG, root  # noqa: F401 (fixture)

ACCES_EXTEND = "cartographie/types/acces.extend.yaml"
ACCES_RULE = "calculs:\n  cle:\n    template: '\"ACC-\" + $.nom'\n    mode: une_fois\n"


def _drawn(root: Path, keys: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Le modèle rendu par le composant après le tracé d'une relation par clé de `keys`,
    de la boutique vers la commande, sur l'unique vue."""
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    modele = read.diagram.document()
    graphique = read.graphic.document()
    modele["relationships"] = [*modele.get("relationships", []), *keys]
    view = modele["vues"][0]
    view["connexions"] = [
        *view.get("connexions", []),
        *(
            {"id": f"CX{i}", "relationship": key, "de": "N1", "vers": "N3"}
            for i, key in enumerate(keys)
        ),
    ]
    return modele, graphique


def _new(key: str, name: str) -> dict[str, Any]:
    return {
        "cle": key,
        "type": "acces",
        "nom": name,
        "source": "APP-BOUTIQUE",
        "cible": "OBJ-COMMANDE",
        "proprietes": {"acces": "Write"},
    }


def test_dessin_d_une_relation_a_cle_calculee(root: Path) -> None:
    (root / ACCES_EXTEND).write_text(ACCES_RULE, encoding="utf-8")
    modele, graphique = _drawn(root, ["REL-1", "REL-2"])
    modele["cultures"] = ["fr", "en"]
    modele["libelles"] = {"en": {"REL-1": "Writes", "APP-BOUTIQUE": "Bookshop"}}
    created, _warnings = save_drawing(
        root, SLUG, modele, graphique, [_new("REL-1", "ECRIT"), _new("REL-2", "LIT")]
    )
    assert created == ["ACC-ECRIT", "ACC-LIT"]
    read = read_diagram(root, SLUG)
    assert read.problems == [] and read.diagram is not None
    assert read.diagram.relationships[-2:] == ["ACC-ECRIT", "ACC-LIT"]
    connections = read.diagram.views[0].connections
    assert [c.relationship for c in connections][-2:] == ["ACC-ECRIT", "ACC-LIT"]
    assert object_path("acces", "ACC-ECRIT") in read.diagram.documents
    assert object_path("acces", "REL-1") not in read.diagram.documents
    assert read.diagram.culture_labels == {
        "en": {"ACC-ECRIT": "Writes", "APP-BOUTIQUE": "Bookshop"}
    }


def test_dessin_avec_retrait_des_disparus_garde_la_relation(root: Path) -> None:
    (root / ACCES_EXTEND).write_text(ACCES_RULE, encoding="utf-8")
    modele, graphique = _drawn(root, ["REL-1"])
    save_drawing(root, SLUG, modele, graphique, [_new("REL-1", "ECRIT")], prune=True)
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    assert "ACC-ECRIT" in read.diagram.relationships
    assert "ACC-ECRIT" in [c.relationship for c in read.diagram.views[0].connections]


def test_dessin_cle_calculee_deja_prise(root: Path) -> None:
    (root / ACCES_EXTEND).write_text(ACCES_RULE, encoding="utf-8")
    save_object(
        root,
        CartoObject(
            "X",
            "acces",
            "ECRIT",
            properties={"acces": "Write"},
            source="APP-BOUTIQUE",
            target="OBJ-COMMANDE",
        ),
        create=True,
    )
    before = read_diagram(root, SLUG).diagram
    modele, graphique = _drawn(root, ["REL-1"])
    with pytest.raises(CartographieError) as refused:
        save_drawing(root, SLUG, modele, graphique, [_new("REL-1", "ECRIT")])
    assert refused.value.code == "model_relation_refused"
    assert refused.value.detail["reason"] == "object_key_taken"
    assert read_diagram(root, SLUG).diagram == before


def test_dessin_cle_envoyee_deja_citee_ailleurs(root: Path) -> None:
    """La clé envoyée est celle d'une relation existante que le modèle cite : refus
    nommé, jamais un renommage de l'autre citation."""
    (root / ACCES_EXTEND).write_text(ACCES_RULE, encoding="utf-8")
    modele, graphique = _drawn(root, [])
    existing = "REL-BOUTIQUE-ECRIT-COMMANDE"
    with pytest.raises(CartographieError) as refused:
        save_drawing(root, SLUG, modele, graphique, [_new(existing, "NOUVEAU")])
    assert refused.value.code == "model_relation_refused"
    assert refused.value.detail["reason"] == "object_key_taken"
    # Deux nouvelles relations du même envoi avec la même clé envoyée : refus aussi.
    modele, graphique = _drawn(root, ["REL-9"])
    with pytest.raises(CartographieError) as twice:
        save_drawing(root, SLUG, modele, graphique, [_new("REL-9", "UN"), _new("REL-9", "DEUX")])
    assert twice.value.code == "model_relation_refused"
