"""Légende d'un modèle ArchiMate et couleur de fond des notes (epic 4ce37664, tickets 87a8eec1
et b7963f48) : les clés de `urban-archimate` 0.17.0 (`legende` du modèle, `generique.legende`,
`vues.<vue>.legende` et `noeuds.<nœud>.couleur` du graphique) relues par le serveur sans
erreur, transmises au composant et réécrites telles quelles ; un modèle sans légende inchangé
à l'octet près ; le ménage des marquages orphelins à toute écriture ; les outils MCP qui
réécrivent le modèle gardent sa légende ; les exports Mermaid et PlantUML n'en portent rien."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from ossie_studio.api.cartographie_model_export import FORMATS, build_export
from ossie_studio.cartographie.diagram import (
    contract_schema,
    diagram_path,
    graphic_path,
    hydrate,
    parse_diagram,
    read_diagram,
    rules_path,
    save_drawing,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject, CartoType, object_path
from ossie_studio.cartographie.space import read_cartographie, save_object
from ossie_studio.mcp_surface.document_type_base import Location
from ossie_studio.mcp_surface.document_type_stores import CartoModelStore
from tests.carto_helpers import create_type

SLUG = "librairie"
# Un modèle inventé de librairie : deux applications, le flux entre elles, un élément
# générique (maquette) et une note.
MODEL = """\
id: MOD-LIBRAIRIE
nom: Librairie
regles: cartographie/regles/standard.rules.yaml
graphique: cartographie/modeles/librairie.graphique.yaml
documents:
- cartographie/objets/application/app-librairie.yaml
- cartographie/objets/application/app-caisse.yaml
- cartographie/objets/flux/flx-panier.yaml
elements:
- APP-LIBRAIRIE
- APP-CAISSE
relationships:
- FLX-PANIER
vues:
- id: V1
  noeuds:
  - id: N1
    element: APP-LIBRAIRIE
  - id: N2
    element: APP-CAISSE
  - id: N3
    generique:
      type: application
      archimate: ApplicationComponent
      nom: Futur entrepôt
  - id: N4
    note: Livraison le mardi
  connexions:
  - id: C1
    relationship: FLX-PANIER
    de: N1
    vers: N2
"""
# La forme du composant : items dans l'ordre, marquages par clé triés, ids dans l'ordre des
# items, la légende après les cultures (ici absentes).
LEGEND = """\
legende:
  items:
  - id: a
    libelle: Groupe applicatif
    couleur: '#2e7d32'
  - id: acme
    libelle: Périmètre Acme
    couleur: '#1565c0'
  elements:
    APP-CAISSE:
    - acme
    APP-LIBRAIRIE:
    - a
    - acme
"""
GRAPHIC = """\
vues:
  V1:
    noeuds:
      N1: {x: 40, y: 40}
      N2: {x: 300, y: 40}
      N3: {x: 40, y: 200}
      N4: {x: 300, y: 200, couleur: blue}
    legende: {x: 560, y: 40}
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    create_type(tmp_path, CartoType("application", "Application", "ApplicationComponent", {}))
    create_type(tmp_path, CartoType("flux", "Flux", "Flow", {}))
    for obj in (
        CartoObject("APP-LIBRAIRIE", "application", "Librairie en ligne"),
        CartoObject("APP-CAISSE", "application", "Caisse"),
        CartoObject(
            "FLX-PANIER", "flux", "Envoie le panier", source="APP-LIBRAIRIE", target="APP-CAISSE"
        ),
    ):
        save_object(tmp_path, obj, create=True)
    for path, text in (
        (diagram_path(SLUG), MODEL),
        (rules_path("standard"), "lang: fr\n"),
        (graphic_path(SLUG), GRAPHIC),
    ):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def _model_file(root: Path) -> str:
    return (root / diagram_path(SLUG)).read_text(encoding="utf-8")


