"""Format et rangement d'une décision DMN (ticket docflow c68594d6, epic « Cartographie —
décisions DMN ») : fichier DMN gardé tel quel, clé propre, rattachements par
`urban:reference`, contrôles à la lecture.

Fichiers d'exemple (`tests/fixtures/dmn`) :
- `dmnjs-dish-1_3.dmn` : l'exemple « Dish » de bpmn-io/dmn-js-examples (licence MIT),
  exporté par dmn-js, DMN 1.3 ;
- `kie-loan-1_2.dmn` : un modèle d'apache/incubator-kie-tools (licence Apache 2.0,
  en-tête gardé), DMN 1.2 ;
- `kie-loan-1_5.dmn` : le même, aux espaces de noms de DMN 1.5 (ce qu'écrit l'éditeur
  KIE actuel), sans autre changement.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.decision import (
    decision_path,
    decisions_detailing,
    new_decision_xml,
    parse_decision,
    preview,
    read_decision,
    referenced_objects,
    renamed_decision,
    save_decision,
    with_decision_name,
    with_definitions_id,
    with_detail,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.format import FORMAT_PATH
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.cartographie.xml_text import URBAN_NS
from ossie_studio.doc_index.rules import CartoRule
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

FIXTURES = Path(__file__).parent / "fixtures" / "dmn"
DISH = (FIXTURES / "dmnjs-dish-1_3.dmn").read_text(encoding="utf-8")
LOAN_12 = (FIXTURES / "kie-loan-1_2.dmn").read_text(encoding="utf-8")
LOAN_15 = (FIXTURES / "kie-loan-1_5.dmn").read_text(encoding="utf-8")

TYPES = {
    "decision": "title: Décision\nx-archimate: BusinessProcess\nx-details: dmn\ntype: object\n",
    "processus": "title: Processus\nx-archimate: BusinessProcess\nx-details: bpmn\ntype: object\n",
    "objet-metier": "title: Objet métier\nx-archimate: BusinessObject\ntype: object\n",
    "contrainte": "title: Contrainte\nx-archimate: Constraint\ntype: object\n",
    "application": "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
}
OBJECTS = {
    "decision/DEC-PLAT": "Choix du plat",
    "processus/PRC-VENTE": "Vente",
    "objet-metier/OBJ-CLIENT": "Client",
    "contrainte/CTR-SAISON": "Saison",
    "application/APP-CAISSE": "Caisse",
}


def _files() -> dict[str, str]:
    files = {f"cartographie/types/{slug}.schema.yaml": text for slug, text in TYPES.items()}
    for ref, name in OBJECTS.items():
        type_slug, key = ref.split("/")
        files[f"cartographie/objets/{type_slug}/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: {type_slug}\nnom: {name}\n"
        )
    files[FORMAT_PATH] = "version: 2\n"
    return files


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for rel, text in _files().items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def _attach(text: str, element: str, key: str, type_slug: str) -> str:
    """Le texte, l'élément `id="element"` rattaché (comme le fera l'éditeur urban-dmn)."""
    start = text.index(f'id="{element}"')
    end = text.index(">", start) + 1
    ext = (
        f'<extensionElements><urban:reference xmlns:urban="{URBAN_NS}" cle="{key}" '
        f'type="{type_slug}"/></extensionElements>'
    )
    if text[end - 2] == "/":  # élément vide, écrit en une balise
        tag = text[text.rindex("<", 0, start) + 1 :].split()[0]
        return text[: end - 2].rstrip() + ">" + ext + f"</{tag}>" + text[end:]
    return text[:end] + ext + text[end:]


def _without_container(text: str) -> str:
    """Le texte sans le premier `extensionElements` vide (ouvert/fermé ou en une balise)."""
    pattern = r"<((?:dmn:)?extensionElements)\s*>\s*</\1>|<(?:dmn:)?extensionElements\s*/>"
    return re.sub(pattern, "", text, count=1)


def test_cle_rattachee_a_deux_types_un_nom_par_objet(root: Path) -> None:
    """Ticket 0527421d (critères 2 et 3), voie (a) retirée : urban-dmn 3.1.0 apparie un
    élément à l'objet de même type ET de même clé. `objet-metier/1001` et
    `application/1001`, rattachés dans la même décision, reçoivent chacun leur nom à
    jour ; un objet renommé voit son nouveau nom, même quand sa clé existe dans un autre
    type."""
    for type_slug, name in (("objet-metier", "Client"), ("application", "ERP")):
        target = root / f"cartographie/objets/{type_slug}/1001.yaml"
        target.write_text(f"cle: '1001'\ntype: {type_slug}\nnom: {name}\n", encoding="utf-8")
    text = _attach(DISH, "dayType_id", "1001", "objet-metier")
    text = _attach(text, "temperature_id", "1001", "application")
    text = _attach(text, "season", "CTR-SAISON", "contrainte")
    decision = parse_decision(text)
    assert {(r.key, r.type) for r in decision.references} >= {
        ("1001", "objet-metier"), ("1001", "application"), ("CTR-SAISON", "contrainte")
    }  # fmt: skip
    names = referenced_objects(decision, read_cartographie(root))
    assert sorted((n["type"], n["cle"], n["nom"]) for n in names) == [
        ("application", "1001", "ERP"), ("contrainte", "CTR-SAISON", "Saison"),
        ("objet-metier", "1001", "Client"),
    ]  # fmt: skip
    target = root / "cartographie/objets/application/1001.yaml"
    target.write_text("cle: '1001'\ntype: application\nnom: ERP central\n", encoding="utf-8")
    renamed = referenced_objects(decision, read_cartographie(root))
    assert {"cle": "1001", "nom": "ERP central", "type": "application"} in renamed


def test_reference_sans_type_d_une_cle_ambigue_rien_n_est_devine(root: Path) -> None:
    """Ticket 0527421d (critère 4) : une référence sans type dont la clé existe dans deux
    types ne désigne aucun objet. Les deux objets de l'espace sont envoyés : le composant
    ne complète une référence sans type que par l'objet de même clé seul de la liste,
    il ne devine donc pas."""
    for type_slug, name in (("objet-metier", "Client"), ("application", "ERP")):
        target = root / f"cartographie/objets/{type_slug}/1001.yaml"
        target.write_text(f"cle: '1001'\ntype: {type_slug}\nnom: {name}\n", encoding="utf-8")
    text = _attach(DISH, "dayType_id", "1001", "objet-metier")
    text = text.replace('type="objet-metier"', "", 1)
    decision = parse_decision(text)
    assert ("1001", "") in {(r.key, r.type) for r in decision.references}
    names = referenced_objects(decision, read_cartographie(root))
    assert sorted((n["type"], n["cle"], n["nom"]) for n in names) == [
        ("application", "1001", "ERP"), ("objet-metier", "1001", "Client"),
    ]  # fmt: skip


@pytest.mark.parametrize(("text", "version"), [(DISH, "1.3"), (LOAN_12, "1.2"), (LOAN_15, "1.5")])
def test_fichiers_dmnjs_et_kie_se_lisent(text: str, version: str) -> None:
    """Critère 1 : lecture sans erreur, version reconnue, dessin compté."""
    decision = parse_decision(text)
    assert decision.version == version
    assert decision.has_diagram
    assert decision.counts["decisions"] > 0 and decision.counts["inputs"] > 0
    assert decision.detail_of is None  # non rattaché : permis


@pytest.mark.parametrize("bad", ["NaN", "INF", "-INF", "1e999"])
def test_coordonnee_non_finie_lue_comme_zero(tmp_path: Path, bad: str) -> None:
    """Ticket 9fd73cf5 : comme pour le BPMN, un nombre non fini dans l'aperçu rendait
    la liste des décisions impossible à écrire en JSON (500)."""
    text = (
        DISH.replace('x="303"', f'x="{bad}"')
        .replace('height="45" width="125" x="105"', f'height="45" width="{bad}" x="105"')
        .replace('<di:waypoint x="510"', f'<di:waypoint x="{bad}"')
    )
    decision = parse_decision(text)
    assert (decision.shapes[0].x, decision.shapes[1].width) == (0.0, 0.0)
    assert decision.edges[0].points[0] == (0.0, 226.0)
    json.dumps(preview(decision, read_cartographie(tmp_path)), allow_nan=False)
    # Non numérique : 0, comme avant ; fichier sain : même aperçu qu'avant.
    assert parse_decision(DISH.replace('x="303"', 'x="abc"')).shapes[0].x == 0.0
    assert parse_decision(DISH).shapes[0].x == 303.0


def test_retouches_quand_le_nom_contient_un_chevron() -> None:
    """Ticket ebc23784 : `>` est permis tel quel dans une valeur d'attribut ; la balise
    `definitions` coupée au premier `>` rendait le texte retouché illisible."""
    text = DISH.replace('id="dish" name="Dish"', 'name="Score > 700" id="dish"')
    attached = with_detail(text, "OBJ-CLIENT", "objet-metier")
    assert parse_decision(attached).detail_of == "OBJ-CLIENT"
    assert with_detail(attached, None) == text
    aligned = with_definitions_id(text, "DEC-NEUF")
    assert aligned == text.replace('id="dish"', 'id="DEC-NEUF"')  # un seul `id`
    assert parse_decision(aligned).id == "DEC-NEUF"
    renamed = with_decision_name(text, "Plat")
    assert renamed == text.replace('name="Score > 700"', 'name="Plat"')


@pytest.mark.parametrize("text", [DISH, LOAN_12, LOAN_15])
def test_retouche_du_rattachement_seule(text: str) -> None:
    """Critère 1 : après une retouche du rattachement, le fichier est identique à
    l'original hormis cette retouche (et la retouche défaite rend l'original)."""
    attached = with_detail(text, "DEC-PLAT", "decision")
    assert parse_decision(attached).detail_of == "DEC-PLAT"
    reference = f'<urban:reference xmlns:urban="{URBAN_NS}" cle="DEC-PLAT" type="decision"/>'
    # Seuls changent la référence et son conteneur sous `definitions` (créé, ou une
    # balise vide `<dmn:extensionElements />` qui s'ouvre pour la recevoir).
    assert _without_container(attached.replace(reference, "")) == _without_container(text)
    # Défaite, la retouche rend l'original ; un conteneur vide d'origine, devenu inutile,
    # part avec la référence.
    assert with_detail(attached, None) in (text, _without_container(text))
    # L'`id` du document, aligné sur une clé : seul l'attribut change.
    renamed = with_definitions_id(text, "DEC-PLAT-DETAIL")
    assert parse_decision(renamed).id == "DEC-PLAT-DETAIL"
    assert len(renamed) - len(text) == len("DEC-PLAT-DETAIL") - len(parse_decision(text).id)


def test_rattachements_gardes_et_controles(root: Path) -> None:
    """Critères 2 et 3 : une Input Data rattachée garde sa clé ; un fichier rattaché à un
    objet d'un type `x-details: bpmn` est refusé à l'écriture, signalé à la lecture."""
    text = with_detail(_attach(DISH, "dayType_id", "OBJ-CLIENT", "objet-metier"), "DEC-PLAT")
    text = _attach(text, "host_ks", "CTR-SAISON", "contrainte")
    save_decision(root, "DEC-PLAT-DETAIL", text, create=True)
    found = read_decision(root, "DEC-PLAT-DETAIL")
    assert found.problems == []
    assert found.decision is not None
    refs = {(r.kind, r.key, r.element) for r in found.decision.references}
    assert ("input_data", "OBJ-CLIENT", "dayType_id") in refs
    assert ("knowledge_source", "CTR-SAISON", "host_ks") in refs
    assert ("definitions", "DEC-PLAT", "dish") not in refs  # l'id suit la clé
    assert found.decision.detail_of == "DEC-PLAT"
    assert decisions_detailing(root, "decision/DEC-PLAT") == ["DEC-PLAT-DETAIL"]
    # Le fichier écrit : le texte d'origine, `id` du document aligné sur la clé.
    written = (root / decision_path("DEC-PLAT-DETAIL")).read_text(encoding="utf-8")
    assert written == with_definitions_id(text, "DEC-PLAT-DETAIL")

    # Rattaché à un processus métier `x-details: bpmn` : refusé, nommé.
    with pytest.raises(CartographieError) as refused:
        save_decision(root, "DEC-AUTRE", with_detail(DISH, "PRC-VENTE"), create=True)
    assert {p.code for p in refused.value.problems} == {"decision_detail_not_dmn"}
    # Ticket 43d5f5f4 (« par défaut tu mets tous les objets ») : Input Data vers une
    # application, Knowledge Source vers un objet métier, acceptés et relus sans problème.
    free = _attach(_attach(DISH, "dayType_id", "APP-CAISSE", "application"), "host_ks",
                   "OBJ-CLIENT", "objet-metier")  # fmt: skip
    save_decision(root, "DEC-LIBRE", free, create=True)
    assert read_decision(root, "DEC-LIBRE").problems == []
    # Une relation n'est jamais un objet qu'on pose : refusée, pour l'une et l'autre nature.
    (root / "cartographie/types/association.schema.yaml").write_text(
        "title: Association\nx-archimate: Association\ntype: object\n", encoding="utf-8"
    )
    relation = root / "cartographie/objets/association/rel-plat-client.yaml"
    relation.parent.mkdir(parents=True, exist_ok=True)
    relation.write_text(
        "cle: REL-PLAT-CLIENT\ntype: association\nnom: Lien\n"
        "source: decision/DEC-PLAT\ncible: objet-metier/OBJ-CLIENT\n",
        encoding="utf-8",
    )
    wrong = _attach(_attach(DISH, "dayType_id", "REL-PLAT-CLIENT", "association"), "host_ks",
                    "REL-PLAT-CLIENT", "association")  # fmt: skip
    with pytest.raises(CartographieError) as refused:
        save_decision(root, "DEC-AUTRE", wrong, create=True)
    assert {p.code for p in refused.value.problems} == {
        "decision_input_data_not_allowed",
        "decision_knowledge_source_not_allowed",
    }


def test_decision_et_bkm_rattaches(root: Path) -> None:
    """Ticket 99d61588 : une décision et un BKM rattachés gardent leur référence et sont
    contrôlés comme une Input Data — clé connue sans problème, clé inconnue signalée avec
    l'élément en cause, relation refusée."""
    text = _attach(_attach(DISH, "season", "APP-CAISSE", "application"), "elMenu",
                   "CTR-SAISON", "contrainte")  # fmt: skip
    save_decision(root, "DEC-RATTACHEE", text, create=True)
    found = read_decision(root, "DEC-RATTACHEE")
    assert found.problems == []
    assert found.decision is not None
    refs = {(r.kind, r.key, r.element) for r in found.decision.references}
    assert ("decision", "APP-CAISSE", "season") in refs
    assert ("business_knowledge_model", "CTR-SAISON", "elMenu") in refs
    # La clé supprimée : signalée, avec l'id de l'élément.
    (root / "cartographie/objets/application/app-caisse.yaml").unlink()
    assert [(p.code, p.detail, p.field) for p in read_decision(root, "DEC-RATTACHEE").problems] == [
        ("decision_reference_unknown", "APP-CAISSE", "season")
    ]
    # Une relation : refusée pour l'une et l'autre nature.
    (root / "cartographie/types/association.schema.yaml").write_text(
        "title: Association\nx-archimate: Association\ntype: object\n", encoding="utf-8"
    )
    relation = root / "cartographie/objets/association/rel-plat-client.yaml"
    relation.parent.mkdir(parents=True, exist_ok=True)
    relation.write_text(
        "cle: REL-PLAT-CLIENT\ntype: association\nnom: Lien\n"
        "source: decision/DEC-PLAT\ncible: objet-metier/OBJ-CLIENT\n",
        encoding="utf-8",
    )
    wrong = _attach(_attach(DISH, "season", "REL-PLAT-CLIENT", "association"), "elMenu",
                    "REL-PLAT-CLIENT", "association")  # fmt: skip
    with pytest.raises(CartographieError) as refused:
        save_decision(root, "DEC-AUTRE", wrong, create=True)
    assert {p.code for p in refused.value.problems} == {
        "decision_decision_not_allowed",
        "decision_business_knowledge_model_not_allowed",
    }


