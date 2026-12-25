"""Inscriptions : ne pas faire naître de comptes plus puissants que soi (tickets fe7a46f9,
H2 68fd9409 et 6f6c2eb4).

Décision de Gael du 11/12/2026 : un non-administrateur « ne distribue jamais plus que ce
qu'il a ». La page Inscriptions ne demande que `settings:write` ; or ses réglages décident
de l'équipe et du profil que reçoit chaque compte à sa naissance. La règle : après
l'enregistrement, une adresse qui reçoit autre chose qu'avant (un accès là où elle était
refusée, une autre équipe, un autre profil) reçoit quelque chose que l'auteur a le droit de
donner. L'administrateur n'est pas concerné.

La règle est appliquée par les fonctions du service qui écrivent (`signup.settings.db_save`,
`signup.configs.db_replace_configs`), pas par les routes : aucun appelant ne l'évite. Elles
lèvent `OwnRightsError`, et rien n'est écrit. Ce module porte ce que les deux partagent.
"""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.models import User
from ossie_studio.profiles.service import db_get_profile
from ossie_studio.users.grants import (
    resolve_given_profile_refusal,
    resolve_team_inclusion_refusal,
)


class OwnRightsError(Exception):
    """Refus nommé d'un réglage d'inscription : `code` est le code d'erreur de l'API
    (`grant_exceeds_own_rights`). L'appelant décide du statut HTTP."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def resolve_given_refusal(
    conn: asyncpg.Connection,
    author: User,
    *,
    team_id: uuid.UUID | None = None,
    profile_id: uuid.UUID | None = None,
) -> str | None:
    """Pourquoi `author` ne peut pas faire donner cette équipe ou ce profil personnel à un
    compte qui naît, ou None : les deux règles d'inclusion déjà en place (`users/grants.py`),
    l'équipe comme s'il y faisait entrer quelqu'un, le profil comme s'il l'attribuait. Un
    profil inconnu ne donne rien : son refus nommé est celui de la validation du réglage."""
    if team_id is not None:
        refusal = await resolve_team_inclusion_refusal(conn, author, team_id)
        if refusal is not None:
            return refusal
    if profile_id is not None:
        profile = await db_get_profile(conn, profile_id)
        if profile is not None:
            return await resolve_given_profile_refusal(conn, author, profile)
    return None
