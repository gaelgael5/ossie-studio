"""Parseur `mermaid` : les diagrammes Mermaid d'une source Git (ticket docflow
ee2949c2). Socle commun : `parsers/diagrams.py`.

- **Fichiers reconnus** : `.mmd`, `.mermaid` (non vides) ; un fichier = un diagramme.
- **Blocs d'un Markdown** (ticket 945275bd) : chaque bloc ` ```mermaid ` d'un `.md` ou
  `.markdown` est un diagramme, copié sous `raw/diagrams/<fichier>/<rang>.mmd`, lu comme
  un `.mmd`. Le parseur `markdown` recopie toujours le document, bloc compris, sans
  changement : les deux lisent le même fichier du dépôt, jamais la sortie l'un de
  l'autre. Clôtures ` ``` ` ou `~~~` (au moins trois, fermées par la même, au moins
  aussi longue), mot `mermaid` sans la casse, bloc indenté (dans une liste). Un bloc
  montré à l'intérieur d'un autre bloc de code n'est pas un diagramme. Un bloc vide est
  ignoré et ne compte pas dans le rang. Un bloc non fermé est signalé
  (`diagram_unclosed`, avec sa ligne) sans être copié ; les blocs d'avant le sont.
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
from dataclasses import dataclass, replace
from typing import Any

import urban_class
import urban_sequence
import yaml

from ossie_studio import linear_re
from ossie_studio.parsers import yaml_shape
from ossie_studio.parsers.diagrams import (
    CAUSE_SYNTAX,
    CAUSE_UNCLOSED,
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
# 1.2 : blocs Mermaid des fichiers Markdown (ticket 945275bd), toutes les sources relues.
MERMAID_PARSER_VERSION = "1.2"
_SUFFIXES = (".mmd", ".mermaid")
_GLOBS = ("**/*.mmd", "**/*.mermaid")
_MARKDOWN_SUFFIXES = (".md", ".markdown")
# Fichiers du parseur `markdown` : lus aussi, pour leurs blocs (voir `shared_patterns`).
_MARKDOWN_GLOBS = ("**/*.md", "**/*.markdown")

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
# RE2, en temps linéaire : ce motif revient en arrière sur une ligne piégée (faille H6,
# ticket e4b892f0, voir `linear_re`).
_TITLE = linear_re.compile(r"^\s*title\s*:?\s+(?P<title>\S.*?)\s*$", ignore_case=True)
_HEADER_TITLE = linear_re.compile(r"\btitle\s+(?P<title>\S.*?)\s*$", ignore_case=True)

# Flowchart : un nœud et son libellé (`A[Libellé]`, `B(…)`, `C{…}`, `D((…))`…), les
# liens entre identifiants.
_FLOW_SHAPE_OPEN = r"\(\(\(|\[\[|\[\(|\(\[|\(\(|\[/|\[\\|\{\{|\[|\(|\{|>"
_FLOW_NODE = re.compile(
    rf'(?<![\w-])(?P<id>[A-Za-z0-9_][\w-]*)\s*(?:{_FLOW_SHAPE_OPEN})\s*(?P<label>"[^"]*"|[^\]\)\}}|"]+)'
)
# Pas d'espaces en tête : chaque position d'une longue suite d'espaces sans flèche y
# commençait un essai (temps quadratique, faille H6) ; les morceaux sont nettoyés ensuite.
_FLOW_LINK = re.compile(r"(?:<|x|o)?(?:-{2,}|={2,}|-\.+-?|~{3,})(?:>|x|o)?\s*(?:\|[^|]*\|)?\s*")
# Le texte d'un lien (`A -- oui --> B`). RE2 : un texte fait d'espaces sans flèche de fin
# faisait revenir `re` en arrière (faille H6).
_LINK_TEXT = linear_re.compile(r"(--|==|-\.)\s+[^-=.>|]+?\s+(-->|==>|\.->)")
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


def is_markdown(path: str) -> bool:
    return path.lower().endswith(_MARKDOWN_SUFFIXES)


def sniff(path: str, raw: bytes) -> bool:
    """Un `.mmd` / `.mermaid` non vide (un fichier illisible est retenu, pour être
    signalé) ; un Markdown qui porte au moins un bloc Mermaid non vide ou non fermé (un
    Markdown illisible reste au seul parseur `markdown`)."""
    lowered = path.lower()
    if lowered.endswith(_MARKDOWN_SUFFIXES):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False
        return any(not b.closed or b.text.strip() for b in markdown_blocks(text))
    if not lowered.endswith(_SUFFIXES):
        return False
    try:
        return bool(raw.decode("utf-8-sig").strip())
    except UnicodeDecodeError:
        return True


# --- Blocs Mermaid d'un Markdown (ticket 945275bd) -----------------------------------------

# Ouverture d'un bloc de code : indentation (et, au plus, un marqueur de liste sur la même
# ligne), au moins trois ` ou ~, puis l'info dont le premier mot est le langage.
_FENCE_OPEN = re.compile(
    r"^(?P<indent>[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?)(?P<fence>`{3,}|~{3,})(?P<info>.*)$"
)


@dataclass(frozen=True)
class MarkdownBlock:
    """Un bloc ` ```mermaid ` : la ligne de son ouverture (à partir de 1), son texte
    (sans les clôtures ni l'indentation du bloc) et s'il est fermé."""

    line: int
    text: str
    closed: bool


@dataclass
class _Open:
    char: str
    length: int
    width: int
    mermaid: bool
    line: int
    content: list[str]


def _closes(line: str, block: _Open) -> bool:
    """La ligne ferme-t-elle le bloc : la même clôture, au moins aussi longue, seule."""
    bare = line.strip()
    return len(bare) >= block.length and bare == block.char * len(bare)


def _dedent(line: str, width: int) -> str:
    """La ligne sans l'indentation du bloc (au plus `width` espaces, une tabulation en
    valant quatre)."""
    removed = 0
    index = 0
    while index < len(line) and removed < width and line[index] in " \t":
        removed += 4 - removed % 4 if line[index] == "\t" else 1
        index += 1
    return line[index:]


def markdown_blocks(text: str) -> list[MarkdownBlock]:
    """Les blocs Mermaid d'un texte Markdown, dans l'ordre. Les autres blocs de code
    sont suivis pour ne pas lire ce qu'ils montrent (un exemple ` ```mermaid ` dans un
    bloc ` ```` `)."""
    if "mermaid" not in text.lower():
        return []
    blocks: list[MarkdownBlock] = []
    current: _Open | None = None
    for number, line in enumerate(text.splitlines(keepends=True), start=1):
        bare = line.rstrip("\r\n")
        if current is None:
            found = _FENCE_OPEN.match(bare)
            if found is None:
                continue
            fence, info = found["fence"], found["info"]
            if fence[0] == "`" and "`" in info:
                continue  # code en ligne, pas un bloc
            words = info.split()
            current = _Open(
                char=fence[0],
                length=len(fence),
                width=len(found["indent"].expandtabs(4)),
                mermaid=bool(words) and words[0].lower() == "mermaid",
                line=number,
                content=[],
            )
            continue
        if _closes(bare, current):
            if current.mermaid:
                blocks.append(MarkdownBlock(current.line, "".join(current.content), True))
            current = None
            continue
        if current.mermaid:
            current.content.append(_dedent(line, current.width))
    if current is not None and current.mermaid:
        blocks.append(MarkdownBlock(current.line, "".join(current.content), False))
    return blocks


_DETAIL_LINE = re.compile(r"^line (?P<line>\d+)\b")


def _in_file(detail: str, offset: int) -> str:
    """La précision d'une erreur lue dans un bloc, avec la ligne dans le fichier."""
    return _DETAIL_LINE.sub(lambda m: f"line {int(m['line']) + offset}", detail, count=1)


