"""Parseur `wsdl` : les contrats WSDL 1.1 et 2.0 d'une source Git (ticket e98c93a1, epic
« Contrats — espace Contrats et formats GraphQL / WSDL » ; WSDL 2.0 : ticket 9ea15661).
Aligné sur le parseur `openapi` (Gael : « on aligne ») :

- **reconnu par son contenu** : un XML dont la racine est `definitions` dans l'espace
  de noms WSDL 1.1, ou `description` dans celui du WSDL 2.0 ; les autres XML sont
  ignorés en silence ;
- **un schéma raw par** type complexe ou élément XSD de premier niveau de la section
  `types`, converti en JSON Schema 2020-12 (types XSD de base vers leurs équivalents,
  `minOccurs="0"` → propriété facultative, `maxOccurs` > 1 → `array`) ;
- **opérations** : chaque `operation` d'un `portType` est notée en `x-used-by` sur les
  éléments et types de ses messages ;
- **identité par le chemin** du fichier dans le dépôt, extension comprise ;
- un `xsd:import` / `xsd:include` externe, ou un type introuvable, n'est pas suivi : le
  schéma garde un `x-unresolved-type`, et la collecte le signale dans son compte rendu ;
- **les groupes réutilisables** (`xs:group`, `xs:attributeGroup`, ticket dd80c797) sont
  dépliés à l'endroit où ils sont cités, avec les mêmes règles que des champs écrits là :
  les `minOccurs` / `maxOccurs` de la référence valent pour tout le groupe, et un groupe
  cité dans un `xs:choice` (ou qui en est un) rend ses champs « au choix ». Un groupe n'est
  pas un type : il n'a pas de schéma à lui. Un groupe absent du fichier laisse un
  `x-unresolved-type` dans l'`allOf` du type qui le cite (signalé comme un type
  introuvable) ; un groupe qui se cite lui-même, directement ou non, est déplié une fois.

Le modèle (`Wsdl`) porte aussi, pour la lecture facile d'un contrat WSDL (ticket docflow
48c488ed), les services et leurs adresses, les liaisons (protocole, style, actions SOAP),
le détail des opérations (documentation, messages d'entrée et de sortie, fautes) et les
parties des messages. Ces champs s'ajoutent sans changer les autres.

**WSDL 2.0** (ticket 9ea15661) : un lecteur à part (`_read_wsdl20`) remplit le même modèle,
pour que la collecte, le dépôt d'une version, les opérations du contrat et la lecture facile
le lisent sans le savoir. Les `types` XSD sont les mêmes qu'en 1.1. Une `interface` tient
lieu de `portType` (les interfaces qu'elle étend sont notées, `extends`) ; il n'y a plus de
`message` : l'entrée, la sortie et les fautes (déclarées sur l'interface, citées par
`infault` / `outfault`) citent un élément XSD, rangé comme un message à une partie du nom de
l'élément, ou un contenu spécial (`#any`, `#none`, `#other`). Une opération garde son motif
d'échange (`pattern`, `in-out` quand il manque, comme le dit la norme). La liaison dit son
protocole par son `type` (SOAP, avec `wsoap:version`, 1.2 par défaut ; HTTP) et ses actions
SOAP (`wsoap:action`) ; un `endpoint` tient lieu de `port`. Les opérations notées en
`x-used-by` sont celles que chaque interface déclare elle-même (`Interface.opération`) ; les
imports WSDL 2.0 (`import`, `include`) ne sont pas suivis, comme en 1.1.

Lecture XML sûre : `defusedxml` refuse les entités et les DTD, puis `lxml` (sans
entités, sans réseau) lit les préfixes des noms qualifiés.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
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
# 1.1 : groupes réutilisables dépliés (ticket dd80c797) : les WSDL déjà collectés sont relus
# une fois.
WSDL_PARSER_VERSION = "1.1"
_REPO_GLOBS = ["**/*.wsdl", "**/*.xml"]
WSDL11_NS = "http://schemas.xmlsoap.org/wsdl/"
WSDL20_NS = "http://www.w3.org/ns/wsdl"
WSDL20_SOAP_NS = "http://www.w3.org/ns/wsdl/soap"
WSDL20_HTTP_NS = "http://www.w3.org/ns/wsdl/http"
# Motif d'échange d'une opération WSDL 2.0 quand l'attribut `pattern` manque.
WSDL20_DEFAULT_PATTERN = f"{WSDL20_NS}/in-out"
# Contenus spéciaux d'une entrée, d'une sortie ou d'une faute WSDL 2.0 (`element="#any"`).
WSDL20_CONTENTS = {"#any": "any", "#none": "none", "#other": "other"}
XSD_NS = "http://www.w3.org/2001/XMLSchema"
SOAP11_NS = "http://schemas.xmlsoap.org/wsdl/soap/"
SOAP12_NS = "http://schemas.xmlsoap.org/wsdl/soap12/"
HTTP_NS = "http://schemas.xmlsoap.org/wsdl/http/"
_PROTOCOLS = {SOAP11_NS: "SOAP 1.1", SOAP12_NS: "SOAP 1.2", HTTP_NS: "HTTP"}
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)

CONTRACT_WSDL = "wsdl"
CONTRACT_WSDL20 = "wsdl20"

# Types XSD de base, en JSON Schema.
XSD_TYPES: dict[str, dict[str, Any]] = {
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


def local_name(tag: Any) -> tuple[str, str]:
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
    ns, name = local_name(root.tag)
    if (ns, name) == (WSDL11_NS, "definitions"):
        return CONTRACT_WSDL
    if (ns, name) == (WSDL20_NS, "description"):
        return CONTRACT_WSDL20
    return None


def sniff_contract(path: str, raw: bytes) -> str | None:
    """`wsdl` (WSDL 1.1), `wsdl20` (WSDL 2.0) ou None."""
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
    """La racine lxml d'un WSDL 1.1 ou 2.0, après le contrôle de `defusedxml`. Lève
    ParserError « syntax » (illisible, entités, autre racine)."""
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
    ns, name = local_name(root.tag)
    if (ns, name) not in ((WSDL11_NS, "definitions"), (WSDL20_NS, "description")):
        raise ParserError(
            "syntax", "racine definitions (WSDL 1.1) ou description (WSDL 2.0) attendue"
        )
    return root


# --- Lecture des types XSD ----------------------------------------------------------------


@dataclass(frozen=True)
class WsdlPart:
    """Une partie d'un message : un élément (`element="tns:X"`) ou un type (`type="xs:string"`)."""

    name: str
    kind: str  # "element" | "type"
    target: str  # nom local de l'élément ou du type
    xsd: bool  # type de base XSD


