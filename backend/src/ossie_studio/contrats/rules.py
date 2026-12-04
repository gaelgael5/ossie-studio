"""Règle de publication des contrats (ticket 8557af9d).

Une version ou un document de contrat « marqué depuis raw » pointe vers une source Git
(`source` + `chemin` dans `contrat.yaml`). Si cette source n'existe plus dans la vue
(supprimée dans le brouillon, par exemple), l'espace Contrats le signalait seulement et
la publication passait. Gael : « il faut bloquer la publication ou proposer de migrer le
contrat dans la partie contrat ».

- **source absente** : **erreur**, une ligne par version ou document, sur le
  `contrat.yaml` (le journal renvoie vers la page du contrat, où se trouvent « Migrer
  dans l'espace Contrats » et « Retirer la version ») ;
- **source présente mais raw disparu** (`contract_version_raw_missing`) : inchangé,
  simple signalement de l'espace Contrats — une recollecte peut le faire revenir.

Raw vit en base (epic « Raw hors du dépôt de travail », ticket fe9b62bd) : la règle ne
regarde que les manifestes des sources, dans la vue (travail humain, dans Git) ; elle lit
les contrats sans raw (`read_contracts(view)`), l'objet absent de la base n'étant
signalé que par l'espace Contrats.

Le type `contrat` du registre ne déclare pas cette règle : un constat garde alors le
niveau que la règle lui donne (`doc_index.rules.level_for`), ici l'erreur.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ossie_studio.contrats.format import read_contracts, source_exists
from ossie_studio.drafts.validation import VALIDATION_RULES, Finding, _digest

RULE = "contract_sources"


class ContractSourceRule:
    name = RULE

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        read = read_contracts(view, raw=None)  # les sources seules : raw n'importe pas ici
        for contract in read.contracts:
            rel = read.paths[contract.key]
            digest = _digest(view / rel)
            for version in contract.versions:
                if version.deposited or source_exists(view, version.source):
                    continue
                out.append(
                    Finding("error", rel, self.name, "contract_version_source_missing",
                            {"contract": contract.key, "version": version.name,
                             "source": version.source},
                            _fingerprint(digest, f"v:{version.name}"))
                )  # fmt: skip
            for document in contract.documents:
                if document.written or source_exists(view, document.source):
                    continue
                out.append(
                    Finding("error", rel, self.name, "contract_document_source_missing",
                            {"contract": contract.key, "document": document.key,
                             "source": document.source},
                            _fingerprint(digest, f"d:{document.key}"))
                )  # fmt: skip
        return out


def _fingerprint(digest: str, what: str) -> str:
    return hashlib.sha256(f"{digest}\n{what}".encode()).hexdigest()


def register() -> None:
    """Ajoute la règle des contrats au journal du brouillon (idempotent)."""
    if not any(isinstance(r, ContractSourceRule) for r in VALIDATION_RULES):
        VALIDATION_RULES.append(ContractSourceRule())


register()
