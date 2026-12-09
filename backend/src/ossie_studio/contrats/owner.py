"""Propriétaire d'un contrat : un objet de la cartographie (epic 7eb448d6, ticket
1ec36a9e). Gael, 04/12/2026 : « dans le contrat je voudrais pouvoir l'associer à un objet
de la carto comme propriétaire ».

Décisions : **un objet de tout type**, **un seul**, facultatif ; rangé dans `contrat.yaml`
(clé `proprietaire`) sous la référence de la cartographie « type/CLÉ » (clés uniques par
type, décision du 27/11/2026). Contrôlé **à l'écriture** seulement : un objet supprimé ou
renommé ensuite est signalé par la page, jamais effacé du contrat (règle de l'espace
Contrats : signalé, pas supprimé).
"""

from __future__ import annotations

from ossie_studio.cartographie.model import is_valid_key, split_ref
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.contrats.format import ContractError
from ossie_studio.slugs import is_valid_slug


def resolve_owner(space: Cartographie, value: str | None) -> str:
    """Le propriétaire à ranger : « type/CLÉ » d'un objet existant, ou vide (retiré).
    Lève ContractError `contract_owner_invalid` (forme) ou `contract_owner_unknown`
    (aucun objet), la valeur citée."""
    ref = (value or "").strip()
    if not ref:
        return ""
    type_slug, key = split_ref(ref)
    # La forme complète est exigée : une clé seule peut exister dans plusieurs types.
    if type_slug is None or not is_valid_slug(type_slug) or not is_valid_key(key):
        raise ContractError("contract_owner_invalid", ref)
    if ref not in space.objects:
        raise ContractError("contract_owner_unknown", ref)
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
