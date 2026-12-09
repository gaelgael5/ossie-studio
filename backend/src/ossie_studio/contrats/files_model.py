"""Contrat de fichiers : le contenu d'une version, son format YAML et ses contrôles (ticket
docflow dd1813f8, epic « Contrats de fichiers — spécifications d'échange de fichiers
écrites dans Ossie »).

Gael : « Dans les contrats je voudrais être capable de consolider des contrats fichiers
(csv, json, etc...) » ; « Une colonne qui contient un codeEvent et les autres colonnes qui
en fonction de ce codeEvent peuvent contenir certaines valeurs ». La demande est
**générique** (Gael, 08/12/2026 : « c'est juste un exemple. la demande doit être
générique ») : rien ici ne connaît un métier.

Un contrat de fichiers (format `fichiers` de `contrats/format.py`) contient **plusieurs
fichiers** ; il s'écrit dans Ossie, il n'est pas déposé. Chaque version a son contenu
complet dans un fichier à elle (une version n'hérite pas de la précédente une fois créée) :

```
contrats/<domaine>.<clé>.<version>.fichiers.yaml
```

Le manifeste garde le chemin interne `fichiers/<version>.yaml` (traduit par
`contract_file`), la note de version et la date de mise à jour. Le contenu :

```yaml
parties:
- cle: partie-a
  nom: Partie A
fichiers:
- cle: fichier-b                 # figée : les flux de la carte la désignent
  nom: FICHIER_B
  description: …
  emetteurs: [partie-a, partie-b]
  modele_nom: FICHIER_B_<AAAAMMJJ>_<NNN>.csv
  forme:
    type: separateur             # largeur fixe plus tard : un autre type, mêmes colonnes
    separateur: ','
    encodage: utf-8
    bom: true
    entete: true
    guillemet: '"'
    echappement: '"'
  colonnes:
  - nom: Attributs
    type: texte
    longueur: 255
    obligation: facultative
    plusieurs:                   # une colonne qui contient une liste
      separateur: '|'
      paire: '='                 # absent : des valeurs simples (`V1|V2`)
      cles:
      - cle: CLE_A
        type: texte
        liste: valeurs-a
  commande: TypeLigne            # facultative : la colonne qui commande les autres
  regles:
  - valeur: TYPE_4
    emetteur: partie-b
    colonnes:
    - colonne: Code
      obligation: obligatoire    # absente : l'obligation par défaut de la colonne
      valeurs: [C1, C2]          # absentes : toutes celles de la liste de la colonne
listes:
- cle: codes
  nom: Codes
  valeurs:
  - valeur: C1
    description: …
```

Décisions de Gael reportées ici :

- fichiers **à séparateur d'abord** ; la forme porte un `type` pour accueillir ensuite la
  largeur fixe (position et longueur) sans casser ce qui est écrit ;
- **les listes de valeurs vivent dans le contrat**, figées avec chaque version : jamais de
  référentiel Ossie (une version publiée reste ce qu'on a promis aux partenaires) ;
- **colonne qui commande facultative** ; pour chacune de ses valeurs, la partie qui l'émet
  et, par colonne, l'obligation, les valeurs et les clés permises ;
- longueurs et obligations sont **enregistrées**, jamais utilisées pour contrôler un vrai
  fichier (hors périmètre).

Ce module ne dépend pas de `contrats/format.py` (qui l'importe pour contrôler les
versions) ; les écritures sont dans `contrats/files.py`.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from ossie_studio.problems import Problem
from ossie_studio.referentiels.model import dump_model

OBLIGATORY = "obligatoire"
OPTIONAL = "facultative"
EMPTY = "vide"
OBLIGATIONS = (OBLIGATORY, OPTIONAL, EMPTY)
COLUMN_TYPES = ("texte", "entier", "decimal", "date", "date-heure", "booleen")
SHAPE_SEPARATED = "separateur"
# Les formes connues. La largeur fixe s'ajoutera ici (position et longueur des colonnes).
SHAPES = (SHAPE_SEPARATED,)

# Clé d'une partie, d'un fichier ou d'une liste : minuscules, chiffres et tirets simples.
_KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Une valeur de liste ou une clé de catalogue : du texte sur une ligne, sans blanc de bord.
_VALUE = re.compile(r"^\S(?:[^\n\r]*\S)?$")
_CATALOG_KEY = re.compile(r"^\S+$")

# Signalé, jamais bloquant : un fichier qu'on vient d'ajouter n'a pas encore de colonne.
SIGNALED = frozenset({"contract_files_file_no_column"})


# --- Modèle -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Party:
    """Un rôle nommé du contrat, qui émet des fichiers ou des lignes."""

    key: str
    name: str = ""

    def mapping(self) -> dict[str, Any]:
        return {"cle": self.key, "nom": self.name}


@dataclass(frozen=True)
class ListValue:
    value: str
    description: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"valeur": self.value}
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True)
class ValueList:
    """Une liste de valeurs du contrat, rattachée à des colonnes ou à des clés."""

    key: str
    name: str = ""
    description: str = ""
    values: tuple[ListValue, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"cle": self.key, "nom": self.name}
        if self.description:
            out["description"] = self.description
        out["valeurs"] = [v.mapping() for v in self.values]
        return out

    def value_set(self) -> set[str]:
        return {v.value for v in self.values}


@dataclass(frozen=True)
class CatalogKey:
    """Une clé d'une colonne à paires clé-valeur, avec le format de sa valeur."""

    key: str
    type: str = "texte"
    format: str = ""
    list_key: str = ""
    description: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"cle": self.key, "type": self.type}
        if self.format:
            out["format"] = self.format
        if self.list_key:
            out["liste"] = self.list_key
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True)
class Multiple:
    """Une colonne qui contient une liste : valeurs simples (`V1|V2`), ou paires clé-valeur
    (`CLE=VALEUR|CLE=VALEUR`) quand `pair` est posé, avec leur catalogue de clés."""

    separator: str
    pair: str = ""
    keys: tuple[CatalogKey, ...] = ()

    @property
    def pairs(self) -> bool:
        return bool(self.pair)

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"separateur": self.separator}
        if self.pair:
            out["paire"] = self.pair
        if self.keys:
            out["cles"] = [k.mapping() for k in self.keys]
        return out

    def key_set(self) -> set[str]:
        return {k.key for k in self.keys}


