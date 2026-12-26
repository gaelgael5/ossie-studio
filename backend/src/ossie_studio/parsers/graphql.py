"""Parseur `graphql` : les contrats GraphQL d'une source Git (ticket e98c93a1, epic
« Contrats — espace Contrats et formats GraphQL / WSDL »). Aligné sur le parseur
`openapi` (Gael : « on aligne ») :

- **reconnu par son contenu** : un fichier SDL (`.graphql`, `.graphqls`), ou un JSON
  dont la racine (ou `data`) porte `__schema` (résultat d'introspection) ; les autres
  JSON sont ignorés en silence ;
- **un schéma raw par** `type`, `input`, `enum`, `interface` et `union`, converti en
  JSON Schema 2020-12 : scalaires vers leurs équivalents, non-null → propriété requise,
  liste → `array`, type nommé → `$ref` vers son schéma ;
- **opérations** : les champs de `Query`, `Mutation` et `Subscription` (ou des types
  racines que déclare le `schema`) sont notés en `x-used-by` sur les types qu'ils
  reçoivent ou renvoient ; ils ne donnent pas de schéma ;
- **identité par le chemin** du fichier dans le dépôt, extension comprise (le format
  n'a pas de version) ;
- un type référencé mais absent n'est pas suivi : le schéma garde un
  `x-unresolved-type`, et la collecte le signale dans son compte rendu.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import graphql
from graphql import GraphQLSyntaxError, parse
from graphql.language import ast

from ossie_studio.parsers.base import (
    CIBLE_RAW,
    ParsedObject,
    ParseNote,
    ParserError,
    PluginContext,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.contract_copies import (
    GRAPHQL_COPIES,
    ContractFacts,
    contract_copy_actions,
)
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.parsers.openapi import FoundContract, path_prefix

GRAPHQL_PARSER_ID = "graphql"
# 1.1 : introspection mal formée signalée (ticket 9c8a4ede) et `.graphql` sans type
# (requêtes clientes) non retenu comme contrat (ticket e7b390cc) : relu une fois.
GRAPHQL_PARSER_VERSION = "1.1"
_REPO_GLOBS = ["**/*.graphql", "**/*.graphqls", "**/*.json"]
_SDL_SUFFIXES = (".graphql", ".graphqls")
_ROOTS = ("query", "mutation", "subscription")
_DEFAULT_ROOT_NAMES = {"query": "Query", "mutation": "Mutation", "subscription": "Subscription"}
# Scalaires de GraphQL, et quelques scalaires personnalisés courants, en JSON Schema.
_SCALARS: dict[str, dict[str, Any]] = {
    "Int": {"type": "integer"},
    "Float": {"type": "number"},
    "String": {"type": "string"},
    "Boolean": {"type": "boolean"},
    "ID": {"type": "string", "x-graphql-scalar": "ID"},
    "DateTime": {"type": "string", "format": "date-time"},
    "Date": {"type": "string", "format": "date"},
    "Time": {"type": "string", "format": "time"},
    "UUID": {"type": "string", "format": "uuid"},
    "URL": {"type": "string", "format": "uri"},
    "Email": {"type": "string", "format": "email"},
    "Long": {"type": "integer"},
    "BigInt": {"type": "integer"},
    "Decimal": {"type": "number"},
    "JSON": {},
}
SCHEMA_KINDS = ("object", "input", "enum", "interface", "union")

CONTRACT_GRAPHQL = "graphql"


# --- Modèle commun au SDL et à l'introspection ------------------------------------------


@dataclass(frozen=True)
class TypeRef:
    """Un type de champ : nommé, liste ou non-null (imbriqués)."""

    kind: str  # named | list | non_null
    name: str = ""
    of: TypeRef | None = None

    def named(self) -> str:
        return self.name if self.kind == "named" else (self.of.named() if self.of else "")


@dataclass
class FieldDef:
    name: str
    type: TypeRef
    description: str = ""
    args: list[FieldDef] = field(default_factory=list)


@dataclass
class TypeDef:
    name: str
    kind: str  # object | input | enum | interface | union | scalar
    description: str = ""
    fields: list[FieldDef] = field(default_factory=list)
    values: list[str] = field(default_factory=list)  # enum
    members: list[str] = field(default_factory=list)  # union
    interfaces: list[str] = field(default_factory=list)


@dataclass
class GraphQLSchema:
    types: dict[str, TypeDef] = field(default_factory=dict)
    roots: dict[str, str] = field(default_factory=dict)  # query | mutation | subscription

    def root_names(self) -> set[str]:
        return set(self.roots.values())


def _declares_schema(raw: bytes) -> bool:
    """Un `.graphql` est un contrat s'il porte au moins une définition ou extension du
    système de types (type, `schema`, directive…) — ticket e7b390cc. L'extension sert
    aussi aux requêtes d'un client, qui ne sont pas des contrats ; le nom du fichier
    ou du dossier n'est pas une convention fiable, d'où le contenu.

    Vide ou fait de commentaires : rien à lire, ignoré sans erreur. Illisible : retenu,
    pour être signalé à la collecte plutôt que de disparaître."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return True
    if all(not line.strip() or line.lstrip().startswith("#") for line in text.splitlines()):
        return False
    try:
        document = parse(text, no_location=True)
    except (GraphQLSyntaxError, RecursionError):
        return True
    systems = (ast.TypeSystemDefinitionNode, ast.TypeSystemExtensionNode)
    return any(isinstance(node, systems) for node in document.definitions)


