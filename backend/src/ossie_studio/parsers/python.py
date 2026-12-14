"""Parseur `python` : lit les fichiers `.py` et produit un schéma par **classe de
données** — dataclass, modèle pydantic, classe attrs, `TypedDict`, `NamedTuple`,
`Enum`, et classe ordinaire portant des attributs de classe annotés.

Analyse **syntaxique** (tree-sitter), jamais d'exécution ni d'import du code lu
(code tiers, non fiable). Une classe venue d'un autre fichier ou d'une
bibliothèque devient `x-unresolved-type` ; la résolution croisée viendra du
service de recherche de schéma commun. Les références au sein du même groupe de
fichiers sont résolues en `$ref`.

Cartographie applicative (ticket 3343afe4) : toute classe publique qui a des
méthodes publiques (nom sans `_` initial) a aussi son objet ; ses méthodes vont
dans son `<clé>.extend.yaml`. Les fonctions publiques de niveau module et les
points d'entrée (FastAPI, Flask, Celery : `parsers.py_entrypoints`) sont notés par
fichier dans l'index `functions-python.yaml`, rangé par le socle dans le
`.extend.yaml` du module.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from tree_sitter import Node

from ossie_studio.parsers.application import dump_functions
from ossie_studio.parsers.base import (
    CIBLE_RAW,
    OutputAction,
    ParsedObject,
    ParserError,
    PluginContext,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import (
    SchemaReadError,
    dump_schema,
    load_schema,
    schema_file,
)
from ossie_studio.parsers.enum_members import ENUM_MEMBERS_KEY, enum_member, literal_value
from ossie_studio.parsers.py_entrypoints import (
    FASTAPI,
    FLASK,
    NO_CONSTANTS,
    Call,
    Constants,
    Expr,
    Router,
    Scope,
    entry_points,
    router_from_call,
)
from ossie_studio.parsers.py_http import Function, Param, http_contract
from ossie_studio.parsers.treesitter import grammar_version, node_text
from ossie_studio.parsers.treesitter import parse as ts_parse

_GLOBS = ["**/*.py"]
# Fonctions publiques de module et points d'entrée, par fichier (rangés par le socle).
FUNCTIONS_INDEX = "functions-python.yaml"
# 2 : provenance, réponses, autorisation et tags des points d'entrée HTTP (ticket
# 4adb0ec3) — tout est relu une fois.
_FUNCTIONS_VERSION = 2
# Constantes et énumérations de la source, et les noms que chaque fichier emploie :
# quand une constante change, les fichiers qui la nomment sont relus.
CONSTANTS_INDEX = "constants-python.yaml"
_CONSTANTS_VERSION = 1
_STATIC_DECORATORS = frozenset({"staticmethod", "classmethod"})
_ACCESSOR_DECORATORS = frozenset({"property", "cached_property", "setter", "deleter"})
_SLUG = re.compile(r"[^a-zA-Z0-9]+")

# Correspondance des types Python vers JSON Schema.
_PRIMITIVES: dict[str, dict[str, Any]] = {
    "str": {"type": "string"},
    "int": {"type": "integer"},
    "float": {"type": "number"},
    "bool": {"type": "boolean"},
    "bytes": {"type": "string", "format": "byte"},
    "Decimal": {"type": "number"},
    "complex": {"type": "string"},
    "UUID": {"type": "string", "format": "uuid"},
    # Fichier envoyé à une route FastAPI (ticket 4adb0ec3).
    "UploadFile": {"type": "string", "format": "binary"},
    "datetime": {"type": "string", "format": "date-time"},
    "date": {"type": "string", "format": "date"},
    "time": {"type": "string", "format": "time"},
    "Any": {},
    "object": {},
    "None": {"type": "null"},
    "NoneType": {"type": "null"},
}
_LIST_TYPES = frozenset(
    {
        "list",
        "List",
        "Sequence",
        "MutableSequence",
        "set",
        "Set",
        "frozenset",
        "FrozenSet",
        "MutableSet",
        "Collection",
        "Iterable",
        "tuple",
        "Tuple",
    }
)
_DICT_TYPES = frozenset(
    {"dict", "Dict", "Mapping", "MutableMapping", "OrderedDict", "DefaultDict", "defaultdict"}
)
_OPTIONAL = frozenset({"Optional"})
_UNION = frozenset({"Union"})
_LITERAL = frozenset({"Literal"})
_ANNOTATED = frozenset({"Annotated"})
_NOTREQUIRED = frozenset({"NotRequired"})
_REQUIRED = frozenset({"Required"})
_CLASSVAR = frozenset({"ClassVar"})

_ENUM_BASES = frozenset({"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"})
_MODEL_BASES = frozenset({"BaseModel"})
_TYPEDDICT_BASES = frozenset({"TypedDict"})
_NAMEDTUPLE_BASES = frozenset({"NamedTuple"})
# Bases de « cadre » : donnent le genre, pas un parent résolu en $ref.
_FRAMEWORK_BASES = (
    _ENUM_BASES
    | _MODEL_BASES
    | _TYPEDDICT_BASES
    | _NAMEDTUPLE_BASES
    | {"object", "Generic", "Protocol", "ABC", "ABCMeta"}
)
_DATACLASS_DECORATORS = frozenset({"dataclass"})
_ATTRS_DECORATORS = frozenset({"s", "attrs", "attr", "define", "mutable", "frozen", "attributes"})


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-").lower() or "objet"


def _obj_visibility(name: str) -> str:
    """Python n'a pas de modificateur d'accès : la convention du souligné fait foi.
    Une classe `_Foo` est interne au module."""
    return "internal" if name.startswith("_") else "public"


def _field_visibility(name: str) -> str:
    """Un attribut `_x` est protégé par convention ; sinon public."""
    return "protected" if name.startswith("_") else "public"


def _module_of(path: str) -> str:
    """Nom de module dérivé du chemin, pour un identifiant d'objet stable et sans
    collision entre fichiers d'une même source (Python n'a pas d'espace de noms)."""
    rel = path.replace("\\", "/").lstrip("./")
    if rel.lower().endswith(".py"):
        rel = rel[:-3]
    parts = [p for p in rel.split("/") if p]
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


