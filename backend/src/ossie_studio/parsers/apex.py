"""Parseur `apex` (ticket a2f5afa8) : lit les fichiers `.cls` d'un dépôt Salesforce
et produit un schéma par classe, interface, énumération et classe interne, selon les
conventions des schémas générés — calqué sur le parseur C#.

Analyse **syntaxique** (tree-sitter, grammaire Apex communautaire) : le code n'est
ni compilé ni exécuté. Un type venu d'un autre fichier, d'un objet Salesforce ou de
la plateforme devient `x-unresolved-type`, avec le nom tel qu'écrit ; le socle le
relie ensuite au schéma de même nom de la source (`sources/schema_resolve.py`).

**Apex est insensible à la casse** : les mots-clefs, les types de la plateforme
(`string`, `LIST<…>`) et les types du fichier se reconnaissent quelle que soit leur
casse, et le socle relie une référence d'un schéma Apex sans tenir compte de la
casse — `account` et `ACCOUNT` pointent vers le schéma `Account` que le parseur
`sfdx` a écrit dans la même source.

**Fonctions** : les méthodes `global`, `public` et `protected` d'un type vont dans
son `<clé>.extend.yaml`, avec leurs annotations (`@AuraEnabled`,
`@InvocableMethod`…). Points d'entrée : les méthodes `@HttpGet`… d'une classe
`@RestResource` (route = `/services/apexrest` + `urlMapping`) et les classes de
traitement différé (`Schedulable`, `Queueable`, `Database.Batchable`).

**Fichier qui ne s'analyse pas** : une erreur de syntaxe dans la partie lue (les
déclarations) fait échouer le fichier, signalé avec sa ligne ; les autres
continuent. Le corps des méthodes n'est pas lu : une erreur qui y reste enfermée
n'empêche rien.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from tree_sitter import Node

from ossie_studio.parsers.application import dump_functions
from ossie_studio.parsers.base import (
    CIBLE_RAW,
    ParsedObject,
    ParserError,
    PluginContext,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.parsers.enum_members import ENUM_MEMBERS_KEY, enum_member
from ossie_studio.parsers.treesitter import grammar_version, node_text
from ossie_studio.parsers.treesitter import parse as ts_parse

APEX_PARSER_ID = "apex"
LANGUAGE = "apex"
# Marque d'une classe de test (`@IsTest`) et de ses classes internes.
TEST_KEY = "x-test"
# Un même type défini par deux fichiers de la source (deux dossiers de paquets).
DUPLICATE = "sfdx_duplicate"

_GLOBS = ["**/*.cls"]
_SLUG = re.compile(r"[^a-zA-Z0-9]+")

# Correspondance des types Apex vers JSON Schema (noms comparés sans la casse).
# Toute variable Apex peut valoir `null` : aucun champ n'est obligatoire de ce fait.
_PRIMITIVES: dict[str, dict[str, Any]] = {
    "string": {"type": "string"},
    "id": {"type": "string"},
    "boolean": {"type": "boolean"},
    "integer": {"type": "integer", "format": "int32"},
    "long": {"type": "integer", "format": "int64"},
    "double": {"type": "number", "format": "double"},
    "decimal": {"type": "number"},
    "date": {"type": "string", "format": "date"},
    "datetime": {"type": "string", "format": "date-time"},
    "time": {"type": "string", "format": "time"},
    "blob": {"type": "string", "format": "byte"},
    "object": {},
    "sobject": {"type": "object"},
}
_LIST_TYPES = frozenset({"list", "set"})
_DICT_TYPES = frozenset({"map"})
_KINDS = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
}
# Annotations de la plateforme, sous leur écriture de référence (le code les écrit
# dans n'importe quelle casse : `@isTest`, `@IsTest`, `@ISTEST`).
_ANNOTATIONS = {
    name.casefold(): name
    for name in (
        "AuraEnabled",
        "Deprecated",
        "Future",
        "HttpDelete",
        "HttpGet",
        "HttpPatch",
        "HttpPost",
        "HttpPut",
        "InvocableMethod",
        "InvocableVariable",
        "IsTest",
        "JsonAccess",
        "NamespaceAccessible",
        "ReadOnly",
        "RemoteAction",
        "RestResource",
        "SuppressWarnings",
        "TestSetup",
        "TestVisible",
    )
}
_HTTP_ANNOTATIONS = {
    "HttpGet": "GET",
    "HttpPost": "POST",
    "HttpPut": "PUT",
    "HttpPatch": "PATCH",
    "HttpDelete": "DELETE",
}
# Une classe `@RestResource` répond sous cette racine, suivie de son `urlMapping`.
REST_ROOT = "/services/apexrest"
# Interfaces de traitement différé : la classe est un point d'entrée « tâche ».
_TASK_BASES = frozenset(
    {
        "schedulable",
        "queueable",
        "database.batchable",
        "system.schedulable",
        "system.queueable",
    }
)
# Sous-arbres qui ne sont pas lus : une erreur de syntaxe y reste sans effet.
_OPAQUE = frozenset(
    {
        "block",
        "constructor_body",
        "static_initializer",
        "accessor_list",
        "annotation_argument_list",
    }
)
# `.cls` est aussi l'extension d'une classe LaTeX ou Visual Basic : hors d'un dossier
# `classes/`, le fichier doit porter une déclaration de type Apex. Les répétitions
# sont bornées : le temps de recherche reste proportionnel à la taille du fichier.
_DECLARATION = re.compile(
    rb"^[ \t]*(?:@\w+(?:[ \t]*\([^)\n]*\))?\s*){0,8}"
    rb"(?:(?:public|private|global|protected|virtual|abstract"
    rb"|(?:with|without|inherited)\s+sharing)\s+){0,6}"
    rb"(?:class|interface|enum)\s+\w",
    re.IGNORECASE | re.MULTILINE,
)


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-").lower() or "objet"


# --- Représentation intermédiaire --------------------------------------------------------


@dataclass
class _TypeRef:
    kind: str  # named | array | dict | empty
    name: str = ""
    inner: _TypeRef | None = None
    value: _TypeRef | None = None


@dataclass
class _Member:
    name: str
    type_ref: _TypeRef
    doc: str
    annotations: list[dict[str, Any]]
    visibility_source: str | None
    required: bool


@dataclass
class _Param:
    name: str
    type_ref: _TypeRef
    type_text: str


@dataclass
class _Method:
    name: str
    visibility: str
    visibility_source: str | None
    static: bool
    is_async: bool
    params: list[_Param]
    result: _TypeRef | None  # None sans résultat (`void`)
    returns_text: str
    doc: str
    annotations: list[dict[str, Any]]
    line: int
    file: str = ""
    entry: dict[str, Any] | None = None


@dataclass
class _Type:
    qualified: str  # `Externe.Interne` pour une classe interne
    name: str
    kind: str
    visibility: str
    visibility_source: str | None
    doc: str
    bases: list[str]
    annotations: list[dict[str, Any]]
    outer: str = ""  # nom qualifié du type englobant
    test: bool = False
    members: list[_Member] = field(default_factory=list)
    enum_members: list[dict[str, Any]] = field(default_factory=list)
    methods: list[_Method] = field(default_factory=list)
    entry: dict[str, Any] | None = None


# --- Navigation de l'arbre ---------------------------------------------------------------


def _text(src: bytes, node: Node | None) -> str:
    return node_text(src, node) if node is not None else ""


def _modifiers_node(node: Node) -> Node | None:
    return next((c for c in node.named_children if c.type == "modifiers"), None)


def _tokens(node: Node) -> set[str]:
    """Les mots-clefs d'une déclaration (`public`, `static`, `with_sharing`…), en
    minuscules : la grammaire les reconnaît dans n'importe quelle casse."""
    modifiers = _modifiers_node(node)
    if modifiers is None:
        return set()
    return {
        child.type.casefold()
        for modifier in modifiers.named_children
        if modifier.type == "modifier"
        for child in modifier.children
    }


