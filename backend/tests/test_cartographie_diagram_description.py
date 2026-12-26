"""La description d'un diagramme de séquence, d'un processus BPMN et d'une décision DMN
(ticket docflow 000d3a27) : stockée dans le fichier du diagramme (annexe de la séquence,
`bpmn:documentation` du processus, `description` du `dmn:definitions`), saisie avec
l'enregistrement existant, gardée par un enregistrement du dessin, montrée par la fiche
d'un objet pour les documents qui le détaillent ou le citent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml, parse_decision
from ossie_studio.cartographie.decision import with_description as decision_description
from ossie_studio.cartographie.process import (
    check_bpmn_schema,
    new_process_xml,
    parse_process,
    with_detail,
)
from ossie_studio.cartographie.process import with_description as process_description
from ossie_studio.cartographie.sequence import annex_sequence
from ossie_studio.cartographie.sequence import with_description as sequence_description
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

FIXTURES = Path(__file__).parent / "fixtures"
DISH = (FIXTURES / "dmn" / "dmnjs-dish-1_3.dmn").read_text("utf-8")
MERMAID = """sequenceDiagram
  participant L as Lecteur
  participant C as Caisse
  %% @m-1
  L->>C: Payer les livres
"""


# --- Le fichier : écrire, relire, retirer ---------------------------------------------------


def test_bpmn_description_ecrite_relue_puis_retiree_a_l_octet_pres() -> None:
    """Critère 1 (BPMN) : la `bpmn:documentation` du premier `bpmn:process`, avant son
    `extensionElements` (ordre du schéma) ; vidée, le fichier redevient celui d'avant."""
    created = new_process_xml("PRC-VENTE-LIVRES", "Vente", "PRC-VENTE", "processus-metier")
    described = process_description(created, "Vente au comptoir & en ligne <livres>")
    check_bpmn_schema(described)
    assert parse_process(described).description == "Vente au comptoir & en ligne <livres>"
    assert "<bpmn:documentation>Vente au comptoir &amp; en ligne &lt;livres&gt;" in described
    assert described.index("bpmn:documentation") < described.index("bpmn:extensionElements")
    assert process_description(described, "Vente au comptoir & en ligne <livres>") == described
    assert process_description(described, "  ") == created
    # Sans description, un fichier qui n'en a pas reste identique.
    assert process_description(created, "") is created
    # Le rattachement réécrit garde la description, et la description garde le rattachement.
    detached = with_detail(described, None)
    assert parse_process(detached).description.startswith("Vente au comptoir")
    assert parse_process(process_description(detached, "")).detail_of is None


def test_bpmn_documentation_d_un_autre_outil_lue_puis_remplacee() -> None:
    """Critère 3 (BPMN) : une `documentation` écrite par un autre outil, sur plusieurs
    lignes et indentée, se lit (sans les blancs de tête) et se remplace à sa place."""
    other = new_process_xml("PRC-A", "Retours").replace(
        'isExecutable="false">',
        'isExecutable="false">\n    <bpmn:documentation>\n      Retour d\'un livre abîmé.\n'
        "    </bpmn:documentation>",
    )
    assert parse_process(other).description == "Retour d'un livre abîmé."
    changed = process_description(other, "Retour d'un livre.")
    assert changed.count("documentation>") == 2
    assert parse_process(changed).description == "Retour d'un livre."
    check_bpmn_schema(changed)


def test_dmn_description_ecrite_relue_puis_retiree_a_l_octet_pres() -> None:
    """Critère 1 et 3 (DMN) : la `description` du `definitions`, sans préfixe dans un
    fichier à espace de noms par défaut ; lue dans un fichier qui la porte déjà."""
    created = new_decision_xml("DMN-REMISE", "Remise", "REG-FIDELITE", "regle")
    described = decision_description(created, "Remise accordée\naux lecteurs fidèles")
    assert parse_decision(described).description == "Remise accordée\naux lecteurs fidèles"
    assert described.index("<description>") < described.index("<extensionElements>")
    assert decision_description(described, "") == created
    assert decision_description(created, "") is created
    dish = decision_description(DISH, "Plat du jour")
    assert parse_decision(dish).description == "Plat du jour"
    assert decision_description(dish, "") == DISH
    prefixed = (
        '<dmn:definitions xmlns:dmn="https://www.omg.org/spec/DMN/20191111/MODEL/" id="D" '
        'name="D" namespace="https://example.org/d">\n  <dmn:description>Écrite ailleurs'
        '</dmn:description>\n  <dmn:decision id="d1" name="x"/>\n</dmn:definitions>\n'
    )
    assert parse_decision(prefixed).description == "Écrite ailleurs"
    assert "<dmn:description>Autre</dmn:description>" in decision_description(prefixed, "Autre")