# --- Représentation intermédiaire (sans nœud tree-sitter) --------------------


@dataclass
class _TypeRef:
    kind: str  # named | array | dict | union | literal | empty
    name: str = ""
    nullable: bool = False
    inner: _TypeRef | None = None
    value: _TypeRef | None = None
    options: list[_TypeRef] = field(default_factory=list)
    literals: list[Any] = field(default_factory=list)
    annotations: list[str] = field(default_factory=list)


@dataclass
class _Member:
    name: str
    type_ref: _TypeRef
    doc: str
    has_default: bool
    annotations: list[dict[str, Any]]
    constraints: dict[str, Any]
    not_required: bool = False
    required_flag: bool = False


@dataclass
class _Type:
    qualified: str
    name: str
    kind: str
    doc: str
    bases: list[str]
    decorators: list[dict[str, Any]]
    total: bool = True
    members: list[_Member] = field(default_factory=list)
    enum_members: list[dict[str, Any]] = field(default_factory=list)
    namespace: str = ""
    methods: list[_Func] = field(default_factory=list)


@dataclass
class _Param:
    name: str
    type_text: str
    type_ref: _TypeRef
    optional: bool
    default: Expr | None = None  # valeur par défaut telle qu'écrite
    metadata: tuple[Expr, ...] = ()  # arguments d'`Annotated[T, …]`


@dataclass
class _Func:
    """Une méthode ou une fonction : signature, emplacement, point d'entrée."""

    name: str
    params: list[_Param]
    returns_text: str
    result: _TypeRef | None
    static: bool
    is_async: bool
    doc: str
    decorators: list[str]
    line: int
    entry: dict[str, Any] | None = None
    file: str = ""
    calls: list[Call] = field(default_factory=list)
    bindings: dict[str, dict[str, Any]] = field(default_factory=dict)


# --- Navigation de l'arbre ---------------------------------------------------


def _text(src: bytes, node: Node | None) -> str:
    return node_text(src, node) if node is not None else ""


def _base_name(src: bytes, node: Node | None) -> str:
    """Dernier segment d'un nom (identifiant, attribut `a.b.C`, ou souscription)."""
    if node is None:
        return ""
    if node.type == "identifier":
        return _text(src, node)
    if node.type == "attribute":
        return _text(src, node.child_by_field_name("attribute"))
    if node.type in ("subscript", "generic_type"):
        target = node.child_by_field_name("value") or (
            node.named_children[0] if node.named_children else None
        )
        return _base_name(src, target) if target is not None else _text(src, node)
    return _text(src, node)


def _docstring(src: bytes, body: Node | None) -> str:
    if body is None:
        return ""
    for child in body.named_children:
        if child.type == "expression_statement" and child.named_children:
            first = child.named_children[0]
            if first.type == "string":
                content = next(
                    (c for c in first.named_children if c.type == "string_content"), None
                )
                return re.sub(r"\s+", " ", _text(src, content)).strip()
        break
    return ""