def _visibility(tokens: set[str]) -> tuple[str, str | None]:
    """`global` (visible de tout code Apex) et `webservice` valent `public`, avec
    le mot-clef d'origine ; sans mot-clef, un membre ou une classe interne est
    `private`."""
    if "global" in tokens:
        return "public", "global"
    if "webservice" in tokens:
        return "public", "webservice"
    if "public" in tokens:
        return "public", None
    if "protected" in tokens:
        return "protected", None
    return "private", None


def _doc_comment(src: bytes, node: Node) -> str:
    """Le commentaire ApexDoc (`/** … */`) qui précède une déclaration : le texte
    de l'étiquette `@description` s'il y en a une, sinon ce qui précède la première
    étiquette (`@param`, `@return`, `@author`…)."""
    prev = node.prev_sibling
    if prev is None or prev.type != "block_comment":
        return ""
    text = _text(src, prev)
    if not text.startswith("/**"):
        return ""
    body = text[3:-2] if text.endswith("*/") else text[3:]
    lead: list[str] = []
    described: list[str] = []
    tag = ""
    for raw in body.splitlines():
        line = raw.strip().lstrip("*").strip()
        if line.startswith("@"):
            head, _, rest = line.partition(" ")
            tag = head.casefold()
            if tag == "@description" and rest.strip():
                described.append(rest.strip())
        elif not line:
            continue
        elif not tag:
            lead.append(line)
        elif tag == "@description":
            described.append(line)
    return re.sub(r"\s+", " ", " ".join(described or lead)).strip()


