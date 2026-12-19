"""Conventions des schémas générés, communes à tous les parseurs et extracteurs.

Ce module fixe **ce que produit** tout parseur (un fichier C#, une table SQL, un
contrat OpenAPI) pour que les schémas se lisent, se comparent et se relient de la
même façon :

- JSON Schema 2020-12, un fichier par objet, **identité stable** (`$id`) ;
- toute clef non standard commence par `x-` (métadonnées d'origine) ;
- **visibilité** (`x-visibility`) obligatoire sur un objet issu d'un parseur de
  **code** (repéré par `x-language`), parmi public / internal / protected /
  private ; absente pour le SQL et les contrats ;
- **sortie déterministe** : clefs triées, fin de ligne et encodage fixés ;
- **fichier YAML** `<clé>.schema.yaml` (ticket docflow 5cc1cb07, Gael 23/11/2026 :
  « tu vas passer tous les raw qui sont en json en yaml ») ; le suffixe double
  évite la collision avec les index YAML de `raw/` (`manifest.yaml`…).

`validate_schema` refuse un schéma non conforme ; la collecte signale alors le
fichier d'origine et la règle violée, et n'écrit rien. `dump_schema` sérialise de
façon déterministe (deux lectures du même original → mêmes octets).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import yaml

from ossie_studio.parsers.yaml_shape import YamlShapeError, checked_loader

# Suffixe d'un fichier de schéma (raw comme asset) ; `$id` et `$ref` le portent.
SCHEMA_SUFFIX = ".schema.yaml"


def schema_file(key: str) -> str:
    """Nom du fichier (et `$id`) du schéma de clé `key`."""
    return f"{key}{SCHEMA_SUFFIX}"


def schema_key(name: str) -> str:
    """Clé d'un nom de fichier de schéma (`order.schema.yaml` → `order`)."""
    return name[: -len(SCHEMA_SUFFIX)] if name.endswith(SCHEMA_SUFFIX) else name


def is_schema_name(name: str) -> bool:
    """Un fichier de schéma directement dans son dossier (`raw/`, `assets/`)."""
    return name.endswith(SCHEMA_SUFFIX) and "/" not in name


_BaseLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_BaseDumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


class _SchemaDumper(_BaseDumper):  # type: ignore[misc,valid-type]
    """Écriture des schémas : un texte sur plusieurs lignes (description
    Markdown, diagramme Mermaid) en bloc littéral `|`, lisible dans un diff. Jamais
    d'ancre ni d'alias (`&id001`, `*id001`) : un objet partagé en mémoire (les
    autorisations d'un contrôleur, reprises par chaque action) est écrit en entier à
    chaque endroit, comme le lirait un outil qui ignore les alias YAML."""

    def ignore_aliases(self, data: Any) -> bool:
        return True


def _str_representer(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_SchemaDumper.add_representer(str, _str_representer)


class _SchemaLoader(_BaseLoader):  # type: ignore[misc,valid-type]
    """Lecture sûre SANS conversion implicite des dates : une valeur comme
    `2026-11-22` reste une chaîne, comme en JSON (sinon un objet date casse la
    mise en index et les comparaisons)."""


_SchemaLoader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in _BaseLoader.yaml_implicit_resolvers.items()
}


# Forme contrôlée avant construction (`yaml_shape`) : un schéma est souvent un fichier
# collecté, donc écrit par n'importe qui.
_CheckedSchemaLoader = checked_loader(_SchemaLoader)


class SchemaReadError(ValueError):
    """Contenu de schéma illisible (YAML invalide)."""


_JSON_SCALARS = (str, int, float, bool, type(None))


def check_json_types(value: Any) -> None:
    """Refuse (SchemaReadError) un document lu en YAML qui n'est pas du JSON : un type
    que construit une balise (`!!binary` → bytes, `!!set` → set, `!!timestamp` → date)
    ou une structure qui se contient elle-même (alias récursif).

    Ticket f19d34e8 : ces documents passaient la lecture, puis leurs faits étaient
    refusés par `json.dumps` au rangement en base, sans nommer le fichier. Contrôle
    après chargement plutôt que sur le graphe des nœuds (`yaml_shape.check_shape`, qui
    borne déjà la forme dépliée dans `load_schema`) : il suffit ici et couvre aussi les
    balises. Pile explicite, jamais de récursion ; un
    nœud partagé par une ancre ordinaire n'est visité qu'une fois."""
    stack: list[tuple[Any, bool]] = [(value, False)]
    on_path: set[int] = set()
    done: set[int] = set()
    while stack:
        node, leaving = stack.pop()
        if leaving:
            on_path.discard(id(node))
            done.add(id(node))
            continue
        if isinstance(node, _JSON_SCALARS) or id(node) in done:
            continue
        if id(node) in on_path:
            raise SchemaReadError("alias YAML récursif")
        if isinstance(node, dict):
            if not all(isinstance(key, _JSON_SCALARS) for key in node):
                raise SchemaReadError("clé YAML hors JSON")
            children: list[Any] = list(node.values())
        elif isinstance(node, list):
            children = node
        else:
            raise SchemaReadError(f"type YAML hors JSON : {type(node).__name__}")
        on_path.add(id(node))
        stack.append((node, True))
        stack.extend((child, False) for child in children)


