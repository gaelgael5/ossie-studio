"""Les opérations d'un contrat et les références qu'y font les relations Flux (ticket
docflow 38b57b11, epic « Contrats — espace Contrats et formats GraphQL / WSDL »).

Gael : « dans la cartographie on pourra ajouter dans les relations Flux la possibilité
de pointer vers les contrats » ; « c'est un array » ; « le contrat + commande
optionnelle » ; « on vérifie les références quand on change le contrat et à la
publication ».

Une opération se nomme selon le format du contrat : `METHODE /chemin` (OpenAPI),
`Query.x`, `Mutation.x` ou `Subscription.x` (GraphQL), le nom de l'`operation`
(WSDL), le nom d'un message de protocole (Avro, ticket a4aa2865 ; un schéma `.avsc`
n'en a pas). Elle est cherchée dans **toutes les versions** disponibles du contrat.

Une version marquée depuis raw se vérifie sur le contenu en base (ticket fe9b62bd) : les
opérations de chaque copie sont calculées une fois par contenu (`contrats/raw.py`). Sans
raw connu ici, une telle version n'est pas vérifiable : une opération citée qui pourrait
y être n'est pas déclarée cassée.

Un contrat de fichiers (ticket 9d0054a7) n'a pas d'opération : une référence y cite, au
même niveau et facultativement, **un fichier** (sa clé, figée). Il est cherché dans toutes
les versions du contrat ; un fichier disparu de toutes est signalé (`flow_file_unknown`),
jamais retiré de la relation. Jamais une valeur de la colonne qui commande (décision de
Gael : le sens d'une valeur s'écrit une fois, dans le contrat).
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.space import Cartographie
from ossie_studio.contrats.files import read_version_spec
from ossie_studio.contrats.format import (
    FORMAT_AVRO,
    FORMAT_GRAPHQL,
    FORMAT_OPENAPI,
    FORMAT_WSDL,
    Contract,
    ContractError,
    ContractVersion,
    load_contracts,
    raw_contract_path,
    version_content_path,
)
from ossie_studio.contrats.raw import RawContracts, split_raw_path
from ossie_studio.parsers import avro, graphql, openapi, wsdl
from ossie_studio.parsers.base import ParserError

_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


def _openapi_operations(raw: bytes) -> set[str] | None:
    try:
        doc = openapi.load_document(raw)
    except openapi.OpenApiError:
        return None
    paths = doc.get("paths")
    out: set[str] = set()
    for route, item in paths.items() if isinstance(paths, dict) else ():
        if isinstance(item, dict):
            out |= {f"{m.upper()} {route}" for m in _HTTP_METHODS if isinstance(item.get(m), dict)}
    return out


def _graphql_operations(filename: str, raw: bytes) -> set[str] | None:
    try:
        schema = graphql.read_contract(filename, raw)
    except ParserError:
        return None
    out: set[str] = set()
    for op, type_name in schema.roots.items():
        root = schema.types.get(type_name)
        out |= {f"{op.capitalize()}.{f.name}" for f in (root.fields if root else ())}
    return out


def _wsdl_operations(raw: bytes) -> set[str] | None:
    try:
        found = wsdl.read_wsdl(raw)
    except ParserError:
        return None
    return {label.rsplit(".", 1)[-1] for label, _names in found.operations}


def _avro_operations(filename: str, raw: bytes) -> set[str] | None:
    try:
        found = avro.read_contract(filename, raw)
    except ParserError:
        return None
    return {message.name for message in found.messages}


def _read_operations(fmt: str, filename: str, raw: bytes) -> set[str] | None:
    """Les opérations d'un fichier de contrat ; None s'il ne se lit pas."""
    if fmt == FORMAT_OPENAPI:
        return _openapi_operations(raw)
    if fmt == FORMAT_GRAPHQL:
        return _graphql_operations(filename, raw)
    if fmt == FORMAT_WSDL:
        return _wsdl_operations(raw)
    if fmt == FORMAT_AVRO:
        return _avro_operations(filename, raw)
    return set()


# Opérations retenues par contenu (ticket cec00d29) : la fiche d'un contrat, et toute
# écriture qui la rend, relisait et réanalysait chaque version déposée (4,4 s pour trois
# versions de 0,5 Mo). La clé est l'empreinte du contenu, jamais le nom de la version :
# deux brouillons peuvent porter deux contenus sous le même nom, et une version
# remplacée change d'empreinte. Comme `_Catalog.operations` pour les copies raw. Un
# fichier illisible est retenu aussi (None), pour que la fiche ne le réanalyse pas
# (`contract_reading`, ticket 4fe25600, le signale).
_OPERATIONS: OrderedDict[tuple[str, str, bytes], frozenset[str] | None] = OrderedDict()
_OPERATIONS_MAX = 256
# Les lectures de l'espace Contrats tournent dans des fils (`asyncio.to_thread`).
_OPERATIONS_LOCK = threading.Lock()


def read_operations(fmt: str, filename: str, raw: bytes) -> set[str] | None:
    """Les opérations d'un fichier de contrat ; None s'il ne se lit pas."""
    key = (fmt, filename, hashlib.sha256(raw).digest())
    with _OPERATIONS_LOCK:
        if key in _OPERATIONS:
            _OPERATIONS.move_to_end(key)
            found = _OPERATIONS[key]
            return set(found) if found is not None else None
    read = _read_operations(fmt, filename, raw)
    computed = frozenset(read) if read is not None else None
    with _OPERATIONS_LOCK:
        _OPERATIONS[key] = computed
        while len(_OPERATIONS) > _OPERATIONS_MAX:
            _OPERATIONS.popitem(last=False)
    return set(computed) if computed is not None else None


def file_operations(fmt: str, filename: str, raw: bytes) -> set[str]:
    """Les opérations d'un fichier de contrat (vide s'il est illisible)."""
    return read_operations(fmt, filename, raw) or set()


def version_operations(
    root: Path, raw: RawContracts | None, contract: Contract, version: ContractVersion
) -> set[str] | None:
    """Les opérations d'une version (vide si elle est indisponible ou illisible) ; None
    pour une version marquée depuis raw qu'on ne peut pas vérifier ici (raw inconnu). Une
    version d'un contrat de fichiers (ticket dd1813f8) n'a pas d'opération."""
    if version.written:
        return set()
    if version.deposited:
        rel = version_content_path(root, raw, contract, version)
        return file_operations(contract.format, rel, (root / rel).read_bytes()) if rel else set()
    if raw is None:
        return None
    rel = raw_contract_path(root, raw, contract.format, version.source, version.path)
    found = split_raw_path(rel) if rel is not None else None
    operations = raw.operations(*found) if found is not None else frozenset()
    return set(operations) if operations is not None else None