def _annotations(src: bytes, node: Node) -> list[dict[str, Any]]:
    modifiers = _modifiers_node(node)
    if modifiers is None:
        return []
    result: list[dict[str, Any]] = []
    for anno in modifiers.named_children:
        if anno.type != "annotation":
            continue
        written = _text(src, anno.child_by_field_name("name"))
        arguments = anno.child_by_field_name("arguments")
        args = [
            re.sub(r"\s+", " ", _text(src, a)).strip()
            for a in (arguments.named_children if arguments is not None else [])
            if not a.is_error and "comment" not in a.type
        ]
        result.append({"nom": _ANNOTATIONS.get(written.casefold(), written), "arguments": args})
    return result


def _annotation_values(annotation: dict[str, Any]) -> dict[str, str]:
    """Les réglages `clef=valeur` d'une annotation (clefs en minuscules)."""
    values: dict[str, str] = {}
    for argument in annotation["arguments"]:
        key, sep, value = argument.partition("=")
        if sep:
            values[key.strip().casefold()] = value.strip()
    return values


def _literal(text: str) -> str | None:
    """La valeur d'un littéral chaîne Apex (`'…'`), sinon None."""
    match = re.fullmatch(r"'((?:[^'\\]|\\.)*)'", text.strip(), re.DOTALL)
    return re.sub(r"\\(.)", r"\1", match.group(1)) if match else None


def _type_name(src: bytes, node: Node | None) -> str:
    """Le nom d'un type tel qu'écrit, sans espace. `Schema.Account` désigne
    l'objet `Account` ; `System.String` le type `String`."""
    name = re.sub(r"\s+", "", _text(src, node))
    head, _, rest = name.partition(".")
    if rest and "." not in rest:
        folded = head.casefold()
        known = rest.casefold() in _PRIMITIVES or rest.casefold() in _LIST_TYPES | _DICT_TYPES
        if folded == "schema" or (folded == "system" and known):
            return rest
    return name


