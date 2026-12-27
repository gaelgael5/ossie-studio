"""Parseur `typescript` : lit les fichiers `.ts` et `.tsx` (hors `.d.ts` par
défaut) et produit un schéma par **interface**, **alias de type objet**
(`type X = { … }`), **classe** et **enum**.

Analyse **syntaxique** (tree-sitter), jamais d'exécution du code lu. Un type venu
d'un autre fichier ou d'un paquet (`node_modules`) devient `x-unresolved-type` ;
la résolution croisée viendra du service de recherche de schéma commun. Les
références au sein du même groupe de fichiers sont résolues en `$ref` ; un alias
de type non objet du même groupe est résolu et inliné.

Cartographie applicative (ticket f619f4a7) : les méthodes des classes exportées
(jamais `private` ni `#privées`) vont dans leur `<clé>.extend.yaml`, avec leurs
points d'entrée NestJS ; les fonctions exportées et les routes Express sont notées
par fichier dans l'index `functions-typescript.yaml`, que le socle range dans le
`.extend.yaml` du module (`parsers.ts_entrypoints`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

import structlog
from tree_sitter import Node

from ossie_studio import linear_re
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
from ossie_studio.parsers.treesitter import grammar_version, node_text
from ossie_studio.parsers.treesitter import parse as ts_parse
from ossie_studio.parsers.ts_entrypoints import (
    ROUTER_FACTORIES,
    Decorator,
    is_router,
    nest_entry_point,
    router_entry_point,
)

_GLOBS = ["**/*.ts", "**/*.tsx"]
log = structlog.get_logger(__name__)
# Fonctions exportées et routes Express, par fichier d'origine (rangées par le socle).
FUNCTIONS_INDEX = "functions-typescript.yaml"
_FUNCTIONS_VERSION = 1
_WRAPPERS = frozenset({"Promise", "Observable", "PromiseLike"})
_SLUG = re.compile(r"[^a-zA-Z0-9]+")

_PREDEFINED: dict[str, dict[str, Any]] = {
    "string": {"type": "string"},
    "number": {"type": "number"},
    "boolean": {"type": "boolean"},
    "bigint": {"type": "integer"},
    "symbol": {"type": "string"},
    "any": {},
    "unknown": {},
    "object": {"type": "object"},
    "void": {"type": "null"},
    "never": {},
}
# Types nommés avec une correspondance publiée (sinon résolus en $ref ou x-unresolved).
_NAMED_PRIMITIVES: dict[str, dict[str, Any]] = {
    "Date": {"type": "string", "format": "date-time"},
}
_ARRAY_GENERICS = frozenset({"Array", "ReadonlyArray"})
_DICT_GENERICS = frozenset({"Record", "Map", "ReadonlyMap", "WeakMap"})
# Types utilitaires : non résolus, notés tels quels.
_UTILITY_GENERICS = frozenset(
    {
        "Partial",
        "Required",
        "Readonly",
        "Pick",
        "Omit",
        "Exclude",
        "Extract",
        "NonNullable",
        "Parameters",
        "ReturnType",
        "InstanceType",
        "Awaited",
    }
)


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-").lower() or "objet"


def _module_of(path: str) -> str:
    rel = path.replace("\\", "/").lstrip("./")
    for ext in (".d.ts", ".tsx", ".ts"):
        if rel.lower().endswith(ext):  # `X.Ts` aussi (ticket ae2183f4)
            rel = rel[: -len(ext)]
            break
    parts = [p for p in rel.split("/") if p]
    if parts and parts[-1] in ("index",):
        parts.pop()
    return ".".join(parts)


# --- Représentation intermédiaire --------------------------------------------


@dataclass
class _TypeRef:
    kind: str  # named | predefined | array | dict | tuple | union | intersection
    #            | enum | object | unresolved | empty | null | undefined
    name: str = ""
    predef: dict[str, Any] = field(default_factory=dict)
    inner: _TypeRef | None = None
    value: _TypeRef | None = None
    options: list[_TypeRef] = field(default_factory=list)
    literals: list[Any] = field(default_factory=list)
    props: list[_Prop] = field(default_factory=list)
    expr: str = ""
    nullable: bool = False
    optional: bool = False
    # Arguments d'un type nommé écrit `Nom<A, B>` : lus seulement pour un alias
    # générique du groupe, où ils remplacent ses paramètres (`_substitute`).
    args: list[_TypeRef] = field(default_factory=list)


@dataclass
class _Prop:
    name: str
    type_ref: _TypeRef
    optional: bool
    visibility: str
    doc: str
    decorators: list[dict[str, Any]]


@dataclass
class _Decl:
    qualified: str
    name: str
    kind: str  # interface | type | class | enum
    visibility: str
    doc: str
    props: list[_Prop]
    bases: list[str]
    decorators: list[dict[str, Any]]
    enum_values: list[Any] = field(default_factory=list)
    enum_members: list[dict[str, Any]] = field(default_factory=list)
    alias_ref: _TypeRef | None = None  # alias de type non objet (résolution inline)
    namespace: str = ""
    methods: list[_Func] = field(default_factory=list)
    alias_params: list[str] = field(default_factory=list)  # `T` de `type X<T> = …`
    scope: str = ""  # namespaces englobants (`Api`, `A.B`), "" au premier niveau
    # `T` de `interface X<T>`, `type X<T> = { … }`, `class X<T>` : un type nommé ainsi
    # dans la déclaration est son paramètre, pas un type à résoudre (ticket e200c3db).
    generics: list[str] = field(default_factory=list)


@dataclass
class _Param:
    name: str
    type_text: str
    type_ref: _TypeRef
    optional: bool


@dataclass
class _Func:
    """Une méthode ou une fonction : signature, emplacement, point d'entrée."""

    name: str
    visibility: str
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


# --- Navigation --------------------------------------------------------------


def _text(src: bytes, node: Node | None) -> str:
    return node_text(src, node) if node is not None else ""


def _jsdoc(src: bytes, node: Node) -> str:
    prev = node.prev_sibling
    # Une déclaration exportée ou ambiante est enveloppée (`export`, `declare`,
    # voire les deux) : le JSDoc précède l'enveloppe la plus extérieure.
    holder = node
    while (
        (prev is None or prev.type != "comment")
        and holder.parent is not None
        and holder.parent.type in ("export_statement", "ambient_declaration")
    ):
        holder = holder.parent
        prev = holder.prev_sibling
    return _comment_doc(src, prev)


def _comment_doc(src: bytes, prev: Node | None) -> str:
    """Le texte d'un commentaire JSDoc (`/** … */`), "" sinon."""
    if prev is not None and prev.type == "comment":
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


def _decorators(src: bytes, node: Node) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for child in node.named_children:
        if child.type != "decorator":
            continue
        expr = child.named_children[0] if child.named_children else None
        if expr is None:
            continue
        if expr.type == "call_expression":
            name = _text(src, expr.child_by_field_name("function"))
            arg_node = expr.child_by_field_name("arguments")
            args = [_text(src, a) for a in arg_node.named_children] if arg_node else []
        else:
            name = _text(src, expr)
            args = []
        result.append({"nom": name.rsplit(".", 1)[-1], "arguments": args})
    return result