@dataclass(frozen=True)
class WsdlMessageRef:
    """L'entrée, la sortie ou une faute d'une opération : son nom et le message qu'elle porte."""

    name: str
    message: str  # nom local du message ; vide : faute WSDL 2.0 non déclarée
    # WSDL 2.0 : contenu spécial (`any`, `none`, `other`, cf. `WSDL20_CONTENTS`), sans message.
    content: str = ""


@dataclass
class WsdlOperation:
    name: str
    documentation: str
    input: WsdlMessageRef | None = None
    output: WsdlMessageRef | None = None
    faults: list[WsdlMessageRef] = field(default_factory=list)
    pattern: str = ""  # WSDL 2.0 : URI du motif d'échange


@dataclass
class WsdlPortType:
    """Un `portType` WSDL 1.1, ou une `interface` WSDL 2.0."""

    name: str
    documentation: str
    operations: list[WsdlOperation] = field(default_factory=list)
    extends: list[str] = field(default_factory=list)  # WSDL 2.0 : interfaces étendues


@dataclass
class WsdlBinding:
    name: str
    port_type: str  # nom local
    protocol: str  # « SOAP 1.1 », « SOAP 1.2 », « HTTP » ou vide
    style: str  # « document », « rpc » ou vide
    actions: dict[str, str] = field(default_factory=dict)  # opération -> action SOAP


@dataclass(frozen=True)
class WsdlPort:
    name: str
    binding: str  # nom local
    address: str