def _graphic_file(root: Path) -> str:
    return (root / graphic_path(SLUG)).read_text(encoding="utf-8")


def _write_model(root: Path, text: str) -> None:
    (root / diagram_path(SLUG)).write_text(text, encoding="utf-8")


def _hydrated(root: Path) -> dict[str, Any]:
    return hydrate(read_diagram(root, SLUG), read_cartographie(root))


def _rendered(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ce que rend `save()` du composant après l'ouverture : le modèle sans les `data`, et
    le graphique."""
    hydrated = _hydrated(root)
    skipped = ("types", "regles", "graphique", "documents")
    modele = {k: v for k, v in hydrated.items() if k not in skipped}
    modele["regles"] = hydrated["regles"]["chemin"]
    modele["graphique"] = hydrated["graphique"]["chemin"]
    modele["documents"] = [d["chemin"] for d in hydrated["documents"]]
    return modele, hydrated["graphique"]["data"]


def _save(root: Path, modele: dict[str, Any], graphique: dict[str, Any]) -> None:
    save_drawing(root, SLUG, modele, graphique, [])


def _with_generic_mark(text: str, ids: str = "[acme]") -> str:
    return text.replace(
        "      nom: Futur entrepôt\n", f"      nom: Futur entrepôt\n      legende: {ids}\n"
    )


def test_modele_avec_legende_relu_et_transmis_au_composant(root: Path) -> None:
    _write_model(root, _with_generic_mark(MODEL) + LEGEND)
    hydrated = _hydrated(root)
    # Le modèle hydraté reste conforme au contrat du composant (0.17.0).
    assert [e.message for e in Draft202012Validator(contract_schema()).iter_errors(hydrated)] == []
    assert hydrated["legende"]["elements"] == {
        "APP-CAISSE": ["acme"],
        "APP-LIBRAIRIE": ["a", "acme"],
    }
    generic = hydrated["vues"][0]["noeuds"][2]["generique"]
    assert generic["legende"] == ["acme"]
    view = hydrated["graphique"]["data"]["vues"]["V1"]
    assert view["legende"] == {"x": 560, "y": 40}
    assert view["noeuds"]["N4"]["couleur"] == "blue"


def test_legende_marques_et_couleur_reecrites_a_l_octet_pres(root: Path) -> None:
    # Le piège 1 du ticket : sans les nouvelles clés, « Enregistrer » les perdait.
    _write_model(root, _with_generic_mark(MODEL) + LEGEND)
    modele, graphique = _rendered(root)
    _save(root, modele, graphique)
    assert _model_file(root) == _with_generic_mark(MODEL) + LEGEND
    assert _graphic_file(root) == GRAPHIC


def test_modele_sans_legende_reecrit_a_l_octet_pres(root: Path) -> None:
    _write_model(root, MODEL + "# écrit à la main\n")
    modele, graphique = _rendered(root)
    _save(root, modele, graphique)
    assert _model_file(root) == MODEL + "# écrit à la main\n"


def test_couleur_inconnue_d_une_note_reecrite_telle_quelle(root: Path) -> None:
    # Une valeur que la palette ne connaît pas (modèle venu d'ailleurs) n'est pas réécrite.
    (root / graphic_path(SLUG)).write_text(GRAPHIC.replace("couleur: blue", "couleur: turquoise"))
    modele, graphique = _rendered(root)
    _save(root, modele, graphique)
    assert "couleur: turquoise" in _graphic_file(root)


def test_marquages_orphelins_retires_a_l_ecriture(root: Path) -> None:
    modele, graphique = _rendered(root)
    modele["legende"] = {
        "items": [{"id": "a", "libelle": "Groupe applicatif", "couleur": "#2e7d32"}],
        # Une relation, une clé retirée, un item absent : rien de tout cela ne se dessine.
        "elements": {
            "FLX-PANIER": ["a"],
            "APP-ABSENTE": ["a"],
            "APP-CAISSE": ["zz"],
            "APP-LIBRAIRIE": ["zz", "a"],
        },
    }
    modele["vues"][0]["noeuds"][2]["generique"]["legende"] = ["zz", "a"]
    _save(root, modele, graphique)
    diagram = parse_diagram(_model_file(root))
    assert diagram.legend == {
        "items": [{"id": "a", "libelle": "Groupe applicatif", "couleur": "#2e7d32"}],
        "elements": {"APP-LIBRAIRIE": ["a"]},
    }
    assert diagram.views[0].nodes[2].generic is not None
    assert diagram.views[0].nodes[2].generic.legend == ("a",)


def test_legende_sans_item_n_est_pas_ecrite(root: Path) -> None:
    _write_model(root, _with_generic_mark(MODEL) + LEGEND)
    modele, graphique = _rendered(root)
    modele["legende"] = {"items": []}
    _save(root, modele, graphique)
    assert _model_file(root) == MODEL


def test_item_en_double_refuse(root: Path) -> None:
    modele, graphique = _rendered(root)
    item = {"id": "a", "libelle": "Groupe applicatif", "couleur": "#2e7d32"}
    modele["legende"] = {"items": [item, {**item, "libelle": "Autre"}]}
    with pytest.raises(CartographieError) as refused:
        _save(root, modele, graphique)
    assert refused.value.code == "model_invalid"
    assert [p.code for p in refused.value.problems] == ["model_legend_item_duplicate"]


@pytest.mark.parametrize("fmt", ["mermaid", "plantuml"])
def test_export_texte_sans_trace_de_la_legende(root: Path, fmt: str) -> None:
    # Contrat du composant : Mermaid et PlantUML ne gardent ni pastille ni cartouche.
    _write_model(root, _with_generic_mark(MODEL) + LEGEND)
    carto = read_cartographie(root)
    diagram = read_diagram(root, SLUG, carto).diagram
    assert diagram is not None
    text = build_export(diagram, carto, fmt, "", FORMATS[fmt]["versions"][0]).text
    assert "Librairie en ligne" in text
    assert "Groupe applicatif" not in text and "Périmètre Acme" not in text


def _mcp_write(root: Path, text: str) -> None:
    location = Location("carto_modele", {"slug": SLUG}, diagram_path(SLUG))
    CartoModelStore().write(root, location, yaml.safe_load(text), create=False)


def test_outil_mcp_qui_ne_connait_pas_la_legende_la_garde(root: Path) -> None:
    _write_model(root, MODEL + LEGEND)
    renamed = MODEL.replace("nom: Librairie\n", "nom: Librairie du quartier\n")
    _mcp_write(root, renamed)
    assert _model_file(root) == renamed + LEGEND
    # Le graphique (cartouche, couleur de la note) n'est pas touché.
    assert _graphic_file(root) == GRAPHIC


def test_outil_mcp_retire_la_legende_par_une_liste_vide(root: Path) -> None:
    _write_model(root, MODEL + LEGEND)
    _mcp_write(root, MODEL + "legende:\n  items: []\n")
    assert _model_file(root) == MODEL


def test_element_retire_du_modele_emporte_ses_marques(root: Path) -> None:
    _write_model(root, MODEL + LEGEND)
    modele, _graphique = _rendered(root)
    modele["elements"] = ["APP-LIBRAIRIE"]
    modele["relationships"] = []
    modele["documents"] = [object_path("application", "APP-LIBRAIRIE")]
    modele["vues"] = [{"id": "V1", "noeuds": [{"id": "N1", "element": "APP-LIBRAIRIE"}]}]
    _save(root, modele, {"vues": {"V1": {"legende": {"x": 10, "y": 10}}}})
    legend = parse_diagram(_model_file(root)).legend
    assert legend is not None and legend["elements"] == {"APP-LIBRAIRIE": ["a", "acme"]}
