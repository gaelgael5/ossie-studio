"""Copies **intégrales** des contrats collectés, à côté de leur découpage en schémas
(ticket docflow e79d008f pour OpenAPI ; c6725ef9 pour GraphQL et WSDL ; a4aa2865 pour
Avro).

Gael, 24/11/2026 : « il faut également pouvoir voir le contrat complet. Tu vas le
recopier dans le répertoire sous un nom spécifique contrat.full.openapi.yaml ».
L'espace Contrats (ticket c6725ef9) s'appuie sur ces copies : une version marquée
depuis raw pointe vers le contrat d'origine (source et chemin dans le dépôt), et se
lit dans sa copie, que chaque collecte tient à jour — rien n'est recopié dans
`contrats/`.

Une famille de copies par format (`CopyKind`) : son nom de copie en dur et son index
(`raw/contracts-index.yaml` pour OpenAPI, inchangé ; un index par format pour les
autres, chacun tenu par son parseur). Toutes les copies vivent sous `raw/contracts/`,
dans le dossier où l'explorateur range les schémas du contrat.

La copie est **intégrale et telle quelle** : c'est le contrat imposé par le tiers,
on ne le reformate pas.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

from ossie_studio.parsers.base import OutputAction

CONTRACTS_DIR = "contracts"
CONTRACTS_INDEX_VERSION = 1


@dataclass(frozen=True)
class CopyKind:
    """Une famille de copies : le format, l'index sous `raw/`, le nom en dur de la
    copie et, pour un contrat dont l'extension d'origine change la lecture (un JSON
    d'introspection GraphQL), l'extension gardée en suffixe."""

    format: str
    index: str
    name: str
    keep_suffixes: tuple[str, ...] = ()

    def full_name(self, source: str) -> str:
        suffix = PurePosixPath(source.lower()).suffix
        return f"{self.name}{suffix}" if suffix in self.keep_suffixes else self.name


OPENAPI_COPIES = CopyKind("openapi", "contracts-index.yaml", "contrat.full.openapi.yaml")
GRAPHQL_COPIES = CopyKind(
    "graphql", "contracts-index-graphql.yaml", "contrat.full.graphql", keep_suffixes=(".json",)
)
WSDL_COPIES = CopyKind("wsdl", "contracts-index-wsdl.yaml", "contrat.full.wsdl")
# Avro (ticket a4aa2865) : l'extension d'origine dit schéma (`.avsc`) ou protocole
# (`.avpr`), elle est toujours gardée (`contrat.full.avro.avsc`).
AVRO_COPIES = CopyKind(
    "avro", "contracts-index-avro.yaml", "contrat.full.avro", keep_suffixes=(".avsc", ".avpr")
)
COPY_KINDS = {k.format: k for k in (OPENAPI_COPIES, GRAPHQL_COPIES, WSDL_COPIES, AVRO_COPIES)}


def contract_folder(source: str) -> str:
    """Dossier d'affichage du contrat — le même que celui de ses schémas dans
    l'arborescence d'origine (`explorer.object_folder`) : le dossier du fichier dans
    le dépôt."""
    return source.rsplit("/", 1)[0] if "/" in source else ""


def copy_names(sources: Iterable[str], *, kind: CopyKind = OPENAPI_COPIES) -> dict[str, str]:
    """Contrat d'origine → chemin de sa copie sous `contracts/`.

    Un seul contrat de ce format dans le dossier : exactement le nom en dur (p. ex.
    `contrat.full.openapi.yaml`). Plusieurs (cas réel : `api/OAS/send-event` porte
    les contrats AMS et PSSA) : `<radical>.<nom en dur>`, pour que chacun ait sa
    copie sans perdre le suffixe qui le signale."""
    by_folder: dict[str, list[str]] = {}
    for source in sorted(set(sources)):
        by_folder.setdefault(contract_folder(source), []).append(source)
    out: dict[str, str] = {}
    for folder, items in by_folder.items():
        prefix = f"{folder}/" if folder else ""
        stems = [PurePosixPath(s).stem for s in items]
        for source in items:
            name = kind.full_name(source)
            stem = PurePosixPath(source).stem
            # Deux contrats de même radical (`schema.graphql` et son introspection
            # `schema.json`) : le nom de fichier entier les départage.
            label = PurePosixPath(source).name if stems.count(stem) > 1 else stem
            out[source] = f"{prefix}{name}" if len(items) == 1 else f"{prefix}{label}.{name}"
    return out


@dataclass(frozen=True)
class ContractEntry:
    """Une copie de contrat : son chemin sous `contracts/`, le contrat d'origine,
    son titre, sa version déclarée, son nombre d'opérations et son format (celui de
    l'index qui la porte)."""

    path: str
    source: str
    title: str
    version: str
    operations: int
    format: str = "openapi"


def parse_contracts_index(text: str | None, fmt: str = "openapi") -> dict[str, ContractEntry]:
    try:
        data = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        return {}
    rows = data.get("contracts") if isinstance(data, dict) else None
    out: dict[str, ContractEntry] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("path"):
            continue
        entry = ContractEntry(
            path=str(row["path"]),
            source=str(row.get("source", "")),
            title=str(row.get("title", "")),
            version=str(row.get("version", "")),
            operations=int(row.get("operations") or 0),
            format=fmt,
        )
        out[entry.path] = entry
    return out


def dump_contracts_index(entries: dict[str, ContractEntry]) -> str:
    mapping = {
        "version": CONTRACTS_INDEX_VERSION,
        "contracts": [
            {
                "path": e.path,
                "source": e.source,
                "title": e.title,
                "version": e.version,
                "operations": e.operations,
            }
            for e in (entries[p] for p in sorted(entries))
        ],
    }
    return yaml.safe_dump(mapping, sort_keys=False, allow_unicode=True, default_flow_style=False)


@dataclass(frozen=True)
class ContractFacts:
    """Ce que l'index retient d'un contrat valide : titre, version, opérations."""

    title: str = ""
    version: str = ""
    operations: int = 0


def contract_copy_actions(
    contracts: dict[str, tuple[bytes, ContractFacts]],
    previous_index: str | None,
    *,
    kind: CopyKind,
) -> tuple[list[OutputAction], list[str]]:
    """Écritures et suppressions (relatives à `raw/`) des copies intégrales d'un format.

    `contracts` : contrats **valides** de la source (chemin → contenu, faits retenus).
    Toutes les copies sont recalculées à chaque collecte — le nom de l'une dépend de
    ses voisines (un second contrat dans le dossier renomme la première) ; une copie
    identique ne change rien au commit. Une copie dont le contrat a disparu ou est
    devenu invalide est supprimée."""
    names = copy_names(contracts, kind=kind)
    entries: dict[str, ContractEntry] = {}
    writes: list[OutputAction] = []
    for source, (raw, facts) in sorted(contracts.items()):
        rel = names[source]
        entries[rel] = ContractEntry(
            rel, source, facts.title, facts.version, facts.operations, kind.format
        )
        writes.append(OutputAction(path=f"{CONTRACTS_DIR}/{rel}", content=raw.decode("utf-8-sig")))
    deletes = [
        f"{CONTRACTS_DIR}/{old}"
        for old in sorted(parse_contracts_index(previous_index, kind.format))
        if old not in entries
    ]
    if entries or previous_index is not None:
        writes.append(OutputAction(path=kind.index, content=dump_contracts_index(entries)))
    return writes, deletes


def read_contracts_index(raw_dir: Path, kind: CopyKind) -> dict[str, ContractEntry]:
    """L'index des copies d'un format, lu dans un répertoire `raw/` (vide s'il manque)."""
    index_file = raw_dir / kind.index
    try:
        text = index_file.read_text(encoding="utf-8") if index_file.is_file() else None
    except OSError:
        return {}
    return parse_contracts_index(text, kind.format)


def raw_contract_copy(raw_dir: Path, kind: CopyKind, source: str) -> str | None:
    """La copie (chemin relatif à `raw/`) du contrat d'origine `source`, si la
    dernière collecte l'a tenue et qu'elle est présente ; None sinon (contrat disparu
    du dépôt, devenu invalide ou exclu)."""
    for entry in read_contracts_index(raw_dir, kind).values():
        if entry.source == source:
            rel = f"{CONTRACTS_DIR}/{entry.path}"
            return rel if (raw_dir / rel).is_file() else None
    return None