def _has_question(node: Node) -> bool:
    return any(c.type == "?" for c in node.children)


# --- Types -------------------------------------------------------------------


def _literal_of(src: bytes, node: Node | None) -> Any:
    if node is None:
        return ""
    if node.type == "literal_type" and node.named_children:
        return _literal_of(src, node.named_children[0])
    if node.type == "string":
        content = next((c for c in node.named_children if c.type == "string_fragment"), None)
        return _text(src, content) if content is not None else _text(src, node).strip("'\"`")
    if node.type == "number":
        text = _text(src, node)
        try:
            return int(text)
        except ValueError:
            try:
                return float(text)
            except ValueError:
                return text
    if node.type in ("true", "false"):
        return node.type == "true"
    if node.type == "null":
        return None
    return _text(src, node)


def _type_ref(src: bytes, node: Node | None) -> _TypeRef:
    if node is None:
        return _TypeRef("empty")
    kind = node.type
    if kind == "type_annotation":
        inner = node.named_children[0] if node.named_children else None
        return _type_ref(src, inner)
    if kind == "parenthesized_type":
        inner = node.named_children[0] if node.named_children else None
        return _type_ref(src, inner)
    if kind == "predefined_type":
        name = _text(src, node)
        if name == "null":
            return _TypeRef("null")
        if name == "undefined":
            return _TypeRef("undefined")
        return _TypeRef("predefined", predef=dict(_PREDEFINED.get(name, {})))
    if kind in ("type_identifier", "identifier"):
        name = _text(src, node)
        if name == "undefined":
            return _TypeRef("undefined")
        return _TypeRef("named", name=name)
    if kind == "literal_type":
        child = node.named_children[0] if node.named_children else None
        if child is not None and child.type == "null":
            return _TypeRef("null")
        # La grammaire rend `undefined` dans un type comme un littéral. Reconnu au
        # genre du nœud, jamais au texte : `'undefined'` écrit en chaîne est une
        # valeur et doit le rester (ticket 5639625a).
        if child is not None and child.type == "undefined":
            return _TypeRef("undefined")
        return _TypeRef("enum", literals=[_literal_of(src, node)])
    if kind == "readonly_type":
        # `readonly string[]` : le modificateur interdit d'écrire, il ne change pas
        # la forme de la donnée (ticket 5639625a).
        inner = node.named_children[0] if node.named_children else None
        return _type_ref(src, inner)
    if kind == "array_type":
        inner = node.named_children[0] if node.named_children else None
        return _TypeRef("array", inner=_type_ref(src, inner))
    if kind == "tuple_type":
        return _TypeRef("tuple", options=[_type_ref(src, c) for c in node.named_children])
    if kind == "union_type":
        return _union_chain(src, node)
    if kind == "intersection_type":
        return _TypeRef("intersection", options=[_type_ref(src, c) for c in node.named_children])
    if kind == "object_type":
        return _TypeRef("object", props=_object_props(src, node))
    if kind == "generic_type":
        return _generic_ref(src, node)
    return _TypeRef("unresolved", expr=re.sub(r"\s+", " ", _text(src, node)).strip())


def _generic_ref(src: bytes, node: Node) -> _TypeRef:
    name_node = node.child_by_field_name("name")
    base = _text(src, name_node).rsplit(".", 1)[-1]
    args_node = node.child_by_field_name("type_arguments")
    args = [c for c in (args_node.named_children if args_node else [])]
    if base in _ARRAY_GENERICS and args:
        return _TypeRef("array", inner=_type_ref(src, args[0]))
    if base in _DICT_GENERICS and len(args) >= 2:
        return _TypeRef("dict", value=_type_ref(src, args[1]))
    written = re.sub(r"\s+", " ", _text(src, node)).strip()
    if base in _UTILITY_GENERICS:
        return _TypeRef("unresolved", expr=written)
    return _TypeRef("named", name=base, args=[_type_ref(src, a) for a in args], expr=written)


def _union_chain(src: bytes, node: Node) -> _TypeRef:
    """L'union `node`, lue sans s'appeler elle-même à chaque valeur.

    La grammaire rend `a | b | c` en unions emboîtées à gauche (`(a | b) | c`). Les
    lire en descendant d'un appel par niveau arrêtait Python vers mille valeurs, et
    le fichier entier n'était pas lu (ticket 6c071dc5). La branche gauche est donc
    suivie jusqu'à la première valeur, puis les niveaux sont réduits du plus profond au
    plus haut, chacun comme avant par `_union_ref` : le résultat ne change pas."""
    chain = [node]
    while chain[-1].named_children and chain[-1].named_children[0].type == "union_type":
        chain.append(chain[-1].named_children[0])
    reduced: _TypeRef | None = None
    for level in reversed(chain):
        operands = [_type_ref(src, c) for c in level.named_children[reduced is not None :]]
        reduced = _union_ref(operands if reduced is None else [reduced, *operands], owned=True)
    assert reduced is not None
    return reduced


def _union_ref(operands: list[_TypeRef], *, owned: bool = False) -> _TypeRef:
    # Une union de trois types arrive en unions emboîtées à gauche
    # (`(A | null) | B`) : l'opérande interne, déjà réduit, ne porte plus son
    # `null` ni son `undefined` que dans ses marqueurs. Ils sont remontés et
    # l'union interne mise à plat ; sans cela un `null` qui n'est pas écrit en
    # dernier se perd et le champ sort obligatoire (ticket 5639625a).
    #
    # `owned` : le premier opérande n'appartient qu'à l'appelant (le niveau inférieur
    # d'une chaîne d'unions, `_union_chain`). Ses listes sont reprises et allongées au
    # lieu d'être recopiées : sans cela, une union de n valeurs recopie n fois ce qui
    # précède, et son temps suit le carré de n.
    nullable = any(o.kind == "null" or o.nullable for o in operands)
    optional = any(o.kind == "undefined" or o.optional for o in operands)
    first = operands[0] if operands else None
    rest: list[_TypeRef] = []
    for o in operands:
        if o.kind not in ("null", "undefined"):
            if o.kind == "union" and owned and o is first:
                rest = o.options
            else:
                rest += o.options if o.kind == "union" else [o]
    if rest and all(o.kind == "enum" for o in rest):
        literals: list[Any] = []
        for o in rest:
            if owned and o is first and not literals:
                literals = o.literals
            else:
                literals += o.literals
        return _TypeRef("enum", literals=literals, nullable=nullable, optional=optional)
    if not rest:
        return _TypeRef("null", optional=optional)
    if len(rest) == 1:
        base = rest[0]
        base.nullable = base.nullable or nullable
        base.optional = base.optional or optional
        return base
    return _TypeRef("union", options=rest, nullable=nullable, optional=optional)


def _object_props(src: bytes, body: Node) -> list[_Prop]:
    props: list[_Prop] = []
    for sig in body.named_children:
        if sig.type == "property_signature":
            name = _member_name(src, sig.child_by_field_name("name"))
            if not name:
                continue
            props.append(
                _Prop(
                    name=name,
                    type_ref=_type_ref(src, sig.child_by_field_name("type")),
                    optional=_has_question(sig),
                    visibility="public",
                    doc=_jsdoc(src, sig),
                    decorators=[],
                )
            )
        elif sig.type == "index_signature":
            props.append(
                _Prop(
                    name="[index]",
                    type_ref=_type_ref(src, sig.child_by_field_name("type")),
                    optional=True,
                    visibility="public",
                    doc="",
                    decorators=[],
                )
            )
    return props


