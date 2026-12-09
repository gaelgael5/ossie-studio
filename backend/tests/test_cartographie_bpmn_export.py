"""Export d'un processus BPMN (epic fcb186f5, ticket 9a7e6794) : flowchart Mermaid et
diagramme d'activité PlantUML ; toutes les tâches et passerelles, dans l'ordre du flux ; ce
qui ne se traduit pas, compté."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.bpmn_graph import read_graph
from ossie_studio.cartographie.export_bpmn_mermaid import process_to_mermaid
from ossie_studio.cartographie.export_bpmn_plantuml import back_edges, process_to_plantuml
from ossie_studio.cartographie.export_mermaid import ExportError
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" id="D1">\n'
)


def _bpmn(body: str, extra: str = "") -> str:
    return f'{_HEAD}<process id="P1" name="Commande">\n{body}\n</process>\n{extra}</definitions>\n'


# Passerelle exclusive et couloirs (critère du ticket).
EXCLUSIVE = _bpmn(
    """
  <laneSet><lane id="L1" name="Vente"><flowNodeRef>S</flowNodeRef><flowNodeRef>T1</flowNodeRef>
    <flowNodeRef>G1</flowNodeRef><flowNodeRef>G2</flowNodeRef><flowNodeRef>E</flowNodeRef></lane>
  <lane id="L2" name="Stock"><flowNodeRef>T2</flowNodeRef><flowNodeRef>T3</flowNodeRef></lane>
  </laneSet>
  <startEvent id="S" name="Commande reçue"/>
  <userTask id="T1" name="Vérifier la commande"/>
  <exclusiveGateway id="G1" name="En stock ?"/>
  <serviceTask id="T2" name="Réserver"/>
  <task id="T3" name="Commander au fournisseur"/>
  <exclusiveGateway id="G2"/>
  <endEvent id="E" name="Fin"/>
  <sequenceFlow id="F1" sourceRef="S" targetRef="T1"/>
  <sequenceFlow id="F2" sourceRef="T1" targetRef="G1"/>
  <sequenceFlow id="F3" sourceRef="G1" targetRef="T2" name="oui"/>
  <sequenceFlow id="F4" sourceRef="G1" targetRef="T3">
    <conditionExpression>stock = 0</conditionExpression></sequenceFlow>
  <sequenceFlow id="F5" sourceRef="T2" targetRef="G2"/>
  <sequenceFlow id="F6" sourceRef="T3" targetRef="G2"/>
  <sequenceFlow id="F7" sourceRef="G2" targetRef="E"/>
"""
)


def test_mermaid_flowchart_formes_couloirs_et_conditions() -> None:
    out = process_to_mermaid(EXCLUSIVE, "11")
    lines = out.text.splitlines()
    assert lines[0] == "flowchart LR"
    assert '  subgraph lane_0_0["Vente"]' in lines
    assert '    n_S(("Commande reçue"))' in lines
    assert '    n_T1("Vérifier la commande")' in lines
    assert '    n_G1{"En stock ?"}' in lines
    assert '    n_G2{"\u00d7"}' in lines
    assert '    n_E((("Fin")))' in lines
    assert '  n_G1 -->|"oui"| n_T2' in lines
    assert '  n_G1 -->|"stock = 0"| n_T3' in lines
    assert (out.tasks, out.flows, out.losses) == (5, 7, {})
    assert process_to_mermaid(EXCLUSIVE, "10").text == out.text
    with pytest.raises(ExportError):
        process_to_mermaid(EXCLUSIVE, "9")


def test_plantuml_passerelle_exclusive_et_couloirs_dans_l_ordre() -> None:
    out = process_to_plantuml(EXCLUSIVE, "Commande", "1.2023+")
    assert out.text.splitlines() == [
        "@startuml",
        "title Commande",
        "|Vente|",
        "start",
        ":Vérifier la commande;",
        "if (En stock ?) then (oui)",
        "|Stock|",
        "  :Réserver;",
        "else (stock = 0)",
        "  :Commander au fournisseur;",
        "endif",
        "|Vente|",
        "stop",
        "@enduml",
    ]
    assert out.losses == {}


PARALLEL_AND_LOOP = _bpmn(
    """
  <startEvent id="S"/>
  <task id="A" name="Saisir"/>
  <exclusiveGateway id="OK" name="Valide ?"/>
  <task id="FIX" name="Corriger"/>
  <parallelGateway id="PS"/>
  <task id="B" name="Facturer"/>
  <task id="C" name="Livrer"/>
  <parallelGateway id="PJ"/>
  <endEvent id="E"/>
  <boundaryEvent id="TIMER" attachedToRef="C" name="Délai"/>
  <sequenceFlow id="1" sourceRef="S" targetRef="A"/>
  <sequenceFlow id="2" sourceRef="A" targetRef="OK"/>
  <sequenceFlow id="3" sourceRef="OK" targetRef="PS" name="oui"/>
  <sequenceFlow id="4" sourceRef="OK" targetRef="FIX" name="non"/>
  <sequenceFlow id="5" sourceRef="FIX" targetRef="A"/>
  <sequenceFlow id="6" sourceRef="PS" targetRef="B"/>
  <sequenceFlow id="7" sourceRef="PS" targetRef="C"/>
  <sequenceFlow id="8" sourceRef="B" targetRef="PJ"/>
  <sequenceFlow id="9" sourceRef="C" targetRef="PJ"/>
  <sequenceFlow id="10" sourceRef="PJ" targetRef="E"/>