def test_reference_vers_une_cle_supprimee(root: Path) -> None:
    """Critère 4 : l'objet supprimé, la référence est signalée avec l'élément en cause,
    à la lecture et au journal de validation."""
    text = _attach(DISH, "dayType_id", "OBJ-CLIENT", "objet-metier")
    save_decision(root, "DEC-PLAT-DETAIL", text, create=True)
    (root / "cartographie/objets/objet-metier/obj-client.yaml").unlink()
    found = read_decision(root, "DEC-PLAT-DETAIL")
    assert [(p.code, p.detail, p.field) for p in found.problems] == [
        ("decision_reference_unknown", "OBJ-CLIENT", "dayType_id")
    ]
    # Au journal, la référence cassée vient de la règle des références de l'index (comme
    # pour un processus, ticket 970e183d) : la règle de la cartographie ne la double pas.
    findings = [f for f in CartoRule().check(root) if f.path == decision_path("DEC-PLAT-DETAIL")]
    assert findings == []


def test_entites_refusees_et_pas_du_dmn(root: Path) -> None:
    """Critère 5 : un fichier qui déclare des entités est refusé (defusedxml)."""
    bomb = '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]>' + DISH.split("?>", 1)[1]
    with pytest.raises(CartographieError) as refused:
        parse_decision(bomb)
    assert refused.value.code == "decision_unreadable"
    bpmn = '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="X"/>'
    with pytest.raises(CartographieError) as refused:
        parse_decision(bpmn)
    assert refused.value.code == "decision_not_dmn"
    # Sans dessin, `id` différent : signalés à la lecture d'un fichier déposé tel quel.
    target = root / decision_path("DEC-SANS-DESSIN")
    target.parent.mkdir(parents=True, exist_ok=True)
    no_drawing = DISH.split("<dmndi:DMNDI>")[0] + "</definitions>\n"
    target.write_text(no_drawing, encoding="utf-8")
    codes = {p.code for p in read_decision(root, "DEC-SANS-DESSIN").problems}
    assert codes == {"decision_no_diagram", "decision_id_mismatch"}