def contract_operations(root: Path, raw: RawContracts | None, contract: Contract) -> list[str]:
    """Les opérations du contrat, toutes versions disponibles confondues, triées."""
    return contract_reading(root, raw, contract)[0]


def contract_reading(
    root: Path, raw: RawContracts | None, contract: Contract
) -> tuple[list[str], tuple[str, ...]]:
    """Les opérations du contrat (comme `contract_operations`) et, lues au même passage,
    les versions déposées dont le fichier ne se lit pas (ticket 4fe25600) : la fiche les
    signale et ne propose pas leur PDF. Une copie raw illisible n'est jamais tenue par la
    collecte : elle est déjà signalée comme disparue."""
    out: set[str] = set()
    unreadable: list[str] = []
    for version in contract.versions:
        if version.deposited:
            rel = version_content_path(root, raw, contract, version)
            if rel is None:
                continue
            found = read_operations(contract.format, rel, (root / rel).read_bytes())
            if found is None:
                unreadable.append(version.name)
            out |= found or set()
        else:
            out |= version_operations(root, raw, contract, version) or set()
    return sorted(out), tuple(unreadable)


def version_files(root: Path, contract: Contract, version: ContractVersion) -> dict[str, str]:
    """Les fichiers d'une version d'un contrat de fichiers (ticket 9d0054a7) : clé → nom.
    Vide pour une version déposée ou marquée depuis raw (un contrat d'API n'a pas de
    fichier), et pour un contenu absent ou illisible (signalé sur le contrat lui-même)."""
    if not version.written:
        return {}
    try:
        spec = read_version_spec(root, contract, version.name)
    except ContractError:
        return {}
    return {f.key: f.name for f in spec.files}


