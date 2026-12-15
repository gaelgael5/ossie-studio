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
  simple signalement de l'espace Contrats — une recollecte peut le faire revenir ;
- **contrat reconstruit depuis le code disparu** (ticket a3007ecb) : **erreur**
  `contract_version_raw_missing`, qui nomme le contrat, la version et le fichier attendu ;
- **vue d'une version absente des Réglages** (ticket 9cfc2116) : **erreur**
  `contract_version_view_unknown`, qui nomme le contrat, la version et la vue.

Raw vit en base (epic « Raw hors du dépôt de travail », ticket fe9b62bd) : la règle ne
regarde que les manifestes des sources, dans la vue (travail humain, dans Git) ; elle lit
les contrats sans raw (`read_contracts(view)`), l'objet absent de la base n'étant
signalé que par l'espace Contrats.

**Source en attente de publication** (ticket 15183a72, décision de Gael du 11/12/2026) :
une source absente de la vue mais créée dans le brouillon d'une autre personne sur la même
branche (`sources.pending`, posée dans la portée par la passe : `RawContracts.pending`)
n'est pas « absente » : pas d'erreur, un avertissement `source_pending_publication` qui la
nomme. La publication attend la sienne (condition `source_pending_publication` de la page
Publier). Brouillon de l'autre supprimé sans publier : l'erreur revient.

Le type `contrat` du registre ne déclare pas cette règle : un constat garde alors le
niveau que la règle lui donne (`doc_index.rules.level_for`), ici l'erreur.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ossie_studio.contrats.format import read_contracts, source_exists
from ossie_studio.contrats.raw import RawContracts, scoped_raw
from ossie_studio.contrats.views import find_view, read_views
from ossie_studio.drafts.validation import VALIDATION_RULES, Finding, Level, _digest
from ossie_studio.sources.code_contracts import is_code_contract
from ossie_studio.sources.pending import SOURCE_PENDING

RULE = "contract_sources"


class ContractSourceRule:
    name = RULE

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        raw = scoped_raw()
        pending = raw.pending if raw is not None else frozenset()
        read = read_contracts(view, raw=None)  # les sources seules : raw n'importe pas ici
        views = read_views(view)
        for contract in read.contracts:
            rel = read.paths[contract.key]
            digest = _digest(view / rel)
            for version in contract.versions:
                # Vue retirée des Réglages, ou d'un autre format (ticket 9cfc2116) : erreur
                # bloquante, comme les autres références rompues ; le message nomme le
                # contrat et la version.
                if version.view and find_view(views, contract.format, version.view) is None:
                    out.append(
                        Finding("error", rel, self.name, "contract_version_view_unknown",
                                {"contract": contract.key, "version": version.name,
                                 "view": version.view},
                                _fingerprint(digest, f"w:{version.ref}"))
                    )  # fmt: skip
                # Seule une version qui déclare une source peut l'avoir perdue : une
                # version écrite dans Ossie (contrat de fichiers) n'en a jamais eu, et
                # Gael (15/12/2026) voyait son contrat construit à la main bloqué par
                # « la source « » n'existe plus ».
                if not version.source:
                    continue
                if source_exists(view, version.source):
                    gone = _code_contract_gone(raw, contract.format, version.source, version.path)
                    if gone:
                        out.append(
                            Finding("error", rel, self.name, "contract_version_raw_missing",
                                    {"contract": contract.key, "version": version.name,
                                     "source": version.source, "path": version.path},
                                    _fingerprint(digest, f"c:{version.ref}"))
                        )  # fmt: skip
                    continue
                level, code = _missing(version.source, pending, "contract_version_source_missing")
                out.append(
                    Finding(level, rel, self.name, code,
                            {"contract": contract.key, "version": version.name,
                             "source": version.source},
                            _fingerprint(digest, f"v:{version.ref}"))
                )  # fmt: skip
            for document in contract.documents:
                if not document.source or source_exists(view, document.source):
                    continue
                level, code = _missing(document.source, pending, "contract_document_source_missing")
                out.append(
                    Finding(level, rel, self.name, code,
                            {"contract": contract.key, "document": document.key,
                             "source": document.source},
                            _fingerprint(digest, f"d:{document.key}"))
                )  # fmt: skip
        return out


def _code_contract_gone(raw: RawContracts | None, fmt: str, source: str, path: str) -> bool:
    """Une version qui expose un contrat reconstruit depuis le code dont le fichier n'est
    plus dans raw (sa classe a quitté le code). Gael, 15/12/2026 : « elle suit, et bloque
    si disparu » — une copie disparue, elle, reste un simple signalement (une recollecte
    peut la ramener) : ce blocage ne vaut que pour les contrats reconstruits. Raw hors de
    portée : inconnu, jamais « disparu »."""
    if raw is None or not is_code_contract(path):
        return False
    return raw.copy(fmt, source, path) is None


def _missing(source: str, pending: frozenset[str], code: str) -> tuple[Level, str]:
    """Une source absente de la vue : en attente de publication (avertissement qui la
    nomme), ou disparue (erreur `code`)."""
    if source in pending:
        return "warning", SOURCE_PENDING
    return "error", code


def _fingerprint(digest: str, what: str) -> str:
    return hashlib.sha256(f"{digest}\n{what}".encode()).hexdigest()


def register() -> None:
    """Ajoute la règle des contrats au journal du brouillon (idempotent)."""
    if not any(isinstance(r, ContractSourceRule) for r in VALIDATION_RULES):
        VALIDATION_RULES.append(ContractSourceRule())


register()
