"""Parseur `kotlin-java` : lit les fichiers `.java` et `.kt` et produit un schéma
par type. Un seul identifiant de parseur (les deux langages cohabitent souvent
dans un dépôt et partagent les mêmes annotations), deux grammaires derrière.

Analyse **syntaxique** (tree-sitter), jamais d'exécution du code lu. Un type venu
d'un autre fichier ou d'une bibliothèque devient `x-unresolved-type` ; la
résolution croisée viendra du service de recherche de schéma commun. Les
références au sein du même groupe de fichiers sont résolues en `$ref`.

Cartographie applicative (ticket e34e5c29) : les méthodes publiques, internes et
protégées de chaque type (jamais `private`) vont dans son `<clé>.extend.yaml`,
avec leurs points d'entrée Spring (`parsers.jvm_entrypoints`) ; le schéma du type
ne change pas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import structlog
from tree_sitter import Node

from ossie_studio.parsers.application import dump_functions
from ossie_studio.parsers.base import (
    CIBLE_RAW,
    OutputAction,
    ParsedObject,
    ParseNote,
    ParserError,
    PluginContext,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.parsers.enum_members import ENUM_MEMBERS_KEY, enum_member, literal_value
from ossie_studio.parsers.jvm_entrypoints import Annotation, entry_point
from ossie_studio.parsers.jvm_http import HttpContract, JvmMethod, JvmParam, JvmScope, http_contract
from ossie_studio.parsers.source_constants import (
    NO_CONSTANTS,
    Constants,
    ConstantsRun,
    constants_index,
)
from ossie_studio.parsers.treesitter import grammar_version, node_text
from ossie_studio.parsers.treesitter import parse as ts_parse
from ossie_studio.parsers.treesitter import parse_range as ts_parse_range

_GLOBS = ["**/*.java", "**/*.kt"]
log = structlog.get_logger(__name__)
# Cause de la note de collecte : une déclaration que la grammaire n'a pas rendue.
DECLARATION_UNREAD = "declaration_unread"
_SLUG = re.compile(r"[^a-zA-Z0-9]+")

# Correspondance commune des types Java/Kotlin vers JSON Schema (par nom simple).
_TYPES: dict[str, dict[str, Any]] = {
    "String": {"type": "string"},
    "CharSequence": {"type": "string"},
    "char": {"type": "string"},
    "Character": {"type": "string"},
    "Char": {"type": "string"},
    "int": {"type": "integer", "format": "int32"},
    "Integer": {"type": "integer", "format": "int32"},
    "Int": {"type": "integer", "format": "int32"},
    "short": {"type": "integer"},
    "Short": {"type": "integer"},
    "byte": {"type": "integer"},
    "Byte": {"type": "integer"},
    "long": {"type": "integer", "format": "int64"},
    "Long": {"type": "integer", "format": "int64"},
    "float": {"type": "number", "format": "float"},
    "Float": {"type": "number", "format": "float"},
    "double": {"type": "number", "format": "double"},
    "Double": {"type": "number", "format": "double"},
    "boolean": {"type": "boolean"},
    "Boolean": {"type": "boolean"},
    "BigDecimal": {"type": "number"},
    "BigInteger": {"type": "integer"},
    "UUID": {"type": "string", "format": "uuid"},
    "LocalDate": {"type": "string", "format": "date"},
    "LocalDateTime": {"type": "string", "format": "date-time"},
    "Instant": {"type": "string", "format": "date-time"},
    # `x-code-type` : seul indice d'un fuseau ou décalage (DateTimeTz, ticket 9bfa21d7).
    "OffsetDateTime": {"type": "string", "format": "date-time", "x-code-type": "OffsetDateTime"},
    "ZonedDateTime": {"type": "string", "format": "date-time", "x-code-type": "ZonedDateTime"},
    "LocalTime": {"type": "string", "format": "time"},
    "Object": {},
    "Any": {},
    # Fichier reçu d'un formulaire (Spring MVC, WebFlux).
    "MultipartFile": {"type": "string", "format": "binary"},
    "FilePart": {"type": "string", "format": "binary"},
    # Pagination de Spring Data, lue dans la requête : un objet en requête se lit, selon
    # OpenAPI (`style: form`, `explode: true`), comme `page=…&size=…&sort=…`.
    "Pageable": {
        "type": "object",
        "properties": {
            "page": {"type": "integer", "format": "int32", "minimum": 0},
            "size": {"type": "integer", "format": "int32", "minimum": 1},
            "sort": {"type": "array", "items": {"type": "string"}},
        },
    },
    "Unit": {"type": "null"},
    "void": {"type": "null"},
    "Void": {"type": "null"},
}
_LIST_TYPES = frozenset(
    {
        "List",
        "Set",
        "Collection",
        "Iterable",
        "MutableList",
        "MutableSet",
        "MutableCollection",
        "ArrayList",
        "HashSet",
        "LinkedList",
        "Array",
    }
)
_DICT_TYPES = frozenset({"Map", "MutableMap", "HashMap", "LinkedHashMap", "SortedMap", "TreeMap"})
# Annotations qui rendent un champ Java obligatoire.
_REQUIRED_ANNOTATIONS = frozenset({"NotNull", "NonNull", "Id"})
# Retour d'une méthode : enveloppes déballées (le vrai résultat est le type
# porté) et flux rendus en liste.
_WRAPPERS = frozenset(
    {
        "ResponseEntity",
        "HttpEntity",
        "Mono",
        "Optional",
        "CompletableFuture",
        "CompletionStage",
        "DeferredResult",
        "Callable",
        "Deferred",
    }
)
_STREAMS = frozenset({"Flux", "Flow", "Stream"})


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-").lower() or "objet"


def _module_of(path: str) -> str:
    """Repli quand le fichier n'a pas de `package` : le **répertoire** fait office
    d'espace de noms (en JVM, l'arborescence reflète le paquet)."""
    rel = path.replace("\\", "/").lstrip("./")
    parts = [p for p in rel.split("/") if p]
    return ".".join(parts[:-1])  # on laisse le nom de fichier de côté


def _int(text: str) -> int | None:
    digits = re.sub(r"[^0-9-]", "", text)
    try:
        return int(digits)
    except ValueError:
        return None


# --- Représentation intermédiaire --------------------------------------------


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
    required: bool
    visibility: str
    doc: str
    annotations: list[dict[str, Any]]
    constraints: dict[str, Any]


@dataclass
class _Param:
    name: str
    type_text: str
    type_ref: _TypeRef
    optional: bool = False  # valeur par défaut Kotlin
    annotations: tuple[Annotation, ...] = ()
    nullable: bool = False  # `Optional<T>` (Java), `T?` (Kotlin)


@dataclass
class _Method:
    name: str
    visibility: str
    params: list[_Param]
    returns_text: str
    result: _TypeRef | None
    static: bool
    is_async: bool
    doc: str
    annotations: list[str]
    line: int
    entry: dict[str, Any] | None = None
    file: str = ""
    # Annotations de la méthode et de sa classe, arguments tels qu'écrits : le point
    # d'entrée se lit à la construction, avec les constantes de la source.
    raw: list[Annotation] = field(default_factory=list)
    owner: list[Annotation] = field(default_factory=list)


@dataclass
class _Type:
    qualified: str
    name: str
    kind: str
    language: str
    visibility: str
    doc: str
    generics: list[str]
    bases: list[str]
    annotations: list[dict[str, Any]]
    members: list[_Member] = field(default_factory=list)
    enum_members: list[dict[str, Any]] = field(default_factory=list)
    namespace: str = ""
    methods: list[_Method] = field(default_factory=list)


def _text(src: bytes, node: Node | None) -> str:
    return node_text(src, node) if node is not None else ""


def _doc_comment(src: bytes, node: Node) -> str:
    prev = node.prev_sibling
    if prev is not None and prev.type in ("block_comment", "comment", "multiline_comment"):
        text = _text(src, prev)
        if text.startswith("/**"):
            body = text[3:-2] if text.endswith("*/") else text[3:]
            lines = []
            for raw in body.splitlines():
                line = raw.strip().lstrip("*").strip()
                if line.startswith("@"):
                    break
                if line:
                    lines.append(line)
            return re.sub(r"\s+", " ", " ".join(lines)).strip()
    return ""


# Arguments de constructeur d'une constante d'enum gardés comme valeur : des
# littéraux seulement (le ticket : « si simples »). Un appel, un lambda ou une
# référence à une autre constante ne disent pas une valeur, ils sont ignorés.
_SIMPLE_ARGS = frozenset(
    {
        # Java
        "decimal_integer_literal",
        "hex_integer_literal",
        "octal_integer_literal",
        "binary_integer_literal",
        "decimal_floating_point_literal",
        "string_literal",
        "character_literal",
        "true",
        "false",
        # Kotlin
        "number_literal",
        "integer_literal",
        "long_literal",
        "hex_literal",
        "bin_literal",
        "real_literal",
        "boolean_literal",
    }
)


def _constructor_value(src: bytes, args: Node | None) -> int | float | str | None:
    """Valeur d'une constante d'enum Java/Kotlin : son unique argument littéral
    tel qu'écrit, ou, s'il y en a plusieurs, leur texte (`"r", 1`) — l'enum n'a
    pas de valeur propre, ses arguments en tiennent lieu. None sans argument ou
    si l'un d'eux n'est pas un simple littéral."""
    if args is None:
        return None
    # Kotlin enveloppe chaque argument dans `value_argument`.
    items = [
        a.named_children[0] if a.type == "value_argument" and a.named_children else a
        for a in args.named_children
        if a.type not in ("comment", "line_comment", "block_comment")
    ]
    if not items or any(_unsigned(i).type not in _SIMPLE_ARGS for i in items):
        return None
    if len(items) == 1:
        return literal_value(_text(src, items[0]))
    return ", ".join(_text(src, i) for i in items)


