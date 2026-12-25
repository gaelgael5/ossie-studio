"""Parseur `plantuml` : les diagrammes PlantUML d'une source Git (ticket docflow
ee2949c2). Socle commun : `parsers/diagrams.py`.

- **Fichiers reconnus** : `.puml`, `.plantuml`, `.pu`, `.iuml` qui contiennent au moins
  un bloc `@start…` ; un `.txt` dont la première ligne non vide commence par `@start…`
  (`@startuml`, `@startmindmap`, `@startgantt`…). Les autres sont ignorés en silence :
  une bibliothèque de procédures (C4-PlantUML…) n'a pas de bloc.
- **Un diagramme par bloc** `@startX … @endX` ; un bloc sans `@endX` est signalé
  (`diagram_unclosed`) et copié jusqu'à la fin du fichier.
- **Genre** : celui du mot qui suit `@start` (`mindmap`, `gantt`, `wbs`…) ; pour
  `@startuml`, la première ligne décisive du bloc (`participant` → séquence, `class` →
  classes, `[*]` → états, `:action;` → activité…).
- **Titre** : la ligne `title …` (ou le bloc `title … end title`).
- **Éléments nommés** : participants d'une séquence (déclarés, puis cités par un
  message), classes, composants, nœuds, cas d'utilisation, objets, entités, états,
  éléments C4 (leur libellé). Rien pour une activité, un gantt, une carte mentale.
- **`!include` local** (`!include`, `!include_many`, `!include_once`, `!includesub`) :
  le fichier cité est copié tel quel dans raw, sous `raw/plantuml-includes/<chemin dans
  la source>` (ticket docflow eb301079). Le lecteur du navigateur en a besoin pour
  dessiner le diagramme. Un include d'URL, de bibliothèque standard (`<C4/…>`) ou
  `!import` reste signalé (`external_import`) et n'est jamais suivi.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Generator
from dataclasses import dataclass, field, replace
from typing import Any

from ossie_studio import linear_re
from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_TRAITE,
    OutputAction,
    PluginContext,
    PluginError,
    PluginResult,
)
from ossie_studio.parsers.diagrams import (
    CAUSE_EXTERNAL_IMPORT,
    CAUSE_UNCLOSED,
    FORMAT_PLANTUML,
    KIND_CLASS,
    KIND_ER,
    KIND_OTHER,
    KIND_SEQUENCE,
    Diagram,
    DiagramParser,
    Participant,
    dedup,
    unquote,
)

PLANTUML_PARSER_ID = "plantuml"
# 1.1 : les fichiers inclus sont copiés (ticket eb301079). La version change pour que
# la collecte suivante relise toutes les sources, même inchangées.
PLANTUML_PARSER_VERSION = "1.1"
_SUFFIXES = (".puml", ".plantuml", ".pu", ".iuml")
_GLOBS = ("**/*.puml", "**/*.plantuml", "**/*.pu", "**/*.iuml", "**/*.txt")

_START = re.compile(r"^\s*@start([a-z0-9]+)\b", re.IGNORECASE)
_END = re.compile(r"^\s*@end([a-z0-9]+)\b", re.IGNORECASE)
# RE2, en temps linéaire : ce motif revient en arrière sur une ligne piégée (faille H6,
# ticket e4b892f0, voir `linear_re`).
_INCLUDE = linear_re.compile(
    r"^\s*!(?:include(?:_many|_once|url|sub)?|import)\s+(?P<target>.+?)\s*$", ignore_case=True
)
_TITLE = linear_re.compile(r"^\s*title\s*:?\s+(?P<title>\S.*?)\s*$", ignore_case=True)
_TITLE_OPEN = re.compile(r"^\s*title\s*$", re.IGNORECASE)
_TITLE_CLOSE = re.compile(r"^\s*end\s*title\s*$", re.IGNORECASE)

# Le mot qui suit `@start` → genre (hors `uml`, lu dans le contenu).
_START_KINDS = {
    "mindmap": "mindmap",
    "gantt": "gantt",
    "wbs": "wbs",
    "salt": "salt",
    "json": "json",
    "yaml": "yaml",
    "ditaa": "ditaa",
    "dot": "dot",
    "regex": "regex",
    "ebnf": "ebnf",
    "chen": KIND_ER,
    "chronology": "chronology",
    "files": "files",
    "git": "git",
    "nwdiag": "network",
}

_SEQUENCE_KEYWORDS = "participant|actor|boundary|control|entity|database|collections|queue"
_DECLARATION = linear_re.compile(
    rf"^\s*(?P<kw>{_SEQUENCE_KEYWORDS})\s+(?P<rest>.+?)\s*$", ignore_case=True
)
_NAME = r'"[^"]+"|\[[^\]]+\]|[^\s"\[{<#]+'
_AS = re.compile(rf"^(?P<left>{_NAME})(?:\s+as\s+(?P<right>{_NAME}))?", re.IGNORECASE)
# RE2 (faille H6) : `[-.]+` puis `[-.]*`, et les espaces de part et d'autre, revenaient
# en arrière sur une ligne faite de tirets ou d'espaces. `\w` de RE2 est ASCII : les
# noms gardent leurs lettres accentuées par `\p{L}\p{N}_`.
_WORD = r"\p{L}\p{N}_"
_MESSAGE = linear_re.compile(
    rf'^\s*(?P<a>"[^"]+"|[{_WORD}.@$]+)\s*'
    r"(?P<arrow>[<ox/\\]*[-.]+(?:\[[^\]]*\])?[-.]*[>ox/\\]*)\s*"
    rf'(?P<b>"[^"]+"|[{_WORD}.@$]+)\s*(?:[+\-*!]{{0,2}})\s*(?::.*)?$'
)

# Lignes décisives du genre d'un `@startuml`, dans l'ordre où on les essaie sur chaque
# ligne ; la première ligne qui en satisfait une donne le genre.
_C4 = re.compile(
    r"^(Person|System|SystemDb|SystemQueue|Container|ContainerDb|ContainerQueue|Component"
    r"|ComponentDb|ComponentQueue|Rel|BiRel|Boundary|System_Boundary|Container_Boundary"
    r"|Enterprise_Boundary|Deployment_Node|Node)(?:_Ext|_[UDLR]|_Up|_Down|_Left|_Right|_Back)?"
    r"\s*\("
)
# Chaque motif est un motif `re` ou RE2 (`linear_re`).
_UML_RULES: tuple[tuple[Any, str], ...] = (
    (_C4, "c4"),
    (re.compile(r"^(participant|boundary|control|collections|queue)\s", re.I), KIND_SEQUENCE),
    (re.compile(r"^(activate|deactivate|autonumber|ref\s+over)\b", re.I), KIND_SEQUENCE),
    # Les blocs d'une séquence : ces mots ne commencent aucune ligne d'un diagramme d'activité.
    (re.compile(r"^(alt|opt|loop|par|critical)\b", re.I), KIND_SEQUENCE),
    # `end` seul n'est PAS une preuve d'activité : il ferme aussi les blocs `alt`, `loop`, `opt`…
    # d'une séquence. Le compter classait en activité une séquence qui ouvre un bloc avant tout
    # `activate` (Gael, 13/12/2026 : « un document PUML ne s'affiche pas correctement dans les
    # RAW ») ; une activité a toujours une autre ligne décisive (`start`, `:action;`, `if`…).
    (re.compile(r"^(start|stop|detach|kill|endif|endwhile)\s*$", re.I), "activity"),
    (re.compile(r"^:[^:].*(;|\||<|>|/|\]|})\s*$"), "activity"),
    (
        re.compile(r"^(if\s*\(.*\)\s*then|while\s*\(|repeat\s*$|fork\s*$|partition\s)", re.I),
        "activity",
    ),
    (re.compile(r"^\(\*\)"), "activity"),
    (re.compile(r"^\[\*\]|^state\s", re.I), "state"),
    (
        re.compile(
            r"^(abstract\s+class|abstract|class|interface|enum|annotation|protocol|struct"
            r"|exception|metaclass|stereotype)\s+\S",
            re.I,
        ),
        KIND_CLASS,
    ),
    # RE2 : ce motif revient en arrière sur une ligne piégée (ticket 4c75c5fa).
    (linear_re.compile(r"^entity\s+.*\{\s*$", ignore_case=True, text_classes=True), KIND_ER),
    (re.compile(r"^(usecase\s|\([^)*]+\)|:[^:]+:)", re.I), "usecase"),
    (re.compile(r"^(component\s|\[[^\]*]+\])", re.I), "component"),
    (re.compile(r"^(object|map)\s", re.I), "object"),
    (re.compile(r"^(robust|concise|clock|binary)\s", re.I), "timing"),
    (
        re.compile(
            r"^(node|artifact|cloud|frame|folder|rectangle|storage|card|stack|agent|hexagon"
            r"|package)\s",
            re.I,
        ),
        "deployment",
    ),
    (re.compile(r"^nwdiag\b", re.I), "network"),
    (re.compile(r"^archimate\b", re.I), "archimate"),
)
# Déclarations qui nomment un élément, par genre.
_DECLARED: dict[str, str] = {
    KIND_CLASS: (
        r"abstract\s+class|abstract|class|interface|enum|annotation|protocol|struct|exception"
    ),
    "component": r"component|interface|database|queue|node|cloud|artifact|package",
    "deployment": (
        r"node|artifact|cloud|frame|folder|rectangle|storage|card|stack|agent|hexagon|package"
        r"|database|queue|component|file|actor|person"
    ),
    "usecase": r"actor|usecase",
    "object": r"object|map",
    KIND_ER: r"entity",
    "state": r"state",
    "timing": r"robust|concise|clock|binary",
}
_BRACKETED = re.compile(r"\[([^\]\[*]+)\]")
_PARENS = re.compile(r"(?<![\w)])\(([^()*]+)\)")
_STATE_ARROW = linear_re.compile(
    rf"^\s*(?P<a>[{_WORD}.]+|\[\*\])\s*-+[^>]*>\s*(?P<b>[{_WORD}.]+|\[\*\])"
)
_C4_LABEL = re.compile(r'^\w+\(\s*(?P<alias>[\w.]+)\s*,\s*"(?P<label>[^"]*)"')


def sniff(path: str, raw: bytes) -> bool:
    """Le fichier est-il un diagramme PlantUML ? Un `.puml` (et ses semblables) qui
    contient un bloc `@start…`, un `.txt` qui commence par un bloc."""
    lower = path.lower()
    if not lower.endswith((*_SUFFIXES, ".txt")):
        return False
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Un `.puml` illisible est retenu, pour être signalé ; un `.txt`, ignoré.
        return lower.endswith(_SUFFIXES)
    if lower.endswith(".txt"):
        first = next((line for line in text.splitlines() if line.strip()), "")
        return _START.match(first) is not None
    return any(_START.match(line) for line in text.splitlines())


def _strip_comments(lines: list[str]) -> list[str]:
    """Les lignes du bloc sans commentaires (`'…` et `/' … '/`), vides retirées."""
    out: list[str] = []
    in_block = False
    for line in lines:
        text = line.strip()
        if in_block:
            if "'/" in text:
                in_block = False
                text = text.split("'/", 1)[1].strip()
            else:
                continue
        if text.startswith("/'"):
            if "'/" not in text[2:]:
                in_block = True
                continue
            text = text.split("'/", 1)[1].strip()
        if not text or text.startswith("'"):
            continue
        out.append(text)
    return out


def _title(lines: list[str]) -> str:
    for number, line in enumerate(lines):
        found = _TITLE.match(line)
        if found is not None:
            return unquote(found["title"])
        if _TITLE_OPEN.match(line):
            body = []
            for other in lines[number + 1 :]:
                if _TITLE_CLOSE.match(other):
                    break
                body.append(other.strip())
            return " ".join(b for b in body if b)
    return ""


def _uml_kind(lines: list[str], imports: list[str]) -> str:
    if any("c4" in target.lower() for target in imports):
        return "c4"
    for line in lines:
        for pattern, kind in _UML_RULES:
            if pattern.match(line):
                return kind
    # Sans ligne décisive : des messages entre participants font une séquence.
    for line in lines:
        found = _MESSAGE.match(line)
        if found is not None and (">" in found["arrow"] or "<" in found["arrow"]):
            return KIND_SEQUENCE
    if any(_DECLARATION.match(line) for line in lines):
        return KIND_SEQUENCE
    return KIND_OTHER


def _named(rest: str) -> tuple[str, str]:
    """(alias, libellé) de ce qui suit un mot-clé de déclaration : `"Long" as L`,
    `L as "Long"`, `Alice`, `[Composant] as C`."""
    found = _AS.match(rest.strip())
    if found is None:
        name = unquote(rest.strip())
        return name, name
    left, right = found["left"], found["right"]
    left_label = unquote(left.strip("[]")) if left.startswith("[") else unquote(left)
    if right is None:
        return left_label, left_label
    right_label = unquote(right.strip("[]")) if right.startswith("[") else unquote(right)
    if right.startswith(('"', "[")) and not left.startswith(('"', "[")):
        return left_label, right_label  # L as "Long"
    return right_label, left_label  # "Long" as L, Alice as A


def _participants(lines: list[str]) -> tuple[Participant, ...]:
    declared: dict[str, Participant] = {}
    for line in lines:
        found = _DECLARATION.match(line)
        if found is None:
            continue
        alias, label = _named(found["rest"])
        if alias and alias not in declared:
            declared[alias] = Participant(alias, label, found["kw"].lower())
    for line in lines:
        found = _MESSAGE.match(line)
        if found is None or not (">" in found["arrow"] or "<" in found["arrow"]):
            continue
        for side in (found["a"], found["b"]):
            name = unquote(side)
            if name and name not in declared:
                declared[name] = Participant(name, name, "participant")
    return tuple(declared.values())


def _declared(kind: str, lines: list[str]) -> list[str]:
    keywords = _DECLARED.get(kind)
    names: list[str] = []
    if keywords:
        pattern = linear_re.compile(
            rf"^(?:{keywords})\s+(?P<rest>.+?)\s*\{{?\s*$", ignore_case=True
        )
        for line in lines:
            found = pattern.match(line)
            if found is not None:
                names.append(_named(found["rest"])[1])
    return names


def _elements(kind: str, lines: list[str]) -> tuple[str, ...]:
    if kind == "c4":
        return dedup([(f["label"] or f["alias"]) for line in lines if (f := _C4_LABEL.match(line))])
    names = _declared(kind, lines)
    if kind in ("component", "deployment"):
        names += [m.strip() for line in lines for m in _BRACKETED.findall(line)]
    if kind == "usecase":
        names += [m.strip() for line in lines for m in _PARENS.findall(line)]
        names += [
            m.strip() for line in lines for m in re.findall(r"(?<!:):([^:\s][^:]*):(?!:)", line)
        ]
    if kind == "state":
        for line in lines:
            found = _STATE_ARROW.match(line)
            if found is not None:
                names += [n for n in (found["a"], found["b"]) if n != "[*]"]
    return dedup(names)


def _analyze(block_lines: list[str], start_word: str, line: int, text: str) -> Diagram:
    body = _strip_comments(block_lines[1:])
    if body and _END.match(body[-1]):
        body = body[:-1]
    imports = [m["target"] for raw in body if (m := _INCLUDE.match(raw))]
    word = start_word.lower()
    kind = _uml_kind(body, imports) if word == "uml" else _START_KINDS.get(word, KIND_OTHER)
    participants = _participants(body) if kind == KIND_SEQUENCE else ()
    elements = (
        tuple(p.label for p in participants) if kind == KIND_SEQUENCE else _elements(kind, body)
    )
    return Diagram(
        text=text,
        line=line,
        kind=kind,
        title=_title(body),
        elements=dedup(list(elements)),
        participants=participants,
        imports=tuple(dict.fromkeys(imports)),
    )


def read_plantuml(path: str, text: str) -> list[Diagram]:
    """Les diagrammes d'un fichier PlantUML : un par bloc `@startX … @endX`, dans
    l'ordre du fichier. Un bloc qui ne se ferme pas (fin du fichier, ou un autre
    `@start` avant son `@end`) est signalé et garde le texte jusqu'à la coupure."""
    del path  # le chemin ne change pas la lecture
    lines = text.splitlines(keepends=True)
    out: list[Diagram] = []
    start: int | None = None
    word = ""

    def close(end: int, *, closed: bool) -> None:
        assert start is not None
        chunk = lines[start:end]
        found = _analyze([c.rstrip("\r\n") for c in chunk], word, start + 1, "".join(chunk))
        if not closed:
            detail = f"line {start + 1}: @start{word} without @end{word}"
            found = replace(found, error=(CAUSE_UNCLOSED, detail))
        out.append(found)

    for number, line in enumerate(lines):
        opened = _START.match(line)
        if opened is not None:
            if start is not None:
                close(number, closed=False)
            start, word = number, opened.group(1)
            continue
        ended = _END.match(line)
        if ended is not None and start is not None and ended.group(1).lower() == word.lower():
            close(number + 1, closed=True)
            start = None
    if start is not None:
        close(len(lines), closed=False)
    return out