def load_schema(text: str | bytes) -> Any:
    """Lit un schéma (YAML ; un JSON, sous-ensemble de YAML, se lit aussi).
    Lève SchemaReadError si le texte est illisible. Le résultat n'est pas
    forcément un objet : à l'appelant de vérifier."""
    try:
        return yaml.load(text, Loader=_CheckedSchemaLoader)  # noqa: S506 — chargeur sûr
    except yaml.YAMLError as exc:
        raise SchemaReadError(str(exc)) from None
    except YamlShapeError as exc:
        # Faille H6 (ticket e4b892f0) : un fichier collecté dont les ancres se déplient
        # hors de proportion (bombe par fusion `<<`) est refusé avant construction.
        raise SchemaReadError(exc.detail) from None


# Vocabulaire JSON Schema 2020-12 (mots-clefs standard). Toute autre clef doit
# commencer par `$` (noyau) ou `x-` (extension), sinon elle est refusée.
STANDARD_KEYWORDS: frozenset[str] = frozenset(
    {
        # noyau
        "$schema",
        "$id",
        "$ref",
        "$defs",
        "$anchor",
        "$dynamicRef",
        "$dynamicAnchor",
        "$vocabulary",
        "$comment",
        # applicateurs
        "allOf",
        "anyOf",
        "oneOf",
        "not",
        "if",
        "then",
        "else",
        "dependentSchemas",
        "prefixItems",
        "items",
        "contains",
        "properties",
        "patternProperties",
        "additionalProperties",
        "propertyNames",
        "unevaluatedItems",
        "unevaluatedProperties",
        # validation
        "type",
        "enum",
        "const",
        "multipleOf",
        "maximum",
        "exclusiveMaximum",
        "minimum",
        "exclusiveMinimum",
        "maxLength",
        "minLength",
        "pattern",
        "maxItems",
        "minItems",
        "uniqueItems",
        "maxContains",
        "minContains",
        "maxProperties",
        "minProperties",
        "required",
        "dependentRequired",
        # annotations et format
        "title",
        "description",
        "default",
        "deprecated",
        "readOnly",
        "writeOnly",
        "examples",
        "format",
        "contentEncoding",
        "contentMediaType",
        "contentSchema",
    }
)

# Clefs dont la valeur est un (ou des) sous-schéma(s) : on y descend pour valider.
_SCHEMA_VALUE = (
    "items",
    "contains",
    "additionalProperties",
    "propertyNames",
    "not",
    "if",
    "then",
    "else",
    "unevaluatedItems",
    "unevaluatedProperties",
    "contentSchema",
)
_SCHEMA_LIST = ("allOf", "anyOf", "oneOf", "prefixItems")
_SCHEMA_MAP = ("properties", "patternProperties", "$defs", "dependentSchemas")

VISIBILITIES: frozenset[str] = frozenset({"public", "internal", "protected", "private"})
CODE_LANGUAGE_KEY = "x-language"
VISIBILITY_KEY = "x-visibility"
# À côté d'un `x-unresolved-type` : le nombre d'arguments de type de la référence
# (`Result<int>` → 1), pour les langages où `Result` et `Result<T>` sont deux types
# (C#, ticket 6cca030b). Absent : 0 pour ces langages, inconnu pour les autres.
TYPE_ARITY_KEY = "x-type-arity"


class ConventionError(Exception):
    """Schéma non conforme aux conventions, porté par un code de règle stable
    (missing_id, unknown_key, not_object, visibility_missing, visibility_invalid,
    functions_in_schema, module_invalid, shape_invalid ; functions_invalid et
    view_invalid pour les fichiers voisins de la cartographie applicative ; `sf_*`
    pour un objet Salesforce, voir `salesforce_format.validate_salesforce_schema`).
    `shape_invalid` : un mot-clé n'a pas la forme que lisent le raw et la curation
    (le mot-clé en détail) ; le plus souvent un contrat tiers écrit à la main."""

    def __init__(self, rule: str, detail: str = "") -> None:
        super().__init__(rule)
        self.rule = rule
        self.detail = detail


def _check_keys(node: dict[str, Any]) -> None:
    """Toute clef d'un nœud de schéma est standard, de noyau (`$`) ou `x-`."""
    for key in node:
        if key in STANDARD_KEYWORDS or key.startswith("$") or key.startswith("x-"):
            continue
        raise ConventionError("unknown_key", key)


