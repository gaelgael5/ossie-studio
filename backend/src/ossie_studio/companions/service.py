"""Données des compagnons : acceptations, liaisons des personnes, jetons MCP.

Le compagnon n'a pas d'autre accès à Ossie-studio que la surface MCP. Pour une
session, Ossie-studio lui émet un jeton MCP opaque à son nom propre (préfixe
`osc_`) ; le résolveur ci-dessous le change en appelant « compagnon pour cette
personne », avec le profil agent **relu dans la liaison à chaque appel** — ainsi
changer le profil accordé, retirer l'acceptation ou une capacité vaut dès l'appel
suivant, sans attendre la fin de la session.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import asyncpg

from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.mcp_surface.caller import McpCaller, TokenRefusedError
from ossie_studio.oauth.service import RETENTION, digest, same_resource

MCP_TOKEN_PREFIX = "osc_"  # noqa: S105 — préfixe, pas un secret
# Couvre une session entière : le jeton est passé une fois au compagnon (en-tête
# du serveur MCP déclaré à l'ouverture), il ne peut pas le rafraîchir. La session
# se ferme bien avant, sur inactivité, et révoque alors son jeton.
MCP_TOKEN_TTL = timedelta(hours=12)


def _now() -> datetime:
    return datetime.now(UTC)


# --- Acceptation en back-office --------------------------------------------------------


async def db_is_accepted(conn: asyncpg.Connection, companion_id: str) -> bool:
    found = await conn.fetchval(
        "SELECT 1 FROM companion_acceptances WHERE companion_id = $1", companion_id
    )
    return found is not None


async def db_accept(conn: asyncpg.Connection, companion_id: str, by: uuid.UUID | None) -> None:
    await conn.execute(
        "INSERT INTO companion_acceptances (companion_id, accepted_by) VALUES ($1, $2) "
        "ON CONFLICT (companion_id) DO NOTHING",
        companion_id,
        by,
    )


async def db_withdraw(conn: asyncpg.Connection, companion_id: str) -> None:
    await conn.execute("DELETE FROM companion_acceptances WHERE companion_id = $1", companion_id)


# --- Liaison d'une personne ------------------------------------------------------------


# Liaison sans profil agent choisi : un profil qui n'existe pas, donc aucune primitive
# (`load_agent_primitives` rend un ensemble vide) — le compagnon converse, mais tout
# appel d'outil est refusé (fermé par défaut, ticket 97a9e0c6).
NO_PROFILE = uuid.UUID(int=0)


@dataclass(frozen=True)
class CompanionLink:
    user_id: uuid.UUID
    companion_id: str
    agent_profile_id: uuid.UUID | None
    token: SecretValue | None
    token_expires_at: datetime | None
    provider_login: str = ""


async def db_get_link(
    conn: asyncpg.Connection, crypto: CryptoService, user_id: uuid.UUID, companion_id: str
) -> CompanionLink | None:
    row = await conn.fetchrow(
        "SELECT agent_profile_id, token_encrypted, token_expires_at, provider_login "
        "FROM companion_links "
        "WHERE user_id = $1 AND companion_id = $2",
        user_id,
        companion_id,
    )
    if row is None:
        return None
    blob = row["token_encrypted"]
    return CompanionLink(
        user_id=user_id,
        companion_id=companion_id,
        agent_profile_id=row["agent_profile_id"],
        token=crypto.decrypt(blob) if blob is not None else None,
        token_expires_at=row["token_expires_at"],
        provider_login=row["provider_login"],
    )


async def db_set_link(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    link: CompanionLink,
) -> None:
    blob = crypto.encrypt(link.token) if link.token is not None else None
    await conn.execute(
        "INSERT INTO companion_links "
        "(user_id, companion_id, agent_profile_id, token_encrypted, token_expires_at, "
        "provider_login) VALUES ($1, $2, $3, $4, $5, $6) "
        "ON CONFLICT (user_id, companion_id) DO UPDATE SET "
        "agent_profile_id = EXCLUDED.agent_profile_id, token_encrypted = EXCLUDED.token_encrypted, "
        "token_expires_at = EXCLUDED.token_expires_at, provider_login = EXCLUDED.provider_login, "
        "updated_at = now()",
        link.user_id,
        link.companion_id,
        link.agent_profile_id,
        blob,
        link.token_expires_at,
        link.provider_login,
    )


async def db_ensure_link(conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str) -> None:
    """Une liaison sans jeton ni profil, si la personne n'en a pas : pour un compagnon sans
    compte à relier (Claude, ticket 9ab86ed6), c'est elle qui porte le profil agent accordé
    et que le résolveur des jetons MCP exige. Le profil déjà choisi est gardé."""
    await conn.execute(
        "INSERT INTO companion_links (user_id, companion_id) VALUES ($1, $2) "
        "ON CONFLICT (user_id, companion_id) DO NOTHING",
        user_id,
        companion_id,
    )


async def db_save_token(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user_id: uuid.UUID,
    companion_id: str,
    token: SecretValue,
    expires_at: datetime | None,
    login: str,
    *,
    refresh: SecretValue | None = None,
    refresh_expires_at: datetime | None = None,
) -> None:
    """Relie (ou relie à nouveau) le compte : le profil agent déjà choisi est gardé.

    Le jeton de renouvellement (ticket b0c3d25b) est toujours réécrit, NULL compris : relier
    avec une application sans expiration ne doit pas laisser derrière lui celui d'une
    liaison précédente, que l'on tenterait ensuite de rejouer."""
    await conn.execute(
        "INSERT INTO companion_links "
        "(user_id, companion_id, token_encrypted, token_expires_at, provider_login, "
        "refresh_token_encrypted, refresh_token_expires_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (user_id, companion_id) DO UPDATE SET "
        "token_encrypted = EXCLUDED.token_encrypted, token_expires_at = EXCLUDED.token_expires_at, "
        "provider_login = EXCLUDED.provider_login, "
        "refresh_token_encrypted = EXCLUDED.refresh_token_encrypted, "
        "refresh_token_expires_at = EXCLUDED.refresh_token_expires_at, updated_at = now()",
        user_id,
        companion_id,
        crypto.encrypt(token),
        expires_at,
        login,
        crypto.encrypt(refresh) if refresh is not None else None,
        refresh_expires_at if refresh is not None else None,
    )


