"""`patch_document` par XPath : un chemin ne peut pas occuper le serveur (ticket 87a9b736).

Trois protections, tenues ensemble : la longueur du chemin, les fonctions d'extension
(un préfixe déclaré par le document n'en active aucune), et le coût estimé des XPath de
tout l'appel (`xpath_cost`). Chaque test qui joue un chemin coûteux le fait dans un fil
abandonné après une seconde : si la protection manque, le test échoue sans retenir la suite."""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from lxml import etree

from ossie_studio.cartographie.process import new_process_xml, with_detail
from ossie_studio.mcp_surface import doc_paths, document_writes, xpath_cost
from ossie_studio.mcp_surface.doc_paths import Operation, PathError, apply_json, apply_xml
from ossie_studio.mcp_surface.document_writes import PatchDocumentArgs
from ossie_studio.mcp_surface.write_guide import standards
from tests import test_mcp_document_writes as writes
from tests.space_fixture import ApiSpace
from tests.test_contrats_api import _SLOW, _longest_pause, _slowed
from tests.test_mcp_document_writes import PRC, PRC_ID, _draft, _patch, _read, _write

space = writes.space  # la même base de documents que les autres tests de `patch_document`

FIXTURES = Path(__file__).parent / "fixtures" / "bpmn"
RETURNS = (FIXTURES / "bpmn-io-retours.bpmn").read_text(encoding="utf-8")  # 65 éléments
EXSLT = {
    "re": "http://exslt.org/regular-expressions",
    "str": "http://exslt.org/strings",
    "math": "http://exslt.org/math",
    "set": "http://exslt.org/sets",
    "date": "http://exslt.org/dates-and-times",
}
DMN = (
    '<definitions xmlns="https://www.omg.org/spec/DMN/20230324/MODEL/" '
    'xmlns:dc="http://www.omg.org/spec/DMN/20180521/DC/" id="DMN-REMISE" name="Remise">'
    '<decision id="Decision_1" name="Remise"><decisionTable id="Table_1">'
    '<output id="Out_1" name="remise"/></decisionTable></decision>'
    '<dmndi:DMNDI xmlns:dmndi="https://www.omg.org/spec/DMN/20230324/DMNDI/">'
    '<dmndi:DMNDiagram id="Diagram_1"><dmndi:DMNShape id="Shape_1" dmnElementRef="Decision_1">'
    '<dc:Bounds x="10" y="20" width="180" height="80"/></dmndi:DMNShape></dmndi:DMNDiagram>'
    "</dmndi:DMNDI></definitions>"
)
SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<rect x="3" y="9" width="18" height="11"/><path d="M7 9V5h10v4"/></svg>'
)


def _declaring(text: str, prefixes: dict[str, str]) -> str:
    """Le processus, dont la racine déclare en plus ces préfixes."""
    declared = " ".join(f'xmlns:{prefix}="{uri}"' for prefix, uri in prefixes.items())
    assert "<bpmn:definitions " in text
    return text.replace("<bpmn:definitions ", f"<bpmn:definitions {declared} ", 1)