def _decorators(src: bytes, deco_nodes: list[Node]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for deco in deco_nodes:
        expr = deco.named_children[0] if deco.named_children else None
        if expr is None:
            continue
        if expr.type == "call":
            name = _base_name(src, expr.child_by_field_name("function"))
            args = _call_args_text(src, expr.child_by_field_name("arguments"))
        else:
            name = _base_name(src, expr)
            args = []
        result.append({"nom": name, "arguments": args})
    return result


def _call_args_text(src: bytes, arglist: Node | None) -> list[str]:
    if arglist is None:
        return []
    return [_text(src, c) for c in arglist.named_children]


# --- Types -------------------------------------------------------------------


def _generic_parts(node: Node) -> tuple[Node | None, list[Node]]:
    """Base et arguments d'un `generic_type`/`subscript`."""
    base = None
    params: Node | None = None
    for child in node.named_children:
        if child.type in ("type_parameter", "subscript_arguments"):
            params = child
        elif base is None:
            base = child
    args: list[Node] = []
    if params is not None:
        args = [c for c in params.named_children]
    elif node.type == "subscript":
        value = node.child_by_field_name("value")
        base = base or value
        args = [c for c in node.named_children if c is not value]
    return base, args


def _literal_value(src: bytes, node: Node) -> Any:
    kind = node.type
    if kind == "type" and node.named_children:
        return _literal_value(src, node.named_children[0])
    if kind == "string":
        content = next((c for c in node.named_children if c.type == "string_content"), None)
        return _text(src, content)
    if kind == "integer":
        try:
            return int(_text(src, node))
        except ValueError:
            return _text(src, node)
    if kind in ("true", "false"):
        return kind == "true"
    if kind == "none":
        return None
    return _text(src, node)


def _type_ref(src: bytes, node: Node | None) -> _TypeRef:
    if node is None:
        return _TypeRef("empty")
    if node.type == "type":
        inner = node.named_children[0] if node.named_children else None
        return _type_ref(src, inner)
    if node.type == "none":
        return _TypeRef("named", name="None")
    if node.type == "string":
        # Annotation en chaîne (`x: "Autre"` ou `from __future__ import annotations`).
        content = next((c for c in node.named_children if c.type == "string_content"), None)
        return _TypeRef("named", name=_text(src, content).strip())
    if node.type == "binary_operator":
        operands = _union_operands(src, node)
        return _union_ref(operands)
    if node.type in ("subscript", "generic_type"):
        base_node, arg_nodes = _generic_parts(node)
        base = _base_name(src, base_node) if base_node is not None else ""
        args = [a for a in arg_nodes if a.type not in ("comment",)]
        if base in _OPTIONAL and args:
            ref = _type_ref(src, args[0])
            ref.nullable = True
            return ref
        if base in _UNION and args:
            return _union_ref([_type_ref(src, a) for a in args])
        if base in _LITERAL:
            return _TypeRef("literal", literals=[_literal_value(src, a) for a in args])
        if base in _ANNOTATED and args:
            ref = _type_ref(src, args[0])
            ref.annotations += [_text(src, a) for a in args[1:]]
            return ref
        if base in (_NOTREQUIRED | _REQUIRED) and args:
            return _type_ref(src, args[0])
        if base in _LIST_TYPES:
            item_ref = _type_ref(src, args[0]) if args else _TypeRef("empty")
            return _TypeRef("array", inner=item_ref)
        if base in _DICT_TYPES:
            value = _type_ref(src, args[1]) if len(args) >= 2 else _TypeRef("empty")
            return _TypeRef("dict", value=value)
        if base in _CLASSVAR and args:
            return _type_ref(src, args[0])
        return _TypeRef("named", name=base)
    if node.type in ("identifier", "attribute"):
        return _TypeRef("named", name=_base_name(src, node))
    return _TypeRef("named", name=_text(src, node))


def _union_operands(src: bytes, node: Node) -> list[_TypeRef]:
    out: list[_TypeRef] = []
    for field_name in ("left", "right"):
        child = node.child_by_field_name(field_name)
        if child is None:
            continue
        if child.type == "binary_operator":
            out += _union_operands(src, child)
        else:
            out.append(_type_ref(src, child))
    return out


def _union_ref(operands: list[_TypeRef]) -> _TypeRef:
    nullable = any(o.kind == "named" and o.name in ("None", "NoneType") for o in operands)
    rest = [o for o in operands if not (o.kind == "named" and o.name in ("None", "NoneType"))]
    if not rest:
        return _TypeRef("named", name="None", nullable=nullable)
    if len(rest) == 1:
        rest[0].nullable = rest[0].nullable or nullable
        return rest[0]
    return _TypeRef("union", options=rest, nullable=nullable)


# --- Extraction --------------------------------------------------------------


def _extract_file(src: bytes, root: Node) -> list[_Type]:
    out: list[_Type] = []
    _walk(src, root, enclosing="", decorators=[], out=out)
    return out


def _walk(
    src: bytes, node: Node, *, enclosing: str, decorators: list[Node], out: list[_Type]
) -> None:
    pending: list[Node] = []
    for child in node.named_children:
        if child.type == "decorator":
            pending.append(child)
            continue
        if child.type == "decorated_definition":
            decos = [c for c in child.named_children if c.type == "decorator"]
            definition = child.child_by_field_name("definition")
            if definition is not None and definition.type == "class_definition":
                _emit_class(src, definition, enclosing=enclosing, decos=decos, out=out)
            pending = []
            continue
        if child.type == "class_definition":
            _emit_class(src, child, enclosing=enclosing, decos=pending, out=out)
            pending = []
            continue
        pending = []


def _emit_class(
    src: bytes, node: Node, *, enclosing: str, decos: list[Node], out: list[_Type]
) -> None:
    name = _text(src, node.child_by_field_name("name")) or "?"
    qualified = f"{enclosing}.{name}" if enclosing else name
    bases, total = _bases_and_total(src, node.child_by_field_name("superclasses"))
    kind = _kind_of(bases, _decorators(src, decos))
    body = node.child_by_field_name("body")
    info = _Type(
        qualified=qualified,
        name=name,
        kind=kind,
        doc=_docstring(src, body),
        bases=[b for b in bases if b not in _FRAMEWORK_BASES],
        decorators=_decorators(src, decos),
        total=total,
    )
    if kind == "enum":
        info.enum_members = _enum_members(src, body)
    else:
        info.members = _members(src, body)
    info.methods = _methods(src, body)
    out.append(info)
    if body is not None:
        deeper = f"{enclosing}.{name}" if enclosing else name
        _walk(src, body, enclosing=deeper, decorators=[], out=out)


# --- Méthodes, fonctions, points d'entrée (cartographie applicative) ---------


def _type_text(src: bytes, node: Node | None) -> str:
    return re.sub(r"\s+", " ", _text(src, node)).strip().strip("\"'")


def _annotated(src: bytes, node: Node | None) -> tuple[Node | None, list[Node]]:
    """`Annotated[T, m1, m2]` → (T, [m1, m2]) ; tout autre type → (lui-même, [])."""
    inner = node
    while inner is not None and inner.type == "type" and inner.named_children:
        inner = inner.named_children[0]
    if inner is None or inner.type not in ("subscript", "generic_type"):
        return node, []
    base, args = _generic_parts(inner)
    if base is None or base.type not in ("identifier", "attribute") or not args:
        return node, []
    if _base_name(src, base) not in _ANNOTATED:
        return node, []
    return args[0], [a for a in args[1:] if a.type != "comment"]


def _params(src: bytes, node: Node | None, *, skip_first: bool) -> list[_Param]:
    """Les paramètres (sans `self` / `cls` pour une méthode). Le type d'un
    `Annotated[T, …]` est `T` ; ses autres arguments sont gardés (`metadata`)."""
    params: list[_Param] = []
    first = True
    for param in node.named_children if node is not None else []:
        type_node: Node | None = None
        default: Node | None = None
        optional = False
        if param.type == "identifier":
            name = _text(src, param)
        elif param.type == "typed_parameter":
            ident = param.named_children[0] if param.named_children else None
            name = _text(src, ident)
            type_node = param.child_by_field_name("type")
        elif param.type in ("default_parameter", "typed_default_parameter"):
            name = _text(src, param.child_by_field_name("name"))
            type_node = param.child_by_field_name("type")
            default = param.child_by_field_name("value")
            optional = True
        elif param.type in ("list_splat_pattern", "dictionary_splat_pattern"):
            name = _text(src, param)
            optional = True
        else:
            continue
        if first and skip_first:
            first = False
            continue
        first = False
        type_node, metadata = _annotated(src, type_node)
        params.append(
            _Param(
                name,
                _type_text(src, type_node),
                _type_ref(src, type_node),
                optional,
                _expr(src, default) if default is not None else None,
                tuple(_expr(src, m) for m in metadata),
            )
        )
    return params


# --- Expressions lues sans exécuter le code (arguments, valeurs par défaut) ----------


def _string_value(src: bytes, node: Node) -> str | None:
    """Le texte d'une chaîne littérale ; None pour une f-string (interpolée)."""
    parts: list[str] = []
    for child in node.named_children:
        if child.type == "interpolation":
            return None
        if child.type in ("string_content", "escape_sequence"):
            parts.append(_text(src, child))
    return "".join(parts)


def _type_schema(src: bytes, node: Node) -> dict[str, Any]:
    return _ref_schema(_type_ref(src, node), known={})[0]


def _expr(src: bytes, node: Node) -> Expr:
    """Une expression telle qu'écrite (voir `py_entrypoints.Expr`)."""
    text = _text(src, node)
    kind = node.type
    if kind in ("type", "parenthesized_expression") and len(node.named_children) == 1:
        return _expr(src, node.named_children[0])
    if kind == "string":
        value = _string_value(src, node)
        return Expr("text", text, value=value) if value is not None else Expr("other", text)
    if kind == "concatenated_string":
        return Expr("concat", text, items=tuple(_expr(src, c) for c in node.named_children))
    if kind == "binary_operator":
        operator = _text(src, node.child_by_field_name("operator"))
        if operator == "+":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            items: list[Expr] = []
            for side in (left, right):
                if side is None:
                    continue
                part = _expr(src, side)
                items += list(part.items) if part.kind == "concat" else [part]
            return Expr("concat", text, items=tuple(items))
        if operator == "|":
            return Expr("other", text, schema=_type_schema(src, node))
        return Expr("other", text)
    if kind == "integer":
        try:
            return Expr("number", text, value=int(text.replace("_", ""), 0))
        except ValueError:
            return Expr("other", text)
    if kind in ("true", "false"):
        return Expr("bool", text, value=kind == "true")
    if kind == "none":
        return Expr("none", text)
    if kind == "ellipsis":
        return Expr("ellipsis", text)
    if kind in ("identifier", "attribute"):
        return Expr("name", text, schema=_type_schema(src, node))
    if kind in ("subscript", "generic_type"):
        return Expr("other", text, schema=_type_schema(src, node))
    if kind in ("list", "tuple", "set"):
        items = [_expr(src, c) for c in node.named_children if c.type != "comment"]
        return Expr("list", text, items=tuple(items))
    if kind == "dictionary":
        pairs: list[tuple[Expr, Expr]] = []
        for pair in node.named_children:
            key_node = pair.child_by_field_name("key")
            value_node = pair.child_by_field_name("value")
            if pair.type == "pair" and key_node is not None and value_node is not None:
                pairs.append((_expr(src, key_node), _expr(src, value_node)))
        return Expr("dict", text, pairs=tuple(pairs))
    if kind == "call":
        return Expr("call", text, call=_call(src, node))
    return Expr("other", text)


def _call(src: bytes, node: Node) -> Call:
    """`objet.attribut(…)`, `nom(…)` ou, pour un décorateur sans parenthèses, `nom`."""
    text = re.sub(r"\s+", " ", _text(src, node)).strip()
    function = node
    arguments: Node | None = None
    if node.type == "call":
        arguments = node.child_by_field_name("arguments")
        function = node.child_by_field_name("function") or node
    target, name = "", _text(src, function)
    if function.type == "attribute":
        target = _text(src, function.child_by_field_name("object"))
        name = _text(src, function.child_by_field_name("attribute"))
    positional: list[Expr] = []
    named: dict[str, Expr] = {}
    for arg in arguments.named_children if arguments is not None else []:
        if arg.type == "keyword_argument":
            key, value = arg.child_by_field_name("name"), arg.child_by_field_name("value")
            if key is not None and value is not None:
                named[_text(src, key)] = _expr(src, value)
        elif arg.type not in ("comment", "list_splat", "dictionary_splat"):
            positional.append(_expr(src, arg))
    return Call(target, name, tuple(positional), named, text)


def _parse_decorator(src: bytes, node: Node) -> Call:
    """`@objet.attribut(…)` / `@nom(…)` / `@nom`, arguments lus en expressions."""
    expr = node.named_children[0] if node.named_children else None
    return _call(src, expr) if expr is not None else Call("", "")


def _definitions(src: bytes, body: Node | None) -> list[tuple[Node, list[Call]]]:
    """Les `def` d'un bloc, avec leurs décorateurs."""
    out: list[tuple[Node, list[Call]]] = []
    for child in body.named_children if body is not None else []:
        if child.type == "function_definition":
            out.append((child, []))
        elif child.type == "decorated_definition":
            definition = child.child_by_field_name("definition")
            if definition is not None and definition.type == "function_definition":
                decos = [
                    _parse_decorator(src, d) for d in child.named_children if d.type == "decorator"
                ]
                out.append((definition, decos))
    return out


def _func(src: bytes, node: Node, decorators: list[Call], *, method: bool) -> _Func:
    names = {d.name for d in decorators if not d.target}
    static = method and bool(names & _STATIC_DECORATORS)
    returns = node.child_by_field_name("return_type")
    result = _type_ref(src, returns) if returns is not None else None
    if result is not None and result.kind == "named" and result.name == "None":
        result = None
    name_node = node.child_by_field_name("name")
    return _Func(
        name=_text(src, name_node),
        params=_params(
            src, node.child_by_field_name("parameters"), skip_first=method and not static
        ),
        returns_text=_type_text(src, returns) if result is not None else "",
        result=result,
        static=static,
        is_async=any(c.type == "async" for c in node.children),
        doc=_docstring(src, node.child_by_field_name("body")),
        decorators=[f"{d.target}.{d.name}" if d.target else d.name for d in decorators],
        line=(name_node or node).start_point[0] + 1,
        calls=list(decorators),
    )


def _methods(src: bytes, body: Node | None) -> list[_Func]:
    """Les méthodes publiques d'une classe (nom sans `_` initial, hors accesseurs)."""
    methods: list[_Func] = []
    for node, decorators in _definitions(src, body):
        name = _text(src, node.child_by_field_name("name"))
        if name.startswith("_") or {d.name for d in decorators} & _ACCESSOR_DECORATORS:
            continue
        methods.append(_func(src, node, decorators, method=True))
    return methods


def _module_assignments(root: Node) -> list[tuple[Node, Node]]:
    """Les affectations simples de niveau module (`NOM = valeur`, `NOM: T = valeur`)."""
    out: list[tuple[Node, Node]] = []
    for stmt in root.named_children:
        is_expr = stmt.type == "expression_statement" and bool(stmt.named_children)
        assign = stmt.named_children[0] if is_expr else None
        if assign is None or assign.type != "assignment":
            continue
        left, right = assign.child_by_field_name("left"), assign.child_by_field_name("right")
        if left is not None and left.type == "identifier" and right is not None:
            out.append((left, right))
    return out


def _routers(src: bytes, root: Node, scope: Scope) -> dict[str, Router]:
    """Les applications et routeurs créés au niveau du module (`router = APIRouter(…)`)."""
    found: dict[str, Router] = {}
    for left, right in _module_assignments(root):
        if right.type != "call":
            continue
        call = _call(src, right)
        router = router_from_call(Call("", call.name, call.positional, call.named), scope)
        if router is not None:
            found[_text(src, left)] = router
    return found


_FRAMEWORK_IMPORT = re.compile(r"^(fastapi|flask)\b")


def _framework_hint(src: bytes, root: Node) -> str | None:
    """Le cadre importé par le fichier (`from fastapi import …`, `import flask`) : il
    départage un routeur qui n'est pas créé dans le fichier."""
    found: set[str] = set()
    for stmt in root.named_children:
        if stmt.type == "import_from_statement":
            module = stmt.child_by_field_name("module_name")
            names = [_text(src, module)] if module is not None else []
        elif stmt.type == "import_statement":
            names = [_text(src, c) for c in stmt.named_children]
        else:
            continue
        for text in names:
            match = _FRAMEWORK_IMPORT.match(text)
            if match:
                found.add(match.group(1))
    return found.pop() if len(found) == 1 else None


def _framework(decorator: Call, router: Router | None, hint: str | None) -> str:
    if router is not None and router.framework is not None:
        return router.framework
    if hint is not None:
        return hint
    return FLASK if decorator.name == "route" else FASTAPI


def _function_view(fn: _Func) -> Function:
    """Ce que le contrat HTTP lit d'une fonction."""
    params: list[Param] = []
    for param in fn.params:
        ref = param.type_ref
        if ref.kind == "array" and ref.inner is not None:
            names: tuple[str, ...] = (ref.inner.name,)
        elif ref.kind == "union":
            names = tuple(o.name if o.kind == "named" else "" for o in ref.options)
        else:
            names = (ref.name,) if ref.kind == "named" else ()
        params.append(
            Param(param.name, ref.kind, names, param.type_text, param.default, param.metadata)
        )
    result = fn.result
    return Function(
        params=tuple(params),
        decorators=tuple(fn.calls),
        returns_text=fn.returns_text,
        returns_name=result.name if result is not None and result.kind == "named" else "",
        returns_schema=_ref_schema(result, known={})[0] if result is not None else None,
    )


def file_functions(
    path: str, raw: bytes, constants: Constants = NO_CONSTANTS
) -> list[dict[str, Any]]:
    """Les fonctions publiques de niveau module et les points d'entrée d'un fichier,
    au format de raw (une entrée par verbe pour une route à plusieurs verbes). Un point
    d'entrée HTTP porte sa provenance, ses réponses, son autorisation et ses tags
    (`py_http`, ticket 4adb0ec3), lus avec les constantes de la source."""
    root = ts_parse("python", raw).root_node
    scope = Scope(constants, _module_of(path))
    routers = _routers(raw, root, scope)
    hint = _framework_hint(raw, root)
    out: list[dict[str, Any]] = []
    for node, decorators in _definitions(raw, root):
        fn = _func(raw, node, decorators, method=False)
        fn.file = path
        view = _function_view(fn)
        points: list[tuple[dict[str, Any], dict[str, dict[str, Any]]]] = []
        for decorator in decorators:
            found = entry_points(decorator, routers, scope)
            if not found or found[0].get("kind") != "http":
                points += [(p, {}) for p in found]
                continue
            router = routers.get(decorator.target)
            contract = http_contract(
                decorator,
                router,
                view,
                framework=_framework(decorator, router, hint),
                route=found[0].get("route"),
                scope=scope,
            )
            points += [({**p, **contract.entry}, contract.bindings) for p in found]
        if not points and fn.name.startswith("_"):
            continue
        # Tâche Celery liée (`bind=True`) : le premier paramètre est la tâche elle-même.
        bound = any(
            d.name in ("task", "shared_task")
            and (b := d.named.get("bind")) is not None
            and b.kind == "bool"
            and b.value is True
            for d in decorators
        )
        if bound:
            fn.params = fn.params[1:]
        targets: list[tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]] = list(points) or [
            (None, {})
        ]
        for point, bindings in targets:
            fn.entry = point
            fn.bindings = bindings
            out.append(_function_entry(fn, known={}))
    return out


