"""Lire un fichier d'import (CSV ou JSON), en détecter les chemins, et essayer
un template JSLT dessus (epic « Référentiels », ticket « Onglet Imports »).

**Une ligne = une valeur** (Gael, 24 novembre) : chaque ligne d'un CSV, ou chaque
élément d'un fichier JSON qui est un tableau, passe dans le template, qui rend
une valeur du référentiel. Un fichier JSON qui est un objet compte pour une
ligne. Une erreur se rattache ainsi à la ligne du fichier (et, si le moteur la
donne, à la ligne du template).

L'essai ne modifie rien : il compte les valeurs nouvelles, modifiées,
inchangées et en erreur par rapport aux valeurs actuelles (comparées par la
clé), et liste les différences.

**Fusion seulement, et stratégie de suppression** (ticket 6d36073b) : un import
corrige les éléments existants qui diffèrent et ajoute ceux qui manquent ; les
éléments absents du fichier sont supprimés ou gardés selon la stratégie de
l'import (`declaration.KEEP`, `CREATED`, `ALL`, voir `deletion_plan`). Un élément à
supprimer mais **encore utilisé** dans l'état final (la cible le dit, `in_use`)
est gardé, et le reste de l'import s'applique.

**Lignes taguées** (ticket 43478978) : la cible peut taguer un élément valide sans le
refuser (`tags`, par exemple une valeur absente du référentiel lié). Gael : « taguer
la ligne et laisser l'utilisateur la refuser ». Une ligne refusée par la personne
(`refused`, désignée par sa place dans le fichier) n'est pas écrite ; elle n'est pas
non plus absente du fichier : la stratégie de suppression ne la touche pas.

**Import partiel** (ticket e55c6b19, Gael 29/11 : « ça refuse d'importer les lignes
qui sont correctes, fais en sorte que ça les accepte ») : l'import n'est plus en tout
ou rien. Les lignes valides sont écrites, celles en erreur écartées et listées. Seuls
un template illisible ou un fichier sans aucune ligne valide refusent l'import. Une
ligne en erreur ne fait jamais supprimer l'élément qu'elle visait (`KEPT_IN_ERROR`).
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable, Hashable, Set
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

import openpyxl
from urban_json import FunctionRegistry

from ossie_studio import jslt_sandbox
from ossie_studio.imports.declaration import (
    ALL,
    CREATED,
    KEEP,
    ImportDeclaration,
    valid_separator,
)
from ossie_studio.imports.jslt_engine import (
    EvaluationError,
    TemplateSyntaxError,
    UnknownFunctionError,
    UnsupportedConstructError,
    compile_template,
)
from ossie_studio.imports.target import ImportTarget, ItemProblem

PREVIEW_ROWS = 20
MAX_PATHS = 200
MAX_DEPTH = 6
PATH_SAMPLE = 50
DIFF_MAX = 200
# Nœuds évalués au plus par ligne : le langage n'a pas de boucle, mais un
# document énorme ferait tourner un template sans fin visible.
BUDGET = 100_000
# Lignes envoyées ensemble au processus d'évaluation (ticket f285aac7), et délai d'un lot :
# une ligne coûte au plus BUDGET nœuds (de l'ordre de 0,2 s), un lot ordinaire quelques
# millisecondes. Une évaluation dans un fil ne fige plus le serveur : le délai peut être
# large sans gêner les autres personnes.
IMPORT_CHUNK = 200
IMPORT_CHUNK_SECONDS = 60.0
ROOT = "$"

# Bornes d'un classeur xlsx lu (ticket 2efcb691, bombe xlsx). Un fichier de quelques Ko
# peut déclarer des centaines de Mo de XML, ou une cellule en colonne XFD sur chaque
# ligne : lu tel quel, il épuise la mémoire du serveur. Les XML de l'archive, cumulés et
# décompressés, sont bornés avant toute ouverture (la taille du répertoire central, que
# `zipfile` ne dépasse jamais en lecture) ; les cellules lues, comblement compris, le sont
# pendant la lecture. Un fichier d'import fait au plus 10 Mo : un classeur ordinaire de
# cette taille reste loin des deux bornes.
XLSX_MAX_UNPACKED_BYTES = 100 * 1024 * 1024
XLSX_MAX_MEMBERS = 10_000
XLSX_MAX_CELLS = 5_000_000

# Pourquoi un élément absent du fichier est gardé (ticket 6d36073b).
KEPT_STRATEGY = "strategy_keep"
KEPT_NOT_CREATED = "not_created"
KEPT_IN_USE = "in_use"
# Gardé parce qu'une ligne en erreur le visait, ou pourrait le viser (ticket e55c6b19) :
# la ligne écartée n'est pas une absence voulue.
KEPT_IN_ERROR = "line_in_error"


class ExampleError(Exception):
    """Le fichier d'exemple ne se lit pas avec ces réglages."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Record:
    """Une ligne du fichier : sa donnée, et où elle est (« ligne 3 », « élément [2] »)."""

    data: Any
    where: str


# Note de lecture : un en-tête en double a été renommé (ticket a05d54fb).
HEADER_RENAMED = "header_renamed"


@dataclass(frozen=True)
class ReadingNote:
    """Ce que la lecture du fichier a dû changer pour ne rien perdre : la colonne
    `column`, à la place `position` (1 = la première), est lue sous `renamed`."""

    code: str
    column: str
    renamed: str
    position: int

    def payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "column": self.column,
            "renamed": self.renamed,
            "position": self.position,
        }


# Note de lecture : des lignes ont des cellules au-delà des colonnes de l'en-tête (ticket
# bc637374, décision de Gael du 11/12/2026). Elles ne sont pas lues : la note le dit.
EXTRA_CELLS = "extra_cells"
# Lignes citées par la note : les premières seulement, avec leur nombre total.
_EXTRA_CELLS_SHOWN = 5