def sniff_contract(path: str, raw: bytes) -> str | None:
    """`graphql` si le fichier est un contrat GraphQL, None sinon (ignoré). Un SDL se
    reconnaît à son extension ; un JSON, à `__schema` à sa racine (ou sous `data`).
    Un JSON illisible qui porte `__schema` est retenu, pour être signalé."""
    lower = path.lower()
    if lower.endswith(_SDL_SUFFIXES):
        return CONTRACT_GRAPHQL if _declares_schema(raw) else None
    if not lower.endswith(".json"):
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if '"__schema"' not in text:
        return None
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):  # RecursionError : très imbriqué (ticket D13)
        return CONTRACT_GRAPHQL  # mal formé : signalé à la collecte
    return CONTRACT_GRAPHQL if _introspection(doc) is not None else None


def _introspection(doc: Any) -> dict[str, Any] | None:
    if not isinstance(doc, dict):
        return None
    if isinstance(doc.get("__schema"), dict):
        return doc["__schema"]  # type: ignore[no-any-return]
    data = doc.get("data")
    if isinstance(data, dict) and isinstance(data.get("__schema"), dict):
        return data["__schema"]  # type: ignore[no-any-return]
    return None


def _description(node: Any) -> str:
    value = getattr(node, "description", None)
    return str(value.value) if value is not None else ""


def _sdl_ref(node: ast.TypeNode) -> TypeRef:
    if isinstance(node, ast.NonNullTypeNode):
        return TypeRef("non_null", of=_sdl_ref(node.type))
    if isinstance(node, ast.ListTypeNode):
        return TypeRef("list", of=_sdl_ref(node.type))
    assert isinstance(node, ast.NamedTypeNode)
    return TypeRef("named", node.name.value)


def _sdl_fields(nodes: Any) -> list[FieldDef]:
    out: list[FieldDef] = []
    for node in nodes or ():
        args = [
            FieldDef(a.name.value, _sdl_ref(a.type), _description(a))
            for a in getattr(node, "arguments", None) or ()
        ]
        out.append(FieldDef(node.name.value, _sdl_ref(node.type), _description(node), args))
    return out


_SDL_KINDS: dict[type, str] = {
    ast.ObjectTypeDefinitionNode: "object",
    ast.ObjectTypeExtensionNode: "object",
    ast.InputObjectTypeDefinitionNode: "input",
    ast.InputObjectTypeExtensionNode: "input",
    ast.EnumTypeDefinitionNode: "enum",
    ast.EnumTypeExtensionNode: "enum",
    ast.InterfaceTypeDefinitionNode: "interface",
    ast.InterfaceTypeExtensionNode: "interface",
    ast.UnionTypeDefinitionNode: "union",
    ast.UnionTypeExtensionNode: "union",
    ast.ScalarTypeDefinitionNode: "scalar",
    ast.ScalarTypeExtensionNode: "scalar",
}


TOO_DEEP = "imbrication trop profonde"
# Depuis graphql-core 3.2.12 (ticket 3fa6c8bf), l'analyseur ne lève plus RecursionError
# sur un texte très imbriqué : il rend une erreur de syntaxe qui le dit, en anglais. Même
# refus qu'avant, dans les mêmes mots.
_NESTED_TOO_DEEPLY = "nested too deeply"


def _syntax_detail(exc: GraphQLSyntaxError) -> str:
    return TOO_DEEP if _NESTED_TOO_DEEPLY in exc.message else exc.message