# --- Fichiers inclus (ticket docflow eb301079) --------------------------------------------

# Décision de Gael, 14/12/2026 (étude 9b17aa42, question 4) : les fichiers inclus sont
# collectés. Le moteur PlantUML du navigateur n'a pas de système de fichiers : il demande
# chaque `!include` local à l'hôte, qui le lit ici.
INCLUDES_DIR = "plantuml-includes"
CAUSE_INCLUDE_MISSING = "include_missing"
CAUSE_INCLUDE_OUTSIDE = "include_outside_source"
# Le moteur redessine au plus 20 fois pour résoudre des inclusions en chaîne : au-delà,
# il ne dessinerait pas, une copie de plus ne servirait à rien.
MAX_INCLUDE_DEPTH = 20

# `!includeurl` vise toujours une URL, `!import` une archive : ni l'un ni l'autre n'est un
# fichier de la source à copier. Ils restent dans `_INCLUDE` (avertissement).
# RE2, en temps linéaire : ce motif revient en arrière sur une ligne piégée (faille H6,
# ticket e4b892f0, voir `linear_re`).
_LOCAL_INCLUDE = linear_re.compile(
    r"^\s*!(?:include|include_many|include_once|includesub)\s+(?P<target>.+?)\s*$",
    ignore_case=True,
)
_URL = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_DRIVE = re.compile(r"^[a-z]:[\\/]", re.IGNORECASE)