def _function_entry(fn: _Func, *, known: dict[str, str]) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": fn.name, "visibility": "public"}
    if fn.static:
        entry["static"] = True
    if fn.is_async:
        entry["async"] = True
    if fn.params:
        entry["parameters"] = []
        for param in fn.params:
            item: dict[str, Any] = {"name": param.name}
            if param.type_text:
                item["type"] = param.type_text
                item["schema"] = _ref_schema(param.type_ref, known=known)[0]
            binding = fn.bindings.get(param.name, {})
            item.update(binding)
            # Paramètre HTTP : facultatif exactement quand l'appelant peut l'omettre
            # (`= Query(...)` a une valeur par défaut en Python, mais il est exigé).
            http = binding.get("in") not in (None, "none")
            if not binding.get("required") if http else param.optional:
                item["optional"] = True
            entry["parameters"].append(item)
    if fn.result is not None:
        entry["returns"] = {
            "type": fn.returns_text,
            "schema": _ref_schema(fn.result, known=known)[0],
        }
    if fn.doc:
        entry["description"] = fn.doc
    if fn.decorators:
        entry["annotations"] = fn.decorators
    if fn.file:
        entry["source"] = {"file": fn.file, "line": fn.line}
    if fn.entry:
        entry["entryPoint"] = dict(fn.entry)
    return entry


