"""Fichiers d'un domaine (tickets docflow bfae2d97 puis 8962ed8d).

Gael, 23/11/2026 : un **domaine** = un **modèle sémantique Ossie**. Gael, 05/12/2026 :
un jeu de fichiers **par dataset**, tous nommés d'après le domaine. Pour un domaine
`<domaine>`, dans `domaines/` à la racine du dépôt de l'espace, à plat :

| Fichier | Contenu |
|---|---|
| `<domaine>.domain.yaml` | le domaine : libellé, description, ordre des datasets, |
| | relations, métriques (avec leurs datasets et leur type), références. Toujours |
| | écrit ; le domaine existe dès que ce fichier existe |
| `<domaine>.<nom>.dataset.yaml` | **un** dataset consultable (table, vue) — document |
| | Ossie 0.1.1 standard : un seul modèle, nommé comme le domaine, ce seul dataset |
| `<domaine>.<nom>.vdataset.yaml` | **un** dataset non consultable (classe de code, |
| | contrat…) — même forme |
| `<domaine>.<nom>.extend.yaml` | ce qui sort de la norme pour ce dataset (asset, |
| | dérivé ; par champ : propriété d'origine, type, lien de référentiel) |
| `<domaine>.class.yaml` | la mise en page du diagramme du domaine entier (ticket |
| | 05744921) : la position de chaque boîte, par le nom de son dataset, et les GUID |
| | des clichés exposés du diagramme (`cliches`, ticket 91a40b5e). Rien d'autre |
| `<domaine>.<nom>.class.yaml` | la mise en page du diagramme consultable depuis ce |
| | dataset — même forme. Écrit seulement s'il y a au moins une position ou un GUID |
| `<domaine>.<nom>.diagram.class.yaml` | un diagramme ajouté au domaine (ticket |
| | 579e0064) : son nom, les datasets choisis (ici ou dans d'autres domaines, par |
| | domaine et nom) avec leur position, ses liens propres, purement graphiques, et |
| | les GUID de ses clichés exposés |

`<domaine>` est le slug du domaine ; `<nom>` est le slug du nom du dataset
(`slugs.slugify` : 64 caractères au plus), le vrai nom restant dans le fichier (`name`).
Un slug ne contient jamais de point : un nom de fichier se découpe donc sans
ambiguïté. Deux datasets d'un domaine n'ont jamais le même slug, même si l'un est
consultable et l'autre virtuel.
La nature d'un dataset (consultable ou virtuel) est portée par le suffixe de son
fichier, et par lui seul.

« La priorité est bien de garder les standards non altérés » (Gael) : aucune donnée
propre à Ossie-studio dans un `.dataset.yaml` ou un `.vdataset.yaml`, pas de
`custom_extensions`. Chacun est validé contre le JSON Schema officiel embarqué
(`schemas/osi-schema-0.1.1.json`) avant d'être écrit, et à la lecture.

`<domaine>.domain.yaml` n'est pas un document Ossie (la norme exige au moins un
dataset par modèle) : il a son propre schéma (`DOMAIN_SCHEMA`). Les relations et les
métriques y gardent les clés de la norme, pour que le document Ossie complet d'un
domaine s'assemble sans transformation (`_ossie_document`, ticket 02705240).

**Document Ossie complet, assemblé à la demande** (ticket 02705240, décisions de Gael du
5 décembre 2026) : `assemble_ossie_document` rend, pour une nature de datasets, le modèle
complet du domaine (ses datasets, leurs relations, leurs métriques) en un seul document
Ossie 0.1.1 standard, validé contre le schéma officiel. Il est calculé depuis les fichiers
du domaine à chaque demande et **jamais écrit** : les fichiers du domaine restent la seule
source. Son nom de téléchargement : `<domaine>.ossie.yaml` (consultable),
`<domaine>.virtuel.ossie.yaml` (virtuel) — ceux des fichiers d'avant le ticket 8962ed8d,
dont il garde le contenu à l'octet près.

Les fichiers d'avant le ticket 8962ed8d (`<nom>.ossie.yaml`, `<nom>.virtuel.ossie.yaml`,
`<nom>.extend.yaml` au niveau du domaine) ne sont plus ni lus ni écrits.

Un fichier de mise en page ou de diagramme ajouté n'est ni un domaine ni un dataset : le
domaine se lit sans lui. Le texte d'un diagramme est généré à chaque ouverture
(`domains/diagram.py`) et n'est jamais rangé ; seule la mise en page l'est (`read_layout`,
`write_layout`). Elle suit les datasets à chaque écriture du domaine : un dataset retiré ou
renommé emporte ou renomme ses positions et son fichier, et la suppression du domaine les
emporte tous. Un diagramme ajouté (`write_added_diagram`) ne copie rien d'un domaine : les
liens issus des relations et des références sont reconstruits à chaque ouverture ; un
dataset renommé y prend son nouveau nom, un dataset retiré y reste (« introuvable »).

Les GUID des clichés exposés d'un diagramme (ticket 91a40b5e, décision de Gael du 10
décembre 2026) vivent dans son fichier de mise en page, sous `cliches`. Seul
`write_diagram_pointers` les écrit ; toute autre écriture d'un de ces fichiers les garde, et
un fichier renommé (dataset ou diagramme ajouté renommé) les emporte : le cliché suit son
diagramme sans perdre son lien. Un diagramme qui disparaît (dataset retiré, diagramme
ajouté ou domaine supprimé) les emporte avec lui.

Ce module est la **seule** porte d'écriture des fichiers d'un domaine.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ossie_studio.diagram_text import position_of
from ossie_studio.parsers.conventions import (
    SchemaReadError,
    check_json_types,
    dump_schema,
    is_schema_name,
    load_schema,
)
from ossie_studio.roundtrip import write_document
from ossie_studio.slugs import slugify
from ossie_studio.snapshots.pointers import POINTERS_KEY, is_snapshot_id
from ossie_studio.sources.paths import ASSETS_DIR, SOURCES_DIR, is_valid_source_slug
from ossie_studio.tree_guard import crosses_link, is_plain_dir, is_plain_file

DOMAINS_DIR = "domaines"
OSSIE_VERSION = "0.1.1"
# Genre d'un fichier de domaine : l'avant-dernière partie de son nom.
DOMAIN_KIND = "domain"
DATASET_KIND = "dataset"
VIRTUAL_KIND = "vdataset"
EXTEND_KIND = "extend"
CLASS_KIND = "class"
# `<domaine>.<nom>.diagram.class.yaml` : un diagramme ajouté au domaine (ticket 579e0064).
DIAGRAM_KIND = "diagram"
DOMAIN_VERSION = 1
EXTEND_VERSION = 1
CLASS_VERSION = 1
DIAGRAM_VERSION = 1
# Dialecte des expressions : le nom de la colonne (consultable) ou de la
# propriété (virtuel) ; Ossie exige au moins une expression par champ.
DIALECT = "ANSI_SQL"

_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SCHEMA_FILE = Path(__file__).parent / "schemas" / "osi-schema-0.1.1.json"
_YAML = "yaml"
# Genres des fichiers propres à un dataset, et genres au niveau du domaine.
_DATASET_KINDS = frozenset({DATASET_KIND, VIRTUAL_KIND, EXTEND_KIND, CLASS_KIND})
_DOMAIN_KINDS = frozenset({DOMAIN_KIND, CLASS_KIND})


class DomainError(ValueError):
    """Domaine refusé (nom, document invalide, incohérence). `code` est stable."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def is_valid_domain_name(name: str) -> bool:
    # `fullmatch` et non `match` (ticket 8f1b381c) : avec `match`, le `$` de `_NAME`
    # accepte un saut de ligne final, et `ventes\n` devenait un fichier de domaine.
    return bool(name) and len(name) <= 64 and bool(_NAME.fullmatch(name))


# --- Noms de fichiers -----------------------------------------------------------


def dataset_slug(name: str) -> str:
    """Le `<nom>` des fichiers d'un dataset : le slug de son nom (64 caractères au
    plus, ticket e5f34151 : deux noms longs qui ne diffèrent qu'après la coupe ont le
    même), vide si le nom n'a ni lettre ni chiffre exploitable (refusé par
    `check_domain`, jamais remplacé par un nom de repli)."""
    return slugify(name, fallback="")


def domain_file(domain: str) -> str:
    return f"{domain}.{DOMAIN_KIND}.{_YAML}"


def dataset_file(domain: str, dataset: str, consultable: bool) -> str:
    """Le fichier du dataset nommé `dataset` : sa nature est dans le suffixe."""
    kind = DATASET_KIND if consultable else VIRTUAL_KIND
    return f"{domain}.{dataset_slug(dataset)}.{kind}.{_YAML}"