@dataclass(frozen=True)
class Column:
    name: str
    type: str = "texte"
    # Longueur maximale (indicative) ; None : non dite. 0 ou moins : invalide.
    length: int | None = None
    format: str = ""
    example: str = ""
    description: str = ""
    obligation: str = OPTIONAL
    list_key: str = ""
    multiple: Multiple | None = None

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"nom": self.name, "type": self.type}
        if self.length is not None:
            out["longueur"] = self.length
        if self.format:
            out["format"] = self.format
        if self.example:
            out["exemple"] = self.example
        if self.description:
            out["description"] = self.description
        out["obligation"] = self.obligation
        if self.list_key:
            out["liste"] = self.list_key
        if self.multiple is not None:
            out["plusieurs"] = self.multiple.mapping()
        return out


@dataclass(frozen=True)
class Shape:
    """La forme d'un fichier. Seul le type `separateur` existe aujourd'hui."""

    kind: str = SHAPE_SEPARATED
    separator: str = ";"
    encoding: str = "utf-8"
    bom: bool = False
    header: bool = False
    quote: str = ""
    escape: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": self.kind,
            "separateur": self.separator,
            "encodage": self.encoding,
            "bom": self.bom,
            "entete": self.header,
        }
        if self.quote:
            out["guillemet"] = self.quote
        if self.escape:
            out["echappement"] = self.escape
        return out


@dataclass(frozen=True)
class Cell:
    """La règle d'une colonne pour une valeur de la colonne qui commande. Une colonne sans
    case garde son obligation par défaut, et tout ce que sa liste permet."""

    column: str
    obligation: str = ""
    values: tuple[str, ...] = ()
    keys: tuple[str, ...] = ()
    note: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"colonne": self.column}
        if self.obligation:
            out["obligation"] = self.obligation
        if self.values:
            out["valeurs"] = list(self.values)
        if self.keys:
            out["cles"] = list(self.keys)
        if self.note:
            out["note"] = self.note
        return out