# --- Extraction des déclarations ---------------------------------------------


def _extract_file(src: bytes, root: Node) -> list[_Decl]:
    out: list[_Decl] = []
    _walk(src, root, prefix="", visible=True, ambient=False, out=out)
    return out


def _walk(
    src: bytes, node: Node, *, prefix: str, visible: bool, ambient: bool, out: list[_Decl]
) -> None:
    """Les déclarations d'une portée (fichier, corps d'un namespace).

    `visible` : la portée se voit de l'extérieur du fichier — vrai au premier
    niveau, puis tant que chaque namespace englobant est exporté. `ambient` : on
    est sous un `declare`, où un membre sans `export` est exporté si sa portée
    se voit."""
    for child in node.named_children:
        if child.type == "export_statement":
            decl = child.child_by_field_name("declaration")
            if decl is not None:
                # `export` suffit, même dans un namespace non exporté : c'est la
                # règle d'avant le ticket 5639625a pour `module X { export … }`,
                # déjà lu. Exiger toute la chaîne exportée (essayé) rendait ces
                # classes internes, et elles perdaient leurs méthodes et leurs
                # points d'entrée (`_build_class`) dans un raw déjà collecté.
                _walk_decl(src, decl, prefix=prefix, exported=True, ambient=ambient, out=out)
            continue
        if child.type == "expression_statement":
            # La grammaire enveloppe un `namespace X { … }` sans `export` dans une
            # instruction d'expression : sans ce détour son contenu n'est jamais lu.
            child = next((c for c in child.named_children if c.type == "internal_module"), child)
        _walk_decl(
            src, child, prefix=prefix, exported=visible and ambient, ambient=ambient, out=out
        )


def _walk_decl(
    src: bytes, node: Node, *, prefix: str, exported: bool, ambient: bool, out: list[_Decl]
) -> None:
    if node.type == "ambient_declaration":
        # `declare enum`, `declare namespace`, `declare module '…'` : la déclaration
        # est l'enfant de l'enveloppe. `declare global { … }` (un bloc, pas une
        # déclaration) n'est volontairement pas lu : il complète un type global,
        # il n'en déclare pas un dans ce module.
        for inner in node.named_children:
            _walk_decl(src, inner, prefix=prefix, exported=exported, ambient=True, out=out)
    elif node.type in ("internal_module", "module"):
        name_node = node.child_by_field_name("name")
        body = node.child_by_field_name("body")
        if body is not None:
            name = _text(src, name_node).strip("'\"")
            # `declare module 'paquet'` décrit ce qu'un module externe expose : son
            # contenu est public sans que le bloc lui-même soit exporté.
            external = name_node is not None and name_node.type == "string"
            _walk(
                src,
                body,
                prefix=_qualify(prefix, name),
                visible=exported or external,
                ambient=ambient,
                out=out,
            )
    elif node.type == "interface_declaration":
        out.append(_build_interface(src, node, prefix=prefix, exported=exported))
    elif node.type == "type_alias_declaration":
        decl = _build_type_alias(src, node, prefix=prefix, exported=exported)
        if decl is not None:
            out.append(decl)
    elif node.type in ("class_declaration", "abstract_class_declaration"):
        out.append(_build_class(src, node, prefix=prefix, exported=exported))
    elif node.type == "enum_declaration":
        out.append(_build_enum(src, node, prefix=prefix, exported=exported))