def _type_text(src: bytes, node: Node | None) -> str:
    """Le type tel qu'écrit dans le code, espaces normalisés (`Map<Id, Account>`)."""
    return re.sub(r"\s+", "", _text(src, node)).replace(",", ", ")


def _type_ref(src: bytes, node: Node | None) -> _TypeRef:
    if node is None or node.type == "void_type":
        return _TypeRef("empty")
    if node.type == "array_type":
        ref = _type_ref(src, node.child_by_field_name("element"))
        depth = _text(src, node.child_by_field_name("dimensions")).count("[") or 1
        for _ in range(depth):
            ref = _TypeRef("array", inner=ref)
        return ref
    if node.type == "generic_type":
        base_node = next((c for c in node.named_children if c.type != "type_arguments"), None)
        base = _type_name(src, base_node)
        arglist = next((c for c in node.named_children if c.type == "type_arguments"), None)
        args = [c for c in (arglist.named_children if arglist else []) if "comment" not in c.type]
        if base.casefold() in _LIST_TYPES and args:
            return _TypeRef("array", inner=_type_ref(src, args[0]))
        if base.casefold() in _DICT_TYPES and len(args) >= 2:
            return _TypeRef("dict", value=_type_ref(src, args[1]))
        return _TypeRef("named", name=base)
    return _TypeRef("named", name=_type_name(src, node))


def _base_name(src: bytes, node: Node) -> str:
    if node.type == "generic_type":
        inner = next((c for c in node.named_children if c.type != "type_arguments"), None)
        return _type_name(src, inner)
    return _type_name(src, node)


def _bases(src: bytes, node: Node) -> list[str]:
    """La classe étendue puis les interfaces, dans l'ordre du code."""
    found: list[str] = []
    for container in node.named_children:
        if container.type not in ("superclass", "interfaces", "extends_interfaces"):
            continue
        stack = list(reversed(container.named_children))
        while stack:
            item = stack.pop()
            if item.type == "type_list":
                stack.extend(reversed(item.named_children))
            elif "comment" not in item.type:
                name = _base_name(src, item)
                if name and name not in found:
                    found.append(name)
    return found


# --- Erreurs de syntaxe ------------------------------------------------------------------


def _syntax_error(root: Node) -> str | None:
    """La première erreur de syntaxe de la partie lue (les déclarations), ou None.
    Le corps des méthodes, les accesseurs, la valeur initiale d'un champ et les
    réglages d'une annotation ne sont pas lus : une erreur qui y reste enfermée
    n'empêche pas d'écrire le type."""
    if not root.has_error:
        return None
    first: Node | None = None
    stack = [root]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            if first is None or node.start_byte < first.start_byte:
                first = node
            continue
        if not node.has_error or node.type in _OPAQUE:
            continue
        skipped = node.child_by_field_name("value") if node.type == "variable_declarator" else None
        stack.extend(child for child in node.children if child != skipped)
    if first is None:
        return None
    line = first.start_point[0] + 1
    if first.is_missing:
        return f"ligne {line} : « {first.type} » attendu"
    return f"ligne {line} : syntaxe non reconnue"


# --- Extraction des types ----------------------------------------------------------------


def _extract_file(src: bytes, root: Node) -> list[_Type]:
    out: list[_Type] = []
    for child in root.named_children:
        if child.type in _KINDS:
            _collect(src, child, outer=None, out=out)
    return out


def _collect(src: bytes, node: Node, *, outer: _Type | None, out: list[_Type]) -> None:
    info = _build_type(src, node, outer=outer)
    out.append(info)
    body = node.child_by_field_name("body")
    for child in body.named_children if body is not None else []:
        if child.type in _KINDS:
            _collect(src, child, outer=info, out=out)


