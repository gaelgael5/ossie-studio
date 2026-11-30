"""Parseur `wsdl` : les contrats WSDL 1.1 d'une source Git (ticket e98c93a1, epic
« Contrats — espace Contrats et formats GraphQL / WSDL »). Aligné sur le parseur
`openapi` (Gael : « on aligne ») :

- **reconnu par son contenu** : un XML dont la racine est `definitions` dans l'espace
  de noms WSDL 1.1 ; un WSDL 2.0 (`description`) est trouvé mais non pris en charge ;
  les autres XML sont ignorés en silence ;
- **un schéma raw par** type complexe ou élément XSD de premier niveau de la section
  `types`, converti en JSON Schema 2020-12 (types XSD de base vers leurs équivalents,
  `minOccurs="0"` → propriété facultative, `maxOccurs` > 1 → `array`) ;
- **opérations** : chaque `operation` d'un `portType` est notée en `x-used-by` sur les
  éléments et types de ses messages ;
- **identité par le chemin** du fichier dans le dépôt, extension comprise ;
- un `xsd:import` / `xsd:include` externe, ou un type introuvable, n'est pas suivi : le
  schéma garde un `x-unresolved-type`, et la collecte le signale dans son compte rendu.

Lecture XML sûre : `defusedxml` refuse les entités et les DTD, puis `lxml` (sans
entités, sans réseau) lit les préfixes des noms qualifiés.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from xml.etree.ElementTree import ParseError

from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET
from lxml import etree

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
from ossie_studio.parsers.contract_copies import WSDL_COPIES, ContractFacts, contract_copy_actions
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.parsers.openapi import FoundContract, path_prefix

WSDL_PARSER_ID = "wsdl"
WSDL_PARSER_VERSION = "1.0"
_REPO_GLOBS = ["**/*.wsdl", "**/*.xml"]
WSDL11_NS = "http://schemas.xmlsoap.org/wsdl/"
WSDL20_NS = "http://www.w3.org/ns/wsdl"
XSD_NS = "http://www.w3.org/2001/XMLSchema"
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)

CONTRACT_WSDL = "wsdl"
CONTRACT_WSDL20 = "wsdl20"

# Types XSD de base, en JSON Schema.
_XSD_TYPES: dict[str, dict[str, Any]] = {
    **{t: {"type": "string"} for t in ("string", "normalizedString", "token", "language",
                                       "Name", "NCName", "ID", "IDREF", "QName", "NMTOKEN")},
    "boolean": {"type": "boolean"},
    **{t: {"type": "integer"} for t in ("integer", "int", "long", "short", "byte",
                                        "nonNegativeInteger", "positiveInteger",
                                        "nonPositiveInteger", "negativeInteger",
                                        "unsignedLong", "unsignedInt", "unsignedShort",
                                        "unsignedByte")},
    **{t: {"type": "number"} for t in ("decimal", "float", "double")},
    "dateTime": {"type": "string", "format": "date-time"},
    "date": {"type": "string", "format": "date"},
    "time": {"type": "string", "format": "time"},
    "duration": {"type": "string", "format": "duration"},
    "anyURI": {"type": "string", "format": "uri"},
    "base64Binary": {"type": "string", "contentEncoding": "base64"},
    "hexBinary": {"type": "string", "contentEncoding": "base16"},
    "anyType": {},
    "anySimpleType": {},
}  # fmt: skip


def _local(tag: Any) -> tuple[str, str]:
    if not isinstance(tag, str):
        return "", ""
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


def _root_kind(text: str) -> str | None:
    """`wsdl` (1.1), `wsdl20` ou None, d'après la racine du document."""
    try:
        root = SafeET.fromstring(text)
    except (ParseError, DefusedXmlException):
        # Mal formé mais visiblement un WSDL : retenu, pour être signalé.
        head = text[:4096]
        if WSDL11_NS in head:
            return CONTRACT_WSDL
        return CONTRACT_WSDL20 if WSDL20_NS in head else None
    ns, name = _local(root.tag)
    if (ns, name) == (WSDL11_NS, "definitions"):
        return CONTRACT_WSDL
    if (ns, name) == (WSDL20_NS, "description"):
        return CONTRACT_WSDL20
    return None