async def db_delete_link(conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str) -> bool:
    """Délie : le jeton part avec la liaison (et le profil choisi avec elle)."""
    result: str = await conn.execute(
        "DELETE FROM companion_links WHERE user_id = $1 AND companion_id = $2",
        user_id,
        companion_id,
    )
    return result != "DELETE 0"


async def db_set_agent_profile(
    conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str, profile_id: uuid.UUID | None
) -> bool:
    result: str = await conn.execute(
        "UPDATE companion_links SET agent_profile_id = $3, updated_at = now() "
        "WHERE user_id = $1 AND companion_id = $2",
        user_id,
        companion_id,
        profile_id,
    )
    return result != "UPDATE 0"


# --- Jetons MCP d'une session ----------------------------------------------------------


async def db_issue_mcp_token(
    conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str, resource: str
) -> SecretValue:
    token = MCP_TOKEN_PREFIX + secrets.token_urlsafe(32)
    await conn.execute(
        "INSERT INTO companion_mcp_tokens "
        "(token_hash, user_id, companion_id, resource, expires_at) VALUES ($1, $2, $3, $4, $5)",
        digest(token),
        user_id,
        companion_id,
        resource,
        _now() + MCP_TOKEN_TTL,
    )
    return SecretValue(token)


async def db_revoke_mcp_token(conn: asyncpg.Connection, token: SecretValue) -> None:
    await conn.execute(
        "UPDATE companion_mcp_tokens SET revoked_at = now() "
        "WHERE token_hash = $1 AND revoked_at IS NULL",
        digest(token.reveal()),
    )


async def db_purge_companion_tokens(conn: asyncpg.Connection) -> int:
    """Jetons expirés ou révoqués depuis plus de 24 h ; rend le nombre supprimé."""
    rows = await conn.fetch(
        "DELETE FROM companion_mcp_tokens "
        "WHERE coalesce(revoked_at, expires_at) < now() - $1::interval RETURNING token_hash",
        RETENTION,
    )
    return len(rows)


async def resolve_companion_token(
    conn: asyncpg.Connection, token: str, resource: str
) -> McpCaller | None:
    """Résolveur de la surface MCP pour les jetons de compagnon.

    Inconnu, révoqué, liaison disparue, compagnon retiré du back-office ou compte
    désactivé (ticket M2) : None,
    indistinguables (fermé par défaut). Expiré ou autre audience : refus motivé."""
    if not token.startswith(MCP_TOKEN_PREFIX):
        return None
    row = await conn.fetchrow(
        "SELECT t.user_id, t.companion_id, t.resource, t.expires_at, l.agent_profile_id "
        "FROM companion_mcp_tokens t "
        "JOIN companion_links l ON l.user_id = t.user_id AND l.companion_id = t.companion_id "
        "JOIN companion_acceptances a ON a.companion_id = t.companion_id "
        "JOIN users u ON u.id = t.user_id "
        "WHERE t.token_hash = $1 AND t.revoked_at IS NULL AND u.disabled_at IS NULL",
        digest(token),
    )
    if row is None:
        return None
    if row["expires_at"] <= _now():
        raise TokenRefusedError("token_expired")
    if not same_resource(row["resource"], resource):
        raise TokenRefusedError("token_audience_mismatch")
    return McpCaller(
        kind="companion",
        # Journal : le compagnon et la personne, jamais le jeton ni son empreinte.
        ref=f"{row['companion_id']}:{row['user_id']}",
        agent_profile_id=row["agent_profile_id"] or NO_PROFILE,
        user_id=row["user_id"],
        client_id=row["companion_id"],
    )


async def resolve_companion_primitives(
    conn: asyncpg.Connection, crypto: CryptoService, user_id: uuid.UUID, companion_id: str
) -> set[str]:
    """Primitives que le compagnon de cette personne peut exécuter, maintenant : la
    même règle que la surface MCP (profil accordé ∩ capacités), relue à chaque fois."""
    from ossie_studio.mcp_surface.authz import allowed_primitives  # évite un cycle d'import

    link = await db_get_link(conn, crypto, user_id, companion_id)
    if link is None:
        return set()
    caller = McpCaller(
        kind="companion",
        ref=f"{companion_id}:{user_id}",
        agent_profile_id=link.agent_profile_id or NO_PROFILE,
        user_id=user_id,
        client_id=companion_id,
    )
    return await allowed_primitives(conn, caller)