def read_sdl(text: str) -> GraphQLSchema:
    """Lit un SDL (sans le valider : un type absent est signalé, pas refusé). Lève
    ParserError « syntax » pour un SDL mal formé."""
    try:
        document = parse(text, no_location=True)
    except GraphQLSyntaxError as exc:
        raise ParserError("syntax", _syntax_detail(exc)) from None
    except RecursionError:
        # graphql-core lit le SDL récursivement : un fichier très imbriqué épuise la pile.
        # Refus de syntaxe qui le dit, comme `yaml_too_deep`, plutôt que `parser_crashed`
        # qui accuse le parseur (ticket aeaf6ab4).
        raise ParserError("syntax", TOO_DEEP) from None
    schema = GraphQLSchema()
    for node in document.definitions:
        if isinstance(node, ast.SchemaDefinitionNode | ast.SchemaExtensionNode):
            for op in node.operation_types or ():
                schema.roots[op.operation.value] = op.type.name.value
            continue
        kind = _SDL_KINDS.get(type(node))
        if kind is None:
            continue  # directives, opérations exécutables : rien à tirer
        typed: Any = node  # une définition ou extension de type (voir _SDL_KINDS)
        name = typed.name.value
        found = schema.types.setdefault(name, TypeDef(name, kind, _description(typed)))
        if kind in ("object", "input", "interface"):
            found.fields.extend(_sdl_fields(typed.fields))
            found.interfaces.extend(i.name.value for i in getattr(typed, "interfaces", None) or ())
        elif kind == "enum":
            found.values.extend(v.name.value for v in typed.values or ())
        elif kind == "union":
            found.members.extend(t.name.value for t in typed.types or ())
    for root, default in _DEFAULT_ROOT_NAMES.items():
        if root not in schema.roots and default in schema.types:
            schema.roots[root] = default
    return schema


def _intro_ref(node: Any, where: str) -> TypeRef:
    # Type absent, ou NON_NULL / LIST sans `ofType` : refusé comme mal formé (ticket
    # 9c8a4ede) plutôt que lu comme un type sans nom, qui donnait une note
    # `unresolved_type` au nom vide.
    if not isinstance(node, dict):
        raise ParserError("syntax", f"{where} : type absent ou mal formé")
    kind = node.get("kind")
    if kind == "NON_NULL":
        return TypeRef("non_null", of=_intro_ref(node.get("ofType"), where))
    if kind == "LIST":
        return TypeRef("list", of=_intro_ref(node.get("ofType"), where))
    return TypeRef("named", str(node.get("name") or ""))


def _intro_objects(value: Any, where: str) -> list[dict[str, Any]]:
    """Une liste d'objets de l'introspection (`fields`, `args`, `enumValues`…), ou
    ParserError « syntax » qui dit laquelle (ticket 9c8a4ede) : un élément texte ou nul
    levait AttributeError, et toute la collecte de la source échouait. Contrôle au cas
    par cas, pas de `except Exception` : un vrai défaut du parseur doit rester visible."""
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(v, dict) for v in value):
        return value
    raise ParserError("syntax", f"{where} : liste d'objets attendue")


_INTRO_KINDS = {
    "OBJECT": "object",
    "INPUT_OBJECT": "input",
    "ENUM": "enum",
    "INTERFACE": "interface",
    "UNION": "union",
    "SCALAR": "scalar",
}


def read_introspection(text: str) -> GraphQLSchema:
    """Lit un résultat d'introspection. Lève ParserError « syntax » s'il est illisible."""
    try:
        intro = _introspection(json.loads(text))
    except ValueError as exc:
        raise ParserError("syntax", str(exc)) from None
    except RecursionError:
        raise ParserError("syntax", TOO_DEEP) from None  # même refus que `read_sdl`
    if intro is None:
        raise ParserError("syntax", "__schema absent")
    schema = GraphQLSchema()
    for op in _ROOTS:
        root = intro.get(f"{op}Type")
        if isinstance(root, dict) and root.get("name"):
            schema.roots[op] = str(root["name"])
    types = intro.get("types")
    if types is not None and not isinstance(types, list):
        raise ParserError("syntax", "__schema.types : liste attendue")
    for item in types or ():
        if not isinstance(item, dict):
            continue
        name, kind = str(item.get("name") or ""), _INTRO_KINDS.get(str(item.get("kind")))
        if not name or kind is None or name.startswith("__"):
            continue
        found = TypeDef(name, kind, str(item.get("description") or ""))
        list_name = "inputFields" if kind == "input" else "fields"
        for f in _intro_objects(item.get(list_name), f"type {name}, {list_name}"):
            field_name = str(f.get("name"))
            where = f"type {name}, champ {field_name}"
            args = [
                FieldDef(
                    str(a.get("name")),
                    _intro_ref(a.get("type"), f"{where}, args"),
                    str(a.get("description") or ""),
                )
                for a in _intro_objects(f.get("args"), f"{where}, args")
            ]
            found.fields.append(
                FieldDef(field_name, _intro_ref(f.get("type"), where),
                         str(f.get("description") or ""), args)
            )  # fmt: skip
        found.values = [
            str(v.get("name"))
            for v in _intro_objects(item.get("enumValues"), f"type {name}, enumValues")
        ]
        members = _intro_objects(item.get("possibleTypes"), f"type {name}, possibleTypes")
        found.members = [str(t.get("name")) for t in members] if kind == "union" else []
        found.interfaces = [
            str(t.get("name"))
            for t in _intro_objects(item.get("interfaces"), f"type {name}, interfaces")
        ]
        schema.types[name] = found
    return schema