@dataclass(frozen=True)
class Rule:
    """Les règles d'une valeur de la colonne qui commande."""

    value: str
    emitter: str = ""
    description: str = ""
    cells: tuple[Cell, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"valeur": self.value}
        if self.emitter:
            out["emetteur"] = self.emitter
        if self.description:
            out["description"] = self.description
        if self.cells:
            out["colonnes"] = [c.mapping() for c in self.cells]
        return out

    def cell(self, column: str) -> Cell | None:
        return next((c for c in self.cells if c.column == column), None)


@dataclass(frozen=True)
class DataFile:
    """Un fichier échangé. La clé est figée : les flux de la carte la désignent."""

    key: str
    name: str = ""
    description: str = ""
    emitters: tuple[str, ...] = ()
    name_pattern: str = ""
    shape: Shape = field(default_factory=Shape)
    columns: tuple[Column, ...] = ()
    controlled_by: str = ""
    rules: tuple[Rule, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"cle": self.key, "nom": self.name}
        if self.description:
            out["description"] = self.description
        if self.emitters:
            out["emetteurs"] = list(self.emitters)
        if self.name_pattern:
            out["modele_nom"] = self.name_pattern
        out["forme"] = self.shape.mapping()
        out["colonnes"] = [c.mapping() for c in self.columns]
        if self.controlled_by:
            out["commande"] = self.controlled_by
        if self.rules:
            out["regles"] = [r.mapping() for r in self.rules]
        return out

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)

    def rule(self, value: str) -> Rule | None:
        return next((r for r in self.rules if r.value == value), None)


@dataclass(frozen=True)
class FilesSpec:
    """Le contenu complet d'une version d'un contrat de fichiers."""

    parties: tuple[Party, ...] = ()
    files: tuple[DataFile, ...] = ()
    lists: tuple[ValueList, ...] = ()

    def mapping(self) -> dict[str, Any]:
        return {
            "parties": [p.mapping() for p in self.parties],
            "fichiers": [f.mapping() for f in self.files],
            "listes": [v.mapping() for v in self.lists],
        }

    def party(self, key: str) -> Party | None:
        return next((p for p in self.parties if p.key == key), None)

    def file(self, key: str) -> DataFile | None:
        return next((f for f in self.files if f.key == key), None)

    def value_list(self, key: str) -> ValueList | None:
        return next((v for v in self.lists if v.key == key), None)


class FilesUnreadable(Exception):
    """Le contenu d'une version ne se lit pas (YAML illisible, ou pas un objet)."""


# --- Lecture et écriture du YAML --------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _strings(value: Any) -> tuple[str, ...]:
    return tuple(_text(v) for v in value if v is not None) if isinstance(value, list) else ()


def _flag(value: Any) -> bool:
    return value is True


def _length(value: Any) -> int | None:
    """La longueur lue : un entier ; absente : None ; autre chose (texte, booléen) : 0,
    signalé comme invalide."""
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return 0


def _parse_multiple(value: Any) -> Multiple | None:
    if not isinstance(value, dict):
        return None
    return Multiple(
        separator=_text(value.get("separateur")),
        pair=_text(value.get("paire")),
        keys=tuple(
            CatalogKey(
                key=_text(row.get("cle")),
                type=_text(row.get("type")) or "texte",
                format=_text(row.get("format")),
                list_key=_text(row.get("liste")),
                description=_text(row.get("description")),
            )
            for row in _rows(value.get("cles"))
        ),
    )


def _parse_column(row: dict[str, Any]) -> Column:
    return Column(
        name=_text(row.get("nom")),
        type=_text(row.get("type")) or "texte",
        length=_length(row.get("longueur")),
        format=_text(row.get("format")),
        example=_text(row.get("exemple")),
        description=_text(row.get("description")),
        obligation=_text(row.get("obligation")) or OPTIONAL,
        list_key=_text(row.get("liste")),
        multiple=_parse_multiple(row.get("plusieurs")),
    )


