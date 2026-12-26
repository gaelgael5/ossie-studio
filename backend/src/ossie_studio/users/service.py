from __future__ import annotations

import unicodedata
import uuid

import asyncpg
import structlog

from ossie_studio.api_keys.service import db_revoke_keys_issued_by
from ossie_studio.auth.sessions import db_revoke_user_access
from ossie_studio.models import Profile, User
from ossie_studio.users.grants import (
    GrantRefusedError,
    refuse,
    resolve_personal_admin_removal_refusal,
    resolve_pin_removal_refusal,
    resolve_profile_grant_refusal,
)

log = structlog.get_logger(__name__)


# La culture de l'utilisateur (ticket 27392178, Gael : « On ne choisit plus une langue mais
# une culture ») : la langue de l'interface s'en déduit, nombres et dates suivent ses
# formats. Elle est rangée dans la colonne `language` du compte (pas de migration, phase de
# test) ; une ancienne langue enregistrée (`fr`, `en`) se relit comme sa culture.
SUPPORTED_CULTURES = ("fr-FR", "fr-BE", "fr-CH", "fr-CA", "en-GB", "en-US")
LEGACY_CULTURES = {"fr": "fr-FR", "en": "en-GB"}


def culture_of(stored: str | None) -> str:
    """La culture d'une préférence enregistrée ; « » si elle est inconnue."""
    if stored in SUPPORTED_CULTURES:
        return stored
    return LEGACY_CULTURES.get(stored or "", "")


class UserNotFoundError(Exception):
    pass


async def db_set_language(conn: asyncpg.Connection, user_id: uuid.UUID, language: str) -> None:
    await conn.execute("UPDATE users SET language = $2 WHERE id = $1", user_id, language)


class AdminLockoutError(Exception):
    """Dernier administrateur actif : on ne lui retire pas le profil Administrateur, et on ne
    désactive ni ne supprime son compte."""


class PinRemovalRefusedError(GrantRefusedError):
    """Refus nommé de retirer la marque « fixé à la main » : `code` est le code d'erreur de
    l'API (`users/grants.py`). L'appelant décide du statut HTTP."""


def fold(text: str) -> str:
    """Minuscules, accents repliés : base d'une recherche insensible à la casse
    et aux accents, sans extension Postgres."""
    normalized = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in normalized if not unicodedata.combining(c))


def search_key(display_name: str, email: str) -> str:
    return fold(f"{display_name} {email}".strip())