def extend_file(domain: str, dataset: str) -> str:
    return f"{domain}.{dataset_slug(dataset)}.{EXTEND_KIND}.{_YAML}"


def layout_file(domain: str, dataset: str | None = None) -> str:
    """Le fichier de mise en page du diagramme du domaine entier, ou de celui qu'on
    consulte depuis le dataset nommé `dataset` : le même `<nom>` que ses autres fichiers."""
    if dataset is None:
        return f"{domain}.{CLASS_KIND}.{_YAML}"
    return f"{domain}.{dataset_slug(dataset)}.{CLASS_KIND}.{_YAML}"


def diagram_file(domain: str, slug: str) -> str:
    """Le fichier d'un diagramme ajouté au domaine (ticket 579e0064), d'après le slug de son
    nom : distinct de la mise en page d'un dataset (`<domaine>.<nom>.class.yaml`)."""
    return f"{domain}.{slug}.{DIAGRAM_KIND}.{CLASS_KIND}.{_YAML}"


@dataclass(frozen=True, order=True)
class DomainFile:
    """Un fichier de `domaines/` reconnu par son nom."""

    name: str  # nom du fichier
    domain: str
    kind: str  # domain | dataset | vdataset | extend | class | diagram
    # Slug du dataset (ou du diagramme ajouté) ; vide pour un fichier au niveau du domaine.
    dataset: str = ""


def parse_file_name(name: str) -> DomainFile | None:
    """Le fichier de domaine que désigne ce nom de fichier, None pour tout autre nom
    (dont les fichiers d'avant le ticket 8962ed8d, ignorés). Un slug ne contient pas
    de point : `<domaine>.<genre>.yaml` ou `<domaine>.<nom>.<genre>.yaml`."""
    parts = name.split(".")
    if parts[-1] != _YAML or not is_valid_domain_name(parts[0]):
        return None
    if len(parts) == 3 and parts[1] in _DOMAIN_KINDS:
        return DomainFile(name, parts[0], parts[1])
    if len(parts) == 4 and parts[2] in _DATASET_KINDS and _NAME.fullmatch(parts[1]):
        return DomainFile(name, parts[0], parts[2], parts[1])
    if len(parts) == 5 and parts[2:4] == [DIAGRAM_KIND, CLASS_KIND] and _NAME.fullmatch(parts[1]):
        return DomainFile(name, parts[0], DIAGRAM_KIND, parts[1])
    return None


def domain_files(names: Iterable[str], domain: str) -> list[DomainFile]:
    """Les fichiers du domaine parmi ces noms de fichiers de `domaines/`, triés par
    nom. Le domaine `ventes` n'a aucun fichier du domaine `ventes-b2b`."""
    found = (parse_file_name(name) for name in names)
    return sorted(f for f in found if f is not None and f.domain == domain)


def _directory(root: Path) -> list[str]:
    """Les fichiers de `domaines/`. Règle de sécurité (ticket 15e80eea) : aucun lien
    symbolique du dépôt n'est suivi (`tree_guard`) — ni le dossier, ni un fichier ; un
    lien désigne un fichier du serveur, que la lecture du domaine rendrait à l'écran.
    Toute lecture d'un domaine part de cette liste."""
    base = root / DOMAINS_DIR
    if not is_plain_dir(root, base):
        return []
    return [f.name for f in base.iterdir() if f.is_file() and not f.is_symlink()]


def _writable_base(root: Path) -> Path:
    """`domaines/`, où écrire ; refusé (`draft_path_invalid`) si le dossier est un lien
    symbolique : l'écriture irait dans un dossier du serveur (ticket 15e80eea)."""
    base = root / DOMAINS_DIR
    if crosses_link(root, base):
        raise DomainError("draft_path_invalid", DOMAINS_DIR)
    return base


def _own_target(file: Path) -> Path:
    """Un fichier de `domaines/` à écrire (dossier déjà contrôlé : `_writable_base`) ;
    refusé si c'est un lien symbolique, jamais suivi ni remplacé (ticket 15e80eea)."""
    if file.is_symlink():
        raise DomainError("draft_path_invalid", file.name)
    return file


def domain_file_names(root: Path, name: str, *, layouts: bool = True) -> list[str]:
    """Les noms des fichiers du domaine présents dans la copie `root`, triés ; sans les
    diagrammes (mises en page `.class.yaml` et diagrammes ajoutés) si `layouts` est faux."""
    return [
        f.name
        for f in domain_files(_directory(root), name)
        if layouts or f.kind not in (CLASS_KIND, DIAGRAM_KIND)
    ]


# --- Modèle en mémoire ----------------------------------------------------------


@dataclass(frozen=True)
class AssetRef:
    """L'asset d'origine d'un dataset dérivé : `sources/<source>/assets/<path>`."""

    source: str
    path: str

    def is_valid(self) -> bool:
        """Un slug de source et un nom `<clé>.schema.yaml` directement sous `assets/`.

        Ticket df6793fa : le `.extend.yaml` est du contenu du dépôt, poussé hors de
        l'application ; un `path` à `..`, absolu ou en sous-dossier ferait lire les
        assets d'un autre espace. Le contrôle dit ce qui est accepté (pas « filtrer
        `..` », qui laisserait passer un chemin absolu)."""
        return is_valid_source_slug(self.source) and is_schema_name(self.path)


def asset_file(root: Path, ref: AssetRef) -> Path | None:
    """Le fichier de l'asset `ref` dans la vue `root`, s'il est valide et présent,
    atteint sans lien symbolique ; sinon None, que les lecteurs traitent comme un asset
    absent (ticket df6793fa : « asset absent » plutôt qu'un domaine illisible)."""
    if not ref.is_valid():
        return None
    file = root / SOURCES_DIR / ref.source / ASSETS_DIR / ref.path
    return file if is_plain_file(root, file) else None


@dataclass
class DomainField:
    name: str
    expression: str  # nom de colonne (consultable) ou de propriété (virtuel)
    description: str = ""
    label: str = ""
    datatype: str = ""  # extension : Ossie 0.1.1 n'a pas de type de champ
    property: str = ""  # extension : propriété de l'asset d'origine
    # Extension (tickets 65235f64, 80bb56af) : lien vers une propriété de
    # référentiel, `{schema, property, group?}` comme sur un asset. Ossie n'a pas
    # cette notion : rangé dans le `.extend.yaml`, jamais dans le document Ossie.
    referentiel: dict[str, str] | None = None


@dataclass
class Dataset:
    name: str
    source: str
    consultable: bool
    derived: bool
    asset: AssetRef | None = None
    description: str = ""
    fields: list[DomainField] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    unique_keys: list[list[str]] = field(default_factory=list)


@dataclass
class Relationship:
    """Relation Ossie : clé étrangère `from_columns` (côté plusieurs) → `to_columns`."""

    name: str
    from_dataset: str
    to_dataset: str
    from_columns: list[str]
    to_columns: list[str]


@dataclass
class Reference:
    """Lien d'objet entre deux datasets (une propriété qui pointe vers un autre
    objet), sans colonne de clé : inexprimable en relation Ossie 0.1.1, il vit
    dans `<domaine>.domain.yaml`."""

    name: str
    from_dataset: str
    field: str
    to_dataset: str
    kind: str  # field | list | map
    cardinality: str = ""  # « n:1 », « 1:n »… (affichage)


@dataclass
class Metric:
    """Métrique de modèle Ossie (ticket 68acadff ; option « modèle seul » décidée par
    Gael le 29/11/2026). Elle garde la forme standard (`name`, `expression`,
    `description`) dans `<domaine>.domain.yaml` ; les datasets sur lesquels elle porte
    et son type sont des extensions, à côté d'elle dans le même fichier."""

    name: str
    expression: str
    datasets: list[str] = field(default_factory=list)  # extension
    datatype: str = ""  # extension, parmi `DATATYPES`
    description: str = ""
    # Nature de ses datasets (tous consultables, ou tous virtuels) : le document Ossie
    # complet où elle va (`_ossie_document`). Consultable quand ses datasets ne le
    # disent pas (métrique écrite à la main sans entrée d'extension).
    consultable: bool = True