# --- Constantes de la source (index `constants-python.yaml`) --------------------------------


def _constant_value(src: bytes, node: Node) -> str | int | None:
    """La valeur d'une constante littérale (texte, nombre, textes juxtaposés)."""
    value = Scope().value(_expr(src, node))
    return None if isinstance(value, bool) else value


def _class_constants(
    src: bytes, node: Node, prefix: str, constants: dict[str, str | int], enums: list[str]
) -> None:
    """Les attributs littéraux d'une classe (`ADMIN = "admin"`, membres d'énumération),
    et ceux de ses classes internes."""
    name = _text(src, node.child_by_field_name("name"))
    qualified = f"{prefix}.{name}" if prefix else name
    bases, _ = _bases_and_total(src, node.child_by_field_name("superclasses"))
    if set(bases) & _ENUM_BASES:
        enums.append(qualified)
    body = node.child_by_field_name("body")
    for stmt in body.named_children if body is not None else []:
        inner = stmt
        if stmt.type == "decorated_definition":
            inner = stmt.child_by_field_name("definition") or stmt
        if inner.type == "class_definition":
            _class_constants(src, inner, qualified, constants, enums)
            continue
        assign = stmt.named_children[0] if stmt.type == "expression_statement" else None
        if assign is None or assign.type != "assignment":
            continue
        left, right = assign.child_by_field_name("left"), assign.child_by_field_name("right")
        if left is not None and left.type == "identifier" and right is not None:
            value = _constant_value(src, right)
            if value is not None:
                constants[f"{qualified}.{_text(src, left)}"] = value