@dataclass(frozen=True)
class ExtraCellsNote:
    """Des lignes du fichier ont des cellules non vides au-delà des `columns` colonnes de
    l'en-tête : `lines`, les premières (numéro de ligne, comme `Record.where`), `count`,
    leur nombre. Une cellule vide en fin de ligne n'est pas comptée : rien n'est perdu."""

    lines: tuple[int, ...]
    count: int
    columns: int
    code: str = EXTRA_CELLS

    def payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "lines": list(self.lines),
            "count": self.count,
            "columns": self.columns,
        }


Note = ReadingNote | ExtraCellsNote


@dataclass(frozen=True)
class Example:
    records: list[Record]
    columns: list[str] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)


def _check_xlsx_archive(raw: bytes) -> None:
    """Refuse, avant de l'ouvrir, un classeur dont l'archive décompressée dépasse les
    bornes (ticket 2efcb691)."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, EOFError) as exc:
        raise ExampleError("example_xlsx", str(exc)) from None
    unpacked = sum(info.file_size for info in members)
    if len(members) > XLSX_MAX_MEMBERS or unpacked > XLSX_MAX_UNPACKED_BYTES:
        raise ExampleError("example_xlsx_too_large", str(XLSX_MAX_UNPACKED_BYTES))


def _open_xlsx(raw: bytes) -> Any:
    _check_xlsx_archive(raw)
    try:
        return openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:  # zip, XML ou format invalides : tous refusés pareil
        raise ExampleError("example_xlsx", str(exc)) from None


def sheet_names(raw: bytes) -> list[str]:
    """Les feuilles d'un classeur xlsx ; ExampleError si le fichier ne se lit pas."""
    book = _open_xlsx(raw)
    try:
        return list(book.sheetnames)
    finally:
        book.close()


def _cell(value: Any) -> Any:
    """Une cellule Excel en valeur JSON : nombres et booléens tels quels, dates en
    texte ISO, vide = chaîne vide (comme une cellule CSV vide)."""
    if value is None:
        return ""
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _unique_headers(names: list[str]) -> tuple[list[str], list[ReadingNote]]:
    """Des en-têtes tous distincts, et la note de chaque renommage.

    Décision de Gael (ticket a05d54fb) : la seconde colonne d'un même en-tête est
    **renommée** par son rang de doublon (`date`, `date_2`, `date_3`…) au lieu d'être
    perdue — chaque ligne est un dictionnaire par nom de colonne, la dernière écrasait
    la première sans rien dire. Rang compté de gauche à droite : le renommage est le
    même d'un fichier à l'autre, et les correspondances et templates qui citent
    `date_2` le retrouvent. Un rang déjà pris par un vrai en-tête (`date;date;date_2`)
    est sauté : le vrai en-tête garde son nom, le doublon prend le rang libre suivant."""
    taken = set(names)
    seen: dict[str, int] = {}
    out: list[str] = []
    notes: list[ReadingNote] = []
    for position, name in enumerate(names, start=1):
        rank = seen.get(name, 0) + 1
        seen[name] = rank
        if rank == 1:
            out.append(name)
            continue
        renamed = f"{name}_{rank}"
        while renamed in taken:
            rank += 1
            renamed = f"{name}_{rank}"
        seen[name] = rank
        taken.add(renamed)
        out.append(renamed)
        notes.append(ReadingNote(HEADER_RENAMED, name, renamed, position))
    return out, notes


def _rows_to_example(rows: list[list[Any]], header: bool) -> Example:
    """Lignes (cellules) → lignes nommées, communes au CSV et au xlsx."""
    if not rows:
        return Example([])
    notes: list[Note] = []
    if header:
        # Après `strip()` et le nom d'office des en-têtes vides : ` date ` et `date`, ou
        # `col2` écrit et la deuxième colonne sans en-tête, sont des doublons.
        named = [str(c).strip() or f"col{i + 1}" for i, c in enumerate(rows[0])]
        columns, renamed = _unique_headers(named)
        notes.extend(renamed)
        body, first_line = rows[1:], 2
    else:
        width = max(len(r) for r in rows)
        columns = [f"col{i + 1}" for i in range(width)]
        body, first_line = rows, 1
    records = [
        Record(
            {c: (row[i] if i < len(row) else "") for i, c in enumerate(columns)},
            f"ligne {first_line + n}",
        )
        for n, row in enumerate(body)
        if any(str(cell).strip() for cell in row)
    ]
    # Sans en-tête, la largeur est celle de la plus longue ligne : rien ne dépasse.
    longer = [
        first_line + n
        for n, row in enumerate(body)
        if any(str(cell).strip() for cell in row[len(columns) :])
    ]
    if longer:
        notes.append(ExtraCellsNote(tuple(longer[:_EXTRA_CELLS_SHOWN]), len(longer), len(columns)))
    return Example(records, columns, notes)


def _read_xlsx(decl: ImportDeclaration, raw: bytes) -> Example:
    """Une feuille d'un classeur xlsx (ticket 6f6066e9) : la feuille déclarée, ou la
    seule ; plusieurs feuilles sans choix → refus nommé qui les liste."""
    sheets = sheet_names(raw)
    if decl.sheet and decl.sheet in sheets:
        name = decl.sheet
    elif len(sheets) == 1:
        name = sheets[0]
    else:
        raise ExampleError("example_sheet_required", ", ".join(sheets))
    book = _open_xlsx(raw)
    try:
        rows = _sheet_rows(book[name])
    except ExampleError:
        raise
    except Exception as exc:  # XML de la feuille invalide
        raise ExampleError("example_xlsx", str(exc)) from None
    finally:
        book.close()
    # Les cellules vides en fin de ligne n'ajoutent pas de colonne.
    while rows and not any(str(c).strip() for c in rows[-1]):
        rows.pop()
    # Chaque ligne à la largeur de la plus longue, comme une feuille Excel : une cellule
    # au-delà de l'en-tête est lue sous un nom d'office, rien ne se perd.
    width = max((len(row) for row in rows), default=0)
    if len(rows) * width > XLSX_MAX_CELLS:
        raise ExampleError("example_xlsx_too_large", str(XLSX_MAX_CELLS))
    for row in rows:
        row.extend([""] * (width - len(row)))
    return _rows_to_example(rows, decl.header)