@dataclass
class WsdlService:
    name: str
    documentation: str
    ports: list[WsdlPort] = field(default_factory=list)


@dataclass
class Wsdl:
    name: str
    version: str = "1.1"  # « 1.1 » ou « 2.0 »
    complex_types: dict[str, Any] = field(default_factory=dict)  # nom -> nœud lxml
    simple_types: dict[str, Any] = field(default_factory=dict)
    elements: dict[str, Any] = field(default_factory=dict)
    # Groupes réutilisables, nommés au niveau du schéma (ticket dd80c797).
    groups: dict[str, Any] = field(default_factory=dict)  # `xs:group`
    attribute_groups: dict[str, Any] = field(default_factory=dict)  # `xs:attributeGroup`
    imports: list[str] = field(default_factory=list)  # emplacements non suivis
    operations: list[tuple[str, set[str]]] = field(default_factory=list)
    # Pour la lecture facile (ticket 48c488ed).
    documentation: str = ""
    schema_namespaces: list[str] = field(default_factory=list)  # schémas de `types`
    messages: dict[str, list[WsdlPart]] = field(default_factory=dict)
    port_types: list[WsdlPortType] = field(default_factory=list)
    bindings: dict[str, WsdlBinding] = field(default_factory=dict)
    services: list[WsdlService] = field(default_factory=list)


def xsd_children(node: Any, name: str) -> list[Any]:
    return [c for c in node if local_name(c.tag) == (XSD_NS, name)]


def occurs_optional(node: Any) -> bool:
    """`minOccurs="0"`."""
    return str(node.get("minOccurs") or "1") == "0"


def occurs_many(node: Any) -> bool:
    """`maxOccurs` au-delà de 1 (`unbounded` compris)."""
    max_occurs = str(node.get("maxOccurs") or "1")
    return max_occurs == "unbounded" or (max_occurs.isdigit() and int(max_occurs) > 1)


GROUP = "group"
ATTRIBUTE_GROUP = "attributeGroup"


def cited_group(wsdl: Wsdl, node: Any) -> tuple[str, str, Any | None]:
    """Le groupe cité par `<xs:group ref>` ou `<xs:attributeGroup ref>` : son nom tel
    qu'écrit, son nom local et sa définition (None : absent du fichier). Un groupe et un
    groupe d'attributs ont chacun leurs noms."""
    ref = str(node.get("ref") or "")
    local = qname_local(ref)
    known = wsdl.groups if local_name(node.tag)[1] == GROUP else wsdl.attribute_groups
    return ref, local, known.get(local)


def _plain(nodes: Iterable[Any]) -> str:
    """Le texte de nœuds de documentation, balises ôtées, lignes et paragraphes gardés."""
    texts = []
    for node in nodes:
        lines = [" ".join(line.split()) for line in "".join(node.itertext()).splitlines()]
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip())
        if text:
            texts.append(text)
    return "\n\n".join(texts)


def wsdl_documentation(node: Any, ns: str = WSDL11_NS) -> str:
    """La documentation d'un nœud WSDL (`wsdl:documentation`), en texte."""
    return _plain(c for c in node if local_name(c.tag) == (ns, "documentation"))


def xsd_documentation(node: Any) -> str:
    """La documentation d'un nœud XSD (`xs:annotation/xs:documentation`), en texte."""
    return _plain(
        doc
        for note in xsd_children(node, "annotation")
        for doc in xsd_children(note, "documentation")
    )


def _schema(wsdl: Wsdl, schema: Any) -> None:
    """Les types, éléments et groupes nommés d'un `xs:schema` de la section `types`, et
    ses imports (non suivis)."""
    wsdl.schema_namespaces.append(str(schema.get("targetNamespace") or ""))
    for child in schema:
        ns, kind = local_name(child.tag)
        if ns != XSD_NS:
            continue
        name = str(child.get("name") or "")
        if kind == "complexType" and name:
            wsdl.complex_types[name] = child
        elif kind == "simpleType" and name:
            wsdl.simple_types[name] = child
        elif kind == "element" and name:
            wsdl.elements[name] = child
        elif kind == GROUP and name:
            wsdl.groups[name] = child
        elif kind == ATTRIBUTE_GROUP and name:
            wsdl.attribute_groups[name] = child
        elif kind in ("import", "include", "redefine"):
            wsdl.imports.append(_xsd_location(child, kind))