def read_markdown(path: str, text: str) -> list[Diagram]:
    """Les diagrammes des blocs Mermaid d'un Markdown, chacun lu comme un `.mmd`. Un
    bloc vide est ignoré (il ne compte pas dans le rang) ; un bloc non fermé — le
    dernier, puisqu'il court jusqu'à la fin — est signalé sans être copié."""
    out: list[Diagram] = []
    for block in markdown_blocks(text):
        if not block.closed:
            detail = f"line {block.line}: ```mermaid block never closed"
            out.append(
                Diagram(
                    text=block.text,
                    line=block.line,
                    kind=KIND_OTHER,
                    error=(CAUSE_UNCLOSED, detail),
                    copied=False,
                )
            )
            continue
        if not block.text.strip():
            continue
        found = read_mermaid(path, block.text)[0]
        error = found.error and (found.error[0], _in_file(found.error[1], block.line))
        out.append(replace(found, line=block.line + 1, error=error or None))
    return out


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
                data = yaml_shape.safe_load("\n".join(lines[first + 1 : number]))
            except yaml.YAMLError:
                data = None
            except yaml_shape.YamlShapeError as exc:
                # Faille H6 (ticket e4b892f0) : une « bombe » d'ancres ou de fusions `<<`
                # met le fichier en erreur, avant que ses valeurs soient construites.
                raise _Syntax(f"line {first + 1}: front matter: {exc.detail}") from None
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
        text = _LINK_TEXT.sub(r" \2 ", text)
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
    """Plugin `mermaid` : un diagramme raw par fichier `.mmd` / `.mermaid`, et un par
    bloc Mermaid d'un Markdown ; collecte incrémentale."""

    id = MERMAID_PARSER_ID
    version = MERMAID_PARSER_VERSION
    label = "Diagrammes Mermaid"
    format = FORMAT_MERMAID
    patterns = (*_GLOBS, *_MARKDOWN_GLOBS)
    shared_patterns = _MARKDOWN_GLOBS

    def sniff(self, path: str, content: bytes) -> bool:
        return sniff(path, content)

    def read_text(self, path: str, text: str) -> list[Diagram]:
        if is_markdown(path):
            return read_markdown(path, text)
        return read_mermaid(path, text)

    def reread(self, path: str) -> bool:
        # Un bloc non fermé n'a pas de copie d'où relire son erreur.
        return is_markdown(path)