def _sheet_rows(sheet: Any) -> list[list[Any]]:
    """Les lignes d'une feuille, cellules bornées (ticket 2efcb691).

    La zone déclarée par la feuille (`<dimension>`) est ignorée : openpyxl comblerait
    chaque ligne jusqu'à elle, et une feuille de quelques cellules qui déclare `A1:XFD1048576`
    en produirait seize milliards. Chaque ligne lue compte au moins une cellule (une suite
    de lignes absentes est aussi comblée), et sa largeur jusqu'à sa dernière cellule."""
    sheet.reset_dimensions()
    rows: list[list[Any]] = []
    cells = 0
    for row in sheet.iter_rows(values_only=True):
        cells += max(len(row), 1)
        if cells > XLSX_MAX_CELLS:
            raise ExampleError("example_xlsx_too_large", str(XLSX_MAX_CELLS))
        rows.append([_cell(v) for v in row])
    return rows


def read_example(decl: ImportDeclaration, raw: bytes) -> Example:
    """Les lignes du fichier d'exemple, selon le format et les réglages de lecture."""
    if not raw:
        return Example([])
    if decl.format == "xlsx":
        return _read_xlsx(decl, raw)
    if decl.format == "csv":
        try:
            # « utf-8 » lu en « utf-8-sig » : un fichier enregistré par Excel commence
            # par un BOM, qui se collerait sinon au nom de la première colonne.
            utf8 = decl.encoding.lower().replace("_", "-") in ("utf-8", "utf8")
            encoding = "utf-8-sig" if utf8 else decl.encoding
            text = raw.decode(encoding)
        # `UnicodeError` et non `UnicodeDecodeError` seul : `encoding: "undefined"` lève
        # la classe mère (ticket 42aaef3a).
        except (UnicodeError, LookupError) as exc:
            raise ExampleError("example_encoding", str(exc)) from None
        # Réglages non enregistrés (aperçu, essai, import) : aucun contrôle en amont.
        if not valid_separator(decl.separator):
            raise ExampleError("example_separator", repr(decl.separator))
        # `newline=""` (ce que demande le module `csv`) : un CSV « Macintosh » aux fins
        # de ligne CR seules arrivait en une ligne, refusée par `csv`. Convertir les CR
        # en LF changerait un retour chariot écrit dans un champ entre guillemets.
        try:
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=decl.separator)
            rows: list[list[Any]] = list(reader)
        except csv.Error as exc:
            raise ExampleError("example_csv", str(exc)) from None
        return _rows_to_example(rows, decl.header)
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    # `RecursionError` : un JSON très imbriqué dépasse la pile du décodeur (ticket 42aaef3a).
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ExampleError("example_json", str(exc)) from None
    if isinstance(data, list):
        return Example([Record(item, f"élément [{i}]") for i, item in enumerate(data)])
    return Example([Record(data, "élément")])


SNIFF_LINES = 20
SEPARATOR_CANDIDATES = (";", ",", "\t", "|")


