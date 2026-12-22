"""Parseur `csharp` : lit les fichiers `.cs` et produit un schéma par classe,
record, struct, enum et interface, selon les conventions des schémas générés.

Analyse **syntaxique** (tree-sitter), tolérante aux fichiers incomplets : un type
venu d'un autre fichier ou d'une bibliothèque devient `x-unresolved-type` (la
résolution croisée viendra du service de recherche de schéma commun). Les classes
**partielles** (même espace de noms et même nom, dans plusieurs fichiers) sont
fusionnées en un seul schéma.

**Fonctions** (epic « Cartographie applicative dans raw », ticket f1cc03c4) : les
méthodes `public`, `internal` et `protected` d'un type et ses **points d'entrée**
(actions de contrôleur ASP.NET, service d'arrière-plan) vont dans son
`<clé>.extend.yaml` ; le `.schema.yaml` ne change pas. Les points d'entrée
**minimal API** (`MapGet`… avec le préfixe de `MapGroup`) sont des fonctions
libres : rangés par fichier d'origine dans l'index `functions-csharp.yaml`, ils
sont regroupés par module par le socle (`sources/module_functions.py`).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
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
    TYPE_ARITY_KEY,
    SchemaReadError,
    dump_schema,
    is_schema_name,
    load_schema,
    schema_file,
    schema_key,
)
from ossie_studio.parsers.csharp_entrypoints import (
    ALLOW_ANONYMOUS,
    AREA,
    AUTHORIZE,
    BINDING_ATTRIBUTES,
    CONTROLLER_BASES,
    HTTP_ATTRIBUTES,
    MAP_METHODS,
    TASK_BASES,
    UNKNOWN,
    ConstantTable,
    Parts,
    authorization_item,
    binding_of,
    controller_route,
    join_routes,
    literal,
    optional_route_parameters,
    references,
    status_code,
)
from ossie_studio.parsers.enum_members import ENUM_MEMBERS_KEY, enum_member, literal_value
from ossie_studio.parsers.treesitter import grammar_version, node_text
from ossie_studio.parsers.treesitter import parse as ts_parse

log = structlog.get_logger(__name__)

_GLOBS = ["**/*.cs"]
_SLUG = re.compile(r"[^a-zA-Z0-9]+")
# Index des fonctions libres (minimal API), par fichier d'origine.
FUNCTIONS_INDEX = "functions-csharp.yaml"
# 3 : l'espace de noms et les `using` du fichier, contexte où le socle relie les types
# de ses fonctions (ticket b4c35929).
_FUNCTIONS_VERSION = "3"
# Constantes `const string` et références à des constantes, par fichier (ticket
# a3be8bb0) : une route ou un rôle écrit `Roles.Admin` se lit dans un autre fichier ;
# quand une constante change, les fichiers qui la nomment sont relus.
CONSTANTS_INDEX = "constants-csharp.yaml"
# 2 : l'index porte aussi les classes d'attribut et les attributs employés (ticket
# 59235e4e) ; la nouvelle version fait relire tous les fichiers, sans quoi un fichier
# inchangé garderait une entrée sans ses classes d'attribut.
_CONSTANTS_VERSION = "2"
# Le dérivé que le lecteur reconnaît, comme ASP.NET Core : un attribut de route maison
# en hérite. `Attribute` (System.Attribute) clôt une chaîne qui n'en hérite pas.
_ROUTE_BASE = "RouteAttribute"
_ATTRIBUTE_ROOT = "Attribute"
# Types de retour qui enveloppent le vrai résultat d'une méthode.
_WRAPPERS = frozenset({"Task", "ValueTask", "ActionResult", "IAsyncEnumerable"})
_NO_RESULT = frozenset({"void", "Task", "ValueTask", "IActionResult", "IResult", "ActionResult"})

# Correspondance des types C# vers JSON Schema.
_PRIMITIVES: dict[str, dict[str, Any]] = {
    "string": {"type": "string"},
    "bool": {"type": "boolean"},
    "byte": {"type": "integer"},
    "sbyte": {"type": "integer"},
    "short": {"type": "integer"},
    "ushort": {"type": "integer"},
    "int": {"type": "integer", "format": "int32"},
    "uint": {"type": "integer"},
    "long": {"type": "integer", "format": "int64"},
    "ulong": {"type": "integer"},
    "float": {"type": "number", "format": "float"},
    "double": {"type": "number", "format": "double"},
    "decimal": {"type": "number"},
    "Guid": {"type": "string", "format": "uuid"},
    "DateTime": {"type": "string", "format": "date-time"},
    # `x-code-type` : seul indice qu'il porte un décalage (DateTimeTz, ticket 9bfa21d7).
    "DateTimeOffset": {"type": "string", "format": "date-time", "x-code-type": "DateTimeOffset"},
    "DateOnly": {"type": "string", "format": "date"},
    "TimeOnly": {"type": "string", "format": "time"},
    "object": {},
}
# Types **valeur** (obligatoires s'ils ne sont pas annotés nullable). `string` et
# `object` sont des types référence.
_VALUE_TYPES = frozenset(_PRIMITIVES) - {"string", "object"}
_LIST_TYPES = frozenset(
    {
        "List",
        "IList",
        "IEnumerable",
        "ICollection",
        "IReadOnlyList",
        "IReadOnlyCollection",
        "HashSet",
        "ISet",
        "Collection",
    }
)
_DICT_TYPES = frozenset({"Dictionary", "IDictionary", "IReadOnlyDictionary", "SortedDictionary"})
_KINDS = {
    "class_declaration": "class",
    "record_declaration": "record",
    "struct_declaration": "struct",
    "record_struct_declaration": "record",
    "enum_declaration": "enum",
    "interface_declaration": "interface",
}
_ACCESS = frozenset({"public", "internal", "protected", "private", "file"})
# Compilation conditionnelle : `#if` et ses branches `#elif` / `#else`.
_PREPROC_BLOCKS = frozenset({"preproc_if", "preproc_elif", "preproc_else"})


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-").lower() or "objet"


# --- Représentation intermédiaire (sans nœud tree-sitter, pour survivre au
#     changement de fichier source entre extraction et construction) ----------


@dataclass
class _TypeRef:
    kind: str  # named | array | dict | empty
    name: str = ""
    nullable: bool = False
    inner: _TypeRef | None = None
    value: _TypeRef | None = None
    # Nombre d'arguments de type (`Result<int>` → 1) : départage `Result` et `Result<T>`
    # à la résolution (ticket d7ae0640).
    arity: int = 0


@dataclass
class _Member:
    name: str
    type_ref: _TypeRef
    doc: str
    attributes: list[dict[str, Any]]
    required_attr: bool
    max_length: int | None


@dataclass
class _AttrArg:
    """Un argument d'attribut lu sans nœud : `name` pour un argument nommé (`Roles =
    …`), son texte, l'expression de chaîne qu'il porte (`parts`, None si ce n'en est
    pas une) et le type d'un `typeof(T)`."""

    name: str | None
    text: str
    parts: Parts | None = None
    type_ref: _TypeRef | None = None
    type_text: str = ""


@dataclass
class _Attr:
    """Un attribut C# lu pour les points d'entrée (ticket a3be8bb0) : nom court (sans
    `Attribute` ni arguments de type), argument de type d'un attribut générique
    (`ProducesResponseType<Commande>`) et arguments."""

    name: str
    generic: _TypeRef | None
    generic_text: str
    args: list[_AttrArg]

    def positional(self) -> list[_AttrArg]:
        return [a for a in self.args if a.name is None]

    def named(self, key: str) -> _AttrArg | None:
        return next((a for a in self.args if a.name == key), None)


@dataclass
class _Param:
    name: str
    type_ref: _TypeRef
    type_text: str
    optional: bool
    attrs: list[_Attr] = field(default_factory=list)


@dataclass
class _Method:
    name: str
    visibility: str
    visibility_source: str | None
    static: bool
    is_async: bool
    params: list[_Param]
    result: _TypeRef | None  # le vrai résultat (Task<T> → T), None sans résultat
    returns_text: str
    doc: str
    attributes: list[dict[str, Any]]
    line: int
    generics: list[str]
    file: str = ""
    attrs: list[_Attr] = field(default_factory=list)

    def signature(self) -> tuple[str, tuple[str, ...]]:
        return self.name, tuple(p.type_text for p in self.params)


@dataclass
class _Type:
    qualified: str
    name: str
    kind: str
    visibility: str
    visibility_source: str | None
    doc: str
    generics: list[str]
    bases: list[str]
    attributes: list[dict[str, Any]]
    members: list[_Member] = field(default_factory=list)
    enum_members: list[dict[str, Any]] = field(default_factory=list)
    namespace: str = ""
    usings: list[str] = field(default_factory=list)
    methods: list[_Method] = field(default_factory=list)
    # Attributs lus pour les points d'entrée ([Route], [Authorize], [Area]…).
    attrs: list[_Attr] = field(default_factory=list)
    # Arité de chaque type de base générique (`: Result<int>` → {"Result": 1}).
    base_arity: dict[str, int] = field(default_factory=dict)
    # Clé de l'objet raw, posée par `CSharpParser.parse` une fois tous les types lus :
    # elle dépend des homonymes de la lecture (`_object_keys`).
    key: str = ""

    def merge(self, other: _Type) -> None:
        """Fusionne une autre part de la même classe partielle (même nom qualifié et
        même arité : `Result` et `Result<T>` ne se fusionnent plus, ticket d7ae0640)."""
        seen = {m.name for m in self.members}
        self.members += [m for m in other.members if m.name not in seen]
        self.generics += [g for g in other.generics if g not in self.generics]
        self.bases += [b for b in other.bases if b not in self.bases]
        self.base_arity.update(other.base_arity)
        self.attributes += other.attributes
        self.attrs += other.attrs
        if not self.doc:
            self.doc = other.doc
        self.usings += [u for u in other.usings if u not in self.usings]
        signatures = {m.signature() for m in self.methods}
        self.methods += [m for m in other.methods if m.signature() not in signatures]


# --- Navigation de l'arbre (utilise `src`, les octets du fichier courant) -----


def _text(src: bytes, node: Node | None) -> str:
    return node_text(src, node) if node is not None else ""


def _modifiers(src: bytes, node: Node) -> list[str]:
    return [_text(src, c) for c in node.named_children if c.type == "modifier"]


def _children(node: Node) -> Iterator[Node]:
    """Les enfants nommés d'un nœud, ceux des blocs `#if` compris.

    La grammaire range le code conditionnel sous `preproc_if` : sans y descendre,
    un type ou un membre écrit sous `#if` n'existe pas dans raw (ticket d7ae0640).
    Toutes les branches sont lues, la condition n'est jamais évaluée : le parseur
    ne connaît pas les symboles définis à la compilation."""
    for child in node.named_children:
        if child.type in _PREPROC_BLOCKS:
            yield from _children(child)
        else:
            yield child


def _unqualified(node: Node | None) -> Node | None:
    """Le dernier segment d'un nom écrit avec son namespace (`A.B.List<T>`,
    `global::Foo`) : lui seul dit le type. Le prendre comme nœud, et non comme
    texte, garde ses arguments de type lisibles (ticket d7ae0640)."""
    while node is not None and node.type in ("qualified_name", "alias_qualified_name"):
        node = node.child_by_field_name("name")
    return node


def _visibility(mods: list[str], *, nested: bool) -> tuple[str, str | None]:
    access = [m for m in mods if m in ("public", "internal", "protected", "private", "file")]
    source = " ".join(access)
    if "public" in mods:
        value = "public"
    elif "protected" in mods:
        value = "protected"
    elif "private" in mods:
        value = "private"
    elif "internal" in mods or "file" in mods:
        value = "internal"
    else:
        value = "private" if nested else "internal"
    return value, (source if source and source != value else None)


def _doc_blob(src: bytes, node: Node) -> str:
    """Le commentaire XML (`///`) qui précède un nœud, lignes recollées."""
    prev = node.prev_sibling
    lines: list[str] = []
    while prev is not None and prev.type == "comment":
        text = _text(src, prev)
        if text.startswith("///"):
            lines.insert(0, text[3:].strip())
        prev = prev.prev_sibling
    return " ".join(lines)


# Balises de référence auto-fermantes : on garde le nom visé (`cref` sans son
# préfixe de genre « T: », « M: »…, `name`, ou le mot-clé de `langword`).
_XML_REF = re.compile(
    r"<(?:see|seealso|paramref|typeparamref)\s+(?:cref|name|langword|href)\s*=\s*\"([^\"]*)\"\s*/>"
)
# RE2, en temps linéaire : ces motifs reviennent en arrière sur un commentaire
# piégé (faille H6, ticket e4b892f0, voir `linear_re`).
_XML_LINK = linear_re.compile(r"<see\s+href\s*=\s*\"[^\"]*\"\s*>(.*?)</see>", dot_all=True)
_XML_TAG = linear_re.compile(r"</?[A-Za-z][^>]*>")
_SUMMARY = linear_re.compile(r"<summary>(.*?)</summary>", dot_all=True)
_PARAM = linear_re.compile(r'<param\s+name\s*=\s*"([^"]+)"\s*>(.*?)</param>', dot_all=True)
_XML_ENTITIES = {"&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'", "&amp;": "&"}


def _xml_text(fragment: str) -> str:
    """Texte lisible d'un fragment de doc XML : les références deviennent le nom
    visé, les balises de mise en forme (`<c>`, `<b>`, `<para>`…) disparaissent
    en gardant leur texte, les entités sont décodées."""
    text = _XML_LINK.sub(r"\1", fragment)
    text = _XML_REF.sub(lambda m: m.group(1).split(":", 1)[-1], text)
    text = _XML_TAG.sub(" ", text)
    for entity, char in _XML_ENTITIES.items():
        text = text.replace(entity, char)
    text = re.sub(r"\s+([.,;:!?)])", r"\1", re.sub(r"\s+", " ", text))
    return text.strip()


def _doc_comment(src: bytes, node: Node) -> str:
    blob = _doc_blob(src, node)
    match = _SUMMARY.search(blob)
    return _xml_text(match.group(1) if match else blob)


def _doc_params(src: bytes, node: Node) -> dict[str, str]:
    """`<param name="X">…</param>` du commentaire d'un type : la doc des
    paramètres d'un record positionnel, qui deviennent ses propriétés."""
    blob = _doc_blob(src, node)
    return {m.group(1): _xml_text(m.group(2)) for m in _PARAM.finditer(blob)}