def _qualify(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


def _vis(exported: bool) -> str:
    return "public" if exported else "internal"


def _type_params(src: bytes, node: Node) -> list[str]:
    """Les noms des paramètres de type d'une déclaration (`<K, V extends X = Y>`)."""
    params = node.child_by_field_name("type_parameters")
    return [
        _text(src, p.child_by_field_name("name"))
        for p in (params.named_children if params is not None else [])
        if p.type == "type_parameter"
    ]


def _build_interface(src: bytes, node: Node, *, prefix: str, exported: bool) -> _Decl:
    name = _text(src, node.child_by_field_name("name")) or "?"
    body = node.child_by_field_name("body")
    bases = _heritage_bases(src, node)
    return _Decl(
        qualified=_qualify(prefix, name),
        name=name,
        kind="interface",
        visibility=_vis(exported),
        doc=_jsdoc(src, node),
        props=_object_props(src, body) if body is not None else [],
        bases=bases,
        decorators=[],
        generics=_type_params(src, node),
    )


def _build_type_alias(src: bytes, node: Node, *, prefix: str, exported: bool) -> _Decl | None:
    name = _text(src, node.child_by_field_name("name")) or "?"
    value = node.child_by_field_name("value")
    if value is not None and value.type == "object_type":
        return _Decl(
            qualified=_qualify(prefix, name),
            name=name,
            kind="type",
            visibility=_vis(exported),
            doc=_jsdoc(src, node),
            props=_object_props(src, value),
            bases=[],
            decorators=[],
            generics=_type_params(src, node),
        )
    # Alias de type non objet : pas de schéma propre, mais résolvable (inline).
    return _Decl(
        qualified=_qualify(prefix, name),
        name=name,
        kind="type",
        visibility=_vis(exported),
        doc="",
        props=[],
        bases=[],
        decorators=[],
        alias_ref=_type_ref(src, value),
        alias_params=_type_params(src, node),
    )


def _build_enum(src: bytes, node: Node, *, prefix: str, exported: bool) -> _Decl:
    name = _text(src, node.child_by_field_name("name")) or "?"
    body = node.child_by_field_name("body")
    values: list[Any] = []
    members: list[dict[str, Any]] = []
    counter: int | float = 0
    if body is not None:
        for member in body.named_children:
            if member.type == "property_identifier":
                values.append(counter)
                counter += 1
                # Valeur implicite : présente dans `enum` (historique de ce parseur)
                # mais pas dans le membre, qui ne dit que ce que le code écrit
                # (règle commune des parseurs, ticket a972e813).
                members.append(
                    enum_member(
                        _member_name(src, member), None, _comment_doc(src, member.prev_sibling)
                    )
                )
            elif member.type == "enum_assignment":
                value_node = member.child_by_field_name("value")
                val = _literal_of(src, value_node)
                name_node = member.child_by_field_name("name")
                # `-1` est une expression pour tree-sitter, rendue en texte par
                # `_literal_of` : relue comme nombre, pour le membre comme pour
                # `enum` (ticket 5639625a : `'-1'` en texte y était faux).
                quoted = value_node is not None and value_node.type == "string"
                written = literal_value(val) if isinstance(val, str) and not quoted else val
                values.append(written)
                # Le membre implicite suivant vaut « le précédent + 1 », négatif
                # ou décimal compris. Deux membres peuvent donc partager une
                # valeur (`A` et `F = 0`) : `enum` garde les deux, comme il le
                # fait déjà pour `A = 1, B = 1` (question ouverte du ticket).
                if isinstance(written, int | float) and not isinstance(written, bool):
                    counter = written + 1
                members.append(
                    enum_member(
                        _member_name(src, name_node) if name_node is not None else "?",
                        written,
                        _comment_doc(src, member.prev_sibling),
                    )
                )
    return _Decl(
        qualified=_qualify(prefix, name),
        name=name,
        kind="enum",
        visibility=_vis(exported),
        doc=_jsdoc(src, node),
        props=[],
        bases=[],
        decorators=[],
        enum_values=values,
        enum_members=members,
    )


def _member_name(src: bytes, node: Node | None) -> str:
    """Nom d'un membre d'enum ou d'une propriété, sans les guillemets d'un nom
    écrit en chaîne (`'en-cours' = 1`, `'content-type': string`)."""
    text = _text(src, node)
    return text[1:-1] if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"" else text


def _build_class(src: bytes, node: Node, *, prefix: str, exported: bool) -> _Decl:
    name = _text(src, node.child_by_field_name("name")) or "?"
    body = node.child_by_field_name("body")
    props: list[_Prop] = []
    if body is not None:
        for member in body.named_children:
            if member.type == "public_field_definition":
                props.append(_field_prop(src, member))
            elif member.type == "method_definition":
                mname = _text(src, member.child_by_field_name("name"))
                if mname == "constructor":
                    props += _constructor_props(src, member)
    decl = _Decl(
        qualified=_qualify(prefix, name),
        name=name,
        kind="class",
        visibility=_vis(exported),
        doc=_jsdoc(src, node),
        props=props,
        bases=_heritage_bases(src, node),
        decorators=_decorators(src, node),
        generics=_type_params(src, node),
    )
    if exported and body is not None:
        decl.methods = _methods(src, body, owner=_class_decorators(src, node))
    return decl


# --- Méthodes, fonctions, points d'entrée (cartographie applicative) ---------


def _raw_decorator(src: bytes, node: Node) -> Decorator | None:
    expr = node.named_children[0] if node.named_children else None
    if expr is None:
        return None
    if expr.type == "call_expression":
        name = _text(src, expr.child_by_field_name("function"))
        args_node = expr.child_by_field_name("arguments")
        args = tuple(_text(src, a) for a in args_node.named_children) if args_node else ()
        return Decorator(name.rsplit(".", 1)[-1], args)
    return Decorator(_text(src, expr).rsplit(".", 1)[-1])


def _class_decorators(src: bytes, node: Node) -> list[Decorator]:
    """Les décorateurs d'une classe : les siens, et ceux portés par son `export`."""
    holders = [node]
    if node.parent is not None and node.parent.type == "export_statement":
        holders.append(node.parent)
    found = [
        _raw_decorator(src, c) for h in holders for c in h.named_children if c.type == "decorator"
    ]
    return [d for d in found if d is not None]


def _params(src: bytes, node: Node | None) -> list[_Param]:
    params: list[_Param] = []
    for param in node.named_children if node is not None else []:
        if param.type not in ("required_parameter", "optional_parameter"):
            continue
        type_node = param.child_by_field_name("type")
        has_type = type_node is not None and bool(type_node.named_children)
        inner = type_node.named_children[0] if type_node is not None and has_type else None
        params.append(
            _Param(
                name=_text(src, param.child_by_field_name("pattern")),
                type_text=re.sub(r"\s+", " ", _text(src, inner)).strip(),
                type_ref=_type_ref(src, type_node) if type_node is not None else _TypeRef("empty"),
                optional=param.type == "optional_parameter"
                or param.child_by_field_name("value") is not None
                or _has_question(param),
            )
        )
    return params


def _result(src: bytes, annotation: Node | None) -> tuple[str, _TypeRef | None, bool]:
    """(type tel qu'écrit, vrai résultat, asynchrone) : `Promise<T>` → `T`."""
    has_type = annotation is not None and bool(annotation.named_children)
    node = annotation.named_children[0] if annotation is not None and has_type else None
    if node is None:
        return "", None, False
    text = re.sub(r"\s+", " ", _text(src, node)).strip()
    wrapped = False
    while node is not None and node.type == "generic_type":
        base = _text(src, node.child_by_field_name("name")).rsplit(".", 1)[-1]
        args = node.child_by_field_name("type_arguments")
        if base not in _WRAPPERS or args is None or not args.named_children:
            break
        node = args.named_children[0]
        wrapped = True
    if node is None or _text(src, node) in ("void", "undefined", "never"):
        return text, None, wrapped
    return text, _type_ref(src, node), wrapped


def _member_doc(src: bytes, member: Node) -> str:
    """Le JSDoc d'une méthode : il précède ses décorateurs."""
    prev = member.prev_sibling
    while prev is not None and prev.type == "decorator":
        prev = prev.prev_sibling
    return _comment_doc(src, prev)


def _methods(src: bytes, body: Node, *, owner: list[Decorator]) -> list[_Func]:
    """Les méthodes d'une classe exportée, sauf `private`, `#privées`, accesseurs
    et constructeur ; les décorateurs d'une méthode la précèdent dans le corps."""
    methods: list[_Func] = []
    pending: list[Decorator] = []
    for member in body.named_children:
        if member.type == "decorator":
            found = _raw_decorator(src, member)
            if found is not None:
                pending.append(found)
            continue
        if member.type == "comment":
            continue
        decorators, pending = pending, []
        # Une méthode abstraite n'a pas de corps : la grammaire en fait une
        # signature. Elle compte comme une méthode de la classe (ticket 5639625a).
        # `method_signature` reste écarté : c'est aussi la forme d'une surcharge,
        # qui doublerait la méthode qu'elle annonce.
        if member.type not in ("method_definition", "abstract_method_signature"):
            continue
        name_node = member.child_by_field_name("name")
        tokens = {c.type for c in member.children}
        accessibility = next(
            (c for c in member.children if c.type == "accessibility_modifier"), None
        )
        visibility = _text(src, accessibility) if accessibility is not None else "public"
        if (
            name_node is None
            or name_node.type == "private_property_identifier"
            or _text(src, name_node) == "constructor"
            or visibility == "private"
            or tokens & {"get", "set"}
        ):
            continue
        text, result, wrapped = _result(src, member.child_by_field_name("return_type"))
        methods.append(
            _Func(
                name=_text(src, name_node),
                visibility=visibility if visibility in ("public", "protected") else "public",
                params=_params(src, member.child_by_field_name("parameters")),
                returns_text=text,
                result=result,
                static="static" in tokens,
                is_async="async" in tokens or wrapped,
                doc=_member_doc(src, member),
                decorators=[d.name for d in decorators],
                line=name_node.start_point[0] + 1,
                entry=nest_entry_point(decorators, owner),
            )
        )
    return methods


def _function(src: bytes, name: str, fn: Node, holder: Node) -> _Func:
    """Une fonction exportée (`function`, ou fonction fléchée affectée)."""
    text, result, wrapped = _result(src, fn.child_by_field_name("return_type"))
    return _Func(
        name=name,
        visibility="public",
        params=_params(src, fn.child_by_field_name("parameters")),
        returns_text=text,
        result=result,
        static=False,
        is_async=any(c.type == "async" for c in fn.children) or wrapped,
        doc=_jsdoc(src, holder),
        decorators=[],
        line=holder.start_point[0] + 1,
    )


def _exported_functions(src: bytes, root: Node) -> list[_Func]:
    out: list[_Func] = []
    for statement in root.named_children:
        if statement.type != "export_statement":
            continue
        decl = statement.child_by_field_name("declaration") or next(
            (c for c in statement.named_children if c.type == "function_declaration"), None
        )
        if decl is None:
            continue
        if decl.type in ("function_declaration", "generator_function_declaration"):
            name = _text(src, decl.child_by_field_name("name")) or "default"
            out.append(_function(src, name, decl, decl))
        elif decl.type == "lexical_declaration":
            for declarator in decl.named_children:
                value = declarator.child_by_field_name("value")
                functions = ("arrow_function", "function_expression", "function")
                if (
                    declarator.type == "variable_declarator"
                    and value is not None
                    and value.type in functions
                ):
                    name = _text(src, declarator.child_by_field_name("name"))
                    out.append(_function(src, name, value, decl))
    return out


def _created_routers(src: bytes, root: Node) -> set[str]:
    """Les variables créées par une fabrique de routeur (`const app = express()`)."""
    found: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            callee = None
            if value is not None and value.type in ("call_expression", "new_expression"):
                callee = value.child_by_field_name("function") or value.child_by_field_name(
                    "constructor"
                )
            if callee is not None and _text(src, callee).rsplit(".", 1)[-1] in ROUTER_FACTORIES:
                found.add(_text(src, node.child_by_field_name("name")))
        stack.extend(node.named_children)
    return found


def _routes(src: bytes, root: Node) -> list[_Func]:
    """Les routes Express et semblables d'un fichier, comme fonctions du module."""
    created = _created_routers(src, root)
    routes: list[_Func] = []
    stack = [root]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.named_children))
        if node.type != "call_expression":
            continue
        callee = node.child_by_field_name("function")
        args_node = node.child_by_field_name("arguments")
        if callee is None or callee.type != "member_expression" or args_node is None:
            continue
        target = callee.child_by_field_name("object")
        prop = callee.child_by_field_name("property")
        if target is None or target.type != "identifier":
            continue
        if not is_router(_text(src, target), created):
            continue
        args = [a for a in args_node.named_children if a.type != "comment"]
        entry = router_entry_point(_text(src, prop), [_text(src, a) for a in args])
        if entry is None:
            continue
        handler = args[-1]
        name = (
            _text(src, handler)
            if handler.type in ("identifier", "member_expression")
            else f"{entry['verb']} {entry['route'] or '?'}"
        )
        routes.append(
            _Func(
                name=name,
                visibility="public",
                params=[],
                returns_text="",
                result=None,
                static=False,
                is_async=False,
                doc="",
                decorators=[],
                line=node.start_point[0] + 1,
                entry=entry,
            )
        )
    return routes