def include_target(written: str) -> str | None:
    """Le fichier local que cite la cible d'un `!include` telle qu'écrite, sans son
    sélecteur (`fichier!1`, `fichier!PARTIE`) ni ses guillemets ; None pour une URL, une
    bibliothèque standard (`<C4/C4_Container>`) ou un chemin calculé (`$DOSSIER/x.iuml`,
    `%dirpath()`), qu'on ne peut pas lire sans exécuter le préprocesseur."""
    target = unquote(written.strip())
    if not target or target.startswith("<") or _URL.match(target):
        return None
    if "$" in target or "%" in target:
        return None
    return target.split("!", 1)[0].strip() or None


def resolve_include(including: str, target: str) -> str | None:
    """Le chemin, dans la source, de `target` cité par le fichier `including` (relatif à
    son dossier, comme PlantUML) ; None s'il sort de la source : chemin absolu, lecteur
    Windows, ou `..` qui remonte au-dessus de la racine. Un tel chemin n'est jamais lu,
    pour qu'un diagramme ne fasse pas copier un fichier hors de la source."""
    target = target.replace("\\", "/")
    if target.startswith("/") or _DRIVE.match(target):
        return None
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(including), target))
    if joined == ".." or joined.startswith("../") or joined.startswith("/"):
        return None
    return joined


