from __future__ import annotations

import asyncio
import uuid

import asyncpg
import structlog

from ossie_studio.models import ROLE_ADMIN, User
from ossie_studio.security import (
    hash_password,
    verify_password,
    waste_time_like_a_verification,
)
from ossie_studio.users.emails import db_find_users_by_email, stored_email
from ossie_studio.users.service import db_touch_login, search_key

log = structlog.get_logger(__name__)

_UNIQUE_VIOLATION = "23505"


class BootstrapConflictError(Exception):
    """Un administrateur issu de l'écran de bootstrap existe déjà."""


async def db_count_users(conn: asyncpg.Connection) -> int:
    value = await conn.fetchval("SELECT count(*) FROM users")
    return int(value)


async def db_get_user_by_email(conn: asyncpg.Connection, email: str) -> User | None:
    """Le compte que désigne `email`, quelle que soit la casse saisie (ticket 75931cee)."""
    rows = await db_find_users_by_email(conn, email)
    if len(rows) > 1:
        # Comptes en double à la casse près, et la saisie n'est exactement aucun d'eux :
        # aucun n'est choisi. La connexion échoue comme pour une adresse inconnue (même
        # réponse, même durée), et le journal dit pourquoi.
        log.warning("login_email_ambiguous", accounts=len(rows))
        return None
    return User.from_row(rows[0]) if rows else None


async def db_get_user_by_id(conn: asyncpg.Connection, user_id: uuid.UUID) -> User | None:
    row = await conn.fetchrow("SELECT * FROM users WHERE id = $1", user_id)
    return User.from_row(row) if row is not None else None


async def db_create_bootstrap_admin(
    conn: asyncpg.Connection, email: str, password_hash: str
) -> User:
    """Insère l'administrateur de bootstrap ; la base tranche l'unicité.

    Deux créations concurrentes passent toutes les deux une lecture préalable :
    c'est l'index unique partiel sur `is_bootstrap` qui refuse la seconde.
    """
    try:
        row = await conn.fetchrow(
            "INSERT INTO users (email, password_hash, role, is_bootstrap, profile_id, "
            "search_key, last_login_at, profile_pinned) "
            "VALUES ($1, $2, $3, true, (SELECT id FROM profiles WHERE is_admin), $4, now(), true) "
            "RETURNING *",
            stored_email(email),
            password_hash,
            ROLE_ADMIN,
            search_key("", email),
        )
    except asyncpg.UniqueViolationError as exc:
        raise BootstrapConflictError from exc
    return User.from_row(row)


async def resolve_bootstrap_admin(conn: asyncpg.Connection, email: str, password: str) -> User:
    """Crée le premier administrateur et rend le compte prêt à l'emploi."""
    password_hash = await asyncio.to_thread(hash_password, password)
    user = await db_create_bootstrap_admin(conn, email, password_hash)
    log.info("bootstrap_admin_created", user_id=str(user.id))
    return user


async def resolve_login(pool: asyncpg.Pool, email: str, password: str) -> User | None:
    """Authentifie en local ; None si email inconnu ou mot de passe faux.

    Prend le pool, pas une connexion : le calcul argon2, lent, se fait connexion rendue
    (ticket c47365dc). Tenir une connexion pendant ce calcul laissait un flot anonyme de
    tentatives occuper tout le pool, et l'application entière répondait 503."""
    async with pool.acquire() as conn:
        user = await db_get_user_by_email(conn, email)
    if user is None:
        await asyncio.to_thread(waste_time_like_a_verification)
        return None
    if not await asyncio.to_thread(verify_password, user.password_hash, password):
        return None
    # Compte désactivé (ticket M2) : refusé après la vérification, pour que la durée ne
    # dise rien, et avec la même réponse qu'un mot de passe faux.
    if user.disabled_at is not None:
        log.warning("login_refused_account_disabled", user_id=str(user.id))
        return None
    async with pool.acquire() as conn:
        await db_touch_login(conn, user.id)
    return user
