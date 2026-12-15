"""Cultures d'un modèle ArchiMate (epic 2c9c3656, ticket cde9907e) : les clés du composant
`urban-archimate` 0.13.0 (`cultures`, `culture_affichee`, `libelles`) lues, écrites et
transmises telles quelles, rangées dans le fichier du modèle seulement ; un modèle sans
culture inchangé à l'octet près ; le ménage des libellés orphelins à toute écriture ; les
exports Mermaid et PlantUML dans la culture affichée, avec la règle d'étiquettes du
composant ; les outils MCP qui réécrivent le modèle gardent ses cultures."""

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
from ossie_studio.cartographie.labels import TypeLabel
from ossie_studio.cartographie.model import CartoObject, CartoType, object_path
from ossie_studio.cartographie.space import read_cartographie, save_object
from ossie_studio.mcp_surface.document_type_base import Location
from ossie_studio.mcp_surface.document_type_stores import CartoModelStore
from tests.carto_helpers import create_type
from tests.space_fixture import ApiSpace
from tests.test_cartographie_models import space  # noqa: F401 — même espace que les modèles

SLUG = "librairie"
# Un modèle inventé de librairie : deux applications et le flux entre elles.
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
  connexions:
  - id: C1
    relationship: FLX-PANIER
    de: N1
    vers: N2
"""
# La forme du composant : par culture, puis par clé d'objet, clés triées.
CULTURES = """\
cultures:
- en-GB
- de
culture_affichee: en-GB
libelles:
  en-GB:
    APP-LIBRAIRIE: Online bookshop
    FLX-PANIER: Sends the basket
"""
CULTURE_KEYS = ("cultures", "culture_affichee", "libelles")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    create_type(tmp_path, CartoType("application", "Application", "ApplicationComponent", {}))
    create_type(tmp_path, CartoType("flux", "Flux", "Flow", {"canal": {"type": "string"}}))
    for obj in (
        CartoObject("APP-LIBRAIRIE", "application", "Librairie en ligne"),
        CartoObject("APP-CAISSE", "application", "Caisse"),
        CartoObject(
            "FLX-PANIER",
            "flux",
            "Envoie le panier",
            properties={"canal": "fichier"},
            source="APP-LIBRAIRIE",
            target="APP-CAISSE",
        ),
    ):
        save_object(tmp_path, obj, create=True)
    for path, text in (
        (diagram_path(SLUG), MODEL),
        (rules_path("standard"), "lang: fr\n"),
        (graphic_path(SLUG), "vues: {}\n"),
    ):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return tmp_path


def _model_file(root: Path) -> str:
    return (root / diagram_path(SLUG)).read_text(encoding="utf-8")


def _write_model(root: Path, text: str) -> None:
    (root / diagram_path(SLUG)).write_text(text, encoding="utf-8")


def _rendered(root: Path) -> dict[str, Any]:
    """Ce que rend `save()` du composant après l'ouverture : le modèle sans les `data`."""
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    skipped = ("types", "regles", "graphique", "documents")
    modele = {k: v for k, v in hydrated.items() if k not in skipped}
    modele["regles"] = hydrated["regles"]["chemin"]
    modele["graphique"] = hydrated["graphique"]["chemin"]
    modele["documents"] = [d["chemin"] for d in hydrated["documents"]]
    return modele


def _save(root: Path, modele: dict[str, Any]) -> None:
    save_drawing(root, SLUG, modele, {"vues": {}}, [])


def _with_cultures(
    modele: dict[str, Any], labels: dict[str, dict[str, str]], shown: str = "en-GB"
) -> dict[str, Any]:
    return {**modele, "cultures": ["en-GB", "de"], "culture_affichee": shown, "libelles": labels}


def test_modele_sans_culture_reecrit_a_l_octet_pres(root: Path) -> None:
    _write_model(root, MODEL + "# écrit à la main\n")
    _save(root, _rendered(root))
    assert _model_file(root) == MODEL + "# écrit à la main\n"