def _function_entry(fn: _Func, res: _Resolver) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": fn.name, "visibility": fn.visibility}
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
                item["schema"] = _ref_schema(param.type_ref, res)[0]
            if param.optional:
                item["optional"] = True
            entry["parameters"].append(item)
    if fn.result is not None:
        entry["returns"] = {"type": fn.returns_text, "schema": _ref_schema(fn.result, res)[0]}
    if fn.doc:
        entry["description"] = fn.doc
    if fn.decorators:
        entry["annotations"] = fn.decorators
    if fn.file:
        entry["source"] = {"file": fn.file, "line": fn.line}
    if fn.entry:
        entry["entryPoint"] = dict(fn.entry)
    return entry


def _named_only(found: list[_Func], path: str) -> list[_Func]:
    """Écarte une fonction ou méthode dont le nom, ou celui d'un paramètre, manque
    (fichier en cours d'écriture, nœud « manquant » de tree-sitter ; ticket 5a768c0b).

    Le format des fonctions exige un nom : la garder levait `functions_invalid` et
    faisait échouer toute la collecte. Toute la fonction est écartée, pas le seul
    paramètre : une signature amputée mentirait sur l'arité. Aucun nom inventé."""
    kept: list[_Func] = []
    for fn in found:
        if fn.name and all(p.name for p in fn.params):
            kept.append(fn)
        else:
            log.warning("typescript_method_unreadable", file=path, line=fn.line, method=fn.name)
    return kept


def file_functions(path: str, raw: bytes) -> list[dict[str, Any]]:
    """Les fonctions exportées et les routes d'un fichier, au format de raw."""
    if path.lower().endswith(".d.ts"):
        return []
    tree = ts_parse(_grammar_for(path), raw)
    found = _exported_functions(raw, tree.root_node) + _routes(raw, tree.root_node)
    res = _Resolver(known={}, aliases={})
    out = []
    for fn in _named_only(found, path):
        fn.file = path
        out.append(_function_entry(fn, res))
    return out


def _functions_index(
    previous_text: str | None, files: dict[str, bytes], crcs: dict[str, str], force: bool
) -> str:
    """L'index `functions-typescript.yaml` : par fichier, son empreinte et ses
    fonctions. Un fichier inchangé reprend son entrée."""
    previous: dict[str, Any] = {}
    if previous_text:
        try:
            data = load_schema(previous_text)
        except SchemaReadError:
            data = None
        if isinstance(data, dict) and data.get("version") == _FUNCTIONS_VERSION:
            previous = data.get("files") or {}
    entries: dict[str, Any] = {}
    for path in sorted(files):
        old = previous.get(path)
        if not force and isinstance(old, dict) and old.get("checksum") == crcs.get(path):
            entries[path] = old
            continue
        functions = file_functions(path, files[path])
        if functions:
            entries[path] = {"checksum": crcs.get(path, ""), "functions": functions}
    return dump_schema({"language": "typescript", "version": _FUNCTIONS_VERSION, "files": entries})


def _field_prop(src: bytes, node: Node) -> _Prop:
    accessibility = next((c for c in node.children if c.type == "accessibility_modifier"), None)
    visibility = _text(src, accessibility) if accessibility is not None else "public"
    return _Prop(
        name=_member_name(src, node.child_by_field_name("name")),
        type_ref=_type_ref(src, node.child_by_field_name("type")),
        optional=_has_question(node),
        visibility=visibility if visibility in ("public", "private", "protected") else "public",
        doc=_jsdoc(src, node),
        decorators=_decorators(src, node),
    )


def _constructor_props(src: bytes, node: Node) -> list[_Prop]:
    params = node.child_by_field_name("parameters")
    if params is None:
        return []
    out: list[_Prop] = []
    for param in params.named_children:
        if param.type != "required_parameter" and param.type != "optional_parameter":
            continue
        accessibility = next(
            (c for c in param.children if c.type == "accessibility_modifier"), None
        )
        readonly = any(c.type == "readonly" or _text(src, c) == "readonly" for c in param.children)
        if accessibility is None and not readonly:
            continue  # paramètre simple, pas une propriété de classe
        pattern = param.child_by_field_name("pattern")
        vis = _text(src, accessibility) if accessibility is not None else "public"
        out.append(
            _Prop(
                name=_text(src, pattern),
                type_ref=_type_ref(src, param.child_by_field_name("type")),
                optional=param.type == "optional_parameter" or _has_question(param),
                visibility=vis if vis in ("public", "private", "protected") else "public",
                doc="",
                decorators=[],
            )
        )
    return out