def _attributes(src: bytes, node: Node) -> tuple[list[dict[str, Any]], bool, int | None]:
    result: list[dict[str, Any]] = []
    required = False
    max_length: int | None = None
    for group in node.named_children:
        if group.type != "attribute_list":
            continue
        for attr in group.named_children:
            if attr.type != "attribute":
                continue
            name = _text(src, attr.child_by_field_name("name"))
            args: list[str] = []
            for arglist in attr.named_children:
                if arglist.type == "attribute_argument_list":
                    args += [_text(src, a) for a in arglist.named_children]
            result.append({"nom": name, "arguments": args})
            short = name.rsplit(".", 1)[-1]
            if short == "Required":
                required = True
            if short in ("MaxLength", "StringLength") and args:
                digits = re.sub(r"[^0-9]", "", args[0])
                if digits:
                    max_length = int(digits)
    return result, required, max_length


def _type_ref(src: bytes, node: Node | None) -> _TypeRef:
    node = _unqualified(node)
    if node is None:
        return _TypeRef("empty")
    if node.type == "nullable_type":
        ref = _type_ref(src, node.child_by_field_name("type"))
        ref.nullable = True
        return ref
    if node.type == "array_type":
        element = node.child_by_field_name("type") or (
            node.named_children[0] if node.named_children else None
        )
        return _TypeRef("array", inner=_type_ref(src, element))
    if node.type == "generic_name":
        ident = next((c for c in node.named_children if c.type == "identifier"), None)
        base = _text(src, ident)
        arglist = next((c for c in node.named_children if c.type == "type_argument_list"), None)
        args = [c for c in (arglist.named_children if arglist else []) if c.type != "comment"]
        if base == "Nullable" and args:
            ref = _type_ref(src, args[0])
            ref.nullable = True
            return ref
        if base in _LIST_TYPES and args:
            return _TypeRef("array", inner=_type_ref(src, args[0]))
        if base in _DICT_TYPES and len(args) >= 2:
            return _TypeRef("dict", value=_type_ref(src, args[1]))
        return _TypeRef("named", name=base, arity=len(args))
    return _TypeRef("named", name=_text(src, node))


# --- Attributs et expressions de chaîne (ticket a3be8bb0) ------------------------------

_DOTTED = re.compile(r"^(?:global::)?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)$")
_STRING_NODES = frozenset({"string_literal", "verbatim_string_literal"})


def _string_parts(src: bytes, node: Node | None, depth: int = 0) -> Parts | None:
    """Une expression de chaîne lue sans l'exécuter, en morceaux (texte ou référence à
    une constante) : littéral, `nameof(X.Y)`, nom de constante (`Roles.Admin`),
    concaténation `+`, chaîne interpolée dont chaque trou se lit. None pour tout le
    reste (appel, chaîne brute, trou formaté…)."""
    if node is None or depth > 32:
        return None
    kind = node.type
    if kind in _STRING_NODES:
        value = literal(_text(src, node))
        return None if value is None else [{"lit": value}]
    if kind == "parenthesized_expression":
        inner = next((c for c in node.named_children if c.type != "comment"), None)
        return _string_parts(src, inner, depth + 1)
    if kind in ("identifier", "member_access_expression", "qualified_name"):
        match = _DOTTED.match(_text(src, node))
        return [{"ref": match.group(1)}] if match else None
    if kind == "binary_expression":
        operator = node.child_by_field_name("operator")
        if operator is None or _text(src, operator) != "+":
            return None
        left = _string_parts(src, node.child_by_field_name("left"), depth + 1)
        right = _string_parts(src, node.child_by_field_name("right"), depth + 1)
        return None if left is None or right is None else left + right
    if kind == "invocation_expression":
        function = node.child_by_field_name("function")
        args = _arguments(node)
        if function is not None and _text(src, function) == "nameof" and len(args) == 1:
            return [{"lit": _text(src, args[0]).rsplit(".", 1)[-1]}]
        return None
    if kind == "interpolated_string_expression":
        start = _text(src, node.children[0]) if node.children else ""
        verbatim = "@" in start
        parts: Parts = []
        for child in node.named_children:
            if child.type == "interpolation_start":
                continue
            if child.type == "string_content":
                text = _text(src, child).replace("{{", "{").replace("}}", "}")
                if not verbatim:
                    text = re.sub(r"\\(.)", r"\1", text)
                parts.append({"lit": text})
            elif child.type == "interpolation":
                holes = [c for c in child.named_children if c.type != "interpolation_brace"]
                if len(holes) != 1:
                    return None  # alignement ou format : pas une constante
                read = _string_parts(src, holes[0], depth + 1)
                if read is None:
                    return None
                parts += read
            else:
                return None
        return parts
    return None


def _structured_attributes(src: bytes, node: Node) -> list[_Attr]:
    """Les attributs d'un nœud (type, méthode, paramètre, lambda), lus pour les points
    d'entrée : nom court, argument de type, arguments nommés ou positionnels."""
    found: list[_Attr] = []
    for group in node.named_children:
        if group.type != "attribute_list":
            continue
        for attr in group.named_children:
            if attr.type != "attribute":
                continue
            name_node = _unqualified(attr.child_by_field_name("name"))
            generic: _TypeRef | None = None
            generic_text = ""
            if name_node is not None and name_node.type == "generic_name":
                ident = next((c for c in name_node.named_children if c.type == "identifier"), None)
                arglist = next(
                    (c for c in name_node.named_children if c.type == "type_argument_list"), None
                )
                type_args = [c for c in (arglist.named_children if arglist else []) if c.is_named]
                if type_args:
                    generic, generic_text = _type_ref(src, type_args[0]), _text(src, type_args[0])
                short = _text(src, ident)
            else:
                short = _text(src, name_node)
            args: list[_AttrArg] = []
            for arglist in attr.named_children:
                if arglist.type != "attribute_argument_list":
                    continue
                for arg in arglist.named_children:
                    if arg.type != "attribute_argument":
                        continue
                    named = arg.child_by_field_name("name")
                    exprs = [c for c in arg.named_children if c != named and c.type != "comment"]
                    expr = exprs[-1] if exprs else None
                    item = _AttrArg(
                        name=_text(src, named) if named is not None else None,
                        text=_text(src, expr),
                        parts=_string_parts(src, expr),
                    )
                    if expr is not None and expr.type == "typeof_expression":
                        type_node = expr.child_by_field_name("type")
                        item.type_ref = _type_ref(src, type_node)
                        item.type_text = _text(src, type_node)
                    args.append(item)
            found.append(_Attr(short.removesuffix("Attribute"), generic, generic_text, args))
    return found