def _parse_shape(value: Any) -> Shape:
    data = value if isinstance(value, dict) else {}
    return Shape(
        kind=_text(data.get("type")) or SHAPE_SEPARATED,
        separator=_text(data.get("separateur")),
        encoding=_text(data.get("encodage")),
        bom=_flag(data.get("bom")),
        header=_flag(data.get("entete")),
        quote=_text(data.get("guillemet")),
        escape=_text(data.get("echappement")),
    )


def _parse_rule(row: dict[str, Any]) -> Rule:
    return Rule(
        value=_text(row.get("valeur")),
        emitter=_text(row.get("emetteur")),
        description=_text(row.get("description")),
        cells=tuple(
            Cell(
                column=_text(cell.get("colonne")),
                obligation=_text(cell.get("obligation")),
                values=_strings(cell.get("valeurs")),
                keys=_strings(cell.get("cles")),
                note=_text(cell.get("note")),
            )
            for cell in _rows(row.get("colonnes"))
        ),
    )


def _parse_file(row: dict[str, Any]) -> DataFile:
    return DataFile(
        key=_text(row.get("cle")),
        name=_text(row.get("nom")),
        description=_text(row.get("description")),
        emitters=_strings(row.get("emetteurs")),
        name_pattern=_text(row.get("modele_nom")),
        shape=_parse_shape(row.get("forme")),
        columns=tuple(_parse_column(c) for c in _rows(row.get("colonnes"))),
        controlled_by=_text(row.get("commande")),
        rules=tuple(_parse_rule(r) for r in _rows(row.get("regles"))),
    )


def parse_files(text: str) -> FilesSpec:
    """Le contenu d'une version, lu sans le contrôler (`spec_problems`). Un texte vide est
    une version vide. Lève FilesUnreadable pour un YAML illisible ou qui n'est pas un
    objet."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise FilesUnreadable(str(exc).splitlines()[0]) from None
    if data is None:
        return FilesSpec()
    if not isinstance(data, dict):
        raise FilesUnreadable("objet attendu")
    return spec_from_mapping(data)


def spec_from_mapping(data: dict[str, Any]) -> FilesSpec:
    """Le contenu d'une version depuis sa forme YAML déjà chargée (`parties`, `fichiers`,
    `listes`), sans le contrôler : ce que `parse_files` lit, et ce qu'un agent écrit par
    les primitives MCP (ticket 5a6c232e)."""
    return FilesSpec(
        parties=tuple(
            Party(key=_text(r.get("cle")), name=_text(r.get("nom")))
            for r in _rows(data.get("parties"))
        ),
        files=tuple(_parse_file(r) for r in _rows(data.get("fichiers"))),
        lists=tuple(
            ValueList(
                key=_text(r.get("cle")),
                name=_text(r.get("nom")),
                description=_text(r.get("description")),
                values=tuple(
                    ListValue(value=_text(v.get("valeur")), description=_text(v.get("description")))
                    for v in _rows(r.get("valeurs"))
                ),
            )
            for r in _rows(data.get("listes"))
        ),
    )


def dump_files(spec: FilesSpec) -> str:
    """Le YAML du contenu d'une version : même contenu, mêmes octets."""
    return dump_model(spec.mapping())


# --- Contrôles à la lecture ----------------------------------------------------------------


def is_valid_item_key(key: str) -> bool:
    """Clé d'une partie, d'un fichier ou d'une liste."""
    return bool(_KEY.fullmatch(key))


def is_valid_value(value: str) -> bool:
    return bool(_VALUE.fullmatch(value))


def _known_encoding(name: str) -> bool:
    try:
        codecs.lookup(name)
    except LookupError:
        return False
    return True


class _Checker:
    """Accumule les problèmes d'une version, chacun avec la clé en cause : `detail`
    commence par le nom de la version, `field` désigne l'élément (`versions[0].fichiers[1]
    .colonnes[2]`)."""

    def __init__(self, path: str, rank: int, version: str) -> None:
        self.path, self.rank, self.version = path, rank, version
        self.out: list[Problem] = []

    def add(self, code: str, label: str, where: str) -> None:
        detail = f"{self.version} · {label}" if label else self.version
        self.out.append(
            Problem(self.path, code, detail, self.rank, f"versions[{self.rank}]{where}")
        )


