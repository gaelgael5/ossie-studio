"""Règle de publication des métadonnées des colonnes d'un contrat de fichiers (epic
5be349e8, ticket f48544d8).

- **cible absente** (supprimée, renommée, jamais créée) : **erreur**, qui nomme le contrat,
  la version, le fichier, la colonne et la cible. Supprimer une cible encore référencée
  reste permis, c'est la publication qui bloque (même principe que l'epic 80ce1589,
  contrainte entre référentiels) ;
- **fichier illisible ou métadonnée mal formée**, retouché à la main : **erreur** — une
  référence qu'on ne sait pas lire ne se vérifie pas. Le contrat s'ouvre quand même : la
  fiche ne lit ses métadonnées que pour les montrer ;
- **colonne absente** : **avertissement**. La métadonnée ne dit plus rien (la colonne a pu
  être retirée par un outil qui ne connaît pas ce fichier) ; elle ne promet rien de faux
  aux partenaires.

Chaque constat est rangé sur le fichier des métadonnées : la page Publier en retrouve le
contrat par son chemin (« Ouvrir le contrat », bug 52d18d33).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

from ossie_studio.contrats.column_metadata import (
    ColumnMetadata,
    MetadataUnreadable,
    item_problem,
    metadata_path,
    metadata_problems,
    parse_metadata,
)
from ossie_studio.contrats.files import read_version_spec
from ossie_studio.contrats.format import FORMAT_FILES, Contract, ContractError, read_contracts
from ossie_studio.contrats.metadata_targets import TargetIndex
from ossie_studio.drafts.validation import VALIDATION_RULES, Finding, Level, _digest
from ossie_studio.tree_guard import is_plain_file, read_plain_text

RULE = "contract_metadata"

# Un constat : son code, ses arguments, ce qui le distingue des autres du même fichier.
_Make = Callable[[str, dict[str, str], str], Finding]

_LEVELS: dict[str, Level] = {
    "contract_metadata_unreadable": "error",
    "contract_metadata_invalid": "error",
    "contract_metadata_target_unknown": "error",
    "contract_metadata_column_unknown": "warning",
}


def _columns_of(root: Path, contract: Contract) -> dict[str, dict[str, set[str]] | None]:
    """Les colonnes de chaque fichier, par version ; None pour une version illisible."""
    out: dict[str, dict[str, set[str]] | None] = {}
    for version in contract.versions:
        try:
            spec = read_version_spec(root, contract, version.name)
        except ContractError:
            out[version.name] = None
            continue
        out[version.name] = {f.key: {c.name for c in f.columns} for f in spec.files}
    return out


class ContractMetadataRule:
    name = RULE

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        targets = TargetIndex(view)
        for contract in read_contracts(view, raw=None).contracts:
            if contract.format != FORMAT_FILES:
                continue
            rel = metadata_path(contract)
            if is_plain_file(view, view / rel):
                out += self._check_contract(view, rel, contract, targets)
        return out

    def _check_contract(
        self, view: Path, rel: str, contract: Contract, targets: TargetIndex
    ) -> list[Finding]:
        digest = _digest(view / rel)

        def finding(code: str, args: dict[str, str], what: str) -> Finding:
            fingerprint = hashlib.sha256(f"{digest}\n{code}\n{what}".encode()).hexdigest()
            return Finding(_LEVELS[code], rel, self.name, code, args, fingerprint)

        try:
            metadata = parse_metadata(read_plain_text(view, view / rel))
        except (MetadataUnreadable, OSError, UnicodeDecodeError) as exc:
            args = {"contract": contract.key, "detail": str(exc)}
            return [finding("contract_metadata_unreadable", args, "")]
        columns = _columns_of(view, contract)
        found = [
            finding(p.code, p.args, "|".join(p.args.values()))
            for p in metadata_problems(contract, metadata, lambda v: columns.get(v))
        ]
        return found + self._targets(contract, metadata, targets, finding)

    @staticmethod
    def _targets(
        contract: Contract, metadata: ColumnMetadata, targets: TargetIndex, finding: _Make
    ) -> list[Finding]:
        out = []
        for entry in metadata.entries:
            for item in entry.items:
                # Une métadonnée mal formée est déjà signalée : sa cible ne se cherche pas.
                if item_problem(item) or targets.exists(item.target, item.ref):
                    continue
                args = {
                    "contract": contract.key,
                    "version": entry.version,
                    "file": entry.file,
                    "column": entry.column,
                    "kind": item.target,
                    "target": item.ref,
                }
                out.append(
                    finding("contract_metadata_target_unknown", args, "|".join(args.values()))
                )
        return out


def register() -> None:
    """Ajoute la règle des métadonnées de colonnes au journal du brouillon (idempotent)."""
    if not any(isinstance(r, ContractMetadataRule) for r in VALIDATION_RULES):
        VALIDATION_RULES.append(ContractMetadataRule())


register()