def read_contract(path: str, raw: bytes) -> GraphQLSchema:
    """Le modèle d'un contrat GraphQL (SDL ou introspection)."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParserError("syntax", str(exc)) from None
    return read_introspection(text) if path.lower().endswith(".json") else read_sdl(text)


def executable_schema(path: str, raw: bytes) -> graphql.GraphQLSchema:
    """Le schéma de `graphql-core` d'un contrat GraphQL (SDL ou introspection), pour
    valider une requête (import « GraphQL », ticket 28032759). Plus exigeant que
    `read_contract` : un type cité mais absent empêche de le construire. Lève
    ParserError « syntax » (illisible) ou « schema » (incomplet, le détail dit pourquoi)."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParserError("syntax", str(exc)) from None
    try:
        if path.lower().endswith(".json"):
            intro = _introspection(json.loads(text))
            if intro is None:
                raise ParserError("syntax", "__schema absent")
            result: Any = {"__schema": intro}  # forme vérifiée par graphql-core
            return graphql.build_client_schema(result)
        return graphql.build_ast_schema(parse(text))
    except GraphQLSyntaxError as exc:
        raise ParserError("syntax", _syntax_detail(exc)) from None
    except RecursionError:
        raise ParserError("syntax", TOO_DEEP) from None  # même refus que `read_sdl`
    except ValueError as exc:
        raise ParserError("syntax", str(exc)) from None
    except (graphql.GraphQLError, TypeError, KeyError, AttributeError) as exc:
        raise ParserError("schema", str(exc)) from None


# --- Conversion vers JSON Schema ---------------------------------------------------------


def inspect_contract(path: str, raw: bytes) -> FoundContract | None:
    """Décrit un fichier du dépôt s'il est un contrat GraphQL, sans rien écrire."""
    if sniff_contract(path, raw) is None:
        return None
    try:
        read_contract(path, raw)
    except ParserError as exc:
        return FoundContract(path, "invalid", error=exc.detail or exc.code, format="graphql")
    return FoundContract(path, "supported", format="graphql")


def _kept(schema: GraphQLSchema, typedef: TypeDef) -> bool:
    return typedef.kind in SCHEMA_KINDS and typedef.name not in schema.root_names()


def _operations(schema: GraphQLSchema) -> list[tuple[str, set[str]]]:
    """Chaque opération (`Query.commande`) et les types qu'elle reçoit ou renvoie."""
    out: list[tuple[str, set[str]]] = []
    for op in _ROOTS:
        root = schema.types.get(schema.roots.get(op, ""))
        for f in root.fields if root else ():
            names = {f.type.named(), *(a.type.named() for a in f.args)}
            out.append((f"{root.name}.{f.name}" if root else f.name, {n for n in names if n}))
    return out


def _dest(prefix: str, name: str) -> str:
    return schema_file(f"{prefix}-{_key(name)}")


def _key(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name).strip("-").lower() or "type"