@dataclass
class Domain:
    name: str  # slug : préfixe des fichiers et `name` du modèle Ossie
    description: str = ""
    # Libellé libre saisi à l'écran (règle libellé + slug de l'application) ;
    # hors norme Ossie, dans `<domaine>.domain.yaml`. Vide : on affiche le slug.
    label: str = ""
    datasets: list[Dataset] = field(default_factory=list)
    relationships: list[Relationship] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # lecture : incohérences signalées
    # Datasets renommés depuis la lecture (ancien nom → nouveau nom, `rename_dataset`) :
    # la prochaine écriture du domaine fait suivre leurs mises en page, puis vide cette
    # table. Une consigne d'écriture, pas un contenu du domaine : hors comparaison.
    renames: dict[str, str] = field(default_factory=dict, compare=False, repr=False)

    def dataset(self, name: str) -> Dataset | None:
        return next((d for d in self.datasets if d.name == name), None)

    def rename_dataset(self, old: str, new: str) -> None:
        """Note que le dataset `old` s'appelle désormais `new`, pour que ses mises en page
        le suivent à l'écriture (ticket 05744921). Deux renommages à la suite n'en font
        qu'un : le nom d'origine mène au dernier nom."""
        if old == new:
            return
        origin = next((first for first, last in self.renames.items() if last == old), old)
        self.renames[origin] = new
        if origin == new:
            del self.renames[origin]


Position = dict[str, float | int]


@dataclass
class Layout:
    """La mise en page d'un diagramme : la position `{x, y}` de chaque boîte, par le nom
    de son dataset (coin haut-gauche, en px à 100 %, comme dans l'annexe du composant).
    `ignored` : les noms qui ne sont pas des datasets du domaine, laissés de côté."""

    positions: dict[str, Position] = field(default_factory=dict)
    ignored: list[str] = field(default_factory=list)


@dataclass
class DiagramObject:
    """Un dataset choisi dans un diagramme ajouté : désigné par son domaine et son nom,
    jamais copié ; sa position s'il en a une."""

    domain: str
    dataset: str
    position: Position | None = None


@dataclass
class DiagramLink:
    """Un lien propre à un diagramme ajouté, entre deux datasets choisis (`(domaine,
    dataset)`) : purement graphique, il n'est jamais écrit dans un domaine."""

    source: tuple[str, str]
    target: tuple[str, str]
    label: str = ""


@dataclass
class AddedDiagram:
    """Un diagramme ajouté à un domaine (ticket 579e0064). `slug` : le `<nom>` de son
    fichier, tiré de `name`."""

    slug: str
    name: str
    objects: list[DiagramObject] = field(default_factory=list)
    links: list[DiagramLink] = field(default_factory=list)
    # Les GUID de ses clichés exposés (ticket 91a40b5e) : lus du fichier, jamais reçus de
    # l'écran ; seul `write_diagram_pointers` les change.
    pointers: list[str] = field(default_factory=list)


# --- Schémas --------------------------------------------------------------------


@cache
def _ossie_validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(_SCHEMA_FILE.read_text(encoding="utf-8")))


_STR = {"type": "string"}

# Types de champ d'Ossie-studio (ticket 9bfa21d7, Gael, 24/11/2026) : EXACTEMENT
# `$defs/DataType` d'Ossie 0.3 (`core-spec/ossie-schema.json`, apache/ossie),
# mêmes noms, même ordre. Ossie 0.1.1, celle qu'on écrit, n'a pas de type de
# champ : il vit dans le `.extend.yaml` du dataset, et passera dans le document
# Ossie sans conversion le jour où l'on adopte la 0.3. Seule liste du code : ne pas
# en écrire une seconde, ni y ajouter un type absent d'Ossie 0.3.
DATATYPES: tuple[str, ...] = (
    "String",
    "Integer",
    "Decimal",
    "Float",
    "Boolean",
    "Date",
    "Time",
    "DateTime",
    "DateTimeTz",
    "Opaque",
)
_STR_LIST = {"type": "array", "items": _STR}

# `<domaine>.<nom>.extend.yaml` : ce qui sort de la norme pour UN dataset. Sa nature
# (consultable ou virtuel) n'y est pas : le suffixe de son fichier la porte.
EXTEND_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Ossie-studio — extension d'un dataset de domaine",
    "type": "object",
    "required": ["version", "derived"],
    "additionalProperties": False,
    "properties": {
        "version": {"const": EXTEND_VERSION},
        "derived": {"type": "boolean"},
        "asset": {
            "type": "object",
            "additionalProperties": False,
            "required": ["source", "path"],
            "properties": {"source": _STR, "path": _STR},
        },
        "fields": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "property": _STR,
                    "datatype": {"enum": list(DATATYPES)},
                    "referentiel": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["schema", "property"],
                        "properties": {"schema": _STR, "property": _STR, "group": _STR},
                    },
                },
            },
        },
    },
}

_EXPRESSION = {
    "type": "object",
    "additionalProperties": False,
    "required": ["dialects"],
    "properties": {
        "dialects": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["dialect", "expression"],
                "properties": {"dialect": _STR, "expression": _STR},
            },
        }
    },
}

# `<domaine>.domain.yaml` : ce qui est au niveau du domaine. `relationships` et
# `metrics` ont les clés de la norme Ossie 0.1.1 (celles que le service conserve) ;
# le reste est propre à Ossie-studio.
DOMAIN_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Ossie-studio — domaine",
    "type": "object",
    "required": ["version"],
    "additionalProperties": False,
    "properties": {
        "version": {"const": DOMAIN_VERSION},
        "label": _STR,
        "description": _STR,
        # Ordre d'affichage des datasets, par leur nom. Les fichiers de datasets font
        # foi sur leur existence : un nom sans fichier est ignoré, un dataset absent
        # de la liste vient après les autres.
        "datasets": _STR_LIST,
        "relationships": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "from", "to", "from_columns", "to_columns"],
                "properties": {
                    "name": _STR,
                    "from": _STR,
                    "to": _STR,
                    "from_columns": _STR_LIST,
                    "to_columns": _STR_LIST,
                },
            },
        },
        "metrics": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "expression"],
                "properties": {"name": _STR, "expression": _EXPRESSION, "description": _STR},
            },
        },
        # Hors norme : par nom de métrique, les datasets sur lesquels elle porte et
        # son type.
        "metric_extensions": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"datasets": _STR_LIST, "datatype": {"enum": list(DATATYPES)}},
            },
        },
        "references": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "from", "field", "to", "kind"],
                "properties": {
                    "name": _STR,
                    "from": _STR,
                    "field": _STR,
                    "to": _STR,
                    "kind": {"enum": ["field", "list", "map"]},
                    "cardinality": _STR,
                },
            },
        },
    },
}


_NUMBER = {"type": "number"}
# Les GUID des clichés exposés d'un diagramme (ticket 91a40b5e) : facultatifs, un fichier
# d'avant reste valide.
_POINTERS = {"type": "array", "items": _STR}

# `<domaine>.class.yaml` et `<domaine>.<nom>.class.yaml` : la mise en page d'un diagramme
# (ticket 05744921). Seulement ce que la personne a rangé elle-même : la position de
# chaque boîte, par le nom de son dataset, et les GUID des clichés du diagramme. Rien de ce
# que le domaine sait déjà — ni texte du diagramme, ni colonnes, ni relations : toute
# autre clé est refusée.
CLASS_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Ossie-studio — mise en page d'un diagramme de domaine",
    "type": "object",
    "required": ["version", "positions"],
    "additionalProperties": False,
    "properties": {
        "version": {"const": CLASS_VERSION},
        "positions": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "additionalProperties": False,
                "required": ["x", "y"],
                "properties": {"x": _NUMBER, "y": _NUMBER},
            },
        },
        POINTERS_KEY: _POINTERS,
    },
}


_OBJECT_REF = {
    "type": "object",
    "additionalProperties": False,
    "required": ["domain", "dataset"],
    "properties": {"domain": _STR, "dataset": _STR},
}

# `<domaine>.<nom>.diagram.class.yaml` : un diagramme ajouté au domaine (ticket 579e0064,
# décisions de Gael du 6 décembre 2026). Les datasets choisis y sont seulement référencés
# (domaine et nom), avec leur position ; les liens issus des relations et des références
# Ossie n'y sont jamais (reconstruits à chaque ouverture) ; un lien propre au diagramme est
# purement graphique et ne porte qu'un libellé.
DIAGRAM_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Ossie-studio — diagramme ajouté à un domaine",
    "type": "object",
    "required": ["version", "name"],
    "additionalProperties": False,
    "properties": {
        "version": {"const": DIAGRAM_VERSION},
        "name": {"type": "string", "minLength": 1},
        "objects": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["domain", "dataset"],
                "properties": {
                    "domain": _STR,
                    "dataset": _STR,
                    "position": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["x", "y"],
                        "properties": {"x": _NUMBER, "y": _NUMBER},
                    },
                },
            },
        },
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from", "to"],
                "properties": {"from": _OBJECT_REF, "to": _OBJECT_REF, "label": _STR},
            },
        },
        POINTERS_KEY: _POINTERS,
    },
}


