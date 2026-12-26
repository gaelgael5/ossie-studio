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

Ticket B6 (1a84cad1) : la règle d'inclusion compare aussi les **droits par type**. Une
capacité tenue seulement par une équipe dont le profil restreint un type ne donne pas ce
type : en donner la capacité nue (profil personnel) ou un réglage plus large l'étendrait.
Et un non-administrateur ne retire pas le profil Administrateur à qui le porte.

Ticket A5 (6ee24588) : retirer la marque « fixé à la main » d'un compte rend la main aux
rôles OIDC, donc change son profil à la connexion suivante. Même refus que pour le changer :
pas sur un administrateur, et pas si les rôles peuvent donner plus que ce que l'auteur a.
Décision de Gael du 25 décembre 2026 : la règle vaut pour tout compte, le sien compris, même
si une correspondance vers Administrateur réserve alors ce geste aux administrateurs.

Ce module rend le **code de refus** (ou None) ; la route décide du statut HTTP.

Cause commune n° 6 (ticket aae92938) : ces règles sont appliquées par les fonctions du
service qui écrivent, pas par les routes. Chacune lève `GrantRefusedError` avant toute
écriture. La liste de ces fonctions, et des écritures qui n'en ont pas besoin, est tenue par
`backend/tests/test_grant_write_paths.py` : une nouvelle écriture d'un profil, d'une équipe,
d'une correspondance OIDC ou d'un réglage d'inscription y est vue à sa création.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping

import asyncpg

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_SCOPED
from ossie_studio.authz.kind_rights import GENRES, KindRights, ProfileGrant, genre_of
from ossie_studio.models import Profile, User
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import db_get_profile, is_admin, load_capabilities

NEEDS_PROFILES_WRITE = "grant_needs_profiles_write"
EXCEEDS_OWN_RIGHTS = "grant_exceeds_own_rights"
# Créer, dupliquer ou modifier un profil (ticket 2ea36fe8) : un code à part, le message dit
# « ajouter à un profil », pas « attribuer ».
PROFILE_EXCEEDS_OWN_RIGHTS = "profile_exceeds_own_rights"

# Retirer le profil Administrateur (ticket B6) : réservé à un administrateur.
ADMIN_REMOVAL_NEEDS_ADMIN = "admin_removal_needs_admin"


class GrantRefusedError(Exception):
    """Refus nommé d'un geste qui donne ou retire des droits : `code` est le code d'erreur de
    l'API (un des codes ci-dessus), `details` ses arguments. Levé par le service avant toute
    écriture ; l'appelant décide du statut HTTP (403 pour les routes)."""

    def __init__(self, code: str, **details: object) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


def refuse(refusal: str | None) -> None:
    """Lève `GrantRefusedError` pour un code de refus rendu par une fonction `resolve_*`."""
    if refusal is not None:
        raise GrantRefusedError(refusal)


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
    if not granted <= held:
        return EXCEEDS_OWN_RIGHTS
    # Comme profil personnel, seules ses capacités comptent (son réglage par type ne vaut
    # que porté par une équipe) : chaque type qu'elles ouvrent doit être ouvert à l'auteur.
    given = ProfileGrant(frozenset(granted), {})
    return EXCEEDS_OWN_RIGHTS if await kind_rights_beyond_author(conn, author, given) else None


def kind_rights_beyond(author: KindRights, given: ProfileGrant) -> set[tuple[str, str]]:
    """Les couples (clé de genre, action) que `given` permet et que l'auteur ne se voit pas
    permettre (ticket B6), dans le même contexte (global, ou un espace).

    Une clé que personne ne nomme suit les capacités des deux côtés : la comparaison des
    capacités en décide déjà. Restent les clés nommées, par un profil de l'auteur (qui peut
    restreindre une capacité qu'il tient) ou par `given` (qui peut étendre) : pour chacune,
    toute action permise par `given` doit l'être à l'auteur, par l'union de ses profils."""
    keys = {k for g in author.grants if not g.is_admin for k in g.kind_rights}
    keys |= set(given.kind_rights)
    beyond: set[tuple[str, str]] = set()
    for kind in keys:
        genre = GENRES.get(genre_of(kind))
        if genre is None:
            continue
        beyond |= {
            (kind, a) for a in genre.actions if given.allows(kind, a) and not author.allows(kind, a)
        }
    return beyond


async def kind_rights_beyond_author(
    conn: asyncpg.Connection,
    author: User,
    given: ProfileGrant,
    space_id: uuid.UUID | None = None,
) -> list[str]:
    """`kind_rights_beyond` lu en base pour `author`, rendu en lignes `clé=action` triées
    (vide si rien ne dépasse). L'administrateur n'est jamais dépassé."""
    if await is_admin(conn, author):
        return []
    beyond = kind_rights_beyond(await load_kind_rights(conn, author, space_id), given)
    return [f"{kind}={action}" for kind, action in sorted(beyond)]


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
    caps = set(profile.capabilities) & ALL_CAPABILITIES
    if space_id is not None:
        granted &= SPACE_SCOPED
        caps &= SPACE_SCOPED
    held = await load_capabilities(conn, author, space_id)
    if not granted <= held:
        return EXCEEDS_OWN_RIGHTS
    given = ProfileGrant(frozenset(caps), {k: tuple(a) for k, a in profile.kind_rights.items()})
    beyond = await kind_rights_beyond_author(conn, author, given, space_id)
    return EXCEEDS_OWN_RIGHTS if beyond else None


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


