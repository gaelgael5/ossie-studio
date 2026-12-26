"""`patch_document` par XPath sur une décision DMN : `dc:` et `di:` désignent le dessin DMN
(ticket A8-bis).

Dans une décision, `dc:Bounds` et `di:waypoint` sont ceux du dessin DMN, pour les chemins
comme pour les fragments ; un processus BPMN et une icône gardent leurs préfixes."""

from __future__ import annotations

import pytest
from lxml import etree

from ossie_studio.mcp_surface.doc_paths import Operation, PathError, apply_xml

DMN_DC = "http://www.omg.org/spec/DMN/20180521/DC/"
DMN_DI = "http://www.omg.org/spec/DMN/20180521/DI/"
BPMN_DC = "http://www.omg.org/spec/DD/20100524/DC"
BPMN_DI = "http://www.omg.org/spec/DD/20100524/DI"


def _decision(
    model: str = "https://www.omg.org/spec/DMN/20230324/MODEL/",
    drawing: str = "https://www.omg.org/spec/DMN/20230324/DMNDI/",
    dc: str = "dc",
    di: str = "di",
) -> str:
    """Une décision de la librairie, avec une forme et un lien dessinés."""
    return (
        f'<definitions xmlns="{model}" xmlns:dmndi="{drawing}"'
        f' xmlns:{dc}="{DMN_DC}" xmlns:{di}="{DMN_DI}"'
        ' id="Definitions_1" name="Remise" namespace="https://example.org/librairie/dmn">'
        '<decision id="Decision_1" name="Remise"><literalExpression id="E_1"><text>0</text>'
        "</literalExpression></decision>"
        '<dmndi:DMNDI><dmndi:DMNDiagram id="D_1">'
        '<dmndi:DMNShape id="S_1" dmnElementRef="Decision_1">'
        f'<{dc}:Bounds x="100" y="100" width="180" height="80"/></dmndi:DMNShape>'
        '<dmndi:DMNEdge id="G_1" dmnElementRef="E_1">'
        f'<{di}:waypoint x="190" y="180"/></dmndi:DMNEdge>'
        "</dmndi:DMNDiagram></dmndi:DMNDI></definitions>"
    )


SHAPE = (
    '<dmndi:DMNShape id="S_2" dmnElementRef="Decision_1">'
    '<dc:Bounds x="1" y="2" width="3" height="4"/></dmndi:DMNShape>'
)
BOUNDS_X = "//dmndi:DMNShape[@id='S_1']/dc:Bounds/@x"
WAYPOINT_X = "//dmndi:DMNEdge[@id='G_1']/di:waypoint/@x"


def _tree(text: str) -> etree._Element:
    return etree.fromstring(text.encode("utf-8"))


def _x(text: str, local: str, namespace: str) -> str | None:
    found = _tree(text).find(f".//{{{namespace}}}{local}")
    assert found is not None, f"{local} absent de l'espace de noms {namespace}"
    return found.get("x")


def test_les_chemins_du_dessin_ecrivent_dans_une_decision() -> None:
    document = _decision()
    assert _x(apply_xml(document, [Operation("set", BOUNDS_X, "5")]), "Bounds", DMN_DC) == "5"
    assert _x(apply_xml(document, [Operation("set", WAYPOINT_X, "5")]), "waypoint", DMN_DI) == "5"


def test_un_fragment_du_dessin_prend_l_espace_de_noms_de_la_decision() -> None:
    written = apply_xml(_decision(), [Operation("add", "//dmndi:DMNDiagram", SHAPE)])
    assert "ns0" not in written
    shape = _tree(written).find(".//*[@id='S_2']")
    assert shape is not None
    assert [child.tag for child in shape] == [f"{{{DMN_DC}}}Bounds"]
    assert '<dc:Bounds x="1"' in written  # le préfixe que le document déclare déjà


@pytest.mark.parametrize(
    ("model", "drawing"),
    [
        ("http://www.omg.org/spec/DMN/20180521/MODEL/", "http://www.omg.org/spec/DMN/20180521/DMNDI/"),
        ("https://www.omg.org/spec/DMN/20191111/MODEL/", "https://www.omg.org/spec/DMN/20191111/DMNDI/"),
        ("https://www.omg.org/spec/DMN/20211108/MODEL/", "https://www.omg.org/spec/DMN/20191111/DMNDI/"),
        ("https://www.omg.org/spec/DMN/20240513/MODEL/", "https://www.omg.org/spec/DMN/20230324/DMNDI/"),
    ],
    ids=["1.2", "1.3", "1.4", "1.6"],
)  # fmt: skip
def test_toutes_les_versions_de_dmn(model: str, drawing: str) -> None:
    document = _decision(model, drawing)
    assert _x(apply_xml(document, [Operation("set", BOUNDS_X, "5")]), "Bounds", DMN_DC) == "5"
    assert _x(apply_xml(document, [Operation("set", WAYPOINT_X, "7")]), "waypoint", DMN_DI) == "7"


