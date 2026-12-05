"""Un processus BPMN en diagramme d'activité PlantUML (epic fcb186f5, ticket 9a7e6794) :
`start` / `stop`, `if` / `elseif` / `else` pour une passerelle exclusive, inclusive ou
d'événements, `fork` pour une passerelle parallèle, `repeat` / `repeat while` ou `while` pour
une boucle, `|couloir|` pour les couloirs.

Un diagramme d'activité est **structuré** (chaque `if` se referme), un BPMN ne l'est pas
toujours. La traduction suit le flux depuis chaque début : une passerelle qui se divise se
referme sur le premier nœud que toutes ses branches atteignent ; un flux qui revient en
arrière (boucle) ouvre `repeat` sur le nœud où il revient (ou `while` si ce nœud est la
passerelle qui décide), et la branche qui y revient devient `backward`. Un flux qui rejoint
un nœud déjà écrit hors de ces formes (saut non structuré) est rendu par un renvoi « → nom »
suivi de `detach`, et compté. Chaque nœud n'est écrit qu'une fois : ni doublon ni boucle
infinie. Comptés aussi : événements de bord, sous-processus dépliés, flux de message.
"""

from __future__ import annotations

from ossie_studio.cartographie.bpmn_graph import Flow, Graph, Node, read_graph
from ossie_studio.cartographie.export_bpmn_mermaid import BpmnExport, node_counts
from ossie_studio.cartographie.export_mermaid import ExportError
from ossie_studio.cartographie.export_plantuml import PLANTUML_VERSIONS

GENRE_ACTIVITY = "activity"
_REPEAT, _WHILE = "repeat", "while"


def _text(value: str) -> str:
    """Un libellé PlantUML sur une ligne ; `;`, `(` et `)` fermeraient l'élément."""
    return " ".join(value.split()).replace(";", ",").replace("(", "[").replace(")", "]")


def _word(word: str, label: str) -> str:
    """` is (oui)`, ` (non)` : un libellé de branche entre parenthèses, précédé de son mot ;
    rien sans libellé (des parenthèses vides ne disent rien). Une question absente s'écrit
    `?` : PlantUML exige la question d'un `if`, d'un `while` ou d'un `repeat while`."""
    text = _text(label)
    if not text:
        return ""
    return f" {word} ({text})" if word else f" ({text})"


def back_edges(graph: Graph) -> set[tuple[str, str]]:
    """Les flux qui reviennent sur un nœud du chemin en cours (parcours en profondeur
    itératif : un grand processus ne fait pas déborder la pile)."""
    found: set[tuple[str, str]] = set()
    done: set[str] = set()
    for start in graph.starts():
        if start in done:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        path = {start}
        while stack:
            node, index = stack[-1]
            outgoing = graph.outgoing(node)
            if index < len(outgoing):
                stack[-1] = (node, index + 1)
                target = outgoing[index].target
                if target in path:
                    found.add((node, target))
                elif target not in done and target in graph.nodes:
                    stack.append((target, 0))
                    path.add(target)
            else:
                stack.pop()
                path.discard(node)
                done.add(node)
    return found