@cache
def _extend_validator() -> Draft202012Validator:
    return Draft202012Validator(EXTEND_SCHEMA)


@cache
def _class_validator() -> Draft202012Validator:
    return Draft202012Validator(CLASS_SCHEMA)


@cache
def _diagram_validator() -> Draft202012Validator:
    return Draft202012Validator(DIAGRAM_SCHEMA)


@cache
def _domain_validator() -> Draft202012Validator:
    return Draft202012Validator(DOMAIN_SCHEMA)


def _check(validator: Draft202012Validator, doc: Any, code: str, file: str) -> None:
    error = next(iter(sorted(validator.iter_errors(doc), key=lambda e: list(e.path))), None)
    if error is not None:
        where = "/".join(str(p) for p in error.absolute_path) or "(racine)"
        raise DomainError(code, f"{file} : {where} : {error.message}")


# --- Écriture -------------------------------------------------------------------


def _ossie_dataset(ds: Dataset) -> dict[str, Any]:
    out: dict[str, Any] = {"name": ds.name, "source": ds.source}
    if ds.description:
        out["description"] = ds.description
    if ds.primary_key:
        out["primary_key"] = list(ds.primary_key)
    if ds.unique_keys:
        out["unique_keys"] = [list(k) for k in ds.unique_keys]
    if ds.fields:
        out["fields"] = [_ossie_field(f) for f in ds.fields]
    return out


def _ossie_field(f: DomainField) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": f.name,
        "expression": {"dialects": [{"dialect": DIALECT, "expression": f.expression}]},
    }
    if f.label:
        out["label"] = f.label
    if f.description:
        out["description"] = f.description
    return out


def metric_consultable(metric: Metric, datasets: dict[str, Dataset]) -> bool:
    """La nature des datasets d'une métrique (vérifiés par `check_domain`), sinon celle
    qu'elle porte."""
    kinds = {datasets[d].consultable for d in metric.datasets if d in datasets}
    return kinds.pop() if len(kinds) == 1 else metric.consultable


def _ossie_metric(m: Metric) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": m.name,
        "expression": {"dialects": [{"dialect": DIALECT, "expression": m.expression}]},
    }
    if m.description:
        out["description"] = m.description
    return out


def _ossie_relationship(r: Relationship) -> dict[str, Any]:
    return {
        "name": r.name,
        "from": r.from_dataset,
        "to": r.to_dataset,
        "from_columns": list(r.from_columns),
        "to_columns": list(r.to_columns),
    }


def _ossie_document(domain: Domain, consultable: bool) -> dict[str, Any] | None:
    """Le document Ossie **complet** du domaine pour une nature de datasets : tous ses
    datasets consultables (ou virtuels), leurs relations et leurs métriques. Il n'est
    plus écrit dans `domaines/` (ticket 8962ed8d) ; gardé pour le document servi à la
    demande (ticket 02705240). None : aucun dataset de cette nature."""
    datasets = [d for d in domain.datasets if d.consultable == consultable]
    if not datasets:
        return None
    names = {d.name for d in datasets}
    by_name = {d.name: d for d in domain.datasets}
    metrics = [m for m in domain.metrics if metric_consultable(m, by_name) == consultable]
    relations = [
        r for r in domain.relationships if r.from_dataset in names and r.to_dataset in names
    ]
    model: dict[str, Any] = {"name": domain.name, "datasets": [_ossie_dataset(d) for d in datasets]}
    if domain.description:
        model["description"] = domain.description
    if relations:
        model["relationships"] = [_ossie_relationship(r) for r in relations]
    if metrics:
        model["metrics"] = [_ossie_metric(m) for m in metrics]
    return {"version": OSSIE_VERSION, "semantic_model": [model]}


def ossie_document_name(domain: str, consultable: bool) -> str:
    """Nom du document Ossie complet téléchargé (validé par Gael le 5 décembre 2026)."""
    return f"{domain}.ossie.yaml" if consultable else f"{domain}.virtuel.ossie.yaml"


def assemble_ossie_document(domain: Domain, consultable: bool) -> str:
    """Le document Ossie complet du domaine pour une nature de datasets, en YAML
    déterministe (`dump_schema` : mêmes octets à chaque demande). Le domaine est d'abord
    vérifié comme avant une écriture, et le document contre le schéma officiel : rien de
    partiel. Lève DomainError : une règle du domaine en cause, ou `domain_ossie_empty`
    (aucun dataset de cette nature : la norme en exige au moins un)."""
    check_domain(domain)
    doc = _ossie_document(domain, consultable)
    name = ossie_document_name(domain.name, consultable)
    if doc is None:
        raise DomainError("domain_ossie_empty", name)
    _check(_ossie_validator(), doc, "ossie_invalid", name)
    return dump_schema(doc)


def _dataset_document(domain: Domain, ds: Dataset) -> dict[str, Any]:
    """Le document Ossie d'un seul dataset : un modèle nommé comme le domaine, ce seul
    dataset, ni relation ni métrique (elles sont dans `<domaine>.domain.yaml`)."""
    return {
        "version": OSSIE_VERSION,
        "semantic_model": [{"name": domain.name, "datasets": [_ossie_dataset(ds)]}],
    }


def _extend_document(ds: Dataset) -> dict[str, Any]:
    doc: dict[str, Any] = {"version": EXTEND_VERSION, "derived": ds.derived}
    if ds.asset is not None:
        doc["asset"] = {"source": ds.asset.source, "path": ds.asset.path}
    fields = {
        f.name: {
            k: v
            for k, v in (
                ("property", f.property),
                ("datatype", f.datatype),
                ("referentiel", f.referentiel),
            )
            if v
        }
        for f in ds.fields
        if f.property or f.datatype or f.referentiel
    }
    if fields:
        doc["fields"] = fields
    return doc


def _ordered(datasets: list[Dataset]) -> list[Dataset]:
    """Ordre des datasets d'un domaine : les consultables, puis les virtuels, chacun
    dans son ordre. C'est l'ordre écrit, et celui que la lecture rend."""
    return sorted(datasets, key=lambda d: not d.consultable)


def _domain_document(domain: Domain) -> dict[str, Any]:
    doc: dict[str, Any] = {"version": DOMAIN_VERSION}
    if domain.label:
        doc["label"] = domain.label
    if domain.description:
        doc["description"] = domain.description
    if domain.datasets:
        doc["datasets"] = [d.name for d in _ordered(domain.datasets)]
    if domain.relationships:
        doc["relationships"] = [_ossie_relationship(r) for r in domain.relationships]
    if domain.metrics:
        doc["metrics"] = [_ossie_metric(m) for m in domain.metrics]
    extensions = {
        m.name: {k: v for k, v in (("datasets", list(m.datasets)), ("datatype", m.datatype)) if v}
        for m in domain.metrics
        if m.datasets or m.datatype
    }
    if extensions:
        doc["metric_extensions"] = extensions
    if domain.references:
        doc["references"] = [
            {
                k: v
                for k, v in (
                    ("name", r.name),
                    ("from", r.from_dataset),
                    ("field", r.field),
                    ("to", r.to_dataset),
                    ("kind", r.kind),
                    ("cardinality", r.cardinality),
                )
                if v
            }
            for r in domain.references
        ]
    return doc


def _check_dataset_names(domain: Domain) -> None:
    """Chaque dataset a un nom unique, et un slug non vide que nul autre ne porte : ses
    fichiers s'appellent `<domaine>.<slug>.*` (ticket 8962ed8d)."""
    names = [d.name for d in domain.datasets]
    duplicate = next((n for n in names if names.count(n) > 1), None)
    if duplicate:
        raise DomainError("dataset_name_taken", duplicate)
    holders: dict[str, str] = {}
    for ds in domain.datasets:
        slug = dataset_slug(ds.name)
        if not slug:
            # Aucune lettre latine ni chiffre (« ??? », un nom d'un autre alphabet) :
            # refusé, sans nom de repli. Le nom d'un dataset dérivé vient du titre de
            # son asset : le message dit lequel (Gael, 05/12/2026).
            asset = f" (asset {ds.asset.source}/{ds.asset.path})" if ds.asset else ""
            raise DomainError("dataset_slug_empty", f"{ds.name}{asset}")
        if slug in holders:
            # Le message nomme le dataset déjà présent.
            raise DomainError("dataset_slug_taken", holders[slug])
        holders[slug] = ds.name