def _uses(src: bytes, root: Node) -> set[str]:
    """Les noms qu'un fichier emploie là où une constante ou une énumération change ce
    qu'on lit : décorateurs, paramètres des fonctions, appels de niveau module
    (`APIRouter(prefix=…)`). Un nom pointé compte par chacun de ses segments."""
    found: set[str] = set()

    def collect(node: Node) -> None:
        if node.type == "identifier":
            found.add(_text(src, node))
        for child in node.named_children:
            collect(child)

    def walk(node: Node) -> None:
        if node.type in ("decorator", "parameters"):
            collect(node)
            return
        for child in node.named_children:
            walk(child)

    walk(root)
    for _left, right in _module_assignments(root):
        if right.type == "call":
            collect(right)
    return found


def _file_constants(path: str, src: bytes) -> dict[str, Any]:
    """L'entrée d'un fichier dans l'index des constantes."""
    root = ts_parse("python", src).root_node
    module = _module_of(path)
    constants: dict[str, str | int] = {}
    enums: list[str] = []
    for left, right in _module_assignments(root):
        value = _constant_value(src, right)
        if value is not None:
            constants[f"{module}.{_text(src, left)}" if module else _text(src, left)] = value
    for stmt in root.named_children:
        inner = stmt
        if stmt.type == "decorated_definition":
            inner = stmt.child_by_field_name("definition") or stmt
        if inner.type == "class_definition":
            _class_constants(src, inner, module, constants, enums)
    entry: dict[str, Any] = {}
    if constants:
        entry["constants"] = constants
    if enums:
        entry["enums"] = sorted(enums)
    uses = sorted(_uses(src, root))
    if uses:
        entry["uses"] = uses
    return entry


def _load_index(text: str | None, version: int) -> dict[str, Any]:
    if not text:
        return {}
    try:
        data = load_schema(text)
    except SchemaReadError:
        return {}
    if isinstance(data, dict) and data.get("version") == version:
        files = data.get("files")
        return files if isinstance(files, dict) else {}
    return {}


def _table(entries: dict[str, Any]) -> Constants:
    values: dict[str, str | int] = {}
    enums: list[str] = []
    for entry in entries.values():
        if isinstance(entry, dict):
            values.update(entry.get("constants") or {})
            enums += entry.get("enums") or []
    return Constants(values, enums)


@dataclass
class _ConstantsRun:
    """L'index des constantes d'un passage : son texte, la table de la source, et les
    fichiers inchangés à relire parce qu'une constante ou une énumération qu'ils
    nomment a changé."""

    text: str
    table: Constants
    stale: set[str]


def _constants_index(
    previous_text: str | None, files: dict[str, bytes], crcs: dict[str, str], force: bool
) -> _ConstantsRun:
    """L'index `constants-python.yaml` : par fichier, son empreinte, ses constantes, ses
    énumérations et les noms qu'il emploie. Un fichier inchangé reprend son entrée sans
    relecture ; un fichier est à relire s'il emploie le nom final d'une constante dont
    la valeur change, ou d'une énumération qui apparaît ou disparaît."""
    previous = _load_index(previous_text, _CONSTANTS_VERSION)
    entries: dict[str, Any] = {}
    for path in sorted(files):
        old = previous.get(path)
        if not force and isinstance(old, dict) and old.get("checksum") == crcs.get(path):
            entries[path] = old
            continue
        entries[path] = {"checksum": crcs.get(path, ""), **_file_constants(path, files[path])}
    before, after = _table(previous), _table(entries)
    changed = {
        name.rsplit(".", 1)[-1]
        for name in set(before.values) | set(after.values)
        if before.values.get(name) != after.values.get(name)
    }
    changed |= {name.rsplit(".", 1)[-1] for name in before.enums ^ after.enums}
    stale = {
        path for path, entry in entries.items() if changed.intersection(entry.get("uses") or [])
    }
    text = dump_schema({"language": "python", "version": _CONSTANTS_VERSION, "files": entries})
    return _ConstantsRun(text=text, table=after, stale=stale)


def _functions_index(
    previous_text: str | None,
    files: dict[str, bytes],
    crcs: dict[str, str],
    force: bool,
    *,
    table: Constants = NO_CONSTANTS,
    stale: set[str] | frozenset[str] = frozenset(),
) -> str:
    """L'index `functions-python.yaml` : par fichier, son empreinte et ses
    fonctions. Un fichier inchangé reprend son entrée, sauf s'il emploie une constante
    qui a changé (`stale`)."""
    previous = _load_index(previous_text, _FUNCTIONS_VERSION)
    entries: dict[str, Any] = {}
    for path in sorted(files):
        old = previous.get(path)
        if (
            not force
            and path not in stale
            and isinstance(old, dict)
            and old.get("checksum") == crcs.get(path)
        ):
            entries[path] = old
            continue
        functions = file_functions(path, files[path], table)
        if functions:
            entries[path] = {"checksum": crcs.get(path, ""), "functions": functions}
    return dump_schema({"language": "python", "version": _FUNCTIONS_VERSION, "files": entries})