def _build_type(src: bytes, node: Node, *, outer: _Type | None) -> _Type:
    name = _text(src, node.child_by_field_name("name")) or "?"
    visibility, source = _visibility(_tokens(node))
    annotations = _annotations(src, node)
    info = _Type(
        qualified=f"{outer.qualified}.{name}" if outer is not None else name,
        name=name,
        kind=_KINDS[node.type],
        visibility=visibility,
        visibility_source=source,
        doc=_doc_comment(src, node),
        bases=_bases(src, node),
        annotations=annotations,
        outer=outer.qualified if outer is not None else "",
        # Une classe interne d'une classe de test est du code de test elle aussi.
        test=any(a["nom"] == "IsTest" for a in annotations) or (outer is not None and outer.test),
    )
    body = node.child_by_field_name("body")
    if body is None:
        return info
    if info.kind == "enum":
        # Apex n'admet pas de valeur de membre : nom et ApexDoc seulement.
        info.enum_members = [
            enum_member(_text(src, m.child_by_field_name("name")), None, _doc_comment(src, m))
            for m in body.named_children
            if m.type == "enum_constant"
        ]
        return info
    info.members = _members(src, body)
    info.methods = _methods(src, body, info)
    _entry_points(info)
    return info


def _members(src: bytes, body: Node) -> list[_Member]:
    """Les champs et propriétés `public` ou `global` d'un type, hors `static`."""
    members: list[_Member] = []
    for decl in body.named_children:
        if decl.type != "field_declaration":
            continue
        tokens = _tokens(decl)
        visibility, source = _visibility(tokens)
        if visibility != "public" or "static" in tokens:
            continue
        annotations = _annotations(src, decl)
        required = any(
            a["nom"] == "InvocableVariable"
            and _annotation_values(a).get("required", "").casefold() == "true"
            for a in annotations
        )
        type_ref = _type_ref(src, decl.child_by_field_name("type"))
        doc = _doc_comment(src, decl)
        for declarator in decl.named_children:
            if declarator.type != "variable_declarator":
                continue
            name = _text(src, declarator.child_by_field_name("name"))
            if name:
                members.append(_Member(name, type_ref, doc, annotations, source, required))
    return members


def _methods(src: bytes, body: Node, info: _Type) -> list[_Method]:
    """Les méthodes `global`, `public` et `protected` d'un type (une méthode
    `private` n'est pas écrite). Une méthode d'interface a la visibilité de son
    interface."""
    methods: list[_Method] = []
    for decl in body.named_children:
        if decl.type != "method_declaration":
            continue
        name_node = decl.child_by_field_name("name")
        name = _text(src, name_node)
        if not name:
            continue
        tokens = _tokens(decl)
        if info.kind == "interface":
            visibility, source = info.visibility, info.visibility_source
        else:
            visibility, source = _visibility(tokens)
        if visibility == "private":
            continue
        params: list[_Param] = []
        plist = decl.child_by_field_name("parameters")
        for param in plist.named_children if plist is not None else []:
            if param.type != "formal_parameter":
                continue
            ptype = param.child_by_field_name("type")
            params.append(
                _Param(
                    _text(src, param.child_by_field_name("name")),
                    _type_ref(src, ptype),
                    _type_text(src, ptype),
                )
            )
        returns = decl.child_by_field_name("type")
        annotations = _annotations(src, decl)
        no_result = returns is None or returns.type == "void_type"
        methods.append(
            _Method(
                name=name,
                visibility=visibility,
                visibility_source=source,
                static="static" in tokens,
                is_async=any(a["nom"] == "Future" for a in annotations),
                params=params,
                result=None if no_result else _type_ref(src, returns),
                returns_text="" if no_result else _type_text(src, returns),
                doc=_doc_comment(src, decl),
                annotations=annotations,
                line=(name_node or decl).start_point[0] + 1,
            )
        )
    return methods