def check_domain(domain: Domain) -> None:
    """Cohérence interne avant écriture : noms uniques, liens vers des datasets
    et des champs existants. Lève DomainError."""
    if not is_valid_domain_name(domain.name):
        raise DomainError("domain_name_invalid", domain.name)
    _check_dataset_names(domain)
    by_name = {d.name: d for d in domain.datasets}
    for r in domain.relationships:
        src, dst = by_name.get(r.from_dataset), by_name.get(r.to_dataset)
        if src is None or dst is None:
            raise DomainError("relationship_dataset_missing", r.name)
        if src.consultable != dst.consultable:
            # Question ouverte 4 de l'epic, refus gardé par Gael le 05/12/2026 : un
            # consultable et un virtuel ne sont pas dans le même document Ossie
            # complet ; pas de relation entre eux.
            raise DomainError("relationship_cross_document", r.name)
        if len(r.from_columns) != len(r.to_columns) or not r.from_columns:
            raise DomainError("relationship_columns_mismatch", r.name)
        # Les colonnes désignent des champs déclarés de leur dataset (ticket
        # 4e856094) : une relation vers un champ absent rendrait le modèle faux.
        for ds, columns in ((src, r.from_columns), (dst, r.to_columns)):
            declared = {f.name for f in ds.fields}
            missing = next((c for c in columns if c not in declared), None)
            if missing is not None:
                raise DomainError("relationship_column_unknown", f"{ds.name}.{missing}")
    for kind, links in (("relationship", domain.relationships), ("reference", domain.references)):
        seen = [link.name for link in links]
        duplicate = next((n for n in seen if seen.count(n) > 1), None)
        if duplicate:
            raise DomainError(f"{kind}_name_taken", duplicate)
    for ref in domain.references:
        if ref.from_dataset not in by_name or ref.to_dataset not in by_name:
            raise DomainError("reference_dataset_missing", ref.name)
    _check_metrics(domain, by_name)


def _check_metrics(domain: Domain, by_name: dict[str, Dataset]) -> None:
    """Métriques de modèle (ticket 68acadff) : nom unique, expression non vide, type
    connu, datasets existants et tous de la même nature."""
    names = [m.name for m in domain.metrics]
    duplicate = next((n for n in names if names.count(n) > 1), None)
    if duplicate:
        raise DomainError("metric_name_taken", duplicate)
    for m in domain.metrics:
        if not m.name.strip():
            raise DomainError("metric_name_required")
        if not m.expression.strip():
            raise DomainError("metric_expression_required", m.name)
        if m.datatype and m.datatype not in DATATYPES:
            raise DomainError("metric_datatype_invalid", f"{m.name} : {m.datatype}")
        missing = next((d for d in m.datasets if d not in by_name), None)
        if missing is not None:
            raise DomainError("metric_dataset_missing", f"{m.name}.{missing}")
        if len({by_name[d].consultable for d in m.datasets}) > 1:
            # Comme une relation : un consultable et un virtuel ne sont pas dans le
            # même document Ossie complet.
            raise DomainError("metric_cross_document", m.name)


def domain_documents(domain: Domain) -> dict[str, dict[str, Any]]:
    """Le document de chaque fichier du domaine, validé. Clés : noms de fichiers
    relatifs à `domaines/`. Un fichier de dataset absent d'ici n'a plus lieu d'être :
    `write_domain` le supprime."""
    check_domain(domain)
    out: dict[str, dict[str, Any]] = {}
    head = _domain_document(domain)
    _check(_domain_validator(), head, "domain_document_invalid", domain_file(domain.name))
    out[domain_file(domain.name)] = head
    for ds in _ordered(domain.datasets):
        file = dataset_file(domain.name, ds.name, ds.consultable)
        doc = _dataset_document(domain, ds)
        _check(_ossie_validator(), doc, "ossie_invalid", file)
        out[file] = doc
        file = extend_file(domain.name, ds.name)
        extend = _extend_document(ds)
        _check(_extend_validator(), extend, "extend_invalid", file)
        out[file] = extend
    return out


def render_domain(domain: Domain) -> dict[str, str]:
    """Texte neuf de chaque fichier du domaine."""
    return {name: dump_schema(doc) for name, doc in domain_documents(domain).items()}


# Fichiers qu'une écriture du domaine retire quand le modèle ne les produit plus : ceux
# d'un dataset retiré, renommé ou qui a changé de nature, et une extension orpheline.
_WRITTEN_KINDS = frozenset({DATASET_KIND, VIRTUAL_KIND, EXTEND_KIND})


def write_domain(root: Path, domain: Domain) -> None:
    """Écrit les fichiers du domaine dans la copie `root` (le brouillon). Tout est
    vérifié avant la première écriture : un domaine refusé ne touche aucun fichier."""
    documents = domain_documents(domain)
    base = _writable_base(root)
    # Contrôlés avant la première écriture, comme le reste : un fichier d'arrivée lié
    # refuse le domaine entier, sans fichier à moitié écrit.
    for name in documents:
        _own_target(base / name)
    base.mkdir(parents=True, exist_ok=True)
    names = _directory(root)
    files = domain_files(names, domain.name)
    for file in files:
        if file.kind in _WRITTEN_KINDS and file.name not in documents:
            (base / file.name).unlink()
    for name, doc in documents.items():
        # Aller-retour (14bb8eb8) : seules les lignes changées bougent.
        write_document(base / name, doc, dump_schema)
    _follow_layouts(base, files, domain, _space_diagrams(names))


def delete_domain(root: Path, name: str) -> bool:
    """Supprime tous les fichiers du domaine (diagrammes compris) ; False s'il
    n'existe pas. Les fichiers d'un autre domaine ne sont pas touchés."""
    if not is_valid_domain_name(name):
        return False
    base = root / DOMAINS_DIR
    files = domain_files(_directory(root), name)
    if not any(f.kind == DOMAIN_KIND for f in files):
        return False
    for file in files:
        (base / file.name).unlink()
    return True


# --- Lecture --------------------------------------------------------------------


def _load(file: Path) -> Any:
    try:
        # Garde au point de lecture (ticket 15e80eea), en plus de `_directory` : un lien
        # symbolique n'est jamais ouvert, quel que soit l'appelant.
        if file.is_symlink():
            raise OSError("lien symbolique refusé")
        doc = load_schema(file.read_text(encoding="utf-8"))
        # Ticket f19d34e8 : même refus que l'index (`indexed.file_facts`).
        check_json_types(doc)
    # Ticket cd2326e5 : non UTF-8, le document est illisible comme un YAML faux ; non
    # rattrapé, `UnicodeDecodeError` faisait échouer toute la règle `domain`.
    except (OSError, UnicodeDecodeError, SchemaReadError) as exc:
        raise DomainError("document_unreadable", f"{file.name} : {exc}") from None
    return doc


def _expression(raw: dict[str, Any]) -> str:
    dialects = (raw.get("expression") or {}).get("dialects") or []
    first = next((d for d in dialects if isinstance(d, dict)), {})
    return str(first.get("expression", ""))


def domain_names(files: Iterable[str]) -> list[str]:
    """Les domaines de ces noms de fichiers de `domaines/` : un domaine existe dès que
    son `<domaine>.domain.yaml` existe."""
    found = (parse_file_name(name) for name in files)
    return sorted(f.domain for f in found if f is not None and f.kind == DOMAIN_KIND)


def list_domain_names(root: Path) -> list[str]:
    return domain_names(_directory(root))


def read_domain(root: Path, name: str) -> Domain | None:
    """Domaine lu dans la copie `root`, None s'il n'existe pas. Un fichier invalide
    lève DomainError (avec la règle en cause) ; une extension sans dataset est
    signalée dans `warnings`, pas refusée."""
    if not is_valid_domain_name(name):
        return None
    base = root / DOMAINS_DIR
    return domain_from(name, _directory(root), lambda file: _load(base / file))


def _read_dataset(domain: str, file: DomainFile, doc: Any, ext: dict[str, Any]) -> Dataset:
    """Le dataset d'un `.dataset.yaml` ou `.vdataset.yaml` : un document Ossie valide,
    un seul modèle nommé comme le domaine, un seul dataset dont le slug est celui du
    nom du fichier, ni relation ni métrique. Chaque règle a son code."""
    _check(_ossie_validator(), doc, "ossie_invalid", file.name)
    models = doc["semantic_model"]
    if len(models) != 1:
        raise DomainError("dataset_document_models", f"{file.name} : {len(models)}")
    model = models[0]
    if model["name"] != domain:
        raise DomainError("dataset_document_model_name", f"{file.name} : {model['name']}")
    for key in ("relationships", "metrics"):
        if model.get(key):
            raise DomainError("dataset_document_links", f"{file.name} : {key}")
    if len(model["datasets"]) != 1:
        raise DomainError("dataset_document_datasets", f"{file.name} : {len(model['datasets'])}")
    raw = model["datasets"][0]
    if dataset_slug(raw["name"]) != file.dataset:
        raise DomainError("dataset_document_file_name", f"{file.name} : {raw['name']}")
    ext_fields: dict[str, Any] = ext.get("fields") or {}
    asset = ext.get("asset")
    return Dataset(
        name=raw["name"],
        source=raw["source"],
        consultable=file.kind == DATASET_KIND,
        derived=bool(ext.get("derived", False)),
        asset=AssetRef(asset["source"], asset["path"]) if asset else None,
        description=str(raw.get("description") or ""),
        fields=[
            DomainField(
                name=f["name"],
                expression=_expression(f),
                description=str(f.get("description") or ""),
                label=str(f.get("label") or ""),
                datatype=str((ext_fields.get(f["name"]) or {}).get("datatype", "")),
                property=str((ext_fields.get(f["name"]) or {}).get("property", "")),
                referentiel=(ext_fields.get(f["name"]) or {}).get("referentiel"),
            )
            for f in raw.get("fields") or []
        ],
        primary_key=list(raw.get("primary_key") or []),
        unique_keys=[list(k) for k in raw.get("unique_keys") or []],
    )