def detect_encoding(raw: bytes) -> str:
    """L'encodage probable d'un CSV déposé (ticket 123631e5) : UTF-16 s'il porte
    son BOM, UTF-8 s'il se décode ainsi, sinon cp1252.

    cp1252 en dernier recours, et non latin-1 : c'est ce qu'écrit Excel sous
    Windows en Europe de l'Ouest (Gael, fichier `fournisseurs`), et il décode aussi
    les guillemets typographiques et l'euro que latin-1 lirait de travers."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return "cp1252"
    return "utf-8"


def detect_separator(text: str) -> str | None:
    """Le séparateur présent sur toutes les premières lignes, le même nombre de fois
    de préférence ; `None` si aucun ne se dégage (fichier d'une colonne, vide) :
    on garde alors le réglage en place plutôt que d'en imposer un au hasard.

    Compté à la main plutôt qu'avec `csv.Sniffer`, qui choisit parfois une lettre
    ou un espace comme délimiteur sur des fichiers courts."""
    lines = [line for line in text.splitlines() if line.strip()][:SNIFF_LINES]
    best: tuple[bool, int] | None = None
    chosen: str | None = None
    for sep in SEPARATOR_CANDIDATES:
        counts = [len(next(csv.reader([line], delimiter=sep), [])) - 1 for line in lines]
        if not counts or min(counts) < 1:
            continue
        score = (len(set(counts)) == 1, min(counts))
        if best is None or score > best:
            best, chosen = score, sep
    return chosen


def detect_reading(raw: bytes) -> tuple[str, str | None]:
    """Encodage et séparateur d'un CSV déposé, posés dans l'import au dépôt : sans
    cela, un fichier Excel (cp1252, « ; ») ne se lit pas avec les réglages par
    défaut, et le template n'a ni aperçu ni complétion des colonnes."""
    encoding = detect_encoding(raw)
    text = raw.decode("utf-8-sig" if encoding == "utf-8" else encoding, errors="replace")
    return encoding, detect_separator(text)


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if value is None:
        return "null"
    return "string"


_BAREWORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _plain(name: str) -> bool:
    # ASCII seulement, et non `str.isalnum()` qui accepte « é » : l'éditeur JSLT
    # (`jslt-paths.js`) n'admet après le point que cette forme, et écartait sans le
    # dire `$.Libellé` de l'auto-complétion (bug c4fe7e41). Sinon : `$["Libellé"]`.
    return _BAREWORD.fullmatch(name) is not None


def _walk(value: Any, path: str, found: dict[str, str], depth: int) -> None:
    if depth > MAX_DEPTH or len(found) >= MAX_PATHS:
        return
    if isinstance(value, dict):
        for key, sub in value.items():
            step = f"{path}.{key}" if _plain(str(key)) else f'{path}["{key}"]'
            found.setdefault(step, _kind(sub))
            _walk(sub, step, found, depth + 1)
    elif isinstance(value, list) and value:
        step = f"{path}[0]"
        found.setdefault(step, _kind(value[0]))
        _walk(value[0], step, found, depth + 1)


def detect_paths(example: Example) -> list[dict[str, str]]:
    """Les chemins vus dans les premières lignes, pour l'auto-complétion du template
    (forme attendue par l'éditeur : chemin, genre, description)."""
    found: dict[str, str] = {}
    for record in example.records[:PATH_SAMPLE]:
        _walk(record.data, ROOT, found, 0)
    return [{"path": p, "kind": k, "description": ""} for p, k in list(found.items())[:MAX_PATHS]]


def preview(example: Example, text: str = "", column: str = "", lines: str = "") -> dict[str, Any]:
    """Les premières lignes du fichier, ou les premières **retenues** par les filtres
    (ticket 32e41ab7) : texte cherché (toutes colonnes, ou `column`) et numéros de
    ligne. Le filtre court sur tout le fichier : l'écran n'a que `PREVIEW_ROWS`
    lignes, il ne pourrait pas atteindre les autres. `numbers` : le numéro de chaque
    ligne montrée dans le fichier (1 = première donnée). ValueError : `lines` mal
    écrit."""
    keep = line_filter(lines)
    needle = _fold(text.strip())
    picked: list[tuple[int, Any]] = []
    matched = 0
    for number, record in enumerate(example.records, start=1):
        if keep is not None and not keep(number):
            continue
        if needle and needle not in _fold(_record_text(record.data, column)):
            continue
        matched += 1
        if len(picked) < PREVIEW_ROWS:
            picked.append((number, record.data))
    rows = [data for _, data in picked]
    shown = rows or [r.data for r in example.records[:PREVIEW_ROWS]]
    columns = example.columns or sorted({k for r in shown if isinstance(r, dict) for k in r})
    return {
        "columns": columns,
        "rows": rows,
        "numbers": [n for n, _ in picked],
        "count": len(example.records),
        "matched": matched,
        "paths": detect_paths(example),
        # Colonnes renommées à la lecture (ticket a05d54fb) : l'aperçu le dit.
        "notes": [n.payload() for n in example.notes],
    }


_LINE_PART = re.compile(r"^(\d+)(?:\s*-\s*(\d*))?$")


def line_filter(spec: str) -> Callable[[int], bool] | None:
    """`120` : à partir de la ligne 120 ; `100-150` : cette plage ; `3, 7, 10-12` :
    ces lignes-là ; `` : pas de filtre. ValueError si la forme n'est pas comprise
    (`abc`, `5-2`)."""
    parts = [p.strip() for p in spec.split(",") if p.strip()]
    if not parts:
        return None
    spans: list[tuple[int, int | None]] = []
    for part in parts:
        found = _LINE_PART.match(part)
        if found is None:
            raise ValueError(part)
        start = int(found.group(1))
        end_text = found.group(2)
        if found.group(2) is None:
            # Un numéro seul : « à partir de » ; dans une liste, cette ligne seule.
            end: int | None = None if len(parts) == 1 else start
        else:
            end = int(end_text) if end_text else None
        if start < 1 or (end is not None and end < start):
            raise ValueError(part)
        spans.append((start, end))
    return lambda n: any(n >= a and (b is None or n <= b) for a, b in spans)


def _fold(value: str) -> str:
    """Casse et accents ignorés (« École » trouve « ecole »)."""
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def _record_text(data: Any, column: str) -> str:
    """Le texte où chercher : la cellule de `column`, ou toute la ligne."""
    if isinstance(data, dict):
        if column:
            return _cell_text(data.get(column))
        return "\n".join(_cell_text(v) for v in data.values())
    return "" if column else _cell_text(data)


# --- Essai du template -----------------------------------------------------------------------


@dataclass(frozen=True)
class TemplateProblem:
    """Le template ne s'analyse pas : message du moteur, et position s'il la donne."""

    code: str
    message: str
    line: int | None = None
    column: int | None = None

    def payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "line": self.line,
            "column": self.column,
        }


def check_template(source: str, registry: FunctionRegistry | None = None) -> list[TemplateProblem]:
    """Les problèmes d'un template (analyse, fonctions inconnues). `registry` : le
    catalogue de la cible s'il est plus large que celui des imports (ticket b2dbad17)."""
    try:
        compile_template(source, registry)
    except TemplateSyntaxError as exc:
        return [TemplateProblem("template_syntax", exc.message, exc.line, exc.column)]
    except UnknownFunctionError as exc:
        return [
            TemplateProblem(
                "template_unknown_function",
                v.detail or "",
                v.line,
                v.column,
            )
            for v in exc.violations
        ]
    except UnsupportedConstructError as exc:
        return [TemplateProblem("template_unsupported", exc.message)]
    return []