def _xsd_location(node: Any, kind: str) -> str:
    return str(node.get("schemaLocation") or node.get("namespace") or kind)


def read_wsdl(raw: bytes) -> Wsdl:
    root = _load(raw)
    if local_name(root.tag)[0] == WSDL20_NS:
        return _read_wsdl20(root)
    wsdl = Wsdl(str(root.get("name") or ""), documentation=wsdl_documentation(root))
    for types in root.iter(f"{{{WSDL11_NS}}}types"):
        for schema in xsd_children(types, "schema"):
            _schema(wsdl, schema)
    for imported in root.iter(f"{{{WSDL11_NS}}}import"):
        wsdl.imports.append(str(imported.get("location") or imported.get("namespace") or "import"))
    # Messages : nom -> éléments et types de leurs parties.
    messages: dict[str, set[str]] = {}
    for message in root.iter(f"{{{WSDL11_NS}}}message"):
        parts = set()
        described: list[WsdlPart] = []
        for part in message.iter(f"{{{WSDL11_NS}}}part"):
            for attr in ("element", "type"):
                value = part.get(attr)
                if value:
                    parts.add(qname_local(value))
                    described.append(
                        WsdlPart(
                            name=str(part.get("name") or ""),
                            kind=attr,
                            target=qname_local(value),
                            xsd=qname_namespace(part, value) == XSD_NS,
                        )
                    )
        messages[str(message.get("name") or "")] = parts
        wsdl.messages[str(message.get("name") or "")] = described
    for port_type in root.iter(f"{{{WSDL11_NS}}}portType"):
        port = str(port_type.get("name") or "")
        described_port = WsdlPortType(port, wsdl_documentation(port_type))
        wsdl.port_types.append(described_port)
        for operation in port_type.iter(f"{{{WSDL11_NS}}}operation"):
            names: set[str] = set()
            for io in operation:
                if local_name(io.tag)[0] == WSDL11_NS and io.get("message"):
                    names |= messages.get(qname_local(str(io.get("message"))), set())
            wsdl.operations.append((f"{port}.{operation.get('name')}", names))
            described_port.operations.append(_operation(operation))
    for binding in root.iter(f"{{{WSDL11_NS}}}binding"):
        found = _binding(binding)
        wsdl.bindings[found.name] = found
    for service in root.iter(f"{{{WSDL11_NS}}}service"):
        ports = [_port(port) for port in service if local_name(port.tag) == (WSDL11_NS, "port")]
        wsdl.services.append(
            WsdlService(str(service.get("name") or ""), wsdl_documentation(service), ports)
        )
    return wsdl


def _operation(node: Any) -> WsdlOperation:
    """Le détail d'une opération d'un `portType`."""
    found = WsdlOperation(str(node.get("name") or ""), wsdl_documentation(node))
    for io in node:
        ns, kind = local_name(io.tag)
        if ns != WSDL11_NS or not io.get("message"):
            continue
        ref = WsdlMessageRef(str(io.get("name") or ""), qname_local(str(io.get("message"))))
        if kind == "fault":
            found.faults.append(ref)
        elif kind == "input" and found.input is None:
            found.input = ref
        elif kind == "output" and found.output is None:
            found.output = ref
    return found


def _port(node: Any) -> WsdlPort:
    """Un point d'accès d'un service : sa liaison et son adresse (`soap:address`…)."""
    addresses = [c.get("location") for c in node if local_name(c.tag)[1] == "address"]
    return WsdlPort(
        name=str(node.get("name") or ""),
        binding=qname_local(str(node.get("binding") or "")),
        address=next((str(a) for a in addresses if a), ""),
    )