def sniff_contract(path: str, raw: bytes) -> str | None:
    """`wsdl` (pris en charge), `wsdl20` (trouvé, non pris en charge) ou None."""
    if not path.lower().endswith((".wsdl", ".xml")):
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if WSDL11_NS not in text and WSDL20_NS not in text:
        return None
    return _root_kind(text)


def _load(raw: bytes) -> Any:
    """La racine lxml d'un WSDL 1.1, après le contrôle de `defusedxml`. Lève
    ParserError « syntax » (illisible, entités) ou « wsdl20_unsupported »."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParserError("syntax", str(exc)) from None
    try:
        SafeET.fromstring(text)
    except (ParseError, DefusedXmlException) as exc:
        raise ParserError("syntax", str(exc)) from None
    try:
        root = etree.fromstring(text.encode("utf-8"), _PARSER)
    except etree.XMLSyntaxError as exc:
        raise ParserError("syntax", str(exc)) from None
    ns, name = _local(root.tag)
    if (ns, name) == (WSDL20_NS, "description"):
        raise ParserError("wsdl20_unsupported", "WSDL 2.0")
    if (ns, name) != (WSDL11_NS, "definitions"):
        raise ParserError("syntax", "racine definitions WSDL 1.1 attendue")
    return root


# --- Lecture des types XSD ----------------------------------------------------------------


@dataclass
class Wsdl:
    name: str
    complex_types: dict[str, Any] = field(default_factory=dict)  # nom -> nœud lxml
    simple_types: dict[str, Any] = field(default_factory=dict)
    elements: dict[str, Any] = field(default_factory=dict)
    imports: list[str] = field(default_factory=list)  # emplacements non suivis
    operations: list[tuple[str, set[str]]] = field(default_factory=list)


def _xsd(node: Any, name: str) -> list[Any]:
    return [c for c in node if _local(c.tag) == (XSD_NS, name)]


def read_wsdl(raw: bytes) -> Wsdl:
    root = _load(raw)
    wsdl = Wsdl(str(root.get("name") or ""))
    for types in root.iter(f"{{{WSDL11_NS}}}types"):
        for schema in _xsd(types, "schema"):
            for child in schema:
                ns, kind = _local(child.tag)
                if ns != XSD_NS:
                    continue
                name = str(child.get("name") or "")
                if kind == "complexType" and name:
                    wsdl.complex_types[name] = child
                elif kind == "simpleType" and name:
                    wsdl.simple_types[name] = child
                elif kind == "element" and name:
                    wsdl.elements[name] = child
                elif kind in ("import", "include", "redefine"):
                    location = child.get("schemaLocation") or child.get("namespace") or kind
                    wsdl.imports.append(str(location))
    for imported in root.iter(f"{{{WSDL11_NS}}}import"):
        wsdl.imports.append(str(imported.get("location") or imported.get("namespace") or "import"))
    # Messages : nom -> éléments et types de leurs parties.
    messages: dict[str, set[str]] = {}
    for message in root.iter(f"{{{WSDL11_NS}}}message"):
        parts = set()
        for part in message.iter(f"{{{WSDL11_NS}}}part"):
            for attr in ("element", "type"):
                value = part.get(attr)
                if value:
                    parts.add(_qname_local(value))
        messages[str(message.get("name") or "")] = parts
    for port_type in root.iter(f"{{{WSDL11_NS}}}portType"):
        port = str(port_type.get("name") or "")
        for operation in port_type.iter(f"{{{WSDL11_NS}}}operation"):
            names: set[str] = set()
            for io in operation:
                if _local(io.tag)[0] == WSDL11_NS and io.get("message"):
                    names |= messages.get(_qname_local(str(io.get("message"))), set())
            wsdl.operations.append((f"{port}.{operation.get('name')}", names))
    return wsdl


def _qname_local(value: str) -> str:
    return value.rsplit(":", 1)[-1]


def _qname_ns(node: Any, value: str) -> str:
    """L'espace de noms d'un nom qualifié, d'après les préfixes en vigueur sur le nœud."""
    prefix = value.split(":", 1)[0] if ":" in value else None
    return str((node.nsmap or {}).get(prefix, ""))


# --- Conversion vers JSON Schema ---------------------------------------------------------