def _like_term(query: str) -> str:
    # Échappe les jokers LIKE ; recherche « contient ».
    escaped = fold(query.strip()).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def db_touch_login(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    await conn.execute("UPDATE users SET last_login_at = now() WHERE id = $1", user_id)


async def db_search_users(
    conn: asyncpg.Connection,
    query: str,
    profile_id: uuid.UUID | None,
    limit: int,
    offset: int,
    team_id: uuid.UUID | None = None,
) -> tuple[list[asyncpg.Record], int]:
    has_query = query.strip() != ""
    term = _like_term(query)
    # Filtre « équipe » : la personne est **membre** de l'équipe (appartenance
    # multiple dans user_teams), au lieu de l'ancienne équipe unique.
    rows = await conn.fetch(
        "SELECT u.id, u.email, u.display_name, (u.password_hash IS NULL) AS is_oidc, "
        "u.last_login_at, u.profile_id, u.profile_pinned, u.disabled_at, "
        "p.name AS profile_name, p.is_admin AS profile_is_admin "
        "FROM users u LEFT JOIN profiles p ON p.id = u.profile_id "
        "WHERE (NOT $1 OR u.search_key LIKE $2 ESCAPE '\\') "
        "AND ($3::uuid IS NULL OR u.profile_id = $3) "
        "AND ($6::uuid IS NULL OR EXISTS ("
        "  SELECT 1 FROM user_teams ut WHERE ut.user_id = u.id AND ut.team_id = $6)) "
        "ORDER BY u.email LIMIT $4 OFFSET $5",
        has_query,
        term,
        profile_id,
        limit,
        offset,
        team_id,
    )
    total = await conn.fetchval(
        "SELECT count(*) FROM users u "
        "WHERE (NOT $1 OR u.search_key LIKE $2 ESCAPE '\\') "
        "AND ($3::uuid IS NULL OR u.profile_id = $3) "
        "AND ($4::uuid IS NULL OR EXISTS ("
        "  SELECT 1 FROM user_teams ut WHERE ut.user_id = u.id AND ut.team_id = $4)) ",
        has_query,
        term,
        profile_id,
        team_id,
    )
    return list(rows), int(total or 0)


async def db_lock_admin_holders(conn: asyncpg.Connection) -> None:
    """Met l'un après l'autre les gestes qui peuvent retirer un administrateur : changer un
    profil (ticket d42bfe5b), désactiver ou supprimer un compte (ticket c812e5e9).

    À appeler **dans une transaction, avant toute lecture et toute écriture** du geste : le
    verrou tient jusqu'à la fin de la transaction, et le suivant lit l'état que le premier a
    validé. Sans lui, deux administrateurs qui s'écartent au même moment se comptent l'un
    l'autre, et l'instance n'en a plus aucun. Pris après une écriture, il laisserait deux
    gestes croisés se bloquer mutuellement. Même forme que le verrou du dernier administrateur
    d'un espace (`spaces/user_rights.py`)."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('admin_holders', 0))")


async def db_other_active_admin_exists(conn: asyncpg.Connection, user_id: uuid.UUID) -> bool:
    """Reste-t-il un administrateur **actif** sans `user_id` ? Un compte désactivé ne se
    connecte pas : il ne pourrait rien réparer, il ne compte pas. Seul le profil personnel
    est lu, pas celui des équipes. À appeler sous `db_lock_admin_holders`."""
    found = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM users u JOIN profiles p ON p.id = u.profile_id "
        "WHERE p.is_admin AND u.disabled_at IS NULL AND u.id <> $1)",
        user_id,
    )
    return bool(found)


async def db_ensure_active_admin_remains(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    """Refuse (`AdminLockoutError`) d'écarter `user_id` si c'est le dernier administrateur
    actif. À appeler **en premier dans la transaction** qui désactive ou supprime le compte
    (voir `db_lock_admin_holders`). Un compte ordinaire, ou déjà désactivé, ne retire rien."""
    await db_lock_admin_holders(conn)
    active_admin = await conn.fetchval(
        "SELECT p.is_admin AND u.disabled_at IS NULL FROM users u "
        "JOIN profiles p ON p.id = u.profile_id WHERE u.id = $1",
        user_id,
    )
    if active_admin and not await db_other_active_admin_exists(conn, user_id):
        raise AdminLockoutError


async def db_disable_account(conn: asyncpg.Connection, author: User, user_id: uuid.UUID) -> None:
    """Désactive un compte et coupe tout ce qui agit en son nom (ticket M2) : sessions,
    connexions OAuth, jetons des compagnons, et les clés d'API qu'il a émises (décision de
    Gael, tickets M1 et M2 : elles ne reviennent pas à la réactivation). Tout ou rien ; lève
    `AdminLockoutError` pour le dernier administrateur actif."""
    async with conn.transaction():
        await db_ensure_active_admin_remains(conn, user_id)
        await conn.execute(
            "UPDATE users SET disabled_at = coalesce(disabled_at, now()), "
            "disabled_by = coalesce(disabled_by, $2) WHERE id = $1",
            user_id,
            author.id,
        )
        await db_revoke_user_access(conn, user_id)
        await db_revoke_keys_issued_by(conn, user_id, author.id)


async def db_enable_account(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    """Réactive un compte ; rien de ce que la désactivation a coupé ne revient."""
    await conn.execute(
        "UPDATE users SET disabled_at = NULL, disabled_by = NULL WHERE id = $1", user_id
    )


async def db_assign_profile(
    conn: asyncpg.Connection, user_id: uuid.UUID, profile_id: uuid.UUID
) -> tuple[uuid.UUID | None, bool]:
    """Assigne un profil ; renvoie l'ancien profil et s'il était administrateur,
    après avoir vérifié l'anti-verrouillage."""
    async with conn.transaction():
        await db_lock_admin_holders(conn)
        current = await conn.fetchrow(
            "SELECT u.profile_id, p.is_admin FROM users u "
            "LEFT JOIN profiles p ON p.id = u.profile_id WHERE u.id = $1",
            user_id,
        )
        if current is None:
            raise UserNotFoundError
        old_profile_id = current["profile_id"]
        was_admin = bool(current["is_admin"])
        target = await conn.fetchrow("SELECT is_admin FROM profiles WHERE id = $1", profile_id)
        if target is None:
            raise UserNotFoundError  # profil cible absent → traité comme 404 côté API
        # Retirer l'administrateur au dernier administrateur actif : refusé.
        if (
            was_admin
            and not target["is_admin"]
            and not await db_other_active_admin_exists(conn, user_id)
        ):
            raise AdminLockoutError
        # Une assignation manuelle fixe le profil : les correspondances OIDC ne
        # le remplacent plus tant que la marque reste.
        await conn.execute(
            "UPDATE users SET profile_id = $2, profile_pinned = true WHERE id = $1",
            user_id,
            profile_id,
        )
    return old_profile_id, was_admin


async def assign_user_profile(
    conn: asyncpg.Connection, author: User, user_id: uuid.UUID, profile: Profile
) -> tuple[uuid.UUID | None, bool]:
    """Attribue `profile` comme profil personnel de `user_id` au nom de `author` : le seul
    chemin d'écriture d'un profil choisi par une personne (cause n° 6, ticket aae92938).

    Refuse (`GrantRefusedError`, rien n'est écrit) ce que la règle d'inclusion interdit à
    l'auteur (ticket a3d3957d) et le retrait du profil Administrateur par un
    non-administrateur (ticket B6) ; puis `db_assign_profile` garde le dernier administrateur
    actif (`AdminLockoutError`)."""
    refuse(
        await resolve_profile_grant_refusal(conn, author, profile)
        or await resolve_personal_admin_removal_refusal(conn, author, user_id, profile)
    )
    return await db_assign_profile(conn, user_id, profile.id)


async def db_remove_pin(conn: asyncpg.Connection, author: User, user_id: uuid.UUID) -> bool:
    """Retire la marque « fixé à la main » ; False pour un compte inconnu.

    Sans la marque, la connexion OIDC suivante remplace le profil : c'est un changement de
    profil en différé, refusé comme lui (`PinRemovalRefusedError`, rien n'est écrit). La
    règle est ici, pas dans la route : aucun appelant ne l'évite (ticket 6ee24588). La ligne
    du compte est verrouillée : son profil ne change pas entre le contrôle et l'écriture."""
    async with conn.transaction():
        pinned = await conn.fetchval(
            "SELECT profile_pinned FROM users WHERE id = $1 FOR UPDATE", user_id
        )
        if pinned is None:
            return False
        # Un compte sans marque : rien ne change, rien à refuser.
        if pinned:
            refusal = await resolve_pin_removal_refusal(conn, author, user_id)
            if refusal is not None:
                raise PinRemovalRefusedError(refusal)
        await conn.execute("UPDATE users SET profile_pinned = false WHERE id = $1", user_id)
    return True


async def db_count_pinned_users(conn: asyncpg.Connection) -> int:
    value = await conn.fetchval("SELECT count(*) FROM users WHERE profile_pinned")
    return int(value or 0)
