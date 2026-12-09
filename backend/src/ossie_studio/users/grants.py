"""Donner des droits à une personne depuis la page Utilisateurs (ticket a3d3957d).

Décision de Gael du 9 décembre 2026 : « exiger profiles:write : users:write ne suffit
plus, 403 pour rattacher à une équipe porteuse d'un profil ou attribuer un profil
administrateur » et « un non-administrateur ne peut attribuer qu'un profil dont il a
lui-même toutes les capacités ». Sans ces gardes, quiconque gère les utilisateurs se
rendait administrateur en s'assignant le profil ou en entrant dans une équipe qui le porte.

Ce module rend le **code de refus** (ou None) ; la route décide du statut HTTP.
"""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.authz.catalog import ALL_CAPABILITIES
from ossie_studio.models import Profile, User
from ossie_studio.profiles.service import is_admin, load_capabilities

NEEDS_PROFILES_WRITE = "grant_needs_profiles_write"
EXCEEDS_OWN_RIGHTS = "grant_exceeds_own_rights"

# Le « droit fort » : celui qui associe un profil à une équipe (`api/teams.py`,
# `set_team_profile`). Donner des droits par un autre chemin exige le même.
_STRONG_RIGHT = "profiles:write"


async def resolve_profile_grant_refusal(
    conn: asyncpg.Connection, author: User, profile: Profile
) -> str | None:
    """Pourquoi `author` ne peut pas attribuer `profile` comme profil personnel, ou None.

    Les deux règles se cumulent, dans cet ordre : le profil Administrateur demande
    d'abord le droit fort ; puis, hors administrateur, chaque capacité du profil doit être
    tenue par l'auteur (capacités **globales** : un profil personnel vaut partout)."""
    held = await load_capabilities(conn, author)
    if profile.is_admin and _STRONG_RIGHT not in held:
        return NEEDS_PROFILES_WRITE
    if await is_admin(conn, author):
        return None
    # Le profil Administrateur vaut toutes les capacités, y compris celles ajoutées au
    # catalogue après coup : un non-administrateur ne les « a » jamais toutes, même si son
    # profil les énumère aujourd'hui.
    if profile.is_admin:
        return EXCEEDS_OWN_RIGHTS
    # Une capacité retirée du catalogue mais restée dans la ligne du profil ne donne plus
    # rien : elle ne doit pas rendre le profil inattribuable.
    granted = set(profile.capabilities) & ALL_CAPABILITIES
    return None if granted <= held else EXCEEDS_OWN_RIGHTS


async def db_team_grants_rights(conn: asyncpg.Connection, team_id: uuid.UUID) -> bool:
    """L'équipe donne-t-elle des droits à qui y entre : un profil global, ou au moins un
    rattachement à un espace (`space_team_profiles`, droits sur cet espace seulement, mais
    des droits quand même — écueil du ticket a3d3957d) ? False pour une équipe inconnue :
    la route rend alors son 404 habituel."""
    found = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM teams WHERE id = $1 AND profile_id IS NOT NULL) "
        "OR EXISTS (SELECT 1 FROM space_team_profiles WHERE team_id = $1)",
        team_id,
    )
    return bool(found)


async def resolve_team_join_refusal(
    conn: asyncpg.Connection, author: User, team_id: uuid.UUID
) -> str | None:
    """Pourquoi `author` ne peut pas rattacher une personne à l'équipe, ou None.

    Seul le droit fort est exigé, pas l'inclusion des capacités : c'est la règle de
    `set_team_profile`, qui donne de la même façon les droits d'une équipe à tous ses
    membres (avis retenu à la mise en œuvre de la décision)."""
    if not await db_team_grants_rights(conn, team_id):
        return None
    if _STRONG_RIGHT in await load_capabilities(conn, author):
        return None
    return NEEDS_PROFILES_WRITE