def _key(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name).strip("-").lower() or "type"


class _Converter:
    def __init__(self, wsdl: Wsdl, prefix: str) -> None:
        self.wsdl, self.prefix = wsdl, prefix
        self.unresolved: set[str] = set()
        # Un élément et un type de même nom (courant en WSDL) : l'élément est suffixé.
        self.element_keys = {
            name: f"{_key(name)}-element" if name in wsdl.complex_types else _key(name)
            for name in wsdl.elements
        }

    def type_dest(self, name: str) -> str:
        return schema_file(f"{self.prefix}-{_key(name)}")

    def element_dest(self, name: str) -> str:
        return schema_file(f"{self.prefix}-{self.element_keys[name]}")

    def type_ref(self, node: Any, value: str) -> dict[str, Any]:
        local = _qname_local(value)
        if _qname_ns(node, value) == XSD_NS or (local in _XSD_TYPES and ":" not in value):
            if local in _XSD_TYPES:
                return dict(_XSD_TYPES[local])
        if local in self.wsdl.complex_types:
            return {"$ref": self.type_dest(local)}
        if local in self.wsdl.simple_types:
            return self.simple(self.wsdl.simple_types[local])
        self.unresolved.add(value)
        return {"x-unresolved-type": value}

    def simple(self, node: Any) -> dict[str, Any]:
        for restriction in _xsd(node, "restriction"):
            base = restriction.get("base")
            out = self.type_ref(restriction, str(base)) if base else {}
            values = [str(e.get("value")) for e in _xsd(restriction, "enumeration")]
            if values:
                out = {**out, "enum": values}
            for facet, key in (("pattern", "pattern"), ("maxLength", "maxLength"),
                               ("minLength", "minLength")):  # fmt: skip
                found = _xsd(restriction, facet)
                if found:
                    value = str(found[0].get("value"))
                    out[key] = int(value) if key != "pattern" and value.isdigit() else value
            return out
        if _xsd(node, "list"):
            return {"type": "array"}
        return {}

    def element_schema(self, node: Any) -> dict[str, Any]:
        """Le schéma d'un élément (référence, type nommé ou type anonyme)."""
        ref = node.get("ref")
        if ref:
            local = _qname_local(str(ref))
            if local in self.wsdl.elements:
                return {"$ref": self.element_dest(local)}
            self.unresolved.add(str(ref))
            return {"x-unresolved-type": str(ref)}
        value = node.get("type")
        if value:
            return self.type_ref(node, str(value))
        for complex_type in _xsd(node, "complexType"):
            return self.complex(complex_type)
        for simple_type in _xsd(node, "simpleType"):
            return self.simple(simple_type)
        return {}

    def particles(self, node: Any, properties: dict[str, Any], required: list[str]) -> None:
        """Les éléments d'une séquence, d'un `all` ou d'un `choice` (imbriqués)."""
        for child in node:
            ns, kind = _local(child.tag)
            if ns != XSD_NS:
                continue
            if kind in ("sequence", "all", "choice"):
                self.particles(child, properties, required)
            elif kind == "element":
                name = str(child.get("name") or _qname_local(str(child.get("ref") or "")))
                if not name:
                    continue
                prop = self.element_schema(child)
                max_occurs = str(child.get("maxOccurs") or "1")
                if max_occurs == "unbounded" or (max_occurs.isdigit() and int(max_occurs) > 1):
                    prop = {"type": "array", "items": prop}
                properties[name] = prop
                in_choice = _local(node.tag)[1] == "choice"
                if str(child.get("minOccurs") or "1") != "0" and not in_choice:
                    required.append(name)

    def attributes(self, node: Any, properties: dict[str, Any], required: list[str]) -> None:
        for attribute in _xsd(node, "attribute"):
            name = str(attribute.get("name") or "")
            if not name:
                continue
            value = attribute.get("type")
            prop = self.type_ref(attribute, str(value)) if value else {"type": "string"}
            properties[name] = {**prop, "x-xml-attribute": True}
            if attribute.get("use") == "required":
                required.append(name)

    def complex(self, node: Any) -> dict[str, Any]:
        properties: dict[str, Any] = {}
        required: list[str] = []
        base: dict[str, Any] | None = None
        for content in (*_xsd(node, "complexContent"), *_xsd(node, "simpleContent")):
            for derived in (*_xsd(content, "extension"), *_xsd(content, "restriction")):
                value = derived.get("base")
                if value:
                    if _local(content.tag)[1] == "simpleContent":
                        properties["value"] = self.type_ref(derived, str(value))
                    else:
                        base = self.type_ref(derived, str(value))
                self.particles(derived, properties, required)
                self.attributes(derived, properties, required)
        self.particles(node, properties, required)
        self.attributes(node, properties, required)
        out: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            out["required"] = required
        return {"allOf": [base, out]} if base else out

    def documentation(self, node: Any) -> str:
        texts = [
            (doc.text or "").strip()
            for annotation in _xsd(node, "annotation")
            for doc in _xsd(annotation, "documentation")
        ]
        return "\n".join(t for t in texts if t)


