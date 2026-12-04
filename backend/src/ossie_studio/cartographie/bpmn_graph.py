"""Le graphe d'un processus BPMN, pour l'exporter vers des formats sans BPMN (epic fcb186f5,
ticket 9a7e6794) : nœuds (tâches, passerelles, événements), flux de séquence avec leur
condition, couloirs et pools. Lecture seule, par l'analyseur XML protégé déjà employé pour
les processus (`process.py`, defusedxml).

Un sous-processus est **un nœud** (son contenu n'est pas déplié) ; un événement de bord
est gardé avec l'activité qui le porte ; les flux de message entre pools sont gardés à part.
Ce qui ne se traduit pas est compté par l'export (`losses`), jamais deviné.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.process import BPMN_NS

TASKS = frozenset(
    {
        "task", "userTask", "serviceTask", "sendTask", "receiveTask", "manualTask",
        "businessRuleTask", "scriptTask", "callActivity",
    }
)  # fmt: skip
SUBPROCESSES = frozenset({"subProcess", "transaction", "adHocSubProcess"})
GATEWAYS = frozenset(
    {
        "exclusiveGateway",
        "inclusiveGateway",
        "parallelGateway",
        "complexGateway",
        "eventBasedGateway",
    }
)
EVENTS = frozenset(
    {"startEvent", "endEvent", "intermediateCatchEvent", "intermediateThrowEvent", "boundaryEvent"}
)
# Ce qu'un diagramme sans BPMN ne montre pas : objets et stockages de données, annotations.
ARTIFACTS = frozenset(
    {"dataObjectReference", "dataStoreReference", "textAnnotation", "group", "dataObject"}
)


@dataclass
class Node:
    id: str
    local: str  # nom local BPMN (`userTask`, `exclusiveGateway`…)
    name: str
    lane: str = ""  # nom du couloir ; vide : hors couloir
    pool: str = ""  # nom du pool (participant) ; vide : processus seul
    attached_to: str = ""  # événement de bord : l'activité qui le porte
    expanded: bool = False  # sous-processus qui contient des éléments (non déplié)

    @property
    def is_task(self) -> bool:
        return self.local in TASKS or self.local in SUBPROCESSES

    @property
    def is_gateway(self) -> bool:
        return self.local in GATEWAYS


@dataclass
class Flow:
    source: str
    target: str
    name: str = ""
    condition: str = ""

    @property
    def label(self) -> str:
        return self.name or self.condition


@dataclass
class Graph:
    nodes: dict[str, Node] = field(default_factory=dict)  # dans l'ordre du fichier
    flows: list[Flow] = field(default_factory=list)
    message_flows: list[Flow] = field(default_factory=list)
    # (pool, couloir) → identifiants des nœuds, dans l'ordre du fichier.
    lanes: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    artifacts: int = 0

    def outgoing(self, node_id: str) -> list[Flow]:
        return [f for f in self.flows if f.source == node_id]

    def starts(self) -> list[str]:
        """Les nœuds d'où part le flux : événements de début, puis nœuds sans flux entrant
        (un processus sans événement de début reste traduisible)."""
        targets = {f.target for f in self.flows}
        firsts = [n.id for n in self.nodes.values() if n.local == "startEvent"]
        return firsts or [
            n.id for n in self.nodes.values() if n.id not in targets and not n.attached_to
        ]


def _local(tag: str) -> tuple[str, str]:
    """(espace de noms, nom local) d'une balise `{ns}nom`."""
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


def _text_of(element: Element) -> str:
    return " ".join("".join(element.itertext()).split())


def _read_process(process: Element, pool: str, graph: Graph) -> None:
    lane_of: dict[str, str] = {}
    for lane in process.iter(f"{{{BPMN_NS}}}lane"):
        for ref in lane.findall(f"{{{BPMN_NS}}}flowNodeRef"):
            lane_of[(ref.text or "").strip()] = str(lane.get("name") or "")
    for child in process:
        _ns, local = _local(child.tag)
        node_id = str(child.get("id") or "")
        if local in TASKS or local in SUBPROCESSES or local in GATEWAYS or local in EVENTS:
            expanded = local in SUBPROCESSES and any(
                _local(c.tag)[1] in TASKS | GATEWAYS | EVENTS for c in child
            )
            node = Node(
                node_id,
                local,
                str(child.get("name") or ""),
                lane=lane_of.get(node_id, ""),
                pool=pool,
                attached_to=str(child.get("attachedToRef") or ""),
                expanded=expanded,
            )
            graph.nodes[node_id] = node
            graph.lanes.setdefault((pool, node.lane), []).append(node_id)
        elif local == "sequenceFlow":
            condition = child.find(f"{{{BPMN_NS}}}conditionExpression")
            graph.flows.append(
                Flow(
                    str(child.get("sourceRef") or ""),
                    str(child.get("targetRef") or ""),
                    str(child.get("name") or ""),
                    _text_of(condition) if condition is not None else "",
                )
            )
        elif local in ARTIFACTS:
            graph.artifacts += 1


def read_graph(text: str) -> Graph:
    """Le graphe d'un fichier BPMN. Lève CartographieError « process_unreadable » ou
    « process_not_bpmn », comme la lecture d'un processus."""
    try:
        root = SafeET.fromstring(text)
    except (ParseError, DefusedXmlException) as exc:
        raise CartographieError("process_unreadable", detail=str(exc)) from None
    if _local(root.tag) != (BPMN_NS, "definitions"):
        raise CartographieError("process_not_bpmn", detail=root.tag)
    pools = {
        str(p.get("processRef") or ""): str(p.get("name") or "")
        for p in root.iter(f"{{{BPMN_NS}}}participant")
    }
    graph = Graph()
    for process in root.findall(f"{{{BPMN_NS}}}process"):
        process_id = str(process.get("id") or "")
        # Un pool seul n'a pas besoin d'être nommé : seuls plusieurs pools se distinguent.
        pool = pools.get(process_id, "") if len(pools) > 1 else ""
        _read_process(process, pool, graph)
    for message in root.iter(f"{{{BPMN_NS}}}messageFlow"):
        graph.message_flows.append(
            Flow(
                str(message.get("sourceRef") or ""),
                str(message.get("targetRef") or ""),
                str(message.get("name") or ""),
            )
        )
    return graph
