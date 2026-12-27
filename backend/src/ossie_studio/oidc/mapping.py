from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg
import structlog

from ossie_studio.models import OidcRoleMapping, Profile, User
from ossie_studio.profiles.service import db_get_profile, is_admin
from ossie_studio.users.grants import refuse, resolve_given_profile_refusal
from ossie_studio.users.service import db_lock_admin_holders, db_other_active_admin_exists

log = structlog.get_logger(__name__)


class MappingDuplicateError(Exception):
    """Correspondance en doublon exact (connecteur, valeur, profil)."""


async def db_set_roles_claim(
    conn: asyncpg.Connection, connector_id: uuid.UUID, roles_claim: str
) -> None:
    await conn.execute(
        "UPDATE oidc_connectors SET roles_claim = $2 WHERE id = $1", connector_id, roles_claim
    )


async def db_list_mappings(
    conn: asyncpg.Connection, connector_id: uuid.UUID
) -> list[OidcRoleMapping]:
    rows = await conn.fetch(
        "SELECT * FROM oidc_role_mappings WHERE connector_id = $1 ORDER BY position", connector_id
    )
    return [OidcRoleMapping.from_row(row) for row in rows]


async def db_create_mapping(
    conn: asyncpg.Connection, connector_id: uuid.UUID, role_value: str, profile_id: uuid.UUID
) -> OidcRoleMapping:
    position = await conn.fetchval(
        "SELECT coalesce(max(position) + 1, 0) FROM oidc_role_mappings WHERE connector_id = $1",
        connector_id,
    )
    try:
        row = await conn.fetchrow(
            "INSERT INTO oidc_role_mappings (connector_id, position, role_value, profile_id) "
            "VALUES ($1, $2, $3, $4) RETURNING *",
            connector_id,
            position,
            role_value,
            profile_id,
        )
    except asyncpg.UniqueViolationError as exc:
        raise MappingDuplicateError from exc
    return OidcRoleMapping.from_row(row)


async def db_delete_mapping(
    conn: asyncpg.Connection, connector_id: uuid.UUID, mapping_id: uuid.UUID
) -> bool:
    """Supprime une correspondance **de ce connecteur** ; False si elle n'en est pas (ticket
    F1 : l'identifiant d'un autre connecteur ne supprime rien)."""
    result: str = await conn.execute(
        "DELETE FROM oidc_role_mappings WHERE id = $1 AND connector_id = $2",
        mapping_id,
        connector_id,
    )
    return result != "DELETE 0"


async def db_reorder_mappings(
    conn: asyncpg.Connection, connector_id: uuid.UUID, ordered_ids: list[uuid.UUID]
) -> None:
    for position, mapping_id in enumerate(ordered_ids):
        await conn.execute(
            "UPDATE oidc_role_mappings SET position = $3 WHERE id = $1 AND connector_id = $2",
            mapping_id,
            connector_id,
            position,
        )


# --- Gestes d'une personne, avec leurs garde-fous (cause n° 6, ticket aae92938) ----------
# Une correspondance donne son profil à chaque connexion. Décision de Gael du 11/12/2026
# (ticket fe7a46f9) : un non-administrateur qui a `oidc:write` gère les correspondances dans
# la limite de ses droits. Les routes et tout autre appelant passent par ces fonctions ; les
# écritures brutes ci-dessus ne sont appelées que d'ici (`test_grant_write_paths.py`).


async def create_mapping(
    conn: asyncpg.Connection,
    author: User,
    connector_id: uuid.UUID,
    role_value: str,
    profile: Profile,
) -> OidcRoleMapping:
    """Ajoute une correspondance en fin de liste. Un non-administrateur ne fait pas donner un
    profil qu'il n'aurait pas pu attribuer, ni le profil Administrateur (ticket fe7a46f9).
    Lève `GrantRefusedError` ou `MappingDuplicateError`, sans rien écrire."""
    refuse(await resolve_given_profile_refusal(conn, author, profile))
    return await db_create_mapping(conn, connector_id, role_value, profile.id)


async def _refuse_if_connector_gives_beyond(
    conn: asyncpg.Connection, author: User, connector_id: uuid.UUID
) -> None:
    """Ticket F1 : retirer ou déplacer une correspondance change le profil que reçoivent les
    comptes dont les rôles en désignent plusieurs. Règle retenue, la plus simple qui tienne :
    si l'une des correspondances du connecteur donne un profil que l'auteur n'aurait pas pu
    donner lui-même, il ne retire ni ne réordonne les correspondances de ce connecteur. Il
    garde la main sur un connecteur dont tous les profils sont dans ses droits."""
    if await is_admin(conn, author):
        return
    rows = await conn.fetch(
        "SELECT DISTINCT profile_id FROM oidc_role_mappings WHERE connector_id = $1",
        connector_id,
    )
    for row in rows:
        profile = await db_get_profile(conn, row["profile_id"])
        if profile is not None:
            refuse(await resolve_given_profile_refusal(conn, author, profile))


async def remove_mapping(
    conn: asyncpg.Connection, author: User, connector_id: uuid.UUID, mapping_id: uuid.UUID
) -> bool:
    """Supprime une correspondance du connecteur ; False si elle n'en est pas (rien n'est
    supprimé, rien n'est refusé). Lève `GrantRefusedError` avant d'écrire (ticket F1)."""
    found = await conn.fetchval(
        "SELECT 1 FROM oidc_role_mappings WHERE id = $1 AND connector_id = $2",
        mapping_id,
        connector_id,
    )
    if found is None:
        return False
    await _refuse_if_connector_gives_beyond(conn, author, connector_id)
    return await db_delete_mapping(conn, connector_id, mapping_id)