def _check_unique_keys(
    check: _Checker, items: list[tuple[str, str]], where: str, valid: Any
) -> set[str]:
    """Contrôle des clés (valides, uniques) ; rend celles qui sont valables."""
    seen: set[str] = set()
    for rank, (key, label) in enumerate(items):
        at = f"{where}[{rank}]"
        if key in seen:
            check.add("contract_files_duplicate", label, at)
        elif not valid(key):
            check.add("contract_files_key_invalid", label, at)
        seen.add(key)
    return {k for k, _ in items if valid(k)}


def _check_lists(check: _Checker, spec: FilesSpec) -> None:
    _check_unique_keys(check, [(v.key, v.key) for v in spec.lists], ".listes", is_valid_item_key)
    for rank, value_list in enumerate(spec.lists):
        seen: set[str] = set()
        for at, item in enumerate(value_list.values):
            label = f"{value_list.key} · {item.value}"
            where = f".listes[{rank}].valeurs[{at}]"
            if item.value in seen:
                check.add("contract_files_duplicate", label, where)
            elif not is_valid_value(item.value):
                check.add("contract_files_value_invalid", label, where)
            seen.add(item.value)


def _check_column(
    check: _Checker, spec: FilesSpec, data_file: DataFile, column: Column, where: str
) -> None:
    label = f"{data_file.key} · {column.name}"
    if column.type not in COLUMN_TYPES:
        check.add("contract_files_column_type_unknown", f"{label} · {column.type}", where)
    if column.length is not None and column.length <= 0:
        check.add("contract_files_length_invalid", label, where)
    if column.obligation not in OBLIGATIONS:
        check.add("contract_files_obligation_unknown", f"{label} · {column.obligation}", where)
    if column.list_key and spec.value_list(column.list_key) is None:
        check.add("contract_files_list_unknown", f"{label} · {column.list_key}", where)
    multiple = column.multiple
    if multiple is None:
        return
    if not multiple.separator:
        check.add("contract_files_separator_missing", label, where)
    if multiple.keys and not multiple.pairs:
        check.add("contract_files_separator_missing", f"{label} · paire", where)
    seen: set[str] = set()
    for rank, key in enumerate(multiple.keys):
        key_label = f"{label} · {key.key}"
        at = f"{where}.plusieurs.cles[{rank}]"
        if key.key in seen:
            check.add("contract_files_duplicate", key_label, at)
        elif not _CATALOG_KEY.fullmatch(key.key):
            check.add("contract_files_value_invalid", key_label, at)
        seen.add(key.key)
        if key.type not in COLUMN_TYPES:
            check.add("contract_files_column_type_unknown", f"{key_label} · {key.type}", at)
        if key.list_key and spec.value_list(key.list_key) is None:
            check.add("contract_files_list_unknown", f"{key_label} · {key.list_key}", at)


def _check_rules(check: _Checker, spec: FilesSpec, data_file: DataFile, where: str) -> None:
    control = data_file.column(data_file.controlled_by) if data_file.controlled_by else None
    if data_file.controlled_by and control is None:
        check.add(
            "contract_files_control_column_unknown",
            f"{data_file.key} · {data_file.controlled_by}",
            f"{where}.commande",
        )
    elif control is not None and not control.list_key:
        check.add("contract_files_control_column_no_list", f"{data_file.key} · {control.name}",
                  f"{where}.commande")  # fmt: skip
    if data_file.rules and not data_file.controlled_by:
        check.add("contract_files_rule_without_control", data_file.key, f"{where}.regles")
    control_list = (
        spec.value_list(control.list_key) if control is not None and control.list_key else None
    )
    seen: set[str] = set()
    for rank, rule in enumerate(data_file.rules):
        label = f"{data_file.key} · {rule.value}"
        at = f"{where}.regles[{rank}]"
        if rule.value in seen:
            check.add("contract_files_duplicate", label, at)
        elif control_list is not None and rule.value not in control_list.value_set():
            check.add("contract_files_rule_value_unknown", label, at)
        seen.add(rule.value)
        if rule.emitter and spec.party(rule.emitter) is None:
            check.add("contract_files_party_unknown", f"{label} · {rule.emitter}", at)
        _check_cells(check, spec, data_file, rule, at)