def _binding(node: Any) -> WsdlBinding:
    """Une liaison : protocole (SOAP 1.1, SOAP 1.2, HTTP), style et actions SOAP."""
    found = WsdlBinding(
        name=str(node.get("name") or ""),
        port_type=qname_local(str(node.get("type") or "")),
        protocol="",
        style="",
    )
    for child in node:
        ns, kind = local_name(child.tag)
        if kind == "binding" and ns in _PROTOCOLS:
            found.protocol = _PROTOCOLS[ns]
            # Le style par défaut d'une liaison SOAP est « document ».
            found.style = str(child.get("style") or ("" if ns == HTTP_NS else "document"))
        elif (ns, kind) == (WSDL11_NS, "operation"):
            for detail in child:
                detail_ns, detail_kind = local_name(detail.tag)
                action = detail.get("soapAction")
                if detail_kind == "operation" and detail_ns in (SOAP11_NS, SOAP12_NS) and action:
                    found.actions[str(child.get("name") or "")] = str(action)
    return found


# --- WSDL 2.0 (ticket 9ea15661) ----------------------------------------------------------


def _wsdl20(node: Any, kind: str) -> list[Any]:
    """Les enfants directs `kind` d'un nœud, dans l'espace de noms WSDL 2.0."""
    return [c for c in node if local_name(c.tag) == (WSDL20_NS, kind)]


def _read_wsdl20(root: Any) -> Wsdl:
    """Un WSDL 2.0, dans le même modèle que le 1.1 : interfaces pour `port_types`,
    éléments cités rangés comme des messages à une partie (du nom de l'élément),
    `endpoint` pour `port`."""
    services = _wsdl20(root, "service")
    interfaces = _wsdl20(root, "interface")
    named = [str(n.get("name") or "") for n in (root, *services, *interfaces)]
    wsdl = Wsdl(
        next((n for n in named if n), ""),
        version="2.0",
        documentation=wsdl_documentation(root, WSDL20_NS),
    )
    for types in _wsdl20(root, "types"):
        for child in types:
            ns, kind = local_name(child.tag)
            if (ns, kind) == (XSD_NS, "schema"):
                _schema(wsdl, child)
            elif ns == XSD_NS and kind in ("import", "include"):
                wsdl.imports.append(_xsd_location(child, kind))
    for kind in ("import", "include"):
        for imported in _wsdl20(root, kind):
            wsdl.imports.append(str(imported.get("location") or imported.get("namespace") or kind))
    for interface in interfaces:
        name = str(interface.get("name") or "")
        # Fautes déclarées sur l'interface : nom -> élément (ou contenu spécial ; sans
        # `element`, la norme vaut `#other`).
        faults = {
            str(f.get("name") or ""): str(f.get("element") or "#other")
            for f in _wsdl20(interface, "fault")
        }
        port_type = WsdlPortType(
            name,
            wsdl_documentation(interface, WSDL20_NS),
            extends=[qname_local(e) for e in str(interface.get("extends") or "").split()],
        )
        wsdl.port_types.append(port_type)
        for node in _wsdl20(interface, "operation"):
            operation = _operation20(wsdl, node, faults)
            port_type.operations.append(operation)
            refs = [operation.input, operation.output, *operation.faults]
            used = {ref.message for ref in refs if ref is not None and ref.message}
            wsdl.operations.append((f"{name}.{operation.name}", used))
    for binding in _wsdl20(root, "binding"):
        found = _binding20(binding)
        wsdl.bindings[found.name] = found
    for service in services:
        ports = [
            WsdlPort(
                name=str(endpoint.get("name") or ""),
                binding=qname_local(str(endpoint.get("binding") or "")),
                address=str(endpoint.get("address") or ""),
            )
            for endpoint in _wsdl20(service, "endpoint")
        ]
        wsdl.services.append(
            WsdlService(
                str(service.get("name") or ""), wsdl_documentation(service, WSDL20_NS), ports
            )
        )
    return wsdl


def _message20(wsdl: Wsdl, name: str, element: str) -> WsdlMessageRef:
    """L'entrée, la sortie ou une faute qui cite `element` : un élément XSD, rangé comme
    un message à une partie du nom de l'élément, ou un contenu spécial."""
    if element in WSDL20_CONTENTS:
        return WsdlMessageRef(name, "", content=WSDL20_CONTENTS[element])
    local = qname_local(element)
    wsdl.messages.setdefault(local, [WsdlPart("", "element", local, False)])
    return WsdlMessageRef(name, local)


