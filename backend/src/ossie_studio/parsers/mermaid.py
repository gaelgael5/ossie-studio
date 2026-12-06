"""Parseur `mermaid` : les diagrammes Mermaid d'une source Git (ticket docflow
ee2949c2). Socle commun : `parsers/diagrams.py`.

- **Fichiers reconnus** : `.mmd`, `.mermaid` (non vides) ; un fichier = un diagramme.
  Les blocs ` ```mermaid ` des fichiers Markdown restent au parseur `markdown` (rendus
  avec le document).
- **Genre** : le mot d'en-tête (`sequenceDiagram`, `flowchart`/`graph`, `classDiagram`,
  `stateDiagram`, `erDiagram`, `gantt`…), après l'éventuel bloc `---` de configuration,
  les commentaires `%%` et les directives `%%{…}%%`.
- **Titre** : `title:` du bloc `---`, sinon une ligne `title …` du diagramme (gantt,
  pie, séquence…).
- **Éléments nommés** : participants d'une séquence lus par le parseur du paquet
  `urban-sequence` (`urban_sequence.parse`, le même qui lit les séquences de la
  cartographie) ; classes d'un `classDiagram` et entités d'un `erDiagram` lues par le
  parseur du paquet `urban-class` (`urban_class.parse`, celui du composant qui les
  dessine — ticket docflow 9cd9eff0) ; nœuds d'un flowchart (leur libellé), états,
  éléments C4. Rien pour un gantt, un camembert, une carte mentale.
- **Syntaxe invalide** (signalée `syntax`, avec la ligne) : en-tête inconnu, bloc `---`
  non fermé, séquence que `urban_sequence` refuse (bloc sans `end`…), `subgraph` sans
  `end`, accolades non équilibrées (classes, états, entités), diagramme de classes ou
  entité-relation que `urban_class` refuse. Le reste de la syntaxe est vérifié au rendu,
  dans le navigateur, qui affiche l'erreur.
"""

from __future__ import annotations

import re
from typing import Any

import urban_class
import urban_sequence
import yaml

from ossie_studio.parsers.diagrams import (
    CAUSE_SYNTAX,
    FORMAT_MERMAID,
    KIND_CLASS,
    KIND_ER,
    KIND_OTHER,
    KIND_SEQUENCE,
    Diagram,
    DiagramParser,
    Participant,
    dedup,
    unbalanced,
    unquote,
)

MERMAID_PARSER_ID = "mermaid"
MERMAID_PARSER_VERSION = "1.1"
_SUFFIXES = (".mmd", ".mermaid")
_GLOBS = ("**/*.mmd", "**/*.mermaid")

# Mot d'en-tête (en minuscules) → genre.
_HEADERS = {
    "sequencediagram": KIND_SEQUENCE,
    "flowchart": "flowchart",
    "graph": "flowchart",
    "classdiagram": KIND_CLASS,
    "classdiagram-v2": KIND_CLASS,
    "statediagram": "state",
    "statediagram-v2": "state",
    "erdiagram": KIND_ER,
    "gantt": "gantt",
    "pie": "pie",
    "journey": "journey",
    "gitgraph": "git",
    "mindmap": "mindmap",
    "timeline": "timeline",
    "quadrantchart": "quadrant",
    "requirementdiagram": "requirement",
    "c4context": "c4",
    "c4container": "c4",
    "c4component": "c4",
    "c4dynamic": "c4",
    "c4deployment": "c4",
    "sankey": "sankey",
    "sankey-beta": "sankey",
    "xychart": "xychart",
    "xychart-beta": "xychart",
    "block": "block",
    "block-beta": "block",
    "packet": "packet",
    "packet-beta": "packet",
    "kanban": "kanban",
    "architecture": "architecture",
    "architecture-beta": "architecture",
    "radar-beta": "radar",
    "treemap": "treemap",
    "treemap-beta": "treemap",
    "zenuml": "zenuml",
}
_TITLE = re.compile(r"^\s*title\s*:?\s+(?P<title>\S.*?)\s*$", re.IGNORECASE)
_HEADER_TITLE = re.compile(r"\btitle\s+(?P<title>\S.*?)\s*$", re.IGNORECASE)