def local_includes(text: str) -> list[str]:
    """Les cibles locales des `!include` d'un texte PlantUML, dans l'ordre, sans doublon
    (commentaires ignorés)."""
    found = []
    for line in _strip_comments(text.splitlines()):
        matched = _LOCAL_INCLUDE.match(line)
        if matched is not None and (target := include_target(matched["target"])) is not None:
            found.append(target)
    return list(dict.fromkeys(found))


@dataclass
class IncludeClosure:
    """Les fichiers qu'un diagramme inclut, de proche en proche : `files` (chemin dans la
    source → texte intégral), `missing` (chemin attendu, fichier qui le cite) et
    `outside` (cible telle qu'écrite, fichier qui la cite) pour un chemin hors de la
    source."""

    files: dict[str, str] = field(default_factory=dict)
    missing: list[tuple[str, str]] = field(default_factory=list)
    outside: list[tuple[str, str]] = field(default_factory=list)


# Le parcours rend, à chaque niveau, les chemins à lire, et reçoit leurs textes (absents
# du dictionnaire : introuvables). La collecte lit dans la source, la lecture de l'API
# dans raw, en base et par lots : un seul parcours pour les deux, donc une seule règle.
IncludeWalk = Generator[list[str], dict[str, str], IncludeClosure]


def walk_includes(origin: str, text: str) -> IncludeWalk:
    """Parcourt les inclusions du diagramme `text` du fichier `origin`, en largeur,
    jusqu'à `MAX_INCLUDE_DEPTH` niveaux. Un fichier déjà vu n'est pas relu : un cycle
    (A inclut B qui inclut A) s'arrête. Le fichier d'origine peut être inclus à son tour
    (B inclut A) : il est alors copié entier, comme un autre."""
    closure = IncludeClosure()
    seen: set[str] = set()
    level = [(origin, text)]
    for _depth in range(MAX_INCLUDE_DEPTH):
        wanted: list[tuple[str, str]] = []  # (chemin résolu, fichier qui le cite)
        for including, body in level:
            for target in local_includes(body):
                resolved = resolve_include(including, target)
                if resolved is None:
                    closure.outside.append((target, including))
                elif resolved not in seen:
                    seen.add(resolved)
                    wanted.append((resolved, including))
        if not wanted:
            break
        texts = yield [path for path, _by in wanted]
        level = []
        for path, by in wanted:
            if path in texts:
                closure.files[path] = texts[path]
                level.append((path, texts[path]))
            else:
                closure.missing.append((path, by))
    return closure