class _Writer:
    def __init__(self, graph: Graph, result: BpmnExport) -> None:
        self.graph = graph
        self.result = result
        self.back = back_edges(graph)
        self.headers = {target for _source, target in self.back}
        self.written: set[str] = set()
        self.loops: dict[str, str] = {}  # en-tête d'une boucle ouverte → repeat | while
        self.lines: list[str] = []
        self.lane = ""

    def forward(self, node_id: str) -> list[Flow]:
        return [f for f in self.graph.outgoing(node_id) if (f.source, f.target) not in self.back]

    def backs(self, node_id: str) -> list[Flow]:
        return [f for f in self.graph.outgoing(node_id) if (f.source, f.target) in self.back]

    def reach(self, start: str) -> list[str]:
        """Les nœuds atteints depuis `start` sans revenir en arrière, du plus proche au plus
        lointain."""
        order, seen, queue = [], {start}, [start]
        while queue:
            current = queue.pop(0)
            order.append(current)
            for flow in self.forward(current):
                if flow.target not in seen and flow.target in self.graph.nodes:
                    seen.add(flow.target)
                    queue.append(flow.target)
        return order

    def join(self, flows: list[Flow]) -> str | None:
        """Le premier nœud que toutes les branches atteignent : là où le bloc se referme."""
        reaches = [self.reach(f.target) for f in flows]
        others = [set(r) for r in reaches[1:]]
        return next((n for n in reaches[0] if all(n in o for o in others)), None)

    def chain_back(self, flow: Flow) -> tuple[list[Node], str] | None:
        """La branche qui revient, en ligne droite, sur une boucle ouverte : ses nœuds et
        l'en-tête visé. None : la branche ne revient pas (ou pas en ligne droite)."""
        if (flow.source, flow.target) in self.back:
            return ([], flow.target) if flow.target in self.loops else None
        chain: list[Node] = []
        current = flow.target
        while current in self.graph.nodes and current not in self.written:
            chain.append(self.graph.nodes[current])
            backs, nexts = self.backs(current), self.forward(current)
            if backs and not nexts:
                return (chain, backs[0].target) if backs[0].target in self.loops else None
            if len(nexts) != 1 or backs:
                return None
            current = nexts[0].target
        return None

    def emit(self, line: str, depth: int) -> None:
        self.lines.append("  " * depth + line)

    def walk(self, node_id: str | None, stop: str | None, depth: int) -> None:
        while node_id is not None and node_id != stop and node_id in self.graph.nodes:
            if node_id in self.written:
                if node_id not in self.loops:
                    # Saut non structuré vers un nœud déjà écrit : renvoi, puis on s'arrête.
                    self.emit(f":→ {_text(self.graph.nodes[node_id].name or node_id)};", depth)
                    self.emit("detach", depth)
                    self.result.count("jumps")
                return
            node = self.graph.nodes[node_id]
            if node_id in self.headers and node.is_gateway and len(self.forward(node_id)) == 2:
                node_id = self.while_loop(node, depth)
                continue
            if node_id in self.headers:
                self.loops[node_id] = _REPEAT
                self.emit("repeat", depth)
            node_id = self.step(node, depth)

    def while_loop(self, gateway: Node, depth: int) -> str | None:
        """Une passerelle qui décide et sur laquelle le corps revient : `while`. Rend la
        sortie de la boucle."""
        self.written.add(gateway.id)
        self.switch_lane(gateway, depth)
        self.loops[gateway.id] = _WHILE
        flows = self.forward(gateway.id)
        body = next((f for f in flows if self.returns_to(f.target, gateway.id)), flows[0])
        leave = next(f for f in flows if f is not body)
        question = _text(gateway.name)
        self.emit(f"while ({question or '?'}){_word('is', body.label)}", depth)
        self.walk(body.target, gateway.id, depth + 1)
        self.emit(f"endwhile{_word('', leave.label)}", depth)
        self.loops.pop(gateway.id, None)
        return leave.target

    def returns_to(self, start: str, header: str) -> bool:
        return any((n, header) in self.back for n in self.reach(start))

    def step(self, node: Node, depth: int) -> str | None:
        """Écrit un nœud ; rend le suivant à écrire (None : la branche s'arrête)."""
        self.written.add(node.id)
        self.switch_lane(node, depth)
        if node.local == "startEvent":
            self.emit("start", depth)
        elif node.local == "endEvent":
            self.emit("stop", depth)
        elif not node.is_gateway:
            self.emit(f":{_text(node.name or node.local)};", depth)
        if node.expanded:
            self.result.count("subprocess")
        outgoing = self.forward(node.id) + self.backs(node.id)
        outgoing = self.close_loop(node, outgoing, depth)
        if len(outgoing) <= 1:
            return outgoing[0].target if outgoing else None
        end = self.join(outgoing)
        if node.is_gateway and node.local != "parallelGateway":
            self.decision(node, outgoing, end, depth)
        else:
            # Plusieurs flux sortants d'une tâche : départ en parallèle, comme en BPMN.
            for index, flow in enumerate(outgoing):
                self.emit("fork" if index == 0 else "fork again", depth)
                self.walk(flow.target, end, depth + 1)
            self.emit("end fork", depth)
        return end

    def decision(self, gateway: Node, flows: list[Flow], end: str | None, depth: int) -> None:
        question = _text(gateway.name)
        for index, flow in enumerate(flows):
            if index == 0:
                self.emit(f"if ({question or '?'}) then{_word('', flow.label)}", depth)
            elif index == len(flows) - 1:
                self.emit(f"else{_word('', flow.label)}", depth)
            else:
                self.emit(f"elseif (?) then{_word('', flow.label)}", depth)
            self.walk(flow.target, end, depth + 1)
        self.emit("endif", depth)

    def close_loop(self, node: Node, flows: list[Flow], depth: int) -> list[Flow]:
        """Ferme la boucle ouverte sur laquelle une branche revient : `backward` pour les
        nœuds du retour, puis `repeat while` ; rend les flux qui restent à suivre."""
        for flow in flows:
            found = self.chain_back(flow)
            if found is None:
                continue
            chain, header = found
            rest = [f for f in flows if f is not flow]
            if self.loops[header] == _WHILE:
                # Le corps d'un `while` revient sur sa passerelle : `endwhile` le dit.
                for item in chain:
                    self.written.add(item.id)
                    self.emit(f":{_text(item.name or item.local)};", depth)
                return rest
            del self.loops[header]
            if chain:
                for item in chain:
                    self.written.add(item.id)
                names = " → ".join(_text(item.name or item.local) for item in chain)
                self.emit(f"backward :{names};", depth)
            leave = rest[0].label if len(rest) == 1 else ""
            question = _text(node.name) if node.is_gateway else ""
            line = f"repeat while ({question or '?'}){_word('is', flow.label)}"
            self.emit(f"{line}{_word('not', leave)}", depth)
            return rest
        return flows

    def switch_lane(self, node: Node, depth: int) -> None:
        lane = " / ".join(x for x in (node.pool, node.lane) if x)
        if lane and lane != self.lane:
            self.lane = lane
            # Un couloir se déclare hors de tout bloc (règle PlantUML) : sans retrait.
            self.lines.append(f"|{_text(lane)}|")


def process_to_plantuml(text: str, name: str, version: str) -> BpmnExport:
    """Le diagramme d'activité PlantUML d'un fichier BPMN."""
    if version not in PLANTUML_VERSIONS:
        raise ExportError("export_version_unknown", version)
    graph = read_graph(text)
    result = BpmnExport(text="")
    result.tasks, result.flows = node_counts(graph)
    writer = _Writer(graph, result)
    head = ["@startuml"] + ([f"title {_text(name)}"] if name else [])
    for start in graph.starts():
        writer.walk(start, None, 0)
    # Les nœuds qu'aucun début n'atteint (branche d'un événement de bord…) : comptés.
    for node in graph.nodes.values():
        if node.attached_to:
            result.count("boundary")
        elif node.id not in writer.written:
            result.count("unreached")
    result.count("messages", len(graph.message_flows))
    result.count("artifacts", graph.artifacts)
    result.text = "\n".join([*head, *writer.lines, "@enduml"]) + "\n"
    return result