def _operation20(wsdl: Wsdl, node: Any, faults: dict[str, str]) -> WsdlOperation:
    found = WsdlOperation(
        str(node.get("name") or ""),
        wsdl_documentation(node, WSDL20_NS),
        pattern=str(node.get("pattern") or WSDL20_DEFAULT_PATTERN),
    )
    for child in node:
        ns, kind = local_name(child.tag)
        if ns != WSDL20_NS:
            continue
        if kind in ("input", "output"):
            # Sans `element`, la norme vaut `#other`.
            ref = _message20(wsdl, "", str(child.get("element") or "#other"))
            if kind == "input" and found.input is None:
                found.input = ref
            elif kind == "output" and found.output is None:
                found.output = ref
        elif kind in ("infault", "outfault"):
            fault = qname_local(str(child.get("ref") or ""))
            if not fault or any(f.name == fault for f in found.faults):
                continue
            element = faults.get(fault)
            found.faults.append(
                WsdlMessageRef(fault, "") if element is None else _message20(wsdl, fault, element)
            )
    return found


def _binding20(node: Any) -> WsdlBinding:
    """Une liaison WSDL 2.0 : protocole d'après son `type` (SOAP et sa version, HTTP) et
    actions SOAP (`wsoap:action`) de ses opérations."""
    kind = str(node.get("type") or "")
    protocol = ""
    if kind == WSDL20_SOAP_NS:
        protocol = f"SOAP {node.get(f'{{{WSDL20_SOAP_NS}}}version') or '1.2'}"
    elif kind == WSDL20_HTTP_NS:
        protocol = "HTTP"
    found = WsdlBinding(
        name=str(node.get("name") or ""),
        port_type=qname_local(str(node.get("interface") or "")),
        protocol=protocol,
        style="",
    )
    for operation in _wsdl20(node, "operation"):
        action = operation.get(f"{{{WSDL20_SOAP_NS}}}action")
        ref = qname_local(str(operation.get("ref") or ""))
        if action and ref:
            found.actions[ref] = str(action)
    return found


def qname_local(value: str) -> str:
    return value.rsplit(":", 1)[-1]


def qname_namespace(node: Any, value: str) -> str:
    """L'espace de noms d'un nom qualifié, d'après les préfixes en vigueur sur le nœud."""
    prefix = value.split(":", 1)[0] if ":" in value else None
    return str((node.nsmap or {}).get(prefix, ""))


# --- Conversion vers JSON Schema ---------------------------------------------------------


def _key(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name).strip("-").lower() or "type"


@dataclass(frozen=True)
class _Scope:
    """Les règles qu'un groupe cité (`xs:group ref`) apporte à ses champs : facultatifs,
    répétés, au choix. Elles valent pour tout ce que le groupe contient, et s'y combinent
    avec celles des séquences et des choix imbriqués, comme dans la lecture facile."""

    optional: bool = False
    repeated: bool = False
    choice: bool = False


