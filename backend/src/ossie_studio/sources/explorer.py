"""Explorateur raw : index en lecture seule de la couche raw d'une source.

L'explorateur parcourt `sources/<slug>/raw/` comme un explorateur de fichiers.
Les schémas sont **à plat** à la racine de `raw/` (un fichier par objet) : les
« dossiers » affichés ne sont donc pas des répertoires de `raw/`, ils sont
**calculés** selon un mode d'affichage :

- `origin` : l'arborescence d'origine — dossiers du dépôt (Git, d'après les
  manifestes techniques), base > schéma (catalogue), contrat (OpenAPI) ;
- `kind` : la nature de l'objet (`x-kind`) ;
- `parser` : le parseur qui l'a produit.

Rien n'est jamais écrit dans la copie. `collect_source_entries` lit la couche
raw (une fois par changement : le résultat est mis en index en base, voir
`explorer_store`) ; `index_from_entries` range ensuite, à chaque requête et sans
toucher au disque, les objets en dossiers pour le mode demandé. La lecture
elle-même ne relit un schéma que si son fichier a changé (cache par chemin,
taille et date de modification).
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.parsers.application import custom_links, module_of
from ossie_studio.parsers.contract_copies import COPY_KINDS, parse_contracts_index
from ossie_studio.parsers.conventions import (
    CODE_LANGUAGE_KEY,
    SCHEMA_SUFFIX,
    VISIBILITIES,
    VISIBILITY_KEY,
    SchemaReadError,
    is_schema_name,
    load_schema,
    required_names,
)
from ossie_studio.parsers.diagrams import DIAGRAMS_DIR, DiagramFacts, analyze_copy
from ossie_studio.parsers.markdown import DOCS_INDEX, parse_docs_index
from ossie_studio.sources.code_contracts import (
    CODE_CONTRACT_SUFFIX,
    SOURCE_CONTRACT,
    contract_origin_file,
    is_code_contract,
)
from ossie_studio.sources.code_contracts import ORIGIN as CODE_ORIGIN
from ossie_studio.sources.collect_core import (
    RAW_DIR,
    TECH_MANIFEST_NAME,
    TechManifest,
    parse_tech_manifest,
)
from ossie_studio.sources.manifest import (
    DBT_CLOUD_TYPE,
    SALESFORCE_TYPE,
    ManifestError,
    parse_manifest,
)
from ossie_studio.sources.paths import (
    MANIFEST_FILENAME,
    SOURCES_DIR,
    VIEWS_DIR,
    plain_assets_dir,
    safe_source_path,
)
from ossie_studio.sources.schema_resolve import REF_SOURCE_KEY
from ossie_studio.sources.sql_extract import sql_schemas
from ossie_studio.sources.text_search import query_words, text_matches
from ossie_studio.sources.tri import (
    TriRule,
    compile_rules,
    object_excluded,
    rule_label,
    with_sql_schema,
)
from ossie_studio.tree_guard import is_plain_file

MODES: tuple[str, ...] = ("origin", "kind", "parser")
GIT_SOURCE_TYPE = "git"
# Version du format des entrées mises en index : la changer (champ ajouté…)
# force la reconstruction des index existants à la livraison suivante.
# 9 : badges « nouveau » / « modifié » par rapport à la tête publiée (aad1d3c6).
# 10 : schémas en YAML, `<clé>.schema.yaml` (ticket 5cc1cb07).
# 13 à 15 : modules, fonctions, liens au contrat, ancres (cartographie applicative).
# 13 (dev) : relations virtuelles des références (ticket b5f333b4).
# 16 : les deux réunis — tout index construit par l'une ou l'autre version est refait.
# 17 : diagrammes PlantUML et Mermaid (ticket ee2949c2).
INDEX_FORMAT = "17"
DEFAULT_MODE = "origin"

# Badges d'état (clés stables, traduites côté interface).
BADGE_RETAINED = "retained"
BADGE_NEW = "new"
BADGE_MODIFIED = "modified"
BADGE_EXCLUDED = "excluded"
BADGE_ERROR = "error"

# Dossier virtuel des documents dans les modes `kind` et `parser`.
DOCUMENTS_FOLDER = "documents"
# Dossier virtuel des contrats complets dans les modes `kind` et `parser`.
CONTRACTS_FOLDER = "openapi"
MARKDOWN_PARSER = "markdown"

# Résultats rendus au plus par une recherche (toutes sources confondues).
SEARCH_LIMIT = 200


@dataclass(frozen=True)
class SchemaRef:
    """Une référence sortante lue dans un schéma, avec sa cardinalité (côté
    objet qui porte le champ). `target` : `$ref` (un `$id`), table SQL
    `schéma.table` (clé étrangère), ou nom tel qu'écrit si `external`."""

    field: str  # "" pour l'héritage
    kind: str  # field | list | map | foreign_key | depends_on | inherits
    target: str
    cardinality: str  # 1 | 0..1 | 1..N | 0..N | "" (héritage)
    external: bool = False
    # Relation virtuelle (ticket b5f333b4) : nom du profil qui l'a posée, et
    # colonne visée ; "" pour une référence que le schéma déclare.
    virtual: str = ""
    column: str = ""
    # Source du fichier visé (`x-ref-source`, ticket 590c6db9) ; "" : la source de l'objet.
    source: str = ""


@dataclass(frozen=True)
class ModuleFacts:
    """Ce que l'explorateur retient d'un objet module (cartographie applicative) :
    son fichier de projet, sa nature, ses cibles, ses dépendances
    (`(projet, $id du module ou "")`, "" pour une dépendance externe) et les
    ancres choisies de ses liens, lues dans son `.view.yaml` (ticket a1fd0663), rangé
    hors de raw sous `views/` (ticket 1e5b3664) : `(module d'arrivée, départ,
    arrivée)`, chaque ancre `auto` ou `côté:position`."""

    project: str
    nature: str
    language: str
    targets: tuple[str, ...] = ()
    dependencies: tuple[tuple[str, str], ...] = ()
    anchors: tuple[tuple[str, str, str], ...] = ()


def anchor_text(anchor: Any) -> str:
    """Une ancre du `.view.yaml` en texte d'index : `auto` ou `côté:position`."""
    if isinstance(anchor, dict):
        return f"{anchor.get('side')}:{anchor.get('at')}"
    return "auto"


def anchor_value(text: str) -> Any:
    """L'inverse d'`anchor_text` : `auto` ou `{side, at}`."""
    side, sep, at = text.partition(":")
    if not sep:
        return "auto"
    return {"side": side, "at": float(at)}


def view_anchors(path: Path) -> tuple[tuple[str, str, str], ...]:
    """Les ancres choisies des liens d'un module (son `.view.yaml`, absent ou
    illisible : aucune)."""
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError):
        return ()
    return anchors_of(text)


def anchors_of(text: str | None) -> tuple[tuple[str, str, str], ...]:
    """Les ancres choisies d'un `.view.yaml` donné par son texte (None : aucune)."""
    return tuple(
        (target, anchor_text(link.get("from")), anchor_text(link.get("to")))
        for target, link in custom_links(text).items()
    )


@dataclass(frozen=True)
class FunctionCounts:
    """Les fonctions d'un objet, lues dans son `<clé>.extend.yaml` : méthodes
    publiques, points d'entrée (dont routes HTTP), fonctions libres (module) ;
    points d'entrée reliés au contrat et opérations reliées (fichier du contrat
    sous `contracts/`, verbe, chemin) — ticket 90ed0967."""

    methods: int = 0
    entry_points: int = 0
    http: int = 0
    functions: int = 0
    linked: int = 0
    operations: tuple[tuple[str, str, str], ...] = ()

    @classmethod
    def from_json(cls, row: list[Any]) -> FunctionCounts:
        counts = [int(n) for n in row[:5]] + [0] * (5 - len(row[:5]))
        return cls(
            methods=counts[0],
            entry_points=counts[1],
            http=counts[2],
            functions=counts[3],
            linked=counts[4],
            operations=tuple((o[0], o[1], o[2]) for o in row[5]) if len(row) > 5 else (),
        )


