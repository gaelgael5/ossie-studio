"""Métadonnées des colonnes d'un contrat de fichiers (epic 5be349e8, ticket f48544d8).

Gael, 15/12/2026 : « Dans les contrats je voudrais pouvoir ajouter des métadonnées sur les
colonnes. Ça se stocke dans un fichier dédié métadonnée. Une métadonnée, un type de
métadonnée. Pour commencer on fait la référence. »

Décisions reportées ici :

- **un fichier dédié** par contrat, à côté des autres (nommage à plat) ; le contenu d'une
  version (`<version>.fichiers.yaml`) n'est jamais touché : sans métadonnée, les fichiers
  d'un contrat restent identiques à l'octet près, et le fichier n'existe pas ;
- chaque métadonnée désigne sa colonne par **la version, le fichier et le nom** de la
  colonne (le nom est unique dans un fichier, contrôlé par `files_model`) ;
- chaque métadonnée a un **`type`** ; le seul est `reference`, d'autres viendront : un type
  inconnu est signalé, jamais pris pour une référence ;
- une référence porte le **genre** de sa cible (`cible`) et sa désignation stable (`ref`) :
  le nom d'un référentiel entier, la clé d'une définition, `type/CLÉ` d'un objet de la
  cartographie (comme les relations), `domaine/dataset` (comme l'annexe d'un diagramme de
  datasets), le slug d'un modèle de la cartographie.

```
contrats/<domaine>.<clé>.metadonnees.yaml
```

```yaml
colonnes:
- version: v2
  fichier: livres
  colonne: Auteur
  metadonnees:
  - type: reference
    cible: objet
    ref: personne/AUT-01
```

Les colonnes sont rangées par version, fichier et nom : le même contenu donne les mêmes
octets, quel que soit l'ordre des écritures. Les métadonnées d'une colonne gardent l'ordre de
la personne.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.model import is_valid_key as is_valid_object_key
from ossie_studio.cartographie.model import split_ref
from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    contract_prefix,
    plain_target,
    unlink_own_file,
)
from ossie_studio.domains.documents import is_valid_domain_name
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import is_valid_slug
from ossie_studio.tree_guard import is_plain_file, read_plain_text

METADATA_NATURE = "metadonnees"

TYPE_REFERENCE = "reference"
TYPES = (TYPE_REFERENCE,)

# Les genres de cible d'une référence (Gael : « vers un référentiel, vers une définition,
# vers un objet de la carto ou vers un modèle », plus les datasets dans l'epic).
TARGET_REFERENTIEL = "referentiel"
TARGET_DEFINITION = "definition"
TARGET_OBJECT = "objet"
TARGET_DATASET = "dataset"
TARGET_MODEL = "modele"
TARGET_KINDS = (TARGET_REFERENTIEL, TARGET_DEFINITION, TARGET_OBJECT, TARGET_DATASET, TARGET_MODEL)

# Une désignation : du texte sur une ligne, sans blanc de bord.
_REF = re.compile(r"^\S(?:[^\n\r]*\S)?$")
_REF_MAX = 200
_DATASET_SEPARATOR = "/"


class MetadataUnreadable(Exception):
    """Le fichier des métadonnées ne se lit pas : YAML illisible, ou pas la forme attendue
    (un objet `colonnes`, une liste d'objets)."""


@dataclass(frozen=True)
class Metadata:
    """Une métadonnée d'une colonne. Pour une référence : le genre de la cible et sa
    désignation."""

    type: str
    target: str = ""
    ref: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type}
        if self.target:
            out["cible"] = self.target
        if self.ref:
            out["ref"] = self.ref
        return out


@dataclass(frozen=True)
class ColumnEntry:
    version: str
    file: str
    column: str
    items: tuple[Metadata, ...] = ()

    def at(self, version: str, file: str, column: str) -> bool:
        return (self.version, self.file, self.column) == (version, file, column)

    def mapping(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "fichier": self.file,
            "colonne": self.column,
            "metadonnees": [m.mapping() for m in self.items],
        }


def _sorted(entries: Iterable[ColumnEntry]) -> tuple[ColumnEntry, ...]:
    return tuple(
        sorted((e for e in entries if e.items), key=lambda e: (e.version, e.file, e.column))
    )