""",
    '<collaboration id="C1"><messageFlow id="M1" sourceRef="B" targetRef="C"/></collaboration>\n',
)


def test_plantuml_boucle_en_repeat_et_parallele_en_fork() -> None:
    out = process_to_plantuml(PARALLEL_AND_LOOP, "", "1.2023+")
    assert out.text.splitlines() == [
        "@startuml",
        "start",
        "repeat",
        ":Saisir;",
        "backward :Corriger;",
        "repeat while (Valide ?) is (non) not (oui)",
        "fork",
        "  :Facturer;",
        "fork again",
        "  :Livrer;",
        "end fork",
        "stop",
        "@enduml",
    ]
    assert out.losses == {"boundary": 1, "messages": 1}
    assert back_edges(read_graph(PARALLEL_AND_LOOP)) == {("FIX", "A")}


def test_mermaid_evenement_de_bord_et_message_comptes() -> None:
    out = process_to_mermaid(PARALLEL_AND_LOOP, "11")
    assert "  n_C -.- n_TIMER" in out.text
    assert "  n_B -.-> n_C" in out.text
    assert out.losses == {"boundary": 1, "messages": 1}


# Ticket b0dd2c32 : identifiants BPMN qui ne diffèrent que par `.`, `-`, `_` ou un accent.
NEIGHBOURS = _bpmn(
    """
  <laneSet><lane id="L1" name="Couloir"><flowNodeRef>T.1</flowNodeRef></lane></laneSet>
  <task id="T.1" name="Saisir"/>
  <task id="T_1" name="Autre"/>
  <task id="T-1" name="Encore"/>
  <task id="Tâche" name="Accent"/>
  <task id="Täche" name="Tréma"/>
  <boundaryEvent id="B.1" attachedToRef="T-1" name="Bord"/>
  <boundaryEvent id="B_1" attachedToRef="T_1" name="Bord bis"/>
  <sequenceFlow id="F1" sourceRef="T.1" targetRef="T_1"/>
  <sequenceFlow id="F2" sourceRef="T_1" targetRef="T-1"/>
  <sequenceFlow id="F3" sourceRef="Tâche" targetRef="Täche"/>