def _constants(src: bytes, root: Node) -> dict[str, Parts]:
    """Les constantes `const string` d'un fichier, par nom qualifié complet
    (`Espace.Roles.Admin`) ; celles qu'on ne sait pas lire sont ignorées."""
    out: dict[str, Parts] = {}

    def walk(node: Node, prefix: str) -> None:
        current = prefix
        for child in _children(node):
            if child.type == "file_scoped_namespace_declaration":
                current = _text(src, child.child_by_field_name("name"))
            elif child.type == "namespace_declaration":
                name = _text(src, child.child_by_field_name("name"))
                body = child.child_by_field_name("body")
                walk(body or child, f"{current}.{name}" if current else name)
            elif child.type in _KINDS:
                name = _text(src, child.child_by_field_name("name"))
                body = child.child_by_field_name("body")
                if body is not None and name:
                    walk(body, f"{current}.{name}" if current else name)
            elif child.type == "declaration_list":
                walk(child, current)
            elif child.type == "field_declaration" and "const" in _modifiers(src, child):
                var = next(
                    (c for c in child.named_children if c.type == "variable_declaration"), None
                )
                if var is None or not current:
                    continue
                for declr in var.named_children:
                    if declr.type != "variable_declarator":
                        continue
                    vname = declr.child_by_field_name("name") or (
                        declr.named_children[0] if declr.named_children else None
                    )
                    values = [c for c in declr.named_children if c != vname and c.is_named]
                    parts = _string_parts(src, values[-1]) if values else None
                    if vname is not None and parts is not None:
                        out[f"{current}.{_text(src, vname)}"] = parts

    walk(root, "")
    return out


def _attribute_facts(src: bytes, root: Node) -> tuple[dict[str, dict[str, str]], set[str]]:
    """(classes d'attribut, noms d'attributs employés) d'un fichier, en un seul parcours
    de l'arbre (ticket 59235e4e).

    Classes : celles qui ont l'air d'attributs, nom en `…Attribute` ou première base en
    `…Attribute` (un intermédiaire abstrait), avec cette base et la description de leur
    `/// <summary>`. Toutes les classes de la source alourdiraient l'index pour rien ;
    seule manque une chaîne dont aucun maillon ne suit la convention de nommage de C#.

    Noms employés, sans `Attribute` : quand la classe de l'un d'eux devient, ou cesse
    d'être, un attribut de route, ou change de description, le fichier est relu."""
    classes: dict[str, dict[str, str]] = {}
    used: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        stack.extend(node.named_children)
        if node.type == "attribute":
            name = _simple_base(src, node.child_by_field_name("name"))
            if name:
                used.add(name.removesuffix(_ATTRIBUTE_ROOT) or name)
            continue
        if node.type != "class_declaration":
            continue
        name = _text(src, node.child_by_field_name("name"))
        bases = [
            c
            for container in node.named_children
            if container.type == "base_list"
            for c in container.named_children
            if c.type != "comment"
        ]
        # En C#, la classe de base vient en premier dans la liste, avant les interfaces.
        base = _simple_base(src, bases[0]) if bases else ""
        if not name or not (name.endswith(_ATTRIBUTE_ROOT) or base.endswith(_ATTRIBUTE_ROOT)):
            continue
        entry = {"base": base} if base else {}
        doc = _doc_comment(src, node)
        if doc:
            entry["doc"] = doc
        classes[name] = entry
    return classes, used


_ROUTING_CALLS = frozenset(
    {*MAP_METHODS, "MapGroup", "RequireAuthorization", "WithTags", "Produces"}
)


def _uses(src: bytes, root: Node) -> set[str]:
    """Les références à des constantes là où elles comptent pour les points d'entrée :
    arguments d'attributs, des appels de minimal API (`MapGet`, `MapGroup`,
    `RequireAuthorization`…) et de `new AuthorizeAttribute { … }`. Quand l'une de ces
    constantes change, le fichier est relu."""
    found: list[Parts | None] = []
    stack = [root]
    while stack:
        current = stack.pop()
        if current.type == "attribute_argument":
            name = current.child_by_field_name("name")
            found += [_string_parts(src, e) for e in current.named_children if e != name]
        elif current.type == "invocation_expression":
            call = _call_parts(src, current)
            if call is not None and call[1] in _ROUTING_CALLS:
                found += [_string_parts(src, a) for a in _arguments(current)]
        elif current.type == "object_creation_expression":
            type_name = _simple_base(src, current.child_by_field_name("type"))
            if type_name.removesuffix("Attribute") == AUTHORIZE:
                found += [_string_parts(src, a) for a in _arguments(current)]
                init = current.child_by_field_name("initializer")
                for assign in init.named_children if init is not None else []:
                    if assign.type == "assignment_expression":
                        found.append(_string_parts(src, assign.child_by_field_name("right")))
        stack.extend(current.named_children)
    return references(found)


# --- Extraction des types ----------------------------------------------------


def _extract_file(src: bytes, root: Node) -> list[_Type]:
    out: list[_Type] = []
    _walk(src, root, namespace="", origin="", enclosing="", out=out, usings=())
    return out


# `using A.B;` (ni `using static`, ni alias `using X = A.B;`, ni `global::`) :
# les namespaces importés, dont le socle se sert pour départager deux types
# homonymes de la source (résolution des références).
_USING = re.compile(
    r"^\s*(?:global\s+)?using\s+(?!static\b)(?![\w.]+\s*=)(?:global::)?([\w.]+)\s*;"
)


def _level_usings(src: bytes, node: Node, inherited: tuple[str, ...]) -> tuple[str, ...]:
    found = list(inherited)
    for child in node.named_children:
        if child.type == "using_directive":
            match = _USING.match(_text(src, child))
            if match and match.group(1) not in found:
                found.append(match.group(1))
    return tuple(found)


def _walk(
    src: bytes,
    node: Node,
    *,
    namespace: str,
    origin: str,
    enclosing: str,
    out: list[_Type],
    usings: tuple[str, ...],
) -> None:
    """`origin` : le namespace complet, englobants compris (`A.B`), écrit dans
    `x-namespace`. `namespace` : celui qui entre dans la clé de l'objet — le même
    depuis la décision de Gael (ticket d7ae0640) : `namespace A { namespace B {
    class C } }` donne `a-b-c`, et non plus `b-c` qui perdait `A` et fondait
    `A.B.C` avec `X.B.C`. Les deux noms restent distincts dans la signature pour
    que `x-namespace` et la clé puissent encore diverger sans tout réécrire."""
    current, full = namespace, origin
    usings = _level_usings(src, node, usings)
    for child in _children(node):
        if child.type == "file_scoped_namespace_declaration":
            # S'applique à tous les frères qui suivent dans le fichier.
            current = full = _text(src, child.child_by_field_name("name"))
        elif child.type == "namespace_declaration":
            ns = _text(src, child.child_by_field_name("name"))
            nested = f"{full}.{ns}" if full else ns
            body = child.child_by_field_name("body")
            _walk(
                src,
                body or child,
                namespace=nested,
                origin=nested,
                enclosing="",
                out=out,
                usings=usings,
            )
        elif child.type in _KINDS:
            info = _build_type(src, child, namespace=current, origin=full, enclosing=enclosing)
            info.usings = list(usings)
            out.append(info)
            body = child.child_by_field_name("body")
            inner = _text(src, child.child_by_field_name("name"))
            if body is not None:
                deeper = f"{enclosing}.{inner}" if enclosing else inner
                _walk(
                    src,
                    body,
                    namespace=current,
                    origin=full,
                    enclosing=deeper,
                    out=out,
                    usings=usings,
                )
        elif child.type == "declaration_list":
            _walk(
                src,
                child,
                namespace=current,
                origin=full,
                enclosing=enclosing,
                out=out,
                usings=usings,
            )


def _build_type(src: bytes, node: Node, *, namespace: str, origin: str, enclosing: str) -> _Type:
    name = _text(src, node.child_by_field_name("name")) or "?"
    qualified = ".".join(p for p in (namespace, enclosing, name) if p)
    mods = _modifiers(src, node)
    visibility, source = _visibility(mods, nested=bool(enclosing))
    attributes, _, _ = _attributes(src, node)
    generics = [
        _text(src, tp.child_by_field_name("name"))
        for container in node.named_children
        if container.type == "type_parameter_list"
        for tp in container.named_children
        if tp.type == "type_parameter"
    ]
    base_nodes = [
        c
        for container in node.named_children
        if container.type == "base_list"
        for c in container.named_children
        if c.type != "comment"
    ]
    bases = [_simple_base(src, c) for c in base_nodes]
    info = _Type(
        qualified=qualified,
        name=name,
        kind=_KINDS[node.type],
        visibility=visibility,
        visibility_source=source,
        doc=_doc_comment(src, node),
        generics=generics,
        bases=bases,
        attributes=attributes,
        namespace=origin,
        base_arity={
            name: arity
            for name, arity in ((_simple_base(src, c), _base_arity(c)) for c in base_nodes)
            if arity
        },
    )
    if info.kind == "enum":
        body = node.child_by_field_name("body")
        if body is not None:
            info.enum_members = [
                _enum_member(src, m) for m in _children(body) if m.type == "enum_member_declaration"
            ]
    else:
        info.members = _members(src, node)
        info.methods = _methods(src, node, info)
    info.attrs = _structured_attributes(src, node)
    return info


def _enum_member(src: bytes, node: Node) -> dict[str, Any]:
    """Un membre d'enum : la valeur telle qu'écrite (`= 1`, `= 1 << 2` en texte
    pour une enum `[Flags]`), jamais la valeur implicite que le compilateur
    donnerait ; la description de son `/// <summary>`, à défaut de son
    attribut `[Description("…")]`, courant dans les enums affichées."""
    value_node = node.child_by_field_name("value")
    value = literal_value(_text(src, value_node)) if value_node is not None else None
    attributes, _, _ = _attributes(src, node)
    described = next(
        (
            literal_value(a["arguments"][0])
            for a in attributes
            if a["nom"].rsplit(".", 1)[-1] == "Description" and a["arguments"]
        ),
        "",
    )
    doc = _doc_comment(src, node) or str(described)
    return enum_member(_text(src, node.child_by_field_name("name")), value, doc)