async def test_supprimer_un_objet_rattache_reste_permis(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """Critère 4 : supprimer un objet cité par une décision n'est pas refusé."""
    space: ApiSpace = await make_api_space(client, app, tmp_path)
    files = _files()
    files[decision_path("DEC-PLAT-DETAIL")] = with_definitions_id(
        _attach(DISH, "dayType_id", "OBJ-CLIENT", "objet-metier"), "DEC-PLAT-DETAIL"
    )
    forge_edit(space, files)
    deleted = await space.client.delete(f"{space.base}/cartographie/objets/objet-metier/OBJ-CLIENT")
    assert deleted.status_code in (200, 204), deleted.text


def test_renommer_le_diagramme_et_sa_decision_de_meme_nom() -> None:
    """« Renommer… » (Gael, 20/12/2026) : le nom du `dmn:definitions`, celui de la
    vignette, et la seule décision dessinée qui portait le même nom."""
    text = new_decision_xml("DMN-REMISE", "Remise d'un livre")
    renamed = renamed_decision(text, "Remise en ligne")
    assert parse_decision(renamed).name == "Remise en ligne"
    assert renamed == text.replace('name="Remise d\'un livre"', 'name="Remise en ligne"')
    assert '<decision id="Decision_1" name="Remise en ligne" />' in renamed


def test_renommer_garde_une_decision_au_nom_different() -> None:
    text = new_decision_xml("DMN-REMISE", "Remise").replace(
        '<decision id="Decision_1" name="Remise"', '<decision id="Decision_1" name="Taux"'
    )
    renamed = renamed_decision(text, "Remise en ligne")
    assert '<decision id="Decision_1" name="Taux"' in renamed
    assert parse_decision(renamed).name == "Remise en ligne"


def test_renommer_garde_les_decisions_quand_il_y_en_a_plusieurs() -> None:
    text = new_decision_xml("DMN-REMISE", "Remise")
    two = text.replace(
        '<decision id="Decision_1" name="Remise" />',
        '<decision id="Decision_1" name="Remise" /><decision id="Decision_2" name="Taux" />',
    )
    assert two != text
    renamed = renamed_decision(two, "Remise en ligne")
    assert '<decision id="Decision_1" name="Remise" />' in renamed
