"""Les gestes sur les équipes qui donnent ou retirent des droits, avec leurs garde-fous.

Cause commune n° 6 (ticket aae92938) : la règle vit dans la fonction qui écrit, pas dans la
route. Une équipe donne des droits par son profil global et par ses rattachements d'espace ;
y faire entrer quelqu'un, lui donner un profil, la rattacher à un espace donne ces droits ;
en faire sortir quelqu'un, lui ôter son profil ou la supprimer les retire. Chaque fonction
lève `GrantRefusedError` avant toute écriture (règles de `users/grants.py`).

Les écritures brutes (`db_*` de `teams/service.py`) ne sont appelées que d'ici : le test
`backend/tests/test_grant_write_paths.py` le vérifie.
"""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.models import Profile, User
from ossie_studio.teams.service import (
    db_add_user_team,
    db_delete_team,
    db_remove_user_team,
    db_set_team_profile,
)
from ossie_studio.users.grants import (
    refuse,
    resolve_team_admin_removal_refusal,
    resolve_team_join_refusal,
    resolve_team_profile_refusal,
)


async def add_member(
    conn: asyncpg.Connection, author: User, user_id: uuid.UUID, team_id: uuid.UUID
) -> None:
    """Fait entrer `user_id` dans l'équipe (rattachement manuel) au nom de `author`. Une équipe
    qui donne des droits demande le droit fort et la règle d'inclusion (tickets a3d3957d et
    2ea36fe8)."""
    refuse(await resolve_team_join_refusal(conn, author, team_id))
    await db_add_user_team(conn, user_id, team_id)


async def remove_member(
    conn: asyncpg.Connection, author: User, user_id: uuid.UUID, team_id: uuid.UUID
) -> bool:
    """Fait sortir `user_id` de l'équipe ; True si un rattachement a été retiré. Un
    non-administrateur ne retire pas ainsi le profil Administrateur (ticket B6)."""
    refuse(await resolve_team_admin_removal_refusal(conn, author, team_id, user_id))
    return await db_remove_user_team(conn, user_id, team_id)


async def remove_team(conn: asyncpg.Connection, author: User, team_id: uuid.UUID) -> bool:
    """Supprime l'équipe ; True si elle existait. Même refus que pour en faire sortir chacun
    de ses membres (ticket B6)."""
    refuse(await resolve_team_admin_removal_refusal(conn, author, team_id))
    return await db_delete_team(conn, team_id)


async def change_team_profile(
    conn: asyncpg.Connection, author: User, team_id: uuid.UUID, profile: Profile | None
) -> None:
    """Donne `profile` à l'équipe, ou lui ôte son profil (`None`). Ôter le profil
    Administrateur est refusé à un non-administrateur (ticket B6) ; donner un profil suit la
    règle d'inclusion (ticket 2ea36fe8). Retirer un autre profil ne donne rien."""
    refuse(await resolve_team_admin_removal_refusal(conn, author, team_id))
    if profile is not None:
        refuse(await resolve_team_profile_refusal(conn, author, profile))
    await db_set_team_profile(conn, team_id, profile.id if profile is not None else None)


async def attach_space_team(
    conn: asyncpg.Connection,
    author: User,
    space_id: uuid.UUID,
    team_id: uuid.UUID,
    profile: Profile,
) -> asyncpg.Record | None:
    """Rattache l'équipe à l'espace avec `profile`, ou change ce profil. Rend le rattachement
    d'avant (`id`, `name` de son profil), ou None. Un non-administrateur ne donne, sur cet
    espace, que des capacités qu'il y a lui-même (ticket 2ea36fe8)."""
    refuse(await resolve_team_profile_refusal(conn, author, profile, space_id))
    # Le rattachement d'avant, verrouillé : l'appelant dit « créé » ou « modifié » d'après lui.
    previous: asyncpg.Record | None = await conn.fetchrow(
        "SELECT p.id, p.name FROM space_team_profiles stp "
        "JOIN profiles p ON p.id = stp.profile_id "
        "WHERE stp.space_id = $1 AND stp.team_id = $2 FOR UPDATE OF stp",
        space_id,
        team_id,
    )
    await conn.execute(
        "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3) "
        "ON CONFLICT (space_id, team_id) DO UPDATE SET profile_id = EXCLUDED.profile_id",
        space_id,
        team_id,
        profile.id,
    )
    return previous


async def db_detach_space_team(
    conn: asyncpg.Connection, space_id: uuid.UUID, team_id: uuid.UUID
) -> asyncpg.Record | None:
    """Détache l'équipe de l'espace ; rend les noms de l'espace, de l'équipe et du profil
    retiré, ou None s'il n'y avait pas de rattachement. Sans garde-fou aujourd'hui : le geste
    ne fait que retirer des droits sur cet espace (voir le test des chemins d'écriture)."""
    removed: asyncpg.Record | None = await conn.fetchrow(
        "DELETE FROM space_team_profiles stp USING git_spaces s, teams t, profiles p "
        "WHERE stp.space_id = $1 AND stp.team_id = $2 "
        "AND s.id = stp.space_id AND t.id = stp.team_id AND p.id = stp.profile_id "
        "RETURNING s.name AS space, COALESCE(NULLIF(t.label, ''), t.name) AS team, "
        "p.name AS profile",
        space_id,
        team_id,
    )
    return removed
