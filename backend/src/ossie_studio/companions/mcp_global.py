"""Accès global à un MCP supplémentaire (ticket 21ea221f).

Gael : « sur les services mcp il faut que l'admin choisisse si la connexion est globale
ou individuelle. ou les deux. on peut imaginer une connexion globale en lecture seule et
des connexions individuelles pour updater. »

Par MCP du catalogue, l'administrateur coche l'accès **individuel** (chacun branche le
sien, comme au lot 2), l'accès **global** (un seul accès, fourni par lui, qui vaut pour
tout le monde), ou les deux ; chaque mode a sa propre liste d'outils permis.

L'accès global est un secret **sans propriétaire**, créé par le serveur pour ce seul MCP :

- un jeton saisi par l'administrateur (catégorie `mcp_global_token`, que personne ne
  peut choisir comme accès individuel, même partagé par erreur) ;
- ou une connexion OAuth obtenue avec un compte qu'il choisit (`mcp_oauth`, sans
  propriétaire : `mcp_access._oauth_access` refuse donc de la prendre pour l'accès
  individuel de quiconque).

Il n'est jamais rendu, à personne : ce module ne rend qu'un **état**. Il ne part que vers
l'adresse de son MCP (`mcp_session.py`). Le choix entre accès individuel et global se fait
à l'ouverture de la session, au même endroit pour tous les moteurs (`mcp_session.py`).
"""

from __future__ import annotations

import secrets as random
import uuid

import asyncpg
import structlog

from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.companions.mcp_access import (
    EXPIRED,
    MISSING,
    NONE,
    OPEN,
    READY,
    RENEWABLE,
    Access,
    OAuthGrant,
    parse_grant,
)
from ossie_studio.companions.mcp_catalog import (
    CHECK_EXPIRED,
    CHECK_OK,
    CHECK_REFUSED,
    CHECK_UNREACHABLE,
    GLOBAL_TOKEN_CATEGORY,
    OAUTH_CATEGORY,
    TOKEN_FORM,
    McpServer,
    db_get_server,
)
from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.models import User
from ossie_studio.secretstore.service import (
    SecretSlugTakenError,
    db_create_secret,
    db_get_owned_secret,
    db_replace_secret_value,
)
from ossie_studio.secretstore.targets import allows, http_target

log = structlog.get_logger(__name__)

AUDIT_TYPE = "companion_mcp"
GLOBAL_CATEGORIES = (GLOBAL_TOKEN_CATEGORY, OAUTH_CATEGORY)

# Ce que la personne voit de l'accès global : jamais son genre ni son compte.
PERSON_OK = "ok"
PERSON_UNCHECKED = "unchecked"
PERSON_UNAVAILABLE = "unavailable"

# Ce que la dernière vérification dit encore d'un accès que l'on croit utilisable.
_CHECKED = (CHECK_OK, CHECK_REFUSED, CHECK_EXPIRED, CHECK_UNREACHABLE)