@dataclass(frozen=True)
class ColumnMetadata:
    """Toutes les métadonnées des colonnes d'un contrat, toutes versions confondues. Les
    modifications sont pures et rendent un nouvel ensemble, toujours rangé."""

    entries: tuple[ColumnEntry, ...] = ()

    def of(self, version: str, file: str, column: str) -> tuple[Metadata, ...]:
        found = next((e for e in self.entries if e.at(version, file, column)), None)
        return found.items if found is not None else ()

    def of_version(self, version: str) -> tuple[ColumnEntry, ...]:
        return tuple(e for e in self.entries if e.version == version)

    def put(
        self, version: str, file: str, column: str, items: Iterable[Metadata]
    ) -> ColumnMetadata:
        """Remplace les métadonnées de la colonne ; une même métadonnée n'est gardée qu'une
        fois, à sa première place. Aucune : la colonne sort du fichier."""
        kept = tuple(dict.fromkeys(items))
        others = [e for e in self.entries if not e.at(version, file, column)]
        return ColumnMetadata(_sorted([*others, ColumnEntry(version, file, column, kept)]))

    def renamed(self, version: str, file: str, old: str, new: str) -> ColumnMetadata:
        """Les métadonnées de la colonne `old` passent à `new` (renommage)."""
        if old == new:
            return self
        moved = self.of(version, file, old)
        if not moved:
            return self
        return self.put(version, file, old, ()).put(
            version, file, new, (*self.of(version, file, new), *moved)
        )

    def without_columns(self, version: str, gone: set[tuple[str, str]]) -> ColumnMetadata:
        """Sans les colonnes `gone` ((fichier, colonne)) de la version : elles ont disparu."""
        if not gone:
            return self
        return ColumnMetadata(
            tuple(e for e in self.entries if e.version != version or (e.file, e.column) not in gone)
        )

    def without_version(self, version: str) -> ColumnMetadata:
        return ColumnMetadata(tuple(e for e in self.entries if e.version != version))

    def copied(self, source: str, target: str) -> ColumnMetadata:
        """Les métadonnées de la version `source` recopiées sur `target` : une nouvelle
        version part d'une copie complète de la dernière, ses colonnes comprises."""
        copies = [replace(e, version=target) for e in self.of_version(source)]
        return ColumnMetadata(_sorted([*self.without_version(target).entries, *copies]))

    def mapping(self) -> dict[str, Any]:
        return {"colonnes": [e.mapping() for e in self.entries]}


# --- Lecture et écriture du YAML --------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _list_of_mappings(value: Any, where: str) -> list[dict[str, Any]]:
    """Une liste d'objets ; une autre forme rend le fichier illisible plutôt que de perdre
    en silence ce qu'une personne a écrit à la main."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise MetadataUnreadable(f"{where} : liste d'objets attendue")
    return value


def parse_metadata(text: str) -> ColumnMetadata:
    """Les métadonnées lues, sans les contrôler (`metadata_problems`). Lève
    MetadataUnreadable : YAML illisible ou forme inattendue."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise MetadataUnreadable(str(exc).splitlines()[0]) from None
    if data is None:
        return ColumnMetadata()
    if not isinstance(data, dict):
        raise MetadataUnreadable("objet attendu")
    entries = []
    for rank, row in enumerate(_list_of_mappings(data.get("colonnes"), "colonnes")):
        items = _list_of_mappings(row.get("metadonnees"), f"colonnes[{rank}].metadonnees")
        entries.append(
            ColumnEntry(
                version=_text(row.get("version")),
                file=_text(row.get("fichier")),
                column=_text(row.get("colonne")),
                items=tuple(
                    Metadata(
                        type=_text(item.get("type")),
                        target=_text(item.get("cible")),
                        ref=_text(item.get("ref")),
                    )
                    for item in items
                ),
            )
        )
    # Rangé tel que lu, sans tri : une entrée retouchée à la main reste à sa place pour les
    # contrôles (`colonnes[<rang>]`) ; la prochaine écriture la range.
    return ColumnMetadata(tuple(entries))


def dump_metadata(metadata: ColumnMetadata) -> str:
    """Le YAML des métadonnées : même contenu, mêmes octets."""
    return dump_model(ColumnMetadata(_sorted(metadata.entries)).mapping())


def metadata_path(contract: Contract) -> str:
    return f"{contract_prefix(contract.domain, contract.key)}.{METADATA_NATURE}.yaml"