def inspect_contract(path: str, raw: bytes) -> FoundContract | None:
    """Décrit un fichier du dépôt s'il est un contrat WSDL, sans rien écrire."""
    kind = sniff_contract(path, raw)
    if kind is None:
        return None
    if kind == CONTRACT_WSDL20:
        return FoundContract(path, "unsupported", error="wsdl20_unsupported", format="wsdl")
    try:
        wsdl = read_wsdl(raw)
    except ParserError as exc:
        return FoundContract(path, "invalid", error=exc.detail or exc.code, format="wsdl")
    return FoundContract(path, "supported", title=wsdl.name, format="wsdl")


def contract_schemas(path: str, raw: bytes) -> tuple[list[ParsedObject], list[ParseNote]]:
    """Les schémas tirés d'un WSDL 1.1, et les notes du compte rendu (imports et types
    introuvables, non suivis)."""
    wsdl = read_wsdl(raw)
    prefix = path_prefix(path)
    converter = _Converter(wsdl, prefix)
    used_by: dict[str, list[str]] = {}
    for label, names in wsdl.operations:
        for name in names:
            used_by.setdefault(name, []).append(label)
    objects: list[ParsedObject] = []
    entries = [("type", n, wsdl.complex_types[n]) for n in sorted(wsdl.complex_types)] + [
        ("element", n, wsdl.elements[n]) for n in sorted(wsdl.elements)
    ]
    for kind, name, node in entries:
        if kind == "type":
            body, dest, key = converter.complex(node), converter.type_dest(name), _key(name)
        else:
            body = converter.element_schema(node)
            dest, key = converter.element_dest(name), converter.element_keys[name]
        body = {**body, "title": name}
        description = converter.documentation(node)
        if description:
            body["description"] = description
        body["$id"] = dest
        body["x-xsd-kind"] = "complexType" if kind == "type" else "element"
        body["x-source"] = {"file": path, "pointer": f"#/types/{kind}/{name}"}
        if name in used_by:
            body["x-used-by"] = sorted(used_by[name])
        objects.append(
            ParsedObject(key=f"{prefix}-{key}", sources=[path], schema=dump_schema(body))
        )
    notes = [ParseNote(path, "external_import", location) for location in wsdl.imports]
    notes += [ParseNote(path, "unresolved_type", name) for name in sorted(converter.unresolved)]
    return objects, notes


class WsdlParser:
    """Parseur `wsdl` d'une source Git : WSDL 1.1 reconnus par leur contenu,
    identifiés par leur chemin, un schéma par type complexe ou élément."""

    id = WSDL_PARSER_ID
    version = WSDL_PARSER_VERSION
    label = "Contrats WSDL"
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
                found = read_wsdl(raw)
            except ParserError:
                continue  # mal formé ou non pris en charge : signalé, pas copié
            contracts[path] = (
                raw,
                ContractFacts(title=found.name, operations=len(found.operations)),
            )
        writes, deletes = contract_copy_actions(
            contracts, context.raw.read_index(WSDL_COPIES.index), repository=True, kind=WSDL_COPIES
        )
        result.writes.extend(writes)
        result.deletes.extend(deletes)
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(self.globs(), path.lower())

    def claims(self, path: str, content: bytes) -> bool:
        # Un WSDL 2.0 est pris pour être signalé (« trouvé, non pris en charge »).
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