def _walk(node: Any) -> None:
    """Valide récursivement les clefs des nœuds en position de schéma, sans
    descendre dans les valeurs de données (enum, const, default, examples, x-*)."""
    if not isinstance(node, dict):
        return
    _check_keys(node)
    for key in _SCHEMA_VALUE:
        if key in node and isinstance(node[key], dict):
            _walk(node[key])
    # Forme des mots-clés qui portent des sous-schémas (ticket 65d21f93) : un contrat écrit
    # à la main peut mettre `properties: [id, name]` ; `.values()` levait `AttributeError`
    # et, pour un parseur de code, arrêtait toute la collecte. Une chaîne sous `allOf` se
    # lisait caractère par caractère, acceptée sans rien dire. `null` vaut absence.
    for key in _SCHEMA_LIST:
        items = node.get(key)
        if items is not None and not isinstance(items, list):
            raise ConventionError("shape_invalid", key)
        for item in items or []:
            _walk(item)
    for key in _SCHEMA_MAP:
        entries = node.get(key)
        if entries is not None and not isinstance(entries, dict):
            raise ConventionError("shape_invalid", key)
        for value in (entries or {}).values():
            _walk(value)


def required_names(schema: Mapping[str, Any]) -> set[str]:
    """Les noms du `required` racine d'un schéma, ou rien s'il n'est pas une liste.

    Les lecteurs du raw passent par ici (ticket 4bda1580) : un raw inscrit avant que le
    validateur refuse ces formes peut encore porter `required: true` ou une liste de
    dictionnaires (`set(...)` levait). Seules les chaînes nomment un champ ; le reste
    est ignoré plutôt que réparé, le schéma brut n'étant jamais réécrit."""
    found = schema.get("required")
    if not isinstance(found, list):
        return set()
    return {name for name in found if isinstance(name, str)}


def validate_schema(schema: dict[str, Any]) -> None:
    """Vérifie qu'un schéma respecte les conventions. Lève ConventionError sinon."""
    if not isinstance(schema, dict):
        raise ConventionError("not_object")
    identity = schema.get("$id")
    if not isinstance(identity, str) or not identity.strip():
        raise ConventionError("missing_id")
    # `required` racine : liste de noms, ou absent (ticket 4bda1580). Accepté tel quel,
    # `required: true` passait dans le raw puis faisait lever le calcul des faits, et
    # tout l'espace répondait en 500. Contrôle limité à la racine, la seule que lisent
    # le raw et la curation : `required: true` sur une propriété (draft-03) reste admis.
    required = schema.get("required")
    if required is not None and (
        not isinstance(required, list) or not all(isinstance(r, str) for r in required)
    ):
        raise ConventionError("shape_invalid", "required")
    _walk(schema)
    # `minItems` d'une propriété racine : lu par les cardinalités du graphe (même ticket).
    # Contrôle étroit, là où il est lu : d'autres facettes texte (WSDL) restent admises.
    for prop in (schema.get("properties") or {}).values():
        found = prop.get("minItems") if isinstance(prop, dict) else None
        if found is not None and (isinstance(found, bool) or not isinstance(found, int)):
            raise ConventionError("shape_invalid", "minItems")
    # Cartographie applicative (enabler 6c97ad98) : les fonctions vivent dans le
    # `<clé>.extend.yaml`, jamais dans le schéma ; un module a sa propre forme et
    # pas de visibilité. Import tardif : `application` s'appuie sur ce module.
    from ossie_studio.parsers.application import FUNCTION_KEYS, is_module, validate_module

    for node in (schema, *(v for v in (schema.get("properties") or {}).values())):
        if isinstance(node, dict):
            found = sorted(FUNCTION_KEYS & set(node))
            if found:
                raise ConventionError("functions_in_schema", found[0])
    if is_module(schema):
        validate_module(schema)
        return
    # Objet Salesforce (enabler f8d52291) : famille, type normalisé de chaque
    # champ, record types. Import tardif : `salesforce_format` s'appuie sur ce module.
    from ossie_studio.parsers.salesforce_format import (
        is_salesforce_object,
        validate_salesforce_schema,
    )

    if is_salesforce_object(schema):
        validate_salesforce_schema(schema)
    # Visibilité obligatoire pour un objet issu d'un parseur de code.
    if CODE_LANGUAGE_KEY in schema:
        _check_visibility(schema, "visibility_missing", "visibility_invalid")
        for name, field in (schema.get("properties") or {}).items():
            if isinstance(field, dict):
                _check_visibility(field, "field_visibility_missing", "visibility_invalid", name)


def _check_visibility(node: dict[str, Any], missing: str, invalid: str, detail: str = "") -> None:
    value = node.get(VISIBILITY_KEY)
    if value is None:
        raise ConventionError(missing, detail)
    if value not in VISIBILITIES:
        raise ConventionError(invalid, str(value))


def dump_schema(schema: dict[str, Any]) -> str:
    """Sérialisation déterministe d'un schéma en YAML : clefs triées, blocs (pas
    de style en ligne), Unicode conservé, aucune ligne repliée, fin de ligne
    finale. Deux appels donnent les mêmes octets (pas de faux diff à chaque
    collecte)."""
    return yaml.dump(
        schema,
        Dumper=_SchemaDumper,
        sort_keys=True,
        allow_unicode=True,
        default_flow_style=False,
        width=1_000_000,
    )