def _changes(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    names = sorted(set(old) | set(new))
    return [
        {"property": n, "before": old.get(n), "after": new.get(n)}
        for n in names
        if old.get(n) != new.get(n)
    ]


@dataclass(frozen=True)
class Transformed:
    """Le fichier passé dans le template, ligne à ligne, et validé contre le
    modèle (clé unique comprise parmi les valeurs produites). Ne dépend pas des
    valeurs actuelles : le calcul, coûteux, se fait hors de l'écriture."""

    template_problems: list[TemplateProblem]
    lines: int = 0
    produced: list[Any] = field(default_factory=list)
    origins: list[str] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    invalid: frozenset[int] = frozenset()
    # Éléments valides tagués par la cible (rang → tags), que la personne peut refuser.
    tags: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    # Clés (au sens de la cible) des éléments produits mais écartés ; `unkeyed` : une
    # ligne en erreur dont on ne connaît pas la clé (template en échec, clé absente).
    error_keys: frozenset[Hashable] = frozenset()
    unkeyed: bool = False
    # Notes de la lecture du fichier (colonnes renommées, ticket a05d54fb), reprises
    # par le compte rendu de l'essai et de l'import.
    reading_notes: list[Note] = field(default_factory=list)
    # Lignes valides parce que la personne les a forcées (ticket 976a3dc3), rang → ce que
    # la cible en dit (clé, champ, message) ; sans elles, elles seraient en erreur.
    forced: dict[int, dict[str, Any]] = field(default_factory=dict)
    # Motif de l'échec d'un lot d'évaluation (délai, mémoire, évaluation occupée) : une
    # partie du fichier n'a pas été évaluée, l'import ne s'écrit pas (ticket C1). À ne
    # pas confondre avec une ligne refusée par la cible, qui est seulement écartée.
    evaluation_failure: str | None = None

    @property
    def ok(self) -> bool:
        """Aucune erreur : tout le fichier s'écrit."""
        return not self.template_problems and not self.errors

    @property
    def writable(self) -> bool:
        """Quelque chose à écrire (ticket e55c6b19) : template lisible, tout le fichier
        évalué et au moins une ligne valide ; les lignes en erreur sont écartées, pas
        bloquantes. Un lot qui n'a pas pu être évalué refuse tout l'import, quel que soit
        le nombre de lignes déjà valides : écrire la part évaluée laisserait une partie du
        fichier que personne n'a demandée. Sans erreur, un fichier vide reste
        « écrivable » (l'essai calcule ses suppressions)."""
        if self.template_problems or self.evaluation_failure is not None:
            return False
        return not self.errors or len(self.invalid) < len(self.produced)

    def valid(self) -> list[tuple[int, Any]]:
        return [(i, v) for i, v in enumerate(self.produced) if i not in self.invalid]

    def refused_indices(self, refused: Set[str]) -> frozenset[int]:
        """Les rangs des lignes taguées que la personne refuse (désignées par leur
        place dans le fichier, « ligne 3 ») ; une ligne non taguée ne se refuse pas."""
        return frozenset(i for i in self.tags if self.origins[i] in refused)


# Une évaluation propre à la cible (ticket b2dbad17) : un lot de lignes → un résultat par
# ligne, de la forme de `jslt_jobs.records` ; `jslt_sandbox.SandboxError` si le lot échoue.
LineEvaluator = Callable[[list[Any]], list[tuple[Any, ...]]]


def _evaluated(
    source: str, records: list[Any], lines: LineEvaluator | None = None
) -> tuple[list[tuple[Any, ...]], str | None]:
    """Le template appliqué à chaque ligne (`jslt_jobs.records`), par lots, et le motif
    de l'échec d'un lot (None si tout le fichier est évalué). `lines` : l'évaluation
    propre à la cible, s'il y en a une (`ImportTarget.evaluator`).

    Règle de sécurité (décision de Gael, ticket f285aac7) : le template est écrit par une
    personne ; il s'évalue dans un processus séparé qu'on tue au-delà du délai, jamais
    dans celui du serveur, où un seul appel de fonction (expression régulière à retour
    arrière) le figeait pour tout le monde. Ne pas revenir à `evaluate` ici. Au premier
    lot qui dépasse, lui et les lignes suivantes sont en erreur `template_evaluation`
    avec le motif (délai, mémoire) : l'import ne s'écrit pas, le reste du fichier n'est
    pas évalué (un template qui dépasse dépasserait sur chaque lot)."""
    out: list[tuple[Any, ...]] = []
    failure: str | None = None
    for start in range(0, len(records), IMPORT_CHUNK):
        chunk = [record.data for record in records[start : start + IMPORT_CHUNK]]
        try:
            if lines is None:
                out.extend(
                    jslt_sandbox.run("records", (source, chunk, BUDGET), IMPORT_CHUNK_SECONDS)
                )
            else:
                out.extend(lines(chunk))
        except jslt_sandbox.SandboxError as exc:
            failed = ("error", "evaluation", exc.message, None, None)
            out.extend([failed] * (len(records) - start))
            failure = exc.message
            break
    return out, failure


def transform(target: ImportTarget, source: str, example: Example) -> Transformed:
    """Applique le template à chaque ligne du fichier et fait valider ce qu'il
    rend par la cible (module commun, enabler 4f32c8c6). La cible peut élargir le
    catalogue du template et l'évaluer à sa façon (`registry`, `evaluator`)."""
    problems = check_template(source, getattr(target, "registry", None))
    if problems:
        return Transformed(problems, reading_notes=list(example.notes))
    evaluator = getattr(target, "evaluator", None)
    lines: LineEvaluator | None = evaluator(source) if evaluator is not None else None
    produced: list[Any] = []
    origins: list[str] = []
    errors: list[dict[str, Any]] = []
    # Forme canonique d'un élément, si la cible en a une (ex. un objet de
    # cartographie sans documentation ni propriétés vides) : comparer ce qui est
    # écrit à ce qui existe sans voir de faux changements.
    normalize = getattr(target, "normalize", None)
    records = list(example.records)
    outcomes, failure = _evaluated(source, records, lines)
    for record, outcome in zip(records, outcomes, strict=True):
        try:
            if outcome[0] == "error":
                _status, code, message, path, expected = outcome
                raise EvaluationError(code, message, path, expected)
            value = outcome[1]
            if normalize is not None:
                value = normalize(value)
        except EvaluationError as exc:
            errors.append(
                {
                    "where": record.where,
                    "code": f"template_{exc.code}",
                    "message": exc.message or "",
                    "path": exc.path,
                    "expected": exc.expected,
                    "field": "",
                }
            )
            continue
        produced.append(value)
        origins.append(record.where)
    unkeyed = bool(errors)  # une évaluation en échec ne dit pas quelle clé elle visait
    # Clé définitive (ticket b9423b1a) : une cible dont la clé peut être calculée (la
    # cartographie) rend chaque élément sous cette clé avant toute validation ; comparer,
    # fusionner et planifier les suppressions sur la clé envoyée visait une clé provisoire.
    settle = getattr(target, "settle", None)
    unsettled: list[ItemProblem] = []
    if settle is not None and produced:
        produced, unsettled = settle(produced)
    invalid: set[int] = set()
    error_keys: set[Hashable] = set()

    def reject(index: int, p: ItemProblem) -> None:
        nonlocal unkeyed
        item = produced[index] if 0 <= index < len(produced) else None
        errors.append(
            {
                "where": origins[index] if 0 <= index < len(origins) else "",
                "code": p.code,
                "message": p.detail,
                "path": None,
                "expected": None,
                "field": p.field,
                "key": p.key,
                # La valeur refusée, relue dans l'élément produit (ticket 6a8b5e78) :
                # elle sert à regrouper les erreurs par valeur.
                "value": _shown_at(item, p.field),
            }
        )
        if p.objects:
            # Ticket 468a71e0 : les éléments existants en cause, pour le bouton
            # « Supprimer » du compte rendu. Clé ajoutée seulement s'il y en a : sans
            # identifiant de dédoublonnage, l'erreur garde sa forme d'avant.
            errors[-1]["objects"] = list(p.objects)
            # Une ligne en erreur garde ce qu'elle visait (ticket e55c6b19) : l'objet
            # qu'elle désigne par un identifiant aussi, sinon la stratégie « tous les
            # absents » supprimerait, dans le même import, l'objet que l'erreur nomme.
            error_keys.update(o["key"] for o in p.objects if o.get("key") is not None)
        invalid.add(index)
        try:
            key = target.key(item)
        except TypeError:  # clé non hachable : inconnue, comme absente
            key = None
        if key is None or p.unkeyed:
            unkeyed = True
        else:
            error_keys.add(key)

    for p in unsettled:
        reject(p.index, p)
    # Les lignes dont la clé n'a pas pu être établie ne sont pas validées en plus : leurs
    # autres refus porteraient sur une clé qui n'est pas la leur.
    checked = [i for i in range(len(produced)) if i not in invalid]
    for p in target.check([produced[i] for i in checked]):
        reject(checked[p.index] if 0 <= p.index < len(checked) else p.index, p)
    # Cascade (ticket e55c6b19) : écarter des lignes peut en invalider d'autres (une
    # relation vers un objet de la même liste resté en erreur). On revalide les
    # restantes jusqu'à stabilité ; chaque tour en écarte au moins une, donc il finit.
    while invalid:
        kept = [i for i in range(len(produced)) if i not in invalid]
        if not kept:
            break
        more = [p for p in target.check([produced[i] for i in kept]) if 0 <= p.index < len(kept)]
        if not more:
            break
        for p in more:
            if kept[p.index] not in invalid:
                reject(kept[p.index], p)
    tagger = getattr(target, "tags", None)
    found: dict[int, list[dict[str, Any]]] = tagger(produced) if tagger is not None else {}
    # Pris ici, sur la cible de l'essai ou de l'import : celle que l'écriture relit
    # (`adapter.current`) n'a pas les relations forcées.
    forcer = getattr(target, "forced_lines", None)
    forced: dict[int, dict[str, Any]] = forcer(produced) if forcer is not None else {}
    return Transformed(
        [],
        len(example.records),
        produced,
        origins,
        errors,
        frozenset(invalid),
        {i: t for i, t in sorted(found.items()) if t and i not in invalid},
        frozenset(error_keys),
        unkeyed,
        list(example.notes),
        {i: f for i, f in sorted(forced.items()) if i not in invalid},
        failure,
    )


def _shown_at(item: Any, field: str) -> str | None:
    """La valeur au champ d'un élément produit, en texte ; le champ est un nom
    (« cible ») ou un JSONPath simple (« $.proprietes.pays »). None : introuvable
    ou non simple (un objet ne sert pas de valeur de regroupement)."""
    if not field:
        return None
    parts = [p for p in field.removeprefix("$").strip(".").split(".") if p]
    value = item
    for part in parts:
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    if value is None or isinstance(value, (dict, list)):
        return None
    return str(value)


# Valeurs les plus fréquentes gardées par groupe d'erreurs (ticket 6a8b5e78).
GROUP_VALUES_MAX = 20


def error_groups(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Les erreurs regroupées par (code, champ), sur toutes les erreurs et non
    les seules rendues ligne à ligne (ticket 6a8b5e78, Gael : « quand c'est un
    problème de relation… c'est compliqué de trouver le problème ») : lignes,
    erreurs, valeurs distinctes et les plus fréquentes avec leur première ligne.
    Triés par lignes décroissantes : la cause commune vient en tête."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for e in errors:
        key = (e["code"], e.get("field") or e.get("path") or "")
        value = e.get("value")
        # Le message type du groupe : la valeur propre à la ligne remplacée par « … »
        # (« La source … n'existe ni dans l'espace… »).
        message = str(e.get("message") or "")
        if value:
            message = message.replace(str(value), "…")
        g = groups.setdefault(
            key,
            {
                "code": key[0],
                "field": key[1],
                "message": message,
                "lines": set(),
                "count": 0,
                "values": {},
            },
        )
        g["count"] += 1
        g["lines"].add(e.get("where") or "")
        if value is not None:
            seen = g["values"].setdefault(value, [0, e.get("where") or ""])
            seen[0] += 1
    out = []
    for g in groups.values():
        values = sorted(g["values"].items(), key=lambda kv: (-kv[1][0], kv[0]))
        out.append(
            {
                "code": g["code"],
                "field": g["field"],
                "message": g["message"],
                "lines": len(g["lines"]),
                "count": g["count"],
                "distinct": len(values),
                "values": [
                    {"value": v, "count": n, "where": where}
                    for v, (n, where) in values[:GROUP_VALUES_MAX]
                ],
            }
        )
    return sorted(out, key=lambda g: (-g["lines"], g["code"], g["field"]))


@dataclass(frozen=True)
class Absent:
    """Un élément actuel absent du fichier : supprimé, ou gardé avec sa raison et,
    s'il est encore utilisé, ses utilisations (forme donnée par la cible)."""

    key: Hashable
    label: str
    item: Any
    reason: str = ""  # vide : supprimé
    usages: tuple[dict[str, Any], ...] = ()
    ref: str | None = None  # l'identifiant de sa fiche, si la cible en a une


@dataclass(frozen=True)
class DeletionPlan:
    deleted: list[Absent] = field(default_factory=list)
    kept: list[Absent] = field(default_factory=list)

    @property
    def deleted_keys(self) -> set[Hashable]:
        return {a.key for a in self.deleted}

    @property
    def in_use(self) -> list[Absent]:
        return [a for a in self.kept if a.reason == KEPT_IN_USE]


def deletion_plan(
    target: ImportTarget,
    current: list[Any],
    done: Transformed,
    deletion: str = KEEP,
    created: Set[Hashable] = frozenset(),
) -> DeletionPlan:
    """Ce que devient chaque élément actuel absent du fichier, selon la stratégie :
    `keep` les garde ; `created` supprime ceux que cet import a créés (`created`) ;
    `all` les supprime tous. Un élément qu'une ligne en erreur visait est gardé
    (`KEPT_IN_ERROR`) ; tous le sont si une ligne en erreur n'a pas de clé connue
    (ticket e55c6b19 : on ne sait pas ce qu'elle aurait gardé). Un élément à supprimer
    encore utilisé dans l'état final (par un élément qui reste, `target.in_use`) est
    gardé ; on recommence jusqu'à ce que plus rien ne change (un élément gardé peut en
    retenir un autre)."""
    produced = [v for _i, v in done.valid()]
    keys = {target.key(v) for v in produced}
    labels: dict[Hashable, tuple[str, Any]] = {}
    for index, before in enumerate(current):
        key = target.key(before)
        if key is not None and key not in keys:
            labels[key] = (target.label(before, index), before)
    reasons: dict[Hashable, str] = {}
    for key in labels:
        if deletion == KEEP:
            reasons[key] = KEPT_STRATEGY
        elif deletion == CREATED and key not in created:
            reasons[key] = KEPT_NOT_CREATED
        elif done.unkeyed or key in done.error_keys:
            reasons[key] = KEPT_IN_ERROR
    deleting = {k for k in labels if k not in reasons}
    usages: dict[Hashable, tuple[dict[str, Any], ...]] = {}
    in_use = getattr(target, "in_use", None)
    while deleting and in_use is not None:
        used: dict[Hashable, list[dict[str, Any]]] = in_use(produced, deleting)
        if not used:
            break
        for key, found in used.items():
            deleting.discard(key)
            reasons[key] = KEPT_IN_USE
            usages[key] = tuple(found)
    ref_of = getattr(target, "ref", None)

    def absent(key: Hashable, reason: str = "") -> Absent:
        label, item = labels[key]
        ref = ref_of(item) if ref_of is not None else None
        return Absent(key, label, item, reason, usages.get(key, ()), ref)

    return DeletionPlan(
        deleted=[absent(k) for k in labels if k in deleting],
        kept=[absent(k, reasons[k]) for k in labels if k not in deleting],
    )


def _absent_payload(a: Absent) -> dict[str, Any]:
    out: dict[str, Any] = {"key": a.label, "where": "", "value": a.item}
    if a.ref is not None:
        out["ref"] = a.ref
    if a.reason:
        out.update({"kind": "kept", "reason": a.reason})
        if a.usages:
            out["usages"] = list(a.usages)
    else:
        out["kind"] = "deleted"
    return out


def _line_kind(target: ImportTarget, before: Any, value: Any) -> str:
    """Ce que devient l'élément actuel `before` (None : absent) avec la ligne `value` :
    `new`, `unchanged`, `modified`, ou `replaced` quand la cible le dit (`replaces` :
    une relation de la cartographie dont un bout change, ticket 91d9830f)."""
    if before is None:
        return "new"
    if before == value:
        return "unchanged"
    replaces = getattr(target, "replaces", None)
    return "replaced" if replaces is not None and replaces(before, value) else "modified"


def _tagged_payload(
    target: ImportTarget, done: Transformed, by_key: dict[Any, Any], refused: frozenset[int]
) -> list[dict[str, Any]]:
    out = []
    for index, tags in list(done.tags.items())[:DIFF_MAX]:
        value = done.produced[index]
        kind = _line_kind(target, by_key.get(target.key(value)), value)
        out.append(
            {
                "where": done.origins[index],
                "key": target.label(value, index),
                "kind": kind,
                "tags": tags,
                "refused": index in refused,
            }
        )
    return out


def report(
    target: ImportTarget,
    current: list[Any],
    done: Transformed,
    plan: DeletionPlan | None = None,
    refused: frozenset[int] = frozenset(),
) -> dict[str, Any]:
    """Compte rendu par rapport aux valeurs actuelles (comparées par la clé) :
    nouvelles, modifiées, remplacées (ticket 91d9830f : comptées à part, « pour que la
    personne les voie avant d'importer »), inchangées, en erreur, et — selon le plan de
    suppression — supprimées et absentes gardées (avec la raison) ; les lignes taguées et celles
    que la personne a refusées (`refused`, des rangs : comptées à part, ni écrites
    ni absentes) ; et les différences."""
    notes = [n.payload() for n in done.reading_notes]
    if done.template_problems:
        return {
            "ok": False,
            "template_problems": [p.payload() for p in done.template_problems],
            "reading_notes": notes,
        }
    by_key = {target.key(v): v for v in current if target.key(v) is not None}
    counts = {"new": 0, "modified": 0, "replaced": 0, "unchanged": 0}
    # Le compte « remplacées » n'est donné que par une cible qui sait remplacer (la
    # cartographie, ticket 91d9830f) : le compte rendu d'un référentiel ne change pas.
    replacing = getattr(target, "replaces", None) is not None
    differences: list[dict[str, Any]] = []
    for index, value in done.valid():
        if index in refused:
            continue
        label = target.label(value, index)
        before = by_key.get(target.key(value))
        kind = _line_kind(target, before, value)
        counts[kind] += 1
        if kind == "unchanged" or len(differences) >= DIFF_MAX:
            continue
        if kind == "new":
            differences.append(
                {"key": label, "kind": "new", "where": done.origins[index], "value": value}
            )
        elif before is not None:
            differences.append(
                {
                    "key": label,
                    "kind": kind,
                    "where": done.origins[index],
                    "changes": _changes(before, value),
                }
            )
    plan = plan or DeletionPlan()
    groups = error_groups(done.errors)
    diagnoser = getattr(target, "diagnose", None)
    # Les gardés car utilisés d'abord : ce sont eux qui demandent une action.
    absents = [*plan.deleted, *plan.in_use, *(a for a in plan.kept if a.reason != KEPT_IN_USE)]
    for absent in absents:
        if len(differences) >= DIFF_MAX:
            break
        differences.append(_absent_payload(absent))
    return {
        "ok": done.ok,
        # Des lignes en erreur, mais d'autres à écrire (ticket e55c6b19).
        "partial": done.writable and not done.ok,
        # Un lot non évalué (ticket C1) : l'import est refusé en entier, avec le motif.
        **(
            {"evaluation_failure": done.evaluation_failure}
            if done.evaluation_failure is not None
            else {}
        ),
        "template_problems": [],
        "lines": done.lines,
        "new": counts["new"],
        "modified": counts["modified"],
        **({"replaced": counts["replaced"]} if replacing else {}),
        "unchanged": counts["unchanged"],
        "deleted": len(plan.deleted),
        "kept": len(plan.kept),
        "kept_in_use": len(plan.in_use),
        "errors": len({e["where"] for e in done.errors}),
        "error_details": done.errors[:DIFF_MAX],
        "error_groups": groups,
        # Diagnostic d'ensemble quand la cible sait en faire un (ticket 94ad0499).
        "diagnosis": diagnoser(groups, done.lines or 0)
        if diagnoser is not None and groups
        else None,
        "tagged": len(done.tags),
        "refused": len(refused),
        "tagged_lines": _tagged_payload(target, done, by_key, refused),
        "differences": differences,
        # Les modèles qui citent un objet supprimé (cible qui sait le dire, ticket
        # c2639308) : un avertissement, l'import n'en garde aucun.
        "models_citing": _models_citing(target, plan),
        # Colonnes renommées à la lecture (ticket a05d54fb) : le compte rendu le redit,
        # les erreurs et les différences pouvant citer `date_2`.
        "reading_notes": notes,
        **_forceable_payload(target, done),
    }


def _forceable_payload(target: ImportTarget, done: Transformed) -> dict[str, Any]:
    """Les lignes qu'une case « forcer » remplace (ticket 976a3dc3), dans l'ordre du
    fichier : celles en erreur du code que la cible déclare (`forceable`), et celles déjà
    forcées, qui ne sont plus en erreur mais restent à décocher. Toutes, et non les 200
    premières erreurs (`error_details`) : « Tout forcer » doit les viser toutes. Absent
    pour une cible qui ne sait pas forcer (un référentiel) : son compte rendu ne change pas."""
    code = getattr(target, "forceable", None)
    if code is None:
        return {}
    rank = {where: index for index, where in enumerate(done.origins)}
    lines = [
        {
            "where": e["where"],
            "key": e.get("key") or "",
            "field": e.get("field") or "",
            "message": e["message"],
            "forced": False,
        }
        for e in done.errors
        if e["code"] == code
    ] + [
        {
            "where": done.origins[index],
            "key": info["key"],
            "field": info["field"],
            "message": info["message"],
            "forced": True,
        }
        for index, info in done.forced.items()
    ]
    lines.sort(key=lambda line: rank.get(line["where"], len(rank)))
    return {"forced": len(done.forced), "forceable_lines": lines}


def _models_citing(target: ImportTarget, plan: DeletionPlan) -> list[dict[str, Any]]:
    citing = getattr(target, "models_citing", None)
    refs = [a.ref for a in plan.deleted if a.ref is not None]
    return citing(refs) if citing is not None and refs else []


def run_template(
    target: ImportTarget,
    current: list[Any],
    source: str,
    example: Example,
    deletion: str = KEEP,
    created: Set[Hashable] = frozenset(),
) -> dict[str, Any]:
    """L'essai : applique le template au fichier et compare aux valeurs
    actuelles, suppressions prévues comprises. Rien n'est écrit."""
    done = transform(target, source, example)
    plan = deletion_plan(target, current, done, deletion, created) if done.writable else None
    return report(target, current, done, plan)


def imported_items(
    target: ImportTarget,
    current: list[Any],
    done: Transformed,
    plan: DeletionPlan,
    refused: frozenset[int] = frozenset(),
) -> list[Any] | None:
    """Les éléments après l'import, ou None s'il est refusé (template illisible ou
    aucune ligne valide ; les lignes en erreur sont écartées, ticket e55c6b19) : les
    éléments du fichier remplacent ceux de même clé, les nouveaux s'ajoutent, les
    absents restent sauf ceux que le plan supprime. Une ligne refusée par la personne
    (`refused`) n'est pas écrite : l'élément actuel de même clé, s'il y en a un, reste
    tel quel."""
    if not done.writable:
        return None
    produced = [v for i, v in done.valid() if i not in refused]
    deleted = plan.deleted_keys
    merged = [v for v in current if target.key(v) not in deleted]
    position = {target.key(v): i for i, v in enumerate(merged) if target.key(v) is not None}
    for value in produced:
        index = position.get(target.key(value))
        if index is None:
            merged.append(value)
        else:
            merged[index] = value
    return merged


def created_after(
    target: ImportTarget,
    current: list[Any],
    items: list[Any],
    created: Set[Hashable],
) -> set[Hashable]:
    """La provenance après un import réussi : les clés qu'il avait créées et qui
    existent toujours, plus celles qu'il vient de créer (absentes avant)."""
    before = {target.key(v) for v in current}
    after = {target.key(v) for v in items} - {None}
    return {k for k in after if k in created or k not in before}


# Libellés des stratégies, pour la page des éléments gardés et le journal.
DELETION_LABELS = {
    KEEP: "On garde les éléments existants qui ne sont pas dans la liste",
    CREATED: "On supprime les éléments absents que cet import a créés",
    ALL: "On supprime tous les éléments absents",
}
