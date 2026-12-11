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
from dataclasses import dataclass, field
from typing import Any

import structlog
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
    TYPE_ARITY_KEY,
    SchemaReadError,
    dump_schema,
    is_schema_name,
    load_schema,
    schema_file,
    schema_key,
)
from ossie_studio.parsers.csharp_entrypoints import (
    CONTROLLER_BASES,
    HTTP_ATTRIBUTES,
    MAP_METHODS,
    TASK_BASES,
    controller_route,
    join_routes,
    literal,
    template_of,
)
from ossie_studio.parsers.enum_members import ENUM_MEMBERS_KEY, enum_member, literal_value
from ossie_studio.parsers.treesitter import grammar_version, node_text
from ossie_studio.parsers.treesitter import parse as ts_parse

log = structlog.get_logger(__name__)

_GLOBS = ["**/*.cs"]
_SLUG = re.compile(r"[^a-zA-Z0-9]+")
# Index des fonctions libres (minimal API), par fichier d'origine.
FUNCTIONS_INDEX = "functions-csharp.yaml"
_FUNCTIONS_VERSION = "1"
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
class _Param:
    name: str
    type_ref: _TypeRef
    type_text: str
    optional: bool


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
    entry: dict[str, Any] | None = None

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
    # Point d'entrée porté par le type lui-même (service d'arrière-plan).
    entry: dict[str, Any] | None = None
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
        if not self.doc:
            self.doc = other.doc
        self.usings += [u for u in other.usings if u not in self.usings]
        signatures = {m.signature() for m in self.methods}
        self.methods += [m for m in other.methods if m.signature() not in signatures]
        self.entry = self.entry or other.entry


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
_XML_LINK = re.compile(r"<see\s+href\s*=\s*\"[^\"]*\"\s*>(.*?)</see>", re.DOTALL)
_XML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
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
    match = re.search(r"<summary>(.*?)</summary>", blob, re.DOTALL)
    return _xml_text(match.group(1) if match else blob)


def _doc_params(src: bytes, node: Node) -> dict[str, str]:
    """`<param name="X">…</param>` du commentaire d'un type : la doc des
    paramètres d'un record positionnel, qui deviennent ses propriétés."""
    blob = _doc_blob(src, node)
    return {
        m.group(1): _xml_text(m.group(2))
        for m in re.finditer(r'<param\s+name\s*=\s*"([^"]+)"\s*>(.*?)</param>', blob, re.DOTALL)
    }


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
        _entry_points(info)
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
                _Param(_text(src, pname), _type_ref(src, ptype), _text(src, ptype), optional)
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
            )
        )
    return methods


def _short(name: str) -> str:
    return name.rsplit(".", 1)[-1].removesuffix("Attribute")


def _entry_points(info: _Type) -> None:
    """Contrôleurs ASP.NET (actions `[HttpGet]`…, route = `[Route]` de la classe +
    gabarit de la méthode) et services d'arrière-plan (point d'entrée « tâche »
    porté par la classe)."""
    attrs = {_short(a["nom"]): a["arguments"] for a in info.attributes}
    if any(b in TASK_BASES for b in info.bases):
        info.entry = {"kind": "task"}
    is_controller = "ApiController" in attrs or any(b in CONTROLLER_BASES for b in info.bases)
    if not is_controller:
        return
    class_template = template_of(attrs["Route"]) if "Route" in attrs else None
    for method in info.methods:
        if method.visibility != "public":
            continue
        own = {_short(a["nom"]): a["arguments"] for a in method.attributes}
        verbs = [(HTTP_ATTRIBUTES[n], args) for n, args in own.items() if n in HTTP_ATTRIBUTES]
        if not verbs:
            continue
        verb, args = verbs[0]
        template = template_of(args)
        if template is None and "Route" in own:
            template = template_of(own["Route"])
        method.entry = {
            "kind": "http",
            "verb": verb,
            "route": controller_route(
                class_template, template, controller=info.name, action=method.name
            ),
        }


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
    if method.entry:
        entry["entryPoint"] = dict(method.entry)
    return entry


def _functions_document(info: _Type, known: _Known) -> dict[str, Any] | None:
    """Le `<clé>.extend.yaml` d'un type : ses méthodes et son point d'entrée ;
    None s'il n'a ni l'un ni l'autre (pas de fichier)."""
    if not info.methods and not info.entry:
        return None
    doc: dict[str, Any] = {}
    if info.methods:
        doc["methods"] = [_function_entry(m, info, known) for m in info.methods]
    if info.entry:
        doc["entryPoint"] = dict(info.entry)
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