async def kind_rights_added_beyond_author(
    conn: asyncpg.Connection,
    author: User,
    capabilities: Iterable[str],
    kind_rights: Mapping[str, Iterable[str]],
    before: Profile | None = None,
) -> list[str]:
    """Les droits par type (`clé=action`) qu'un non-administrateur ajouterait à un profil
    sans les avoir lui-même (ticket B6), triés ; vide si l'écriture est permise. Comme
    `missing_for_profile_edit`, seul l'ajout compte : ce que `before` permettait déjà au-delà
    de l'auteur (réglé par un administrateur) n'empêche pas d'enregistrer."""
    if await is_admin(conn, author):
        return []
    mine = await load_kind_rights(conn, author)

    def beyond(caps: Iterable[str], kinds: Mapping[str, Iterable[str]]) -> set[tuple[str, str]]:
        grant = ProfileGrant(
            frozenset(set(caps) & ALL_CAPABILITIES), {k: tuple(a) for k, a in kinds.items()}
        )
        return kind_rights_beyond(mine, grant)

    added = beyond(capabilities, kind_rights)
    if before is not None:
        added -= beyond(before.capabilities, before.kind_rights)
    return [f"{kind}={action}" for kind, action in sorted(added)]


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
    if not granted <= await load_capabilities(conn, author):
        return EXCEEDS_OWN_RIGHTS
    # Donné comme profil personnel : ses capacités seules ouvrent des types (ticket B6).
    given = ProfileGrant(frozenset(set(profile.capabilities) & ALL_CAPABILITIES), {})
    return EXCEEDS_OWN_RIGHTS if await kind_rights_beyond_author(conn, author, given) else None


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


async def resolve_personal_admin_removal_refusal(
    conn: asyncpg.Connection, author: User, user_id: uuid.UUID, profile: Profile
) -> str | None:
    """Pourquoi `author` ne peut pas remplacer par `profile` le profil personnel de
    `user_id`, ou None (ticket B6) : un non-administrateur ne retire pas le profil
    Administrateur à qui le porte. Sans cette garde, `users:write` retirait ce profil à
    tous les administrateurs sauf le dernier (l'anti-verrouillage ne garde que lui)."""
    if profile.is_admin or await is_admin(conn, author):
        return None
    return ADMIN_REMOVAL_NEEDS_ADMIN if await _db_holds_admin_profile(conn, user_id) else None


async def _db_holds_admin_profile(conn: asyncpg.Connection, user_id: uuid.UUID) -> bool:
    """Le profil **personnel** du compte est-il Administrateur ?"""
    holds = await conn.fetchval(
        "SELECT p.is_admin FROM users u JOIN profiles p ON p.id = u.profile_id WHERE u.id = $1",
        user_id,
    )
    return bool(holds)


async def _db_profiles_given_by_roles(conn: asyncpg.Connection) -> list[uuid.UUID]:
    """Les profils qu'une connexion OIDC peut donner à un compte non fixé : ceux des
    correspondances de rôles, et le profil par défaut (rôle perdu ou absent). Seuls comptent
    les connecteurs dont le claim de rôles est réglé et qui ont une correspondance, comme à la
    connexion (`oidc/mapping.py`, `db_connector_maps_roles`) ; aucun : liste vide. Tous les
    connecteurs, pas seulement ceux déjà liés au compte : une première connexion par un autre
    le lie aussi."""
    rows = await conn.fetch(
        "WITH given AS (SELECT DISTINCT m.profile_id FROM oidc_role_mappings m "
        "JOIN oidc_connectors c ON c.id = m.connector_id WHERE btrim(c.roles_claim) <> '') "
        "SELECT profile_id FROM given "
        "UNION SELECT id FROM profiles WHERE is_default AND EXISTS (SELECT 1 FROM given)"
    )
    return [r["profile_id"] for r in rows]


async def resolve_pin_removal_refusal(
    conn: asyncpg.Connection, author: User, user_id: uuid.UUID
) -> str | None:
    """Pourquoi `author` ne peut pas retirer la marque « fixé à la main » de `user_id`, ou
    None (ticket 6ee24588). La marque retirée, le profil suit les rôles OIDC à la connexion
    suivante. Un non-administrateur ne la retire donc ni à qui porte le profil Administrateur
    (il le lui ferait perdre), ni quand un profil que ces rôles peuvent donner dépasse ses
    propres droits (il le ferait donner, à lui-même ou à un autre)."""
    if await is_admin(conn, author):
        return None
    if await _db_holds_admin_profile(conn, user_id):
        return ADMIN_REMOVAL_NEEDS_ADMIN
    for profile_id in await _db_profiles_given_by_roles(conn):
        profile = await db_get_profile(conn, profile_id)
        if profile is None:
            continue
        refusal = await resolve_given_profile_refusal(conn, author, profile)
        if refusal is not None:
            return refusal
    return None


async def resolve_team_admin_removal_refusal(
    conn: asyncpg.Connection,
    author: User,
    team_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> str | None:
    """Pourquoi `author` ne peut pas défaire une équipe qui porte le profil Administrateur
    (en retirer `user_id`, ou, sans `user_id`, la supprimer ou lui ôter ce profil), ou None
    (ticket B6). Seule une équipe qui a au moins un membre concerné retire quelque chose ;
    l'administrateur n'est pas concerné."""
    if await is_admin(conn, author):
        return None
    hit = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM teams t JOIN profiles p ON p.id = t.profile_id "
        "JOIN user_teams ut ON ut.team_id = t.id "
        "WHERE t.id = $1 AND p.is_admin AND ($2::uuid IS NULL OR ut.user_id = $2))",
        team_id,
        user_id,
    )
    return ADMIN_REMOVAL_NEEDS_ADMIN if hit else None