def test_cultures_et_libelles_ecrits_dans_le_fichier_du_modele_seulement(root: Path) -> None:
    # Dans le désordre, comme une saisie : l'écriture range les clés.
    labels = {"en-GB": {"FLX-PANIER": "Sends the basket", "APP-LIBRAIRIE": "Online bookshop"}}
    _save(root, _with_cultures(_rendered(root), labels))
    assert _model_file(root) == MODEL + CULTURES
    # L'objet et le flux de la cartographie ne changent pas.
    carto = read_cartographie(root)
    assert carto.find("application/APP-LIBRAIRIE")[1].name == "Librairie en ligne"  # type: ignore[index]
    assert carto.find("flux/FLX-PANIER")[1].name == "Envoie le panier"  # type: ignore[index]


def test_modele_hydrate_porte_les_cultures_et_les_noms_d_origine(root: Path) -> None:
    # Le composant dessine lui-même la culture affichée : Ossie ne renomme rien.
    _write_model(root, MODEL + CULTURES)
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    assert [e.message for e in Draft202012Validator(contract_schema()).iter_errors(hydrated)] == []
    assert {k: hydrated[k] for k in CULTURE_KEYS} == {
        "cultures": ["en-GB", "de"],
        "culture_affichee": "en-GB",
        "libelles": {
            "en-GB": {"APP-LIBRAIRIE": "Online bookshop", "FLX-PANIER": "Sends the basket"}
        },
    }
    names = [d["data"]["nom"] for d in hydrated["documents"]]
    assert names == ["Librairie en ligne", "Caisse", "Envoie le panier"]


def test_culture_retiree_emporte_ses_libelles_et_la_culture_affichee(root: Path) -> None:
    labels = {"en-GB": {"APP-LIBRAIRIE": "Online bookshop"}, "de": {"APP-LIBRAIRIE": "Buchladen"}}
    _save(root, {**_with_cultures(_rendered(root), labels), "cultures": ["de"]})
    diagram = parse_diagram(_model_file(root))
    assert (diagram.cultures, diagram.shown_culture) == (["de"], "")
    assert diagram.culture_labels == {"de": {"APP-LIBRAIRIE": "Buchladen"}}


def test_toutes_les_cultures_retirees_rendent_le_fichier_d_origine(root: Path) -> None:
    _write_model(root, MODEL + CULTURES)
    _save(root, {**_rendered(root), "cultures": [], "libelles": {}})
    assert _model_file(root) == MODEL


def test_element_retire_du_modele_emporte_ses_libelles(root: Path) -> None:
    labels = {"en-GB": {"APP-LIBRAIRIE": "Online bookshop", "APP-CAISSE": "Checkout"}}
    modele = _with_cultures(_rendered(root), labels)
    # La caisse et son flux retirés du dessin.
    modele["elements"] = ["APP-LIBRAIRIE"]
    modele["relationships"] = []
    modele["documents"] = [object_path("application", "APP-LIBRAIRIE")]
    modele["vues"] = [{"id": "V1", "noeuds": [{"id": "N1", "element": "APP-LIBRAIRIE"}]}]
    _save(root, modele)
    labels_left = parse_diagram(_model_file(root)).culture_labels
    assert labels_left == {"en-GB": {"APP-LIBRAIRIE": "Online bookshop"}}


def test_libelle_vide_n_est_pas_ecrit(root: Path) -> None:
    _save(root, _with_cultures(_rendered(root), {"en-GB": {"APP-LIBRAIRIE": ""}}))
    assert parse_diagram(_model_file(root)).culture_labels == {}


def test_culture_mal_formee_refusee(root: Path) -> None:
    with pytest.raises(CartographieError) as refused:
        _save(root, {**_rendered(root), "cultures": ["en GB"]})
    assert refused.value.code == "model_invalid"


@pytest.mark.parametrize("fmt", ["mermaid", "plantuml"])
def test_export_dans_la_culture_affichee_sans_marque(root: Path, fmt: str) -> None:
    _write_model(root, MODEL + CULTURES)
    carto = read_cartographie(root)
    diagram = read_diagram(root, SLUG, carto).diagram
    assert diagram is not None
    text = build_export(diagram, carto, fmt, "", FORMATS[fmt]["versions"][0]).text
    assert "Online bookshop" in text and "Sends the basket" in text
    # Sans libellé dans la culture affichée : le nom d'origine, sans marque.
    assert "Caisse" in text and "Librairie en ligne" not in text and "Envoie le panier" not in text