def _simple_base(src: bytes, node: Node | None) -> str:
    node = _unqualified(node)
    if node is not None and node.type == "generic_name":
        ident = next((c for c in node.named_children if c.type == "identifier"), None)
        return _text(src, ident)
    return _text(src, node)


def _base_arity(node: Node | None) -> int:
    node = _unqualified(node)
    if node is None or node.type != "generic_name":
        return 0
    arglist = next((c for c in node.named_children if c.type == "type_argument_list"), None)
    return sum(1 for c in (arglist.named_children if arglist else []) if c.type != "comment")


def _members(src: bytes, node: Node) -> list[_Member]:
    members: list[_Member] = []
    kind = _KINDS[node.type]
    # Record positionnel : paramètres du constructeur primaire → propriétés,
    # documentées par les `<param>` du commentaire du record.
    param_docs = _doc_params(src, node)
    for params in node.named_children:
        # Une classe ou une struct à constructeur primaire (C# 12) porte la même
        # liste de paramètres, mais ce sont alors des arguments (dépendances
        # injectées), pas des propriétés : seul le genre « record » en fait des
        # membres (ticket d7ae0640).
        if params.type != "parameter_list" or kind != "record":
            continue
        for param in params.named_children:
            if param.type != "parameter":
                continue
            attrs, req, maxlen = _attributes(src, param)
            param_name = _text(src, param.child_by_field_name("name"))
            members.append(
                _Member(
                    param_name,
                    _type_ref(src, param.child_by_field_name("type")),
                    param_docs.get(param_name, ""),
                    attrs,
                    req,
                    maxlen,
                )
            )
    body = node.child_by_field_name("body")
    if body is None:
        return members
    for decl in _children(body):
        mods = _modifiers(src, decl)
        # Membre d'interface sans mot-clé d'accès : public, comme ses méthodes
        # (`_methods`). Sans cette règle une interface sortait sans propriété.
        public = "public" in mods or (kind == "interface" and not _ACCESS & set(mods))
        if decl.type == "property_declaration" and public and "static" not in mods:
            attrs, req, maxlen = _attributes(src, decl)
            members.append(
                _Member(
                    _text(src, decl.child_by_field_name("name")),
                    _type_ref(src, decl.child_by_field_name("type")),
                    _doc_comment(src, decl),
                    attrs,
                    # Le mot-clé `required` (C# 11) oblige comme l'attribut `[Required]`.
                    req or "required" in mods,
                    maxlen,
                )
            )
        elif decl.type == "field_declaration" and "public" in mods and "static" not in mods:
            var = next((c for c in decl.named_children if c.type == "variable_declaration"), None)
            if var is None:
                continue
            type_ref = _type_ref(src, var.child_by_field_name("type"))
            attrs, req, maxlen = _attributes(src, decl)
            req = req or "required" in mods
            doc = _doc_comment(src, decl)
            for declr in var.named_children:
                if declr.type == "variable_declarator":
                    vname = declr.child_by_field_name("name") or (
                        declr.named_children[0] if declr.named_children else None
                    )
                    members.append(_Member(_text(src, vname), type_ref, doc, attrs, req, maxlen))
    return members


# --- Méthodes et points d'entrée (ticket f1cc03c4) ----------------------------


def _methods(src: bytes, node: Node, info: _Type) -> list[_Method]:
    """Les méthodes `public`, `internal` et `protected` d'un type (une méthode
    `private` n'est pas écrite). Membre d'interface sans mot-clé : public."""
    body = node.child_by_field_name("body")
    if body is None:
        return []
    methods: list[_Method] = []
    for decl in _children(body):
        if decl.type != "method_declaration":
            continue
        name = _text(src, decl.child_by_field_name("name"))
        if not name:
            continue
        if decl.has_error:
            # Tolérance du parseur : la méthode illisible est laissée de côté et
            # signalée au journal, les autres sont écrites.
            log.warning("csharp_method_unreadable", type=info.qualified, method=name,
                        line=decl.start_point[0] + 1)  # fmt: skip
            continue
        mods = _modifiers(src, decl)
        has_access = bool(_ACCESS & set(mods))
        if info.kind == "interface" and not has_access:
            visibility, source = "public", None
        else:
            visibility, source = _visibility(mods, nested=True)
        if visibility == "private":
            continue
        params: list[_Param] = []
        plist = decl.child_by_field_name("parameters")
        for param in plist.named_children if plist is not None else []:
            if param.type != "parameter":
                continue
            ptype = param.child_by_field_name("type")
            pname = param.child_by_field_name("name")
            # Une valeur par défaut suit le nom : le paramètre est facultatif.
            optional = pname is not None and any(
                c.start_byte > pname.end_byte for c in param.named_children
            )
            params.append(
                _Param(
                    _text(src, pname),
                    _type_ref(src, ptype),
                    _text(src, ptype),
                    optional,
                    _structured_attributes(src, param),
                )
            )
        returns = decl.child_by_field_name("returns")
        attributes, _, _ = _attributes(src, decl)
        generics = [
            _text(src, tp.child_by_field_name("name"))
            for container in decl.named_children
            if container.type == "type_parameter_list"
            for tp in container.named_children
            if tp.type == "type_parameter"
        ]
        methods.append(
            _Method(
                name=name,
                visibility=visibility,
                visibility_source=source,
                static="static" in mods,
                is_async="async" in mods,
                params=params,
                result=_result_ref(src, returns),
                returns_text=_text(src, returns),
                doc=_doc_comment(src, decl),
                attributes=attributes,
                line=(decl.child_by_field_name("name") or decl).start_point[0] + 1,
                generics=generics,
                attrs=_structured_attributes(src, decl),
            )
        )
    return methods


def _named(attrs: list[_Attr], name: str) -> list[_Attr]:
    return [a for a in attrs if a.name == name]


def _value(arg: _AttrArg | None, table: ConstantTable, scope: str) -> tuple[str, str | None] | None:
    """(texte écrit, valeur lue ou None) d'un argument d'attribut ; None s'il est absent."""
    if arg is None:
        return None
    return arg.text, table.evaluate(arg.parts, scope)


def _strings(attrs: list[_Attr], table: ConstantTable, scope: str) -> list[str]:
    """Les textes lus des arguments positionnels d'attributs (`[Produces("a", "b")]`,
    `[Tags("x")]`), doublons retirés ; un argument illisible est ignoré."""
    out: list[str] = []
    for attr in attrs:
        for arg in attr.positional():
            value = table.evaluate(arg.parts, scope)
            if value and value not in out:
                out.append(value)
    return out


def _template(attr: _Attr | None, table: ConstantTable, scope: str) -> str | None:
    """Le gabarit de route d'un attribut (`[HttpGet("{id}")]`, `[Route("api")]`) : son
    premier argument positionnel, une constante comprise. None sans gabarit ; UNKNOWN
    s'il ne se lit pas."""
    if attr is None:
        return None
    positional = attr.positional() or [a for a in attr.args if a.name == "Template"]
    if not positional:
        return None
    value = table.evaluate(positional[0].parts, scope)
    return UNKNOWN if value is None else value


@dataclass(frozen=True)
class _RouteMark:
    """L'attribut de route maison qui a placé une action (ticket 59235e4e) : son nom tel
    qu'écrit, sans `Attribute`, la description de sa classe, et `inferred` quand sa
    classe n'est pas dans la source et que seul son nom en `…Route` l'a fait retenir."""

    name: str
    description: str = ""
    inferred: bool = False

    def entry(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name}
        if self.description:
            out["description"] = self.description
        if self.inferred:
            out["inferred"] = True
        return out


class _RouteAttributes:
    """Les classes d'attribut de la source (nom de classe → première base et
    description), de tous les fichiers du passage : la déclaration d'un attribut de
    route maison est souvent dans un autre fichier, voire un autre projet, que le
    contrôleur qui l'emploie. Aucun nom d'attribut maison n'est connu d'avance (Gael :
    d'autres sources auront les leurs) : seule la dérivation de `RouteAttribute`, lue
    dans le code, compte."""

    def __init__(self, classes: dict[str, dict[str, str]] | None = None) -> None:
        self._classes = dict(classes or {})

    def _declared(self, usage: str) -> str | None:
        # Règle de C# : `[X]` désigne la classe `XAttribute`, à défaut `X`.
        for candidate in (f"{usage}Attribute", usage):
            if candidate in self._classes:
                return candidate
        return None

    def resolve(self, usage: str) -> tuple[bool | None, str]:
        """(dérive de `RouteAttribute` ?, description de la classe) : True s'il en
        dérive, sur un niveau ou plusieurs ; False si sa chaîne reste dans la source sans
        y arriver, ou boucle ; None si sa classe, ou une classe de sa chaîne, n'est pas
        dans la source (paquet NuGet) : on ne sait pas."""
        name = self._declared(usage)
        if name is None:
            return None, ""
        description = self._classes[name].get("doc", "")
        seen = {name}
        current = name
        while True:
            base = self._classes[current].get("base", "")
            if base == _ROUTE_BASE:
                return True, description
            if not base or base == _ATTRIBUTE_ROOT or base in seen:
                # Sans base ou bouclée (`A : B`, `B : A`, code qui ne compile pas) :
                # aucune route, et la lecture s'arrête au lieu de tourner en rond.
                return False, description
            if base not in self._classes:
                return None, description
            seen.add(base)
            current = base

    def placing(self, attrs: list[_Attr], *, infer: bool) -> list[tuple[_Attr, _RouteMark | None]]:
        """Les attributs qui donnent un gabarit comme `[Route]`, dans l'ordre écrit :
        `[Route]` lui-même (sans marque) et les attributs de route maison (avec leur
        marque). `infer` (actions seulement, ticket 59235e4e) : une classe absente de la
        source dont le nom finit par `Route` et dont le premier argument est un texte est
        prise pour un attribut de route, marquée `inferred` ; sans ce repli, ses actions
        restaient en collision sans explication."""
        out: list[tuple[_Attr, _RouteMark | None]] = []
        for attr in attrs:
            if attr.name == "Route":
                out.append((attr, None))
                continue
            derived, description = self.resolve(attr.name)
            if derived:
                out.append((attr, _RouteMark(attr.name, description)))
            elif derived is None and infer and attr.name.endswith("Route"):
                positional = attr.positional()
                if positional and positional[0].parts is not None:
                    out.append((attr, _RouteMark(attr.name, description, inferred=True)))
        return out


