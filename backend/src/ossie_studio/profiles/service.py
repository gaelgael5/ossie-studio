from __future__ import annotations

import json
import uuid

import asyncpg
import structlog

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_PERSONAL_RIGHTS, SPACE_SCOPED
from ossie_studio.models import Profile, User

log = structlog.get_logger(__name__)


class ProfileNameTakenError(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


class ProfileSlugTakenError(Exception):
    def __init__(self, slug: str) -> None:
        super().__init__(slug)
        self.slug = slug


async def db_free_profile_slug(conn: asyncpg.Connection, base: str) -> str:
    """Slug libre dérivé de `base` (suffixe -2, -3… au besoin) : pour une copie."""
    slug, counter = base, 2
    while await conn.fetchval("SELECT 1 FROM profiles WHERE slug = $1", slug):
        slug, counter = f"{base}-{counter}", counter + 1
    return slug


class ProfileNotFoundError(Exception):
    pass


async def load_capabilities(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID | None = None
) -> set[str]:
    """Capacités effectives d'un utilisateur, relues à chaque requête (jamais
    figées en session). **Union** du profil personnel et des profils portés par
    **toutes** ses équipes : une équipe ajoute des droits, jamais n'en retire.
    Administrateur si **au moins un** de ces profils est administrateur (il a alors
    toutes les capacités, y compris celles ajoutées après coup).

    Avec `space_id`, s'y ajoutent les capacités **déclinables par espace** des
    profils de ses équipes rattachées à cet espace (`space_team_profiles`). Ce
    terme ne donne jamais une capacité globale : un profil administrateur
    rattaché vaut toutes les capacités déclinables, sur cet espace seulement.

    Avec `space_id` encore, les droits tenus par personne sur cet espace
    (`SPACE_PERSONAL_RIGHTS` : l'administrer, le supprimer)."""
    caps, admin = await _global_capabilities(conn, user)
    if space_id is not None:
        caps |= await _space_capabilities(conn, user.id, space_id)
        # Décision de Gael, ticket 19a24032 : l'administrateur global a ces droits sur tout
        # espace, sans ligne ; les autres seulement par attribution ou création de
        # l'espace. Hors espace, personne ne les tient : ils ne valent que sur un espace.
        caps |= (
            set(SPACE_PERSONAL_RIGHTS)
            if admin
            else await _personal_space_rights(conn, user.id, space_id)
        )
    return caps


async def _personal_space_rights(
    conn: asyncpg.Connection, user_id: uuid.UUID, space_id: uuid.UUID
) -> set[str]:
    rows = await conn.fetch(
        "SELECT right_key FROM space_user_rights WHERE user_id = $1 AND space_id = $2",
        user_id,
        space_id,
    )
    return {row["right_key"] for row in rows}


async def _global_capabilities(conn: asyncpg.Connection, user: User) -> tuple[set[str], bool]:
    """Capacités du profil personnel et des équipes, et si l'un d'eux est administrateur."""
    rows = await conn.fetch(
        # Profil personnel (ignoré si NULL) + profils des équipes de la personne.
        "SELECT p.is_admin, p.capabilities FROM profiles p WHERE p.id = $1 "
        "UNION ALL "
        "SELECT p.is_admin, p.capabilities FROM user_teams ut "
        "JOIN teams t ON t.id = ut.team_id "
        "JOIN profiles p ON p.id = t.profile_id "
        "WHERE ut.user_id = $2",
        user.profile_id,
        user.id,
    )
    if not rows:
        return set(), False
    if any(row["is_admin"] for row in rows):
        return set(ALL_CAPABILITIES), True
    caps: set[str] = set()
    for row in rows:
        caps.update(row["capabilities"] or [])
    # Ticket 19a24032 : un profil écrit en base hors de l'écran (qui refuse ces ids) ne
    # donne pas pour autant l'administration ni la suppression d'un espace.
    return caps - SPACE_PERSONAL_RIGHTS, False


async def is_admin(conn: asyncpg.Connection, user: User) -> bool:
    """La personne porte-t-elle un profil administrateur (personnel ou d'équipe) ? Pour
    ce qui n'est ouvert qu'aux administrateurs, sans capacité à régler : le journal des
    échanges avec le compagnon (Gael, 08/12/2026 : « admin seulement »)."""
    found = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM profiles p WHERE p.id = $1 AND p.is_admin) "
        "OR EXISTS (SELECT 1 FROM user_teams ut JOIN teams t ON t.id = ut.team_id "
        "JOIN profiles p ON p.id = t.profile_id WHERE ut.user_id = $2 AND p.is_admin)",
        user.profile_id,
        user.id,
    )
    return bool(found)


