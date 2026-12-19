"""Donner des droits à une personne depuis la page Utilisateurs (ticket a3d3957d).

Décision de Gael du 9 décembre 2026 : « exiger profiles:write : users:write ne suffit
plus, 403 pour rattacher à une équipe porteuse d'un profil ou attribuer un profil
administrateur » et « un non-administrateur ne peut attribuer qu'un profil dont il a
lui-même toutes les capacités ». Sans ces gardes, quiconque gère les utilisateurs se
rendait administrateur en s'assignant le profil ou en entrant dans une équipe qui le porte.

Décision de Gael du 11 décembre 2026 (ticket 2ea36fe8) : la même règle vaut pour qui a
`profiles:write` sans être administrateur, « il ne distribue jamais plus que ce qu'il a ».
Il ne fait plus entrer quelqu'un dans une équipe, ne donne plus un profil à une équipe ou à
un rattachement d'espace, n'ajoute plus à un profil une capacité qui lui manque, et jamais
le profil Administrateur : sans cela, `profiles:write` était un droit d'administrateur.

Décision de Gael du 11 décembre 2026 (ticket fe7a46f9) : la même règle vaut pour les deux
autres chemins qui donnent des profils, une correspondance de rôle OIDC (`oidc:write`) et
l'équipe ou le profil d'une configuration d'inscription (`settings:write`) ; puis au
« Profil attribué » des inscriptions, donné lui aussi à chaque compte inscrit.

Ce module rend le **code de refus** (ou None) ; la route décide du statut HTTP.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping

import asyncpg

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_SCOPED
from ossie_studio.authz.kind_rights import GENRES, genre_of
from ossie_studio.models import Profile, User
from ossie_studio.profiles.service import db_get_profile, is_admin, load_capabilities

NEEDS_PROFILES_WRITE = "grant_needs_profiles_write"
EXCEEDS_OWN_RIGHTS = "grant_exceeds_own_rights"
# Créer, dupliquer ou modifier un profil (ticket 2ea36fe8) : un code à part, le message dit
# « ajouter à un profil », pas « attribuer ».
PROFILE_EXCEEDS_OWN_RIGHTS = "profile_exceeds_own_rights"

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


def team_grant_footprint(
    capabilities: Iterable[str], kind_rights: Mapping[str, Iterable[str]]
) -> set[str]:
    """Ce qu'un profil donne à qui le porte par une **équipe**, ramené aux capacités du
    catalogue : ses capacités, plus, pour chaque action que son réglage par genre nomme, la
    capacité qui donne cette action quand le profil ne nomme rien (le repli du genre).

    Le réglage par genre peut étendre (« modifier » les Applications à un profil qui n'a
    que `cartographie:read`) : sans ce second terme, un profil de lecture qui étend
    passerait la règle d'inclusion. La lecture est prudente : l'action nommée compte pour
    toute sa capacité de repli. Une capacité retirée du catalogue ne donne plus rien et
    n'est pas comptée."""
    granted = set(capabilities)
    for kind, actions in kind_rights.items():
        genre = GENRES.get(genre_of(kind))
        if genre is None:
            continue
        fallback = genre.fallback_for(kind)
        granted |= {fallback[a] for a in actions if a in fallback}
    return granted & ALL_CAPABILITIES


async def resolve_team_profile_refusal(
    conn: asyncpg.Connection,
    author: User,
    profile: Profile,
    space_id: uuid.UUID | None = None,
) -> str | None:
    """Pourquoi `author` ne peut pas faire porter `profile` par une équipe, ou None : profil
    global de l'équipe (`space_id` None, `set_team_profile`) ou rattachement de l'équipe à
    un espace (`attach_team`). Le droit fort est exigé par la route.

    Ticket 2ea36fe8 : un non-administrateur ne donne jamais le profil Administrateur, et
    chaque capacité donnée doit être l'une des siennes : globales pour le profil d'une
    équipe (il vaut partout), sur l'espace visé pour un rattachement (qui ne donne que les
    capacités déclinables, sur cet espace seulement)."""
    if await is_admin(conn, author):
        return None
    if profile.is_admin:
        return EXCEEDS_OWN_RIGHTS
    granted = team_grant_footprint(profile.capabilities, profile.kind_rights)
    if space_id is not None:
        granted &= SPACE_SCOPED
    held = await load_capabilities(conn, author, space_id)
    return None if granted <= held else EXCEEDS_OWN_RIGHTS