def _route_mark(placing: list[tuple[_Attr, _RouteMark | None]]) -> _RouteMark | None:
    """La marque d'un ensemble d'attributs de route : celle du dernier attribut maison,
    le même que `[Route]` retient pour le gabarit quand il y en a plusieurs."""
    return next((mark for _attr, mark in reversed(placing) if mark is not None), None)


def _authorize(attrs: list[_Attr], table: ConstantTable, scope: str) -> list[dict[str, Any]]:
    """Les exigences des `[Authorize]` : politique (argument positionnel ou `Policy`),
    rôles (`Roles`, l'un d'eux suffit), schémas d'authentification."""
    items: list[dict[str, Any]] = []
    for attr in _named(attrs, AUTHORIZE):
        positional = attr.positional()
        item = authorization_item(
            policy=_value(
                attr.named("Policy") or (positional[0] if positional else None), table, scope
            ),
            roles=_value(attr.named("Roles"), table, scope),
            schemes=_value(attr.named("AuthenticationSchemes"), table, scope),
        )
        items.append(item)
    return items


def _authorization(items: list[dict[str, Any]], anonymous: bool) -> dict[str, Any] | None:
    """L'autorisation du format commun : `[AllowAnonymous]` l'emporte sur tout
    `[Authorize]` (règle d'ASP.NET Core) ; sans aucun des deux, inconnue (None) — jamais
    anonyme par défaut, une règle globale peut s'appliquer."""
    if anonymous:
        return {"anonymous": True}
    unique: list[dict[str, Any]] = []
    for item in items:
        if item not in unique:
            unique.append(item)
    return {"requires": unique} if unique else None


@dataclass
class _Controller:
    """Ce qu'un contrôleur donne à toutes ses actions."""

    template: str | None
    area: str | None
    tags: list[str]
    authorize: list[dict[str, Any]]
    anonymous: bool
    responses: list[_Attr]
    produces: list[str]
    consumes: list[str]
    deprecated: bool
    # Attribut de route maison de la classe : marque les actions qui n'en ont pas.
    mark: _RouteMark | None = None


def _controller(
    info: _Type, table: ConstantTable, route_attributes: _RouteAttributes | None = None
) -> _Controller | None:
    """Un contrôleur ASP.NET : classe dérivant de `ControllerBase` / `Controller` ou
    portant `[ApiController]` ; None sinon."""
    names = {a.name for a in info.attrs}
    if "ApiController" not in names and not any(b in CONTROLLER_BASES for b in info.bases):
        return None
    scope = info.qualified
    # Pas de repli par le nom sur une classe : le ticket 59235e4e le réserve aux
    # actions, où un verbe HTTP confirme qu'il s'agit bien d'un point d'entrée.
    placing = (route_attributes or _RouteAttributes()).placing(info.attrs, infer=False)
    routes = [attr for attr, _mark in placing]
    areas = [a.positional()[0] for a in _named(info.attrs, AREA) if a.positional()]
    area = table.evaluate(areas[0].parts, scope) if areas else None
    name = info.name.removesuffix("Controller") or info.name
    tags = _strings(_named(info.attrs, "Tags"), table, scope) or [
        f"{area}/{name}" if area else name
    ]
    return _Controller(
        template=_template(routes[-1] if routes else None, table, scope),
        area=area,
        tags=tags,
        authorize=_authorize(info.attrs, table, scope),
        anonymous=ALLOW_ANONYMOUS in names,
        responses=_named(info.attrs, "ProducesResponseType"),
        produces=_strings(_named(info.attrs, "Produces"), table, scope),
        consumes=_strings(_named(info.attrs, "Consumes"), table, scope),
        deprecated="Obsolete" in names,
        mark=_route_mark(placing),
    )


def _routes(
    method: _Method,
    table: ConstantTable,
    scope: str,
    placing: list[tuple[_Attr, _RouteMark | None]] | None = None,
) -> list[tuple[str, str | None]]:
    """(verbe, gabarit) de chaque verbe d'une action : un `[HttpGet]`, `[HttpHead]`…
    chacun, et chaque verbe d'un `[AcceptVerbs]` ; une action sans gabarit propre prend
    celui de son `[Route]`, ou d'un attribut de route maison (`placing`, ticket
    59235e4e) : même règle, puisque pour ASP.NET Core c'est un `RouteAttribute`."""
    own = (
        [attr for attr, _mark in placing] if placing is not None else _named(method.attrs, "Route")
    )
    fallback = _template(own[-1], table, scope) if own else None
    out: list[tuple[str, str | None]] = []
    for attr in method.attrs:
        if attr.name in HTTP_ATTRIBUTES:
            template = _template(attr, table, scope)
            pair = (HTTP_ATTRIBUTES[attr.name], fallback if template is None else template)
            if pair not in out:
                out.append(pair)
        elif attr.name == "AcceptVerbs":
            route = attr.named("Route")
            value = table.evaluate(route.parts, scope) if route is not None else None
            template = None if route is None else (UNKNOWN if value is None else value)
            for arg in attr.positional():
                verb = (table.evaluate(arg.parts, scope) or "").upper()
                pair = (verb, fallback if template is None else template)
                if verb in HTTP_ATTRIBUTES.values() and pair not in out:
                    out.append(pair)
    return out


def _responses(attrs: list[_Attr], generics: set[str], known: _Known) -> dict[int, dict[str, Any]]:
    """Les réponses déclarées par `[ProducesResponseType]` (`typeof(T)` ou forme
    générique, code en nombre ou en constante), par code ; un code illisible est ignoré."""
    out: dict[int, dict[str, Any]] = {}
    for attr in _named(attrs, "ProducesResponseType"):
        type_ref, type_text = attr.generic, attr.generic_text
        status: int | None = None
        for arg in attr.args:
            if arg.type_ref is not None and arg.name in (None, "Type"):
                type_ref, type_text = arg.type_ref, arg.type_text
            elif arg.name in (None, "StatusCode") and status is None:
                status = status_code(arg.text)
        if status is None:
            continue
        item: dict[str, Any] = {"status": status}
        if type_ref is not None:
            schema, _, _ = _ref_schema(type_ref, generics=generics, known=known)
            item.update(type=type_text, schema=schema)
        out[status] = item
    return out


def _bind(
    params: list[_Param],
    items: list[dict[str, Any]],
    route: str | None,
    table: ConstantTable,
    scope: str,
) -> list[dict[str, Any]]:
    """Les paramètres d'un point d'entrée HTTP avec leur provenance (`in`), leur nom
    côté HTTP s'il diffère, et `required` : paramètre de chemin, `[Required]`,
    `[BindRequired]`, ou corps non nullable sans valeur par défaut."""
    optional_segments = optional_route_parameters(route)
    out: list[dict[str, Any]] = []
    for param, item in zip(params, items, strict=True):
        bound = dict(item)
        explicit: str | None = None
        http_name: str | None = None
        required_attr = False
        for attr in param.attrs:
            if attr.name in BINDING_ATTRIBUTES:
                explicit = BINDING_ATTRIBUTES[attr.name]
                named = attr.named("Name")
                http_name = table.evaluate(named.parts, scope) if named else None
            elif attr.name in ("Required", "BindRequired"):
                required_attr = True
        ref = param.type_ref
        inner = ref.inner.name if ref.kind == "array" and ref.inner is not None else ""
        where = binding_of(
            explicit=explicit,
            name=param.name,
            type_name=ref.name,
            kind=ref.kind,
            inner_name=inner,
            route=route,
        )
        bound["in"] = where
        if http_name and http_name != param.name:
            bound["httpName"] = http_name
        if where != "none":
            if required_attr:
                required = True
            elif param.optional or ref.nullable:
                required = False
            elif where == "path":
                required = (http_name or param.name) not in optional_segments
            else:
                required = where == "body"
            if required:
                bound["required"] = True
        out.append(bound)
    return out


def _http_functions(
    info: _Type,
    method: _Method,
    controller: _Controller,
    base: dict[str, Any],
    known: _Known,
    table: ConstantTable,
    route_attributes: _RouteAttributes | None = None,
) -> list[dict[str, Any]]:
    """Une fonction par verbe d'une action de contrôleur (même nom, point d'entrée et
    provenance des paramètres propres) ; vide si la méthode n'est pas une action."""
    if method.visibility != "public":
        return []
    scope = info.qualified
    names = {a.name for a in method.attrs}
    generics = set(info.generics) | set(method.generics)
    authorization = _authorization(
        controller.authorize + _authorize(method.attrs, table, scope),
        controller.anonymous or ALLOW_ANONYMOUS in names,
    )
    responses = _responses(controller.responses, generics, known)
    responses.update(_responses(method.attrs, generics, known))
    # Règle d'ASP.NET Core : un `[ProducesResponseType(200)]` (ou 201) sans type
    # prend le type de retour de l'action.
    if method.result is not None:
        for code in (200, 201):
            if code in responses and "schema" not in responses[code]:
                schema, _, _ = _ref_schema(method.result, generics=generics, known=known)
                responses[code] = {**responses[code], "schema": schema}
    produces = _strings(_named(method.attrs, "Produces"), table, scope) or controller.produces
    consumes = _strings(_named(method.attrs, "Consumes"), table, scope) or controller.consumes
    tags = _strings(_named(method.attrs, "Tags"), table, scope) or controller.tags
    placing = (route_attributes or _RouteAttributes()).placing(method.attrs, infer=True)
    # Gael : l'attribut maison « sert juste à marquer les méthodes pour dire quelles
    # sont exposées à l'extérieur » ; la marque reste donc même quand le gabarit du
    # verbe l'emporte sur le sien.
    mark = _route_mark(placing) or controller.mark
    functions: list[dict[str, Any]] = []
    for verb, template in _routes(method, table, scope, placing):
        route = controller_route(
            controller.template,
            template,
            controller=info.name,
            action=method.name,
            area=controller.area,
        )
        entry: dict[str, Any] = {"kind": "http", "verb": verb, "route": route, "tags": tags}
        if controller.area:
            entry["area"] = controller.area
        if authorization is not None:
            entry["authorization"] = authorization
        if responses:
            entry["responses"] = [responses[code] for code in sorted(responses)]
        if produces:
            entry["produces"] = produces
        if consumes:
            entry["consumes"] = consumes
        if controller.deprecated or "Obsolete" in names:
            entry["deprecated"] = True
        if mark is not None:
            entry["routeAttribute"] = mark.entry()
        function = dict(base)
        if method.params:
            function["parameters"] = _bind(method.params, base["parameters"], route, table, scope)
        function["entryPoint"] = entry
        functions.append(function)
    return functions


