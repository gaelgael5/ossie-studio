"""Parseur `avro` : les contrats Avro d'une source Git (ticket a4aa2865, epic
« Contrats — espace Contrats et formats GraphQL / WSDL »). Aligné sur les parseurs
`graphql` et `wsdl` :

- **reconnu par son extension et son contenu** : un `.avsc` est un JSON dont la racine
  (ou un élément d'un tableau racine) est un type nommé Avro (`record`, `enum` ou
  `fixed`, avec `name`) ; un `.avpr`, un JSON portant `protocol` et `types`. Un `.json`
  n'est jamais lu comme de l'Avro ; un `.avsc` ou `.avpr` qui n'a pas cette forme est
  ignoré en silence, un JSON illisible qui en a l'air est retenu, pour être signalé ;
- **un schéma raw par** `record` (ou `error` d'un protocole), `enum` et `fixed` nommé,
  y compris ceux imbriqués dans un autre, identifié par son nom complet (`namespace`
  compris) et converti en JSON Schema 2020-12 (voir `_Converter`) ;
- **opérations** : les `messages` d'un protocole sont notés en `x-used-by` sur les types
  qu'ils reçoivent, renvoient ou lèvent ; un `.avsc` n'en a pas ;
- **identité par le chemin** du fichier dans le dépôt, extension comprise (le format
  n'a pas de version) ;
- un type nommé référencé mais défini ailleurs (dans un autre fichier) n'est pas suivi :
  le schéma garde un `x-unresolved-type` (le nom complet attendu), et la collecte le
  signale dans son compte rendu. L'espace de noms va donc dans `x-avro-namespace`, pas
  dans `x-namespace` que la résolution croisée du socle sait départager.

Hors de ce ticket : l'IDL `.avdl` (qui n'est pas du JSON) et les registres de schémas.
Lecture par la bibliothèque standard : la grammaire JSON d'Avro est simple, et une
bibliothèque Avro refuserait un type absent, qu'on veut signaler sans refuser le fichier.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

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
from ossie_studio.parsers.contract_copies import AVRO_COPIES, ContractFacts, contract_copy_actions
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.parsers.graphql import TOO_DEEP
from ossie_studio.parsers.openapi import FoundContract, path_prefix

AVRO_PARSER_ID = "avro"
AVRO_PARSER_VERSION = "1.0"
_REPO_GLOBS = ["**/*.avsc", "**/*.avpr"]
_SCHEMA_SUFFIX = ".avsc"
_PROTOCOL_SUFFIX = ".avpr"

CONTRACT_AVRO = "avro"

# Types nommés : un schéma raw chacun (`error` : un record d'un protocole).
_NAMED_KINDS = ("record", "error", "enum", "fixed")
_RECORD_KINDS = ("record", "error")

# Types primitifs d'Avro, en JSON Schema (mêmes formats numériques que les parseurs
# de code). `bytes` n'a pas d'équivalent : une chaîne, le type d'origine gardé.
PRIMITIVES: dict[str, dict[str, Any]] = {
    "null": {"type": "null"},
    "boolean": {"type": "boolean"},
    "int": {"type": "integer", "format": "int32"},
    "long": {"type": "integer", "format": "int64"},
    "float": {"type": "number", "format": "float"},
    "double": {"type": "number", "format": "double"},
    "bytes": {"type": "string", "x-avro-type": "bytes"},
    "string": {"type": "string"},
}

# Types logiques, vers le format JSON Schema le plus proche ; le type logique d'origine
# est gardé en `x-avro-logical-type`. Un type logique inconnu garde le type sous-jacent
# (comme le prévoit la spécification Avro).
_LOGICAL: dict[str, dict[str, Any]] = {
    "timestamp-millis": {"type": "string", "format": "date-time"},
    "timestamp-micros": {"type": "string", "format": "date-time"},
    "timestamp-nanos": {"type": "string", "format": "date-time"},
    # Sans fuseau : pas un `date-time` JSON Schema (qui exige un décalage).
    "local-timestamp-millis": {"type": "string"},
    "local-timestamp-micros": {"type": "string"},
    "local-timestamp-nanos": {"type": "string"},
    "date": {"type": "string", "format": "date"},
    "time-millis": {"type": "string", "format": "time"},
    "time-micros": {"type": "string", "format": "time"},
    "uuid": {"type": "string", "format": "uuid"},
    "decimal": {"type": "number"},
    "big-decimal": {"type": "number"},
    "duration": {"type": "string", "format": "duration"},
}


# --- Modèle ----------------------------------------------------------------------------


@dataclass(frozen=True)
class NamedType:
    """Un type nommé du fichier : son nom complet, son nom court, son espace de noms
    (celui de ses champs), sa nature, sa définition et où elle est dans le fichier."""

    fullname: str
    name: str
    namespace: str
    kind: str  # record | error | enum | fixed
    node: dict[str, Any]
    pointer: str


@dataclass(frozen=True)
class Message:
    """Un message d'un protocole et les schémas qu'il reçoit, renvoie ou lève (`schemas`,
    lus dans l'espace de noms du protocole). Pour la lecture facile (ticket c25b606e) :
    sa documentation, ses paramètres (tels qu'écrits : `name`, `type`, `doc`, `default`),
    sa réponse, ses erreurs, et s'il est sans réponse (`one-way`)."""

    name: str
    schemas: tuple[Any, ...]
    doc: str = ""
    request: tuple[dict[str, Any], ...] = ()
    response: Any = "null"
    errors: tuple[Any, ...] = ()
    one_way: bool = False


@dataclass
class AvroContract:
    """Un contrat Avro : un schéma (`.avsc`) ou un protocole (`.avpr`)."""

    title: str = ""  # nom du protocole, ou nom complet du premier type nommé
    protocol: str = ""
    namespace: str = ""  # espace de noms du protocole (vide pour un `.avsc`)
    doc: str = ""  # documentation du protocole
    types: dict[str, NamedType] = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)

    def resolve(self, ref: str, space: str) -> str:
        """Le nom complet d'une référence à un type nommé, lue dans l'espace de noms
        `space` : un nom pointé est complet ; sinon il se lit dans `space`, puis (comme
        la bibliothèque Java d'Avro) sans espace de noms. Introuvable : le nom attendu
        dans `space`."""
        if "." in ref:
            return ref
        local = f"{space}.{ref}" if space else ref
        if local not in self.types and ref in self.types:
            return ref
        return local


# --- Reconnaissance ----------------------------------------------------------------------


def _is_named(node: Any) -> bool:
    return (
        isinstance(node, dict)
        and node.get("type") in _NAMED_KINDS
        and isinstance(node.get("name"), str)
        and bool(node["name"])
    )


def _looks_like(path: str, text: str) -> bool:
    """Un JSON illisible qui a l'air d'un contrat Avro (retenu, pour être signalé)."""
    if path.endswith(_PROTOCOL_SUFFIX):
        return '"protocol"' in text
    return '"type"' in text and any(f'"{kind}"' in text for kind in _NAMED_KINDS)


def sniff_contract(path: str, raw: bytes) -> str | None:
    """`avro` si le fichier est un contrat Avro, None sinon (ignoré). Seuls un `.avsc`
    (dont la racine, ou un élément d'un tableau racine, est un type nommé) et un
    `.avpr` (qui porte `protocol` et `types`) le sont : un `.json` ne l'est jamais."""
    lower = path.lower()
    if not lower.endswith((_SCHEMA_SUFFIX, _PROTOCOL_SUFFIX)):
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):  # RecursionError : JSON très imbriqué (ticket D13)
        return CONTRACT_AVRO if _looks_like(lower, text) else None
    if lower.endswith(_PROTOCOL_SUFFIX):
        found = isinstance(doc, dict) and "protocol" in doc and "types" in doc
    else:
        found = _is_named(doc) or (isinstance(doc, list) and any(_is_named(d) for d in doc))
    return CONTRACT_AVRO if found else None