def _entry_points(info: _Type) -> None:
    """Classe `@RestResource` : chacune de ses méthodes `@HttpGet`… est un point
    d'entrée HTTP, sur la route de la classe. Classe de traitement différé
    (`Schedulable`, `Queueable`, `Database.Batchable`) : point d'entrée « tâche »."""
    if any(base.casefold() in _TASK_BASES for base in info.bases):
        info.entry = {"kind": "task"}
    resource = next((a for a in info.annotations if a["nom"] == "RestResource"), None)
    if resource is None:
        return
    # `route: None` : `urlMapping` absent ou qui n'est pas un littéral.
    mapping = _literal(_annotation_values(resource).get("urlmapping", ""))
    route = None if mapping is None else f"{REST_ROOT}/{mapping.lstrip('/')}"
    for method in info.methods:
        names = [a["nom"] for a in method.annotations]
        verb = next((_HTTP_ANNOTATIONS[n] for n in names if n in _HTTP_ANNOTATIONS), None)
        if verb is not None:
            method.entry = {"kind": "http", "verb": verb, "route": route}


# --- Construction du schéma et des fonctions ---------------------------------------------


def _scope(types: list[_Type]) -> dict[str, str]:
    """Les types d'un fichier, par nom sans la casse : son type de premier niveau,
    ses types internes par leur nom simple et par leur nom qualifié."""
    known: dict[str, str] = {}
    for info in types:
        known[info.qualified.casefold()] = info.qualified
    for info in types:
        if info.outer:
            known.setdefault(info.name.casefold(), info.qualified)
    return known


def _ref_schema(ref: _TypeRef, known: dict[str, str]) -> dict[str, Any]:
    if ref.kind == "empty":
        return {}
    if ref.kind == "array":
        return {"type": "array", "items": _ref_schema(ref.inner or _TypeRef("empty"), known)}
    if ref.kind == "dict":
        value = _ref_schema(ref.value or _TypeRef("empty"), known)
        return {"type": "object", "additionalProperties": value}
    folded = ref.name.casefold()
    if folded in _PRIMITIVES:
        return dict(_PRIMITIVES[folded])
    if folded in known:
        return {"$ref": schema_file(_slug(known[folded]))}
    return {"x-unresolved-type": ref.name}


def _member_schema(member: _Member, known: dict[str, str]) -> dict[str, Any]:
    schema = _ref_schema(member.type_ref, known)
    schema["x-visibility"] = "public"
    if member.visibility_source:
        schema["x-visibility-source"] = member.visibility_source
    if member.doc:
        schema["description"] = member.doc
    if member.annotations:
        schema["x-annotations"] = member.annotations
    return schema


def _build_schema(info: _Type, known: dict[str, str]) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "$id": schema_file(_slug(info.qualified)),
        "title": info.name,
        "x-language": LANGUAGE,
        "x-kind": info.kind,
        "x-visibility": info.visibility,
    }
    # Apex n'a pas d'espace de noms dans le code : une classe interne porte le nom
    # de la classe qui l'englobe (`Externe.Interne` se retrouve ainsi).
    if info.outer:
        schema["x-namespace"] = info.outer
    if info.visibility_source:
        schema["x-visibility-source"] = info.visibility_source
    if info.doc:
        schema["description"] = info.doc
    if info.annotations:
        schema["x-annotations"] = info.annotations
    if info.test:
        schema[TEST_KEY] = True
    if info.kind == "enum":
        schema["enum"] = [m["name"] for m in info.enum_members]
        if info.enum_members:
            schema[ENUM_MEMBERS_KEY] = info.enum_members
        return schema

    schema["type"] = "object"
    properties: dict[str, Any] = {}
    required: list[str] = []
    for member in info.members:
        if member.name in properties:
            continue
        properties[member.name] = _member_schema(member, known)
        if member.required:
            required.append(member.name)
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = sorted(required)
    if info.bases:
        schema["allOf"] = [
            {"$ref": schema_file(_slug(known[base.casefold()]))}
            if base.casefold() in known
            else {"x-unresolved-type": base}
            for base in info.bases
        ]
    return schema