def _result_ref(src: bytes, node: Node | None) -> _TypeRef | None:
    """Le vrai résultat d'une méthode : `Task<Commande>`, `ActionResult<Commande>`
    → `Commande` ; `IAsyncEnumerable<T>` → liste de T ; None sans résultat (`void`,
    `Task`, `IActionResult`…)."""
    node = _unqualified(node)
    while node is not None and node.type == "generic_name":
        ident = next((c for c in node.named_children if c.type == "identifier"), None)
        base = _text(src, ident)
        if base not in _WRAPPERS:
            break
        arglist = next((c for c in node.named_children if c.type == "type_argument_list"), None)
        args = [c for c in (arglist.named_children if arglist else []) if c.type != "comment"]
        if not args:
            return None
        if base == "IAsyncEnumerable":
            return _TypeRef("array", inner=_type_ref(src, args[0]))
        node = _unqualified(args[0])
    if node is None or _text(src, node) in _NO_RESULT:
        return None
    return _type_ref(src, node)


def _function_entry(method: _Method, info: _Type, known: _Known) -> dict[str, Any]:
    generics = set(info.generics) | set(method.generics)
    entry: dict[str, Any] = {"name": method.name, "visibility": method.visibility}
    if method.visibility_source:
        entry["visibilitySource"] = method.visibility_source
    if method.static:
        entry["static"] = True
    if method.is_async:
        entry["async"] = True
    if method.params:
        entry["parameters"] = []
        for param in method.params:
            schema, _, _ = _ref_schema(param.type_ref, generics=generics, known=known)
            item: dict[str, Any] = {"name": param.name, "type": param.type_text, "schema": schema}
            if param.optional:
                item["optional"] = True
            entry["parameters"].append(item)
    if method.returns_text and method.returns_text != "void":
        returns: dict[str, Any] = {"type": method.returns_text}
        if method.result is not None:
            schema, _, _ = _ref_schema(method.result, generics=generics, known=known)
            returns["schema"] = schema
        entry["returns"] = returns
    if method.doc:
        entry["description"] = method.doc
    if method.attributes:
        entry["annotations"] = [a["nom"] for a in method.attributes]
    if method.file:
        entry["source"] = {"file": method.file, "line": method.line}
    return entry


def _functions_document(
    info: _Type,
    known: _Known,
    table: ConstantTable | None = None,
    route_attributes: _RouteAttributes | None = None,
) -> dict[str, Any] | None:
    """Le `<clé>.extend.yaml` d'un type : ses méthodes (une par verbe pour une action
    de contrôleur) et son point d'entrée ; None s'il n'a ni l'un ni l'autre."""
    table = table or ConstantTable({})
    task = {"kind": "task"} if any(b in TASK_BASES for b in info.bases) else None
    if not info.methods and not task:
        return None
    controller = _controller(info, table, route_attributes)
    methods: list[dict[str, Any]] = []
    for method in info.methods:
        base = _function_entry(method, info, known)
        actions = (
            _http_functions(info, method, controller, base, known, table, route_attributes)
            if controller
            else []
        )
        methods += actions or [base]
    doc: dict[str, Any] = {}
    if methods:
        doc["methods"] = methods
    if task:
        doc["entryPoint"] = task
    return doc


# --- Minimal API : fonctions libres, par fichier --------------------------------------------


def _invocations(node: Node) -> list[Node]:
    found: list[Node] = []
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type == "invocation_expression":
            found.append(current)
        stack.extend(current.named_children)
    return found


def _arguments(node: Node) -> list[Node]:
    args = node.child_by_field_name("arguments")
    return [
        a.named_children[0]
        for a in (args.named_children if args is not None else [])
        if a.type == "argument" and a.named_children
    ]


@dataclass
class _Chain:
    """Ce que les appels chaînés d'une minimal API posent sur ses points d'entrée :
    préfixe des `MapGroup` (None s'il ne se lit pas), `RequireAuthorization`,
    `AllowAnonymous`, `WithTags`, `Produces`."""

    prefix: str | None = ""
    authorize: list[dict[str, Any]] = field(default_factory=list)
    anonymous: bool = False
    tags: list[str] = field(default_factory=list)
    responses: dict[int, dict[str, Any]] = field(default_factory=dict)


def _call_parts(src: bytes, node: Node) -> tuple[Node, str, Node] | None:
    """(récepteur, nom sans arguments de type, nœud du nom) d'un appel `r.Nom(...)`."""
    function = node.child_by_field_name("function")
    if function is None or function.type != "member_access_expression":
        return None
    receiver = function.child_by_field_name("expression")
    name = function.child_by_field_name("name")
    if receiver is None or name is None:
        return None
    return receiver, _text(src, name).split("<", 1)[0], name


def _require_item(src: bytes, arg: Node, table: ConstantTable, scope: str) -> dict[str, Any]:
    """L'exigence d'un argument de `RequireAuthorization` : nom de politique, ou
    `new AuthorizeAttribute { Roles = … }` ; tout autre argument (lambda de
    politique, variable) garde son texte, non lu."""
    parts = _string_parts(src, arg)
    if parts is not None:
        return authorization_item(policy=(_text(src, arg), table.evaluate(parts, scope)))
    if arg.type == "object_creation_expression":
        type_name = _simple_base(src, arg.child_by_field_name("type"))
        if type_name.removesuffix("Attribute") == AUTHORIZE:
            values: dict[str, tuple[str, str | None]] = {}
            ctor = arg.child_by_field_name("arguments")
            ctor_args = _arguments(arg) if ctor is not None else []
            if ctor_args:
                first = ctor_args[0]
                values["Policy"] = (
                    _text(src, first),
                    table.evaluate(_string_parts(src, first), scope),
                )
            init = arg.child_by_field_name("initializer")
            for assign in init.named_children if init is not None else []:
                if assign.type != "assignment_expression":
                    continue
                right = assign.child_by_field_name("right")
                key = _text(src, assign.child_by_field_name("left"))
                values[key] = (_text(src, right), table.evaluate(_string_parts(src, right), scope))
            return authorization_item(
                policy=values.get("Policy"),
                roles=values.get("Roles"),
                schemes=values.get("AuthenticationSchemes"),
            )
    return {"unresolved": [_text(src, arg)]}


def _apply_call(
    src: bytes,
    chain: _Chain,
    name: str,
    name_node: Node,
    call: Node,
    table: ConstantTable,
    scope: str,
) -> None:
    args = _arguments(call)
    if name == "RequireAuthorization":
        chain.authorize += [_require_item(src, a, table, scope) for a in args] or [{}]
    elif name == "AllowAnonymous":
        chain.anonymous = True
    elif name == "WithTags":
        for arg in args:
            value = table.evaluate(_string_parts(src, arg), scope)
            if value and value not in chain.tags:
                chain.tags.append(value)
    elif name == "Produces":
        status = status_code(_text(src, args[0])) if args else 200
        if status is None:
            return
        item: dict[str, Any] = {"status": status}
        if name_node.type == "generic_name":
            arglist = next(
                (c for c in name_node.named_children if c.type == "type_argument_list"), None
            )
            type_args = [c for c in (arglist.named_children if arglist else []) if c.is_named]
            if type_args:
                schema, _, _ = _ref_schema(_type_ref(src, type_args[0]), generics=set(), known={})
                item.update(type=_text(src, type_args[0]), schema=schema)
        chain.responses[status] = item


def _receiver_chain(
    src: bytes,
    node: Node | None,
    variables: dict[str, Node],
    table: ConstantTable,
    scope: str,
    depth: int = 0,
) -> _Chain:
    """Ce qu'accumule le récepteur d'un `MapGet`… : `MapGroup` et appels chaînés,
    directs ou par une variable locale."""
    if node is None:
        return _Chain()
    if depth > 20:
        return _Chain(prefix=None)
    if node.type == "identifier":
        bound = variables.get(_text(src, node))
        if bound is None:
            return _Chain()
        return _receiver_chain(src, bound, variables, table, scope, depth + 1)
    if node.type == "invocation_expression":
        call = _call_parts(src, node)
        if call is None:
            return _Chain()
        receiver, name, name_node = call
        chain = _receiver_chain(src, receiver, variables, table, scope, depth + 1)
        if name == "MapGroup":
            args = _arguments(node)
            own = table.evaluate(_string_parts(src, args[0]), scope) if args else None
            chain.prefix = join_routes(chain.prefix, own) if own is not None else None
        else:
            _apply_call(src, chain, name, name_node, node, table, scope)
        return chain
    if node.type == "member_access_expression":
        inner = node.child_by_field_name("expression")
        return _receiver_chain(src, inner, variables, table, scope, depth + 1)
    return _Chain()


def _endpoint_chain(src: bytes, call_node: Node, table: ConstantTable, scope: str) -> _Chain:
    """Les appels chaînés **après** un `MapGet(...)` : `.RequireAuthorization()`,
    `.AllowAnonymous()`, `.WithTags(...)`, `.Produces<T>(...)`."""
    chain = _Chain()
    node = call_node
    while True:
        parent = node.parent
        if parent is None or parent.type != "member_access_expression":
            break
        expression = parent.child_by_field_name("expression")
        outer = parent.parent
        if expression is None or expression.id != node.id or outer is None:
            break
        function = outer.child_by_field_name("function")
        if outer.type != "invocation_expression" or function is None or function.id != parent.id:
            break
        name_node = parent.child_by_field_name("name")
        if name_node is None:
            break
        _apply_call(
            src, chain, _text(src, name_node).split("<", 1)[0], name_node, outer, table, scope
        )
        node = outer
    return chain


def _scope_of(src: bytes, node: Node) -> str:
    """Le nom qualifié du type (ou de l'espace de noms) où un appel est écrit : c'est
    là qu'un nom de constante seul se cherche."""
    names: list[str] = []
    current = node.parent
    while current is not None:
        if current.type in _KINDS or current.type == "namespace_declaration":
            name = _text(src, current.child_by_field_name("name"))
            if name:
                names.insert(0, name)
        current = current.parent
    root = node
    while root.parent is not None:
        root = root.parent
    file_scoped = next(
        (c for c in root.named_children if c.type == "file_scoped_namespace_declaration"), None
    )
    if file_scoped is not None:
        names.insert(0, _text(src, file_scoped.child_by_field_name("name")))
    return ".".join(names)