def _read_datasets(
    name: str, files: list[DomainFile], order: list[str], load: Callable[[str], Any]
) -> tuple[list[Dataset], list[str]]:
    """Les datasets du domaine, dans l'ordre (`_ordered`, puis celui de
    `<domaine>.domain.yaml`, puis le nom du fichier), et les avertissements."""
    holders: dict[str, DomainFile] = {}
    for file in files:
        if file.kind not in (DATASET_KIND, VIRTUAL_KIND):
            continue
        other = holders.get(file.dataset)
        if other is not None:
            # Écrits à la main : garder l'un effacerait l'autre à l'écriture suivante.
            raise DomainError("dataset_file_duplicate", f"{other.name}, {file.name}")
        holders[file.dataset] = file
    extends = {f.dataset: f for f in files if f.kind == EXTEND_KIND}
    rank = {dataset: index for index, dataset in enumerate(order)}
    found: list[tuple[int, str, Dataset]] = []
    for slug, file in holders.items():
        ext: dict[str, Any] = {}
        if slug in extends:
            ext = load(extends[slug].name)
            _check(_extend_validator(), ext, "extend_invalid", extends[slug].name)
        ds = _read_dataset(name, file, load(file.name), ext)
        found.append((rank.get(ds.name, len(rank)), slug, ds))
    found.sort(key=lambda item: item[:2])
    warnings = [
        f"extend_orphan_dataset:{extends[slug].name}"
        for slug in sorted(set(extends) - set(holders))
    ]
    return _ordered([ds for _, _, ds in found]), warnings


def domain_from(name: str, files: Iterable[str], load: Callable[[str], Any]) -> Domain | None:
    """Le domaine `name`, depuis les fichiers posés dans `domaines/` (`files` : leurs
    noms) lus par `load(nom du fichier)` (le document ; lève DomainError
    « document_unreadable » s'il est illisible). None si `<domaine>.domain.yaml`
    manque. Les fichiers ou l'index des documents (ticket fc5bb3b4) : même règle."""
    mine = domain_files(files, name)
    head_file = domain_file(name)
    if not any(f.name == head_file for f in mine):
        return None
    head = load(head_file)
    _check(_domain_validator(), head, "domain_document_invalid", head_file)
    domain = Domain(
        name=name,
        description=str(head.get("description") or ""),
        label=str(head.get("label") or ""),
    )
    domain.datasets, domain.warnings = _read_datasets(
        name, mine, list(head.get("datasets") or []), load
    )
    by_name = {d.name: d for d in domain.datasets}
    for rel in head.get("relationships") or []:
        domain.relationships.append(
            Relationship(
                name=rel["name"],
                from_dataset=rel["from"],
                to_dataset=rel["to"],
                from_columns=list(rel["from_columns"]),
                to_columns=list(rel["to_columns"]),
            )
        )
    extensions: dict[str, Any] = head.get("metric_extensions") or {}
    seen_metrics: set[str] = set()
    for raw in head.get("metrics") or []:
        ext = extensions.get(raw["name"]) or {}
        metric = Metric(
            name=raw["name"],
            expression=_expression(raw),
            datasets=list(ext.get("datasets") or []),
            datatype=str(ext.get("datatype") or ""),
            description=str(raw.get("description") or ""),
        )
        metric.consultable = metric_consultable(metric, by_name)
        domain.metrics.append(metric)
        seen_metrics.add(metric.name)
    for orphan in sorted(set(extensions) - seen_metrics):
        domain.warnings.append(f"extend_orphan_metric:{orphan}")
    for ref in head.get("references") or []:
        if ref["from"] not in by_name or ref["to"] not in by_name:
            domain.warnings.append(f"extend_orphan_reference:{ref['name']}")
            continue
        domain.references.append(
            Reference(
                name=ref["name"],
                from_dataset=ref["from"],
                field=ref["field"],
                to_dataset=ref["to"],
                kind=ref["kind"],
                cardinality=str(ref.get("cardinality") or ""),
            )
        )
    return domain


# --- Mise en page des diagrammes (ticket 05744921) ------------------------------


def _layout_positions(file: Path) -> dict[str, Position] | None:
    """Les positions rangées dans ce fichier de mise en page, None s'il n'existe pas.
    Un fichier invalide lève DomainError : `document_unreadable` s'il ne se lit pas,
    `class_document_invalid` (avec la règle en cause) s'il porte autre chose que des
    positions."""
    # Une mise en page liée n'existe pas (ticket 15e80eea) : son chemin se déduit du nom
    # du domaine, sans passer par la liste de `_directory`.
    if file.is_symlink() or not file.is_file():
        return None
    doc = _load(file)
    _check(_class_validator(), doc, "class_document_invalid", file.name)
    found: dict[str, Position] = {}
    for name, value in doc["positions"].items():
        position = position_of(value)
        if position is None:
            # `.inf` et `.nan` sont des nombres pour YAML et pour le schéma.
            detail = f"{file.name} : positions/{name} : nombre non fini"
            raise DomainError("class_document_invalid", detail)
        found[str(name)] = position
    return found


def _pointers_in(file: Path) -> list[str]:
    """Les GUID de clichés rangés dans ce fichier de mise en page ou de diagramme ajouté
    (ticket 91a40b5e) ; aucun s'il manque, est un lien ou ne se lit pas."""
    if file.is_symlink() or not file.is_file():
        return []
    try:
        doc = _load(file)
    except DomainError:
        return []
    found = doc.get(POINTERS_KEY) if isinstance(doc, dict) else None
    if not isinstance(found, list):
        return []
    return list(dict.fromkeys(i for i in found if is_snapshot_id(i)))


def _layout_document(positions: Mapping[str, Position], pointers: list[str]) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "version": CLASS_VERSION,
        "positions": {n: dict(p) for n, p in positions.items()},
    }
    if pointers:
        doc[POINTERS_KEY] = pointers
    return doc


def _store_layout(
    file: Path, positions: Mapping[str, Position], pointers: list[str] | None = None
) -> None:
    """Écrit ces positions dans ce fichier de mise en page ; aucune position et aucun GUID
    de cliché : aucun fichier (il est supprimé s'il existait). `pointers` : les GUID à
    garder ; absents, ceux du fichier lui-même (une mise en page rangée ne les perd pas,
    ticket 91a40b5e)."""
    _own_target(file)
    kept = _pointers_in(file) if pointers is None else pointers
    if not positions and not kept:
        file.unlink(missing_ok=True)
        return
    doc = _layout_document(positions, kept)
    _check(_class_validator(), doc, "class_document_invalid", file.name)
    write_document(file, doc, dump_schema)


def _layout(domain: Domain, found: Mapping[str, Position]) -> Layout:
    """Ces positions, triées entre celles des datasets du domaine (dans son ordre) et
    les autres, mises de côté."""
    known = [d.name for d in domain.datasets]
    return Layout(
        positions={name: found[name] for name in known if name in found},
        ignored=sorted(name for name in found if name not in known),
    )


def _layout_target(domain: Domain, dataset: str | None) -> str:
    """Le fichier de la mise en page demandée ; le diagramme d'un dataset qui n'est pas
    dans le domaine n'existe pas (`dataset_not_found`)."""
    if dataset is not None and domain.dataset(dataset) is None:
        raise DomainError("dataset_not_found", dataset)
    return layout_file(domain.name, dataset)