async def resolve_global_access(
    conn: asyncpg.Connection, crypto: CryptoService, server: McpServer
) -> Access:
    """L'accès global de ce MCP, relu maintenant (aucun appel réseau). `none` si le MCP
    n'offre pas l'accès global ou que l'administrateur n'en a fourni aucun."""
    if not server.global_access:
        return Access(NONE)
    if server.global_secret_slug is None:
        return Access(OPEN if server.open_access else NONE)
    # Sans propriétaire, et seulement de ses catégories : un secret de personne ou d'un
    # autre genre, même forcé en base, ne part pas comme accès global.
    secret = await db_get_owned_secret(conn, server.global_secret_slug, None)
    if secret is None or secret.category not in GLOBAL_CATEGORIES:
        return Access(MISSING)
    if not allows(secret, http_target(server.url)):
        # Créé pour ce seul MCP, il n'est pas partagé ; si l'admin l'a partagé, il ne part
        # que vers ses cibles, comme tout secret partagé (faille H4).
        log.warning(
            "companion_mcp_global_secret_target_refused",
            server=server.session_name,
            secret=secret.slug,
            target=http_target(server.url),
        )
        return Access(MISSING)
    try:
        value = crypto.decrypt(secret.value_encrypted)
    except DecryptionFailedError:
        log.warning("companion_mcp_global_secret_unreadable", server=server.session_name)
        return Access(MISSING)
    if secret.category == OAUTH_CATEGORY:
        grant = parse_grant(value)
        if grant is None or grant.server_id != server.id:
            # Une connexion obtenue pour un autre MCP ne part jamais vers celui-ci.
            return Access(MISSING)
        if not grant.expired:
            token = SecretValue(grant.access_token)
            return Access(READY, kind="oauth", secret=secret, token=token, grant=grant)
        state = RENEWABLE if grant.refresh_token else EXPIRED
        return Access(state, kind="oauth", secret=secret, grant=grant)
    raw = value.reveal().strip()
    if not TOKEN_FORM.fullmatch(raw):
        return Access(MISSING)
    return Access(READY, kind="token", secret=secret, token=SecretValue(raw))


def admin_state(server: McpServer) -> str:
    """L'état de l'accès global, pour l'administrateur : `none` (rien de fourni), `open`
    (serveur ouvert, sans accès à fournir), ou le résultat de la dernière vérification
    (`ok`, `refused`, `expired`, `unreachable`), `unchecked` sinon. Lu sur la ligne, sans
    rien déchiffrer : la vérification, elle, relit le secret (`resolve_global_access`)."""
    checked = server.global_check_status
    if server.global_secret_slug is None:
        if not server.open_access:
            return NONE
        return checked if checked in (CHECK_REFUSED, CHECK_UNREACHABLE) else OPEN
    return checked if checked in _CHECKED else "unchecked"


def admin_kind(server: McpServer) -> str:
    """« token » ou « oauth » ('' : aucun accès fourni) — jamais le secret."""
    if server.global_category == OAUTH_CATEGORY:
        return "oauth"
    return "token" if server.global_category == GLOBAL_TOKEN_CATEGORY else ""


def person_state(server: McpServer) -> str:
    """Ce que la personne en voit : disponible, pas encore vérifié, ou indisponible —
    sans dire pourquoi (le genre de l'accès et son compte restent à l'administrateur)."""
    state = admin_state(server)
    if state in (CHECK_OK, OPEN):
        return PERSON_OK
    if state == "unchecked":
        return PERSON_UNCHECKED
    return PERSON_UNAVAILABLE


# --- Écritures ------------------------------------------------------------------------------


async def db_set_modes(
    conn: asyncpg.Connection, server_id: uuid.UUID, *, individual: bool, glob: bool
) -> McpServer | None:
    """Les modes d'accès d'une entrée du catalogue (au moins un : la base le tranche
    aussi). None si la ligne n'est pas au catalogue. Les accès individuels déjà branchés
    restent en base : ils servent de nouveau si l'administrateur recoche l'individuel."""
    result: str = await conn.execute(
        "UPDATE companion_mcp_servers SET individual_access = $2, global_access = $3, "
        "updated_at = now() WHERE id = $1 AND status = 'validated'",
        server_id,
        individual,
        glob,
    )
    if result == "UPDATE 0":
        return None
    return await db_get_server(conn, server_id)


async def db_set_global_secret(
    conn: asyncpg.Connection, server_id: uuid.UUID, slug: str | None
) -> None:
    """Branche (ou retire) le secret de l'accès global ; sa vérification repart de zéro."""
    await conn.execute(
        "UPDATE companion_mcp_servers SET global_secret_slug = $2, global_check_status = '', "
        "global_checked_at = NULL, updated_at = now() WHERE id = $1",
        server_id,
        slug,
    )