def _heritage_bases(src: bytes, node: Node) -> list[str]:
    bases: list[str] = []
    for child in node.named_children:
        if child.type == "class_heritage":
            for clause in child.named_children:
                bases += _clause_bases(src, clause)
        elif child.type in ("extends_type_clause", "implements_clause", "extends_clause"):
            bases += _clause_bases(src, child)
    return bases


def _clause_bases(src: bytes, clause: Node) -> list[str]:
    bases: list[str] = []
    for c in clause.named_children:
        if c.type in ("type_identifier", "identifier"):
            bases.append(_text(src, c))
        elif c.type == "generic_type":
            bases.append(_text(src, c.child_by_field_name("name")).rsplit(".", 1)[-1])
    return bases


# --- Taille de ce que les alias ajoutent -------------------------------------

# Un alias non objet n'a pas de schéma à lui : son corps est recopié à chaque emploi. Des
# alias qui s'emploient les uns les autres multiplient donc le résultat à chaque niveau, et
# un petit fichier peut épuiser la mémoire (ticket 953e418e). Deux bornes, en types écrits
# dans le schéma :
# - par emploi : au-delà, l'emploi est rendu tel qu'écrit, non résolu. Un type récursif
#   courant (une valeur JSON) en développe une centaine ;
# - pour tous les emplois d'une lecture : un socle, plus un type pour deux octets lus. C'est
#   ce que le fichier pourrait écrire de plus dense sans alias (`[a,b,c]`), donc le résultat
#   reste proportionnel au fichier. Au-delà, la lecture reprend avec une borne par emploi
#   plus basse : les plus grands alias cèdent d'abord, partout de la même façon, quel que
#   soit l'ordre des déclarations.
_ALIAS_LIMITS = (10_000, 1_000, 100, 10, 0)
_ALIAS_TOTAL = 50_000
_BYTES_PER_TYPE = 2
# Un texte recopié (expression non résolue, valeur, nom de champ) compte aussi.
_CHARS_PER_TYPE = 32


class _AliasTooLarge(Exception):
    """L'emploi d'alias en cours dépasse la borne par emploi."""


class _AliasesTooLarge(Exception):
    """Les emplois d'alias dépassent ensemble la borne de la lecture."""


@dataclass
class _Growth:
    """Le compte de ce que les alias ajoutent, pendant une lecture."""

    per_use: int = _ALIAS_LIMITS[0]
    total: int | None = None  # None : pas de borne d'ensemble
    spent: int = 0
    current: int | None = None  # l'emploi en cours ; None hors d'un alias
    # Emplois déjà refusés (texte de l'emploi, paramètres en portée, profondeur) : le même
    # emploi donne le même développement, inutile de le recommencer pour le refuser.
    refused: set[tuple[str, frozenset[str], int]] = field(default_factory=set)
    # Par alias générique : nombre de types de son corps, et s'il nomme un paramètre dans
    # une partie gardée en texte.
    bodies: dict[str, tuple[int, bool]] = field(default_factory=dict)

    def add(self, types: int) -> None:
        """Compte `types` types de plus, avant de les écrire ; sans effet hors d'un alias :
        ce que le fichier écrit lui-même n'est pas borné ici. Un ajout refusé n'est pas
        compté ; ce que l'emploi avait déjà écrit le reste, parce que ce travail est fait."""
        if self.current is None:
            return
        if self.current + types > self.per_use:
            raise _AliasTooLarge
        self.current += types
        self.spent += types
        if self.total is not None and self.spent > self.total:
            raise _AliasesTooLarge


def _own_size(ref: _TypeRef) -> int:
    """Ce que `ref` écrit sans les types qu'il contient, en nombre de types."""
    chars = len(ref.expr) + sum(len(str(value)) for value in ref.literals)
    chars += sum(len(p.name) + len(p.doc) for p in ref.props)
    return 1 + len(ref.literals) + chars // _CHARS_PER_TYPE


def _parts(ref: _TypeRef) -> list[_TypeRef]:
    parts = [*ref.options, *ref.args, *(p.type_ref for p in ref.props)]
    return parts + [r for r in (ref.inner, ref.value) if r is not None]


def _count_types(ref: _TypeRef) -> int:
    return 1 + sum(_count_types(part) for part in _parts(ref))


# --- Construction du schéma --------------------------------------------------


@dataclass
class _Resolver:
    known: dict[str, str]
    aliases: dict[str, _TypeRef]
    # Paramètres de type des alias génériques (`Nullable` → [`T`]).
    alias_params: dict[str, list[str]] = field(default_factory=dict)
    # Paramètres de type de la déclaration en cours (`T` de `interface Box<T>`).
    generics: frozenset[str] = frozenset()
    growth: _Growth = field(default_factory=_Growth)


# Un nom TypeScript écrit dans un texte : lettres et chiffres de toute écriture, `_` et `$`.
_IDENTIFIER = linear_re.compile(r"[\w$]+", text_classes=True)


def _uses_param_as_text(ref: _TypeRef, params: set[str]) -> bool:
    """Vrai si une partie de `ref` gardée en texte (type conditionnel, `keyof T`,
    `Partial<T>`…) nomme un des paramètres : rien n'y est substituable.

    Le texte est découpé une fois en noms, comparés ensuite à l'ensemble des paramètres :
    le temps suit la longueur du texte, quel que soit le nombre de paramètres (ticket
    019bc7ab ; une recherche par paramètre le multipliait par ce nombre)."""
    if ref.kind == "unresolved":
        return not params.isdisjoint(_IDENTIFIER.findall(ref.expr))
    return any(_uses_param_as_text(part, params) for part in _parts(ref))


def _substitute(ref: _TypeRef, bound: dict[str, _TypeRef]) -> _TypeRef:
    """Copie de `ref` où chaque paramètre de type est remplacé par son argument.
    Une copie, jamais une retouche : l'alias est partagé par tous ses usages."""
    if ref.kind == "named" and not ref.args and ref.name in bound:
        arg = bound[ref.name]
        return replace(
            arg, nullable=arg.nullable or ref.nullable, optional=arg.optional or ref.optional
        )
    return replace(
        ref,
        inner=_substitute(ref.inner, bound) if ref.inner is not None else None,
        value=_substitute(ref.value, bound) if ref.value is not None else None,
        options=[_substitute(o, bound) for o in ref.options],
        args=[_substitute(a, bound) for a in ref.args],
        props=[replace(p, type_ref=_substitute(p.type_ref, bound)) for p in ref.props],
    )


def _generic_alias(ref: _TypeRef, res: _Resolver) -> _TypeRef | None:
    """Le corps d'un alias générique pour cet usage, arguments substitués
    (`Nullable<User>` → `User | null`), ou None s'il ne peut pas l'être.

    Sans substitution, c'est le paramètre lui-même (`T`) qui sortait à la place
    de l'argument (ticket 5639625a). Repli volontaire quand il manque de quoi
    substituer (arguments absents ou en nombre différent, paramètre nommé dans
    une partie gardée en texte) : l'appelant rend l'usage tel qu'écrit, non
    résolu, plutôt qu'un `T` qui ne désigne rien hors de l'alias."""
    params = res.alias_params[ref.name]
    body = res.aliases[ref.name]
    if ref.name not in res.growth.bodies:
        res.growth.bodies[ref.name] = (
            _count_types(body),
            _uses_param_as_text(body, set(params)),
        )
    types, param_as_text = res.growth.bodies[ref.name]
    if len(ref.args) != len(params) or param_as_text:
        return None
    res.growth.add(types)  # la copie du corps, faite même si la profondeur la coupe ensuite
    return _substitute(body, dict(zip(params, ref.args, strict=True)))