def _bases_and_total(src: bytes, superclasses: Node | None) -> tuple[list[str], bool]:
    if superclasses is None:
        return [], True
    bases: list[str] = []
    total = True
    for child in superclasses.named_children:
        if child.type == "keyword_argument":
            kw = _text(src, child.child_by_field_name("name"))
            val = _text(src, child.child_by_field_name("value"))
            if kw == "total" and val == "False":
                total = False
            continue
        if child.type == "comment":
            continue
        bases.append(_base_name(src, child))
    return bases, total


def _kind_of(bases: list[str], decorators: list[dict[str, Any]]) -> str:
    if any(b in _ENUM_BASES for b in bases):
        return "enum"
    if any(b in _MODEL_BASES for b in bases):
        return "model"
    if any(b in _TYPEDDICT_BASES for b in bases):
        return "typeddict"
    if any(b in _NAMEDTUPLE_BASES for b in bases):
        return "namedtuple"
    names = {d["nom"] for d in decorators}
    if names & _DATACLASS_DECORATORS:
        return "dataclass"
    if names & _ATTRS_DECORATORS:
        return "attrs"
    return "class"


def _enum_members(src: bytes, body: Node | None) -> list[dict[str, Any]]:
    if body is None:
        return []
    members: list[dict[str, Any]] = []
    for stmt in body.named_children:
        if stmt.type != "expression_statement" or not stmt.named_children:
            continue
        assign = stmt.named_children[0]
        if assign.type != "assignment":
            continue
        left = assign.child_by_field_name("left")
        if left is None or left.type != "identifier":
            continue
        name = _text(src, left)
        if name.startswith("__") or assign.child_by_field_name("type") is not None:
            continue
        right = assign.child_by_field_name("right")
        # `auto()` ou une expression restent en texte : on ne les évalue pas.
        value = literal_value(_text(src, right)) if right is not None else None
        members.append(enum_member(name, value, _attribute_docstring(src, stmt)))
    return members


def _attribute_docstring(src: bytes, stmt: Node) -> str:
    """La chaîne qui suit immédiatement une affectation (docstring d'attribut,
    convention lue par Sphinx et les éditeurs) : la description du membre."""
    following = stmt.next_named_sibling
    if following is None or following.type != "expression_statement":
        return ""
    first = following.named_children[0] if following.named_children else None
    if first is None or first.type != "string":
        return ""
    content = next((c for c in first.named_children if c.type == "string_content"), None)
    return re.sub(r"\s+", " ", _text(src, content)).strip()


def _members(src: bytes, body: Node | None) -> list[_Member]:
    if body is None:
        return []
    members: list[_Member] = []
    for stmt in body.named_children:
        if stmt.type != "expression_statement" or not stmt.named_children:
            continue
        assign = stmt.named_children[0]
        if assign.type != "assignment":
            continue
        type_node = assign.child_by_field_name("type")
        left = assign.child_by_field_name("left")
        if type_node is None or left is None or left.type != "identifier":
            continue  # non annoté → ignoré (attribut de classe simple, pas un champ)
        name = _text(src, left)
        if name.startswith("__"):
            continue
        raw_inner = type_node.named_children[0] if type_node.named_children else None
        if raw_inner is not None and raw_inner.type in ("subscript", "generic_type"):
            base_node, _ = _generic_parts(raw_inner)
            if base_node is not None and _base_name(src, base_node) in _CLASSVAR:
                continue  # ClassVar : variable de classe, pas un champ d'instance
        not_required = bool(
            raw_inner is not None
            and raw_inner.type in ("subscript", "generic_type")
            and _subscript_base(src, raw_inner) in _NOTREQUIRED
        )
        required_flag = bool(
            raw_inner is not None
            and raw_inner.type in ("subscript", "generic_type")
            and _subscript_base(src, raw_inner) in _REQUIRED
        )
        type_ref = _type_ref(src, type_node)
        right = assign.child_by_field_name("right")
        has_default = right is not None
        constraints: dict[str, Any] = {}
        if right is not None and right.type == "call":
            has_default, constraints = _field_call(src, right)
        members.append(
            _Member(
                name=name,
                type_ref=type_ref,
                doc="",
                has_default=has_default,
                annotations=[{"nom": a} for a in type_ref.annotations],
                constraints=constraints,
                not_required=not_required,
                required_flag=required_flag,
            )
        )
    return members


def _subscript_base(src: bytes, node: Node) -> str:
    base_node, _ = _generic_parts(node)
    return _base_name(src, base_node) if base_node is not None else ""


_FIELD_FUNCS = frozenset({"Field", "field", "ib", "attrib"})
_FIELD_KEYS = {
    "max_length": "maxLength",
    "min_length": "minLength",
    "ge": "minimum",
    "le": "maximum",
    "gt": "exclusiveMinimum",
    "lt": "exclusiveMaximum",
    "pattern": "pattern",
    "regex": "pattern",
    "description": "description",
    "alias": "x-alias",
}


def _field_call(src: bytes, call: Node) -> tuple[bool, dict[str, Any]]:
    """Lit un appel `Field(...)`/`field(...)`/`attr.ib(...)` : valeur par défaut et
    contraintes. `Field(...)` (ellipsis seule) reste obligatoire."""
    func = _base_name(src, call.child_by_field_name("function"))
    if func not in _FIELD_FUNCS:
        return True, {}
    arglist = call.child_by_field_name("arguments")
    has_default = False
    constraints: dict[str, Any] = {}
    if arglist is None:
        return True, {}
    for arg in arglist.named_children:
        if arg.type == "ellipsis":
            continue
        if arg.type == "keyword_argument":
            key = _text(src, arg.child_by_field_name("name"))
            value = arg.child_by_field_name("value")
            if key in ("default", "default_factory"):
                has_default = True
            elif key in _FIELD_KEYS and value is not None:
                constraints[_FIELD_KEYS[key]] = _literal_value(src, value)
            continue
        # Premier argument positionnel non-ellipsis → valeur par défaut.
        has_default = True
    return has_default, constraints


