"""Un processus BPMN en Mermaid (epic fcb186f5, ticket 9a7e6794). Mermaid n'a pas de BPMN :
traduction en `flowchart` — tâches en rectangles arrondis, passerelles en losanges,
événements en cercles (double cercle pour une fin), flux de séquence en flèches avec leur
condition, couloirs (et pools, s'il y en a plusieurs) en `subgraph`.

Rendu au plus proche et compté (`losses`) : un sous-processus déplié (montré replié, en
sous-routine), un événement de bord (cercle relié en pointillé à son activité), un flux de
message entre pools (flèche pointillée), les objets de données et annotations (absents).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ossie_studio.cartographie.bpmn_graph import Graph, Node, read_graph
from ossie_studio.cartographie.export_mermaid import ExportError

BPMN_MERMAID_VERSIONS: tuple[str, ...] = ("11", "10")
# Genre distinct de celui d'un modèle (« Flowchart (ArchiMate) ») : même syntaxe, autre
# traduction ; la fenêtre les nomme différemment.
GENRE_FLOWCHART = "flowchart_bpmn"
# Le symbole d'une passerelle sans nom, comme le dessine BPMN.
_GATEWAY_MARK = {
    "exclusiveGateway": "\u00d7",  # signe de multiplication
    "parallelGateway": "+",
    "inclusiveGateway": "○",
    "complexGateway": "✱",
    "eventBasedGateway": "⬠",
}


@dataclass
class BpmnExport:
    text: str
    tasks: int = 0
    flows: int = 0
    losses: dict[str, int] = field(default_factory=dict)

    def count(self, what: str, n: int = 1) -> None:
        if n:
            self.losses[what] = self.losses.get(what, 0) + n


def node_counts(graph: Graph) -> tuple[int, int]:
    """(tâches et passerelles, flux de séquence) : ce que la fenêtre annonce."""
    shown = sum(1 for n in graph.nodes.values() if n.is_task or n.is_gateway)
    return shown, len(graph.flows)


class _Ids:
    """Un identifiant Mermaid sûr et unique par id BPMN (qui peut contenir `.`, `-` ou
    une lettre accentuée). Ticket b0dd2c32 : remplacer ces caractères par `_` fondait
    `T.1`, `T_1` et `T-1` en un seul nœud ; le premier venu garde l'identifiant nu, les
    suivants prennent un rang (`_2`, `_3`…), comme `_Writer.node_id` de l'export d'un
    modèle. La table sert aux déclarations comme aux extrémités des flux."""

    def __init__(self) -> None:
        self.ids: dict[str, str] = {}
        self.used: set[str] = set()

    def __call__(self, value: str) -> str:
        if value in self.ids:
            return self.ids[value]
        base = "n_" + re.sub(r"[^A-Za-z0-9_]", "_", value)
        candidate, rank = base, 2
        while candidate in self.used:
            candidate, rank = f"{base}_{rank}", rank + 1
        self.used.add(candidate)
        self.ids[value] = candidate
        return candidate


def _label(value: str) -> str:
    # Entre guillemets : `#quot;` est l'échappement Mermaid d'un guillemet ; un libellé
    # vide casserait la forme, d'où une espace.
    text = " ".join(value.split()).replace('"', "#quot;")
    return f'"{text or " "}"'


def _shape(node: Node, _id: _Ids) -> str:
    label = _label(node.name or _GATEWAY_MARK.get(node.local, ""))
    if node.is_gateway:
        return f"{_id(node.id)}{{{label}}}"
    if node.local == "endEvent":
        return f"{_id(node.id)}((({label})))"
    if node.local.endswith("Event"):
        return f"{_id(node.id)}(({label}))"
    if node.local in ("subProcess", "transaction", "adHocSubProcess"):
        return f"{_id(node.id)}[[{label}]]"
    return f"{_id(node.id)}({label})"


def process_to_mermaid(text: str, version: str) -> BpmnExport:
    """Le flowchart Mermaid d'un fichier BPMN."""
    if version not in BPMN_MERMAID_VERSIONS:
        raise ExportError("export_version_unknown", version)
    graph = read_graph(text)
    result = BpmnExport(text="")
    result.tasks, result.flows = node_counts(graph)
    _id = _Ids()
    lines = ["flowchart LR"]
    pools = list(dict.fromkeys(pool for pool, _lane in graph.lanes))
    for p_index, pool in enumerate(pools):
        indent = "  "
        if pool:
            lines.append(f"  subgraph pool_{p_index}[{_label(pool)}]")
            indent = "    "
        lanes = [(lane, ids) for (owner, lane), ids in graph.lanes.items() if owner == pool]
        for l_index, (lane, ids) in enumerate(lanes):
            inner = indent
            if lane:
                lines.append(f"{indent}subgraph lane_{p_index}_{l_index}[{_label(lane)}]")
                inner = indent + "  "
            lines.extend(f"{inner}{_shape(graph.nodes[i], _id)}" for i in ids)
            if lane:
                lines.append(f"{indent}end")
        if pool:
            lines.append("  end")
    for flow in graph.flows:
        if flow.source in graph.nodes and flow.target in graph.nodes:
            arrow = f"-->|{_label(flow.label)}|" if flow.label else "-->"
            lines.append(f"  {_id(flow.source)} {arrow} {_id(flow.target)}")
    for node in graph.nodes.values():
        if node.attached_to in graph.nodes:
            lines.append(f"  {_id(node.attached_to)} -.- {_id(node.id)}")
            result.count("boundary")
        if node.expanded:
            result.count("subprocess")
    for message in graph.message_flows:
        if message.source in graph.nodes and message.target in graph.nodes:
            arrow = f"-.->|{_label(message.label)}|" if message.label else "-.->"
            lines.append(f"  {_id(message.source)} {arrow} {_id(message.target)}")
        result.count("messages")
    result.count("artifacts", graph.artifacts)
    result.text = "\n".join(lines) + "\n"
    return result