async def order_mappings(
    conn: asyncpg.Connection, author: User, connector_id: uuid.UUID, ordered: list[uuid.UUID]
) -> None:
    """Range les correspondances du connecteur dans l'ordre donné (la première qui convient
    l'emporte). Lève `GrantRefusedError` avant d'écrire (ticket F1)."""
    await _refuse_if_connector_gives_beyond(conn, author, connector_id)
    await db_reorder_mappings(conn, connector_id, ordered)


async def db_count_mappings_for_profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> int:
    value = await conn.fetchval(
        "SELECT count(*) FROM oidc_role_mappings WHERE profile_id = $1", profile_id
    )
    return int(value or 0)


async def resolve_mapped_profile(
    conn: asyncpg.Connection, connector_id: uuid.UUID, roles: list[str]
) -> uuid.UUID | None:
    """La première correspondance (dans l'ordre) dont la valeur figure dans les
    rôles (comparaison exacte) l'emporte."""
    if not roles:
        return None
    rows = await conn.fetch(
        "SELECT role_value, profile_id FROM oidc_role_mappings "
        "WHERE connector_id = $1 ORDER BY position",
        connector_id,
    )
    role_set = set(roles)
    for row in rows:
        if row["role_value"] in role_set:
            value: uuid.UUID = row["profile_id"]
            return value
    return None


async def db_connector_maps_roles(conn: asyncpg.Connection, connector_id: uuid.UUID) -> bool:
    """Le connecteur a-t-il une correspondance de rôles en état de servir : un claim de
    rôles réglé ET au moins une correspondance ?"""
    found = await conn.fetchval(
        # `btrim` : même lecture que `roles_from_claims` (`path.strip()`), pour qu'un claim
        # fait d'espaces compte comme non réglé ici aussi.
        "SELECT btrim(c.roles_claim) <> '' AND EXISTS "
        "(SELECT 1 FROM oidc_role_mappings m WHERE m.connector_id = c.id) "
        "FROM oidc_connectors c WHERE c.id = $1",
        connector_id,
    )
    return bool(found)


@dataclass(frozen=True)
class _Target:
    """Profil imposé par les rôles du jeton. `profile_id` None : aucun profil personnel ;
    `by_role` : choisi par une correspondance (sinon : retour au profil par défaut)."""

    profile_id: uuid.UUID | None
    by_role: bool


async def _db_resolve_target(
    conn: asyncpg.Connection, connector_id: uuid.UUID, roles: list[str]
) -> _Target | None:
    """Le profil que les rôles du jeton imposent ; None quand ils n'imposent rien.

    Décision de Gael, ticket 577667cd : sans rôle correspondant, retour au profil par
    défaut « à chaque connexion » — le fournisseur reprend ce qu'il a donné par un rôle.
    Claim absent ou de forme inattendue compte comme « aucun rôle » : garder le profil
    reviendrait à laisser un jeton illisible conserver l'Administrateur. Exception : un
    connecteur sans correspondance (aucune ligne, ou aucun claim de rôles réglé) n'impose
    rien, sinon tous les comptes d'un connecteur non configuré seraient rétrogradés."""
    mapped = await resolve_mapped_profile(conn, connector_id, roles)
    if mapped is not None:
        return _Target(mapped, by_role=True)
    if not await db_connector_maps_roles(conn, connector_id):
        return None
    # Repli volontaire : sans profil marqué « par défaut » (état anormal), le compte n'a plus
    # de profil personnel (NULL), comme un compte créé à la première connexion dans ce même
    # état (`oidc/service.py`, `_db_provision_user`) ; garder l'ancien profil serait le défaut
    # que corrige le ticket.
    default: uuid.UUID | None = await conn.fetchval(
        "SELECT id FROM profiles WHERE is_default LIMIT 1"
    )
    return _Target(default, by_role=False)


async def apply_role_mapping(
    conn: asyncpg.Connection, connector_id: uuid.UUID, roles: list[str], user_id: uuid.UUID
) -> None:
    """Choisit le profil selon les correspondances, sauf si fixé à la main, sans
    jamais retirer l'Administrateur au dernier administrateur actif. Sans rôle
    correspondant, le profil par défaut (voir `_db_resolve_target`).

    Lecture, contrôle et écriture dans une même transaction, sous le verrou des changements de
    profil : deux connexions simultanées ne retirent pas les deux derniers administrateurs."""
    async with conn.transaction():
        await db_lock_admin_holders(conn)
        await _apply_role_mapping(conn, connector_id, roles, user_id)


async def _apply_role_mapping(
    conn: asyncpg.Connection, connector_id: uuid.UUID, roles: list[str], user_id: uuid.UUID
) -> None:
    row = await conn.fetchrow(
        "SELECT u.profile_pinned, u.profile_id, p.is_admin "
        "FROM users u LEFT JOIN profiles p ON p.id = u.profile_id WHERE u.id = $1",
        user_id,
    )
    if row is None or row["profile_pinned"]:
        return
    resolved = await _db_resolve_target(conn, connector_id, roles)
    if resolved is None or resolved.profile_id == row["profile_id"]:
        return
    target = resolved.profile_id
    target_is_admin = target is not None and bool(
        await conn.fetchval("SELECT is_admin FROM profiles WHERE id = $1", target)
    )
    if (
        row["is_admin"]
        and not target_is_admin
        and not await db_other_active_admin_exists(conn, user_id)
    ):
        log.warning("oidc_mapping_admin_lockout_skipped", user_id=str(user_id))
        return
    await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, target)
    log.info(
        "oidc_mapping_applied",
        user_id=str(user_id),
        old_profile=str(row["profile_id"]) if row["profile_id"] else None,
        new_profile=str(target) if target else None,
        # Distingue, dans le journal, le retour au défaut d'un rôle qui a choisi le profil.
        role_matched=resolved.by_role,
    )
