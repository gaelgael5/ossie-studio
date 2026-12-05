"""Page de bienvenue à la première entrée (epic 0b93ce3a, ticket def81316) : une seule fois
par compte, l'état « vue » rangé en base (`users.welcome_seen_at`, migration 0079).

Ce que la page montre : les espaces auxquels le compte a **réellement** accès à ce moment,
toutes origines confondues (équipe du domaine, groupes OIDC, rattachement manuel, profil de
base) — ce qu'il pourra ouvrir, pas seulement ce que donne la règle — avec le profil sur
chacun ; et le domaine de son adresse **s'il figure dans une configuration d'inscription**
(sinon la phrase n'en cite pas).
Rien d'un autre compte, ni les règles des autres domaines.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.signup.arrival import db_domain_has_config, email_domain
from ossie_studio.spaces.service import list_visible_spaces


async def db_welcome_pending(conn: asyncpg.Connection, user: User) -> bool:
    """Vrai tant que la page n'a pas été vue. Le compte d'amorçage (le premier
    administrateur) ne la voit jamais : il installe l'application, il n'y arrive pas, et le
    « demandez l'accès à un administrateur » d'une installation vide le tromperait."""
    row = await conn.fetchrow(
        "SELECT welcome_seen_at IS NULL AS pending, is_bootstrap FROM users WHERE id = $1",
        user.id,
    )
    return row is not None and bool(row["pending"]) and not row["is_bootstrap"]


async def db_mark_welcome_seen(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    """Note la page vue (idempotent : la première date est gardée)."""
    await conn.execute(
        "UPDATE users SET welcome_seen_at = now() WHERE id = $1 AND welcome_seen_at IS NULL",
        user_id,
    )


async def db_space_profiles(
    conn: asyncpg.Connection, user_id: uuid.UUID
) -> dict[uuid.UUID, list[str]]:
    """Par espace, les profils que les équipes du compte y portent (toutes origines)."""
    rows = await conn.fetch(
        "SELECT DISTINCT stp.space_id, p.name FROM space_team_profiles stp "
        "JOIN user_teams ut ON ut.team_id = stp.team_id "
        "JOIN profiles p ON p.id = stp.profile_id WHERE ut.user_id = $1 ORDER BY p.name",
        user_id,
    )
    out: dict[uuid.UUID, list[str]] = {}
    for row in rows:
        out.setdefault(row["space_id"], []).append(row["name"])
    return out


async def resolve_welcome(conn: asyncpg.Connection, user: User) -> dict[str, Any]:
    """L'état de la page pour le compte de la session."""
    pending = await db_welcome_pending(conn, user)
    if not pending:
        return {"show": False, "domain": None, "spaces": []}
    domain = email_domain(user.email)
    # Le domaine n'est cité que s'il figure dans une configuration d'inscription (ticket
    # 572f1c2e) : une configuration sans domaine ne « donne » rien au titre du domaine.
    has_rule = await db_domain_has_config(conn, user.email)
    by_team = await db_space_profiles(conn, user.id)
    # Un espace vu par le profil de base (`spaces:read` global) sans équipe : son profil
    # est celui du compte.
    base = ""
    if "spaces:read" in await load_capabilities(conn, user) and user.profile_id is not None:
        base = await conn.fetchval("SELECT name FROM profiles WHERE id = $1", user.profile_id) or ""
    spaces = [
        {"space_id": str(s.id), "space": s.name, "profile": ", ".join(by_team.get(s.id) or [base])}
        for s in sorted(await list_visible_spaces(conn, user), key=lambda s: s.name.casefold())
    ]
    return {"show": True, "domain": domain if has_rule else None, "spaces": spaces}