def test_sequence_description_a_cote_du_nom_ancienne_forme_lue() -> None:
    """Critère 1 (séquence) : la clé `description` de l'annexe, à côté de `nom` ; l'ancienne
    forme `diagram.description` est lue, puis retirée à la première écriture."""
    diagram = {"description": "Ancienne", "references": []}
    old = {"version": 1, "nom": "Paiement", "diagram": diagram}
    assert annex_sequence(old).description == "Ancienne"
    written = sequence_description(old, " Paiement en caisse ")
    assert list(written) == ["version", "nom", "description", "diagram"]
    assert written["description"] == "Paiement en caisse"
    assert written["diagram"] == {"references": []}
    emptied = sequence_description(written, "")
    assert "description" not in emptied and annex_sequence(emptied).description == ""
    alone = sequence_description({"version": 1, "diagram": {"description": "x"}}, "")
    assert alone == {"version": 1}


# --- Les écrans : saisir, enregistrer le dessin, la fiche d'un objet ----------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/processus-metier.schema.yaml": (
                "title: Processus métier\nx-archimate: BusinessProcess\nx-details: bpmn\n"
                "type: object\n"
            ),
            "cartographie/types/regle.schema.yaml": (
                "title: Règle\nx-archimate: BusinessProcess\nx-details: dmn\ntype: object\n"
            ),
            "cartographie/types/interaction.schema.yaml": (
                "title: Interaction\nx-archimate: ApplicationInteraction\n"
                "x-details: sequence\ntype: object\n"
            ),
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/objets/processus-metier/prc-vente.yaml": (
                "cle: PRC-VENTE\ntype: processus-metier\nnom: Vente de livres\n"
            ),
            "cartographie/objets/regle/reg-fidelite.yaml": (
                "cle: REG-FIDELITE\ntype: regle\nnom: Remise fidélité\n"
            ),
            "cartographie/objets/interaction/int-paiement.yaml": (
                "cle: INT-PAIEMENT\ntype: interaction\nnom: Paiement\n"
            ),
            "cartographie/objets/application/app-caisse.yaml": (
                "cle: APP-CAISSE\ntype: application\nnom: Caisse\n"
            ),
            "cartographie/format.yaml": "version: 2\n",
        },
    )
    return space


def _url(space: ApiSpace, kind: str, rest: str = "") -> str:
    return f"{space.base}/cartographie/{kind}{rest}"


async def _fiche(space: ApiSpace, ref: str) -> dict[str, Any]:
    answer = await space.client.get(f"{space.base}/cartographie/objets/{ref}")
    assert answer.status_code == 200, answer.text
    detail: dict[str, Any] = answer.json()
    return detail


async def test_processus_saisie_videe_puis_gardee_par_le_dessin(space: ApiSpace) -> None:
    """Critères 1 et 2 (BPMN) : la description part avec l'enregistrement ; vidée, le
    fichier redevient celui d'avant, à l'octet. Un enregistrement du dessin (le XML que
    rend le composant, sans champ `description`) et un rattachement la gardent."""
    url = _url(space, "processus", "/PRC-VENTE-LIVRES")
    created = await space.client.post(
        _url(space, "processus"),
        json={"key": "PRC-VENTE-LIVRES", "name": "Vente", "detail_of": "PRC-VENTE"},
    )
    assert created.status_code == 201, created.text
    original = (await space.client.get(f"{url}/contenu")).json()["content"]
    assert (await space.client.get(url)).json()["description"] == ""

    saved = await space.client.put(url, json={"content": original, "description": "Au comptoir"})
    assert saved.status_code == 200, saved.text
    assert (await space.client.get(url)).json()["description"] == "Au comptoir"
    drawn = (await space.client.get(f"{url}/contenu")).json()["content"]
    assert "<bpmn:documentation>Au comptoir</bpmn:documentation>" in drawn
    emptied = await space.client.put(url, json={"content": drawn, "description": ""})
    assert emptied.status_code == 200, emptied.text
    assert (await space.client.get(f"{url}/contenu")).json()["content"] == original

    # Bug C9 : un dessin resté sur l'ancienne description (le composant, chargé une fois,
    # rend le XML de l'ouverture) ne la remet pas : celle du fichier est gardée.
    assert (await space.client.put(url, json={"content": drawn})).status_code == 200
    assert (await space.client.get(url)).json()["description"] == ""
    again = await space.client.put(url, json={"content": original, "description": "Au comptoir"})
    assert again.status_code == 200, again.text
    # Le dessin enregistré : l'écran n'envoie pas de description quand le champ n'a pas
    # changé ; le XML rendu par le composant ne la porte pas (ouvert avant la saisie).
    redrawn = original.replace('name="Vente"', 'name="Vente en boutique"')
    assert (await space.client.put(url, json={"content": redrawn})).status_code == 200
    detached = await space.client.post(f"{url}/rattacher", json={"detail_of": None})
    assert detached.status_code == 200, detached.text
    read = (await space.client.get(url)).json()
    assert (read["description"], read["name"]) == ("Au comptoir", "Vente en boutique")