# --- Lecture -------------------------------------------------------------------------------


def _pointer_token(name: str) -> str:
    return name.replace("~", "~0").replace("/", "~1")


def _fail(pointer: str, message: str) -> ParserError:
    return ParserError("syntax", f"{pointer} : {message}")


def full_name(node: dict[str, Any], space: str) -> tuple[str, str, str]:
    """(nom complet, nom court, espace de noms) d'une définition de type nommé : un nom
    pointé porte son espace de noms ; sinon `namespace`, sinon l'espace englobant."""
    name = str(node["name"])
    if "." in name:
        namespace, short = name.rsplit(".", 1)
        return name, short, namespace
    declared = node.get("namespace")
    namespace = declared if isinstance(declared, str) else space
    return (f"{namespace}.{name}" if namespace else name), name, namespace


class _Reader:
    """Relève les types nommés d'un contrat (imbriqués compris) en vérifiant la forme de
    chaque schéma ; lève ParserError « syntax » à la première faute, avec son endroit."""

    def __init__(self, contract: AvroContract) -> None:
        self.contract = contract

    def walk(self, node: Any, space: str, pointer: str) -> None:
        if isinstance(node, str):
            return  # type primitif ou référence à un type nommé
        if isinstance(node, list):  # union
            for rank, branch in enumerate(node):
                self.walk(branch, space, f"{pointer}/{rank}")
            return
        if not isinstance(node, dict):
            raise _fail(pointer, "schéma Avro attendu (texte, objet ou tableau)")
        if "type" not in node:
            raise _fail(pointer, "« type » manquant")
        kind = node["type"]
        if kind in _NAMED_KINDS:
            self.named(node, space, pointer)
        elif kind == "array":
            if "items" not in node:
                raise _fail(pointer, "« items » manquant")
            self.walk(node["items"], space, f"{pointer}/items")
        elif kind == "map":
            if "values" not in node:
                raise _fail(pointer, "« values » manquant")
            self.walk(node["values"], space, f"{pointer}/values")
        elif isinstance(kind, dict | list):
            self.walk(kind, space, f"{pointer}/type")
        elif not isinstance(kind, str):
            raise _fail(pointer, "« type » invalide")

    def named(self, node: dict[str, Any], space: str, pointer: str) -> None:
        if not isinstance(node.get("name"), str) or not node["name"]:
            raise _fail(pointer, f"{node['type']} sans « name »")
        fullname, name, namespace = full_name(node, space)
        if fullname in self.contract.types:
            raise _fail(pointer, f"type {fullname} défini deux fois")
        kind = str(node["type"])
        self.contract.types[fullname] = NamedType(fullname, name, namespace, kind, node, pointer)
        if not self.contract.title:
            self.contract.title = fullname
        if kind in _RECORD_KINDS:
            fields = node.get("fields")
            if not isinstance(fields, list):
                raise _fail(pointer, f"record {fullname} : « fields » doit être une liste")
            for rank, item in enumerate(fields):
                where = f"{pointer}/fields/{rank}"
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    raise _fail(where, f"record {fullname} : champ sans « name »")
                if "type" not in item:
                    raise _fail(where, f"champ {item['name']} sans « type »")
                self.walk(item["type"], namespace, f"{where}/type")
        elif kind == "enum":
            symbols = node.get("symbols")
            if not isinstance(symbols, list) or not all(isinstance(s, str) for s in symbols):
                raise _fail(pointer, f"enum {fullname} : « symbols » doit être une liste de noms")
        elif not isinstance(node.get("size"), int) or isinstance(node.get("size"), bool):
            raise _fail(pointer, f"fixed {fullname} : « size » doit être un entier")