@dataclass(frozen=True)
class SchemaSummary:
    """Ce que l'explorateur retient d'un schéma (relu seulement s'il change)."""

    title: str
    kind: str
    fields: int
    origins: tuple[str, ...]  # fichiers d'origine lus sous `x-source`
    blob: str  # identifiant de blob git du contenu (comparaison au point de reprise)
    error: bool  # JSON illisible ou pas un objet
    schema_id: str = ""  # `$id` : cible des `$ref` des autres schémas
    visibility: str = ""  # x-visibility ; "unknown" pour du code qui n'en porte pas
    visibility_source: str = ""  # x-visibility-source (mot-clé tel qu'écrit)
    refs: tuple[SchemaRef, ...] = ()  # références sortantes (vue graphe)
    description: str = ""  # description courte (info-bulle du graphe)
    top_fields: tuple[str, ...] = ()  # premiers champs (info-bulle du graphe)
    annotations: tuple[str, ...] = ()  # attributs / annotations / décorateurs (règles de tags)
    field_names: tuple[str, ...] = ()  # tous les champs (règles de tags)
    namespace: str = ""  # x-namespace (détails d'une vignette au survol)
    # Types de chaque champ, dans l'ordre de `field_names` (règles de classification).
    field_types: tuple[tuple[str, ...], ...] = ()
    module: ModuleFacts | None = None


@dataclass(frozen=True)
class ObjectTag:
    """Un tag gouverné posé par une règle (voir `governance/tag_rules`), avec sa
    provenance : la condition reconnue (`reason` + `value`), ou la classe dont il
    est hérité (`via`, « source/fichier », et son titre)."""

    tag: str
    rule: str
    rule_name: str
    reason: str = ""  # inherits | annotation | name | path | field ; "" si hérité
    value: str = ""  # ce qui a été reconnu (ex. « ControllerBase »)
    via: str = ""
    via_title: str = ""


@dataclass(frozen=True)
class ObjectFacts:
    """Ce que les règles de tags regardent (au-delà des bases, déjà dans `refs`).
    Gardé dans l'index : l'aperçu d'une règle et le décompte de ses objets se
    calculent alors sans relire raw/."""

    annotations: tuple[str, ...] = ()
    field_names: tuple[str, ...] = ()
    # Types de chaque champ (mêmes positions que `field_names`) : ce que la
    # condition « type » des règles de classification compare.
    field_types: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class FieldClass:
    """Classification posée sur un champ par une règle de classification (voir
    `governance/classification_rules`) : schéma, valeur(s), règle."""

    field: str
    scheme: str
    values: tuple[str, ...]
    rule: str
    rule_name: str


@dataclass(frozen=True)
class ExplorerObject:
    file: str  # nom de fichier du schéma, racine de raw/
    title: str
    kind: str
    fields: int
    origin: str  # fichier d'origine principal (ou "")
    parser: str  # parseur producteur (ou "")
    badges: tuple[str, ...]
    excluded_by: str  # libellé de la règle de tri qui l'écarte (ou "")
    schema_id: str = ""  # `$id` du schéma (résolution des références)
    checksum: str = ""  # empreinte du fichier d'origine (manifeste technique)
    branch: str = ""  # branche qui a mis le schéma à jour (manifeste technique)
    visibility: str = ""  # public | internal | protected | private | unknown | "" (SQL, contrat)
    visibility_source: str = ""  # mot-clé d'origine, s'il diffère de la valeur normalisée
    refs: tuple[SchemaRef, ...] = ()
    description: str = ""
    top_fields: tuple[str, ...] = ()
    tags: tuple[ObjectTag, ...] = ()
    # Tags qu'une règle poserait mais que l'utilisateur a retirés de CET objet
    # (montrés à part, avec « remettre ») ; les descendants qui ne les tenaient
    # que de lui ne les portent pas et n'apparaissent pas ici.
    removed_tags: tuple[ObjectTag, ...] = ()
    namespace: str = ""  # espace de noms d'origine (x-namespace) ; vide pour SQL, contrats
    field_classes: tuple[FieldClass, ...] = ()
    facts: ObjectFacts = field(default=ObjectFacts(), compare=False, repr=False)
    # Cartographie applicative (0fa620be) : un objet module, et les fonctions de
    # l'objet (son `.extend.yaml`).
    module: ModuleFacts | None = None
    functions: FunctionCounts = FunctionCounts()


@dataclass(frozen=True)
class ExplorerDocument:
    path: str  # chemin sous raw/docs/ (= chemin dans le dépôt)
    title: str
    sections: int
    mentions: tuple[str, ...] = ()  # identifiants cités (rapprochés des objets)


@dataclass(frozen=True)
class ExplorerContract:
    """Copie intégrale d'un contrat (ticket e79d008f pour OpenAPI ; GraphQL et WSDL
    depuis c6725ef9), sous `raw/contracts/` : `path` y est relatif et finit par le
    nom en dur de son format (`contrat.full.openapi.yaml`…) ; `source` est le contrat
    d'origine ; `format` celui de l'index qui le porte."""

    path: str
    source: str
    title: str
    version: str
    operations: int
    format: str = "openapi"
    # Contrat reconstruit depuis le code (ticket 4896fcb6) : `origin` vaut « code »,
    # `path` est le nom du fichier à la racine de raw (jamais sous `contracts/` ni dans
    # `contracts-index.yaml`, décision de a3be8bb0), `module` le fichier schéma de son
    # module ("" hors module), `module_title` le titre de ce module. Il reste au format
    # « openapi » : il s'ouvre comme un contrat déposé. Depuis le ticket 15b74980, un
    # contrat par contrôleur : `scope` dit de quoi il est reconstruit (`CODE_SCOPE_…`) et
    # `source` le fichier d'origine (celui de la classe, ou des fonctions libres), où
    # se range sa tuile ; pour un ancien contrat par module, le fichier de projet.
    origin: str = ""
    module: str = ""
    module_title: str = ""
    scope: str = ""


# De quoi un contrat reconstruit est fait (ticket 15b74980) : une classe (un contrôleur),
# les fonctions libres d'un fichier, ou un module entier (découpage d'avant ce ticket,
# jusqu'à la collecte suivante). L'écran en tire l'en-tête du contrat.
CODE_SCOPE_CLASS = "class"
CODE_SCOPE_FILE = "file"
CODE_SCOPE_MODULE = "module"


# Un diagramme PlantUML ou Mermaid collecté (ticket ee2949c2) : les faits de sa copie
# sous `raw/diagrams/` (fichier d'origine, rang, format, genre, titre, éléments).
ExplorerDiagram = DiagramFacts


@dataclass
class _Folder:
    path: str
    folders: set[str] = field(default_factory=set)
    objects: list[ExplorerObject] = field(default_factory=list)
    documents: list[ExplorerDocument] = field(default_factory=list)
    contracts: list[ExplorerContract] = field(default_factory=list)
    diagrams: list[ExplorerDiagram] = field(default_factory=list)


@dataclass
class SourceIndex:
    """Index d'une source pour un mode d'affichage donné."""

    slug: str
    label: str
    type: str
    mode: str
    collected: bool  # raw/ existe (la source a été collectée au moins une fois)
    objects: list[ExplorerObject]
    documents: list[ExplorerDocument]
    folders: dict[str, _Folder]
    contracts: list[ExplorerContract] = field(default_factory=list)
    diagrams: list[ExplorerDiagram] = field(default_factory=list)