async def test_processus_description_gardee_par_l_enregistrement_suivant_du_dessin(
    space: ApiSpace,
) -> None:
    """Bug C9 : la description appliquée puis enregistrée n'est pas défaite par
    l'enregistrement suivant du dessin, dont le XML porte encore l'ancienne ; une
    description écrite ailleurs pendant que le dessin est ouvert est gardée aussi."""
    url = _url(space, "processus", "/PRC-VENTE-LIVRES")
    created = await space.client.post(
        _url(space, "processus"),
        json={"key": "PRC-VENTE-LIVRES", "name": "Vente", "detail_of": "PRC-VENTE"},
    )
    assert created.status_code == 201, created.text
    blank = (await space.client.get(f"{url}/contenu")).json()["content"]
    first = await space.client.put(url, json={"content": blank, "description": "Ancienne"})
    assert first.status_code == 200, first.text
    # Ce que l'éditeur a chargé à l'ouverture, et rendra tant qu'il n'est pas rechargé.
    opened = (await space.client.get(f"{url}/contenu")).json()["content"]

    applied = await space.client.put(url, json={"content": opened, "description": "Nouvelle"})
    assert applied.status_code == 200, applied.text
    moved = opened.replace('name="Vente"', 'name="Vente déplacée"')
    assert (await space.client.put(url, json={"content": moved})).status_code == 200
    assert (await space.client.get(url)).json()["description"] == "Nouvelle"

    # Écrite ailleurs (agent, autre onglet) : `<`, `&`, accents, 10 000 caractères.
    long = ("Vente <comptoir> & été " * 500)[:10_000].strip()
    elsewhere = await space.client.put(url, json={"content": opened, "description": long})
    assert elsewhere.status_code == 200, elsewhere.text
    assert (await space.client.put(url, json={"content": moved})).status_code == 200
    assert (await space.client.get(url)).json()["description"] == long
    # Le même PUT rejoué : le même fichier.
    stored = (await space.client.get(f"{url}/contenu")).json()["content"]
    assert (await space.client.put(url, json={"content": moved})).status_code == 200
    assert (await space.client.get(f"{url}/contenu")).json()["content"] == stored


async def test_processus_sans_description_reste_sans_description(space: ApiSpace) -> None:
    """Bug C9, cas limite : fichier sans description et corps sans description, rien n'est
    ajouté ; le fichier enregistré est le XML envoyé, à l'octet."""
    url = _url(space, "processus", "/PRC-VENTE-LIVRES")
    created = await space.client.post(
        _url(space, "processus"),
        json={"key": "PRC-VENTE-LIVRES", "name": "Vente", "detail_of": "PRC-VENTE"},
    )
    assert created.status_code == 201, created.text
    blank = (await space.client.get(f"{url}/contenu")).json()["content"]
    renamed = blank.replace('name="Vente"', 'name="Vente au comptoir"')
    assert (await space.client.put(url, json={"content": renamed})).status_code == 200
    assert (await space.client.get(f"{url}/contenu")).json()["content"] == renamed
    assert (await space.client.get(url)).json()["description"] == ""


async def test_decision_saisie_videe_puis_gardee_par_le_dessin(space: ApiSpace) -> None:
    """Critères 1 et 2 (DMN), comme pour un processus."""
    url = _url(space, "decisions", "/DMN-REMISE")
    created = await space.client.post(
        _url(space, "decisions"),
        json={"key": "DMN-REMISE", "name": "Remise", "detail_of": "REG-FIDELITE"},
    )
    assert created.status_code == 201, created.text
    original = (await space.client.get(url)).json()["content"]
    saved = await space.client.put(
        url, json={"content": original, "description": "Remise des lecteurs fidèles"}
    )
    assert saved.status_code == 200, saved.text
    read = (await space.client.get(url)).json()
    assert read["description"] == "Remise des lecteurs fidèles"
    drawn = read["content"]
    emptied = await space.client.put(url, json={"content": drawn, "description": ""})
    assert emptied.status_code == 200, emptied.text
    assert (await space.client.get(url)).json()["content"] == original

    redrawn = drawn.replace(
        '<decision id="Decision_1" name="Remise" />',
        '<decision id="Decision_1" name="Remise accordée" />',
    )
    assert redrawn != drawn
    assert (await space.client.put(url, json={"content": redrawn})).status_code == 200
    detached = await space.client.post(f"{url}/rattacher", json={"detail_of": None})
    assert detached.status_code == 200, detached.text
    read = (await space.client.get(url)).json()
    assert read["description"] == "Remise des lecteurs fidèles"
    assert 'name="Remise accordée"' in read["content"]