def test_un_dessin_ecrit_sous_d_autres_prefixes() -> None:
    """`dc:` et `di:` suivent l'espace de noms déclaré, quel que soit son préfixe ; le préfixe
    du document reste disponible."""
    document = _decision(dc="dmndc", di="dmndiag")
    assert _x(apply_xml(document, [Operation("set", BOUNDS_X, "5")]), "Bounds", DMN_DC) == "5"
    assert _x(apply_xml(document, [Operation("set", WAYPOINT_X, "6")]), "waypoint", DMN_DI) == "6"
    own = "//dmndi:DMNShape[@id='S_1']/dmndc:Bounds/@y"
    assert 'y="9"' in apply_xml(document, [Operation("set", own, "9")])
    written = apply_xml(document, [Operation("add", "//dmndi:DMNDiagram", SHAPE)])
    assert '<dmndc:Bounds x="1"' in written and "ns0" not in written


def test_une_decision_sans_dessin() -> None:
    """Ni `dc` ni `di` déclarés : le modèle s'écrit, une forme ajoutée prend le dessin DMN."""
    document = (
        '<definitions xmlns="https://www.omg.org/spec/DMN/20230324/MODEL/" id="D" name="R"'
        ' namespace="https://example.org/librairie/dmn"><decision id="Decision_1" name="R"/>'
        "</definitions>"
    )
    assert 'name="Remise"' in apply_xml(
        document, [Operation("set", "//dmn:decision/@name", "Remise")]
    )
    with pytest.raises(PathError) as refused:
        apply_xml(document, [Operation("set", "//dc:Bounds/@x", "5")])
    assert refused.value.code == "write_path_not_single"
    added = apply_xml(document, [Operation("add", "/dmn:definitions", '<dc:Bounds x="1"/>')])
    bounds = _tree(added).find(f"{{{DMN_DC}}}Bounds")
    assert bounds is not None and bounds.get("x") == "1"


PROCESS = (
    '<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL"'
    f' xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="{BPMN_DC}"'
    f' xmlns:di="{BPMN_DI}" id="Definitions_1"><process id="P_1" name="Commande">'
    '<task id="T_1" name="Emballer"/></process><bpmndi:BPMNDiagram id="BD_1">'
    '<bpmndi:BPMNPlane id="BP_1" bpmnElement="P_1">'
    '<bpmndi:BPMNShape id="T_1_di" bpmnElement="T_1"><dc:Bounds x="10" y="20" width="100"'
    ' height="80"/></bpmndi:BPMNShape><bpmndi:BPMNEdge id="F_1_di" bpmnElement="F_1">'
    '<di:waypoint x="110" y="60"/></bpmndi:BPMNEdge></bpmndi:BPMNPlane></bpmndi:BPMNDiagram>'
    "</definitions>"
)


def test_un_processus_garde_ses_prefixes() -> None:
    """Un processus qui écrit le modèle sans préfixe : `bpmn:`, `bpmndi:`, `dc:` et `di:`
    désignent les mêmes espaces de noms qu'avant."""
    shape = "//bpmndi:BPMNShape[@bpmnElement='T_1']/dc:Bounds/@x"
    assert _x(apply_xml(PROCESS, [Operation("set", shape, "5")]), "Bounds", BPMN_DC) == "5"
    edge = "//bpmndi:BPMNEdge[@id='F_1_di']/di:waypoint/@x"
    assert _x(apply_xml(PROCESS, [Operation("set", edge, "6")]), "waypoint", BPMN_DI) == "6"
    assert 'name="Contrôler"' in apply_xml(
        PROCESS, [Operation("set", "//bpmn:task[@id='T_1']/@name", "Contrôler")]
    )
    fragment = '<bpmndi:BPMNShape id="T_2_di"><dc:Bounds x="1"/></bpmndi:BPMNShape>'
    added = apply_xml(PROCESS, [Operation("add", "//bpmndi:BPMNPlane", fragment)])
    assert _tree(added).find(f".//*[@id='T_2_di']/{{{BPMN_DC}}}Bounds") is not None


def test_une_icone_garde_svg() -> None:
    icon = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M1 1"/></svg>'
    assert 'd="M0 0"' in apply_xml(icon, [Operation("set", "/svg:svg/svg:path/@d", "M0 0")])