class _Converter:
    def __init__(self, schema: GraphQLSchema, prefix: str, path: str) -> None:
        self.schema, self.prefix, self.path = schema, prefix, path
        self.unresolved: set[str] = set()

    def ref(self, ref: TypeRef) -> dict[str, Any]:
        if ref.kind == "non_null" and ref.of is not None:
            return self.ref(ref.of)
        if ref.kind == "list" and ref.of is not None:
            return {"type": "array", "items": self.ref(ref.of)}
        found = self.schema.types.get(ref.name)
        if found is not None and found.kind in SCHEMA_KINDS:
            return {"$ref": _dest(self.prefix, ref.name)}
        if ref.name in _SCALARS:
            return dict(_SCALARS[ref.name])
        if found is not None and found.kind == "scalar":
            return {"x-graphql-scalar": ref.name}
        self.unresolved.add(ref.name)
        return {"x-unresolved-type": ref.name}

    def body(self, typedef: TypeDef) -> dict[str, Any]:
        out: dict[str, Any] = {"title": typedef.name}
        if typedef.description:
            out["description"] = typedef.description
        if typedef.kind == "enum":
            out.update(type="string", enum=list(typedef.values))
        elif typedef.kind == "union":
            out["anyOf"] = [self.ref(TypeRef("named", m)) for m in typedef.members]
        else:
            properties: dict[str, Any] = {}
            required: list[str] = []
            for f in typedef.fields:
                prop = self.ref(f.type)
                if f.description:
                    prop = {**prop, "description": f.description}
                properties[f.name] = prop
                if f.type.kind == "non_null":
                    required.append(f.name)
            out["type"] = "object"
            out["properties"] = properties
            if required:
                out["required"] = required
            if typedef.interfaces:
                out["x-graphql-implements"] = list(typedef.interfaces)
        out["x-graphql-kind"] = typedef.kind
        return out


def contract_schemas(path: str, raw: bytes) -> tuple[list[ParsedObject], list[ParseNote]]:
    """Les schémas tirés d'un contrat GraphQL, et les notes du compte rendu (types
    référencés mais absents, non suivis)."""
    schema = read_contract(path, raw)
    prefix = path_prefix(path)
    used_by: dict[str, list[str]] = {}
    for label, names in _operations(schema):
        for name in names:
            used_by.setdefault(name, []).append(label)
    converter = _Converter(schema, prefix, path)
    objects: list[ParsedObject] = []
    for name in sorted(schema.types):
        typedef = schema.types[name]
        if not _kept(schema, typedef):
            continue
        body = converter.body(typedef)
        body["$id"] = _dest(prefix, name)
        body["x-source"] = {"file": path, "pointer": f"#/types/{name}"}
        if name in used_by:
            body["x-used-by"] = sorted(used_by[name])
        objects.append(
            ParsedObject(key=f"{prefix}-{_key(name)}", sources=[path], schema=dump_schema(body))
        )
    # Une opération qui cite un type absent : signalée aussi.
    for _label, names in _operations(schema):
        for name in names:
            if name not in schema.types and name not in _SCALARS:
                converter.unresolved.add(name)
    notes = [ParseNote(path, "unresolved_type", name) for name in sorted(converter.unresolved)]
    return objects, notes


class GraphQLParser:
    """Parseur `graphql` d'une source Git : contrats reconnus par leur contenu,
    identifiés par leur chemin, un schéma par type."""

    id = GRAPHQL_PARSER_ID
    version = GRAPHQL_PARSER_VERSION
    label = "Contrats GraphQL"
    cible = CIBLE_RAW

    def globs(self) -> list[str]:
        return list(_REPO_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        result = schema_plugin_run(context, self)
        # Ticket c6725ef9 : à côté du découpage, la copie intégrale de chaque contrat
        # valide (comme OpenAPI) ; l'espace Contrats y lit une version marquée depuis
        # raw. Hors du moteur incrémental : le nom d'une copie dépend de ses voisines.
        contracts: dict[str, tuple[bytes, ContractFacts]] = {}
        for path, raw in context.contents.items():
            if not (self.handles(path) and self.claims(path, raw)):
                continue
            try:
                found = read_contract(path, raw)
            except ParserError:
                continue  # mal formé ou non pris en charge : signalé, pas copié
            contracts[path] = (raw, ContractFacts(operations=len(_operations(found))))
        writes, deletes = contract_copy_actions(
            contracts,
            context.raw.read_index(GRAPHQL_COPIES.index),
            kind=GRAPHQL_COPIES,
        )
        result.writes.extend(writes)
        result.deletes.extend(deletes)
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(self.globs(), path.lower())

    def claims(self, path: str, content: bytes) -> bool:
        return sniff_contract(path, content) is not None

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        return self.parse_with_notes(files)[0]

    def parse_with_notes(
        self, files: dict[str, bytes]
    ) -> tuple[list[ParsedObject], list[ParseNote]]:
        objects: list[ParsedObject] = []
        notes: list[ParseNote] = []
        for path, raw in sorted(files.items()):
            found, found_notes = contract_schemas(path, raw)
            objects.extend(found)
            notes.extend(found_notes)
        return objects, notes