def file_context(raw: bytes) -> dict[str, Any]:
    """L'espace de noms et les `using` d'un fichier, comme `x-namespace` et `x-usings`
    pour une classe : le socle s'en sert pour départager deux types homonymes cités par
    ses fonctions libres (ticket b4c35929). L'espace de noms n'est donné que s'il est
    seul dans le fichier."""
    root = ts_parse("csharp", raw).root_node
    namespaces: list[str] = []
    usings: tuple[str, ...] = _level_usings(raw, root, ())
    stack = [root]
    while stack:
        node = stack.pop()
        for child in node.named_children:
            if child.type in ("namespace_declaration", "file_scoped_namespace_declaration"):
                name = _text(raw, child.child_by_field_name("name"))
                if name and name not in namespaces:
                    namespaces.append(name)
                usings = _level_usings(raw, child, usings)
                body = child.child_by_field_name("body")
                if body is not None:
                    usings = _level_usings(raw, body, usings)
                    stack.append(body)
    out: dict[str, Any] = {}
    if len(namespaces) == 1:
        out["namespace"] = namespaces[0]
    if usings:
        out["usings"] = list(usings)
    return out


def minimal_api(path: str, raw: bytes, table: ConstantTable | None = None) -> list[dict[str, Any]]:
    """Les points d'entrée minimal API d'un fichier : `MapGet`, `MapPost`,
    `MapPut`, `MapPatch`, `MapDelete`, avec le préfixe des `MapGroup`. Le nom est
    celui du gestionnaire (groupe de méthodes), sinon « VERBE route ». Les appels
    chaînés sur le groupe ou sur le point d'entrée (`RequireAuthorization`,
    `AllowAnonymous`, `WithTags`, `Produces`) et les attributs de la lambda
    (`[Authorize]`, `[FromBody]`…) complètent le point d'entrée (ticket a3be8bb0)."""
    if b"Map" not in raw:
        return []
    table = table or ConstantTable({})
    tree = ts_parse("csharp", raw)
    root = tree.root_node
    variables: dict[str, Node] = {}
    stack = [root]
    while stack:
        current = stack.pop()
        if current.type == "variable_declarator":
            bound = current.child_by_field_name("name") or (
                current.named_children[0] if current.named_children else None
            )
            value = next((c for c in current.named_children[1:] if c.is_named), None)
            if bound is not None and value is not None:
                variables[_text(raw, bound)] = value
        stack.extend(current.named_children)
    functions: list[dict[str, Any]] = []
    for call_node in _invocations(root):
        call = _call_parts(raw, call_node)
        if call is None or call[1] not in MAP_METHODS:
            continue
        receiver, method, _name = call
        args = _arguments(call_node)
        if not args:
            continue
        scope = _scope_of(raw, call_node)
        verb = MAP_METHODS[method]
        group = _receiver_chain(raw, receiver, variables, table, scope)
        route = join_routes(group.prefix, table.evaluate(_string_parts(raw, args[0]), scope))
        handler = args[1] if len(args) > 1 else None
        if handler is not None and handler.type == "identifier":
            name = _text(raw, handler)
        elif handler is not None and handler.type == "member_access_expression":
            name = _text(raw, handler.child_by_field_name("name"))
        else:
            name = f"{verb} {route or '?'}"
        endpoint = _endpoint_chain(raw, call_node, table, scope)
        lambda_attrs = (
            _structured_attributes(raw, handler)
            if handler is not None and handler.type == "lambda_expression"
            else []
        )
        entry: dict[str, Any] = {"kind": "http", "verb": verb, "route": route}
        tags = [*group.tags, *(t for t in endpoint.tags if t not in group.tags)]
        tags += [t for t in _strings(_named(lambda_attrs, "Tags"), table, scope) if t not in tags]
        if tags:
            entry["tags"] = tags
        authorization = _authorization(
            group.authorize + endpoint.authorize + _authorize(lambda_attrs, table, scope),
            group.anonymous
            or endpoint.anonymous
            or ALLOW_ANONYMOUS in {a.name for a in lambda_attrs},
        )
        if authorization is not None:
            entry["authorization"] = authorization
        responses = {**group.responses, **endpoint.responses}
        if responses:
            entry["responses"] = [responses[code] for code in sorted(responses)]
        function: dict[str, Any] = {
            "name": name,
            "visibility": "public",
            "entryPoint": entry,
            "source": {"file": path, "line": call_node.start_point[0] + 1},
        }
        if handler is not None and handler.type == "lambda_expression":
            plist = handler.child_by_field_name("parameters")
            params: list[dict[str, Any]] = []
            typed: list[tuple[_Param, dict[str, Any]]] = []
            for param in plist.named_children if plist is not None else []:
                if param.type != "parameter":
                    continue
                ptype = param.child_by_field_name("type")
                pname = param.child_by_field_name("name")
                item: dict[str, Any] = {"name": _text(raw, pname)}
                if ptype is not None:
                    ref = _type_ref(raw, ptype)
                    schema, _, _ = _ref_schema(ref, generics=set(), known={})
                    item.update(type=_text(raw, ptype), schema=schema)
                    optional = pname is not None and any(
                        c.start_byte > pname.end_byte for c in param.named_children
                    )
                    typed.append(
                        (
                            _Param(
                                item["name"],
                                ref,
                                item["type"],
                                optional,
                                _structured_attributes(raw, param),
                            ),
                            item,
                        )
                    )
                params.append(item)
            if typed:
                bindings = _bind([p for p, _ in typed], [i for _, i in typed], route, table, scope)
                for (_param, item), new in zip(typed, bindings, strict=True):
                    item.clear()
                    item.update(new)
            if params:
                function["parameters"] = params
        functions.append(function)
    return functions


def _load_index(text: str | None, version: str) -> dict[str, Any]:
    """Les entrées par fichier d'un index du plugin, vides s'il est absent, illisible
    ou d'une autre version."""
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


def _all_constants(entries: dict[str, Any]) -> dict[str, Parts]:
    out: dict[str, Parts] = {}
    for entry in entries.values():
        if isinstance(entry, dict):
            out.update(entry.get("constants") or {})
    return out