def read_layout(root: Path, domain: Domain, dataset: str | None = None) -> Layout:
    """La mise en page rangée pour le diagramme du domaine entier, ou pour celui du
    dataset `dataset`, dans la copie `root`. Fichier absent : aucune position, sans
    erreur. La position d'un dataset inconnu (fichier écrit à la main) est ignorée et
    signalée (`ignored`). Un fichier invalide lève DomainError."""
    file = root / DOMAINS_DIR / _layout_target(domain, dataset)
    # `domaines/` lié : aucune mise en page, comme pour un fichier absent (15e80eea).
    if crosses_link(root, file.parent):
        return _layout(domain, {})
    return _layout(domain, _layout_positions(file) or {})


def write_layout(
    root: Path, domain: Domain, positions: Mapping[str, Any], dataset: str | None = None
) -> Layout:
    """Range la mise en page du diagramme du domaine entier, ou de celui du dataset
    `dataset` : ces positions remplacent celles qui étaient rangées. Aucun autre fichier
    du domaine n'est touché. Aucune position : le fichier est supprimé. Tout est vérifié
    avant d'écrire : une valeur qui n'est pas `{x, y}` en nombres finis est refusée
    (`diagram_position_invalid`, avec le nom du dataset) et rien n'est écrit. La position
    d'un dataset inconnu n'est pas gardée ; elle est rendue dans `ignored`."""
    target = _layout_target(domain, dataset)
    found: dict[str, Position] = {}
    for name, value in positions.items():
        position = position_of(value)
        if position is None:
            raise DomainError("diagram_position_invalid", str(name))
        found[str(name)] = position
    layout = _layout(domain, found)
    _store_layout(_writable_base(root) / target, layout.positions)
    return layout


# --- Diagrammes ajoutés à un domaine (ticket 579e0064) ---------------------------


def diagram_slug(name: str) -> str:
    """Le `<nom>` du fichier d'un diagramme ajouté : le slug de son nom (même règle que
    pour un dataset), vide si le nom n'a ni lettre ni chiffre exploitable."""
    return slugify(name, fallback="")


def _diagram_document(diagram: AddedDiagram) -> dict[str, Any]:
    return {
        "version": DIAGRAM_VERSION,
        "name": diagram.name,
        "objects": [
            {"domain": o.domain, "dataset": o.dataset}
            | ({"position": dict(o.position)} if o.position else {})
            for o in diagram.objects
        ],
        "links": [
            {
                "from": {"domain": link.source[0], "dataset": link.source[1]},
                "to": {"domain": link.target[0], "dataset": link.target[1]},
            }
            | ({"label": link.label} if link.label else {})
            for link in diagram.links
        ],
    } | ({POINTERS_KEY: diagram.pointers} if diagram.pointers else {})


def _diagram_from(slug: str, doc: Any, file: str) -> AddedDiagram:
    _check(_diagram_validator(), doc, "class_diagram_invalid", file)
    objects: list[DiagramObject] = []
    for raw in doc.get("objects") or []:
        position = position_of(raw["position"]) if "position" in raw else None
        if "position" in raw and position is None:
            raise DomainError("class_diagram_invalid", f"{file} : position : nombre non fini")
        objects.append(DiagramObject(raw["domain"], raw["dataset"], position))
    links = [
        DiagramLink(
            (raw["from"]["domain"], raw["from"]["dataset"]),
            (raw["to"]["domain"], raw["to"]["dataset"]),
            str(raw.get("label") or ""),
        )
        for raw in doc.get("links") or []
    ]
    pointers = list(dict.fromkeys(i for i in doc.get(POINTERS_KEY) or [] if is_snapshot_id(i)))
    return AddedDiagram(slug, doc["name"], objects, links, pointers)


def _added_files(root: Path, domain: Domain) -> list[DomainFile]:
    return [f for f in domain_files(_directory(root), domain.name) if f.kind == DIAGRAM_KIND]


def list_added_diagrams(root: Path, domain: Domain) -> list[tuple[str, AddedDiagram | DomainError]]:
    """Les diagrammes ajoutés au domaine, par slug, triés ; un fichier illisible ou invalide
    est rendu comme l'erreur qu'il lève (l'écran le signale, rien ne casse)."""
    out: list[tuple[str, AddedDiagram | DomainError]] = []
    for file in _added_files(root, domain):
        try:
            doc = _load(root / DOMAINS_DIR / file.name)
            out.append((file.dataset, _diagram_from(file.dataset, doc, file.name)))
        except DomainError as exc:
            out.append((file.dataset, exc))
    return out


def read_added_diagram(root: Path, domain: Domain, slug: str) -> AddedDiagram | None:
    """Le diagramme ajouté de ce slug, None s'il n'existe pas. Un fichier invalide lève
    DomainError (`class_diagram_invalid`, avec la règle en cause)."""
    if not _NAME.fullmatch(slug):
        return None
    if not any(f.dataset == slug for f in _added_files(root, domain)):
        return None
    name = diagram_file(domain.name, slug)
    return _diagram_from(slug, _load(root / DOMAINS_DIR / name), name)


def _clean_diagram(diagram: AddedDiagram) -> AddedDiagram:
    """Le diagramme tel qu'il s'écrit : un dataset choisi une seule fois, une position en
    nombres finis (sinon `diagram_position_invalid`), un lien dont les deux bouts sont des
    datasets choisis (un lien vers un dataset retiré du diagramme part avec lui), sans
    doublon."""
    objects: list[DiagramObject] = []
    seen: set[tuple[str, str]] = set()
    for o in diagram.objects:
        if not is_valid_domain_name(o.domain) or not o.dataset:
            raise DomainError("class_diagram_object_invalid", f"{o.domain}/{o.dataset}")
        if (o.domain, o.dataset) in seen:
            continue
        seen.add((o.domain, o.dataset))
        position = None
        if o.position is not None:
            position = position_of(o.position)
            if position is None:
                raise DomainError("diagram_position_invalid", f"{o.domain}/{o.dataset}")
        objects.append(DiagramObject(o.domain, o.dataset, position))
    links: list[DiagramLink] = []
    for link in diagram.links:
        kept = DiagramLink(link.source, link.target, link.label.strip())
        if link.source in seen and link.target in seen and kept not in links:
            links.append(kept)
    return AddedDiagram(diagram.slug, diagram.name.strip(), objects, links, diagram.pointers)


def write_added_diagram(
    root: Path, domain: Domain, diagram: AddedDiagram, previous: str | None = None
) -> AddedDiagram:
    """Écrit le diagramme ajouté dans la copie `root` (le brouillon) ; `previous` : son
    slug d'avant, quand il est renommé (l'ancien fichier est supprimé). Le slug vient du
    nom : un nom sans slug est refusé (`class_diagram_name_invalid`), un slug déjà pris par
    un autre diagramme du domaine aussi (`class_diagram_name_taken`). Rien d'autre n'est
    touché : ni le domaine, ni les domaines des datasets choisis. Les GUID de ses clichés
    (ticket 91a40b5e) sont ceux de son fichier, gardés, et suivent un renommage."""
    slug = diagram_slug(diagram.name)
    if not slug:
        raise DomainError("class_diagram_name_invalid", diagram.name)
    taken = {f.dataset for f in _added_files(root, domain)}
    if slug != previous and slug in taken:
        raise DomainError("class_diagram_name_taken", slug)
    base = _writable_base(root)
    source = previous if previous is not None and previous in taken else slug
    pointers = _pointers_in(base / diagram_file(domain.name, source)) if source in taken else []
    fresh = AddedDiagram(slug, diagram.name, diagram.objects, diagram.links, pointers)
    clean = _clean_diagram(fresh)
    doc = _diagram_document(clean)
    target = diagram_file(domain.name, slug)
    _check(_diagram_validator(), doc, "class_diagram_invalid", target)
    _own_target(base / target)
    base.mkdir(parents=True, exist_ok=True)
    write_document(base / target, doc, dump_schema)
    if previous is not None and previous != slug and previous in taken:
        _own_target(base / diagram_file(domain.name, previous)).unlink()
    return clean


