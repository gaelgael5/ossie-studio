"""Propriétaire d'une source changé : proposer la mise à jour des contrats exposés depuis
elle (ticket a7e882d1, epic 672f74a7).

Gael, 17/12/2026, à la question « si on change le propriétaire d'une source plus tard, que
deviennent les contrats déjà exposés ? » : **proposer la mise à jour**. Le propriétaire d'un
contrat reste le sien (`contrats/owner.py`) : rien ne suit la source d'office, la personne
coche les contrats à mettre à jour.

Écriture **contrat par contrat** (et non tout ou rien) : chaque contrat passe les contrôles
de `PUT contrats/{clé}/proprietaire`, un refus est rapporté pour ce contrat seul et les
autres sont écrits ; la source, écrite avant, reste enregistrée (critère 4 du ticket).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    read_contracts,
    save_contract,
)
from ossie_studio.contrats.owner import resolve_owner, resolve_owner_unread
from ossie_studio.sources.source_owner import valid_source_owner

# Contrat demandé qui n'a aucune version exposée depuis la source : la mise à jour ne touche
# que ceux que la fenêtre a pu lister, pas un contrat quelconque désigné par sa clé.
NOT_EXPOSED = "contract_not_exposed_from_source"


def exposed_from(contract: Contract, source: str) -> bool:
    """Au moins une **version** marquée depuis raw et venue de `source` : le critère
    d'`exposures()` (`contrats/format.py`), restreint aux versions comme le dit le ticket —
    un document seul ne fait pas d'un contrat celui de la source."""
    return any(not v.deposited and v.source == source for v in contract.versions)


def updated_by_default(contract_owner: str, previous: str) -> bool:
    """Case cochée d'office (critère 2) : le contrat a l'ancien propriétaire de la source,
    ou aucun. Un autre propriétaire a été posé à la main : on ne l'écrase pas sans le
    demander."""
    return not contract_owner or contract_owner == previous


def source_contracts(root: Path, source: str, previous: str) -> list[dict[str, object]]:
    """Les contrats exposés depuis `source`, triés par nom : clé, nom, propriétaire actuel
    (None : aucun) et la case proposée (`checked`) quand l'ancien propriétaire de la source
    était `previous`."""
    found = [c for c in read_contracts(root).contracts if exposed_from(c, source)]
    return [
        {
            "key": c.key,
            "name": c.name,
            "owner": c.owner or None,
            "checked": updated_by_default(c.owner, previous),
        }
        for c in sorted(found, key=lambda c: (c.name.casefold(), c.key))
    ]


def owner_resolver(
    root: Path, source: str, owner: str, *, reads_cartographie: bool
) -> Callable[[Contract], str]:
    """Le contrôle de `PUT contrats/{clé}/proprietaire`, contrat par contrat : avec la
    cartographie, un objet existant d'un type associable (lue une fois pour tous) ; sans
    elle, retirer, garder celui en place (`resolve_owner_unread`) ou poser le propriétaire
    **actuel de la source**, comme l'exposition (`owner_for_new_contract`, Gael, 17/12/2026) :
    il n'est pas un choix de la personne, et il est valide (`valid_source_owner` rend vide
    un propriétaire signalé). Un autre objet reste `forbidden`, existant ou non."""
    if not reads_cartographie:
        of_source = valid_source_owner(root, source)

        def unread(contract: Contract) -> str:
            if of_source and owner.strip() == of_source:
                return of_source
            return resolve_owner_unread(contract.owner, owner)

        return unread
    space = read_cartographie(root)
    return lambda _contract: resolve_owner(space, owner)


def apply_source_owner(
    root: Path, source: str, keys: Iterable[str], resolve: Callable[[Contract], str]
) -> list[dict[str, object]]:
    """Pose le propriétaire rendu par `resolve` sur chaque contrat de `keys` exposé depuis
    `source`. Rend, pour chacun, `updated` (écrit, ou déjà à jour) ou `error` (code) et
    `detail` : un refus n'empêche pas les suivants."""
    exposed = {c.key: c for c in read_contracts(root).contracts if exposed_from(c, source)}
    results: list[dict[str, object]] = []
    for key in dict.fromkeys(k.strip() for k in keys):
        contract = exposed.get(key)
        if contract is None:
            results.append({"key": key, "error": NOT_EXPOSED, "detail": key})
            continue
        try:
            owner = resolve(contract)
        except ContractError as exc:
            results.append({"key": key, "error": exc.code, "detail": exc.detail})
            continue
        if owner != contract.owner:
            problems = save_contract(root, replace(contract, owner=owner), create=False)
            if problems:
                first = problems[0]
                results.append({"key": key, "error": first.code, "detail": first.detail})
                continue
        results.append({"key": key, "owner": owner or None, "updated": True})
    return results