def _all_attribute_classes(entries: dict[str, Any]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for entry in entries.values():
        if isinstance(entry, dict):
            out.update(entry.get("attributeClasses") or {})
    return out


@dataclass
class _ConstantsRun:
    """L'index des constantes d'un passage : son texte, toutes les constantes, les
    classes d'attribut de la source, et les fichiers inchangés à relire parce qu'une
    constante qu'ils nomment, ou la classe d'un attribut qu'ils emploient, a changé."""

    text: str
    constants: dict[str, Parts]
    stale: set[str]
    attribute_classes: dict[str, dict[str, str]] = field(default_factory=dict)


def _constants_index(
    previous_text: str | None, files: dict[str, bytes], crcs: dict[str, str], force: bool
) -> _ConstantsRun:
    """L'index `constants-csharp.yaml` : par fichier, son empreinte, ses constantes et
    les constantes qu'il nomme. Un fichier inchangé reprend son entrée sans relecture.
    Une constante change quand sa **valeur** change (elle peut dépendre d'une autre) ;
    un fichier est à relire s'il nomme une constante de même nom final."""
    previous = _load_index(previous_text, _CONSTANTS_VERSION)
    entries: dict[str, Any] = {}
    for path in sorted(files):
        old = previous.get(path)
        if not force and isinstance(old, dict) and old.get("checksum") == crcs.get(path):
            entries[path] = old
            continue
        entry: dict[str, Any] = {"checksum": crcs.get(path, "")}
        try:
            root = ts_parse("csharp", files[path]).root_node
        except Exception:  # pragma: no cover - tree-sitter ne lève pas
            entries[path] = entry
            continue
        constants = _constants(files[path], root)
        uses = sorted(_uses(files[path], root))
        attribute_classes, attribute_uses = _attribute_facts(files[path], root)
        attributes = sorted(attribute_uses)
        if constants:
            entry["constants"] = constants
        if uses:
            entry["uses"] = uses
        if attribute_classes:
            entry["attributeClasses"] = attribute_classes
        if attributes:
            entry["attributes"] = attributes
        entries[path] = entry
    before = ConstantTable(_all_constants(previous))
    after = ConstantTable(_all_constants(entries))
    changed = {
        name.rsplit(".", 1)[-1]
        for name in before.names() | after.names()
        if before.value(name) != after.value(name)
    }
    stale = {
        path
        for path, entry in entries.items()
        if any(use.rsplit(".", 1)[-1] in changed for use in entry.get("uses") or [])
    }
    # Comme pour les constantes, on compare ce que chaque attribut employé **devient**
    # (route ou non, description), pas les déclarations : une base changée deux
    # maillons plus haut (`A : B`, `B : RouteAttribute`) fait relire les fichiers qui
    # emploient `[A]`.
    classes = _all_attribute_classes(entries)
    old_routes = _RouteAttributes(_all_attribute_classes(previous))
    new_routes = _RouteAttributes(classes)
    used = {name for entry in entries.values() for name in entry.get("attributes") or []}
    moved = {name for name in used if old_routes.resolve(name) != new_routes.resolve(name)}
    stale |= {
        path for path, entry in entries.items() if moved.intersection(entry.get("attributes") or [])
    }
    text = dump_schema({"language": "csharp", "version": _CONSTANTS_VERSION, "files": entries})
    return _ConstantsRun(
        text=text, constants=_all_constants(entries), stale=stale, attribute_classes=classes
    )


def _functions_index(
    previous_text: str | None,
    files: dict[str, bytes],
    crcs: dict[str, str],
    force: bool,
    *,
    table: ConstantTable | None = None,
    stale: AbstractSet[str] = frozenset(),
) -> str:
    """L'index `functions-csharp.yaml` : par fichier d'origine, son empreinte et
    ses fonctions libres. Un fichier inchangé reprend son entrée, sauf s'il nomme une
    constante qui a changé (`stale`)."""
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
        functions = minimal_api(path, files[path], table)
        if functions:
            entry: dict[str, Any] = {"checksum": crcs.get(path, ""), "functions": functions}
            entry.update(file_context(files[path]))
            entries[path] = entry
    return dump_schema({"language": "csharp", "version": _FUNCTIONS_VERSION, "files": entries})


# --- Construction du schéma --------------------------------------------------


# Types de la lecture : (nom court, arité) → clé de l'objet raw (ticket d7ae0640).
_Known = dict[tuple[str, int], str]


def _known_key(known: _Known, name: str, arity: int) -> str | None:
    """La clé du type que vise `name` écrit avec `arity` arguments : l'arité exacte
    d'abord (`Result<int>` vise `n-result-1`, pas `n-result`) ; à défaut, le seul
    type de ce nom dans la lecture, comme avant le départage par arité."""
    exact = known.get((name, arity))
    if exact is not None:
        return exact
    same = [key for (short, _arity), key in known.items() if short == name]
    return same[0] if len(same) == 1 else None


def _object_keys(types: dict[tuple[str, int], _Type]) -> None:
    """Pose la clé de chaque type. Décision de Gael (ticket d7ae0640) : un générique
    qui a un homonyme **non générique** prend un suffixe d'arité, lui seul (`Result`
    → `n-result`, `Result<T>` → `n-result-1`) ; un générique sans homonyme garde sa
    clé (`Box<T>` → `n-box`). Sans le suffixe, les deux étaient fondus en un objet.
    Deux génériques d'arités différentes sans non générique (`Result<T>`,
    `Result<T, E>`) : la décision ne dit rien, aucune forme n'est inventée ; ils ont
    la même clé et le moteur de collecte les met en `key_collision`."""
    plain = {qualified for qualified, arity in types if arity == 0}
    for (qualified, arity), info in types.items():
        base = _slug(qualified)
        info.key = f"{base}-{arity}" if arity and qualified in plain else base


def _ref_schema(
    ref: _TypeRef, *, generics: set[str], known: _Known
) -> tuple[dict[str, Any], bool, bool]:
    """(schéma, nullable, est_type_valeur)."""
    if ref.kind == "empty":
        return {}, ref.nullable, False
    if ref.kind == "array":
        inner, _, _ = _ref_schema(ref.inner or _TypeRef("empty"), generics=generics, known=known)
        return {"type": "array", "items": inner}, ref.nullable, False
    if ref.kind == "dict":
        value, _, _ = _ref_schema(ref.value or _TypeRef("empty"), generics=generics, known=known)
        return {"type": "object", "additionalProperties": value}, ref.nullable, False
    name = ref.name
    if name in generics:
        return {"x-generic-type": name}, ref.nullable, False
    if name in _PRIMITIVES:
        return dict(_PRIMITIVES[name]), ref.nullable, name in _VALUE_TYPES
    key = _known_key(known, name, ref.arity)
    if key is not None:
        return {"$ref": schema_file(key)}, ref.nullable, False
    return _unresolved(name, ref.arity), ref.nullable, False


def _unresolved(name: str, arity: int) -> dict[str, Any]:
    """Référence à un type d'un autre fichier : le nom tel qu'écrit, et le nombre
    d'arguments de type s'il y en a (ticket 6cca030b) — le socle vise l'objet de cette
    arité (`Result<int>` → `n-result-1`, pas `n-result`). Sans arité, le socle
    comprend 0 pour une référence écrite en C#."""
    return (
        {"x-unresolved-type": name, TYPE_ARITY_KEY: arity} if arity else {"x-unresolved-type": name}
    )


def _member_schema(
    member: _Member, *, generics: set[str], known: _Known
) -> tuple[dict[str, Any], bool]:
    schema, nullable, is_value = _ref_schema(member.type_ref, generics=generics, known=known)
    schema = dict(schema)
    schema["x-visibility"] = "public"
    if member.doc:
        schema["description"] = member.doc
    if member.max_length is not None:
        schema["maxLength"] = member.max_length
    if member.attributes:
        schema["x-annotations"] = member.attributes
    if nullable:
        required = False
    elif member.required_attr:
        required = True
    elif is_value:
        required = True
    elif "x-generic-type" in schema:
        required = False
    else:
        required = False
        schema["x-nullability"] = "unknown"
    return schema, required


def _build_schema(info: _Type, known: _Known) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "$id": schema_file(info.key),
        "title": info.name,
        "x-language": "csharp",
        "x-kind": info.kind,
        "x-visibility": info.visibility,
    }
    # Espace de noms d'origine (namespace C#, paquet Java/Kotlin, module TS/Python),
    # affiché tel quel par l'explorateur raw : le `$id`, slugifié, ne le rend pas.
    if info.namespace:
        schema["x-namespace"] = info.namespace
    # Namespaces importés par le fichier : le socle de résolution s'en sert pour
    # départager des homonymes (voir sources/schema_resolve.py).
    if info.usings:
        schema["x-usings"] = list(info.usings)
    if info.visibility_source:
        schema["x-visibility-source"] = info.visibility_source
    if info.doc:
        schema["description"] = info.doc
    if info.generics:
        schema["x-generic-parameters"] = info.generics
    if info.attributes:
        schema["x-annotations"] = info.attributes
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
        prop, is_required = _member_schema(member, generics=generics, known=known)
        properties[member.name] = prop
        if is_required:
            required.append(member.name)
    if properties:
        schema["properties"] = properties
    if required:
        schema["required"] = sorted(required)
    if info.bases:
        bases = [(b, _known_key(known, b, info.base_arity.get(b, 0))) for b in info.bases]
        schema["allOf"] = [
            {"$ref": schema_file(key)}
            if key is not None
            else _unresolved(b, info.base_arity.get(b, 0))
            for b, key in bases
        ]
    return schema


class CSharpParser:
    """Parseur C# fondé sur tree-sitter."""

    id = "csharp"
    cible = CIBLE_RAW
    label = "C#"
    # 1.4 : méthodes et points d'entrée (ticket f1cc03c4) — tout est relu une fois.
    # 1.5 : membres des enums (`x-enum-members`, ticket a972e813) ; le changement de
    # version fait relire les fichiers déjà collectés, sans migration à la main.
    # 1.6 : `x-namespace` complet, constructeur primaire, propriétés d'interface,
    # blocs `#if`, types écrits avec leur namespace, `required` (ticket d7ae0640).
    # 1.7 : clés des namespaces imbriqués (`a-b-c`) et des génériques homonymes
    # (`n-result-1`), décision de Gael (ticket d7ae0640) : ces objets changent de clé.
    # 1.8 : arité des références vers un autre fichier (`x-type-arity`, ticket 6cca030b),
    # que le socle lit pour départager `Result` et `Result<T>` ; aucune clé ne change.
    # 1.9 : contrat OpenAPI reconstruit (ticket a3be8bb0) — provenance des paramètres,
    # réponses, autorisation, Areas, une fonction par verbe, constantes lues.
    # 1.10 : attribut de route maison dérivé de `RouteAttribute` (ticket 59235e4e) — des
    # actions changent d'adresse et portent `routeAttribute` ; tout est relu une fois.
    version = f"1.10-ts{grammar_version('csharp')}"

    def __init__(
        self,
        constants: dict[str, Parts] | None = None,
        attribute_classes: dict[str, dict[str, str]] | None = None,
    ) -> None:
        # Les constantes et les classes d'attribut de **tous** les fichiers du passage,
        # lues par `run()` dans son index ; une instance par passage (celle du registre
        # reste vide).
        self._constants: dict[str, Parts] = dict(constants or {})
        self._attribute_classes: dict[str, dict[str, str]] = dict(attribute_classes or {})

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        crcs = {row.path: row.crc for row in context.files}
        previous_constants = context.raw.read_index(CONSTANTS_INDEX)
        constants = _constants_index(previous_constants, context.contents, crcs, context.force)
        parser = CSharpParser(constants.constants, constants.attribute_classes)
        result = schema_plugin_run(context, parser, stale=lambda _previous: constants.stale)
        if constants.text != previous_constants:
            result.writes.append(OutputAction(path=CONSTANTS_INDEX, content=constants.text))
        # Fonctions libres (minimal API) : l'index du plugin, par fichier ; le
        # socle les range dans le `.extend.yaml` de leur module.
        previous = context.raw.read_index(FUNCTIONS_INDEX)
        text = _functions_index(
            previous,
            context.contents,
            crcs,
            context.force,
            table=ConstantTable(constants.constants),
            stale=constants.stale,
        )
        if text != previous:
            result.writes.append(OutputAction(path=FUNCTIONS_INDEX, content=text))
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def linked_destinations(self, destination: str) -> set[str]:
        """La clé d'un générique suffixé (`n-result-1`) dépend de son homonyme non
        générique (`n-result`), peut-être écrit dans un autre fichier (ticket 6cca030b) :
        quand celui-ci change ou disparaît, le moteur relit le fichier du générique avec
        lui. Une clé ordinaire terminée par un nombre (`api-2`) ne coûte au pire qu'une
        relecture de plus."""
        if not is_schema_name(destination):
            return set()
        base, sep, digits = schema_key(destination).rpartition("-")
        return {schema_file(base)} if sep and base and digits.isdigit() else set()

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        # Par (nom qualifié, arité) : deux parts d'une classe partielle ont la même
        # arité ; `Result` et `Result<T>` sont deux types (ticket d7ae0640).
        merged: dict[tuple[str, int], _Type] = {}
        sources: dict[tuple[str, int], set[str]] = {}
        constants = dict(self._constants)
        attribute_classes = dict(self._attribute_classes)
        for path, raw in sorted(files.items()):
            try:
                tree = ts_parse("csharp", raw)
            except Exception as exc:  # pragma: no cover - tree-sitter ne lève pas
                raise ParserError("syntax") from exc
            constants.update(_constants(raw, tree.root_node))
            attribute_classes.update(_attribute_facts(raw, tree.root_node)[0])
            for info in _extract_file(raw, tree.root_node):
                for method in info.methods:
                    method.file = path
                ident = (info.qualified, len(info.generics))
                if ident in merged:
                    merged[ident].merge(info)
                else:
                    merged[ident] = info
                sources.setdefault(ident, set()).add(path)
        _object_keys(merged)
        known: _Known = {(info.name, arity): info.key for (_q, arity), info in merged.items()}
        table = ConstantTable(constants)
        route_attributes = _RouteAttributes(attribute_classes)
        objects: list[ParsedObject] = []
        for ident, info in sorted(merged.items()):
            functions = _functions_document(info, known, table, route_attributes)
            objects.append(
                ParsedObject(
                    key=info.key,
                    sources=sorted(sources[ident]),
                    schema=dump_schema(_build_schema(info, known)),
                    extend=dump_functions(functions) if functions else None,
                )
            )
        return objects