class _Converter:
    def __init__(self, wsdl: Wsdl, prefix: str) -> None:
        self.wsdl, self.prefix = wsdl, prefix
        self.unresolved: set[str] = set()
        # Un élément et un type de même nom (courant en WSDL) : l'élément est suffixé.
        self.element_keys = {
            name: f"{_key(name)}-element" if name in wsdl.complex_types else _key(name)
            for name in wsdl.elements
        }
        # Groupes en cours de dépliage (sorte, nom) : un groupe qui se cite n'est déplié
        # qu'une fois. Groupes absents cités par le type en cours de conversion.
        self.expanding: set[tuple[str, str]] = set()
        self.missing: list[str] = []

    def type_dest(self, name: str) -> str:
        return schema_file(f"{self.prefix}-{_key(name)}")

    def element_dest(self, name: str) -> str:
        return schema_file(f"{self.prefix}-{self.element_keys[name]}")

    def type_ref(self, node: Any, value: str) -> dict[str, Any]:
        local = qname_local(value)
        if qname_namespace(node, value) == XSD_NS or (local in XSD_TYPES and ":" not in value):
            if local in XSD_TYPES:
                return dict(XSD_TYPES[local])
        if local in self.wsdl.complex_types:
            return {"$ref": self.type_dest(local)}
        if local in self.wsdl.simple_types:
            return self.simple(self.wsdl.simple_types[local])
        self.unresolved.add(value)
        return {"x-unresolved-type": value}

    def simple(self, node: Any) -> dict[str, Any]:
        for restriction in xsd_children(node, "restriction"):
            base = restriction.get("base")
            out = self.type_ref(restriction, str(base)) if base else {}
            values = [str(e.get("value")) for e in xsd_children(restriction, "enumeration")]
            if values:
                out = {**out, "enum": values}
            for facet, key in (("pattern", "pattern"), ("maxLength", "maxLength"),
                               ("minLength", "minLength")):  # fmt: skip
                found = xsd_children(restriction, facet)
                if found:
                    value = str(found[0].get("value"))
                    out[key] = int(value) if key != "pattern" and value.isdigit() else value
            return out
        if xsd_children(node, "list"):
            return {"type": "array"}
        return {}

    def element_schema(self, node: Any) -> dict[str, Any]:
        """Le schéma d'un élément (référence, type nommé ou type anonyme)."""
        ref = node.get("ref")
        if ref:
            local = qname_local(str(ref))
            if local in self.wsdl.elements:
                return {"$ref": self.element_dest(local)}
            self.unresolved.add(str(ref))
            return {"x-unresolved-type": str(ref)}
        value = node.get("type")
        if value:
            return self.type_ref(node, str(value))
        for complex_type in xsd_children(node, "complexType"):
            return self.complex(complex_type)
        for simple_type in xsd_children(node, "simpleType"):
            return self.simple(simple_type)
        return {}

    def particles(
        self,
        node: Any,
        properties: dict[str, Any],
        required: list[str],
        scope: _Scope | None = None,
    ) -> None:
        """Les éléments d'une séquence, d'un `all` ou d'un `choice` (imbriqués), et ceux
        des groupes cités. `scope` : les règles du groupe cité dans lequel on se trouve
        (None hors de tout groupe : la lecture d'avant les groupes, inchangée)."""
        for child in node:
            ns, kind = local_name(child.tag)
            if ns != XSD_NS:
                continue
            if kind in ("sequence", "all", "choice"):
                inner = (
                    None
                    if scope is None
                    else _Scope(
                        scope.optional or occurs_optional(child),
                        scope.repeated or occurs_many(child),
                        scope.choice or kind == "choice",
                    )
                )
                self.particles(child, properties, required, inner)
            elif kind == GROUP:
                self.group(child, node, properties, required, scope or _Scope())
            elif kind == "element":
                name = str(child.get("name") or qname_local(str(child.get("ref") or "")))
                if not name:
                    continue
                prop = self.element_schema(child)
                if occurs_many(child) or (scope is not None and scope.repeated):
                    prop = {"type": "array", "items": prop}
                properties[name] = prop
                in_choice = local_name(node.tag)[1] == "choice"
                inherited = scope is not None and (scope.optional or scope.choice)
                if not occurs_optional(child) and not in_choice and not inherited:
                    required.append(name)

    def group(
        self,
        node: Any,
        parent: Any,
        properties: dict[str, Any],
        required: list[str],
        scope: _Scope,
    ) -> None:
        """Les champs d'un groupe cité (`<xs:group ref>`), dépliés à sa place."""
        ref, local, target = cited_group(self.wsdl, node)
        if not ref:
            return
        if target is None:
            self.unresolved.add(ref)
            self.missing.append(ref)
            return
        if (GROUP, local) in self.expanding:
            return  # le groupe se cite : déjà déplié plus haut
        inner = _Scope(
            scope.optional or occurs_optional(node),
            scope.repeated or occurs_many(node),
            scope.choice or local_name(parent.tag)[1] == "choice",
        )
        self.expanding.add((GROUP, local))
        try:
            self.particles(target, properties, required, inner)
        finally:
            self.expanding.discard((GROUP, local))

    def attributes(self, node: Any, properties: dict[str, Any], required: list[str]) -> None:
        """Les attributs, et ceux des groupes d'attributs cités, dans l'ordre du fichier."""
        for child in node:
            ns, kind = local_name(child.tag)
            if ns != XSD_NS:
                continue
            if kind == ATTRIBUTE_GROUP:
                self.attribute_group(child, properties, required)
                continue
            if kind != "attribute":
                continue
            name = str(child.get("name") or "")
            if not name:
                continue
            value = child.get("type")
            prop = self.type_ref(child, str(value)) if value else {"type": "string"}
            properties[name] = {**prop, "x-xml-attribute": True}
            if child.get("use") == "required":
                required.append(name)

    def attribute_group(self, node: Any, properties: dict[str, Any], required: list[str]) -> None:
        ref, local, target = cited_group(self.wsdl, node)
        if not ref:
            return
        if target is None:
            self.unresolved.add(ref)
            self.missing.append(ref)
            return
        if (ATTRIBUTE_GROUP, local) in self.expanding:
            return
        self.expanding.add((ATTRIBUTE_GROUP, local))
        try:
            self.attributes(target, properties, required)
        finally:
            self.expanding.discard((ATTRIBUTE_GROUP, local))

    def complex(self, node: Any) -> dict[str, Any]:
        properties: dict[str, Any] = {}
        required: list[str] = []
        base: dict[str, Any] | None = None
        outer, self.missing = self.missing, []
        try:
            for content in (
                *xsd_children(node, "complexContent"),
                *xsd_children(node, "simpleContent"),
            ):
                for derived in (
                    *xsd_children(content, "extension"),
                    *xsd_children(content, "restriction"),
                ):
                    value = derived.get("base")
                    if value:
                        if local_name(content.tag)[1] == "simpleContent":
                            properties["value"] = self.type_ref(derived, str(value))
                        else:
                            base = self.type_ref(derived, str(value))
                    self.particles(derived, properties, required)
                    self.attributes(derived, properties, required)
            self.particles(node, properties, required)
            self.attributes(node, properties, required)
            missing = list(dict.fromkeys(self.missing))
        finally:
            self.missing = outer
        out: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            out["required"] = required
        # Un groupe absent du fichier : ses champs sont inconnus, le type le dit comme
        # pour un type de base introuvable.
        parts = ([base] if base else []) + [{"x-unresolved-type": m} for m in missing]
        return {"allOf": [*parts, out]} if parts else out

    def documentation(self, node: Any) -> str:
        texts = [
            (doc.text or "").strip()
            for annotation in xsd_children(node, "annotation")
            for doc in xsd_children(annotation, "documentation")
        ]
        return "\n".join(t for t in texts if t)


def inspect_contract(path: str, raw: bytes) -> FoundContract | None:
    """Décrit un fichier du dépôt s'il est un contrat WSDL, sans rien écrire."""
    kind = sniff_contract(path, raw)
    if kind is None:
        return None
    try:
        wsdl = read_wsdl(raw)
    except ParserError as exc:
        return FoundContract(path, "invalid", error=exc.detail or exc.code, format="wsdl")
    return FoundContract(path, "supported", title=wsdl.name, format="wsdl")


def contract_schemas(path: str, raw: bytes) -> tuple[list[ParsedObject], list[ParseNote]]:
    """Les schémas tirés d'un WSDL 1.1 ou 2.0, et les notes du compte rendu (imports et types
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
    """Parseur `wsdl` d'une source Git : WSDL 1.1 et 2.0 reconnus par leur contenu,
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
                continue  # mal formé : signalé, pas copié
            contracts[path] = (
                raw,
                ContractFacts(title=found.name, operations=len(found.operations)),
            )
        writes, deletes = contract_copy_actions(
            contracts, context.raw.read_index(WSDL_COPIES.index), kind=WSDL_COPIES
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
