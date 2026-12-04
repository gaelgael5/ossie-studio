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
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.model import FLOW_ARCHIMATE, FLOW_CONTRACTS
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.contrats.format import (
    FORMAT_AVRO,
    FORMAT_GRAPHQL,
    FORMAT_OPENAPI,
    FORMAT_WSDL,
    Contract,
    ContractVersion,
    load_contracts,
    raw_contract_path,
    version_content_path,
)
from ossie_studio.contrats.raw import RawContracts, split_raw_path
from ossie_studio.parsers import avro, graphql, openapi, wsdl
from ossie_studio.parsers.base import ParserError

_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


def _openapi_operations(raw: bytes) -> set[str]:
    try:
        doc = openapi.load_document(raw)
    except openapi.OpenApiError:
        return set()
    paths = doc.get("paths")
    out: set[str] = set()
    for route, item in paths.items() if isinstance(paths, dict) else ():
        if isinstance(item, dict):
            out |= {f"{m.upper()} {route}" for m in _HTTP_METHODS if isinstance(item.get(m), dict)}
    return out


def _graphql_operations(filename: str, raw: bytes) -> set[str]:
    try:
        schema = graphql.read_contract(filename, raw)
    except ParserError:
        return set()
    out: set[str] = set()
    for op, type_name in schema.roots.items():
        root = schema.types.get(type_name)
        out |= {f"{op.capitalize()}.{f.name}" for f in (root.fields if root else ())}
    return out


def _wsdl_operations(raw: bytes) -> set[str]:
    try:
        found = wsdl.read_wsdl(raw)
    except ParserError:
        return set()
    return {label.rsplit(".", 1)[-1] for label, _names in found.operations}


def _avro_operations(filename: str, raw: bytes) -> set[str]:
    try:
        found = avro.read_contract(filename, raw)
    except ParserError:
        return set()
    return {message.name for message in found.messages}


def file_operations(fmt: str, filename: str, raw: bytes) -> set[str]:
    """Les opérations d'un fichier de contrat (vide s'il est illisible)."""
    if fmt == FORMAT_OPENAPI:
        return _openapi_operations(raw)
    if fmt == FORMAT_GRAPHQL:
        return _graphql_operations(filename, raw)
    if fmt == FORMAT_WSDL:
        return _wsdl_operations(raw)
    if fmt == FORMAT_AVRO:
        return _avro_operations(filename, raw)
    return set()


def version_operations(
    root: Path, raw: RawContracts | None, contract: Contract, version: ContractVersion
) -> set[str] | None:
    """Les opérations d'une version (vide si elle est indisponible ou illisible) ; None
    pour une version marquée depuis raw qu'on ne peut pas vérifier ici (raw inconnu)."""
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
    out: set[str] = set()
    for version in contract.versions:
        out |= version_operations(root, raw, contract, version) or set()
    return sorted(out)


@dataclass(frozen=True)
class ContractRef:
    """Une référence d'une relation Flux vers un contrat (et une opération)."""

    contract: str
    operation: str = ""


def flow_refs(value: Any) -> list[ContractRef]:
    """Les références lues dans la propriété `contrats` (les entrées mal formées sont
    ignorées : le schéma du type les refuse à l'écriture)."""
    out: list[ContractRef] = []
    for item in value if isinstance(value, list) else ():
        if isinstance(item, dict) and isinstance(item.get("contrat"), str):
            operation = item.get("operation")
            out.append(
                ContractRef(item["contrat"], operation if isinstance(operation, str) else "")
            )
    return out


@dataclass(frozen=True)
class BrokenRef:
    """Une référence cassée : contrat inconnu, ou opération absente de toutes ses
    versions. Signalée, jamais bloquante."""

    contract: str
    operation: str
    code: str  # flow_contract_unknown | flow_operation_unknown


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

    def broken(self, refs: list[ContractRef]) -> list[BrokenRef]:
        out: list[BrokenRef] = []
        for ref in refs:
            operations = self.operations(ref.contract)
            if operations is None:
                out.append(BrokenRef(ref.contract, ref.operation, "flow_contract_unknown"))
            elif (
                ref.operation
                and ref.operation not in operations
                and ref.contract not in self._unverified
            ):
                out.append(BrokenRef(ref.contract, ref.operation, "flow_operation_unknown"))
        return out


@dataclass(frozen=True)
class FlowUse:
    """Une relation Flux qui cite un contrat : sa désignation `type/CLÉ`, son nom, son
    fichier, l'opération citée (vide : le contrat entier) et la cause si elle est
    cassée."""

    ref: str
    name: str
    path: str
    contract: str
    operation: str
    broken: str = ""


def flow_uses(space: Cartographie, index: ContractIndex) -> list[FlowUse]:
    """Toutes les références des relations Flux vers des contrats, chacune vérifiée."""
    out: list[FlowUse] = []
    for ref, (path, obj) in sorted(space.objects.items()):
        if space.archimate_of(obj.type) != FLOW_ARCHIMATE:
            continue
        for item in flow_refs(obj.properties.get(FLOW_CONTRACTS)):
            broken = index.broken([item])
            out.append(
                FlowUse(
                    ref,
                    obj.name,
                    path,
                    item.contract,
                    item.operation,
                    broken[0].code if broken else "",
                )
            )
    return out
