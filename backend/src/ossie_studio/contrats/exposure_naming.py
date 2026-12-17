"""Nom et clé proposés à l'exposition d'un contrat collecté, et le contrat existant qu'ils
désignent (ticket docflow 1ffc4aab, epic 88e9bd66).

Gael, 17/12/2026 : « vu que je dois modifier tous les noms, il est fort probable que quand
j'ajoute un nouveau contrat il ne matche pas automatiquement avec un existant ». Avec une
règle de nommage sur la source (`sources/contract_naming.py`), le nom et la clé viennent
de la règle, et le contrat existant se reconnaît **par la clé calculée** : un nom retouché
à la main ne casse plus la reconnaissance, la clé d'un contrat étant figée.

L'écran (route `exposer/proposition`) et le MCP (`expose_contract`) passent par ici pour
proposer la même chose. Sans règle, l'écran garde sa proposition et sa reconnaissance par
le nom (`exposeProposal`, `sameName` de `frontend/src/contrats/Exposure.tsx`) ; le MCP
reprend les mêmes, portées en Python (`current_proposal`, `same_name`).

Changer la règle d'une source ne renomme aucun contrat : seuls la proposition et la
reconnaissance de l'exposition suivante changent.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import asyncpg

from ossie_studio.contrats.format import Contract, ContractError, read_contract
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.sources.contract_catalog import db_contract_catalog
from ossie_studio.sources.contract_naming import Proposal, propose


@dataclass(frozen=True)
class ExposureNaming:
    """La proposition pour un contrat collecté, et son format (celui de l'index de raw)."""

    proposal: Proposal
    format: str


async def db_exposure_naming(
    conn: asyncpg.Connection,
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_ref: str,
    username: str,
    token: str | None,
    source: str,
    path: str,
) -> ExposureNaming | None:
    """Nom et clé proposés pour exposer le contrat `path` de la source (le chemin sous
    lequel l'espace Contrats l'expose) : le calcul de l'aperçu de l'onglet « Nommage des
    contrats », sur la règle effective de la source. None : contrat absent du catalogue
    de la vue. Lève WorkdirError (à traduire)."""
    found = await db_contract_catalog(
        conn, workdir, space, branch_ref, username, token, only=source
    )
    item = next((c for c in found if c.exposure_path == path), None)
    if item is None:
        return None
    return ExposureNaming(propose(item.naming_rule, item.naming_input()), item.contract.format)


def recognized_by_key(root: Path, fmt: str, proposal: Proposal) -> Contract | None:
    """Le contrat du même format qui porte la clé calculée par la règle (critère 2 du
    ticket), ou None. Sans règle, rien : la reconnaissance reste celle par le nom (le
    repli de la proposition n'est pas une clé qu'une personne aurait choisie). Un
    manifeste illisible ne reconnaît rien plutôt que de bloquer la proposition."""
    if not proposal.by_rule:
        return None
    try:
        contract = read_contract(root, proposal.key)
    except ContractError:
        return None
    return contract if contract is not None and contract.format == fmt else None


def same_name(name: str) -> str:
    """`sameName` de l'écran : casse et tirets ignorés (un contrat nommé `CTR-STOCKS`
    reste reconnu sous `CTR STOCKS`)."""
    return name.casefold().replace("-", " ").strip()