@pytest.mark.parametrize("fmt", ["mermaid", "plantuml"])
def test_export_seule_l_etiquette_du_nom_suit_la_culture(root: Path, fmt: str) -> None:
    # La règle du composant (`resolveLabels`) : seules les étiquettes `$.nom` changent.
    _write_model(root, MODEL + CULTURES)
    carto = read_cartographie(root)
    carto.labels["flux"] = [TypeLabel("$.nom"), TypeLabel("$.proprietes.canal")]
    diagram = read_diagram(root, SLUG, carto).diagram
    assert diagram is not None
    text = build_export(diagram, carto, fmt, "", FORMATS[fmt]["versions"][0]).text
    assert "Sends the basket" in text and "fichier" in text and "Envoie le panier" not in text


def test_export_culture_d_origine_affichee(root: Path) -> None:
    _write_model(root, MODEL + CULTURES.replace("culture_affichee: en-GB\n", ""))
    carto = read_cartographie(root)
    diagram = read_diagram(root, SLUG, carto).diagram
    assert diagram is not None
    text = build_export(diagram, carto, "mermaid", "", FORMATS["mermaid"]["versions"][0]).text
    assert "Librairie en ligne" in text and "Online bookshop" not in text


def _mcp_write(root: Path, text: str) -> None:
    location = Location("carto_modele", {"slug": SLUG}, diagram_path(SLUG))
    CartoModelStore().write(root, location, yaml.safe_load(text), create=False)


def test_outil_mcp_qui_ne_connait_pas_les_cultures_les_garde(root: Path) -> None:
    _write_model(root, MODEL + CULTURES)
    _mcp_write(root, MODEL.replace("nom: Librairie", "nom: Librairie du quartier"))
    assert (
        _model_file(root)
        == MODEL.replace("nom: Librairie", "nom: Librairie du quartier") + CULTURES
    )


def test_outil_mcp_retire_les_cultures_par_une_liste_vide(root: Path) -> None:
    _write_model(root, MODEL + CULTURES)
    _mcp_write(root, MODEL + "cultures: []\n")
    assert _model_file(root) == MODEL


async def test_enregistrer_les_cultures_par_l_ecran(space: ApiSpace) -> None:  # noqa: F811
    url = f"{space.base}/cartographie/modeles/boutique-applicatif"
    hydrated = (await space.client.get(f"{url}/hydrate")).json()
    skipped = ("types", "regles", "graphique", "documents")
    modele = {k: v for k, v in hydrated.items() if k not in skipped}
    modele |= {
        "regles": hydrated["regles"]["chemin"],
        "graphique": hydrated["graphique"]["chemin"],
        "documents": [d["chemin"] for d in hydrated["documents"]],
        "cultures": ["en-GB"],
        "culture_affichee": "en-GB",
        "libelles": {"en-GB": {"APP-BOUTIQUE": "Web shop"}},
    }
    body = {"modele": modele, "graphique": hydrated["graphique"]["data"], "nouvellesRelations": []}
    saved = await space.client.put(url, json=body)
    assert saved.status_code == 200, saved.text
    again = (await space.client.get(f"{url}/hydrate")).json()
    assert again["libelles"] == {"en-GB": {"APP-BOUTIQUE": "Web shop"}}
    assert again["documents"][0]["data"]["nom"] == "Boutique en ligne"
    exported = (await space.client.get(f"{url}/export", params={"format": "mermaid"})).json()
    assert "Web shop" in exported["text"] and "Boutique en ligne" not in exported["text"]
    # La fiche de l'objet est inchangée.
    objects = f"{space.base}/cartographie/objets"
    obj = (await space.client.get(f"{objects}/application/APP-BOUTIQUE")).json()
    assert obj["name"] == "Boutique en ligne"