def _doc(node: dict[str, Any]) -> str:
    """La documentation (`doc`) d'un protocole, d'un message : du texte, ou rien."""
    doc = node.get("doc")
    return doc if isinstance(doc, str) else ""


def _load(raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParserError("syntax", str(exc)) from None
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ParserError("syntax", str(exc)) from None
    except RecursionError:
        # Le décodeur lit le JSON récursivement : un fichier très imbriqué épuise la pile.
        # Refus de ce fichier, qui le dit, plutôt que la panne du parseur (ticket D13).
        raise ParserError("syntax", TOO_DEEP) from None


def read_schema(raw: bytes) -> AvroContract:
    """Lit un `.avsc` : un schéma, ou un tableau de schémas (union à la racine)."""
    contract = AvroContract()
    _Reader(contract).walk(_load(raw), "", "#")
    return contract


def read_protocol(raw: bytes) -> AvroContract:
    """Lit un `.avpr` : ses types (imbriqués compris) et ses messages."""
    doc = _load(raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("protocol"), str):
        raise _fail("#", "« protocol » attendu")
    namespace = doc.get("namespace")
    protocol, space = doc["protocol"], namespace if isinstance(namespace, str) else ""
    if "." in protocol and not space:
        space = protocol.rsplit(".", 1)[0]
    contract = AvroContract(title=protocol, protocol=protocol, namespace=space, doc=_doc(doc))
    reader = _Reader(contract)
    types = doc.get("types")
    if not isinstance(types, list):
        raise _fail("#/types", "« types » doit être une liste")
    for rank, node in enumerate(types):
        reader.walk(node, space, f"#/types/{rank}")
    messages = doc.get("messages") or {}
    if not isinstance(messages, dict):
        raise _fail("#/messages", "« messages » doit être un objet")
    for name, message in messages.items():
        where = f"#/messages/{_pointer_token(str(name))}"
        if not isinstance(message, dict):
            raise _fail(where, "message attendu (objet)")
        request = message.get("request") or []
        if not isinstance(request, list):
            raise _fail(f"{where}/request", "« request » doit être une liste")
        schemas: list[Any] = []
        for rank, param in enumerate(request):
            if not isinstance(param, dict) or "type" not in param:
                raise _fail(f"{where}/request/{rank}", "paramètre sans « type »")
            reader.walk(param["type"], space, f"{where}/request/{rank}/type")
            schemas.append(param["type"])
        response = message.get("response", "null")
        reader.walk(response, space, f"{where}/response")
        schemas.append(response)
        errors = message.get("errors") or []
        if not isinstance(errors, list):
            raise _fail(f"{where}/errors", "« errors » doit être une liste")
        for rank, error in enumerate(errors):
            reader.walk(error, space, f"{where}/errors/{rank}")
        schemas.extend(errors)
        contract.messages.append(
            Message(
                str(name),
                tuple(schemas),
                doc=_doc(message),
                request=tuple(request),
                response=response,
                errors=tuple(errors),
                one_way=message.get("one-way") is True,
            )
        )
    return contract


def read_contract(path: str, raw: bytes) -> AvroContract:
    """Le modèle d'un contrat Avro, d'après son extension (`.avpr` : un protocole)."""
    return read_protocol(raw) if path.lower().endswith(_PROTOCOL_SUFFIX) else read_schema(raw)


def inspect_contract(path: str, raw: bytes) -> FoundContract | None:
    """Décrit un fichier du dépôt s'il est un contrat Avro, sans rien écrire."""
    if sniff_contract(path, raw) is None:
        return None
    try:
        found = read_contract(path, raw)
    except ParserError as exc:
        return FoundContract(path, "invalid", error=exc.detail or exc.code, format="avro")
    return FoundContract(path, "supported", title=found.title, format="avro")


# --- Opérations ----------------------------------------------------------------------------


def _used_types(contract: AvroContract, node: Any, space: str, out: set[str]) -> None:
    """Les types nommés qu'un schéma cite directement (tableaux, maps et unions
    traversés ; pas les champs d'un record)."""
    if isinstance(node, str):
        if node not in PRIMITIVES:
            out.add(contract.resolve(node, space))
    elif isinstance(node, list):
        for branch in node:
            _used_types(contract, branch, space, out)
    elif isinstance(node, dict):
        kind = node.get("type")
        if kind in _NAMED_KINDS:
            out.add(full_name(node, space)[0])
        elif kind == "array":
            _used_types(contract, node.get("items"), space, out)
        elif kind == "map":
            _used_types(contract, node.get("values"), space, out)
        else:
            _used_types(contract, kind, space, out)


def operations(contract: AvroContract) -> list[tuple[str, set[str]]]:
    """Chaque message du protocole (`Protocole.message`) et les types qu'il reçoit,
    renvoie ou lève ; aucun pour un `.avsc`."""
    out: list[tuple[str, set[str]]] = []
    for message in contract.messages:
        names: set[str] = set()
        for schema in message.schemas:
            _used_types(contract, schema, contract.namespace, names)
        out.append((f"{contract.protocol}.{message.name}", names))
    return out


# --- Conversion vers JSON Schema ---------------------------------------------------------


def _key(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name).strip("-").lower() or "type"


def _dest(prefix: str, fullname: str) -> str:
    return schema_file(f"{prefix}-{_key(fullname)}")


def _logical(base: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """Un schéma qui porte un type logique : le format JSON Schema le plus proche, le
    type logique gardé en `x-avro-logical-type` (et la précision d'un décimal)."""
    logical = node.get("logicalType")
    if not isinstance(logical, str) or not logical:
        return base
    out = dict(_LOGICAL[logical]) if logical in _LOGICAL else dict(base)
    out["x-avro-logical-type"] = logical
    for attribute in ("precision", "scale"):
        if isinstance(node.get(attribute), int) and logical in ("decimal", "big-decimal"):
            out[f"x-avro-{attribute}"] = node[attribute]
    return out


class _Converter:
    """Schémas Avro → JSON Schema 2020-12 :

    - primitifs vers leurs équivalents (`PRIMITIVES`) ; types logiques (`_LOGICAL`) ;
    - union avec `null` → propriété facultative ; autres unions → `oneOf` ;
    - `array` → `array` (`items`) ; `map` → `object` (`additionalProperties`) ;
    - type nommé → `$ref` vers son schéma ; `doc` → `description` ; `default` repris ;
    - type nommé absent du fichier → `x-unresolved-type` (nom complet), signalé."""

    def __init__(self, contract: AvroContract, prefix: str) -> None:
        self.contract, self.prefix = contract, prefix
        self.unresolved: set[str] = set()

    def reference(self, ref: str, space: str) -> dict[str, Any]:
        if ref in PRIMITIVES:
            return dict(PRIMITIVES[ref])
        fullname = self.contract.resolve(ref, space)
        if fullname in self.contract.types:
            return {"$ref": _dest(self.prefix, fullname)}
        self.unresolved.add(fullname)
        return {"x-unresolved-type": fullname}

    def schema(self, node: Any, space: str) -> dict[str, Any]:
        if isinstance(node, str):
            return self.reference(node, space)
        if isinstance(node, list):
            branches = [self.schema(branch, space) for branch in node]
            return branches[0] if len(branches) == 1 else {"oneOf": branches}
        kind = node["type"]
        if kind in _NAMED_KINDS:
            return {"$ref": _dest(self.prefix, full_name(node, space)[0])}
        if kind == "array":
            return {"type": "array", "items": self.schema(node["items"], space)}
        if kind == "map":
            return {"type": "object", "additionalProperties": self.schema(node["values"], space)}
        return _logical(self.schema(kind, space), node)

    def field(self, node: Any, space: str) -> tuple[dict[str, Any], bool]:
        """Le schéma du type d'un champ, et s'il est facultatif (union avec `null`)."""
        if not (isinstance(node, list) and "null" in node):
            return self.schema(node, space), False
        others = [branch for branch in node if branch != "null"]
        if not others:
            return {"type": "null"}, True
        return self.schema(others if len(others) > 1 else others[0], space), True

    def body(self, named: NamedType) -> dict[str, Any]:
        node = named.node
        out: dict[str, Any] = {"title": named.name}
        if isinstance(node.get("doc"), str) and node["doc"]:
            out["description"] = node["doc"]
        if named.kind in _RECORD_KINDS:
            properties: dict[str, Any] = {}
            required: list[str] = []
            for item in node["fields"]:
                prop, optional = self.field(item["type"], named.namespace)
                if isinstance(item.get("doc"), str) and item["doc"]:
                    prop = {**prop, "description": item["doc"]}
                if "default" in item:
                    prop = {**prop, "default": item["default"]}
                properties[item["name"]] = prop
                if not optional:
                    required.append(item["name"])
            out["type"] = "object"
            out["properties"] = properties
            if required:
                out["required"] = required
        elif named.kind == "enum":
            out.update(type="string", enum=list(node["symbols"]))
            if "default" in node:
                out["default"] = node["default"]
        else:  # fixed : une chaîne d'exactement `size` octets en JSON
            size = node["size"]
            base = {"type": "string", "minLength": size, "maxLength": size}
            out.update(_logical(base, node))
            out["x-avro-size"] = size
        out["x-avro-kind"] = named.kind
        if named.namespace:
            out["x-avro-namespace"] = named.namespace
        return out


def contract_schemas(path: str, raw: bytes) -> tuple[list[ParsedObject], list[ParseNote]]:
    """Les schémas tirés d'un contrat Avro, et les notes du compte rendu (types nommés
    référencés mais absents du fichier, non suivis)."""
    contract = read_contract(path, raw)
    prefix = path_prefix(path)
    found_operations = operations(contract)
    used_by: dict[str, set[str]] = {}
    for label, names in found_operations:
        for name in names:
            used_by.setdefault(name, set()).add(label)
    converter = _Converter(contract, prefix)
    objects: list[ParsedObject] = []
    for fullname in sorted(contract.types):
        named = contract.types[fullname]
        body = converter.body(named)
        body["$id"] = _dest(prefix, fullname)
        body["x-source"] = {"file": path, "pointer": named.pointer}
        if fullname in used_by:
            body["x-used-by"] = sorted(used_by[fullname])
        objects.append(
            ParsedObject(key=f"{prefix}-{_key(fullname)}", sources=[path], schema=dump_schema(body))
        )
    # Un message qui cite un type absent : signalé aussi.
    for _label, names in found_operations:
        converter.unresolved |= {name for name in names if name not in contract.types}
    notes = [ParseNote(path, "unresolved_type", name) for name in sorted(converter.unresolved)]
    return objects, notes


class AvroParser:
    """Parseur `avro` d'une source Git : schémas `.avsc` et protocoles `.avpr` reconnus
    par leur contenu, identifiés par leur chemin, un schéma par type nommé."""

    id = AVRO_PARSER_ID
    version = AVRO_PARSER_VERSION
    label = "Contrats Avro"
    cible = CIBLE_RAW

    def globs(self) -> list[str]:
        return list(_REPO_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        result = schema_plugin_run(context, self)
        # Comme GraphQL et WSDL (ticket c6725ef9) : à côté du découpage, la copie
        # intégrale de chaque contrat valide ; l'espace Contrats y lit une version
        # marquée depuis raw. Hors du moteur incrémental : le nom d'une copie dépend
        # de ses voisines.
        contracts: dict[str, tuple[bytes, ContractFacts]] = {}
        for path, raw in context.contents.items():
            if not (self.handles(path) and self.claims(path, raw)):
                continue
            try:
                found = read_contract(path, raw)
            except ParserError:
                continue  # mal formé : signalé, pas copié
            contracts[path] = (
                raw,
                ContractFacts(title=found.title, operations=len(found.messages)),
            )
        writes, deletes = contract_copy_actions(
            contracts, context.raw.read_index(AVRO_COPIES.index), kind=AVRO_COPIES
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