def file_read_metadata(root: Path, contract: Contract) -> ColumnMetadata:
    """Les métadonnées du contrat ; aucune si le fichier n'existe pas. Lève ContractError
    `contract_metadata_unreadable` pour un fichier illisible : l'écrire par-dessus effacerait
    ce qu'une personne y a mis à la main."""
    target = root / metadata_path(contract)
    # Un lien symbolique n'est pas le fichier du contrat (ticket 15e80eea) : jamais lu.
    if not is_plain_file(root, target):
        return ColumnMetadata()
    try:
        return parse_metadata(read_plain_text(root, target))
    except (MetadataUnreadable, OSError, UnicodeDecodeError) as exc:
        raise ContractError("contract_metadata_unreadable", f"{contract.key} · {exc}") from None


def file_write_metadata(root: Path, contract: Contract, metadata: ColumnMetadata) -> None:
    """Écrit les métadonnées ; sans aucune, le fichier est retiré (il n'existe pas tant
    qu'aucune métadonnée n'est posée)."""
    rel = metadata_path(contract)
    if not any(e.items for e in metadata.entries):
        unlink_own_file(root, rel)
        return
    target = plain_target(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_metadata(metadata), encoding="utf-8")


# --- Contrôles -----------------------------------------------------------------------------


def _valid_ref(target: str, ref: str) -> bool:
    if len(ref) > _REF_MAX or not _REF.fullmatch(ref):
        return False
    if target == TARGET_OBJECT:
        # La forme complète est exigée : une clé seule peut exister dans plusieurs types.
        type_slug, key = split_ref(ref)
        return type_slug is not None and is_valid_slug(type_slug) and is_valid_object_key(key)
    if target == TARGET_DATASET:
        domain, separator, dataset = ref.partition(_DATASET_SEPARATOR)
        return bool(separator) and is_valid_domain_name(domain) and bool(dataset)
    return True


def item_problem(item: Metadata) -> str:
    """Ce qui ne va pas dans la forme d'une métadonnée (vide : rien) : `type`, `cible` ou
    `ref`."""
    if item.type not in TYPES:
        return "type"
    if item.target not in TARGET_KINDS:
        return "cible"
    if not _valid_ref(item.target, item.ref):
        return "ref"
    return ""


def checked_items(items: Iterable[Metadata], label: str) -> tuple[Metadata, ...]:
    """Les métadonnées à écrire sur une colonne ; lève ContractError
    `contract_metadata_invalid` à la première mal formée."""
    out = tuple(items)
    for item in out:
        wrong = item_problem(item)
        if wrong:
            raise ContractError("contract_metadata_invalid", f"{label} · {wrong} · {item.ref}")
    return out


@dataclass(frozen=True)
class MetadataProblem:
    """Un problème du fichier des métadonnées : un code et ses arguments, pour le journal
    de publication comme pour la fiche."""

    code: str
    args: dict[str, str]


def metadata_problems(
    contract: Contract,
    metadata: ColumnMetadata,
    columns_of: Callable[[str], dict[str, set[str]] | None],
) -> list[MetadataProblem]:
    """Les problèmes de forme (`contract_metadata_invalid`) et de colonne absente
    (`contract_metadata_column_unknown`). `columns_of(version)` : les colonnes de chaque
    fichier de la version, None si elle n'existe pas ou ne se lit pas (déjà signalée par le
    contrat : rien n'est dit ici de ses colonnes). Les cibles absentes sont vues à part
    (`metadata_targets`), elles demandent de lire les autres espaces."""
    out: list[MetadataProblem] = []
    for rank, entry in enumerate(metadata.entries):
        base = {
            "contract": contract.key,
            "version": entry.version,
            "file": entry.file,
            "column": entry.column,
        }
        if not (entry.version and entry.file and entry.column):
            out.append(
                MetadataProblem("contract_metadata_invalid", {**base, "where": f"colonnes[{rank}]"})
            )
            continue
        for at, item in enumerate(entry.items):
            if item_problem(item):
                where = f"colonnes[{rank}].metadonnees[{at}]"
                out.append(MetadataProblem("contract_metadata_invalid", {**base, "where": where}))
        known = contract.version(entry.version) is not None
        columns = columns_of(entry.version) if known else {}
        if columns is not None and entry.column not in columns.get(entry.file, set()):
            out.append(MetadataProblem("contract_metadata_column_unknown", base))
    return out