async def test_sequence_saisie_dessin_rattachement_puis_videe(space: ApiSpace) -> None:
    """Critères 1 et 2 (séquence) : l'écran retire de l'annexe rendue par le composant
    les clés qu'Ossie garde (dont `description`) ; le serveur les reprend du fichier."""
    url = _url(space, "sequences", "/SEQ-PAIEMENT")
    imported = await space.client.post(
        _url(space, "sequences", "/importer"),
        json={"key": "SEQ-PAIEMENT", "name": "Paiement", "content": MERMAID,
              "detail_of": "INT-PAIEMENT"},
    )  # fmt: skip
    assert imported.status_code == 201, imported.text
    extend = {"version": 1, "items": {}}
    saved = await space.client.put(
        url, json={"mermaid": MERMAID, "extend": extend, "description": "Paiement en caisse"}
    )
    assert saved.status_code == 200, saved.text
    assert (await space.client.get(url)).json()["description"] == "Paiement en caisse"
    opened = (await space.client.get(f"{url}/contenu")).json()["extend"]
    assert opened["description"] == "Paiement en caisse" and opened["nom"] == "Paiement"

    redrawn = MERMAID + "  C-->>L: Ticket\n"
    assert (await space.client.put(url, json={"mermaid": redrawn, "extend": extend})).is_success
    assert (await space.client.post(f"{url}/rattacher", json={})).is_success
    read = (await space.client.get(url)).json()
    assert (read["description"], read["detail_of"]) == ("Paiement en caisse", None)
    assert "description: Paiement en caisse" in read["annex"]

    emptied = await space.client.put(
        url, json={"mermaid": redrawn, "extend": extend, "description": ""}
    )
    assert emptied.status_code == 200, emptied.text
    read = (await space.client.get(url)).json()
    assert read["description"] == "" and "description" not in read["annex"]


async def test_fiche_d_un_objet_montre_les_descriptions(space: ApiSpace) -> None:
    """Critère 5 : pour les documents qui détaillent l'objet, la description en plus de la
    clé (les listes de clés gardent leur forme) ; une séquence qui le cite aussi."""
    await space.client.post(
        _url(space, "processus"),
        json={"key": "PRC-DECRIT", "name": "Décrit", "detail_of": "PRC-VENTE"},
    )
    await space.client.post(
        _url(space, "processus"), json={"key": "PRC-NU", "name": "Nu", "detail_of": "PRC-VENTE"}
    )
    content = (await space.client.get(_url(space, "processus", "/PRC-DECRIT/contenu"))).json()
    await space.client.put(
        _url(space, "processus", "/PRC-DECRIT"),
        json={"content": content["content"], "description": "Vente détaillée"},
    )
    await space.client.post(
        _url(space, "decisions"),
        json={"key": "DMN-REMISE", "name": "Remise", "detail_of": "REG-FIDELITE"},
    )
    decision = (await space.client.get(_url(space, "decisions", "/DMN-REMISE"))).json()
    await space.client.put(
        _url(space, "decisions", "/DMN-REMISE"),
        json={"content": decision["content"], "description": "Dix pour cent"},
    )
    await space.client.post(
        _url(space, "sequences", "/importer"),
        json={"key": "SEQ-PAIEMENT", "name": "Paiement", "content": MERMAID,
              "detail_of": "INT-PAIEMENT"},
    )  # fmt: skip
    caisse = {"cle": "APP-CAISSE", "type": "application", "nom": "Caisse"}
    await space.client.put(
        _url(space, "sequences", "/SEQ-PAIEMENT"),
        json={
            "mermaid": MERMAID,
            "extend": {"version": 1, "diagram": {"references": [caisse]}, "items": {}},
            "description": "Paiement en caisse",
        },
    )

    sale = await _fiche(space, "processus-metier/PRC-VENTE")
    assert sorted(sale["processes"]) == ["PRC-DECRIT", "PRC-NU"]
    assert sale["detail_descriptions"]["processes"] == {"PRC-DECRIT": "Vente détaillée"}
    rule = await _fiche(space, "regle/REG-FIDELITE")
    assert rule["decisions"] == ["DMN-REMISE"]
    assert rule["detail_descriptions"]["decisions"] == {"DMN-REMISE": "Dix pour cent"}
    payment = await _fiche(space, "interaction/INT-PAIEMENT")
    assert payment["sequences"] == ["SEQ-PAIEMENT"]
    assert payment["detail_descriptions"]["sequences"] == {"SEQ-PAIEMENT": "Paiement en caisse"}
    till = await _fiche(space, "application/APP-CAISSE")
    assert till["sequences_citing"] == [
        {"key": "SEQ-PAIEMENT", "name": "Paiement", "description": "Paiement en caisse"}
    ]
    assert till["detail_descriptions"] == {"processes": {}, "decisions": {}, "sequences": {}}
