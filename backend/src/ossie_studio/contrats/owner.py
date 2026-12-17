"""Propriétaire d'un contrat : un objet de la cartographie (epic 7eb448d6, ticket
1ec36a9e). Gael, 04/12/2026 : « dans le contrat je voudrais pouvoir l'associer à un objet
de la carto comme propriétaire ».

Décisions : **un objet de tout type**, **un seul**, facultatif ; rangé dans `contrat.yaml`
(clé `proprietaire`) sous la référence de la cartographie « type/CLÉ » (clés uniques par
type, décision du 27/11/2026). Contrôlé **à l'écriture** seulement : un objet supprimé ou
renommé ensuite est signalé par la page, jamais effacé du contrat (règle de l'espace
Contrats : signalé, pas supprimé).

Depuis le ticket de0043eb (epic 672f74a7), le propriétaire n'est plus de tout type : seulement
un objet d'un type coché « associable aux sources » (`x-source-owner`, composant ou service
applicatif). Gael, 17/12/2026 : « il faut aussi que le owner du contrat soit cohérent avec ce
paramétrage ». Même règle qu'à l'existence : contrôlé au choix, jamais à la lecture ; un
propriétaire déjà en place d'un type décoché ensuite est signalé par la page, pas effacé.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from ossie_studio.cartographie.model import is_source_owner, is_valid_key, split_ref
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.contrats.format import ContractError
from ossie_studio.slugs import is_valid_slug


def resolve_owner(space: Cartographie, value: str | None) -> str:
    """Le propriétaire à ranger : « type/CLÉ » d'un objet existant, ou vide (retiré).
    Lève ContractError `contract_owner_invalid` (forme), `contract_owner_unknown` (aucun
    objet) ou `contract_owner_type_not_allowed` (type non associable aux sources), la valeur
    citée."""
    ref = (value or "").strip()
    if not ref:
        return ""
    type_slug, key = split_ref(ref)
    # La forme complète est exigée : une clé seule peut exister dans plusieurs types.
    if type_slug is None or not is_valid_slug(type_slug) or not is_valid_key(key):
        raise ContractError("contract_owner_invalid", ref)
    if ref not in space.objects:
        raise ContractError("contract_owner_unknown", ref)
    _, obj = space.objects[ref]
    if not is_source_owner(space.types.get(obj.type)):
        raise ContractError("contract_owner_type_not_allowed", ref)
    return ref


def resolve_owner_unread(current: str, value: str | None) -> str:
    """Le propriétaire à ranger pour qui ne lit pas la cartographie (ticket 518727da) :
    retiré, ou celui déjà en place renvoyé tel quel. Tout autre choix lève ContractError
    `forbidden`, **avant** forme et existence : `contract_owner_unknown` dirait sinon
    quels objets existent, ce que la lecture de la cartographie protège. Celui en place
    n'est pas revérifié : ce n'est pas un choix, et son existence n'est pas à révéler."""
    ref = (value or "").strip()
    if ref and ref != current:
        raise ContractError("forbidden")
    return ref


# Écritures génériques de l'agent (`write_documents`, `patch_document`) : le magasin du type
# `contrat` n'a pas la personne sous la main, la primitive pose ici ce qu'elle lit (ticket
# 518727da étendu au MCP, Gael, 17/12/2026). Hors portée : **pas de lecture**, pour qu'un
# nouvel appelant qui oublie de la poser ne révèle pas quels objets existent ; il ne perd
# que le choix d'un nouveau propriétaire, retirer ou garder restent permis.
_READS_CARTOGRAPHIE: ContextVar[bool] = ContextVar("contrats_owner_reads", default=False)


@contextmanager
def owner_reads_scope(reads_cartographie: bool) -> Iterator[None]:
    """Pose, pour l'écriture synchrone qui suit (un fil lancé depuis cette portée en hérite),
    si la personne derrière l'agent lit la cartographie de l'espace."""
    token = _READS_CARTOGRAPHIE.set(reads_cartographie)
    try:
        yield
    finally:
        _READS_CARTOGRAPHIE.reset(token)


def reads_cartographie_in_scope() -> bool:
    return _READS_CARTOGRAPHIE.get()
