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
    delete_object,
    diagram_path,
    hydrate,
    models_retaining,
    models_retaining_described,
    read_diagram,
    save_drawing,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.space import read_cartographie, save_object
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
    # Cas courant : l'objet supprimé par un import ; la relation qui le vise aussi.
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


# --- Document chargé sans clé retenue, dont l'objet a disparu (ticket 246a3bfb) ------------

ANNEXE = "cartographie/objets/application/app-annexe.yaml"


def _stray(root: Path) -> None:
    """Le modèle « à nettoyer » charge `APP-ANNEXE` sans le retenir, puis l'objet est
    supprimé depuis sa fiche : rien ne le refuse, aucun modèle ne le retient."""
    save_object(root, CartoObject("APP-ANNEXE", "application", "Annexe"), create=True)
    _rewrite(root, f"  - {RELATION}\n", f"  - {RELATION}\n  - {ANNEXE}\n")
    assert {p.code for p in read_diagram(root, SLUG).problems} == {"model_document_unused"}
    assert models_retaining(root, "application/APP-ANNEXE") == []
    delete_object(root, "application/APP-ANNEXE")


def _prune_and_save(root: Path) -> None:
    """« Retirer les éléments disparus » sur le modèle tel qu'il est écrit."""
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    save_drawing(root, SLUG, read.diagram.document(), read.graphic.document(), [], prune=True)


def test_document_non_retenu_disparu_n_empeche_pas_d_ouvrir(root: Path) -> None:
    _stray(root)
    assert {p.code for p in read_diagram(root, SLUG).problems} == {"model_document_missing"}
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert ANNEXE not in [d.get("chemin") for d in hydrated["documents"]]
    assert "disparus" not in hydrated
    assert hydrated["elements"] == ["APP-BOUTIQUE", "API-CATALOGUE", "OBJ-COMMANDE"]


def test_retirer_les_disparus_retire_le_document_non_retenu(root: Path) -> None:
    _stray(root)
    _prune_and_save(root)
    read = read_diagram(root, SLUG)
    assert read.problems == []
    assert read.diagram is not None and ANNEXE not in read.diagram.documents
    assert read.diagram.elements == ["APP-BOUTIQUE", "API-CATALOGUE", "OBJ-COMMANDE"]


def test_enregistrement_ordinaire_sans_le_document_non_retenu(root: Path) -> None:
    """Sans disparu retenu, l'écran n'a pas de bandeau « Retirer » : la réparation passe
    par l'enregistrement ordinaire, avec les documents que l'ouverture a transmis."""
    _stray(root)
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    modele = {**read.diagram.document(), "documents": [d["chemin"] for d in hydrated["documents"]]}
    save_drawing(root, SLUG, modele, read.graphic.document(), [])
    after = read_diagram(root, SLUG)
    assert after.problems == []
    assert after.diagram is not None and ANNEXE not in after.diagram.documents


def test_disparu_retenu_et_document_non_retenu_ensemble(root: Path) -> None:
    _stray(root)
    (root / COMMANDE).unlink()
    (root / RELATION).unlink()
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    # Le disparu retenu reste nommé et montré à sa place ; le document non retenu, non.
    assert [d["cle"] for d in hydrated["disparus"]] == [
        "OBJ-COMMANDE",
        "REL-BOUTIQUE-ECRIT-COMMANDE",
    ]
    assert ANNEXE not in [d.get("chemin") for d in hydrated["documents"]]
    _prune_and_save(root)
    read = read_diagram(root, SLUG)
    assert read.problems == []
    assert read.diagram is not None
    assert read.diagram.documents == [
        "cartographie/objets/application/app-boutique.yaml",
        "cartographie/objets/interface-applicative/api-catalogue.yaml",
    ]


def test_document_non_retenu_disparu_reste_refuse_a_l_enregistrement(root: Path) -> None:
    """Un modèle enregistré ne cite jamais un document absent : sans « Retirer »,
    l'enregistrement du modèle tel qu'il est écrit est toujours refusé."""
    _stray(root)
    read = read_diagram(root, SLUG)
    assert read.diagram is not None
    with pytest.raises(CartographieError) as refused:
        save_drawing(root, SLUG, read.diagram.document(), read.graphic.document(), [])
    assert {p.code for p in refused.value.problems} == {"model_document_missing"}


def test_document_non_retenu_disparu_et_autre_probleme_refuse(root: Path) -> None:
    _stray(root)
    _rewrite(root, "elements: [APP-BOUTIQUE,", "elements: [APP-BOUTIQUE, APP-BOUTIQUE,")
    with pytest.raises(CartographieError) as refused:
        hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert {p.code for p in refused.value.problems} == {"model_key_repeated"}


def test_fiche_d_un_objet_modele_avec_et_sans_description(root: Path) -> None:
    """Ticket 10c96fa1 : la fiche lit la description du modèle (vide si absente) ; la forme
    à deux éléments de `models_retaining` (suppression, outils MCP) ne change pas."""
    described = models_retaining_described(root, "application/APP-BOUTIQUE")
    assert [(slug, d) for slug, _name, d in described] == [
        (SLUG, "Ce que la boutique expose et ce qu'elle manipule.")
    ]
    _rewrite(root, "description: Ce que la boutique expose et ce qu'elle manipule.\n", "")
    [(_slug, name, description)] = models_retaining_described(root, "application/APP-BOUTIQUE")
    assert description == ""
    assert models_retaining(root, "application/APP-BOUTIQUE") == [(SLUG, name)]