""",
    '<collaboration id="C1"><messageFlow id="M1" sourceRef="T-1" targetRef="T.1"/>'
    "</collaboration>\n",
)


def test_mermaid_identifiants_voisins_restent_des_noeuds_distincts() -> None:
    lines = process_to_mermaid(NEIGHBOURS, "11").text.splitlines()
    # Le premier venu garde l'identifiant nu, les suivants prennent un rang.
    assert '    n_T_1("Saisir")' in lines
    assert '  n_T_1_2("Autre")' in lines
    assert '  n_T_1_3("Encore")' in lines
    assert '  n_T_che("Accent")' in lines and '  n_T_che_2("Tréma")' in lines
    assert "  n_T_1 --> n_T_1_2" in lines and "  n_T_1_2 --> n_T_1_3" in lines
    assert "  n_T_che --> n_T_che_2" in lines
    # Bords et messages désignent les nœuds de leurs déclarations.
    assert "  n_T_1_3 -.- n_B_1" in lines and "  n_T_1_2 -.- n_B_1_2" in lines
    assert "  n_T_1_3 -.-> n_T_1" in lines


WHILE = _bpmn(
    """
  <startEvent id="S"/>
  <exclusiveGateway id="W" name="Reste-t-il des lignes ?"/>
  <task id="L" name="Traiter une ligne"/>
  <endEvent id="E"/>
  <sequenceFlow id="1" sourceRef="S" targetRef="W"/>
  <sequenceFlow id="2" sourceRef="W" targetRef="L" name="oui"/>
  <sequenceFlow id="3" sourceRef="L" targetRef="W"/>
  <sequenceFlow id="4" sourceRef="W" targetRef="E" name="non"/>
"""
)


def test_plantuml_passerelle_qui_decide_en_tete_while() -> None:
    lines = process_to_plantuml(WHILE, "", "1.2023+").text.splitlines()
    assert lines[1:-1] == [
        "start",
        "while (Reste-t-il des lignes ?) is (oui)",
        "  :Traiter une ligne;",
        "endwhile (non)",
        "stop",
    ]


def test_plantuml_saut_non_structure_renvoi_et_compte() -> None:
    jump = _bpmn(
        """
  <startEvent id="S"/><task id="A" name="A"/><exclusiveGateway id="G"/>
  <task id="B" name="B"/><task id="C" name="C"/><endEvent id="E"/>
  <sequenceFlow id="1" sourceRef="S" targetRef="A"/>
  <sequenceFlow id="2" sourceRef="A" targetRef="G"/>
  <sequenceFlow id="3" sourceRef="G" targetRef="B"/>
  <sequenceFlow id="4" sourceRef="G" targetRef="C"/>
  <sequenceFlow id="5" sourceRef="B" targetRef="E"/>
  <sequenceFlow id="6" sourceRef="C" targetRef="B"/>
"""
    )
    out = process_to_plantuml(jump, "", "1.2023+")
    # B est atteint par les deux branches : le bloc se referme sur B.
    assert "endif\n:B;\nstop" in out.text
    assert out.text.count(":B;") == 1


def test_bpmn_illisible_refuse() -> None:
    from ossie_studio.cartographie.errors import CartographieError

    with pytest.raises(CartographieError) as refused:
        process_to_mermaid("<pas/>", "11")
    assert refused.value.code == "process_not_bpmn"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    built = await make_api_space(client, app, tmp_path)
    forge_edit(built, {"cartographie/processus/prc-a.bpmn": EXCLUSIVE})
    return built


async def test_route_d_export(space: ApiSpace) -> None:
    base = f"{space.base}/cartographie/processus"
    puml = await space.client.get(f"{base}/PRC-A/export", params={"format": "plantuml"})
    assert puml.status_code == 200, puml.text
    assert (puml.json()["filename"], puml.json()["nodes"]) == ("prc-a.puml", 5)
    assert puml.json()["text"].startswith("@startuml\ntitle Commande\n")
    mmd = await space.client.get(f"{base}/PRC-A/export")
    assert mmd.json()["filename"] == "prc-a.mmd"
    refused = await space.client.get(f"{base}/PRC-A/export", params={"format": "svg"})
    assert (refused.status_code, refused.json()["error"]) == (422, "export_format_unknown")
    missing = await space.client.get(f"{base}/PRC-ZZ/export")
    assert missing.status_code == 404
    formats = (await space.client.get(f"{base}/export/formats")).json()["formats"]
    assert formats["svg"]["client"] is True
    assert formats["plantuml"]["genres"] == ["activity"]