# --- Construction du schéma --------------------------------------------------


def _ref_schema(ref: _TypeRef, *, known: dict[str, str]) -> tuple[dict[str, Any], bool]:
    """(schéma, nullable)."""
    if ref.kind == "empty":
        return {}, ref.nullable
    if ref.kind == "array":
        inner, _ = _ref_schema(ref.inner or _TypeRef("empty"), known=known)
        return {"type": "array", "items": inner}, ref.nullable
    if ref.kind == "dict":
        value, _ = _ref_schema(ref.value or _TypeRef("empty"), known=known)
        return {"type": "object", "additionalProperties": value}, ref.nullable
    if ref.kind == "literal":
        return {"enum": list(ref.literals)}, ref.nullable
    if ref.kind == "union":
        options = [_ref_schema(o, known=known)[0] for o in ref.options]
        return {"oneOf": options}, ref.nullable
    name = ref.name
    if name in _PRIMITIVES:
        return dict(_PRIMITIVES[name]), ref.nullable
    if name in known:
        return {"$ref": schema_file(_slug(known[name]))}, ref.nullable
    return {"x-unresolved-type": name}, ref.nullable


def _member_schema(member: _Member, *, known: dict[str, str]) -> tuple[dict[str, Any], bool]:
    schema, nullable = _ref_schema(member.type_ref, known=known)
    schema = dict(schema)
    schema["x-visibility"] = _field_visibility(member.name)
    if member.doc:
        schema["description"] = member.doc
    schema.update(member.constraints)
    if member.annotations:
        schema["x-annotations"] = member.annotations
    if member.required_flag:
        required = True
    elif member.not_required or nullable or member.has_default:
        required = False
    else:
        required = True
    return schema, required


def _build_schema(info: _Type, *, total: bool, known: dict[str, str]) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "$id": schema_file(_slug(info.qualified)),
        "title": info.name,
        "x-language": "python",
        "x-kind": info.kind,
        "x-visibility": _obj_visibility(info.name),
    }
    # Espace de noms d'origine (namespace C#, paquet Java/Kotlin, module TS/Python),
    # affiché tel quel par l'explorateur raw : le `$id`, slugifié, ne le rend pas.
    if info.namespace:
        schema["x-namespace"] = info.namespace
    if info.doc:
        schema["description"] = info.doc
    if info.decorators:
        schema["x-annotations"] = info.decorators
    if info.kind == "enum":
        schema["enum"] = [m["name"] for m in info.enum_members]
        if info.enum_members:
            schema[ENUM_MEMBERS_KEY] = info.enum_members
        return schema

    schema["type"] = "object"
    properties: dict[str, Any] = {}
    required: list[str] = []
    for member in info.members:
        if not member.name:
            continue
        prop, is_required = _member_schema(member, known=known)
        properties[member.name] = prop
        if is_required and total:
            required.append(member.name)
        elif is_required and not total and member.required_flag:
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


class PythonParser:
    """Parseur Python fondé sur tree-sitter. N'exécute ni n'importe jamais le code."""

    id = "python"
    cible = CIBLE_RAW
    label = "Python"
    # 1.2 : méthodes, fonctions et points d'entrée (cartographie applicative).
    # 1.3 : membres des enums (`x-enum-members`, ticket a972e813), relus une fois.
    # 1.4 : contrat HTTP des points d'entrée et index des constantes (ticket 4adb0ec3).
    version = f"1.4-ts{grammar_version('python')}"

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        result = schema_plugin_run(context, self)
        crcs = {row.path: row.crc for row in context.files}
        previous_constants = context.raw.read_index(CONSTANTS_INDEX)
        constants = _constants_index(previous_constants, context.contents, crcs, context.force)
        if constants.text != previous_constants:
            result.writes.append(OutputAction(path=CONSTANTS_INDEX, content=constants.text))
        # Fonctions de module et points d'entrée : l'index du plugin, par fichier ;
        # le socle les range dans le `.extend.yaml` de leur module.
        previous = context.raw.read_index(FUNCTIONS_INDEX)
        text = _functions_index(
            previous,
            context.contents,
            crcs,
            context.force,
            table=constants.table,
            stale=constants.stale,
        )
        if text != previous:
            result.writes.append(OutputAction(path=FUNCTIONS_INDEX, content=text))
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        collected: list[tuple[str, _Type, bool]] = []
        sources: dict[str, set[str]] = {}
        merged: dict[str, _Type] = {}
        totals: dict[str, bool] = {}
        for path, raw in sorted(files.items()):
            module = _module_of(path)
            try:
                tree = ts_parse("python", raw)
            except Exception as exc:  # pragma: no cover - tree-sitter ne lève pas
                raise ParserError("syntax") from exc
            for info in _extract_file(raw, tree.root_node):
                for method in info.methods:
                    method.file = path
                qualified = f"{module}.{info.qualified}" if module else info.qualified
                info.qualified = qualified
                info.namespace = module
                if qualified not in merged:
                    merged[qualified] = info
                    totals[qualified] = info.total
                    collected.append((qualified, info, info.total))
                sources.setdefault(qualified, set()).add(path)
        known: dict[str, str] = {}
        for qualified, info, _ in collected:
            known.setdefault(info.name, qualified)
            known[qualified] = qualified
        objects: list[ParsedObject] = []
        for qualified, info, total in sorted(collected, key=lambda t: t[0]):
            public = bool(info.methods) and _obj_visibility(info.name) == "public"
            if info.kind != "enum" and not info.members and not public:
                continue  # ni attribut annoté, ni méthode publique → pas de schéma
            methods = {"methods": [_function_entry(m, known=known) for m in info.methods]}
            objects.append(
                ParsedObject(
                    key=_slug(qualified),
                    sources=sorted(sources[qualified]),
                    schema=dump_schema(_build_schema(info, total=total, known=known)),
                    extend=dump_functions(methods) if public else None,
                )
            )
        return objects