def contract_data_files(root: Path, contract: Contract) -> list[dict[str, str]]:
    """Les fichiers qu'une relation Flux peut citer, toutes versions confondues : ceux de
    la dernière version dans leur ordre, puis ceux des versions plus anciennes ; chacun
    avec son nom le plus récent."""
    found: dict[str, str] = {}
    for version in reversed(contract.versions):
        for key, name in version_files(root, contract, version).items():
            found.setdefault(key, name)
    return [{"key": key, "name": name} for key, name in found.items()]


@dataclass(frozen=True)
class ContractRef:
    """Une référence d'une relation Flux vers un contrat (et une opération), et, depuis le
    ticket 3d6e0c06, un schéma complémentaire de cette opération et une version de ce
    schéma (absente = la dernière ; Gael a validé qu'une référence descende jusque-là).
    Pour un contrat de fichiers (ticket 9d0054a7), `fichier` : la clé d'un de ses
    fichiers, à la place de l'opération."""

    contract: str
    operation: str = ""
    schema: str = ""
    version: str = ""
    fichier: str = ""


def flow_refs(value: Any) -> list[ContractRef]:
    """Les références lues dans la propriété `contrats` (les entrées mal formées sont
    ignorées : le schéma du type les refuse à l'écriture)."""
    out: list[ContractRef] = []
    for item in value if isinstance(value, list) else ():
        if isinstance(item, dict) and isinstance(item.get("contrat"), str):
            out.append(
                ContractRef(
                    item["contrat"],
                    _text(item.get("operation")),
                    _text(item.get("schema")),
                    _text(item.get("version")),
                    _text(item.get("fichier")),
                )
            )
    return out


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def ref_detail(ref: ContractRef) -> str:
    """La référence telle qu'un signalement la nomme : `CTR · OP · schéma · version`, ou
    `CTR · fichier` pour un contrat de fichiers."""
    parts = (ref.contract, ref.operation, ref.fichier, ref.schema, ref.version)
    return " · ".join(p for p in parts if p)


@dataclass(frozen=True)
class BrokenRef:
    """Une référence cassée : contrat inconnu, opération ou fichier absent de toutes ses
    versions, schéma inconnu, rattaché à une autre opération, ou version de schéma
    absente. Signalée, jamais bloquante (seule une clé de fichier inconnue **nouvelle** sur
    une relation est refusée à l'écriture, `cartographie/space.py`)."""

    contract: str
    operation: str
    # flow_contract_unknown | flow_operation_unknown | flow_file_unknown |
    # flow_schema_unknown | flow_schema_operation_mismatch | flow_schema_version_unknown
    code: str
    ref: ContractRef | None = None