def _ref_schema(
    ref: _TypeRef, res: _Resolver, *, depth: int = 0
) -> tuple[dict[str, Any], bool, bool]:
    """(schéma, nullable, optional). Les marqueurs `null`/`undefined` d'une union
    sont portés par `ref.nullable`/`ref.optional` et répercutés ici."""
    schema, nullable, optional = _core_schema(ref, res, depth=depth)
    return schema, nullable or ref.nullable, optional or ref.optional


def _alias_schema(
    ref: _TypeRef, res: _Resolver, *, depth: int
) -> tuple[dict[str, Any], bool, bool]:
    """Le corps de l'alias employé par `ref`, ou l'emploi tel qu'écrit, non résolu, quand il
    ne peut pas être développé ou que son développement complet est trop grand. La borne
    vaut pour l'emploi écrit dans la déclaration, alias employés par l'alias compris."""
    as_written = {"x-unresolved-type": ref.expr or ref.name}, False, False
    generic = bool(res.alias_params.get(ref.name))
    growth = res.growth
    outermost = growth.current is None
    use = (ref.expr or ref.name, res.generics, depth)
    if outermost:
        if use in growth.refused:
            return as_written
        growth.current = 0
    try:
        target = _generic_alias(ref, res) if generic else res.aliases[ref.name]
        return as_written if target is None else _ref_schema(target, res, depth=depth + 1)
    except _AliasTooLarge:
        if not outermost:
            raise
        growth.refused.add(use)
        return as_written
    finally:
        if outermost:
            growth.current = None


def _core_schema(ref: _TypeRef, res: _Resolver, *, depth: int) -> tuple[dict[str, Any], bool, bool]:
    res.growth.add(_own_size(ref))
    if depth > 12:
        return {}, False, False
    if ref.kind in ("empty", "null", "undefined"):
        return {}, ref.kind == "null", ref.kind == "undefined"
    if ref.kind == "predefined":
        return dict(ref.predef), False, False
    if ref.kind == "array":
        inner, _, _ = _ref_schema(ref.inner or _TypeRef("empty"), res, depth=depth + 1)
        return {"type": "array", "items": inner}, False, False
    if ref.kind == "dict":
        value, _, _ = _ref_schema(ref.value or _TypeRef("empty"), res, depth=depth + 1)
        return {"type": "object", "additionalProperties": value}, False, False
    if ref.kind == "tuple":
        items = [_ref_schema(o, res, depth=depth + 1)[0] for o in ref.options]
        return {"type": "array", "prefixItems": items}, False, False
    if ref.kind == "enum":
        return {"enum": list(ref.literals)}, False, False
    if ref.kind == "object":
        return _inline_object(ref, res, depth=depth), False, False
    if ref.kind == "intersection":
        parts = [_ref_schema(o, res, depth=depth + 1)[0] for o in ref.options]
        return {"allOf": parts}, False, False
    if ref.kind == "union":
        # Une option peut n'apporter son `null` ou son `undefined` qu'ici, à la
        # résolution (alias inliné `type M = string | null`, argument d'un alias
        # générique) : il remonte à l'union au lieu d'être perdu.
        found = [_ref_schema(o, res, depth=depth + 1) for o in ref.options]
        return {"oneOf": [f[0] for f in found]}, any(f[1] for f in found), any(f[2] for f in found)
    if ref.kind == "unresolved":
        return {"x-unresolved-type": ref.expr}, False, False
    # named
    name = ref.name
    # Un paramètre de la déclaration masque tout type du même nom, comme dans le
    # code : `T` ne désigne pas une classe `T` d'un autre fichier (ticket e200c3db).
    if not ref.args and name in res.generics:
        return {"x-generic-type": name}, False, False
    if name in _NAMED_PRIMITIVES:
        return dict(_NAMED_PRIMITIVES[name]), False, False
    if name in res.aliases:
        return _alias_schema(ref, res, depth=depth)
    if name in res.known:
        return {"$ref": schema_file(_slug(res.known[name]))}, False, False
    return {"x-unresolved-type": name}, False, False


def _inline_object(ref: _TypeRef, res: _Resolver, *, depth: int) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object"}
    properties: dict[str, Any] = {}
    required: list[str] = []
    for prop in ref.props:
        if prop.name == "[index]":
            schema["additionalProperties"] = _ref_schema(prop.type_ref, res, depth=depth + 1)[0]
            continue
        field_schema, is_req = _prop_schema(prop, res, depth=depth + 1)
        properties[prop.name] = field_schema
        if is_req:
            required.append(prop.name)
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = sorted(required)
    return schema


def _inject_null(schema: dict[str, Any]) -> dict[str, Any]:
    """Admet `null` dans le schéma (`| null` : facultatif et null admis)."""
    if "type" in schema:
        current = schema["type"]
        if isinstance(current, str) and current != "null":
            schema["type"] = [current, "null"]
        elif isinstance(current, list) and "null" not in current:
            schema["type"] = [*current, "null"]
    elif "enum" in schema:
        if None not in schema["enum"]:
            schema["enum"] = [*schema["enum"], None]
    elif "oneOf" in schema:
        if {"type": "null"} not in schema["oneOf"]:
            schema["oneOf"] = [*schema["oneOf"], {"type": "null"}]
    elif "$ref" in schema:
        schema = {"oneOf": [{"$ref": schema["$ref"]}, {"type": "null"}]}
    return schema


def _prop_schema(prop: _Prop, res: _Resolver, *, depth: int = 0) -> tuple[dict[str, Any], bool]:
    schema, nullable, opt_in_type = _ref_schema(prop.type_ref, res, depth=depth)
    schema = dict(schema)
    if nullable:
        schema = _inject_null(schema)
    schema["x-visibility"] = prop.visibility
    if prop.doc:
        schema["description"] = prop.doc
    if prop.decorators:
        schema["x-annotations"] = prop.decorators
    required = not (prop.optional or nullable or opt_in_type)
    return schema, required