def _unsigned(node: Node) -> Node:
    """`-1` : le littéral sous le signe."""
    if node.type in ("unary_expression", "prefix_expression") and node.named_children:
        return node.named_children[-1]
    return node


def _child_tokens(node: Node) -> set[str]:
    return {c.type for c in node.children}


# --- Annotations (Java et Kotlin) --------------------------------------------


def _java_annotations(
    src: bytes, modifiers: Node | None
) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
    annos: list[dict[str, Any]] = []
    required = False
    constraints: dict[str, Any] = {}
    if modifiers is None:
        return annos, required, constraints
    for child in modifiers.named_children:
        if child.type == "marker_annotation":
            name = _text(src, child.child_by_field_name("name")).rsplit(".", 1)[-1]
            annos.append({"nom": name, "arguments": []})
            if name in _REQUIRED_ANNOTATIONS:
                required = True
        elif child.type == "annotation":
            name = _text(src, child.child_by_field_name("name")).rsplit(".", 1)[-1]
            named, positional = _java_anno_args(src, child.child_by_field_name("arguments"))
            annos.append({"nom": name, "arguments": _args_text(named, positional)})
            if name in _REQUIRED_ANNOTATIONS:
                required = True
            _apply_constraints(name, named, positional, constraints)
            if name == "Column" and named.get("nullable") == "false":
                required = True
    return annos, required, constraints


def _java_anno_args(src: bytes, arglist: Node | None) -> tuple[dict[str, str], list[str]]:
    named: dict[str, str] = {}
    positional: list[str] = []
    if arglist is None:
        return named, positional
    for arg in arglist.named_children:
        if arg.type == "element_value_pair":
            key = _text(src, arg.child_by_field_name("key"))
            value = _clean(_text(src, arg.child_by_field_name("value")))
            named[key] = value
        else:
            positional.append(_clean(_text(src, arg)))
    return named, positional