# Flowchart : un nœud et son libellé (`A[Libellé]`, `B(…)`, `C{…}`, `D((…))`…), les
# liens entre identifiants.
_FLOW_SHAPE_OPEN = r"\(\(\(|\[\[|\[\(|\(\[|\(\(|\[/|\[\\|\{\{|\[|\(|\{|>"
_FLOW_NODE = re.compile(
    rf'(?<![\w-])(?P<id>[A-Za-z0-9_][\w-]*)\s*(?:{_FLOW_SHAPE_OPEN})\s*(?P<label>"[^"]*"|[^\]\)\}}|"]+)'
)
_FLOW_LINK = re.compile(r"\s*(?:<|x|o)?(?:-{2,}|={2,}|-\.+-?|~{3,})(?:>|x|o)?\s*(?:\|[^|]*\|)?\s*")
_FLOW_KEYWORDS = {
    "subgraph", "end", "style", "classdef", "class", "click", "linkstyle", "direction",
    "flowchart", "graph", "accTitle", "accDescr",
}  # fmt: skip
_FLOW_ID = re.compile(r"^[A-Za-z0-9_][\w-]*$")
# États : déclarations et transitions (hors `[*]`).
_STATE_DECL = re.compile(r'^\s*state\s+(?:"(?P<label>[^"]*)"\s+as\s+)?(?P<name>[\w.-]+)')
_STATE_ARROW = re.compile(r"^\s*(?P<a>[\w.-]+|\[\*\])\s*-->\s*(?P<b>[\w.-]+|\[\*\])")
# Entités : une relation, dont les cardinalités (`||--o{`) portent des accolades.
_ER_REL = re.compile(
    r'^\s*(?P<a>[\w-]+|"[^"]+")\s*[|o}{]{1,2}(?:--|\.\.)[|o}{]{1,2}\s*(?P<b>[\w-]+|"[^"]+")'
)
_C4_LABEL = re.compile(r'^\s*\w+\(\s*(?P<alias>[\w.]+)\s*,\s*"(?P<label>[^"]*)"')


def sniff(path: str, raw: bytes) -> bool:
    """Un `.mmd` / `.mermaid` non vide (un fichier illisible est retenu, pour être
    signalé)."""
    if not path.lower().endswith(_SUFFIXES):
        return False
    try:
        return bool(raw.decode("utf-8-sig").strip())
    except UnicodeDecodeError:
        return True