def include_closure(origin: str, text: str, read: Callable[[str], str | None]) -> IncludeClosure:
    """`walk_includes` mené avec une lecture synchrone (`read` : None si absent)."""
    walk = walk_includes(origin, text)
    try:
        wanted = next(walk)
        while True:
            texts = {p: t for p in wanted if (t := read(p)) is not None}
            wanted = walk.send(texts)
    except StopIteration as done:
        closure: IncludeClosure = done.value
        return closure


def _decoded(context: PluginContext, path: str) -> str | None:
    data = context.contents.get(path)
    if data is None:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _include_errors(source: str, closure: IncludeClosure) -> list[PluginError]:
    """Les erreurs de collecte du diagramme `source` : un fichier inclus absent (avec le
    chemin attendu, et qui le cite s'il ne s'agit pas du diagramme lui-même), une cible
    hors de la source. Non bloquantes : le diagramme est copié quand même."""
    out = []
    for path, by in closure.missing:
        detail = path if by == source else f"{path} (!include in {by})"
        out.append(PluginError(source=source, cause=CAUSE_INCLUDE_MISSING, detail=detail))
    for target, by in closure.outside:
        detail = target if by == source else f"{target} (!include in {by})"
        out.append(PluginError(source=source, cause=CAUSE_INCLUDE_OUTSIDE, detail=detail))
    return out