def _function_entry(method: _Method, known: dict[str, str]) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": method.name, "visibility": method.visibility}
    if method.visibility_source:
        entry["visibilitySource"] = method.visibility_source
    if method.static:
        entry["static"] = True
    if method.is_async:
        entry["async"] = True
    if method.params:
        entry["parameters"] = [
            {"name": p.name, "type": p.type_text, "schema": _ref_schema(p.type_ref, known)}
            for p in method.params
        ]
    if method.result is not None:
        entry["returns"] = {
            "type": method.returns_text,
            "schema": _ref_schema(method.result, known),
        }
    if method.doc:
        entry["description"] = method.doc
    if method.annotations:
        entry["annotations"] = [a["nom"] for a in method.annotations]
    if method.file:
        entry["source"] = {"file": method.file, "line": method.line}
    if method.entry:
        entry["entryPoint"] = dict(method.entry)
    return entry


def _functions_document(info: _Type, known: dict[str, str]) -> dict[str, Any] | None:
    """Le `<clé>.extend.yaml` d'un type : ses méthodes et son point d'entrée ; None
    s'il n'a ni l'un ni l'autre (pas de fichier)."""
    if not info.methods and not info.entry:
        return None
    doc: dict[str, Any] = {}
    if info.methods:
        doc["methods"] = [_function_entry(m, known) for m in info.methods]
    if info.entry:
        doc["entryPoint"] = dict(info.entry)
    return doc


class ApexParser:
    """Parseur Apex fondé sur tree-sitter."""

    id = APEX_PARSER_ID
    cible = CIBLE_RAW
    label = "Apex"
    # 1.1 : membres des enums (`x-enum-members`, ticket a972e813), relus une fois.
    version = f"1.1-ts{grammar_version('apex')}"

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        return schema_plugin_run(context, self)

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def claims(self, path: str, content: bytes) -> bool:
        """Un `.cls` est-il une classe Apex ? Oui dans un dossier `classes/` (la
        place que lui donne un projet Salesforce) ; ailleurs, seulement s'il porte
        une déclaration de type — pour ne pas prendre une classe LaTeX ou VB."""
        return "/classes/" in f"/{path.lower()}" or _DECLARATION.search(content) is not None

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        objects: list[ParsedObject] = []
        owners: dict[str, str] = {}
        for path, raw in sorted(files.items()):
            prefix = "" if len(files) == 1 else f"{path} : "
            root = ts_parse("apex", raw).root_node
            problem = _syntax_error(root)
            if problem is not None:
                raise ParserError("syntax", prefix + problem)
            try:
                produced = _file_objects(path, raw, root)
            except RecursionError:
                # Des types emboîtés sur des centaines de niveaux : ce n'est pas un
                # fichier qu'une org accepterait, et il ne doit pas arrêter la collecte.
                raise ParserError("syntax", f"{prefix}types emboîtés trop profondément") from None
            for obj in produced:
                other = owners.setdefault(obj.key, path)
                if other != path:
                    # Apex n'a pas de classe partielle : deux fichiers pour un même
                    # type, c'est un doublon (deux dossiers de paquets).
                    raise ParserError(DUPLICATE, f"{other} et {path}")
                objects.append(obj)
        return sorted(objects, key=lambda obj: obj.key)


def _file_objects(path: str, raw: bytes, root: Node) -> list[ParsedObject]:
    """Les objets d'un fichier : un par type, le premier gagnant si le fichier
    déclare deux fois le même nom."""
    types = _extract_file(raw, root)
    known = _scope(types)
    objects: dict[str, ParsedObject] = {}
    for info in types:
        key = _slug(info.qualified)
        if key in objects:
            continue
        for method in info.methods:
            method.file = path
        functions = _functions_document(info, known)
        objects[key] = ParsedObject(
            key=key,
            sources=[path],
            schema=dump_schema(_build_schema(info, known)),
            extend=dump_functions(functions) if functions else None,
        )
    return list(objects.values())