def _within[T](seconds: float, compute: Callable[[], T]) -> T:
    """Le résultat de `compute`, joué dans un fil ; échec s'il n'est pas rendu en `seconds`
    (le fil est abandonné : un calcul sans protection ne retient pas la suite de tests)."""
    box: list[tuple[bool, Any]] = []

    def run() -> None:
        try:
            box.append((True, compute()))
        except Exception as exc:
            box.append((False, exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    assert not thread.is_alive(), f"toujours en calcul après {seconds:g} s"
    done, value = box[0]
    if not done:
        raise value
    return value  # type: ignore[no-any-return]


# Deux limites de temps. Un refus rendu sans rien évaluer (les entrées du ticket) tient en
# quelques millièmes de seconde : une seconde. Un appel dont une partie est évaluée est borné
# par le budget, de l'ordre d'une seconde de calcul sur une machine au repos, donc davantage
# quand la suite de tests occupe tous les cœurs : cinq secondes.
IMMEDIATE = 1.0
BOUNDED = 5.0


def _refusal(text: str, *operations: Operation, within: float = IMMEDIATE) -> PathError:
    """Le refus de ces opérations, rendu en moins de `within` secondes."""
    with pytest.raises(PathError) as refused:
        _within(within, lambda: apply_xml(text, list(operations)))
    return refused.value


def _nested(depth: int, start: str = "//*") -> str:
    """Le XPath de la variante du ticket : `depth` prédicats qui relisent tout le document."""
    inner = "count(//*) > 0"
    for _ in range(depth - 1):
        inner = f"count(//*[{inner}]) > 0"
    return f"{start}[{inner}]"


def _backtracking(size: int, start: str = "//*") -> str:
    """Le XPath du scénario : une expression régulière EXSLT à retour arrière."""
    return f"{start}[re:test('{'a' * size}!', '^(a+)+$')]/@id"


# --- Critère 1 : aucune fonction d'extension ----------------------------------------------


def test_expression_reguliere_du_document_refusee_sans_calcul() -> None:
    """Le chemin du scénario, sur un document qui déclare le préfixe `re` : refus
    `write_xpath_invalid` tout de suite (22 caractères : 8 s de calcul sans protection)."""
    refused = _refusal(_declaring(RETURNS, EXSLT), Operation("set", _backtracking(22), "x"))
    assert (refused.code, refused.index) == ("write_xpath_invalid", 0)
    assert "re:test" in refused.message


@pytest.mark.parametrize(
    "call",
    [
        "re:match('a', 'a')",
        "re:replace('a', 'a', 'g', 'b')",
        "str:padding(5, 'a')",
        "str:concat(//*)",
        "math:power(2, 10)",
        "set:distinct(//*)",
        "date:year()",
        "re : test('a', 'a')",
    ],
)
def test_aucun_prefixe_du_document_n_active_une_fonction(call: str) -> None:
    """Les autres familles de fonctions que lxml fournit pour un préfixe déclaré : même refus."""
    document = _declaring(RETURNS, EXSLT)
    for path in (f"//bpmn:process[{call}]/@name", f"//bpmn:process[@name = {call}]/@name"):
        assert _refusal(document, Operation("set", path, "x")).code == "write_xpath_invalid"


@pytest.mark.parametrize(
    "document",
    [
        RETURNS.replace(
            'xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"',
            'xmlns:dc="http://exslt.org/strings"',
        ),
        DMN.replace(
            'xmlns:dc="http://www.omg.org/spec/DMN/20180521/DC/"',
            'xmlns:dc="http://exslt.org/strings"',
        ).replace("dc:Bounds", "Bounds"),
    ],
    ids=["processus", "decision"],
)
def test_le_prefixe_dc_lie_a_une_extension_n_active_aucune_fonction(document: str) -> None:
    """Ticket A8-bis : `dc:` reste un préfixe fixe, dans un processus comme dans une décision ;
    lié par le document à des fonctions d'extension, il n'en active aucune."""
    assert 'xmlns:dc="http://exslt.org/strings"' in document
    for path in ("//*[dc:padding(5, 'a')]/@id", "//*[@id = dc:concat(//*)]/@id"):
        assert _refusal(document, Operation("set", path, "x")).code == "write_xpath_invalid"


def test_fonction_inconnue_ou_prefixe_inconnu_refuses_comme_avant() -> None:
    for path in ("//bpmn:task[foo()]", "//bpmn:task[zz:f()]", "//zz:task", "$x", "//bpmn:["):
        assert _refusal(RETURNS, Operation("set", path, "x")).code == "write_xpath_invalid"


# --- Critère 2 : longueur du chemin -------------------------------------------------------


def test_chemin_trop_long_refuse_avant_toute_evaluation() -> None:
    """Un chemin plus long que la borne est refusé sans être évalué : celui-ci, évalué,
    occuperait le serveur des heures."""
    path = _nested(6) + "[" + " or ".join(["@id"] * 400) + "]/@id"
    refused = _refusal(RETURNS, Operation("set", path, "x"))
    assert refused.code == "write_xpath_invalid" and "long" in refused.message


def test_borne_de_longueur_exacte() -> None:
    limit = doc_paths.MAX_PATH_LENGTH
    base = "//bpmn:process[@id='Process_retours' or @id='"
    exact = base + "x" * (limit - len(base) - len("']/@name")) + "']/@name"
    assert len(exact) == limit
    assert 'name="Retours"' in apply_xml(RETURNS, [Operation("set", exact, "Retours")])
    refused = _refusal(RETURNS, Operation("set", exact.replace("'x", "'xx", 1), "Retours"))
    assert refused.code == "write_xpath_invalid" and str(limit) in refused.message


def test_chemin_vide_refuse_comme_avant() -> None:
    for path in ("", "   "):
        assert _refusal(RETURNS, Operation("set", path, "x")).code == "write_xpath_invalid"
    with pytest.raises(PathError) as refused:
        apply_json({"a": 1}, [Operation("set", "", 2)])
    assert refused.value.code == "write_jsonpath_invalid"


# --- Critère 3 : coût d'un XPath sans fonction d'extension --------------------------------


@pytest.mark.parametrize("depth", [3, 4, 6])
def test_predicats_imbriques_refuses_sans_calcul(depth: int) -> None:
    """La variante du ticket (profondeur 4 : 22 s de calcul sans protection, sur 65
    éléments) : refus nommé, avant l'évaluation."""
    refused = _refusal(RETURNS, Operation("set", _nested(depth) + "/@id", "x"))
    assert (refused.code, refused.index) == ("write_xpath_too_costly", 0)


def _wide(count: int) -> str:
    return "<r>" + "".join(f'<a id="i{i}">t</a>' for i in range(count)) + "</r>"


def _deep(count: int, depth: int = 200) -> str:
    return "<r>" + ("<a>" * depth + "t" + "</a>" * depth) * (count // depth) + "</r>"


@pytest.mark.parametrize(
    ("document", "path"),
    [
        (_wide(4000), "//*/following::*"),
        (_wide(4000), "//*/preceding::*"),
        (_wide(4000), "//*/following-sibling::*"),
        (_wide(4000), "/r/a/preceding-sibling::a[1]"),
        (_wide(4000), "//a[count(../*) > 0][count(../*) > 0]"),
        (_wide(4000), "//a[@id = //a/@id]"),
        (_wide(4000), "//a[//a = //a]"),
        (_wide(4000), "//a[count(//a | //a) > 0]"),
        (_wide(4000), "//a[string-length(/r) > 0]"),
        (_deep(12000), "//a//a"),
        (_deep(12000), "//a/ancestor::a"),
        (_deep(30000), "//a/.."),
        (_deep(12000), "//a[.//a[.//a]]"),
    ],
)
def test_formes_couteuses_sans_imbrication_refusees(document: str, path: str) -> None:
    """Formes mesurées à plusieurs secondes sur un document de quelques milliers d'éléments :
    un axe large suivi depuis beaucoup de nœuds, une jointure, une comparaison d'ensembles."""
    refused = _refusal(document, Operation("remove", path), within=BOUNDED)
    assert refused.code == "write_xpath_too_costly"


# --- Critère 4 : la borne vaut pour l'appel entier ----------------------------------------


def test_la_borne_de_cout_vaut_pour_tout_l_appel() -> None:
    """Un chemin admis seul n'est pas admis deux cents fois dans le même appel : le coût
    se cumule d'une opération à l'autre, et le refus nomme l'opération qui dépasse."""
    path = _nested(3, "//bpmn:process") + "/@name"
    assert 'name="x"' in _within(1.0, lambda: apply_xml(RETURNS, [Operation("set", path, "x")]))
    operations = [Operation("set", path, f"x{i}") for i in range(200)]
    refused = _refusal(RETURNS, *operations, within=BOUNDED)
    assert refused.code == "write_xpath_too_costly"
    assert 0 < refused.index < 199 and "appel" in refused.message


def test_deux_cents_operations_ordinaires_passent() -> None:
    operations = [
        Operation("set", f"//bpmn:task[@id='{task}']/@name", f"Étape {i}")
        for i in range(66)
        for task in ("Enregistrer", "Rembourser", "Controler")
    ]
    assert len(operations) == 198
    assert 'name="Étape 65"' in apply_xml(RETURNS, operations)


# --- Critère 5 : les chemins légitimes passent toujours -----------------------------------

ACME = _declaring(RETURNS, {"acme": "https://example.org/acme/bpmn"}).replace(
    '<bpmn:task id="Rembourser" name="Rembourser" />',
    '<bpmn:task id="Rembourser" name="Rembourser"><bpmn:extensionElements>'
    '<acme:note ref="N-1">à relire</acme:note></bpmn:extensionElements></bpmn:task>',
)
LEGITIMATE: list[tuple[str, str, str, Any, str]] = [
    (RETURNS, "set", "//bpmn:process/@name", "Retours", 'name="Retours"'),
    (RETURNS, "set", "//bpmn:task[@id='Controler']/@name", "Vérifier", 'name="Vérifier"'),
    (RETURNS, "set", "//bpmn:process//bpmn:task[@id='Controler']/@name", "V2", 'name="V2"'),
    (RETURNS, "set", "/bpmn:definitions/bpmn:process/bpmn:task[1]/@name", "V3", 'name="V3"'),
    (RETURNS, "set", "(//bpmn:task)[last()]/@name", "V4", 'name="V4"'),
    (RETURNS, "set", "//bpmn:task[contains(@name, 'article')]/@name", "V5", 'name="V5"'),
    (RETURNS, "set", "//bpmn:task[normalize-space(@name) = 'Rembourser']/@name", "V6", "V6"),
    (RETURNS, "set", "//bpmn:lane[bpmn:flowNodeRef = 'Controler']/@name", "Dépôt", "Dépôt"),
    (RETURNS, "set", "//bpmn:lane[@name='Entrepôt']/bpmn:flowNodeRef/text()", "End", ">End<"),
    (RETURNS, "set", "//bpmn:flowNodeRef[. = 'Controler']/../@name", "V7", 'name="V7"'),
    (RETURNS, "set", "//bpmn:task[@id='Controler']/following-sibling::*[1]/@id", "Fin", "Fin"),
    (RETURNS, "set", "//*[@id='Controler' and not(@x)]/@name", "V8", 'name="V8"'),
    (RETURNS, "set", "//bpmn:task[@id=//bpmn:lane[@name='Entrepôt']/*]/@name", "V9", "V9"),
    (RETURNS, "set", "//bpmn:participant[@processRef=//bpmn:process/@id]/@name", "SAV", "SAV"),
    (RETURNS, "set", "//bpmndi:BPMNShape[@bpmnElement='Controler']/dc:Bounds/@x", "7", 'x="7"'),
    (RETURNS, "remove", "(//di:waypoint)[1]", None, "di:waypoint"),
    (RETURNS, "add", "//bpmn:process", '<bpmn:task id="Emballer"/>', 'id="Emballer"'),
    (RETURNS, "add", "//bpmn:task[@id='Controler']/@completionQuantity", "1", "Quantity"),
    (ACME, "set", "//acme:note/@ref", "N-2", 'ref="N-2"'),
    (ACME, "set", "//bpmn:task[.//acme:note[@ref='N-1']]/@name", "V10", 'name="V10"'),
    (ACME, "add", "//bpmn:extensionElements", '<acme:note ref="N-3"/>', 'ref="N-3"'),
    (DMN, "set", "//dmn:decision/@name", "Remise client", 'name="Remise client"'),
    (DMN, "set", "//dmndi:DMNShape[@dmnElementRef='Decision_1']/dc:Bounds/@x", "5", 'x="5"'),
    (DMN, "set", "/dmn:definitions/dmndi:DMNDI/dmndi:DMNDiagram/@id", "D1", 'id="D1"'),
    (SVG, "set", "/svg:svg/svg:path/@d", "M0 0", 'd="M0 0"'),
    (SVG, "add", "/svg:svg", '<svg:circle r="2"/>', "circle"),
]


@pytest.mark.parametrize(("document", "op", "path", "value", "expected"), LEGITIMATE)
def test_chemins_legitimes_passent(
    document: str, op: doc_paths.Op, path: str, value: Any, expected: str
) -> None:
    assert expected in apply_xml(document, [Operation(op, path, value)])


def _large_process(tasks: int) -> str:
    """Un processus de la taille d'un grand diagramme : `tasks` tâches à la suite, chacune
    avec son flux et sa forme dessinée."""
    flow = "".join(
        f'<bpmn:task id="T{i}" name="Étape {i}"><bpmn:incoming>F{i}</bpmn:incoming>'
        f"<bpmn:outgoing>F{i + 1}</bpmn:outgoing></bpmn:task>\n"
        f'<bpmn:sequenceFlow id="F{i}" sourceRef="T{i - 1}" targetRef="T{i}"/>\n'
        for i in range(tasks)
    )
    shapes = "".join(
        f'<bpmndi:BPMNShape id="T{i}_di" bpmnElement="T{i}"><dc:Bounds x="{i}" y="0" '
        f'width="100" height="80"/></bpmndi:BPMNShape>\n<bpmndi:BPMNEdge id="F{i}_di" '
        f'bpmnElement="F{i}"><di:waypoint x="{i}" y="1"/><di:waypoint x="{i}" y="2"/>'
        "</bpmndi:BPMNEdge>\n"
        for i in range(tasks)
    )
    return (
        '<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" '
        'xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" '
        'xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" '
        'xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="PRC-GRAND">\n'
        f'<bpmn:process id="Process_1" name="Grand">\n{flow}</bpmn:process>\n'
        f'<bpmndi:BPMNDiagram id="D"><bpmndi:BPMNPlane id="P" bpmnElement="Process_1">\n'
        f"{shapes}</bpmndi:BPMNPlane></bpmndi:BPMNDiagram>\n</bpmn:definitions>"
    )


LARGE = _large_process(600)


@pytest.mark.parametrize(
    "path",
    [
        "//bpmn:task[@id='T300']/@name",
        "//bpmn:process//bpmn:task[@id='T300']/@name",
        "//*[@id='T300']/@name",
        "//bpmn:task[bpmn:incoming = 'F300']/@name",
        "//bpmn:task[contains(@name, ' 300')]/@name",
        "//bpmn:sequenceFlow[@sourceRef='T299' and @targetRef='T300']/@id",
        "//bpmn:sequenceFlow[@targetRef = //bpmn:task[@name='Étape 300']/@id]/@id",
        "//bpmndi:BPMNShape[@bpmnElement='T300']/dc:Bounds/@x",
        "//bpmndi:BPMNEdge[@bpmnElement='F300']/di:waypoint[last()]/@y",
        "//bpmn:task[@id='T300']/bpmn:outgoing/text()",
        "//bpmn:outgoing[. = 'F301']/../@name",
        "//bpmn:task[@id='T300']/following-sibling::bpmn:task[1]/@name",
        "//bpmn:task[@id='T300']/preceding-sibling::*[1]/@id",
        "//bpmn:task[@id='T300']/following::bpmndi:BPMNShape[1]/@id",
        "(//bpmn:task)[300]/@name",
        "(//bpmn:task[starts-with(@name, 'Étape 30')])[1]/@name",
        "(//bpmn:task[@id='T300'] | //bpmn:task[@id='T300'])/@name",
    ],
)
def test_chemins_legitimes_sur_un_grand_diagramme(path: str) -> None:
    """Six cents tâches, plus de 200 Ko (la taille maximale d'un document par défaut) : les
    formes ordinaires passent, parce que le début du chemin est compté quand la suite le
    demande (`following-sibling` part d'une tâche, pas de six cents)."""
    assert len(LARGE) > 200_000
    changed = apply_xml(LARGE, [Operation("set", path, "v")])
    assert ">v<" in changed or '"v"' in changed


def test_deux_cents_operations_sur_un_grand_diagramme() -> None:
    operations = [Operation("set", f"//bpmn:task[@id='T{i}']/@name", "v") for i in range(200)]
    assert apply_xml(LARGE, operations).count('name="v"') == 200
    added = [
        Operation("add", "//bpmn:process", f'<bpmn:task id="N{i}" name="Ajout"/>')
        for i in range(100)
    ] + [Operation("set", f"//bpmn:task[@id='N{i}']/@name", "v") for i in range(100)]
    assert apply_xml(LARGE, added).count('name="v"') == 100


def test_plusieurs_noeuds_designes_refus_inchange() -> None:
    """Un chemin ordinaire qui désigne plusieurs nœuds garde son refus."""
    for path in ("//bpmn:task/@name", "//bpmn:task[@name]/@id", "//bpmn:nothing"):
        refused = _refusal(LARGE, Operation("set", path, "v"), within=BOUNDED)
        assert refused.code == "write_path_not_single"


# --- La lecture du chemin -----------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "//a",
        "a/b[1]/@c",
        "(//a)[last()]",
        "//a[@b='x' and not(@c)]",
        "child::a/descendant-or-self::node()",
        "a | b | c",
        "- 1 + -a",
        "//a[position() mod 2 = 1]",
        "//*[text()]",
        "processing-instruction('x')",
        'a[.//b = "x"]/..',
        "* * *",
        "div div div",
        "p:a/p:*[@p:b]",
        " //a [ 1 ] ",
        "count ( //a ) > 2.5",
    ],
)
def test_xpath_lu(path: str) -> None:
    xpath_cost.parse(path)


@pytest.mark.parametrize(
    "path",
    [
        "",
        "a[",
        "a]",
        "a/",
        "///a",
        "a b",
        "a (b)",
        "a andb",
        "1e3",
        "'a",
        "$",
        "@@a",
        "foo::a",
        "a{b}",
        "a/b()",
        "a:b:c",
        "f()",
        "p:f(1)",
        "p : f(1)",
        "//a[" * (xpath_cost.MAX_NESTING + 1) + "1" + "]" * (xpath_cost.MAX_NESTING + 1),
        " or ".join(["a"] * (xpath_cost.MAX_OPERATORS + 2)),
    ],
)
def test_xpath_non_lu(path: str) -> None:
    """La lecture est plus stricte que celle de lxml : au moindre doute, le chemin est
    refusé plutôt qu'estimé de travers."""
    with pytest.raises(xpath_cost.XPathRefused):
        xpath_cost.parse(path)


# --- L'estimation -------------------------------------------------------------------------


def _measured(text: str) -> tuple[Any, xpath_cost.DocumentStats]:
    root = etree.fromstring(text.encode(), doc_paths._PARSER)
    return root, xpath_cost.measure(root, text)


def test_le_debut_du_chemin_est_compte_quand_la_suite_le_demande() -> None:
    root, stats = _measured(_wide(4000))
    path = "//a[@id='i7']/following-sibling::*"
    assert xpath_cost.estimate(path, stats, {}) > doc_paths.MAX_XPATH_COST
    counted: list[str] = []

    def count(start: str) -> float:
        counted.append(start)
        return float(root.xpath(f"count({start})"))

    assert xpath_cost.estimate(path, stats, {}, count=count) < doc_paths.MAX_XPATH_COST / 10
    assert counted == ["//a[@id='i7']"]
    # Un compte qui ne tient pas dans ce qui reste du budget n'est pas fait.
    counted.clear()
    assert xpath_cost.estimate(path, stats, {}, count=count, afford=10.0) > 10.0
    assert counted == []
    # Un chemin dont le début coûte plus que la suite n'est pas compté.
    xpath_cost.estimate("/r/a[count(//a) > 0]/@id", stats, {}, count=count)
    assert counted == []


def test_estimation_sans_borne_refusee() -> None:
    """Un coût qui sort de toute borne vaut l'infini, jamais une valeur qui passerait."""
    _root, stats = _measured(_wide(4000))
    path = "//a" + "[//a" * 12 + "]" * 12
    assert xpath_cost.estimate(path, stats, {}) == math.inf
    refused = _refusal(_wide(4000), Operation("remove", path), within=BOUNDED)
    assert refused.code == "write_xpath_too_costly"


def test_un_grand_ensemble_a_trier_est_refuse() -> None:
    """lxml trie ce que le chemin rend ; hors de l'ordre du document, ce tri relit les
    frères de chaque nœud. Mesuré à plus d'une seconde sur ces formes, deux fois plus grandes."""
    loaded = (
        '<r><a id="x">'
        + "".join(f'<a id="y{i}"/>' for i in range(10000))
        + "</a>"
        + "".join(f'<a id="z{i}"/>' for i in range(10000))
        + "</r>"
    )
    for document, path in (
        (loaded, "//a[@id]"),
        (loaded, "//a[@id]/@id"),
        (_wide(10000), "/r/a[last()]/preceding-sibling::a"),
        (_wide(10000), "/r/a[position() > 5] | /r/a[position() < 5]"),
        (_wide(10000), "//a[string(/r/a[last()]/preceding-sibling::a)]"),
    ):
        refused = _refusal(document, Operation("remove", path), within=BOUNDED)
        assert refused.code == "write_xpath_too_costly"
    # Le même chemin, quand il désigne un nœud : rien à trier.
    assert 'id="y7"' not in apply_xml(loaded, [Operation("remove", "//a[@id='y7']")])


def _at_budget(path: str) -> str:
    """Le plus grand document en largeur sur lequel ce chemin tient dans le budget."""
    size = next(
        size
        for size in range(6000, 0, -100)
        if xpath_cost.estimate(path, _measured(_wide(size))[1], {}) <= doc_paths.MAX_XPATH_COST
    )
    document = _wide(size)
    assert xpath_cost.estimate(path, _measured(document)[1], {}) > doc_paths.MAX_XPATH_COST / 2
    return document


def test_un_chemin_admis_au_ras_du_budget_se_calcule_vite() -> None:
    """Le budget se lit en temps : le chemin le plus cher qu'il admet, ici une relecture du
    document par élément, rend en bien moins que les cinq secondes laissées."""
    path = "*[//c]"
    document = _at_budget(path)
    with pytest.raises(PathError) as refused:
        _within(BOUNDED, lambda: apply_xml(document, [Operation("remove", path)]))
    assert refused.value.code == "write_path_not_single"  # évalué : aucun nœud désigné


async def test_le_calcul_d_un_chemin_admis_laisse_la_boucle_libre() -> None:
    """Critère 3 : le calcul d'un chemin admis, même au ras du budget, se fait dans un fil
    sans retenir l'interpréteur. La boucle se réveille pendant ce temps, comme pour servir
    une autre requête."""
    path = "*[//c]"
    document = _at_budget(path)
    start = time.perf_counter()
    refused, pause = await _longest_pause(
        asyncio.to_thread(_refusal, document, Operation("remove", path), within=BOUNDED)
    )
    took = time.perf_counter() - start
    assert refused.code == "write_path_not_single"  # évalué : aucun nœud désigné
    assert pause < max(0.05, took / 2), f"boucle prise {pause:.2f} s sur {took:.2f} s de calcul"


def test_ce_qu_une_operation_ajoute_compte_pour_les_suivantes() -> None:
    """Le document grandit pendant l'appel : le coût des chemins suivants se compte sur ce
    qu'il est devenu."""
    grown = "<a>" + "<a/>" * 8000 + "</a>"
    path = "//a[count(../*) > 0]/@id"
    assert _refusal(_wide(5), Operation("set", path, "x")).code == "write_path_not_single"
    added = Operation("add", "/r", grown)
    refused = _refusal(_wide(5), added, Operation("set", path, "x"), within=BOUNDED)
    assert (refused.code, refused.index) == ("write_xpath_too_costly", 1)


def test_document_qui_declare_des_entites() -> None:
    """La valeur de chaîne d'un nœud développe les entités que le document déclare : les
    mesures en tiennent compte, et un chemin ordinaire passe toujours."""
    text = (
        '<!DOCTYPE r [<!ENTITY e "' + "abcdefghij" * 50 + '">]>'
        '<r><a id="un">&e;&e;</a><a id="deux">texte</a></r>'
    )
    _root, stats = _measured(text)
    assert stats.size >= 1_000_000 > len(text)
    assert 'id="trois"' in apply_xml(text, [Operation("set", "//a[. = 'texte']/@id", "trois")])
    path = "//a[contains(., 'j')][string-length(.) > 0][normalize-space(.)]/@id"
    operations = [Operation("set", path, "x")] * 60
    assert _refusal(text, *operations, within=BOUNDED).code == "write_xpath_too_costly"


def test_le_standard_et_le_schema_annoncent_les_bornes() -> None:
    limit = doc_paths.MAX_PATH_LENGTH
    schema = PatchDocumentArgs.model_json_schema()
    assert schema["$defs"]["OperationArg"]["properties"]["path"]["maxLength"] == limit
    standard = standards()["xpath"]["markdown"]
    assert f"{limit} characters" in standard and "write_xpath_too_costly" in standard


# --- Par la primitive ---------------------------------------------------------------------


def _detail(key: str, prefixes: dict[str, str] | None = None) -> str:
    text = with_detail(new_process_xml(key, "Vente"), "PRC-PRISE-COMMANDE", "processus-de-vente")
    return _declaring(text, prefixes) if prefixes else text


async def _written(app: FastAPI, space: ApiSpace, key: str, content: str) -> str:
    entry = {"document_type": "processus", "identity": {"key": key}, "content": content}
    error, body = await _write(app, space, [entry])
    assert not error, body
    return str(body["documents"][0]["version"])


async def _timed_patch(
    app: FastAPI, space: ApiSpace, key: str, version: str, path: str
) -> tuple[dict[str, Any], float, float]:
    """Le refus d'un `set` sur ce chemin, sa durée, et la plus longue pause de la boucle."""
    start = time.perf_counter()
    (error, body), pause = await _longest_pause(
        _patch(
            app,
            space,
            "processus",
            {"key": key},
            version,
            [{"op": "set", "path": path, "value": "x"}],
        )
    )
    assert error, body
    return body["errors"][0], time.perf_counter() - start, pause


async def test_patch_document_refuse_la_fonction_d_extension(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1, par la primitive : le chemin du scénario est refusé aussi vite qu'un
    XPath mal écrit, la boucle du serveur n'est pas retenue, le document ne change pas."""
    file = "cartographie/processus/prc-regex.bpmn"
    version = await _written(app, space, "PRC-REGEX", _detail("PRC-REGEX", EXSLT))
    before = await _draft(app, space, file)
    assert before is not None and b"exslt.org/regular-expressions" in before
    _problem, ordinary, _pause = await _timed_patch(app, space, "PRC-REGEX", version, "//bpmn:[")
    # 22 caractères sur chaque élément, puis 26 sur la racine seule (une seule évaluation,
    # qui garde le verrou de l'interpréteur près de 3 s sans protection).
    for path in (_backtracking(22), _backtracking(26, "/*")):
        problem, elapsed, pause = await _timed_patch(app, space, "PRC-REGEX", version, path)
        assert (problem["path"], problem["code"]) == ("$.operations[0].path", "write_xpath_invalid")
        assert problem["aide"] == {"primitive": "describe_standard", "standard": "xpath"}
        assert problem["received"] == path
        assert elapsed < ordinary + 1.0, f"refus rendu en {elapsed:.2f} s"
        assert pause < 1.0, f"boucle prise {pause:.2f} s pendant le refus"
    assert await _draft(app, space, file) == before


async def test_patch_document_chemin_trop_long_ou_vide(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2, par la primitive : la longueur est bornée dans le schéma de l'outil (refus
    nommé avant d'ouvrir le document, pour XPath comme pour JSONPath) ; un chemin vide est
    refusé comme avant."""
    version = await _written(app, space, "PRC-LONG", _detail("PRC-LONG"))
    limit = doc_paths.MAX_PATH_LENGTH
    long_xpath = "//bpmn:process[@name='" + "x" * limit + "']/@name"
    error, refused = await _patch(
        app, space, "processus", {"key": "PRC-LONG"}, version,
        [{"op": "set", "path": "//bpmn:process/@name", "value": "x"},
         {"op": "set", "path": long_xpath, "value": "x"}],
    )  # fmt: skip
    assert error and refused["error"] == "invalid_arguments"
    assert refused["fields"] == ["operations.1.path"]
    object_version = (await _read(app, space, PRC) or {})["version"]
    error, refused = await _patch(
        app, space, "carto_objet", PRC_ID, object_version,
        [{"op": "set", "path": "$.nom" + "x" * limit, "value": "x"}],
    )  # fmt: skip
    assert error and refused["fields"] == ["operations.0.path"]
    for path in ("", "  "):
        problem, _elapsed, _pause = await _timed_patch(app, space, "PRC-LONG", version, path)
        assert problem["code"] == "write_xpath_invalid"
    error, refused = await _patch(
        app, space, "carto_objet", PRC_ID, object_version, [{"op": "set", "path": "", "value": 1}]
    )
    assert error and refused["errors"][0]["code"] == "write_jsonpath_invalid"


async def test_patch_document_refuse_un_xpath_couteux(app: FastAPI, space: ApiSpace) -> None:
    """Critères 3 et 4, par la primitive : la variante du ticket est refusée avec son code
    et le renvoi vers le standard, seule ou cumulée sur l'appel ; rien n'est écrit."""
    file = "cartographie/processus/prc-couteux.bpmn"
    content = with_detail(RETURNS, "PRC-PRISE-COMMANDE", "processus-de-vente")
    version = await _written(app, space, "PRC-COUTEUX", content)
    before = await _draft(app, space, file)
    path = _nested(3) + "/@id"
    problem, elapsed, pause = await _timed_patch(app, space, "PRC-COUTEUX", version, path)
    assert (problem["path"], problem["code"]) == ("$.operations[0].path", "write_xpath_too_costly")
    assert problem["aide"] == {"primitive": "describe_standard", "standard": "xpath"}
    assert problem["received"] == path
    assert pause < 1.0 and elapsed < 5.0
    single = _nested(3, "//bpmn:process") + "/@name"
    error, refused = await _patch(
        app, space, "processus", {"key": "PRC-COUTEUX"}, version,
        [{"op": "set", "path": single, "value": f"x{i}"} for i in range(200)],
    )  # fmt: skip
    assert error and refused["errors"][0]["code"] == "write_xpath_too_costly"
    assert refused["errors"][0]["path"] != "$.operations[0].path"
    assert await _draft(app, space, file) == before
    error, patched = await _patch(
        app, space, "processus", {"key": "PRC-COUTEUX"}, version,
        [{"op": "set", "path": single, "value": "Retours"}],
    )  # fmt: skip
    assert not error, patched


async def test_patch_document_calcule_les_xpath_hors_de_la_boucle(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3, par la primitive : pendant le calcul des XPath (simulé lent), la boucle du
    serveur reste libre pour une autre requête."""
    content = with_detail(RETURNS, "PRC-PRISE-COMMANDE", "processus-de-vente")
    version = await _written(app, space, "PRC-LENT", content)
    monkeypatch.setattr(document_writes, "apply_xml", _slowed(apply_xml))
    (error, body), pause = await _longest_pause(
        _patch(
            app,
            space,
            "processus",
            {"key": "PRC-LENT"},
            version,
            [{"op": "set", "path": "//bpmn:process/@name", "value": "Retours"}],
        )
    )
    assert not error, body
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant le calcul"
