"""Les colonnes de contrats qui référencent une cible (epic 5be349e8, ticket 682eb892).

Gael, 15/12/2026 : les références posées sur les colonnes des contrats (ticket f48544d8,
`column_metadata`) doivent se voir aussi **depuis la cible** — la page d'un référentiel,
d'une définition, d'un objet ou d'un modèle de la cartographie, d'un dataset.

Calculé à la lecture, sans index : seuls les fichiers de métadonnées
(`contrats/<domaine>.<clé>.metadonnees.yaml`) sont lus, puis le manifeste des seuls contrats
qui visent la cible, pour leur nom. Le contenu des versions n'est jamais relu (critère du
ticket : rester rapide sur un espace avec beaucoup de contrats) : le fichier est donc
désigné par sa clé, telle que la métadonnée la porte.

Un fichier de métadonnées ou un manifeste illisible est passé en silence : la validation
avant publication le signale déjà (`metadata_rules`), et la page de la cible n'a pas à
échouer pour un contrat retouché à la main.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ossie_studio.contrats.column_metadata import (
    METADATA_NATURE,
    TYPE_REFERENCE,
    MetadataUnreadable,
    parse_metadata,
)
from ossie_studio.contrats.format import (
    CONTRATS_DIR,
    ContractError,
    manifest_path,
    read_manifest,
    split_contract_file,
)
from ossie_studio.tree_guard import is_plain_dir, is_plain_file, read_plain_text

_SUFFIX = f".{METADATA_NATURE}.yaml"


@dataclass(frozen=True)
class ReferencingColumn:
    """Une colonne d'un contrat qui référence la cible : de quoi la nommer et ouvrir le
    contrat sur sa version. `target` : la désignation visée, utile quand on demande toutes
    les cibles d'un domaine de datasets."""

    contract: str
    contract_name: str
    version: str
    file: str
    column: str
    target: str
    # Le rang de la version dans le contrat : les versions se suivent dans leur ordre, pas
    # dans celui de leur nom (« v10 » après « v9 »). Hors de la comparaison d'égalité.
    rank: int = field(default=0, compare=False)

    def payload(self) -> dict[str, str]:
        return {
            "contract": self.contract,
            "contract_name": self.contract_name,
            "version": self.version,
            "file": self.file,
            "column": self.column,
            "target": self.target,
        }


def _metadata_files(root: Path) -> list[str]:
    """Les fichiers de métadonnées de l'espace, triés. Un lien symbolique n'est ni listé ni
    lu (ticket 15e80eea)."""
    base = root / CONTRATS_DIR
    if not is_plain_dir(root, base):
        return []
    return sorted(
        rel
        for f in base.iterdir()
        if f.name.endswith(_SUFFIX)
        and is_plain_file(root, f)
        and split_contract_file(rel := f"{CONTRATS_DIR}/{f.name}") is not None
    )


def referencing_columns(
    root: Path, kind: str, wanted: Callable[[str], bool]
) -> list[ReferencingColumn]:
    """Les colonnes dont une référence vise une cible du genre `kind` acceptée par `wanted`
    (sa désignation), triées par nom de contrat, version, fichier et colonne. Une colonne
    qui vise deux fois la même cible n'est rendue qu'une fois."""
    out: set[ReferencingColumn] = set()
    for rel in _metadata_files(root):
        try:
            metadata = parse_metadata(read_plain_text(root, root / rel))
        except (MetadataUnreadable, OSError, UnicodeDecodeError):
            continue
        hits = [
            (entry, item.ref)
            for entry in metadata.entries
            for item in entry.items
            if item.type == TYPE_REFERENCE and item.target == kind and wanted(item.ref)
        ]
        if not hits:
            continue
        # Le manifeste n'est relu que pour un contrat qui vise la cible : son nom, et sa clé
        # exacte (le nom du fichier la met en minuscules).
        domain, key = split_contract_file(rel) or ("", "")
        try:
            contract = read_manifest(root, manifest_path(domain, key))
        except (ContractError, OSError, UnicodeDecodeError):
            continue  # contrat retiré ou illisible : rien à ouvrir
        ranks = {v.ref: at for at, v in enumerate(contract.versions)}
        out.update(
            ReferencingColumn(
                contract=contract.key,
                contract_name=contract.name or contract.key,
                version=entry.version,
                file=entry.file,
                column=entry.column,
                target=ref,
                rank=ranks.get(entry.version, len(ranks)),
            )
            for entry, ref in hits
        )
    return sorted(
        out,
        key=lambda c: (
            c.contract_name.casefold(),
            c.contract,
            c.rank,
            c.version,
            c.file,
            c.column,
            c.target,
        ),
    )