def _kotlin_annotations(
    src: bytes, modifiers: Node | None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    annos: list[dict[str, Any]] = []
    constraints: dict[str, Any] = {}
    if modifiers is None:
        return annos, constraints
    for child in modifiers.named_children:
        if child.type != "annotation":
            continue
        inner = child.named_children[0] if child.named_children else None
        if inner is None:
            continue
        if inner.type == "constructor_invocation":
            name = _text(src, inner.child_by_field_name("name"))
            if not name:
                ut = next((c for c in inner.named_children if c.type == "user_type"), None)
                name = _text(src, ut)
            name = name.rsplit(".", 1)[-1]
            value_args = next(
                (c for c in inner.named_children if c.type == "value_arguments"), None
            )
            named, positional = _kotlin_anno_args(src, value_args)
            annos.append({"nom": name, "arguments": _args_text(named, positional)})
            _apply_constraints(name, named, positional, constraints)
        else:  # user_type : annotation marqueur (@Id, @NotNull…)
            name = _text(src, inner).rsplit(".", 1)[-1]
            annos.append({"nom": name, "arguments": []})
    return annos, constraints


def _kotlin_anno_args(src: bytes, value_args: Node | None) -> tuple[dict[str, str], list[str]]:
    named: dict[str, str] = {}
    positional: list[str] = []
    if value_args is None:
        return named, positional
    for arg in value_args.named_children:
        if arg.type != "value_argument":
            continue
        if "=" in _child_tokens(arg):
            kids = arg.named_children
            if len(kids) >= 2:
                named[_text(src, kids[0])] = _clean(_text(src, kids[1]))
        elif arg.named_children:
            positional.append(_clean(_text(src, arg.named_children[0])))
    return named, positional


def _clean(text: str) -> str:
    return text.strip().strip('"').strip("'")


def _args_text(named: dict[str, str], positional: list[str]) -> list[str]:
    return [*positional, *(f"{k}={v}" for k, v in named.items())]


def _java_raw_annotations(src: bytes, modifiers: Node | None) -> list[Annotation]:
    """Annotations Java avec leurs arguments tels qu'écrits (points d'entrée)."""
    out: list[Annotation] = []
    for child in modifiers.named_children if modifiers is not None else []:
        if child.type not in ("annotation", "marker_annotation"):
            continue
        name = _text(src, child.child_by_field_name("name")).rsplit(".", 1)[-1]
        named: dict[str, str] = {}
        positional: list[str] = []
        args = child.child_by_field_name("arguments")
        for arg in args.named_children if args is not None else []:
            if arg.type == "element_value_pair":
                key = _text(src, arg.child_by_field_name("key"))
                named[key] = _text(src, arg.child_by_field_name("value"))
            else:
                positional.append(_text(src, arg))
        out.append(Annotation(name, named, tuple(positional)))
    return out


def _kotlin_raw_annotations(src: bytes, modifiers: Node | None) -> list[Annotation]:
    """Annotations Kotlin avec leurs arguments tels qu'écrits (points d'entrée)."""
    out: list[Annotation] = []
    for child in modifiers.named_children if modifiers is not None else []:
        if child.type != "annotation" or not child.named_children:
            continue
        inner = child.named_children[0]
        named: dict[str, str] = {}
        positional: list[str] = []
        if inner.type == "constructor_invocation":
            user = next((c for c in inner.named_children if c.type == "user_type"), None)
            name = _text(src, user)
            value_args = next(
                (c for c in inner.named_children if c.type == "value_arguments"), None
            )
            for arg in value_args.named_children if value_args is not None else []:
                if arg.type != "value_argument" or not arg.named_children:
                    continue
                kids = arg.named_children
                if "=" in _child_tokens(arg) and len(kids) >= 2:
                    named[_text(src, kids[0])] = _text(src, kids[1])
                else:
                    positional.append(_text(src, kids[-1]))
        else:
            name = _text(src, inner)
        out.append(Annotation(name.rsplit(".", 1)[-1], named, tuple(positional)))
    return out


def _apply_constraints(
    name: str, named: dict[str, str], positional: list[str], constraints: dict[str, Any]
) -> None:
    if name == "Size":
        if "max" in named and (n := _int(named["max"])) is not None:
            constraints["maxLength"] = n
        if "min" in named and (n := _int(named["min"])) is not None:
            constraints["minLength"] = n
    elif name == "Pattern":
        if "regexp" in named:
            constraints["pattern"] = named["regexp"]


# --- Types Java --------------------------------------------------------------


def _java_type_ref(src: bytes, node: Node | None) -> tuple[_TypeRef, bool]:
    """(_TypeRef, est_primitive). Un primitif Java (int, double, boolean…) est un
    type valeur, donc obligatoire."""
    if node is None:
        return _TypeRef("empty"), False
    kind = node.type
    if kind in ("integral_type", "floating_point_type", "boolean_type"):
        return _TypeRef("named", name=_text(src, node)), True
    if kind == "array_type":
        element = node.child_by_field_name("element") or (
            node.named_children[0] if node.named_children else None
        )
        inner, _ = _java_type_ref(src, element)
        return _TypeRef("array", inner=inner), False
    if kind == "generic_type":
        base = next((c for c in node.named_children if c.type != "type_arguments"), None)
        name = _base_name(src, base) if base is not None else ""
        args_node = next((c for c in node.named_children if c.type == "type_arguments"), None)
        args = [c for c in (args_node.named_children if args_node else []) if c.type != ","]
        return _java_generic(src, name, args), False
    if kind in ("type_identifier", "scoped_type_identifier"):
        return _TypeRef("named", name=_text(src, node).rsplit(".", 1)[-1]), False
    return _TypeRef("named", name=_text(src, node)), False


def _java_generic(src: bytes, name: str, args: list[Node]) -> _TypeRef:
    if name in _LIST_TYPES and args:
        inner, _ = _java_type_ref(src, args[0])
        return _TypeRef("array", inner=inner)
    if name in _DICT_TYPES and len(args) >= 2:
        value, _ = _java_type_ref(src, args[1])
        return _TypeRef("dict", value=value)
    return _TypeRef("named", name=name)


# --- Types Kotlin ------------------------------------------------------------


def _kotlin_type_ref(src: bytes, node: Node | None) -> tuple[_TypeRef, bool]:
    """(_TypeRef, nullable)."""
    if node is None:
        return _TypeRef("empty"), False
    if node.type == "nullable_type":
        wrapped = next(
            (c for c in node.named_children if c.type in ("user_type", "function_type")), None
        )
        ref, _ = _kotlin_type_ref(src, wrapped)
        return ref, True
    if node.type == "user_type":
        ident = next((c for c in node.named_children if c.type == "type_identifier"), None)
        if ident is None:
            ident = next((c for c in node.named_children if c.type == "identifier"), None)
        name = _text(src, ident)
        args_node = next((c for c in node.named_children if c.type == "type_arguments"), None)
        projections = [
            p
            for p in (args_node.named_children if args_node else [])
            if p.type == "type_projection"
        ]
        args = [p.named_children[0] for p in projections if p.named_children]
        if name in _LIST_TYPES and args:
            item_ref, _ = _kotlin_type_ref(src, args[0])
            return _TypeRef("array", inner=item_ref), False
        if name in _DICT_TYPES and len(args) >= 2:
            value, _ = _kotlin_type_ref(src, args[1])
            return _TypeRef("dict", value=value), False
        return _TypeRef("named", name=name), False
    return _TypeRef("named", name=_text(src, node)), False


def _java_result_ref(src: bytes, node: Node | None) -> _TypeRef | None:
    """Le vrai résultat d'une méthode Java : `ResponseEntity<T>`, `Mono<T>`…
    déballés ; `Flux<T>` → liste ; `void` → None."""
    if node is None or node.type == "void_type":
        return None
    if node.type == "generic_type":
        base = next((c for c in node.named_children if c.type != "type_arguments"), None)
        name = _base_name(src, base) if base is not None else ""
        args_node = next((c for c in node.named_children if c.type == "type_arguments"), None)
        args = [c for c in (args_node.named_children if args_node else []) if c.type != ","]
        if name in _WRAPPERS and args:
            return _java_result_ref(src, args[0])
        if name in _STREAMS and args:
            return _TypeRef("array", inner=_java_result_ref(src, args[0]) or _TypeRef("empty"))
    ref, _ = _java_type_ref(src, node)
    return ref


def _kotlin_result_ref(src: bytes, node: Node | None) -> _TypeRef | None:
    """Le vrai résultat d'une fonction Kotlin (mêmes règles ; `Unit` → None)."""
    if node is None:
        return None
    if node.type == "nullable_type":
        node = next((c for c in node.named_children if c.type == "user_type"), node)
    if node.type == "user_type":
        ident = next(
            (c for c in node.named_children if c.type in ("type_identifier", "identifier")), None
        )
        name = _text(src, ident)
        args_node = next((c for c in node.named_children if c.type == "type_arguments"), None)
        args = [
            p.named_children[0]
            for p in (args_node.named_children if args_node else [])
            if p.type == "type_projection" and p.named_children
        ]
        if name == "Unit":
            return None
        if name in _WRAPPERS and args:
            return _kotlin_result_ref(src, args[0])
        if name in _STREAMS and args:
            return _TypeRef("array", inner=_kotlin_result_ref(src, args[0]) or _TypeRef("empty"))
    ref, _ = _kotlin_type_ref(src, node)
    return ref


def _java_methods(
    src: bytes, body: Node, *, interface: bool, owner: list[Annotation]
) -> list[_Method]:
    """Les méthodes d'un type Java, sauf `private` (membre d'interface sans
    mot-clé : public ; sans mot-clé ailleurs : visibilité de paquet, « internal »)."""
    methods: list[_Method] = []
    for decl in body.named_children:
        if decl.type != "method_declaration":
            continue
        modifiers = next((c for c in decl.named_children if c.type == "modifiers"), None)
        tokens = _child_tokens(modifiers) if modifiers is not None else set()
        visibility = _modifier_visibility(tokens)
        if interface and visibility == "internal":
            visibility = "public"
        if visibility == "private":
            continue
        name_node = decl.child_by_field_name("name")
        type_node = decl.child_by_field_name("type")
        params: list[_Param] = []
        plist = decl.child_by_field_name("parameters")
        for param in plist.named_children if plist is not None else []:
            pmods = next((c for c in param.named_children if c.type == "modifiers"), None)
            if param.type == "formal_parameter":
                ptype = param.child_by_field_name("type")
                pname = _text(src, param.child_by_field_name("name"))
                text = _clean_type(_text(src, ptype))
            elif param.type == "spread_parameter":
                skip = ("modifiers", "variable_declarator")
                ptype = next((c for c in param.named_children if c.type not in skip), None)
                declr = next(
                    (c for c in param.named_children if c.type == "variable_declarator"), None
                )
                pname = _text(src, declr.child_by_field_name("name") if declr else None)
                text = f"{_clean_type(_text(src, ptype))}..."
            else:
                continue
            ref, _ = _java_type_ref(src, ptype)
            nullable = False
            if param.type == "spread_parameter":
                ref = _TypeRef("array", inner=ref)
            elif ref.kind == "named" and ref.name == "Optional" and ptype is not None:
                # `Optional<T>` : la valeur est `T`, facultative.
                ref, nullable = _java_optional(src, ptype), True
            annotations = tuple(_java_raw_annotations(src, pmods))
            params.append(_Param(pname, text, ref, annotations=annotations, nullable=nullable))
        annos = _java_raw_annotations(src, modifiers)
        methods.append(
            _Method(
                name=_text(src, name_node),
                visibility=visibility,
                params=params,
                returns_text=_clean_type(_text(src, type_node)),
                result=_java_result_ref(src, type_node),
                static="static" in tokens,
                is_async=False,
                doc=_doc_comment(src, decl),
                annotations=[a.name for a in annos],
                line=(name_node or decl).start_point[0] + 1,
                raw=annos,
                owner=owner,
            )
        )
    return methods


def _java_optional(src: bytes, node: Node) -> _TypeRef:
    """Le `T` d'un `Optional<T>`."""
    args_node = next((c for c in node.named_children if c.type == "type_arguments"), None)
    args = [c for c in (args_node.named_children if args_node else []) if c.type != ","]
    return _java_type_ref(src, args[0])[0] if args else _TypeRef("empty")


def _kotlin_methods(src: bytes, body: Node, *, owner: list[Annotation]) -> list[_Method]:
    """Les fonctions membres d'un type Kotlin, sauf `private` (public par défaut ;
    `suspend` → async ; un paramètre avec valeur par défaut est facultatif)."""
    methods: list[_Method] = []
    for decl in body.named_children:
        if decl.type != "function_declaration":
            continue
        modifiers = next((c for c in decl.named_children if c.type == "modifiers"), None)
        visibility = _kotlin_visibility(src, modifiers)
        if visibility == "private":
            continue
        name_node = next(
            (c for c in decl.named_children if c.type in ("identifier", "simple_identifier")), None
        )
        plist = next(
            (c for c in decl.named_children if c.type == "function_value_parameters"), None
        )
        params: list[_Param] = []
        pending: list[Annotation] = []  # annotations du paramètre qui suit
        for node in plist.named_children if plist is not None else []:
            if node.type == "parameter":
                names = ("identifier", "simple_identifier")
                types = ("user_type", "nullable_type", "function_type")
                ident = next((c for c in node.named_children if c.type in names), None)
                ptype = next((c for c in node.named_children if c.type in types), None)
                ref, nullable = _kotlin_type_ref(src, ptype)
                params.append(
                    _Param(
                        _text(src, ident),
                        _clean_type(_text(src, ptype)),
                        ref,
                        annotations=tuple(pending),
                        nullable=nullable,
                    )
                )
                pending = []
            elif node.type == "parameter_modifiers":
                pending = _kotlin_raw_annotations(src, node)
            elif params:
                params[-1].optional = True  # une valeur par défaut suit le paramètre
        type_node = None
        if plist is not None:
            after = False
            for child in decl.named_children:
                if child == plist:
                    after = True
                elif after and child.type in ("user_type", "nullable_type", "function_type"):
                    type_node = child
                    break
                elif after and child.type == "function_body":
                    break
        result = _kotlin_result_ref(src, type_node)
        annos = _kotlin_raw_annotations(src, modifiers)
        suspend = modifiers is not None and any(
            c.type == "function_modifier" and _text(src, c) == "suspend"
            for c in modifiers.named_children
        )
        name = _text(src, name_node)
        if not name and any(c.type == "dynamic" for c in decl.children):
            # `fun dynamic(…)` : la grammaire lit le nom comme le mot-clé `dynamic` et
            # pose un identifiant manquant ; le nom est bien écrit dans le fichier
            # (ticket 5a768c0b).
            name = "dynamic"
        methods.append(
            _Method(
                name=name,
                visibility=visibility,
                params=params,
                returns_text=_clean_type(_text(src, type_node)) if result is not None else "",
                result=result,
                static=False,
                is_async=suspend,
                doc=_doc_comment(src, decl),
                annotations=[a.name for a in annos],
                line=(name_node or decl).start_point[0] + 1,
                raw=annos,
                owner=owner,
            )
        )
    return methods


def _named_only(methods: list[_Method], path: str) -> list[_Method]:
    """Écarte une méthode dont le nom, ou celui d'un paramètre, manque (fichier en
    cours d'écriture ; ticket 5a768c0b).

    Le format des fonctions exige un nom : la garder levait `functions_invalid` et
    faisait échouer toute la collecte. Toute la méthode est écartée, pas le seul
    paramètre : une signature amputée mentirait sur l'arité. Aucun nom inventé."""
    kept: list[_Method] = []
    for method in methods:
        if method.name and all(p.name for p in method.params):
            kept.append(method)
        else:
            log.warning(
                "kotlin_java_method_unreadable", file=path, line=method.line, method=method.name
            )
    return kept


def _clean_type(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# --- Extraction Java ---------------------------------------------------------

_JAVA_KINDS = {
    "class_declaration": "class",
    "record_declaration": "record",
    "enum_declaration": "enum",
    "interface_declaration": "interface",
}


def _java_extract(src: bytes, root: Node, *, prefix: str) -> list[_Type]:
    package = _java_package(src, root)
    base = package or prefix
    out: list[_Type] = []
    _java_walk(src, root, enclosing=base, out=out)
    for info in out:
        info.namespace = base
    return out


def _java_package(src: bytes, root: Node) -> str:
    for child in root.named_children:
        if child.type == "package_declaration":
            return _text(src, child.named_children[0]) if child.named_children else ""
    return ""


def _java_walk(src: bytes, node: Node, *, enclosing: str, out: list[_Type]) -> None:
    for child in node.named_children:
        if child.type in _JAVA_KINDS:
            info = _java_build_type(src, child, enclosing=enclosing)
            out.append(info)
            body = child.child_by_field_name("body")
            if body is not None:
                deeper = f"{enclosing}.{info.name}" if enclosing else info.name
                _java_walk(src, body, enclosing=deeper, out=out)
        elif child.type in ("ERROR", "program"):
            _java_walk(src, child, enclosing=enclosing, out=out)


def _modifier_visibility(tokens: set[str]) -> str:
    if "public" in tokens:
        return "public"
    if "protected" in tokens:
        return "protected"
    if "private" in tokens:
        return "private"
    return "internal"  # package-private Java → interne


def _java_build_type(src: bytes, node: Node, *, enclosing: str) -> _Type:
    name = _text(src, node.child_by_field_name("name")) or "?"
    qualified = f"{enclosing}.{name}" if enclosing else name
    modifiers = next((c for c in node.named_children if c.type == "modifiers"), None)
    tokens = _child_tokens(modifiers) if modifiers is not None else set()
    annos, _, _ = _java_annotations(src, modifiers)
    generics = _java_generics(src, node)
    bases = _java_bases(src, node)
    info = _Type(
        qualified=qualified,
        name=name,
        kind=_JAVA_KINDS[node.type],
        language="java",
        visibility=_modifier_visibility(tokens),
        doc=_doc_comment(src, node),
        generics=generics,
        bases=bases,
        annotations=annos,
    )
    if info.kind == "enum":
        body = node.child_by_field_name("body")
        if body is not None:
            info.enum_members = [
                enum_member(
                    _text(src, c.child_by_field_name("name")),
                    _constructor_value(
                        src,
                        next((a for a in c.named_children if a.type == "argument_list"), None),
                    ),
                    _doc_comment(src, c),
                )
                for c in body.named_children
                if c.type == "enum_constant"
            ]
        return info
    if info.kind == "record":
        info.members += _java_record_components(src, node)
    body = node.child_by_field_name("body")
    if body is not None:
        info.members += _java_fields(src, body)
        info.methods = _java_methods(
            src,
            body,
            interface=info.kind == "interface",
            owner=_java_raw_annotations(src, modifiers),
        )
    return info


def _java_generics(src: bytes, node: Node) -> list[str]:
    tp = next((c for c in node.named_children if c.type == "type_parameters"), None)
    if tp is None:
        return []
    out: list[str] = []
    for p in tp.named_children:
        if p.type != "type_parameter":
            continue
        name_node = p.child_by_field_name("name") or (
            p.named_children[0] if p.named_children else None
        )
        out.append(_text(src, name_node))
    return out


def _java_bases(src: bytes, node: Node) -> list[str]:
    bases: list[str] = []
    superclass = node.child_by_field_name("superclass")
    if superclass is not None:
        for c in superclass.named_children:
            if c.type in ("type_identifier", "generic_type", "scoped_type_identifier"):
                bases.append(_base_name(src, c))
    interfaces = node.child_by_field_name("interfaces")
    if interfaces is not None:
        for tl in interfaces.named_children:
            target = tl if tl.type == "type_list" else None
            for c in target.named_children if target else [interfaces]:
                if c.type in ("type_identifier", "generic_type", "scoped_type_identifier"):
                    bases.append(_base_name(src, c))
    return bases


def _base_name(src: bytes, node: Node) -> str:
    if node.type == "generic_type":
        base = next((c for c in node.named_children if c.type == "type_identifier"), None)
        return _text(src, base).rsplit(".", 1)[-1]
    return _text(src, node).rsplit(".", 1)[-1]


def _java_record_components(src: bytes, node: Node) -> list[_Member]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    members: list[_Member] = []
    for param in params.named_children:
        if param.type != "formal_parameter":
            continue
        modifiers = next((c for c in param.named_children if c.type == "modifiers"), None)
        annos, forced, constraints = _java_annotations(src, modifiers)
        type_ref, is_value = _java_type_ref(src, param.child_by_field_name("type"))
        members.append(
            _Member(
                name=_text(src, param.child_by_field_name("name")),
                type_ref=type_ref,
                required=is_value or forced,
                visibility="public",
                doc="",
                annotations=annos,
                constraints=constraints,
            )
        )
    return members


def _java_fields(src: bytes, body: Node) -> list[_Member]:
    members: list[_Member] = []
    for decl in body.named_children:
        if decl.type != "field_declaration":
            continue
        modifiers = next((c for c in decl.named_children if c.type == "modifiers"), None)
        tokens = _child_tokens(modifiers) if modifiers is not None else set()
        if "static" in tokens or "transient" in tokens:
            continue
        annos, forced, constraints = _java_annotations(src, modifiers)
        type_ref, is_value = _java_type_ref(src, decl.child_by_field_name("type"))
        visibility = _modifier_visibility(tokens)
        doc = _doc_comment(src, decl)
        for declr in decl.named_children:
            if declr.type != "variable_declarator":
                continue
            members.append(
                _Member(
                    name=_text(src, declr.child_by_field_name("name")),
                    type_ref=type_ref,
                    required=is_value or forced,
                    visibility=visibility,
                    doc=doc,
                    annotations=annos,
                    constraints=constraints,
                )
            )
    return members


# --- Extraction Kotlin -------------------------------------------------------


def _kotlin_extract(
    src: bytes, root: Node, *, prefix: str, unread: list[int] | None = None
) -> list[_Type]:
    """`unread` reçoit la ligne de chaque déclaration que la grammaire n'a pas
    rendue et que la relecture n'a pas retrouvée."""
    package = _kotlin_package(src, root)
    base = package or prefix
    out: list[_Type] = []
    _kotlin_walk(src, root, enclosing=base, out=out, unread=[] if unread is None else unread)
    for info in out:
        info.namespace = base
    return out


def _kotlin_package(src: bytes, root: Node) -> str:
    for child in root.named_children:
        if child.type == "package_header":
            ident = next(
                (
                    c
                    for c in child.named_children
                    if c.type in ("qualified_identifier", "identifier")
                ),
                None,
            )
            return _text(src, ident)
    return ""


_KOTLIN_TYPE_NODES = ("class_declaration", "object_declaration")
_KOTLIN_COMMENTS = ("block_comment", "comment", "multiline_comment", "line_comment")
# Mots-clés stricts de Kotlin : la grammaire n'en fait un identifiant que
# lorsqu'elle a pris une déclaration pour une expression.
_KOTLIN_TYPE_KEYWORDS = frozenset({"class", "interface", "object"})


def _kotlin_walk(
    src: bytes,
    node: Node,
    *,
    enclosing: str,
    out: list[_Type],
    unread: list[int],
    retry: bool = True,
) -> None:
    """`retry` : un nœud `ERROR` peut être relu par morceaux (`_kotlin_error`) ; faux
    dans un passage déjà relu."""
    children = node.named_children
    covered = -1  # rang du frère déjà rendu par une relecture
    for index, child in enumerate(children):
        if index == covered:
            continue
        if child.type in _KOTLIN_TYPE_NODES:
            info = _kotlin_build_type(src, child, enclosing=enclosing)
            out.append(info)
            body = next(
                (c for c in child.named_children if c.type in ("class_body", "enum_class_body")),
                None,
            )
            if body is not None:
                deeper = f"{enclosing}.{info.name}" if enclosing else info.name
                _kotlin_walk(src, body, enclosing=deeper, out=out, unread=unread, retry=retry)
        elif child.type == "ERROR" and retry:
            _kotlin_error(src, child, enclosing=enclosing, out=out, unread=unread)
        elif child.type == "ERROR":
            _kotlin_walk(src, child, enclosing=enclosing, out=out, unread=unread, retry=False)
        elif child.type == "annotated_expression":
            # Parmi des déclarations, une expression annotée n'existe pas en
            # Kotlin : c'est une déclaration annotée que la grammaire a mal lue,
            # sans signaler d'erreur (ticket dfcc5745).
            following = children[index + 1] if index + 1 < len(children) else None
            reread, with_following = _kotlin_reread(src, node, child, following)
            if reread is not None:
                # Sans boucle : un passage relu n'est accepté que s'il ne porte
                # plus d'expression annotée à son premier niveau.
                _kotlin_walk(src, reread, enclosing=enclosing, out=out, unread=unread, retry=retry)
                if with_following:
                    covered = index + 1
            elif _kotlin_hides_type(src, child):
                unread.append(child.start_point[0] + 1)


def _kotlin_error(
    src: bytes,
    error: Node,
    *,
    enclosing: str,
    out: list[_Type],
    unread: list[int],
) -> None:
    """Un nœud `ERROR` parmi des déclarations (ticket D23).

    Contournement de la grammaire `tree-sitter-kotlin` 1.1.0, épinglée : deux
    déclarations dont le corps tient sur une ligne (`companion object { … }` puis
    `interface I { fun f(): Int }`) font d'une partie du fichier un seul nœud `ERROR`,
    dont la grammaire saute le texte sans en faire de nœuds : les déclarations
    disparaissaient de raw sans rien dire. Lues chacune seule, elles sont bien lues.

    Le nœud est d'abord parcouru tel quel (ce qui y est bien lu reste lu). S'il cache
    plus de déclarations de premier niveau qu'il n'en a rendu, son texte est relu par
    morceaux, coupés après chaque accolade fermante de premier niveau, comme le fait
    `_kotlin_reread` (mêmes pistes écartées : le texte n'est ni copié ni retouché, les
    lignes restent celles du fichier). La relecture n'est gardée que si elle rend plus
    de déclarations. Une déclaration qu'aucune lecture ne rend est signalée avec sa
    ligne (`declaration_unread`). Les nœuds `ERROR` contenus dans celui-ci, ou dans un
    passage relu, sont parcourus sans relecture : leur texte est déjà compté ici, et
    chaque caractère n'est lu qu'une fois. Le test « sentinelle » échoue le jour où la
    grammaire lit bien ce cas."""
    plain: list[_Type] = []
    plain_unread: list[int] = []
    _kotlin_walk(src, error, enclosing=enclosing, out=plain, unread=plain_unread, retry=False)
    start = error.start_byte
    doc = error.prev_sibling
    if doc is not None and doc.type in _KOTLIN_COMMENTS:
        start = doc.start_byte  # le KDoc reste le frère précédent de la classe relue
    chunks = _kotlin_chunks(src, start, error.end_byte)
    expected = [line for _start, _end, lines in chunks for line in lines]
    rendered = _kotlin_top_count(plain, enclosing)
    if rendered < len(expected):
        reread: list[_Type] = []
        reread_unread: list[int] = []
        for chunk_start, chunk_end, lines in chunks:
            if not lines:
                continue
            root = ts_parse_range("kotlin", src, chunk_start, chunk_end).root_node
            _kotlin_walk(
                src, root, enclosing=enclosing, out=reread, unread=reread_unread, retry=False
            )
            reread_unread += _kotlin_missing(root, lines)
        if _kotlin_top_count(reread, enclosing) > rendered:
            out.extend(reread)
            unread.extend(reread_unread)
            return
    out.extend(plain)
    unread.extend(plain_unread)
    if rendered < len(expected):
        unread.extend(_kotlin_missing(error, expected))


def _kotlin_missing(root: Node, lines: list[int]) -> list[int]:
    """Parmi les lignes de mots-clés `lines`, celles qu'aucune déclaration de type de
    premier niveau de `root` (y compris dans un nœud `ERROR` de ce niveau) ne couvre."""
    spans: list[tuple[int, int]] = []
    stack = list(root.named_children)
    while stack:
        node = stack.pop()
        if node.type in _KOTLIN_TYPE_NODES:
            spans.append((node.start_point[0] + 1, node.end_point[0] + 1))
        elif node.type == "ERROR":
            stack.extend(node.named_children)
    return [line for line in lines if not any(first <= line <= last for first, last in spans)]


def _kotlin_top_count(found: list[_Type], enclosing: str) -> int:
    """Le nombre de déclarations de premier niveau parmi `found`."""
    prefix = f"{enclosing}." if enclosing else ""
    return sum(1 for t in found if "." not in t.qualified[len(prefix) :])


def _kotlin_chunks(src: bytes, start: int, end: int) -> list[tuple[int, int, list[int]]]:
    """Le passage `[start, end[` en morceaux de premier niveau : (début, fin, lignes
    des mots-clés `class`, `interface` ou `object` qui y ouvrent une déclaration).

    Un morceau finit après chaque accolade fermante qui revient au premier niveau.
    Une lecture des seuls jetons : commentaires (imbriqués), chaînes (simples et
    brutes, avec leurs gabarits `${…}`), caractères et noms entre accents graves sont
    sautés, si bien qu'un mot-clé ou une accolade écrits dedans ne comptent pas. Un
    mot-clé précédé de `.`, `::`, `=`, `(` ou `,` (`Foo::class`, `= object : …`)
    n'ouvre pas de déclaration. Un seul passage sur le texte : temps linéaire."""
    text = src[start:end]
    size = len(text)
    chunks: list[tuple[int, int, list[int]]] = []
    lines: list[int] = []
    chunk_start = 0
    depth = 0
    # Pile des contextes : "code" (avec sa profondeur d'accolades), '"' ou '"""'.
    stack: list[list[Any]] = [["code", 0]]
    last = b""  # dernier caractère significatif du code (hors blancs)
    # Ligne du mot-clé : comptée depuis le mot-clé précédent, pour rester linéaire.
    line, counted = src.count(b"\n", 0, start) + 1, 0
    i = 0
    while i < size:
        kind = stack[-1][0]
        char = text[i : i + 1]
        if kind in ('"', '"""'):
            if char == b"\\" and kind == '"':
                i += 2
                continue
            if text.startswith(b"${", i):
                stack.append(["code", 0])
                i += 2
                continue
            closing = kind.encode()
            if text.startswith(closing, i):
                stack.pop()
                i += len(closing)
                while kind == '"""' and text[i : i + 1] == b'"':
                    i += 1  # `""""` : les guillemets en trop font partie de la chaîne
                last = b'"'
                continue
            i += 1
            continue
        # Dans du code.
        if text.startswith(b"//", i):
            newline = text.find(b"\n", i)
            i = size if newline == -1 else newline
            continue
        if text.startswith(b"/*", i):
            level = 0
            while i < size:
                if text.startswith(b"/*", i):
                    level += 1
                    i += 2
                elif text.startswith(b"*/", i):
                    level -= 1
                    i += 2
                    if level == 0:
                        break
                else:
                    i += 1
            continue
        if text.startswith(b'"""', i):
            stack.append(['"""', 0])
            i += 3
            continue
        if char == b'"':
            stack.append(['"', 0])
            i += 1
            continue
        if char in (b"'", b"`"):
            quote = char
            i += 1
            while i < size and text[i : i + 1] not in (quote, b"\n"):
                i += 2 if text[i : i + 1] == b"\\" else 1
            i += 1
            last = quote
            continue
        if char == b"{":
            stack[-1][1] += 1
            if len(stack) == 1:
                depth += 1
            i += 1
            last = char
            continue
        if char == b"}":
            if len(stack) > 1 and stack[-1][1] == 0:
                stack.pop()  # fin d'un gabarit `${…}`
                i += 1
                continue
            stack[-1][1] = max(0, stack[-1][1] - 1)
            i += 1
            last = char
            if len(stack) == 1:
                depth = max(0, depth - 1)
                if depth == 0:
                    chunks.append((start + chunk_start, start + i, lines))
                    chunk_start, lines = i, []
            continue
        if char.isalpha() or char == b"_":
            word_end = i
            while word_end < size and (
                text[word_end : word_end + 1].isalnum() or text[word_end : word_end + 1] == b"_"
            ):
                word_end += 1
            word = text[i:word_end]
            if (
                len(stack) == 1
                and depth == 0
                and word in (b"class", b"interface", b"object")
                and last not in (b".", b":", b"=", b"(", b",")
            ):
                line += text.count(b"\n", counted, i)
                counted = i
                lines.append(line)
            last = text[word_end - 1 : word_end]
            i = word_end
            continue
        if not char.isspace():
            last = char
        i += 1
    chunks.append((start + chunk_start, end, lines))
    return chunks


def _kotlin_reread(
    src: bytes, container: Node, stray: Node, following: Node | None
) -> tuple[Node | None, bool]:
    """Relit à part une déclaration annotée que la grammaire a rendue comme une
    expression. Rend (racine du passage relu, « la déclaration suivante y est »),
    ou (None, False) quand la relecture ne donne rien de mieux.

    Contournement de la grammaire `tree-sitter-kotlin` 1.1.0, épinglée (ticket
    dfcc5745) : selon ce qui précède et ce qui suit, une classe à plusieurs
    annotations sort en `annotated_expression`. Deux formes observées : la
    classe entière est dans l'expression (elle disparaissait de raw) ; ou les
    annotations seules, et la classe qui suit sortait sans elles. Lu seul, le
    même texte est bien lu : on relit donc le passage, puis le passage avec la
    déclaration suivante. Alternatives écartées : monter la grammaire (sa
    version entre dans celle du parseur, d'autres en dépendent) ; retoucher le
    texte avant analyse (interdit du ticket : lignes et annotations fausses) ;
    interpréter l'arbre mal lu (les annotations des membres y sont perdues).
    Le test « sentinelle » échoue le jour où la grammaire lit bien ce cas."""
    start = stray.start_byte
    doc = stray.prev_sibling
    if doc is not None and doc.type in _KOTLIN_COMMENTS:
        start = doc.start_byte  # le KDoc reste le frère précédent de la classe relue
    windows = [(stray, False)]
    if following is not None and following.type in _KOTLIN_TYPE_NODES:
        windows.append((following, True))
    for last, with_following in windows:
        # La fenêtre va jusqu'à ce qui suit, blancs compris : arrêtée au dernier
        # caractère de la déclaration, la grammaire la relit parfois encore mal.
        after = last.next_sibling
        end = after.start_byte if after is not None else container.end_byte
        root = ts_parse_range("kotlin", src, start, end).root_node
        loose = [c for c in root.named_children if c.type not in _KOTLIN_TYPE_NODES]
        if any(c.type == "annotated_expression" or _kotlin_hides_type(src, c) for c in loose):
            continue  # toujours lu comme du code : cette fenêtre n'apporte rien
        # Avec la déclaration suivante, on n'accepte que si elle est bien là :
        # elle ne sera pas relue par l'appelant.
        if not with_following or len(loose) < len(root.named_children):
            return root, with_following
    return None, False


def _kotlin_hides_type(src: bytes, node: Node) -> bool:
    """Vrai si l'expression contient une déclaration de type prise pour du code :
    c'est alors un objet qui manque, à signaler. Des annotations seules, devant
    une fonction ou une propriété, ne coûtent aucun objet à raw."""
    stack = [node]
    while stack:
        current = stack.pop()
        if (
            current.type in ("identifier", "simple_identifier")
            and _text(src, current) in _KOTLIN_TYPE_KEYWORDS
        ):
            return True
        stack.extend(current.named_children)
    return False


def _kotlin_build_type(src: bytes, node: Node, *, enclosing: str) -> _Type:
    name = (
        _text(src, node.child_by_field_name("name"))
        or _text(src, next((c for c in node.named_children if c.type == "identifier"), None))
        or "?"
    )
    qualified = f"{enclosing}.{name}" if enclosing else name
    modifiers = next((c for c in node.named_children if c.type == "modifiers"), None)
    class_mods = _kotlin_class_modifiers(src, modifiers)
    annos, _ = _kotlin_annotations(src, modifiers)
    kind = _kotlin_kind(node, class_mods)
    info = _Type(
        qualified=qualified,
        name=name,
        kind=kind,
        language="kotlin",
        visibility=_kotlin_visibility(src, modifiers),
        doc=_doc_comment(src, node),
        generics=_kotlin_generics(src, node),
        bases=_kotlin_bases(src, node),
        annotations=annos,
    )
    if kind == "enum":
        body = next((c for c in node.named_children if c.type == "enum_class_body"), None)
        if body is not None:
            info.enum_members = [
                enum_member(
                    _text(src, next((i for i in e.named_children if i.type == "identifier"), None)),
                    _constructor_value(
                        src,
                        next((a for a in e.named_children if a.type == "value_arguments"), None),
                    ),
                    _doc_comment(src, e),
                )
                for e in body.named_children
                if e.type == "enum_entry"
            ]
        return info
    info.members += _kotlin_primary_props(src, node)
    body = next((c for c in node.named_children if c.type == "class_body"), None)
    if body is not None:
        info.members += _kotlin_body_props(src, body)
        info.methods = _kotlin_methods(src, body, owner=_kotlin_raw_annotations(src, modifiers))
    return info


def _kotlin_class_modifiers(src: bytes, modifiers: Node | None) -> set[str]:
    if modifiers is None:
        return set()
    return {_text(src, c) for c in modifiers.named_children if c.type == "class_modifier"}


def _kotlin_kind(node: Node, class_mods: set[str]) -> str:
    tokens = _child_tokens(node)
    if "interface" in tokens:
        return "interface"
    if node.type == "object_declaration":
        return "object"
    if "enum" in class_mods:
        return "enum"
    if "data" in class_mods:
        return "data"
    if "sealed" in class_mods:
        return "sealed"
    return "class"


def _kotlin_visibility(src: bytes, modifiers: Node | None) -> str:
    if modifiers is None:
        return "public"
    for c in modifiers.named_children:
        if c.type == "visibility_modifier":
            vis = _text(src, c)
            return vis if vis in ("public", "private", "protected", "internal") else "public"
    return "public"


def _kotlin_generics(src: bytes, node: Node) -> list[str]:
    tp = next((c for c in node.named_children if c.type == "type_parameters"), None)
    if tp is None:
        return []
    out: list[str] = []
    for p in tp.named_children:
        if p.type == "type_parameter":
            ident = next((c for c in p.named_children if c.type == "identifier"), None)
            if ident is not None:
                out.append(_text(src, ident))
    return out


def _kotlin_bases(src: bytes, node: Node) -> list[str]:
    specs = next((c for c in node.named_children if c.type == "delegation_specifiers"), None)
    if specs is None:
        return []
    bases: list[str] = []
    for spec in specs.named_children:
        if spec.type != "delegation_specifier":
            continue
        inner = spec.named_children[0] if spec.named_children else None
        if inner is None:
            continue
        if inner.type == "constructor_invocation":
            inner = next((c for c in inner.named_children if c.type == "user_type"), inner)
        if inner.type == "user_type":
            ident = next((c for c in inner.named_children if c.type == "type_identifier"), None)
            if ident is None:
                ident = next((c for c in inner.named_children if c.type == "identifier"), None)
            bases.append(_text(src, ident))
    return bases


def _kotlin_primary_props(src: bytes, node: Node) -> list[_Member]:
    ctor = next((c for c in node.named_children if c.type == "primary_constructor"), None)
    if ctor is None:
        return []
    params = next((c for c in ctor.named_children if c.type == "class_parameters"), None)
    if params is None:
        return []
    members: list[_Member] = []
    for param in params.named_children:
        if param.type != "class_parameter":
            continue
        if not ({"val", "var"} & _child_tokens(param)):
            continue  # paramètre sans val/var : pas une propriété
        members.append(_kotlin_member(src, param, name_from="identifier"))
    return members


def _kotlin_body_props(src: bytes, body: Node) -> list[_Member]:
    members: list[_Member] = []
    for decl in body.named_children:
        if decl.type != "property_declaration":
            continue
        var = next((c for c in decl.named_children if c.type == "variable_declaration"), None)
        if var is None:
            continue
        members.append(_kotlin_member(src, decl, var=var))
    return members


def _kotlin_member(
    src: bytes, node: Node, *, name_from: str = "", var: Node | None = None
) -> _Member:
    modifiers = next((c for c in node.named_children if c.type == "modifiers"), None)
    annos, constraints = _kotlin_annotations(src, modifiers)
    if var is not None:
        ident = next((c for c in var.named_children if c.type == "identifier"), None)
        type_node = next(
            (c for c in var.named_children if c.type in ("user_type", "nullable_type")), None
        )
    else:
        ident = next((c for c in node.named_children if c.type == "identifier"), None)
        type_node = next(
            (c for c in node.named_children if c.type in ("user_type", "nullable_type")), None
        )
    type_ref, nullable = _kotlin_type_ref(src, type_node)
    return _Member(
        name=_text(src, ident),
        type_ref=type_ref,
        required=not nullable,  # Kotlin : la nullabilité prime pour required
        visibility=_kotlin_visibility(src, modifiers),
        doc=_doc_comment(src, node),
        annotations=annos,
        constraints=constraints,
    )


# --- Construction du schéma --------------------------------------------------


def _ref_schema(ref: _TypeRef, *, generics: set[str], known: dict[str, str]) -> dict[str, Any]:
    if ref.kind == "empty":
        return {}
    if ref.kind == "array":
        inner = _ref_schema(ref.inner or _TypeRef("empty"), generics=generics, known=known)
        return {"type": "array", "items": inner}
    if ref.kind == "dict":
        value = _ref_schema(ref.value or _TypeRef("empty"), generics=generics, known=known)
        return {"type": "object", "additionalProperties": value}
    name = ref.name
    if name in generics:
        return {"x-generic-type": name}
    if name in _TYPES:
        return dict(_TYPES[name])
    if name in known:
        return {"$ref": schema_file(_slug(known[name]))}
    return {"x-unresolved-type": name}


def _member_schema(member: _Member, *, generics: set[str], known: dict[str, str]) -> dict[str, Any]:
    schema = dict(_ref_schema(member.type_ref, generics=generics, known=known))
    schema["x-visibility"] = member.visibility
    if member.doc:
        schema["description"] = member.doc
    schema.update(member.constraints)
    if member.annotations:
        schema["x-annotations"] = member.annotations
    return schema


def _build_schema(info: _Type, known: dict[str, str]) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "$id": schema_file(_slug(info.qualified)),
        "title": info.name,
        "x-language": info.language,
        "x-kind": info.kind,
        "x-visibility": info.visibility,
    }
    # Espace de noms d'origine (namespace C#, paquet Java/Kotlin, module TS/Python),
    # affiché tel quel par l'explorateur raw : le `$id`, slugifié, ne le rend pas.
    if info.namespace:
        schema["x-namespace"] = info.namespace
    if info.doc:
        schema["description"] = info.doc
    if info.generics:
        schema["x-generic-parameters"] = info.generics
    if info.annotations:
        schema["x-annotations"] = info.annotations
    if info.kind == "enum":
        schema["enum"] = [m["name"] for m in info.enum_members]
        if info.enum_members:
            schema[ENUM_MEMBERS_KEY] = info.enum_members
        return schema

    schema["type"] = "object"
    generics = set(info.generics)
    properties: dict[str, Any] = {}
    required: list[str] = []
    for member in info.members:
        if not member.name:
            continue
        properties[member.name] = _member_schema(member, generics=generics, known=known)
        if member.required:
            required.append(member.name)
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = sorted(required)
    if info.bases:
        schema["allOf"] = [
            {"$ref": schema_file(_slug(known[b]))} if b in known else {"x-unresolved-type": b}
            for b in info.bases
        ]
    return schema


def _http_contract(
    method: _Method,
    point: dict[str, Any],
    info: _Type,
    known: dict[str, str],
    constants: Constants,
) -> HttpContract:
    """Le contrat HTTP d'une méthode de contrôleur (`jvm_http`, ticket 72995883)."""
    generics = set(info.generics)
    params = []
    for param in method.params:
        ref = param.type_ref
        name = (
            (ref.inner.name if ref.inner is not None else "") if ref.kind == "array" else ref.name
        )
        optional = param.optional or param.nullable
        params.append(JvmParam(param.name, ref.kind, name, param.annotations, optional))
    returns = method.result
    view = JvmMethod(
        params=tuple(params),
        annotations=tuple(method.raw),
        returns_text=method.returns_text,
        returns_schema=(
            _ref_schema(returns, generics=generics, known=known) if returns is not None else None
        ),
    )
    return http_contract(
        view,
        method.owner,
        owner_name=info.name,
        scope=JvmScope(constants, info.qualified),
        schema_of=lambda n: _ref_schema(_TypeRef("named", name=n), generics=generics, known=known),
    )


def _function_entry(
    method: _Method, info: _Type, known: dict[str, str], constants: Constants = NO_CONSTANTS
) -> dict[str, Any]:
    generics = set(info.generics)
    scope = JvmScope(constants, info.qualified)
    point = method.entry or entry_point(method.raw, method.owner, scope.value)
    bindings: dict[str, dict[str, Any]] = {}
    if point is not None and point.get("kind") == "http":
        contract = _http_contract(method, point, info, known, constants)
        point = {**point, **contract.entry}
        bindings = contract.bindings
    entry: dict[str, Any] = {"name": method.name, "visibility": method.visibility}
    if method.static:
        entry["static"] = True
    if method.is_async:
        entry["async"] = True
    if method.params:
        entry["parameters"] = []
        for param in method.params:
            item: dict[str, Any] = {
                "name": param.name,
                "type": param.type_text,
                "schema": _ref_schema(param.type_ref, generics=generics, known=known),
            }
            binding = bindings.get(param.name, {})
            item.update(binding)
            # Paramètre HTTP : facultatif exactement quand l'appelant peut l'omettre.
            http = binding.get("in") not in (None, "none")
            if not binding.get("required") if http else param.optional:
                item["optional"] = True
            entry["parameters"].append(item)
    if method.result is not None:
        entry["returns"] = {
            "type": method.returns_text,
            "schema": _ref_schema(method.result, generics=generics, known=known),
        }
    if method.doc:
        entry["description"] = method.doc
    if method.annotations:
        entry["annotations"] = method.annotations
    if method.file:
        entry["source"] = {"file": method.file, "line": method.line}
    if point:
        entry["entryPoint"] = dict(point)
    return entry


def _functions_document(
    info: _Type, known: dict[str, str], constants: Constants = NO_CONSTANTS
) -> dict[str, Any] | None:
    """Le `<clé>.extend.yaml` d'un type : ses méthodes ; None s'il n'en a pas."""
    if not info.methods:
        return None
    return {"methods": [_function_entry(m, info, known, constants) for m in info.methods]}


# --- Index des constantes (`constants-kotlin-java.yaml`, ticket 72995883) ---------------------

CONSTANTS_INDEX = "constants-kotlin-java.yaml"
_CONSTANTS_VERSION = 1
_INTEGER = re.compile(r"-?\d+")
# Nœuds dont les noms changent ce qu'on lit d'une méthode HTTP.
_USE_NODES = frozenset(
    {
        "annotation",
        "marker_annotation",
        "formal_parameters",
        "function_value_parameters",
        "class_parameters",
    }
)
_USE_LEAVES = frozenset({"identifier", "type_identifier", "simple_identifier"})
# On ne descend pas dans le corps du code : aucune constante n'y est déclarée.
_CODE_NODES = frozenset(
    {
        "method_declaration",
        "constructor_declaration",
        "function_declaration",
        "getter",
        "setter",
        "lambda_expression",
    }
)


def _type_name(src: bytes, node: Node) -> str:
    name = node.child_by_field_name("name") or next(
        (c for c in node.named_children if c.type in ("identifier", "type_identifier")), None
    )
    return _text(src, name)


def _declared_constants(src: bytes, node: Node, owner: str) -> list[tuple[str, str, str]]:
    """(nom qualifié, classe qui le porte, texte de la valeur) des constantes déclarées
    par ce nœud : `static final` (ou constante d'interface) Java, `const val` Kotlin."""
    found: list[tuple[str, str, str]] = []
    if node.type in ("field_declaration", "constant_declaration"):
        modifiers = next((c for c in node.named_children if c.type == "modifiers"), None)
        tokens = _child_tokens(modifiers) if modifiers is not None else set()
        if node.type == "constant_declaration" or {"static", "final"} <= tokens:
            for declr in node.named_children:
                value = declr.child_by_field_name("value")
                if declr.type == "variable_declarator" and value is not None:
                    name = _text(src, declr.child_by_field_name("name"))
                    found.append((f"{owner}.{name}" if owner else name, owner, _text(src, value)))
    elif node.type == "property_declaration":
        modifiers = next((c for c in node.named_children if c.type == "modifiers"), None)
        if modifiers is not None and "const" in _text(src, modifiers).split():
            variable = next(
                (c for c in node.named_children if c.type == "variable_declaration"), None
            )
            value = node.named_children[-1] if node.named_children else None
            if variable is not None and value is not None and value is not variable:
                name = _text(src, variable.named_children[0]) if variable.named_children else ""
                found.append((f"{owner}.{name}" if owner else name, owner, _text(src, value)))
    return found


def _collect_constants(src: bytes, node: Node, owner: str, out: list[tuple[str, str, str]]) -> None:
    for child in node.named_children:
        if child.type in _CODE_NODES:
            continue
        found = _declared_constants(src, child, owner)
        if found:
            out += found
            continue
        deeper = owner
        if child.type in _JAVA_KINDS or child.type in _KOTLIN_TYPE_NODES:
            name = _type_name(src, child)
            deeper = f"{owner}.{name}" if owner and name else (name or owner)
        _collect_constants(src, child, deeper, out)


def _resolve_constants(declared: list[tuple[str, str, str]]) -> dict[str, str | int]:
    """Les valeurs lisibles : littéral entier ou chaîne, constante du même fichier, ou
    concaténation par `+` ; une constante d'un autre fichier n'est pas suivie."""
    values: dict[str, str | int] = {}
    pending = list(declared)
    while pending:
        left: list[tuple[str, str, str]] = []
        for qualified, owner, text in pending:
            if _INTEGER.fullmatch(text.strip()):
                values[qualified] = int(text)
                continue
            read = JvmScope(Constants(values), owner).value(text)
            if read is None:
                left.append((qualified, owner, text))
            else:
                values[qualified] = read
        if len(left) == len(pending):
            break
        pending = left
    return values


def _jvm_uses(src: bytes, root: Node) -> set[str]:
    """Les noms écrits dans les annotations et les paramètres des méthodes."""
    found: set[str] = set()

    def collect(node: Node) -> None:
        if node.type in _USE_LEAVES:
            found.add(_text(src, node))
        for child in node.named_children:
            collect(child)

    def walk(node: Node) -> None:
        if node.type in _USE_NODES:
            collect(node)
            return
        for child in node.named_children:
            walk(child)

    walk(root)
    return found


def _file_constants(path: str, src: bytes) -> dict[str, Any]:
    """L'entrée d'un fichier dans l'index des constantes."""
    language = _grammar_for(path)
    root = ts_parse(language, src).root_node
    if language == "kotlin":
        base = _kotlin_package(src, root) or _module_of(path)
        types = _kotlin_extract(src, root, prefix=_module_of(path))
    else:
        base = _java_package(src, root) or _module_of(path)
        types = _java_extract(src, root, prefix=_module_of(path))
    declared: list[tuple[str, str, str]] = []
    _collect_constants(src, root, base, declared)
    entry: dict[str, Any] = {}
    constants = _resolve_constants(declared)
    if constants:
        entry["constants"] = constants
    enums = sorted(info.qualified for info in types if info.kind == "enum")
    if enums:
        entry["enums"] = enums
    uses = sorted(_jvm_uses(src, root))
    if uses:
        entry["uses"] = uses
    return entry


def _constants_index(
    previous_text: str | None, files: dict[str, bytes], crcs: dict[str, str], force: bool
) -> ConstantsRun:
    """L'index `constants-kotlin-java.yaml` (voir `source_constants.constants_index`)."""
    return constants_index(
        previous_text,
        files,
        crcs,
        force,
        language="kotlin-java",
        version=_CONSTANTS_VERSION,
        read=_file_constants,
    )


def _grammar_for(path: str) -> str:
    return "kotlin" if path.lower().endswith((".kt", ".kts")) else "java"


class KotlinJavaParser:
    """Parseur Kotlin/Java fondé sur tree-sitter. N'exécute jamais le code lu."""

    id = "kotlin-java"
    cible = CIBLE_RAW
    label = "Kotlin / Java"
    # 1.2 : méthodes et points d'entrée dans `<clé>.extend.yaml` (cartographie).
    # 1.3 : membres des enums (`x-enum-members`, ticket a972e813), relus une fois.
    # 1.4 : classes Kotlin annotées que la grammaire lit comme une expression
    # (ticket dfcc5745) : l'objet manquant, ou ses annotations, apparaissent.
    # 1.5 : contrat HTTP des points d'entrée Spring et index des constantes (ticket
    # 72995883) — tout est relu une fois.
    version = f"1.5-java{grammar_version('java')}-kt{grammar_version('kotlin')}"

    def __init__(self, constants: Constants | None = None) -> None:
        # Les constantes et énumérations de **tous** les fichiers du passage, lues par
        # `run()` dans son index ; une instance par passage (celle du registre reste
        # vide).
        self._constants = constants or NO_CONSTANTS

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        crcs = {row.path: row.crc for row in context.files}
        previous = context.raw.read_index(CONSTANTS_INDEX)
        constants = _constants_index(previous, context.contents, crcs, context.force)
        parser = KotlinJavaParser(constants.table)
        result = schema_plugin_run(context, parser, stale=lambda _previous: constants.stale)
        if constants.text != previous:
            result.writes.append(OutputAction(path=CONSTANTS_INDEX, content=constants.text))
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        return self.parse_with_notes(files)[0]

    def parse_with_notes(
        self, files: dict[str, bytes]
    ) -> tuple[list[ParsedObject], list[ParseNote]]:
        types: list[_Type] = []
        notes: list[ParseNote] = []
        sources: dict[str, set[str]] = {}
        seen: set[str] = set()
        for path, raw in sorted(files.items()):
            module = _module_of(path)
            language = _grammar_for(path)
            try:
                tree = ts_parse(language, raw)
            except Exception as exc:  # pragma: no cover - tree-sitter ne lève pas
                raise ParserError("syntax") from exc
            if language == "kotlin":
                unread: list[int] = []
                found = _kotlin_extract(raw, tree.root_node, prefix=module, unread=unread)
                # Le fichier reste « traité », mais il dit ce qui lui manque : une
                # classe absente sans signal est reprise telle quelle en aval.
                notes += [ParseNote(path, DECLARATION_UNREAD, f"line {line}") for line in unread]
            else:
                found = _java_extract(raw, tree.root_node, prefix=module)
            for info in found:
                info.methods = _named_only(info.methods, path)
                for method in info.methods:
                    method.file = path
                if info.qualified not in seen:
                    seen.add(info.qualified)
                    types.append(info)
                sources.setdefault(info.qualified, set()).add(path)
        known: dict[str, str] = {}
        for info in types:
            known.setdefault(info.name, info.qualified)
            known[info.qualified] = info.qualified
        objects: list[ParsedObject] = []
        for info in sorted(types, key=lambda t: t.qualified):
            functions = _functions_document(info, known, self._constants)
            objects.append(
                ParsedObject(
                    key=_slug(info.qualified),
                    sources=sorted(sources[info.qualified]),
                    schema=dump_schema(_build_schema(info, known)),
                    extend=dump_functions(functions) if functions else None,
                )
            )
        return objects, notes