def add_includes(
    context: PluginContext, result: PluginResult, claims: Callable[[str, bytes], bool]
) -> None:
    """Complète la collecte des diagrammes : copie les fichiers inclus, signale les
    absents, retire les copies qui ne sont plus citées.

    Calculé à chaque collecte, pour tous les diagrammes, relus ou non : un `.iuml` sans
    bloc `@start` n'est le fichier d'aucun diagramme, la collecte incrémentale ne
    verrait pas qu'il a changé. Seuls les fichiers cités sont copiés, jamais tous les
    `.iuml` de la source. Le parseur ne voit que les fichiers de ses motifs (`.puml`,
    `.iuml`, `.txt`…) : un fichier inclus d'une autre extension est signalé absent."""
    copies: dict[str, str] = {}
    errors: list[PluginError] = []
    local: dict[str, set[str]] = {}  # diagramme → cibles locales (pour les avertissements)
    for file in context.files:
        text = _decoded(context, file.path)
        if text is None or not claims(file.path, context.contents[file.path]):
            continue
        found: list[PluginError] = []
        for diagram in read_plantuml(file.path, text):
            if not diagram.copied:
                continue
            local.setdefault(file.path, set()).update(local_includes(diagram.text))
            closure = include_closure(file.path, diagram.text, lambda p: _decoded(context, p))
            copies.update(closure.files)
            found += [e for e in _include_errors(file.path, closure) if e not in found]
        if found:
            errors += found
            result.statuses[file.path] = STATUT_ERREUR
    for path in copies:
        result.statuses.setdefault(path, STATUT_TRAITE)
    result.errors.extend(errors)
    # Un include local est maintenant suivi : il ne reste un avertissement « non suivi »
    # que pour une URL, une bibliothèque standard ou un chemin calculé.
    result.notes = [
        n
        for n in result.notes
        if not (
            n.cause == CAUSE_EXTERNAL_IMPORT
            and include_target(n.detail) in local.get(n.source, set())
        )
    ]
    produced = {f"{INCLUDES_DIR}/{path}": text for path, text in copies.items()}
    for dest, text in sorted(produced.items()):
        if context.raw.read_output(dest) != text:
            result.writes.append(OutputAction(path=dest, content=text))
    prefix = f"{INCLUDES_DIR}/"
    for dest in sorted(context.raw.list_outputs()):
        if dest.startswith(prefix) and dest not in produced:
            result.deletes.append(dest)


class PlantUmlParser(DiagramParser):
    """Plugin `plantuml` : diagrammes PlantUML reconnus par leur extension et leur
    contenu, un diagramme raw par bloc, collecte incrémentale ; les fichiers inclus
    copiés à côté (`add_includes`)."""

    id = PLANTUML_PARSER_ID
    version = PLANTUML_PARSER_VERSION
    label = "Diagrammes PlantUML"
    format = FORMAT_PLANTUML
    patterns = _GLOBS

    def sniff(self, path: str, content: bytes) -> bool:
        return sniff(path, content)

    def read_text(self, path: str, text: str) -> list[Diagram]:
        return read_plantuml(path, text)

    def run(self, context: PluginContext) -> PluginResult:
        result = super().run(context)
        add_includes(context, result, self.claims)
        return result