def _member_call(src: bytes, node: Node) -> tuple[Node, str] | None:
    """(récepteur, nom) d'un appel `récepteur.Nom(...)`."""
    function = node.child_by_field_name("function")
    if function is None or function.type != "member_access_expression":
        return None
    receiver = function.child_by_field_name("expression")
    name = function.child_by_field_name("name")
    if receiver is None or name is None:
        return None
    return receiver, _text(src, name).split("<", 1)[0]


def _group_prefix(src: bytes, node: Node, variables: dict[str, Node], depth: int = 0) -> str | None:
    """Le préfixe accumulé par les `MapGroup` d'un récepteur (directs ou par une
    variable locale) ; None si un préfixe n'est pas un littéral."""
    if depth > 20:
        return None
    if node.type == "identifier":
        bound = variables.get(_text(src, node))
        return _group_prefix(src, bound, variables, depth + 1) if bound is not None else ""
    if node.type == "invocation_expression":
        call = _member_call(src, node)
        if call is not None:
            receiver, name = call
            outer = _group_prefix(src, receiver, variables, depth + 1)
            if name == "MapGroup":
                args = _arguments(node)
                own = literal(_text(src, args[0])) if args else None
                return join_routes(outer, own) if own is not None else None
            return outer
    if node.type == "member_access_expression":
        inner = node.child_by_field_name("expression")
        return _group_prefix(src, inner, variables, depth + 1) if inner is not None else ""
    return ""


def minimal_api(path: str, raw: bytes) -> list[dict[str, Any]]:
    """Les points d'entrée minimal API d'un fichier : `MapGet`, `MapPost`,
    `MapPut`, `MapPatch`, `MapDelete`, avec le préfixe des `MapGroup`. Le nom est
    celui du gestionnaire (groupe de méthodes), sinon « VERBE route »."""
    if b"Map" not in raw:
        return []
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
        call = _member_call(raw, call_node)
        if call is None or call[1] not in MAP_METHODS:
            continue
        receiver, method = call
        args = _arguments(call_node)
        if not args:
            continue
        verb = MAP_METHODS[method]
        route = join_routes(_group_prefix(raw, receiver, variables), literal(_text(raw, args[0])))
        handler = args[1] if len(args) > 1 else None
        if handler is not None and handler.type == "identifier":
            name = _text(raw, handler)
        elif handler is not None and handler.type == "member_access_expression":
            name = _text(raw, handler.child_by_field_name("name"))
        else:
            name = f"{verb} {route or '?'}"
        function: dict[str, Any] = {
            "name": name,
            "visibility": "public",
            "entryPoint": {"kind": "http", "verb": verb, "route": route},
            "source": {"file": path, "line": call_node.start_point[0] + 1},
        }
        if handler is not None and handler.type == "lambda_expression":
            plist = handler.child_by_field_name("parameters")
            params = []
            for param in plist.named_children if plist is not None else []:
                if param.type != "parameter":
                    continue
                ptype = param.child_by_field_name("type")
                item: dict[str, Any] = {"name": _text(raw, param.child_by_field_name("name"))}
                if ptype is not None:
                    schema, _, _ = _ref_schema(_type_ref(raw, ptype), generics=set(), known={})
                    item.update(type=_text(raw, ptype), schema=schema)
                params.append(item)
            if params:
                function["parameters"] = params
        functions.append(function)
    return functions


def _functions_index(
    previous_text: str | None, files: dict[str, bytes], crcs: dict[str, str], force: bool
) -> str:
    """L'index `functions-csharp.yaml` : par fichier d'origine, son empreinte et
    ses fonctions libres. Un fichier inchangé reprend son entrée."""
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
        functions = minimal_api(path, files[path])
        if functions:
            entries[path] = {"checksum": crcs.get(path, ""), "functions": functions}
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
    version = f"1.8-ts{grammar_version('csharp')}"

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        result = schema_plugin_run(context, self)
        # Fonctions libres (minimal API) : l'index du plugin, par fichier ; le
        # socle les range dans le `.extend.yaml` de leur module.
        previous = context.raw.read_index(FUNCTIONS_INDEX)
        crcs = {row.path: row.crc for row in context.files}
        text = _functions_index(previous, context.contents, crcs, context.force)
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
        for path, raw in sorted(files.items()):
            try:
                tree = ts_parse("csharp", raw)
            except Exception as exc:  # pragma: no cover - tree-sitter ne lève pas
                raise ParserError("syntax") from exc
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
        objects: list[ParsedObject] = []
        for ident, info in sorted(merged.items()):
            functions = _functions_document(info, known)
            objects.append(
                ParsedObject(
                    key=info.key,
                    sources=sorted(sources[ident]),
                    schema=dump_schema(_build_schema(info, known)),
                    extend=dump_functions(functions) if functions else None,
                )
            )
        return objects