def _scoped(rows: list[asyncpg.Record]) -> set[str]:
    caps: set[str] = set()
    for row in rows:
        caps |= set(SPACE_SCOPED) if row["is_admin"] else set(row["capabilities"] or [])
    return caps & SPACE_SCOPED


async def _space_capabilities(
    conn: asyncpg.Connection, user_id: uuid.UUID, space_id: uuid.UUID
) -> set[str]:
    rows = await conn.fetch(
        "SELECT p.is_admin, p.capabilities FROM space_team_profiles stp "
        "JOIN user_teams ut ON ut.team_id = stp.team_id "
        "JOIN profiles p ON p.id = stp.profile_id "
        "WHERE ut.user_id = $1 AND stp.space_id = $2",
        user_id,
        space_id,
    )
    return _scoped(rows)


async def load_capabilities_by_space(
    conn: asyncpg.Connection, user_id: uuid.UUID
) -> dict[uuid.UUID, set[str]]:
    """Capacités déclinables gagnées par rattachement d'équipe, espace par espace
    (sans le profil de base)."""
    rows = await conn.fetch(
        "SELECT stp.space_id, p.is_admin, p.capabilities FROM space_team_profiles stp "
        "JOIN user_teams ut ON ut.team_id = stp.team_id "
        "JOIN profiles p ON p.id = stp.profile_id "
        "WHERE ut.user_id = $1",
        user_id,
    )
    by_space: dict[uuid.UUID, list[asyncpg.Record]] = {}
    for row in rows:
        by_space.setdefault(row["space_id"], []).append(row)
    return {space: _scoped(space_rows) for space, space_rows in by_space.items()}