def _check_cells(
    check: _Checker, spec: FilesSpec, data_file: DataFile, rule: Rule, where: str
) -> None:
    seen: set[str] = set()
    for rank, cell in enumerate(rule.cells):
        label = f"{data_file.key} · {rule.value} · {cell.column}"
        at = f"{where}.colonnes[{rank}]"
        if cell.column in seen:
            check.add("contract_files_duplicate", label, at)
            continue
        seen.add(cell.column)
        column = data_file.column(cell.column)
        if column is None:
            check.add("contract_files_rule_column_unknown", label, at)
            continue
        if cell.obligation and cell.obligation not in OBLIGATIONS:
            check.add("contract_files_obligation_unknown", f"{label} · {cell.obligation}", at)
        allowed = spec.value_list(column.list_key) if column.list_key else None
        for value in cell.values:
            if allowed is None or value not in allowed.value_set():
                check.add("contract_files_value_not_allowed", f"{label} · {value}", at)
        keys = column.multiple.key_set() if column.multiple and column.multiple.pairs else set()
        for key in cell.keys:
            if key not in keys:
                check.add("contract_files_key_not_allowed", f"{label} · {key}", at)


def _check_file(check: _Checker, spec: FilesSpec, rank: int, data_file: DataFile) -> None:
    where = f".fichiers[{rank}]"
    if not data_file.name.strip():
        check.add("contract_files_name_missing", data_file.key, where)
    for emitter in data_file.emitters:
        if spec.party(emitter) is None:
            check.add("contract_files_party_unknown", f"{data_file.key} · {emitter}", where)
    shape = data_file.shape
    if shape.kind not in SHAPES:
        check.add(
            "contract_files_shape_invalid", f"{data_file.key} · {shape.kind}", f"{where}.forme"
        )
    else:
        if not shape.separator:
            check.add("contract_files_separator_missing", data_file.key, f"{where}.forme")
        if not shape.encoding or not _known_encoding(shape.encoding):
            check.add("contract_files_encoding_unknown", f"{data_file.key} · {shape.encoding}",
                      f"{where}.forme")  # fmt: skip
        if len(shape.quote) > 1 or len(shape.escape) > 1:
            check.add("contract_files_shape_invalid", data_file.key, f"{where}.forme")
    if not data_file.columns:
        check.add("contract_files_file_no_column", data_file.key, f"{where}.colonnes")
    seen: set[str] = set()
    for at, column in enumerate(data_file.columns):
        column_where = f"{where}.colonnes[{at}]"
        if not column.name.strip():
            check.add("contract_files_name_missing", f"{data_file.key} · #{at + 1}", column_where)
            continue
        if column.name in seen:
            check.add("contract_files_duplicate", f"{data_file.key} · {column.name}", column_where)
            continue
        seen.add(column.name)
        _check_column(check, spec, data_file, column, column_where)
    _check_rules(check, spec, data_file, where)


def spec_problems(spec: FilesSpec, path: str, rank: int, version: str) -> list[Problem]:
    """Les problèmes du contenu d'une version (la `rank`-ième du manifeste `path`), chacun
    avec la clé en cause ; signalés, jamais supprimés. Seuls ceux de `SIGNALED` ne bloquent
    pas une écriture."""
    check = _Checker(path, rank, version)
    _check_unique_keys(check, [(p.key, p.key) for p in spec.parties], ".parties", is_valid_item_key)
    _check_lists(check, spec)
    _check_unique_keys(check, [(f.key, f.key) for f in spec.files], ".fichiers", is_valid_item_key)
    for rank_file, data_file in enumerate(spec.files):
        if is_valid_item_key(data_file.key):
            _check_file(check, spec, rank_file, data_file)
    return check.out