async def db_record_global_check(
    conn: asyncpg.Connection, server_id: uuid.UUID, status: str
) -> None:
    """Note le résultat d'une vérification de l'accès global (vu dans les réglages des
    compagnons, et résumé pour les personnes)."""
    await conn.execute(
        "UPDATE companion_mcp_servers SET global_check_status = $2, global_checked_at = now() "
        "WHERE id = $1",
        server_id,
        status,
    )


async def _drop_global_secret(conn: asyncpg.Connection, slug: str | None) -> None:
    """Le secret de l'accès global ne sert qu'à son MCP : il part quand il est remplacé
    par un autre genre d'accès, ou retiré. Seul un secret sans propriétaire de ses
    catégories peut partir ainsi."""
    if slug is None:
        return
    await conn.execute(
        "DELETE FROM secrets WHERE slug = $1 AND owner_id IS NULL AND category = ANY($2::text[])",
        slug,
        list(GLOBAL_CATEGORIES),
    )


async def _store(
    conn: asyncpg.Connection,
    user: User,
    server: McpServer,
    category: str,
    encrypted: bytes,
    kind: str,
) -> str:
    """Range l'accès global : la valeur du même secret est remplacée s'il est déjà du
    même genre ; sinon un nouveau secret sans propriétaire est créé, et l'ancien part.
    Une entrée d'audit, sans valeur. Rend l'action notée (`set` ou `replaced`)."""
    current = (
        await db_get_owned_secret(conn, server.global_secret_slug, None)
        if server.global_secret_slug is not None
        else None
    )
    if current is not None and current.category == category:
        detail = {"change": "global_access", "kind": kind, "action": "replaced"}
        async with audited(conn, user, UPDATED, AUDIT_TYPE, server.id, server.label, detail):
            await db_replace_secret_value(conn, current.slug, encrypted, None)
            await db_set_global_secret(conn, server.id, current.slug)
        return "replaced"
    label = f"{server.label} (MCP, accès global)"
    detail = {"change": "global_access", "kind": kind, "action": "set"}
    for _ in range(5):
        slug = f"mcp-global-{server.session_name[1:]}-{random.token_hex(3)}"
        try:
            async with audited(conn, user, UPDATED, AUDIT_TYPE, server.id, server.label, detail):
                await db_create_secret(conn, slug, label, category, encrypted, None)
                await db_set_global_secret(conn, server.id, slug)
                await _drop_global_secret(conn, server.global_secret_slug)
            return "set"
        except SecretSlugTakenError:
            continue
    raise SecretSlugTakenError


async def store_global_token(
    conn: asyncpg.Connection, crypto: CryptoService, user: User, server: McpServer, token: str
) -> str:
    """Le jeton de l'accès global saisi par l'administrateur (déjà validé : `TOKEN_FORM`)."""
    encrypted = crypto.encrypt(SecretValue(token))
    return await _store(conn, user, server, GLOBAL_TOKEN_CATEGORY, encrypted, "token")


async def store_global_grant(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    server: McpServer,
    grant: OAuthGrant,
) -> str:
    """La connexion OAuth de l'accès global, obtenue par l'administrateur avec le compte
    qu'il a choisi. Rend le slug du secret."""
    await _store(conn, user, server, OAUTH_CATEGORY, crypto.encrypt(grant.dump()), "oauth")
    stored = await db_get_server(conn, server.id)
    assert stored is not None and stored.global_secret_slug is not None
    return stored.global_secret_slug


async def remove_global_access(conn: asyncpg.Connection, user: User, server: McpServer) -> bool:
    """Retire l'accès global fourni ; False s'il n'y en avait pas."""
    if server.global_secret_slug is None:
        return False
    current = await db_get_owned_secret(conn, server.global_secret_slug, None)
    kind = "oauth" if current is not None and current.category == OAUTH_CATEGORY else "token"
    detail = {"change": "global_access", "kind": kind, "action": "removed"}
    async with audited(conn, user, UPDATED, AUDIT_TYPE, server.id, server.label, detail):
        await db_set_global_secret(conn, server.id, None)
        await _drop_global_secret(conn, server.global_secret_slug)
    return True