class ContractIndex:
    """Les contrats de l'espace et leurs opérations, lus une fois pour vérifier
    plusieurs relations. `raw` : le raw de l'espace (en base) ; None quand il n'est pas
    connu ici, les versions marquées depuis raw ne sont alors pas vérifiables."""

    def __init__(
        self,
        root: Path,
        raw: RawContracts | None,
        contracts: dict[str, Contract] | None = None,
    ) -> None:
        self.root = root
        self.raw = raw
        self.contracts = contracts if contracts is not None else load_contracts(root)
        self._operations: dict[str, set[str]] = {}
        self._files: dict[str, set[str]] = {}
        # Contrats dont une version n'a pas pu être lue (raw inconnu ici).
        self._unverified: set[str] = set()

    def operations(self, key: str) -> set[str] | None:
        contract = self.contracts.get(key)
        if contract is None:
            return None
        if key not in self._operations:
            found: set[str] = set()
            for version in contract.versions:
                operations = version_operations(self.root, self.raw, contract, version)
                if operations is None:
                    self._unverified.add(key)
                found |= operations or set()
            self._operations[key] = found
        return self._operations[key]

    def files(self, key: str) -> set[str] | None:
        """Les clés des fichiers du contrat, toutes versions confondues (vide pour un
        contrat d'API) ; None si le contrat est inconnu."""
        contract = self.contracts.get(key)
        if contract is None:
            return None
        if key not in self._files:
            found: set[str] = set()
            for version in contract.versions:
                found |= set(version_files(self.root, contract, version))
            self._files[key] = found
        return self._files[key]

    def broken(self, refs: list[ContractRef]) -> list[BrokenRef]:
        out: list[BrokenRef] = []
        for ref in refs:
            operations = self.operations(ref.contract)
            code = ""
            if operations is None:
                code = "flow_contract_unknown"
            elif (
                ref.operation
                and ref.operation not in operations
                and ref.contract not in self._unverified
            ):
                code = "flow_operation_unknown"
            elif ref.fichier and ref.fichier not in (self.files(ref.contract) or set()):
                code = "flow_file_unknown"
            elif ref.schema:
                code = self._schema_broken(ref)
            if code:
                out.append(BrokenRef(ref.contract, ref.operation, code, ref))
        return out

    def _schema_broken(self, ref: ContractRef) -> str:
        """Le schéma cité (ticket 3d6e0c06) : inconnu du contrat, rattaché à une autre
        opération, ou version absente — vérifié aux mêmes moments que le contrat et
        l'opération (lecture, changement du contrat, publication)."""
        contract = self.contracts[ref.contract]
        schema = contract.schema(ref.schema)
        if schema is None:
            return "flow_schema_unknown"
        if schema.operation != ref.operation:
            return "flow_schema_operation_mismatch"
        if ref.version and schema.version(ref.version) is None:
            return "flow_schema_version_unknown"
        return ""


@dataclass(frozen=True)
class FlowUse:
    """Une relation Flux qui cite un contrat : sa désignation `type/CLÉ`, son nom, son
    fichier, l'opération citée (vide : le contrat entier), le schéma et sa version cités
    (ticket 3d6e0c06, vides sinon), le fichier cité d'un contrat de fichiers (ticket
    9d0054a7, vide sinon) et la cause si elle est cassée."""

    ref: str
    name: str
    path: str
    contract: str
    operation: str
    broken: str = ""
    schema: str = ""
    version: str = ""
    fichier: str = ""


def flow_uses(space: Cartographie, index: ContractIndex) -> list[FlowUse]:
    """Toutes les références d'objets de la cartographie vers des contrats, chacune
    vérifiée. Depuis le ticket 0318d40d, tout type peut lier un contrat (son réglage
    `liens_permis`), et les liens sont lus dans l'annexe de l'objet, contrats d'un flux
    pas encore migrés compris (`Cartographie.object_links`)."""
    out: list[FlowUse] = []
    for ref, (path, obj) in sorted(space.objects.items()):
        links = space.object_links.get(ref)
        if links is None:
            continue
        for item in flow_refs(list(links.contracts)):
            broken = index.broken([item])
            out.append(
                FlowUse(
                    ref,
                    obj.name,
                    path,
                    item.contract,
                    item.operation,
                    broken[0].code if broken else "",
                    item.schema,
                    item.version,
                    item.fichier,
                )
            )
    return out