def write_added_layout(
    root: Path, domain: Domain, slug: str, positions: Mapping[str, Any]
) -> AddedDiagram | None:
    """Range la mise en page du diagramme ajouté de ce slug (ticket 2edcc93e) : la place de
    chaque dataset choisi nommé dans `positions` par sa clé `<domaine>/<dataset>` (celle de
    `diagram.dataset_key`) remplace la sienne ; un dataset absent de `positions` garde la
    sienne ; une clé qui n'est pas un dataset du diagramme est laissée de côté. Rien d'autre
    ne change : ni le nom, ni les datasets choisis, ni les liens propres, ni le nom du fichier
    (même si le nom du diagramme, écrit à la main, ne donne pas son slug). Tout est vérifié
    avant d'écrire : une valeur qui n'est pas `{x, y}` en nombres finis est refusée
    (`diagram_position_invalid`) et rien n'est écrit. Aucune place changée : le fichier
    n'est pas réécrit. None si le diagramme n'existe pas."""
    diagram = read_added_diagram(root, domain, slug)
    if diagram is None:
        return None
    found: dict[str, Position] = {}
    for key, value in positions.items():
        position = position_of(value)
        if position is None:
            raise DomainError("diagram_position_invalid", str(key))
        found[str(key)] = position
    objects = [
        DiagramObject(o.domain, o.dataset, found.get(f"{o.domain}/{o.dataset}", o.position))
        for o in diagram.objects
    ]
    if objects == diagram.objects:
        return diagram
    placed = AddedDiagram(diagram.slug, diagram.name, objects, diagram.links, diagram.pointers)
    target = diagram_file(domain.name, slug)
    doc = _diagram_document(placed)
    _check(_diagram_validator(), doc, "class_diagram_invalid", target)
    # Aller-retour (14bb8eb8) : seules les lignes des positions bougent.
    write_document(_own_target(_writable_base(root) / target), doc, dump_schema)
    return placed


def delete_added_diagram(root: Path, domain: Domain, slug: str) -> bool:
    """Supprime le diagramme ajouté ; False s'il n'existe pas."""
    if not any(f.dataset == slug for f in _added_files(root, domain)):
        return False
    _own_target(_writable_base(root) / diagram_file(domain.name, slug)).unlink()
    return True


def _space_diagrams(names: Iterable[str]) -> list[DomainFile]:
    """Les diagrammes ajoutés de tous les domaines de l'espace (ticket c0dff4f6) : un
    dataset peut être cité par le diagramme d'un autre domaine que le sien. Le fichier d'un
    domaine qui n'existe plus (aucun `<domaine>.domain.yaml`, retiré à la main dans Git) en
    est aussi (décision de Gael du 10 décembre 2026) : si ce domaine revient sous le même
    nom, ses diagrammes retrouvent leurs boîtes."""
    found = (parse_file_name(name) for name in names)
    return sorted(f for f in found if f is not None and f.kind == DIAGRAM_KIND)


def _follow_added_diagrams(
    base: Path, diagrams: list[DomainFile], domain: Domain, renames: Mapping[str, str]
) -> None:
    """Un dataset renommé est renommé dans les diagrammes ajoutés qui le citent (objets et
    liens), quel que soit leur domaine (décision de Gael du 10 décembre 2026, ticket
    c0dff4f6 : chaque renommage relit les diagrammes de tous les domaines, coût accepté).
    Seule la référence `<domaine du dataset>/<ancien nom>` change : le même nom dans un
    autre domaine n'est pas ce dataset. Un fichier qui ne le cite pas n'est pas réécrit
    (octet pour octet identique). Un dataset retiré y reste : sa boîte est dite
    « introuvable » à l'ouverture. Un fichier illisible ou invalide n'est pas touché et ne
    fait pas échouer l'écriture. Tout se passe dans la copie de l'écriture du domaine :
    le brouillon de la personne qui renomme, publié ou abandonné avec le renommage."""
    if not renames:
        return

    def moved(ref: tuple[str, str]) -> tuple[str, str]:
        return (ref[0], renames.get(ref[1], ref[1])) if ref[0] == domain.name else ref

    for file in diagrams:
        try:
            diagram = _diagram_from(file.dataset, _load(base / file.name), file.name)
        except DomainError:
            continue
        objects = [
            DiagramObject(*moved((o.domain, o.dataset)), o.position) for o in diagram.objects
        ]
        links = [DiagramLink(moved(lk.source), moved(lk.target), lk.label) for lk in diagram.links]
        if objects == diagram.objects and links == diagram.links:
            continue
        followed = AddedDiagram(diagram.slug, diagram.name, objects, links, diagram.pointers)
        doc = _diagram_document(followed)
        write_document(_own_target(base / file.name), doc, dump_schema)


def _follow_layouts(
    base: Path, files: list[DomainFile], domain: Domain, diagrams: list[DomainFile]
) -> None:
    """Les mises en page suivent les datasets du domaine qu'on vient d'écrire (`files` :
    ses fichiers d'avant l'écriture ; `diagrams` : les diagrammes ajoutés de tous les
    domaines, qui suivent un dataset renommé). Dans chaque fichier, la position d'un dataset
    renommé prend son nouveau nom, celle d'un dataset qui n'est plus dans le domaine est
    retirée (un fichier resté sans position disparaît). Le fichier d'un dataset renommé
    est renommé, celui d'un dataset retiré ou inconnu est supprimé. Un fichier illisible
    ou invalide n'est pas réécrit et ne bloque pas l'écriture du domaine : il suit
    seulement son dataset. Les GUID de clichés d'un fichier le suivent (ticket 91a40b5e) ;
    ils restent même si plus aucune position n'y est."""
    renames, domain.renames = domain.renames, {}
    _follow_added_diagrams(base, diagrams, domain, renames)
    known = {d.name for d in domain.datasets}
    slugs = {dataset_slug(name) for name in known}
    moved = {dataset_slug(old): new for old, new in renames.items() if new in known}
    layouts = [file for file in files if file.kind == CLASS_KIND]
    # Tout est lu avant d'écrire : deux datasets renommés dans la même écriture peuvent
    # échanger leurs noms de fichiers. Un fichier qui suit son dataset passe après ceux
    # qui restent en place : il l'emporte sur un fichier orphelin qui portait déjà ce nom.
    after: dict[Path, tuple[dict[str, Position], list[str]] | bytes] = {}
    for file in sorted(layouts, key=lambda f: f.dataset in moved):
        source = target = base / file.name
        if file.dataset in moved:
            target = base / layout_file(domain.name, moved[file.dataset])
        elif file.dataset and file.dataset not in slugs:
            source.unlink()
            continue
        try:
            positions = _layout_positions(source) or {}
        except DomainError:
            if target != source:
                after[target] = source.read_bytes()
                source.unlink()
            continue
        pointers = _pointers_in(source)
        if target != source:
            source.unlink()
        named = {renames.get(name, name): position for name, position in positions.items()}
        after[target] = ({name: p for name, p in named.items() if name in known}, pointers)
    for target, content in after.items():
        if isinstance(content, bytes):
            _own_target(target).write_bytes(content)
        else:
            _store_layout(target, *content)


def write_diagram_pointers(root: Path, name: str, ids: list[str]) -> None:
    """Range les GUID des clichés exposés d'un diagramme dans son fichier de mise en page
    (`name`, dans `domaines/`), ticket 91a40b5e : seule écriture de la clé `cliches`. Le
    fichier reste une mise en page valide (`version`, `positions`) ; ses autres clés ne
    bougent pas. Sans GUID ni position, une mise en page disparaît, comme avant ; un
    diagramme ajouté, jamais (c'est le diagramme lui-même), et s'il n'est pas dans la copie,
    rien n'est créé : il n'y a plus de diagramme à exposer. Un fichier écrit à la main
    invalide est refusé (`class_document_invalid`, `class_diagram_invalid`), sans écrire."""
    file = parse_file_name(name)
    if file is None or file.kind not in (CLASS_KIND, DIAGRAM_KIND) or "/" in name:
        raise DomainError("draft_path_invalid", name)
    base = _writable_base(root)
    target = _own_target(base / name)
    kept = list(dict.fromkeys(i for i in ids if is_snapshot_id(i)))
    if file.kind == DIAGRAM_KIND:
        if not target.is_file():
            return
        doc = _load(target)
        _check(_diagram_validator(), doc, "class_diagram_invalid", name)
    else:
        doc = _load(target) if target.is_file() else _layout_document({}, [])
        _check(_class_validator(), doc, "class_document_invalid", name)
        if not kept and not doc["positions"]:
            target.unlink(missing_ok=True)
            return
    new = {k: v for k, v in doc.items() if k != POINTERS_KEY}
    if kept:
        new[POINTERS_KEY] = kept
    base.mkdir(parents=True, exist_ok=True)
    write_document(target, new, dump_schema)


def list_domains(root: Path) -> list[Domain]:
    """Tous les domaines lisibles de la copie ; un domaine illisible est rendu
    vide avec son motif dans `warnings` (l'écran le signale, rien ne casse)."""
    return domains_of(list_domain_names(root), lambda name: read_domain(root, name))


def domains_of(names: list[str], read: Callable[[str], Domain | None]) -> list[Domain]:
    """`list_domains`, pour ces domaines lus par `read` (les fichiers ou l'index)."""
    out: list[Domain] = []
    for name in names:
        try:
            domain = read(name)
        except DomainError as exc:
            domain = Domain(name=name, warnings=[f"{exc.code}:{exc.detail}"])
        if domain is not None:
            out.append(domain)
    return out