def _build_schema(decl: _Decl, res: _Resolver) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "$id": schema_file(_slug(decl.qualified)),
        "title": decl.name,
        "x-language": "typescript",
        "x-kind": decl.kind,
        "x-visibility": decl.visibility,
    }
    # Espace de noms d'origine (namespace C#, paquet Java/Kotlin, module TS/Python),
    # affiché tel quel par l'explorateur raw : le `$id`, slugifié, ne le rend pas.
    if decl.namespace:
        schema["x-namespace"] = decl.namespace
    if decl.doc:
        schema["description"] = decl.doc
    if decl.generics:
        schema["x-generic-parameters"] = list(decl.generics)
    if decl.decorators:
        schema["x-annotations"] = decl.decorators
    if decl.kind == "enum":
        schema["enum"] = decl.enum_values
        if decl.enum_members:
            schema[ENUM_MEMBERS_KEY] = decl.enum_members
        return schema

    schema["type"] = "object"
    properties: dict[str, Any] = {}
    required: list[str] = []
    for prop in decl.props:
        if prop.name == "[index]":
            schema["additionalProperties"] = _ref_schema(prop.type_ref, res)[0]
            continue
        if not prop.name:
            continue
        field_schema, is_req = _prop_schema(prop, res)
        properties[prop.name] = field_schema
        if is_req:
            required.append(prop.name)
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = sorted(required)
    if decl.bases:
        schema["allOf"] = [
            {"$ref": schema_file(_slug(res.known[b]))}
            if b in res.known
            else {"x-unresolved-type": b}
            for b in decl.bases
        ]
    return schema


_Built = tuple[_Decl, dict[str, Any], list[dict[str, Any]]]


def _build_all(decls: list[_Decl], res: _Resolver, total: int) -> list[_Built]:
    """Le schéma et les méthodes de chaque déclaration. Quand les emplois d'alias dépassent
    `total` types ensemble, tout est refait avec une borne par emploi plus basse ; la
    dernière, zéro, ne développe aucun alias et ne peut donc pas dépasser."""
    for per_use in _ALIAS_LIMITS:
        growth = _Growth(per_use=per_use, total=total if per_use else None)
        built: list[_Built] = []
        try:
            for decl in decls:
                # Les paramètres de type ne valent que dans leur déclaration.
                scoped = replace(res, generics=frozenset(decl.generics), growth=growth)
                methods = [_function_entry(m, scoped) for m in decl.methods]
                built.append((decl, _build_schema(decl, scoped), methods))
            return built
        except _AliasesTooLarge:
            log.info("typescript_aliases_too_large", per_use=per_use, total=total)
    raise AssertionError("la dernière borne n'a pas de total")  # pragma: no cover


def _merge_interface(kept: _Decl, other: _Decl) -> None:
    """Ajoute à `kept` ce qu'une autre déclaration de la même interface apporte.
    Une propriété déclarée des deux côtés (TypeScript l'exige alors identique)
    n'est gardée qu'une fois."""
    names = {p.name for p in kept.props}
    kept.props += [p for p in other.props if p.name not in names]
    kept.bases += [b for b in other.bases if b not in kept.bases]
    kept.doc = kept.doc or other.doc


def _grammar_for(path: str) -> str:
    return "tsx" if path.lower().endswith(".tsx") else "typescript"


class TypeScriptParser:
    """Parseur TypeScript fondé sur tree-sitter. N'exécute jamais le code lu."""

    id = "typescript"
    cible = CIBLE_RAW
    label = "TypeScript"
    # 1.2 : méthodes, fonctions et points d'entrée (cartographie applicative).
    # 1.3 : membres des enums (`x-enum-members`, ticket a972e813), relus une fois.
    # 1.4 : unions (`undefined`, `null` où qu'il soit), classes abstraites, contenu
    # des namespaces, alias génériques, noms entre guillemets, interfaces
    # fusionnées, `readonly`, enums (ticket 5639625a), relus une fois.
    # 1.5 : paramètres de type des interfaces, alias objet et classes génériques
    # (`x-generic-type`, `x-generic-parameters`, ticket e200c3db), relus une fois.
    version = f"1.5-ts{grammar_version('typescript')}"

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        result = schema_plugin_run(context, self)
        # Fonctions exportées et routes : l'index du plugin, par fichier ; le socle
        # les range dans le `.extend.yaml` de leur module.
        previous = context.raw.read_index(FUNCTIONS_INDEX)
        crcs = {row.path: row.crc for row in context.files}
        text = _functions_index(previous, context.contents, crcs, context.force)
        if text != previous:
            result.writes.append(OutputAction(path=FUNCTIONS_INDEX, content=text))
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path) and not path.lower().endswith(".d.ts")

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        decls: list[_Decl] = []
        sources: dict[str, set[str]] = {}
        # Première déclaration de chaque nom qualifié, et le fichier qui la porte.
        first: dict[str, tuple[str, _Decl]] = {}
        for path, raw in sorted(files.items()):
            if path.lower().endswith(".d.ts"):
                continue
            module = _module_of(path)
            try:
                tree = ts_parse(_grammar_for(path), raw)
            except Exception as exc:  # pragma: no cover - tree-sitter ne lève pas
                raise ParserError("syntax") from exc
            for decl in _extract_file(raw, tree.root_node):
                decl.methods = _named_only(decl.methods, path)
                for method in decl.methods:
                    method.file = path
                decl.scope = decl.qualified.rpartition(".")[0]
                qualified = f"{module}.{decl.qualified}" if module else decl.qualified
                decl.qualified = qualified
                # Le namespace d'origine suit le module : c'est ce que l'explorateur
                # affiche et ce qui départage deux homonymes à la résolution.
                decl.namespace = ".".join(part for part in (module, decl.scope) if part)
                if qualified not in first:
                    first[qualified] = (path, decl)
                    decls.append(decl)
                else:
                    origin, kept = first[qualified]
                    # Fusion de déclarations (ticket 5639625a) : deux `interface`
                    # du même nom dans un fichier n'en font qu'une. Entre deux
                    # fichiers c'est une collision de clé, pas une fusion : la
                    # première reste seule, comme avant.
                    if origin == path and kept.kind == decl.kind == "interface":
                        _merge_interface(kept, decl)
                sources.setdefault(qualified, set()).add(path)
        known: dict[str, str] = {}
        aliases: dict[str, _TypeRef] = {}
        alias_params: dict[str, list[str]] = {}
        # Un type de premier niveau l'emporte, pour le nom court, sur son homonyme
        # rangé dans un namespace : hors du namespace ce dernier ne se nomme que
        # qualifié, et les références déjà collectées gardent ainsi leur cible
        # maintenant que le contenu des namespaces est lu (ticket 5639625a).
        for decl in sorted(decls, key=lambda d: bool(d.scope)):
            known.setdefault(decl.name, decl.qualified)
        for decl in decls:
            known[decl.qualified] = decl.qualified
            if decl.alias_ref is not None:
                aliases[decl.name] = decl.alias_ref
                aliases[decl.qualified] = decl.alias_ref
                alias_params[decl.name] = decl.alias_params
                alias_params[decl.qualified] = decl.alias_params
        res = _Resolver(known=known, aliases=aliases, alias_params=alias_params)
        # Alias non objet : pas de schéma propre.
        kept_decls = [d for d in sorted(decls, key=lambda d: d.qualified) if d.alias_ref is None]
        total = _ALIAS_TOTAL + sum(len(raw) for raw in files.values()) // _BYTES_PER_TYPE
        objects: list[ParsedObject] = []
        for decl, schema, methods in _build_all(kept_decls, res, total):
            objects.append(
                ParsedObject(
                    key=_slug(decl.qualified),
                    sources=sorted(sources[decl.qualified]),
                    schema=dump_schema(schema),
                    extend=dump_functions({"methods": methods}) if decl.methods else None,
                )
            )
        return objects