# --- Cache des schémas -------------------------------------------------------

# Clé : chemin absolu ; valeur : (taille, mtime_ns, résumé). Borné : une instance
# sert plusieurs espaces et branches, on ne garde pas tout indéfiniment.
_SCHEMA_CACHE: dict[str, tuple[int, int, SchemaSummary]] = {}
_SCHEMA_CACHE_MAX = 200_000
_LOCK = threading.Lock()


def clear_caches() -> None:
    with _LOCK:
        _SCHEMA_CACHE.clear()
        _EXTEND_CACHE.clear()


def git_blob_id(data: bytes) -> str:
    """Identifiant de blob git d'un contenu : comparable à `git ls-tree` sans
    relire le contenu au point de reprise."""
    header = f"blob {len(data)}\0".encode()
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def _leaf_strings(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        # `file` en premier : c'est le chemin d'origine (OpenAPI : file + pointer).
        if isinstance(value.get("file"), str):
            out.append(value["file"])
        for key, inner in value.items():
            if key not in ("file", "pointer", "line"):
                out.extend(_leaf_strings(inner))
    elif isinstance(value, list):
        for inner in value:
            out.extend(_leaf_strings(inner))
    return out


VISIBILITY_UNKNOWN = "unknown"
VISIBILITY_SOURCE_KEY = "x-visibility-source"


def visibility_of(node: dict[str, Any]) -> str:
    """Visibilité affichable d'un objet ou d'un champ : `x-visibility` telle que
    lue ; « unknown » pour du code qui n'en porte pas (schéma antérieur aux
    conventions) ; vide pour une table SQL ou un contrat, qui n'en ont pas. On
    ne la déduit jamais d'autre chose (latitude du ticket : s'arrêter et demander)."""
    value = node.get(VISIBILITY_KEY)
    if isinstance(value, str) and value in VISIBILITIES:
        return value
    if CODE_LANGUAGE_KEY in node or value is not None:
        return VISIBILITY_UNKNOWN
    return ""


DESCRIPTION_MAX = 280
TOP_FIELDS = 6


def _ref_of(node: dict[str, Any]) -> tuple[str, bool, str] | None:
    """(cible, externe, source de la cible) d'une référence. Un lien vers une autre source
    garde son nom écrit (`x-unresolved-type`) : le `$ref` passe d'abord."""
    if "$ref" in node:
        source = node.get(REF_SOURCE_KEY)
        return str(node["$ref"]), False, source if isinstance(source, str) else ""
    if "x-unresolved-type" in node:
        return str(node["x-unresolved-type"]), True, ""
    return None


def _min_items(prop: dict[str, Any]) -> float:
    """`minItems` d'une propriété tableau, 0 s'il n'est pas un nombre (ticket 4bda1580) :
    un contrat tiers peut écrire `minItems: plusieurs`, et `int(...)` levait dans le
    calcul des faits, mettant tout l'espace en 500. `True` n'est pas un nombre ici."""
    value = prop.get("minItems")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value


def schema_refs(schema: dict[str, Any]) -> tuple[SchemaRef, ...]:
    """Références sortantes d'un schéma, cardinalités selon les règles du ticket
    « vue graphe » : `$ref` direct → 1 (requis) ou 0..1 ; tableau d'items `$ref`
    → 1..N (`minItems` ≥ 1) ou 0..N ; dictionnaire → 0..N ; clé étrangère SQL →
    1 (non nullable, donc requise) ou 0..1 ; héritage (`allOf` + `$ref`). Rien
    n'est déduit que le schéma ne porte pas (pas de rapprochement par nom)."""
    out: list[SchemaRef] = []
    for part in schema.get("allOf") or []:
        if isinstance(part, dict) and (found := _ref_of(part)) is not None:
            out.append(SchemaRef("", "inherits", found[0], "", found[1], source=found[2]))
    required = required_names(schema)
    props = schema.get("properties")
    for name, prop in props.items() if isinstance(props, dict) else []:
        if not isinstance(prop, dict):
            continue
        items, extra = prop.get("items"), prop.get("additionalProperties")
        if prop.get("type") == "array" and isinstance(items, dict):
            if (found := _ref_of(items)) is not None:
                many = "1..N" if _min_items(prop) >= 1 else "0..N"
                out.append(SchemaRef(name, "list", found[0], many, found[1], source=found[2]))
        elif prop.get("type") == "object" and isinstance(extra, dict):
            if (found := _ref_of(extra)) is not None:
                out.append(SchemaRef(name, "map", found[0], "0..N", found[1], source=found[2]))
        elif (found := _ref_of(prop)) is not None:
            one = "1" if name in required else "0..1"
            out.append(SchemaRef(name, "field", found[0], one, found[1], source=found[2]))
        fks = prop.get("x-references")
        for fk in fks if isinstance(fks, list) else [fks] if isinstance(fks, dict) else []:
            table = str(fk.get("table") or "")
            if table:
                one = "1" if name in required else "0..1"
                out.append(SchemaRef(name, "foreign_key", table, one))
    # Objets dont une vue (ou une table dérivée) dépend, lus dans le catalogue de la base
    # (`x-depends-on`, « SCHÉMA.NOM ») : sans eux, « ajouter avec ses dépendances » ne
    # trouvait rien pour une source Snowflake (Gael, 08/12/2026).
    deps = schema.get("x-depends-on")
    for dep in deps if isinstance(deps, list) else []:
        if isinstance(dep, str) and dep:
            out.append(SchemaRef("", "depends_on", dep, ""))
    return tuple(out)


def _summarize(data: bytes) -> SchemaSummary:
    blob = git_blob_id(data)
    try:
        schema = load_schema(data.decode("utf-8"))
    except (UnicodeDecodeError, SchemaReadError):
        return SchemaSummary("", "", 0, (), blob, True)
    if not isinstance(schema, dict):
        return SchemaSummary("", "", 0, (), blob, True)
    props = schema.get("properties")
    return SchemaSummary(
        title=str(schema.get("title") or schema.get("$id") or ""),
        kind=str(schema.get("x-kind") or "object"),
        fields=len(props) if isinstance(props, dict) else 0,
        origins=tuple(dict.fromkeys(_leaf_strings(schema.get("x-source")))),
        blob=blob,
        error=False,
        schema_id=str(schema.get("$id") or ""),
        visibility=visibility_of(schema),
        visibility_source=str(schema.get(VISIBILITY_SOURCE_KEY) or ""),
        refs=schema_refs(schema),
        description=str(schema.get("description") or "")[:DESCRIPTION_MAX],
        top_fields=tuple(list(props)[:TOP_FIELDS]) if isinstance(props, dict) else (),
        annotations=_annotation_names(schema),
        field_names=tuple(props) if isinstance(props, dict) else (),
        namespace=str(schema.get("x-namespace") or ""),
        field_types=tuple(type_candidates(p) for p in props.values())
        if isinstance(props, dict)
        else (),
        module=module_facts(schema),
    )


def module_facts(schema: dict[str, Any]) -> ModuleFacts | None:
    """Les faits d'un objet module (`x-kind: module`), None pour tout autre objet."""
    meta = schema.get("x-module")
    if schema.get("x-kind") != "module" or not isinstance(meta, dict):
        return None
    deps = meta.get("dependencies")
    return ModuleFacts(
        project=str(meta.get("project") or ""),
        nature=str(meta.get("nature") or ""),
        language=str(schema.get("x-language") or ""),
        targets=tuple(str(t) for t in meta.get("targets") or []),
        dependencies=tuple(
            (str(d.get("project") or ""), str(d.get("module") or ""))
            for d in deps or []
            if isinstance(d, dict)
        ),
    )


def function_counts(document: Any) -> FunctionCounts:
    """Compteurs d'un `.extend.yaml` : méthodes publiques, points d'entrée (ceux
    des méthodes, des fonctions libres et de l'objet lui-même), routes HTTP,
    fonctions libres."""
    if not isinstance(document, dict):
        return FunctionCounts()
    methods = [m for m in document.get("methods") or [] if isinstance(m, dict)]
    functions = [f for f in document.get("functions") or [] if isinstance(f, dict)]
    entries = [f.get("entryPoint") for f in (*methods, *functions)]
    entries.append(document.get("entryPoint"))
    found = [e for e in entries if isinstance(e, dict)]
    contracts = [c for c in (e.get("contract") for e in found) if isinstance(c, dict)]
    linked = [c for c in contracts if c.get("status") == "linked"]
    operations = {
        (str(o.get("file", "")), str(o.get("verb", "")), str(o.get("path", "")))
        for c in linked
        for o in c.get("operations") or []
        if isinstance(o, dict)
    }
    return FunctionCounts(
        methods=sum(1 for m in methods if m.get("visibility") == "public"),
        entry_points=len(found),
        http=sum(1 for e in found if e.get("kind") == "http"),
        functions=len(functions),
        linked=len(linked),
        operations=tuple(sorted(operations)),
    )


_EXTEND_CACHE: dict[str, tuple[int, int, FunctionCounts]] = {}


def _extend_name(schema_name: str) -> str:
    """`commande.schema.yaml` → `commande.extend.yaml` (fonctions de l'objet)."""
    return f"{schema_name[: -len(SCHEMA_SUFFIX)]}.extend.yaml"


def _view_name(schema_name: str) -> str:
    """`module-x.schema.yaml` → `module-x.view.yaml` (ancres des liens du module)."""
    return f"{schema_name[: -len(SCHEMA_SUFFIX)]}.view.yaml"


def extend_counts(path: Path) -> FunctionCounts:
    """Compteurs du `.extend.yaml` d'un objet (absent : zéro), relus seulement
    si le fichier a changé."""
    if not path.is_file():
        return FunctionCounts()
    stat = path.stat()
    key = str(path)
    with _LOCK:
        cached = _EXTEND_CACHE.get(key)
    if cached is not None and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
        return cached[2]
    try:
        counts = function_counts(load_schema(path.read_text(encoding="utf-8")))
    except (UnicodeDecodeError, SchemaReadError):
        counts = FunctionCounts()
    with _LOCK:
        if len(_EXTEND_CACHE) >= _SCHEMA_CACHE_MAX:
            _EXTEND_CACHE.clear()
        _EXTEND_CACHE[key] = (stat.st_size, stat.st_mtime_ns, counts)
    return counts


def type_candidates(prop: Any) -> tuple[str, ...]:
    """Ce qu'une condition « type » peut reconnaître sur un champ : le type JSON
    Schema (`string`, `integer`…), son format (`int32`, `date-time`), `enum`,
    le type tel qu'écrit dans le code quand il n'est pas résolu, le nom court
    de l'objet référencé, et pour une liste `array` et `<type>[]`."""
    if not isinstance(prop, dict):
        return ()
    out: list[str] = []
    kind = prop.get("type")
    for k in kind if isinstance(kind, list) else [kind]:
        if isinstance(k, str) and k != "null":
            out.append(k)
    for key in ("format", "x-unresolved-type"):
        if isinstance(prop.get(key), str):
            out.append(str(prop[key]))
    if "enum" in prop:
        out.append("enum")
    if isinstance(prop.get("$ref"), str):
        out.append(str(prop["$ref"]).rsplit("/", 1)[-1].rsplit(".", 1)[-1])
    items = prop.get("items")
    if isinstance(items, dict):
        out += [f"{t}[]" for t in type_candidates(items)]
    return tuple(dict.fromkeys(o for o in out if o))


def _annotation_names(schema: dict[str, Any]) -> tuple[str, ...]:
    """Noms des attributs de l'objet (`x-annotations` : `{"nom": …}` pour les
    parseurs de code, chaîne pour d'anciens schémas)."""
    value = schema.get("x-annotations")
    names: list[str] = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and item.get("nom"):
            names.append(str(item["nom"]))
        elif isinstance(item, str) and item:
            names.append(item)
    return tuple(dict.fromkeys(names))


def schema_summary(path: Path) -> SchemaSummary:
    """Résumé d'un schéma, relu seulement si le fichier a changé."""
    stat = path.stat()
    key = str(path)
    with _LOCK:
        cached = _SCHEMA_CACHE.get(key)
    if cached is not None and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
        return cached[2]
    summary = _summarize(path.read_bytes())
    with _LOCK:
        if len(_SCHEMA_CACHE) >= _SCHEMA_CACHE_MAX:
            _SCHEMA_CACHE.clear()
        _SCHEMA_CACHE[key] = (stat.st_size, stat.st_mtime_ns, summary)
    return summary


def _full_schema(path: Path) -> dict[str, Any]:
    """Schéma complet, lu seulement quand une règle de tri doit s'y appliquer."""
    try:
        data = load_schema(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SchemaReadError):
        return {}
    return data if isinstance(data, dict) else {}


# --- Point de reprise de la revue ---------------------------------------------


# --- Construction de l'index --------------------------------------------------


@dataclass(frozen=True)
class SourceMeta:
    label: str
    type: str
    database: str
    rules: list[dict[str, Any]]


_SourceMeta = SourceMeta


def _read_source_meta(source_dir: Path, slug: str) -> _SourceMeta:
    manifest_file = source_dir / MANIFEST_FILENAME
    try:
        text = manifest_file.read_text(encoding="utf-8")
    except OSError:
        return _SourceMeta(slug, "", "", [])
    return source_meta(text, slug)


def source_meta(text: str, slug: str) -> SourceMeta:
    """Ce que l'explorateur lit du manifeste d'une source, donné par son texte."""
    try:
        manifest = parse_manifest(text)
    except ManifestError:
        # Explorer reste possible avec un manifeste non conforme (paramètre
        # manquant, clé inconnue) : on n'en lit que ce qui sert à l'affichage.
        return _lenient_meta(text, slug)
    return _SourceMeta(
        label=manifest.label or slug,
        type=manifest.type,
        database=str(manifest.parameters.get("database") or ""),
        rules=list(manifest.triage),
    )


def _lenient_meta(text: str, slug: str) -> _SourceMeta:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        data = None
    if not isinstance(data, dict):
        return _SourceMeta(slug, "", "", [])
    params = data.get("parameters", data.get("parametres"))
    params = params if isinstance(params, dict) else {}
    # Les règles d'un manifeste non conforme ne sont pas appliquées : on ne sait
    # pas les valider, mieux vaut un badge absent qu'un badge faux.
    return _SourceMeta(
        label=str(data.get("label") or data.get("libelle") or slug),
        type=str(data.get("type") or ""),
        database=str(params.get("database", params.get("base")) or ""),
        rules=[],
    )


def _read_tech_manifests(raw_dir: Path) -> list[tuple[str, TechManifest | None]]:
    """Les manifestes techniques de `raw/` (`manifest.yaml` et un `manifest-<parseur>.yaml`
    par plugin), par (nom de fichier, manifeste lu), dans l'ordre des noms."""
    manifests = []
    for index_file in sorted(raw_dir.glob("manifest*.yaml")):
        try:
            text = index_file.read_text(encoding="utf-8")
        except OSError:
            continue
        manifests.append((index_file.name, read_tech_manifest(text)))
    return manifests


def is_tech_manifest_name(name: str) -> bool:
    """Un manifeste technique de `raw/` (`manifest.yaml`, `manifest-<parseur>.yaml`)."""
    return name.startswith("manifest") and name.endswith(".yaml") and "/" not in name


def read_tech_manifest(text: str) -> TechManifest | None:
    """Le manifeste technique d'un texte ; None s'il est illisible."""
    try:
        return parse_tech_manifest(text)
    except (yaml.YAMLError, KeyError, TypeError, AttributeError):
        return None


def tech_origins(
    manifests: Iterable[tuple[str, TechManifest | None]],
) -> dict[str, tuple[str, str, str, str]]:
    """Schéma → (fichier d'origine, parseur, checksum, branche), d'après les manifestes
    techniques donnés par (nom de fichier, manifeste lu), dans l'ordre des noms."""
    out: dict[str, tuple[str, str, str, str]] = {}
    for name, tech in manifests:
        if tech is None:
            continue
        default_parser = ""
        if name != TECH_MANIFEST_NAME:
            default_parser = name.removeprefix("manifest-").removesuffix(".yaml")
        for source, entry in sorted(tech.entries.items()):
            for dest in entry.destinations:
                out.setdefault(
                    dest, (source, entry.parser or default_parser, entry.checksum, entry.branch)
                )
    return out


def sql_schema_names(
    manifests: Iterable[tuple[str, TechManifest | None]], titles: Mapping[str, str]
) -> dict[str, str]:
    """Schéma raw → nom de son schéma SQL, pour les objets collectés dans une base
    (`sql_extract.sql_schemas`), d'après les mêmes manifestes techniques que
    `tech_origins` et le titre de chaque schéma. Toutes les entrées sont données, pas
    seulement la première par fichier : deux objets d'origine peuvent viser le même."""
    entries = [
        (source, entry.parser, entry.destinations)
        for _name, tech in manifests
        if tech is not None
        for source, entry in tech.entries.items()
    ]
    return sql_schemas(entries, titles)


def _read_docs(raw_dir: Path) -> list[ExplorerDocument]:
    index_file = raw_dir / DOCS_INDEX
    if not index_file.is_file():
        return []
    try:
        text = index_file.read_text(encoding="utf-8")
    except OSError:
        return []
    return docs_of(text)


def docs_of(text: str) -> list[ExplorerDocument]:
    """Les documents de `raw/docs/`, d'après l'index des documents (son texte)."""
    try:
        entries = parse_docs_index(text)
    except yaml.YAMLError:
        return []
    return [
        ExplorerDocument(
            path=e.path,
            title=e.title or e.path.rsplit("/", 1)[-1],
            sections=len(e.sections),
            mentions=tuple(e.mentions),
        )
        for e in sorted(entries.values(), key=lambda d: d.path)
    ]


def _read_contracts(raw_dir: Path) -> list[ExplorerContract]:
    """Les copies de contrats des trois formats, d'après leurs index."""
    out: list[ExplorerContract] = []
    for kind in COPY_KINDS.values():
        index_file = raw_dir / kind.index
        if not index_file.is_file():
            continue
        try:
            text = index_file.read_text(encoding="utf-8")
        except OSError:
            continue
        out.extend(contracts_of(text, kind.format))
    return sorted(out, key=lambda c: c.path)


def contracts_of(text: str, fmt: str = "openapi") -> list[ExplorerContract]:
    """Les copies de contrats de `raw/contracts/`, d'après l'index d'un format (son
    texte)."""
    entries = parse_contracts_index(text, fmt)
    return [
        ExplorerContract(e.path, e.source, e.title, e.version, e.operations, fmt)
        for e in sorted(entries.values(), key=lambda c: c.path)
    ]


def code_contracts(
    names: Iterable[str],
    schemas: Iterable[tuple[str, SchemaSummary]],
    origins: Mapping[str, tuple[str, ...]] | None = None,
) -> list[ExplorerContract]:
    """Les contrats reconstruits depuis le code (ticket a3be8bb0), d'après les seuls noms
    des fichiers de raw.

    Ticket 4896fcb6 (Gael, 13/12/2026) : « que les contrats construits à partir des
    classes soient identifiables en sélectionnant un type ». Lus par le nom et non par
    un fait de l'index : ces fichiers n'en ont aucun (`raw_facts.file_facts`), et en
    ajouter un demandait de recalculer les faits de tout raw (nouvelle version
    d'extraction), réindexation que Gael se réserve. Sans le contenu, le nombre
    d'opérations est inconnu (`operations` à 0, montré seulement à l'ouverture).

    Ticket 15b74980 (Gael, 13/12/2026 : « que les contrats soient coupés par
    controller ») : `<clé de la classe>.code.openapi.yaml` se lit par le schéma de la
    classe (titre, fichier d'origine, module de ce fichier), `file~….code.openapi.yaml`
    par le chemin que porte son nom. Les contrats par module d'avant ce ticket
    (`<clé du module>…`, `source.code.openapi.yaml`) restent lisibles jusqu'à la
    collecte suivante, qui les retire. Le fichier d'origine d'une classe et son module
    suivent les règles des objets de l'explorateur (`origins` : `tech_origins`, le
    manifeste technique d'abord, `x-source` à défaut ; le projet le plus proche, comme
    `members_by_module`), pour que la liste des contrats d'un module dans la vue
    Application corresponde à ses classes."""
    summaries = dict(schemas)
    projects = {
        name: summary.module.project
        for name, summary in summaries.items()
        if summary.module is not None
    }

    def contract(name: str, scope: str, title: str, origin: str, module: str) -> ExplorerContract:
        found = summaries.get(module)
        return ExplorerContract(
            path=name,
            source=origin,
            title=title,
            version="",
            operations=0,
            origin=CODE_ORIGIN,
            module=module,
            module_title=found.title if found else "",
            scope=scope,
        )

    out: list[ExplorerContract] = []
    for name in names:
        if not is_code_contract(name):
            continue
        key = name[: -len(CODE_CONTRACT_SUFFIX)]
        summary = summaries.get(f"{key}{SCHEMA_SUFFIX}")
        file = contract_origin_file(key)
        if file is not None:
            module = module_of(file, projects) or ""
            out.append(contract(name, CODE_SCOPE_FILE, file.rsplit("/", 1)[-1], file, module))
        elif summary is not None and summary.module is not None:
            # Ancien contrat par module : rangé dans le dossier de son projet.
            module = f"{key}{SCHEMA_SUFFIX}"
            out.append(
                contract(name, CODE_SCOPE_MODULE, summary.title, summary.module.project, module)
            )
        elif summary is not None:
            origin = (origins or {}).get(f"{key}{SCHEMA_SUFFIX}", ("",))[0]
            origin = origin or (summary.origins[0] if summary.origins else "")
            module = (module_of(origin, projects) or "") if origin else ""
            out.append(contract(name, CODE_SCOPE_CLASS, summary.title, origin, module))
        elif name == SOURCE_CONTRACT:
            out.append(contract(name, CODE_SCOPE_MODULE, "", "", ""))
        # Sinon : classe disparue de raw, son contrat sera retiré à la collecte suivante.
    return out


def _read_diagrams(raw_dir: Path) -> list[ExplorerDiagram]:
    """Les diagrammes de `raw/diagrams/`, relus dans leurs copies."""
    base = raw_dir / DIAGRAMS_DIR
    if not base.is_dir():
        return []
    out: list[ExplorerDiagram] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found = analyze_copy(path.relative_to(base).as_posix(), text)
        if found is not None:
            out.append(found)
    return sort_diagrams(out)


def sort_diagrams(diagrams: Iterable[ExplorerDiagram]) -> list[ExplorerDiagram]:
    """Dans l'ordre des fichiers d'origine, puis des blocs."""
    return sorted(diagrams, key=lambda d: (d.origin, d.block, d.format))


def _diagram_folder(mode: str, diagram: ExplorerDiagram) -> str:
    """Le dossier du fichier d'origine en arborescence d'origine (un diagramme vient
    toujours d'un dépôt) ; celui du format (`plantuml`, `mermaid`) dans les autres
    modes, comme un contrat complet."""
    if mode in ("kind", "parser"):
        return diagram.format
    return _dirname(diagram.origin)


def _contract_folder(mode: str, contract: ExplorerContract) -> str:
    """Le dossier de la copie est celui de ses schémas en arborescence d'origine
    (son chemin sous `contracts/` le porte déjà) ; dans les autres modes, le
    dossier du parseur du contrat (`openapi`, `graphql`, `wsdl`, `avro`).

    Un contrat reconstruit (ticket 4896fcb6) va dans le dossier de son fichier
    d'origine (`source`) : depuis le découpage par contrôleur (ticket 15b74980), celui
    de la classe ou des fonctions libres, « pour se trouver à côté du contrôleur » ;
    l'ancien contrat par module, dans le dossier de son fichier de projet ; dans les
    autres modes, dans le dossier de sa famille."""
    if contract.origin == CODE_ORIGIN:
        if mode in ("kind", "parser"):
            return FAMILY_OPENAPI_CODE
        return _dirname(contract.source)
    if mode in ("kind", "parser"):
        return contract.format or CONTRACTS_FOLDER
    return _dirname(contract.path)


def _dirname(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


def object_folder(mode: str, entries: SourceEntries, obj: ExplorerObject) -> str:
    if mode == "kind":
        return obj.kind
    if mode == "parser":
        return obj.parser or "unknown"
    if entries.type == "git":
        return _dirname(obj.origin)
    if entries.type == SALESFORCE_TYPE:
        # Une org n'a ni base ni schéma : ses objets sont à plat, par nom d'API.
        return ""
    if entries.type == DBT_CLOUD_TYPE:
        # Un environnement dbt : par type de nœud, puis package (`model.shop.orders`).
        parts = obj.origin.split(".")
        return "/".join(parts[:2]) if len(parts) >= 3 else obj.kind
    if entries.type:  # base de données : base > schéma (clé d'origine `schéma.objet`)
        schema = obj.origin.split(".", 1)[0] if "." in obj.origin else ""
        if not schema:
            schema = obj.file.split(".", 1)[0] if obj.file.count(".") >= 2 else ""
        return "/".join(p for p in (entries.database, schema) if p)
    return ""


def _document_folder(mode: str, entries: SourceEntries, doc: ExplorerDocument) -> str:
    if mode == "kind":
        return DOCUMENTS_FOLDER
    if mode == "parser":
        return MARKDOWN_PARSER
    return _dirname(doc.path) if entries.type == "git" else ""


def _ensure_folder(folders: dict[str, _Folder], path: str) -> _Folder:
    """Crée le dossier et ses ancêtres (chacun connaît ses sous-dossiers)."""
    if path in folders:
        return folders[path]
    folder = _Folder(path=path)
    folders[path] = folder
    if path:
        parent = _ensure_folder(folders, _dirname(path))
        parent.folders.add(path)
    return folder


@dataclass
class SourceEntries:
    """Ce que la couche raw d'une source contient, indépendamment du mode
    d'affichage : les dossiers se calculent à la volée pour le mode demandé."""

    slug: str
    label: str
    type: str
    database: str
    collected: bool
    objects: list[ExplorerObject]
    documents: list[ExplorerDocument]
    contracts: list[ExplorerContract] = field(default_factory=list)
    diagrams: list[ExplorerDiagram] = field(default_factory=list)
    # Faux pour une source que seule la base connaît : collectée dans l'espace, mais
    # déclarée dans le brouillon de quelqu'un d'autre (ticket 490a4b3c). Elle s'explore
    # en lecture ; rien ne s'écrit dessus. `collected_by` : l'auteur de sa collecte.
    declared: bool = True
    collected_by: str = ""
    # Non déclarée mais en attente de publication (ticket 15183a72, `sources.pending`) :
    # le brouillon d'une autre personne sur la branche la crée. Gael : on peut la curer,
    # copier ses documents et lire ses contrats ; la publication attend la sienne.
    pending: bool = False


@dataclass(frozen=True)
class RawLayer:
    """Ce que les entrées d'une source lisent de son `raw/` et de son `assets/`, d'où
    que ça vienne : des fichiers (`collect_source_entries`) ou de l'index des documents
    (`sources/raw_facts.py`, ticket 4618ee38). Les deux passent par
    `build_source_entries` : mêmes règles, même résultat."""

    # Les schémas de `raw/` (nom de fichier, résumé), dans l'ordre des noms.
    schemas: list[tuple[str, SchemaSummary]]
    origins: dict[str, tuple[str, str, str, str]]
    # Les noms de fichiers de `assets/` (badge « retenu »).
    retained: set[str]
    # Le schéma complet (au moins ce que lisent les règles de tri), par nom.
    full_schema: Callable[[str], dict[str, Any]]
    # Les ancres du `.view.yaml` d'un schéma, et les compteurs de son `.extend.yaml`.
    anchors: Callable[[str], tuple[tuple[str, str, str], ...]]
    functions: Callable[[str], FunctionCounts]
    documents: list[ExplorerDocument]
    contracts: list[ExplorerContract]
    diagrams: list[ExplorerDiagram] = field(default_factory=list)


def collect_source_entries(workdir: Path, slug: str) -> SourceEntries:
    """Lit la couche raw d'une source dans une copie de travail (sans badges « nouveau »
    / « modifié » : l'Explorateur les calcule depuis l'index des documents, ticket
    ae14a99b)."""
    source_dir = safe_source_path(workdir, slug)
    meta = _read_source_meta(source_dir, slug)
    raw_dir = source_dir / RAW_DIR
    if not raw_dir.is_dir():
        return build_source_entries(slug, meta, None)
    # Ticket aa40657e (règle de `tree_guard`) : un asset atteint à travers un lien
    # symbolique n'est pas retenu (`is_file()` le suivait).
    assets_dir = plain_assets_dir(workdir, slug)
    schemas = [
        (path.name, schema_summary(path))
        for path in sorted(raw_dir.iterdir())
        if path.is_file() and is_schema_name(path.name)
    ]
    manifests = _read_tech_manifests(raw_dir)
    # Le schéma SQL de chaque objet d'une base, pour la règle de tri « Schéma SQL » :
    # il n'est pas dans le schéma raw, le manifeste technique le garde (ticket ad8e0181).
    sql = sql_schema_names(manifests, {name: summary.title for name, summary in schemas})
    origins = tech_origins(manifests)
    layer = RawLayer(
        schemas=schemas,
        origins=origins,
        retained=(
            {p.name for p in assets_dir.iterdir() if is_plain_file(workdir, p)}
            if assets_dir is not None and assets_dir.is_dir()
            else set()
        ),
        full_schema=lambda name: with_sql_schema(_full_schema(raw_dir / name), sql.get(name, "")),
        anchors=lambda name: view_anchors(source_dir / VIEWS_DIR / _view_name(name)),
        functions=lambda name: extend_counts(raw_dir / _extend_name(name)),
        documents=_read_docs(raw_dir),
        contracts=sorted(
            [
                *_read_contracts(raw_dir),
                *code_contracts(
                    (p.name for p in raw_dir.iterdir() if p.is_file()), schemas, origins
                ),
            ],
            key=lambda c: c.path,
        ),
        diagrams=_read_diagrams(raw_dir),
    )
    return build_source_entries(slug, meta, layer)


def build_source_entries(
    slug: str,
    meta: SourceMeta,
    layer: RawLayer | None,
    base_blobs: dict[str, str] | None = None,
    current_blobs: dict[str, str] | None = None,
) -> SourceEntries:
    """Les entrées d'une source, depuis ce qu'on a lu de sa couche raw (`layer` None :
    pas de `raw/`, source jamais collectée). `base_blobs` : les schémas de la version
    de référence (nom → empreinte), base des badges « nouveau » / « modifié » ; None :
    aucun. `current_blobs` : les empreintes actuelles à leur comparer, quand elles ne
    sont pas le blob git du contenu (raw en base : sha256, ticket e9016242)."""
    if layer is None:
        return SourceEntries(slug, meta.label, meta.type, meta.database, False, [], [])
    rules: list[TriRule] = compile_rules(meta.rules) if meta.rules else []
    objects: list[ExplorerObject] = []
    for name, summary in layer.schemas:
        origin, parser, checksum, branch = layer.origins.get(name, ("", "", "", ""))
        if not origin and summary.origins:
            origin = summary.origins[0]
        badges: list[str] = []
        if name in layer.retained:
            badges.append(BADGE_RETAINED)
        if base_blobs is not None:
            known = base_blobs.get(name)
            current = (current_blobs or {}).get(name, summary.blob)
            if known is None:
                badges.append(BADGE_NEW)
            elif known != current:
                badges.append(BADGE_MODIFIED)
        excluded_by = ""
        if rules and not summary.error:
            rule = object_excluded(layer.full_schema(name), rules)
            if rule is not None:
                badges.append(BADGE_EXCLUDED)
                excluded_by = rule_label(rule)
        if summary.error:
            badges.append(BADGE_ERROR)
        objects.append(
            ExplorerObject(
                file=name,
                title=summary.title or Path(name).stem,
                kind=summary.kind or "object",
                fields=summary.fields,
                origin=origin,
                parser=parser,
                badges=tuple(badges),
                excluded_by=excluded_by,
                schema_id=summary.schema_id,
                checksum=checksum,
                branch=branch,
                visibility=summary.visibility,
                visibility_source=summary.visibility_source,
                refs=summary.refs,
                description=summary.description,
                top_fields=summary.top_fields,
                namespace=summary.namespace,
                facts=ObjectFacts(summary.annotations, summary.field_names, summary.field_types),
                module=(
                    replace(summary.module, anchors=layer.anchors(name)) if summary.module else None
                ),
                functions=layer.functions(name),
            )
        )
    return SourceEntries(
        slug,
        meta.label,
        meta.type,
        meta.database,
        True,
        objects,
        layer.documents,
        layer.contracts,
        layer.diagrams,
    )


def index_from_entries(
    entries: SourceEntries, mode: str = DEFAULT_MODE, error_origins: Iterable[str] = ()
) -> SourceIndex:
    """Range les objets et documents en dossiers pour un mode d'affichage.
    `error_origins` : fichiers d'origine signalés en erreur par la dernière
    collecte (lus à part : ils changent sans que la couche raw change)."""
    if mode not in MODES:
        mode = DEFAULT_MODE
    errors = set(error_origins)
    objects = [
        replace(o, badges=(*o.badges, BADGE_ERROR))
        if o.origin and o.origin in errors and BADGE_ERROR not in o.badges
        else o
        for o in entries.objects
    ]
    folders: dict[str, _Folder] = {"": _Folder(path="")}
    for obj in objects:
        _ensure_folder(folders, object_folder(mode, entries, obj)).objects.append(obj)
    for doc in entries.documents:
        _ensure_folder(folders, _document_folder(mode, entries, doc)).documents.append(doc)
    for contract in entries.contracts:
        _ensure_folder(folders, _contract_folder(mode, contract)).contracts.append(contract)
    for diagram in entries.diagrams:
        _ensure_folder(folders, _diagram_folder(mode, diagram)).diagrams.append(diagram)
    return SourceIndex(
        entries.slug,
        entries.label,
        entries.type,
        mode,
        entries.collected,
        objects,
        entries.documents,
        folders,
        entries.contracts,
        entries.diagrams,
    )


def build_source_index(
    workdir: Path,
    slug: str,
    mode: str = DEFAULT_MODE,
    *,
    error_origins: Iterable[str] = (),
) -> SourceIndex:
    """Index d'une source lu directement dans une copie de travail."""
    return index_from_entries(collect_source_entries(workdir, slug), mode, error_origins)


def list_source_slugs(workdir: Path) -> list[str]:
    """Slugs des sources déclarées dans la copie (un manifeste par répertoire)."""
    base = workdir / SOURCES_DIR
    if not base.is_dir():
        return []
    # Ticket 2850728e : un dossier de source (ou `sources/`) en lien n'est pas une source :
    # toutes ses lectures sont refusées (`safe_source_path`) ; le lister l'annonçait à tort.
    return sorted(
        p.name
        for p in base.iterdir()
        if p.is_dir() and is_plain_file(workdir, p / MANIFEST_FILENAME)
    )


# --- Vues rendues à l'API -----------------------------------------------------


def folder_item_count(folder: _Folder) -> int:
    return (
        len(folder.folders)
        + len(folder.objects)
        + len(folder.documents)
        + len(folder.contracts)
        + len(folder.diagrams)
    )


def subtree_file_counts(index: SourceIndex, family: str = "") -> dict[str, int]:
    """Fichiers (objets + documents) de chaque dossier, sous-arbre compris, en
    une passe : chaque dossier ajoute les siens à tous ses ancêtres. `family`
    (schema | openapi | graphql | wsdl | avro | markdown | plantuml | mermaid) : ne
    compte que ce type, pour que l'arbre suive le filtre « Type »."""
    counts = dict.fromkeys(index.folders, 0)
    for path, folder in index.folders.items():
        if not family:
            own = folder_item_count(folder) - len(folder.folders)
        elif family == FAMILY_MARKDOWN:
            own = len(folder.documents)
        elif family in DIAGRAM_FAMILIES:
            own = sum(1 for d in folder.diagrams if d.format == family)
        else:
            own = sum(1 for o in folder.objects if object_family(o) == family)
            # Le contrat complet est de la famille de son format.
            own += sum(1 for c in folder.contracts if contract_family(c) == family)
        if not own:
            continue
        current: str | None = path
        while current is not None:
            counts[current] = counts.get(current, 0) + own
            current = _dirname(current) if current else None
    return counts


@dataclass(frozen=True)
class SearchCriteria:
    """Critères de recherche de l'explorateur, combinés en ET (ticket docflow
    be0f301c). Évalués AVANT la limite du nombre de résultats : filtrer après
    la coupe (comme le faisait l'écran) rendait 3 objets quand il en existait 40.
    Un critère vide ne filtre pas."""

    # Plein texte (voir `text_search`) : chaque mot dans le titre ou le nom de fichier
    # d'un objet ; pour un contrat complet, dans son nom d'origine, son titre, sa
    # version ou son chemin.
    text: str = ""
    tag: str = ""
    visibilities: frozenset[str] = frozenset()  # vide : toutes
    kind: str = ""
    badge: str = ""
    hide_excluded: bool = False
    # « Objets modifiés » (ticket c8185c47) : nouveaux OU modifiés à la dernière
    # collecte (ticket e9016242) ; le filtre État n'en prend qu'un à la fois.
    changed: bool = False
    # Famille (ticket 915c76d2) : schema | openapi | markdown ; "" : toutes. Ne
    # déclenche pas une recherche à elle seule (elle filtre aussi un dossier,
    # côté écran) : absente de `active`.
    family: str = ""

    def active(self) -> bool:
        return bool(
            self.text.strip()
            or self.tag
            or self.visibilities
            or self.kind
            or self.badge
            or self.hide_excluded
            or self.changed
        )


FAMILY_SCHEMA = "schema"
FAMILY_OPENAPI = "openapi"
FAMILY_GRAPHQL = "graphql"
FAMILY_WSDL = "wsdl"
FAMILY_AVRO = "avro"  # ticket a4aa2865
# Contrats reconstruits depuis le code (ticket 4896fcb6) : famille à part de
# « openapi », réservée aux contrats déposés ; aucun objet n'en est.
FAMILY_OPENAPI_CODE = "openapi-code"
FAMILY_MARKDOWN = "markdown"  # les documents : aucun objet n'en est
# Les diagrammes (ticket ee2949c2) : aucun objet n'en est non plus.
FAMILY_PLANTUML = "plantuml"
FAMILY_MERMAID = "mermaid"
DIAGRAM_FAMILIES = (FAMILY_PLANTUML, FAMILY_MERMAID)
FAMILIES = (
    FAMILY_SCHEMA,
    FAMILY_OPENAPI,
    FAMILY_OPENAPI_CODE,
    FAMILY_GRAPHQL,
    FAMILY_WSDL,
    FAMILY_AVRO,
    FAMILY_MARKDOWN,
    *DIAGRAM_FAMILIES,
)


def contract_family(contract: ExplorerContract) -> str:
    """La famille d'un contrat : son format, sauf un contrat reconstruit depuis le code
    (ticket 4896fcb6), de sa propre famille. Gael (13/12/2026) : « que les contrats
    construits à partir des classes soient identifiables en sélectionnant un type :
    "Contrat OpenAPI auto-buildé" »."""
    return FAMILY_OPENAPI_CODE if contract.origin == CODE_ORIGIN else contract.format


def object_family(obj: ExplorerObject) -> str:
    """« openapi » pour un objet issu d'un contrat OpenAPI (parseur openapi,
    contrat trouvé dans une source Git), « graphql » / « wsdl » / « avro » pour
    un contrat GraphQL ou WSDL (ticket e98c93a1) ou Avro (ticket a4aa2865),
    « schema » pour tout autre."""
    if obj.parser.startswith("openapi"):
        return FAMILY_OPENAPI
    if obj.parser in (FAMILY_GRAPHQL, FAMILY_WSDL, FAMILY_AVRO):
        return obj.parser
    return FAMILY_SCHEMA


def object_matches(obj: ExplorerObject, criteria: SearchCriteria) -> bool:
    if not text_matches(query_words(criteria.text), (obj.title, obj.file)):
        return False
    if criteria.tag and not any(t.tag == criteria.tag for t in obj.tags):
        return False
    if criteria.visibilities and obj.visibility not in criteria.visibilities:
        return False
    if criteria.kind and obj.kind != criteria.kind:
        return False
    if criteria.badge and criteria.badge not in obj.badges:
        return False
    if criteria.changed and BADGE_NEW not in obj.badges and BADGE_MODIFIED not in obj.badges:
        return False
    if criteria.family and object_family(obj) != criteria.family:
        return False
    return not (criteria.hide_excluded and BADGE_EXCLUDED in obj.badges)


def scope_objects(index: SourceIndex, path: str = "") -> Iterator[tuple[str, ExplorerObject]]:
    """(dossier, objet) du dossier `path` ET de tous ses sous-dossiers, dans
    l'ordre des dossiers. Un dossier qui ne contient que des sous-dossiers
    (cas de `src`) a donc une portée non vide : ses filtres servent."""
    prefix = f"{path}/" if path else ""
    for folder in sorted(index.folders):
        if path and folder != path and not folder.startswith(prefix):
            continue
        yield from ((folder, obj) for obj in index.folders[folder].objects)


@dataclass
class SearchFacets:
    """Valeurs présentes dans la portée (sources et dossier), indépendamment des
    autres filtres : ce que les listes déroulantes proposent."""

    tags: set[str] = field(default_factory=set)
    visibilities: set[str] = field(default_factory=set)
    kinds: set[str] = field(default_factory=set)
    badges: set[str] = field(default_factory=set)

    def add(self, obj: ExplorerObject) -> None:
        self.tags.update(t.tag for t in obj.tags)
        if obj.visibility:
            self.visibilities.add(obj.visibility)
        self.kinds.add(obj.kind)
        self.badges.update(obj.badges)


def search_objects(
    index: SourceIndex,
    criteria: SearchCriteria,
    path: str = "",
    facets: SearchFacets | None = None,
    limit: int = SEARCH_LIMIT,
) -> list[tuple[str, ExplorerObject]]:
    """Objets de la portée qui remplissent tous les critères, au plus `limit`.
    `facets`, si fourni, reçoit les valeurs de TOUTE la portée (le parcours
    continue au-delà de la limite pour elles). Aucun critère : aucun résultat
    (l'écran montre alors le dossier)."""
    found: list[tuple[str, ExplorerObject]] = []
    searching = criteria.active()
    for folder, obj in scope_objects(index, path):
        if facets is not None:
            facets.add(obj)
        elif not searching or len(found) >= limit:
            break
        if searching and len(found) < limit and object_matches(obj, criteria):
            found.append((folder, obj))
    return found


def contract_matches(contract: ExplorerContract, criteria: SearchCriteria) -> bool:
    """Un contrat complet ne répond qu'au texte (et à la famille, son format) : tag,
    visibilité, type et état sont des propriétés d'objets, qu'un contrat n'a pas —
    un de ces critères posé, aucun contrat ne remonte."""
    words = query_words(criteria.text)
    if not words:
        return False
    if (
        criteria.tag
        or criteria.visibilities
        or criteria.kind
        or criteria.badge
        or criteria.changed
        or criteria.hide_excluded
    ):
        return False
    if criteria.family and contract_family(contract) != criteria.family:
        return False
    # Le titre du module : depuis le découpage par contrôleur (ticket 15b74980), chercher
    # un module trouve encore ses contrats reconstruits, titrés de leur classe.
    fields = (
        contract.source,
        contract.title,
        contract.version,
        contract.path,
        contract.module_title,
    )
    return text_matches(words, fields)


def search_contracts(
    index: SourceIndex, criteria: SearchCriteria, path: str = ""
) -> list[tuple[str, ExplorerContract]]:
    """Contrats complets de la portée (dossier `path` et sous-dossiers) trouvés par
    le texte (Gael, 02/12/2026 : rechercher sur les noms des contrats d'origine)."""
    prefix = f"{path}/" if path else ""
    return [
        (folder, contract)
        for folder in sorted(index.folders)
        if not path or folder == path or folder.startswith(prefix)
        for contract in index.folders[folder].contracts
        if contract_matches(contract, criteria)
    ]


def match_counts(index: SourceIndex, criteria: SearchCriteria) -> dict[str, int]:
    """Objets correspondant aux critères par dossier, sous-dossiers compris
    (« » = toute la source). Sert à l'arbre filtré : un dossier absent n'a aucun
    objet correspondant, ni lui ni sa descendance, et disparaît de l'arbre.
    Toute la source, sans limite : l'arbre dit OÙ sont les objets trouvés."""
    counts: dict[str, int] = {}
    for path, folder in index.folders.items():
        # Les contrats trouvés comptent aussi : l'arbre filtré mène à eux.
        own = sum(1 for o in folder.objects if object_matches(o, criteria)) + sum(
            1 for c in folder.contracts if contract_matches(c, criteria)
        )
        if not own:
            continue
        current: str | None = path
        while current is not None:
            counts[current] = counts.get(current, 0) + own
            current = _dirname(current) if current else None
    return counts


def sort_objects(objects: Sequence[ExplorerObject]) -> list[ExplorerObject]:
    return sorted(objects, key=lambda o: (o.title.casefold(), o.file))