async def load_capabilities_of_active_users(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> dict[uuid.UUID, set[str]]:
    """Les capacités de chaque compte actif dans le contexte d'un espace, en deux lectures :
    les mêmes règles que `load_capabilities(conn, user, space_id)` (union du profil
    personnel et des équipes, administrateur = tout, capacités déclinables des équipes
    rattachées à l'espace), sans les droits tenus par personne sur l'espace (l'administrer,
    le supprimer), qu'aucun appelant ne cherche. Pour choisir des personnes selon leurs
    droits (destinataires d'une remarque) sans une lecture par compte."""
    rows = await conn.fetch(
        "SELECT u.id AS user_id, p.is_admin, p.capabilities FROM users u "
        "JOIN profiles p ON p.id = u.profile_id WHERE u.disabled_at IS NULL "
        "UNION ALL "
        "SELECT u.id, p.is_admin, p.capabilities FROM users u "
        "JOIN user_teams ut ON ut.user_id = u.id JOIN teams t ON t.id = ut.team_id "
        "JOIN profiles p ON p.id = t.profile_id WHERE u.disabled_at IS NULL"
    )
    caps: dict[uuid.UUID, set[str]] = {}
    admins: set[uuid.UUID] = set()
    for row in rows:
        held = caps.setdefault(row["user_id"], set())
        if row["is_admin"]:
            admins.add(row["user_id"])
        held.update(row["capabilities"] or [])
    for user_id, held in caps.items():
        # Comme `_global_capabilities` : l'administrateur a tout, les droits par personne
        # sur un espace ne viennent jamais d'un profil.
        caps[user_id] = set(ALL_CAPABILITIES) if user_id in admins else held - SPACE_PERSONAL_RIGHTS
    scoped = await conn.fetch(
        "SELECT ut.user_id, p.is_admin, p.capabilities FROM space_team_profiles stp "
        "JOIN user_teams ut ON ut.team_id = stp.team_id "
        "JOIN users u ON u.id = ut.user_id AND u.disabled_at IS NULL "
        "JOIN profiles p ON p.id = stp.profile_id WHERE stp.space_id = $1",
        space_id,
    )
    by_user: dict[uuid.UUID, list[asyncpg.Record]] = {}
    for row in scoped:
        by_user.setdefault(row["user_id"], []).append(row)
    for user_id, user_rows in by_user.items():
        caps.setdefault(user_id, set()).update(_scoped(user_rows))
    return caps


async def db_list_profiles(conn: asyncpg.Connection) -> list[Profile]:
    rows = await conn.fetch("SELECT * FROM profiles ORDER BY is_admin DESC, name")
    return [Profile.from_row(row) for row in rows]


async def db_get_profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> Profile | None:
    row = await conn.fetchrow("SELECT * FROM profiles WHERE id = $1", profile_id)
    return Profile.from_row(row) if row is not None else None


async def db_create_profile(
    conn: asyncpg.Connection,
    name: str,
    description: str,
    capabilities: list[str],
    slug: str | None = None,
    kind_rights: dict[str, list[str]] | None = None,
) -> Profile:
    try:
        row = await conn.fetchrow(
            "INSERT INTO profiles (name, description, capabilities, slug, kind_rights) "
            "VALUES ($1, $2, $3, coalesce($4, gen_random_uuid()::text), $5::jsonb) RETURNING *",
            name,
            description,
            capabilities,
            slug,
            json.dumps(kind_rights or {}),
        )
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name == "uq_profile_slug":
            raise ProfileSlugTakenError(slug or "") from exc
        raise ProfileNameTakenError(name) from exc
    return Profile.from_row(row)


async def db_update_profile(
    conn: asyncpg.Connection,
    profile_id: uuid.UUID,
    name: str,
    description: str,
    capabilities: list[str],
    kind_rights: dict[str, list[str]] | None = None,
) -> Profile:
    try:
        row = await conn.fetchrow(
            "UPDATE profiles SET name = $2, description = $3, capabilities = $4, "
            "kind_rights = $5::jsonb, updated_at = now() WHERE id = $1 RETURNING *",
            profile_id,
            name,
            description,
            capabilities,
            json.dumps(kind_rights or {}),
        )
    except asyncpg.UniqueViolationError as exc:
        raise ProfileNameTakenError(name) from exc
    if row is None:
        raise ProfileNotFoundError
    return Profile.from_row(row)


async def db_delete_profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> bool:
    result: str = await conn.execute("DELETE FROM profiles WHERE id = $1", profile_id)
    return result != "DELETE 0"


async def db_count_users_with_profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> int:
    value = await conn.fetchval("SELECT count(*) FROM users WHERE profile_id = $1", profile_id)
    return int(value or 0)


async def db_get_default_profile_id(conn: asyncpg.Connection) -> uuid.UUID | None:
    value: uuid.UUID | None = await conn.fetchval(
        "SELECT id FROM profiles WHERE is_default LIMIT 1"
    )
    return value


async def db_set_default_profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> Profile:
    """Marque un profil par défaut ; un seul à la fois (la marque passe)."""
    async with conn.transaction():
        await conn.execute("UPDATE profiles SET is_default = false WHERE is_default")
        row = await conn.fetchrow(
            "UPDATE profiles SET is_default = true, updated_at = now() WHERE id = $1 RETURNING *",
            profile_id,
        )
    if row is None:
        raise ProfileNotFoundError
    return Profile.from_row(row)