async def missing_for_profile_edit(
    conn: asyncpg.Connection,
    author: User,
    capabilities: Iterable[str],
    kind_rights: Mapping[str, Iterable[str]],
    before: Profile | None = None,
) -> list[str]:
    """Les capacités qu'un non-administrateur ajouterait à un profil sans les avoir
    lui-même (ticket 2ea36fe8), triées ; vide si l'écriture est permise.

    Seul l'**ajout** compte (`before` : le profil avant modification, None à la création) :
    retirer une capacité, ou garder celles qu'un administrateur y avait mises, ne donne
    rien de plus. Le réglage par genre compte par sa capacité de repli
    (`team_grant_footprint`). L'administrateur n'est pas concerné."""
    if await is_admin(conn, author):
        return []
    added = team_grant_footprint(capabilities, kind_rights)
    if before is not None:
        added -= team_grant_footprint(before.capabilities, before.kind_rights)
    return sorted(added - await load_capabilities(conn, author))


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


async def resolve_given_profile_refusal(
    conn: asyncpg.Connection, author: User, profile: Profile
) -> str | None:
    """Pourquoi `author` ne peut pas faire donner `profile` comme profil personnel par une
    correspondance de rôle OIDC, une configuration d'inscription ou le « Profil attribué »
    des inscriptions, ou None (ticket fe7a46f9). Ces routes ont leur propre droit
    (`oidc:write`, `settings:write`) : pas de droit fort ici, seulement la règle
    d'inclusion. Un non-administrateur ne donne jamais le profil Administrateur, et chaque
    capacité donnée doit être l'une des siennes, globales ; le réglage par genre compte par
    sa capacité de repli (`team_grant_footprint`), comme pour les profils et les équipes."""
    if await is_admin(conn, author):
        return None
    if profile.is_admin:
        return EXCEEDS_OWN_RIGHTS
    granted = team_grant_footprint(profile.capabilities, profile.kind_rights)
    return None if granted <= await load_capabilities(conn, author) else EXCEEDS_OWN_RIGHTS


async def resolve_team_inclusion_refusal(
    conn: asyncpg.Connection, author: User, team_id: uuid.UUID
) -> str | None:
    """Pourquoi `author` ne peut pas faire entrer quelqu'un dans l'équipe au regard de la
    seule règle d'inclusion, ou None : le profil de l'équipe et chacun de ses rattachements
    d'espace passent par `resolve_team_profile_refusal`, comme s'il les donnait lui-même à
    l'équipe (tickets 2ea36fe8 et fe7a46f9). L'administrateur n'est pas concerné."""
    if await is_admin(conn, author):
        return None
    grants: list[tuple[uuid.UUID, uuid.UUID | None]] = []
    team_profile = await conn.fetchval("SELECT profile_id FROM teams WHERE id = $1", team_id)
    if team_profile is not None:
        grants.append((team_profile, None))
    rows = await conn.fetch(
        "SELECT space_id, profile_id FROM space_team_profiles WHERE team_id = $1", team_id
    )
    grants += [(r["profile_id"], r["space_id"]) for r in rows]
    for profile_id, space_id in grants:
        profile = await db_get_profile(conn, profile_id)
        if profile is None:
            continue
        refusal = await resolve_team_profile_refusal(conn, author, profile, space_id)
        if refusal is not None:
            return refusal
    return None


async def resolve_team_join_refusal(
    conn: asyncpg.Connection, author: User, team_id: uuid.UUID
) -> str | None:
    """Pourquoi `author` ne peut pas rattacher une personne à l'équipe, ou None.

    Le droit fort d'abord (ticket a3d3957d) ; puis, décision de Gael du 11 décembre 2026
    (ticket 2ea36fe8), la règle d'inclusion pour un non-administrateur
    (`resolve_team_inclusion_refusal`)."""
    if not await db_team_grants_rights(conn, team_id):
        return None
    if _STRONG_RIGHT not in await load_capabilities(conn, author):
        return NEEDS_PROFILES_WRITE
    return await resolve_team_inclusion_refusal(conn, author, team_id)
