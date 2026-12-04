"""Ticket c152f66b : un modèle qui cite des objets disparus de la cartographie s'ouvre,
les nomme, et se répare par le geste « Retirer les éléments disparus »."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.diagram import (
    check_diagram,
    contract_schema,
    diagram_path,
    hydrate,
    read_diagram,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.cartographie.vanished import prune_vanished, vanished
from tests.test_cartographie_diagram import SLUG, _rewrite, root  # noqa: F401 (fixture)

COMMANDE = "cartographie/objets/document-metier/obj-commande.yaml"
RELATION = "cartographie/objets/acces/rel-boutique-ecrit-commande.yaml"


def _gone(root: Path) -> list[tuple[str, str | None, bool, str]]:
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    return [
        (v.key, v.type, v.relation, v.cause)
        for v in vanished(read.diagram, read_cartographie(root))
    ]


def test_modele_sain_rien_de_disparu(root: Path) -> None:
    assert _gone(root) == []
    assert "disparus" not in hydrate(read_diagram(root, SLUG), read_cartographie(root))


def test_relation_disparue_seule_la_connexion_est_concernee(root: Path) -> None:
    (root / RELATION).unlink()
    assert _gone(root) == [("REL-BOUTIQUE-ECRIT-COMMANDE", "acces", True, "absent")]
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert [
        e.message
        for e in Draft202012Validator(contract_schema()).iter_errors(
            {k: v for k, v in hydrated.items() if k != "disparus"}
        )
    ] == []
    assert hydrated["disparus"] == [
        {
            "cle": "REL-BOUTIQUE-ECRIT-COMMANDE",
            "type": "acces",
            "relation": True,
            "cause": "absent",
            "dessine": True,
        }
    ]
    # Remplacement à sa place : extrémités lues sur la connexion qui la dessine.
    replacement = hydrated["documents"][-1]
    assert replacement == {
        "chemin": RELATION,
        "data": {
            "cle": "REL-BOUTIQUE-ECRIT-COMMANDE",
            "type": "acces",
            "nom": "REL-BOUTIQUE-ECRIT-COMMANDE",
            "source": "APP-BOUTIQUE",
            "cible": "OBJ-COMMANDE",
        },
    }
    assert hydrated["elements"] == ["APP-BOUTIQUE", "API-CATALOGUE", "OBJ-COMMANDE"]
    # Retirée : les nœuds restent, la connexion part.
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    pruned = prune_vanished(read.diagram, vanished(read.diagram, read_cartographie(root)))
    assert pruned.relationships == [] and pruned.views[0].connections == []
    assert [n.id for _w, n in pruned.views[0].walk()] == ["N1", "N2", "N3", "N4", "N5"]
    assert check_diagram(pruned, read.path, SLUG, read_cartographie(root), catalog()) == []


def test_element_disparu_ses_connexions_tombent_avec_lui(root: Path) -> None:
    # Cas de Gael : l'objet supprimé par un import ; la relation qui le vise aussi.
    (root / COMMANDE).unlink()
    (root / RELATION).unlink()
    assert _gone(root) == [
        ("OBJ-COMMANDE", "document-metier", False, "absent"),
        ("REL-BOUTIQUE-ECRIT-COMMANDE", "acces", True, "absent"),
    ]
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert [d["data"]["cle"] for d in hydrated["documents"]] == [
        "APP-BOUTIQUE",
        "API-CATALOGUE",
        "OBJ-COMMANDE",
        "REL-BOUTIQUE-ECRIT-COMMANDE",
    ]
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    pruned = prune_vanished(read.diagram, vanished(read.diagram, read_cartographie(root)))
    assert pruned.documents == [
        "cartographie/objets/application/app-boutique.yaml",
        "cartographie/objets/interface-applicative/api-catalogue.yaml",
    ]
    assert pruned.elements == ["APP-BOUTIQUE", "API-CATALOGUE"]
    assert [n.id for _w, n in pruned.views[0].walk()] == ["N1", "N2", "N4", "N5"]
    assert check_diagram(pruned, read.path, SLUG, read_cartographie(root), catalog()) == []


def test_relation_dont_l_extremite_a_disparu(root: Path) -> None:
    """La relation existe encore dans la cartographie, mais vise un objet disparu :
    elle est nommée (cause « extrémité ») et retirée du modèle avec lui."""
    (root / COMMANDE).unlink()
    assert _gone(root) == [
        ("OBJ-COMMANDE", "document-metier", False, "absent"),
        ("REL-BOUTIQUE-ECRIT-COMMANDE", "acces", True, "extremite"),
    ]


def test_relation_disparue_non_dessinee_seulement_nommee(root: Path) -> None:
    (root / RELATION).unlink()
    _rewrite(
        root,
        "      - { id: C1, relationship: REL-BOUTIQUE-ECRIT-COMMANDE, de: N1, vers: N3 }\n",
        "",
    )
    _rewrite(root, "    connexions:\n", "")
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert hydrated["disparus"][0]["dessine"] is False
    assert "relationships" not in hydrated
    assert all(d["data"]["cle"] != "REL-BOUTIQUE-ECRIT-COMMANDE" for d in hydrated["documents"])


def test_type_disparu_remplace_par_un_type_archimate(root: Path) -> None:
    (root / COMMANDE).unlink()
    (root / RELATION).unlink()
    (root / "cartographie/types/document-metier.schema.yaml").unlink()
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    types = {d["data"]["cle"]: d["data"]["type"] for d in hydrated["documents"]}
    assert types["OBJ-COMMANDE"] == "Grouping"


def test_un_autre_probleme_refuse_toujours_l_ouverture(root: Path) -> None:
    (root / RELATION).unlink()
    _rewrite(root, "elements: [APP-BOUTIQUE,", "elements: [APP-BOUTIQUE, APP-BOUTIQUE,")
    with pytest.raises(CartographieError) as refused:
        hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert {p.code for p in refused.value.problems} == {"model_key_repeated"}
    assert (root / diagram_path(SLUG)).is_file()
