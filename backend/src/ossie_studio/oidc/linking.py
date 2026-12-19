from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum

from ossie_studio.oidc.claims import VerifiedClaims


class LinkOutcome(Enum):
    """Résultat du rattachement d'une identité fédérée à un compte."""

    LINKED_EXISTING = "linked_existing"  # (issuer, sub) déjà connu, ou pont email vérifié
    CREATED_NEW = "created_new"  # aucun compte : nouvel arrivant au rôle par défaut
    AMBIGUOUS_EMAIL = "ambiguous_email"  # plusieurs comptes portent l'email → 403, l'admin tranche
    REFUSED_UNVERIFIED = "refused_unverified"  # email absent, ou non vérifié et non accueilli
    # Aucune configuration d'inscription ne couvre ce nouvel arrivant (ticket 572f1c2e).
    REFUSED_ARRIVAL = "refused_arrival"
    # Le pont email désigne un compte administrateur, et le connecteur ne fait pas autorité
    # sur le domaine de l'adresse : jamais de rattachement automatique (voir
    # `oidc.service.resolve_federated_login`).
    REFUSED_ADMIN_BRIDGE = "refused_admin_bridge"


@dataclass(frozen=True)
class LinkDecision:
    outcome: LinkOutcome
    # Compte à réutiliser (épinglage du sub) ; None quand il faut en créer un ou refuser.
    user_id: uuid.UUID | None = None


def decide_link(
    pinned_user_id: uuid.UUID | None,
    matched_user_ids: list[uuid.UUID],
    claims: VerifiedClaims,
    *,
    email_taken: bool = True,
) -> LinkDecision:
    """Décide, sans aucune I/O, comment rattacher une identité fédérée.

    - `pinned_user_id` : compte déjà ancré sur ce couple (issuer, sub), s'il existe.
    - `matched_user_ids` : comptes portant l'email des claims (pont email).
    - `email_taken` : un compte porte-t-il déjà l'adresse (non vérifiée) des claims ?
      Vrai par défaut : sans l'information, on refuse (fail closed).

    CREATED_NEW ne dit que « pas de compte à rattacher » : l'appelant décide encore si
    une configuration d'inscription accueille ce nouvel arrivant.

    L'ordre est volontaire : le couple (issuer, sub) prime toujours sur l'email,
    pour qu'un email modifié chez l'IdP ne crée jamais de doublon.
    """
    if pinned_user_id is not None:
        return LinkDecision(LinkOutcome.LINKED_EXISTING, pinned_user_id)

    if not claims.email:
        return LinkDecision(LinkOutcome.REFUSED_UNVERIFIED)
    # Adresse non vérifiée (ticket 572f1c2e, Gael : « ossie refuse uniquement si on a mis
    # des contraintes ») : jamais de pont vers un compte existant (usurpation), et jamais
    # de second compte sur une adresse déjà prise ; sinon un compte neuf est possible, si
    # une configuration sans domaine l'accueille (décidé par l'appelant).
    if not claims.email_verified:
        if email_taken:
            return LinkDecision(LinkOutcome.REFUSED_UNVERIFIED)
        return LinkDecision(LinkOutcome.CREATED_NEW)

    if len(matched_user_ids) == 1:
        return LinkDecision(LinkOutcome.LINKED_EXISTING, matched_user_ids[0])
    if len(matched_user_ids) > 1:
        return LinkDecision(LinkOutcome.AMBIGUOUS_EMAIL)
    return LinkDecision(LinkOutcome.CREATED_NEW)