class _Syntax(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _front_matter(lines: list[str]) -> tuple[dict[str, Any], int]:
    """Le bloc `---` de tête (lu en YAML) et l'indice de la première ligne qui le
    suit ; ({}, 0) sans bloc."""
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None or lines[first].strip() != "---":
        return {}, 0
    for number in range(first + 1, len(lines)):
        if lines[number].strip() == "---":
            try:
                data = yaml.safe_load("\n".join(lines[first + 1 : number]))
            except yaml.YAMLError:
                data = None
            return (data if isinstance(data, dict) else {}), number + 1
    raise _Syntax(f"line {first + 1}: '---' block never closed")


def _header(lines: list[str], start: int) -> tuple[int, str]:
    """(indice, texte) de la ligne d'en-tête : la première qui n'est ni vide ni un
    commentaire `%%` (directives `%%{…}%%` comprises)."""
    for number in range(start, len(lines)):
        text = lines[number].strip()
        if text and not text.startswith("%%"):
            return number, text
    raise _Syntax("no diagram type: the file has no Mermaid header")


def _kind(header: str, number: int) -> str:
    word = header.split()[0].rstrip(":;").lower()
    if word.startswith("flowchart"):
        word = "flowchart"
    kind = _HEADERS.get(word)
    if kind is None:
        raise _Syntax(f'line {number + 1}: unknown diagram type "{header.split()[0]}"')
    return kind


def _body(lines: list[str], header_index: int) -> list[tuple[int, str]]:
    """(numéro de ligne, texte) des lignes du corps, sans vides ni commentaires."""
    return [
        (number + 1, line)
        for number, line in enumerate(lines)
        if number > header_index and line.strip() and not line.strip().startswith("%%")
    ]


def _sequence(text: str, front_end: int) -> tuple[Participant, ...]:
    """Les participants d'un `sequenceDiagram`, lus par `urban_sequence.parse`. Le bloc
    `---` est blanchi (ses lignes restent, vides) : les numéros de ligne d'une erreur
    sont ceux du fichier."""
    lines = text.split("\n")
    blanked = "\n".join([""] * front_end + lines[front_end:])
    try:
        model = urban_sequence.parse(blanked)
    except urban_sequence.UrbanSequenceError as exc:
        where = f"line {exc.line}: " if exc.line else ""
        raise _Syntax(f"{where}{exc.message}") from None
    return tuple(
        Participant(
            str(p.get("id", "")),
            str(p.get("label") or p.get("id", "")),
            str(p.get("type") or "participant"),
        )
        for p in model.get("participants") or ()
        if isinstance(p, dict)
    )


def _flowchart(body: list[tuple[int, str]]) -> tuple[str, ...]:
    labels: dict[str, str] = {}
    order: list[str] = []
    depth: list[int] = []
    for number, line in body:
        text = line.strip()
        word = text.split()[0].lower() if text.split() else ""
        if word == "subgraph":
            depth.append(number)
            continue
        if word == "end":
            if not depth:
                raise _Syntax(f"line {number}: 'end' without 'subgraph'")
            depth.pop()
            continue
        if word in _FLOW_KEYWORDS:
            continue
        # Classes de style (`A:::chaud`) et texte des liens (`A -- oui --> B`) retirés.
        text = re.sub(r":::[\w-]+", "", text)
        text = re.sub(r"(--|==|-\.)\s+[^-=.>|]+?\s+(-->|==>|\.->)", r" \2 ", text)
        for found in _FLOW_NODE.finditer(text):
            node = found["id"]
            if node not in labels:
                labels[node] = unquote(found["label"]).strip() or node
                order.append(node)
        # Identifiants nus des liens (`A --> B`, `A & B --> C`).
        bare = _FLOW_NODE.sub(lambda m: m["id"], text)
        bare = re.sub(r"[\]\)\}]+", " ", bare)
        for part in _FLOW_LINK.split(bare):
            for token in part.split("&"):
                token = token.strip().rstrip(";")
                if _FLOW_ID.match(token) and token.lower() not in _FLOW_KEYWORDS:
                    if token not in labels:
                        labels[token] = token
                        order.append(token)
    if depth:
        raise _Syntax(f"line {depth[-1]}: 'subgraph' without 'end'")
    return dedup([labels[n] for n in order])


def _boxes(kind: str, body: list[tuple[int, str]], text: str, front_end: int) -> tuple[str, ...]:
    """Les classes d'un `classDiagram` ou les entités d'un `erDiagram`, lues par
    `urban_class.parse` — le parseur du composant `<urban-class>` qui dessine ces
    diagrammes : ce que la recherche trouve est ce que l'écran montre. Pour chaque boîte,
    son libellé, puis son identifiant s'il diffère (`class Client["Client final"]`). Le
    bloc `---` est blanchi (ses lignes restent, vides) : les numéros de ligne d'une erreur
    sont ceux du fichier."""
    if kind == KIND_ER:
        # Les cardinalités d'une relation (`||--o{`) ne sont pas des blocs.
        _check_braces([(n, line) for n, line in body if _ER_REL.match(line) is None])
    else:
        _check_braces(body)
    lines = text.split("\n")
    blanked = "\n".join([""] * front_end + lines[front_end:])
    try:
        model = urban_class.parse(blanked)
    except urban_class.UrbanClassError as exc:
        where = f"line {exc.line}: " if exc.line else ""
        raise _Syntax(f"{where}{exc.message}") from None
    names: list[str] = []
    for box in model.get("boxes") or ():
        if isinstance(box, dict):
            ident = str(box.get("id") or "")
            names += [str(box.get("label") or ident), ident]
    return dedup([name for name in names if name])


def _check_braces(body: list[tuple[int, str]]) -> None:
    numbers = [n for n, _ in body]
    problem = unbalanced([line for _, line in body])
    if problem is not None:
        # `unbalanced` compte les lignes du corps : on remet le numéro du fichier.
        index = int(problem.split(":", 1)[0].removeprefix("line ")) - 1
        raise _Syntax(f"line {numbers[index]}:{problem.split(':', 1)[1]}")


def _elements(kind: str, body: list[tuple[int, str]]) -> tuple[str, ...]:
    lines = [line for _, line in body]
    names: list[str] = []
    if kind == "flowchart":
        return _flowchart(body)
    if kind == "state":
        _check_braces(body)
        for line in lines:
            if (found := _STATE_DECL.match(line)) is not None:
                names.append(found["label"] or found["name"])
            elif (found := _STATE_ARROW.match(line)) is not None:
                names += [n for n in (found["a"], found["b"]) if n != "[*]"]
        return dedup(names)
    if kind == "c4":
        return dedup([(f["label"] or f["alias"]) for line in lines if (f := _C4_LABEL.match(line))])
    return ()


def _title(front: dict[str, Any], header: str, body: list[tuple[int, str]]) -> str:
    title = front.get("title")
    if isinstance(title, str | int | float) and str(title).strip():
        return str(title).strip()
    found = _HEADER_TITLE.search(header)
    if found is not None:
        return unquote(found["title"])
    for _number, line in body:
        found = _TITLE.match(line)
        if found is not None:
            return unquote(found["title"])
    return ""


def read_mermaid(path: str, text: str) -> list[Diagram]:
    """Le diagramme d'un fichier Mermaid (un seul par fichier). Une syntaxe invalide
    ne l'empêche pas d'être copié : son erreur l'accompagne."""
    del path  # le chemin ne change pas la lecture
    lines = text.split("\n")
    kind = KIND_OTHER
    front: dict[str, Any] = {}
    header = ""
    body: list[tuple[int, str]] = []
    try:
        front, front_end = _front_matter(lines)
        index, header = _header(lines, front_end)
        kind = _kind(header, index)
        body = _body(lines, index)
        participants = _sequence(text, front_end) if kind == KIND_SEQUENCE else ()
        if kind == KIND_SEQUENCE:
            elements: tuple[str, ...] = tuple(p.label for p in participants)
        elif kind in (KIND_CLASS, KIND_ER):
            elements = _boxes(kind, body, text, front_end)
        else:
            elements = _elements(kind, body)
    except _Syntax as exc:
        return [
            Diagram(
                text=text,
                line=1,
                kind=kind,
                title=_title(front, header, body),
                error=(CAUSE_SYNTAX, exc.detail),
            )
        ]
    return [
        Diagram(
            text=text,
            line=1,
            kind=kind,
            title=_title(front, header, body),
            elements=dedup(list(elements)),
            participants=participants,
        )
    ]


class MermaidParser(DiagramParser):
    """Plugin `mermaid` : un diagramme raw par fichier `.mmd` / `.mermaid`, collecte
    incrémentale."""

    id = MERMAID_PARSER_ID
    version = MERMAID_PARSER_VERSION
    label = "Diagrammes Mermaid"
    format = FORMAT_MERMAID
    patterns = _GLOBS

    def sniff(self, path: str, content: bytes) -> bool:
        return sniff(path, content)

    def read_text(self, path: str, text: str) -> list[Diagram]:
        return read_mermaid(path, text)
