"""Connexions Salesforce, côté base (ticket 8f6ce237) : ouvrir une session pour une
connexion enregistrée, la vérifier, et le parcours OAuth de la **connexion
utilisateur** (départ, retour, reconnexion).

Le jeton de rafraîchissement obtenu de Salesforce est un secret de la catégorie
`salesforce-token`, créé par le serveur, sans propriétaire, que la connexion désigne
(`db_connections.token_secret_slug`). Il n'est écrit nulle part ailleurs ; il est
remplacé quand Salesforce en rend un autre (rotation) ou à la reconnexion, et supprimé
avec la connexion.

Parcours OAuth, comme celui des MCP supplémentaires (`companions/mcp_oauth.py`) :
l'état envoyé à Salesforce n'est gardé que haché, avec ce qu'il faut pour finir,
chiffré ; il est lié à la personne, sert une fois, expire en dix minutes.
"""

from __future__ import annotations

import hashlib
import json
import secrets as random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import structlog

from ossie_studio.audit.service import CREATED, UPDATED, audited
from ossie_studio.connections import ownership, personal
from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.databases.base import DbEngineError, DbTable
from ossie_studio.databases.salesforce import (
    ENGINE,
    MODE_USER,
    SECRET_CATEGORY,
    TOKEN_CATEGORY,
    TOKEN_REVOKED,
    SalesforceSession,
    SfAccess,
    SfIdentity,
    authorize_url,
    exchange_code,
    normalize_domain,
    object_tables,
)
from ossie_studio.databases.service import (
    DbConnectionDuplicateError,
    DbConnectionSlugTakenError,
    db_create_db_connection,
    db_db_connection_slug_exists,
    db_get_db_connection,
)
from ossie_studio.models import DbConnection, User
from ossie_studio.secretstore.service import (
    SecretNotFoundError,
    db_create_secret,
    db_replace_secret_value,
    resolve_secret_value,
)
from ossie_studio.slugs import is_valid_slug

log = structlog.get_logger(__name__)

CALLBACK_PATH = "/api/db-connections/salesforce/oauth/callback"
FLOW_TTL = timedelta(minutes=10)

# Refus du parcours OAuth (codes stables, traduits par l'interface).
STATE_INVALID = "sf_oauth_state"
DENIED = "sf_oauth_denied"
REFRESH_TOKEN_MISSING = "sf_refresh_token_missing"  # noqa: S105 — un code d'erreur
ORG_MISMATCH = "sf_org_mismatch"
SECRET_INVALID = "db_connection_secret_invalid"  # noqa: S105 — un code d'erreur
NOT_FOUND = "db_connection_not_found"
SLUG_TAKEN = "db_connection_slug_taken"
DUPLICATE = "db_connection_duplicate"
NOT_USER_MODE = "sf_not_user_connection"
SPACE_FORBIDDEN = personal.SPACE_FORBIDDEN


class SalesforceFlowError(Exception):
    """Refus du parcours OAuth, porté par un code stable. `fields` : champs fautifs
    d'une saisie invalide (code `invalid_request`)."""

    def __init__(self, code: str, fields: list[str] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.fields = fields or []


def str_params(params: dict[str, object]) -> dict[str, str]:
    return {key: str(value) for key, value in params.items()}


def connection_mode(connection: DbConnection) -> str:
    return str(connection.params.get("mode") or "")


# --- Session et vérification d'une connexion enregistrée ---------------------------------


async def _store_token(
    conn: asyncpg.Connection, crypto: CryptoService, slug: str, refresh_token: str
) -> None:
    await db_replace_secret_value(conn, slug, crypto.encrypt(SecretValue(refresh_token)), None)


async def connection_access(
    conn: asyncpg.Connection, crypto: CryptoService, connection: DbConnection
) -> SfAccess:
    """De quoi s'identifier pour cette connexion : ses paramètres en clair, son secret
    client et, en connexion utilisateur, son jeton de rafraîchissement. Un jeton
    disparu se dit comme un jeton révoqué : il faut se reconnecter."""
    client_secret = (await resolve_secret_value(conn, crypto, connection.secret_slug)).reveal()
    refresh_token = ""
    if connection_mode(connection) == MODE_USER:
        if not connection.token_secret_slug:
            raise DbEngineError(TOKEN_REVOKED)
        try:
            refresh_token = (
                await resolve_secret_value(conn, crypto, connection.token_secret_slug)
            ).reveal()
        except (SecretNotFoundError, DecryptionFailedError):
            raise DbEngineError(TOKEN_REVOKED) from None
    return SfAccess.from_params(
        str_params(connection.params), client_secret=client_secret, refresh_token=refresh_token
    )


async def open_session(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    connection: DbConnection,
    *,
    store: asyncpg.Pool | None = None,
) -> SalesforceSession:
    """La session d'une connexion enregistrée (à utiliser dans un `async with`). Un
    jeton de rafraîchissement que Salesforce remplace est rangé aussitôt, par `conn` ;
    par une connexion brève de `store` quand la session survit à `conn` (tâche de
    collecte, qui ne tient pas de connexion pendant la lecture de l'org, ticket 098123c3)."""
    access = await connection_access(conn, crypto, connection)
    slug = connection.token_secret_slug

    async def rotated(refresh_token: str) -> None:
        if slug:
            if store is None:
                await _store_token(conn, crypto, slug, refresh_token)
            else:
                async with store.acquire() as stored:
                    await _store_token(stored, crypto, slug, refresh_token)
            log.info("salesforce_refresh_token_rotated", connection=connection.slug)

    return SalesforceSession(access, on_rotated=rotated if slug else None)


async def verify_connection(
    conn: asyncpg.Connection, crypto: CryptoService, connection: DbConnection
) -> SfIdentity:
    """Vérifie une connexion enregistrée, quel que soit son mode. Lève DbEngineError."""
    async with await open_session(conn, crypto, connection) as session:
        return await session.identity()


async def list_connection_objects(
    conn: asyncpg.Connection, crypto: CryptoService, connection: DbConnection
) -> list[DbTable]:
    """Les objets visibles par la connexion, rangés par famille."""
    async with await open_session(conn, crypto, connection) as session:
        return object_tables(await session.list_objects())


def identity_params(params: dict[str, object], identity: SfIdentity) -> dict[str, object]:
    """Les paramètres en clair d'une connexion, complétés de ce que la vérification a
    appris (org, version d'API, utilisateur)."""
    return {**params, **identity.as_db_identity().details}


async def db_record_identity(
    conn: asyncpg.Connection, connection: DbConnection, identity: SfIdentity
) -> None:
    """Inscrit dans la connexion ce que la dernière vérification a appris."""
    await conn.execute(
        "UPDATE db_connections SET params = $2 WHERE id = $1",
        connection.id,
        identity_params(connection.params, identity),
    )


async def db_delete_token_secret(conn: asyncpg.Connection, slug: str | None) -> None:
    """Supprime le jeton de rafraîchissement d'une connexion supprimée : il ne sert
    qu'à elle, et n'est choisi par personne."""
    if slug:
        await conn.execute(
            "DELETE FROM secrets WHERE slug = $1 AND category = $2 AND owner_id IS NULL",
            slug,
            TOKEN_CATEGORY,
        )


# --- Parcours OAuth de la connexion utilisateur ------------------------------------------


@dataclass(frozen=True)
class FlowRequest:
    """Ce que la popup envoie pour ouvrir un parcours : une nouvelle connexion, ou la
    reconnexion d'une connexion existante (`reconnect`)."""

    label: str = ""
    slug: str = ""
    domain: str = ""
    client_id: str = ""
    secret_slug: str = ""
    reconnect: uuid.UUID | None = None
    # L'espace où la nouvelle connexion est déclarée (ticket 88bc0595) : obligatoire.
    space_id: str = ""


def _hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


async def _new_flow(conn: asyncpg.Connection, user: User, request: FlowRequest) -> dict[str, Any]:
    label = request.label.strip()
    slug = request.slug.strip()
    fields: list[str] = []
    if not label:
        fields.append("label_required")
    if slug and not is_valid_slug(slug):
        fields.append("connection_slug_invalid")
    if fields:
        raise SalesforceFlowError("invalid_request", fields)
    space_id = await _declared_space(conn, user, request.space_id)
    if slug and await db_db_connection_slug_exists(conn, slug, space_id):
        raise SalesforceFlowError(SLUG_TAKEN)
    # Le secret de la personne est accepté : la connexion est à elle (08/12/2026).
    secret = await ownership.db_connection_secret(conn, user, request.secret_slug.strip())
    if secret is None or secret.category != SECRET_CATEGORY:
        raise SalesforceFlowError(SECRET_INVALID)
    # Mêmes contrôles qu'à l'usage : adresse My Domain, identifiant client bien formé.
    access = SfAccess.from_params(
        {"domain": request.domain, "client_id": request.client_id, "mode": MODE_USER},
        client_secret="",
    )
    return {
        "label": label,
        "slug": slug,
        "domain": access.domain,
        "client_id": access.client_id,
        "secret_slug": secret.slug,
        "reconnect": "",
        "space_id": str(space_id),
    }


async def _declared_space(conn: asyncpg.Connection, user: User, raw: str) -> uuid.UUID:
    """L'espace où la personne déclare sa connexion : refusé, comme un espace inconnu, si
    elle n'y a pas les droits (`connections/personal.py`)."""
    space_id = personal.parse_space_id(raw)
    if space_id is None or not await personal.can_declare_in(conn, user, space_id):
        raise SalesforceFlowError(SPACE_FORBIDDEN)
    return space_id


async def _reconnect_flow(
    conn: asyncpg.Connection, user: User, connection_id: uuid.UUID
) -> dict[str, Any]:
    connection = await db_get_db_connection(conn, connection_id)
    # Seul son propriétaire la reconnecte (connexions par personne, 08/12/2026) : l'accès
    # rangé est le sien. L'administrateur global qui la gère ne la reconnecte pas.
    who = await ownership.viewer(conn, user)
    if (
        connection is None
        or connection.engine != ENGINE
        or not ownership.can_use(connection.owner_id, who)
    ):
        raise SalesforceFlowError(NOT_FOUND)
    if connection_mode(connection) != MODE_USER:
        raise SalesforceFlowError(NOT_USER_MODE)
    params = str_params(connection.params)
    return {
        "label": connection.label,
        "slug": connection.slug,
        "domain": normalize_domain(params.get("domain", "")),
        "client_id": params.get("client_id", ""),
        "secret_slug": connection.secret_slug,
        "reconnect": str(connection.id),
    }


async def start(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    request: FlowRequest,
    redirect_uri: str,
) -> str:
    """Ouvre un parcours OAuth pour cette personne ; rend l'adresse, chez Salesforce, où
    envoyer son navigateur. Rien n'est enregistré avant le retour. Lève
    SalesforceFlowError ou DbEngineError (saisie invalide)."""
    if request.reconnect is not None:
        flow = await _reconnect_flow(conn, user, request.reconnect)
    else:
        flow = await _new_flow(conn, user, request)
    state = random.token_urlsafe(32)
    verifier = random.token_urlsafe(64)
    flow = {**flow, "v": 1, "verifier": verifier, "redirect_uri": redirect_uri}
    async with conn.transaction():
        # Les parcours échus, et les précédents de cette personne : un seul à la fois.
        await conn.execute(
            "DELETE FROM salesforce_oauth_flows WHERE expires_at < now() OR user_id = $1",
            user.id,
        )
        await conn.execute(
            "INSERT INTO salesforce_oauth_flows (state_hash, user_id, flow, expires_at) "
            "VALUES ($1, $2, $3, $4)",
            _hash(state),
            user.id,
            crypto.encrypt(SecretValue(json.dumps(flow))),
            datetime.now(UTC) + FLOW_TTL,
        )
    log.info("salesforce_oauth_started", reconnect=bool(flow["reconnect"]))
    return authorize_url(flow["domain"], flow["client_id"], redirect_uri, state, verifier)


async def _consume(
    conn: asyncpg.Connection, crypto: CryptoService, user: User, state: str, redirect_uri: str
) -> dict[str, Any]:
    """Consomme l'état présenté : usage unique, quoi qu'il arrive ensuite. Inconnu,
    déjà utilisé, échu, ouvert par quelqu'un d'autre ou altéré : même refus."""
    if not state:
        raise SalesforceFlowError(STATE_INVALID)
    row = await conn.fetchrow(
        "DELETE FROM salesforce_oauth_flows WHERE state_hash = $1 "
        "RETURNING user_id, flow, expires_at",
        _hash(state),
    )
    if row is None or row["user_id"] != user.id or row["expires_at"] <= datetime.now(UTC):
        raise SalesforceFlowError(STATE_INVALID)
    try:
        flow = json.loads(crypto.decrypt(row["flow"]).reveal())
    except (DecryptionFailedError, ValueError):
        raise SalesforceFlowError(STATE_INVALID) from None
    if not isinstance(flow, dict) or flow.get("v") != 1 or flow.get("redirect_uri") != redirect_uri:
        raise SalesforceFlowError(STATE_INVALID)
    return flow


async def finish(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    redirect_uri: str,
    *,
    state: str,
    code: str,
    error: str,
) -> DbConnection:
    """Le retour de Salesforce : consomme l'état, échange le code, vérifie la connexion,
    range le jeton de rafraîchissement comme un secret et enregistre la connexion (ou
    remet en service celle qu'on reconnecte). Refus ou abandon chez Salesforce : rien
    n'est enregistré. Lève SalesforceFlowError ou DbEngineError."""
    flow = await _consume(conn, crypto, user, state, redirect_uri)
    if error or not code:
        log.info("salesforce_oauth_denied")
        raise SalesforceFlowError(DENIED)
    # Le secret client est relu maintenant : le parcours n'en garde que le slug.
    secret = await ownership.db_connection_secret(
        conn, user, str(flow["secret_slug"]), saved=str(flow["secret_slug"])
    )
    if secret is None or secret.category != SECRET_CATEGORY:
        raise SalesforceFlowError(SECRET_INVALID)
    client_secret = (await resolve_secret_value(conn, crypto, secret.slug)).reveal()
    access = SfAccess.from_params(
        {"domain": str(flow["domain"]), "client_id": str(flow["client_id"]), "mode": MODE_USER},
        client_secret=client_secret,
    )
    token = await exchange_code(
        access, code=code, redirect_uri=redirect_uri, verifier=str(flow["verifier"])
    )
    if not token.refresh_token:
        # L'application n'accorde pas de jeton de rafraîchissement (portée absente).
        raise SalesforceFlowError(REFRESH_TOKEN_MISSING)
    rotated: list[str] = []

    async def keep(refresh_token: str) -> None:
        rotated.append(refresh_token)

    seeded = SfAccess(
        domain=access.domain,
        client_id=access.client_id,
        mode=MODE_USER,
        client_secret=client_secret,
        refresh_token=token.refresh_token,
    )
    async with SalesforceSession(seeded, on_rotated=keep, token=token) as session:
        identity = await session.identity()
    refresh_token = rotated[-1] if rotated else token.refresh_token
    if flow.get("reconnect"):
        return await _reconnected(conn, crypto, user, flow, identity, refresh_token)
    return await _created(conn, crypto, user, flow, identity, secret.slug, refresh_token)


async def _created(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    flow: dict[str, Any],
    identity: SfIdentity,
    secret_slug: str,
    refresh_token: str,
) -> DbConnection:
    label = str(flow["label"])
    # Les droits sur l'espace sont relus au retour : ils ont pu être retirés depuis.
    space_id = await _declared_space(conn, user, str(flow.get("space_id") or ""))
    token_slug = f"salesforce-token-{uuid.uuid4().hex[:16]}"
    params: dict[str, object] = identity_params(
        {"domain": flow["domain"], "client_id": flow["client_id"], "mode": MODE_USER}, identity
    )
    db_identity = identity.as_db_identity()
    try:
        # Paramètres de connexion hors audit : seuls le moteur et la cible.
        async with audited(
            conn,
            user,
            CREATED,
            "db_connection",
            detail={"engine": ENGINE, "target": flow["domain"], "space_id": str(space_id)},
        ) as entry:
            await db_create_secret(
                conn,
                token_slug,
                f"Jeton Salesforce — {label}",
                TOKEN_CATEGORY,
                crypto.encrypt(SecretValue(refresh_token)),
            )
            created = await db_create_db_connection(
                conn,
                label=label,
                engine=ENGINE,
                target=str(flow["domain"]),
                params=params,
                secret_slug=secret_slug,
                identity=db_identity.username,
                server_version=db_identity.server_version,
                slug=str(flow.get("slug") or ""),
                owner_id=user.id,
                space_id=space_id,
            )
            await conn.execute(
                "UPDATE db_connections SET token_secret_slug = $2 WHERE id = $1",
                created.id,
                token_slug,
            )
            entry.target(created.id, created.label)
    except DbConnectionSlugTakenError:
        raise SalesforceFlowError(SLUG_TAKEN) from None
    except DbConnectionDuplicateError:
        raise SalesforceFlowError(DUPLICATE) from None
    stored = await db_get_db_connection(conn, created.id)
    assert stored is not None
    return stored


async def _reconnected(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    flow: dict[str, Any],
    identity: SfIdentity,
    refresh_token: str,
) -> DbConnection:
    connection = await db_get_db_connection(conn, uuid.UUID(str(flow["reconnect"])))
    if connection is None or connection.engine != ENGINE:
        raise SalesforceFlowError(NOT_FOUND)
    # On reconnecte la même org : une autre org serait une autre connexion.
    known_org = str(connection.params.get("org_id") or "")
    if known_org and identity.org_id and known_org != identity.org_id:
        raise SalesforceFlowError(ORG_MISMATCH)
    db_identity = identity.as_db_identity()
    encrypted = crypto.encrypt(SecretValue(refresh_token))
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "db_connection",
            connection.id,
            connection.label,
            detail={"engine": ENGINE, "reconnected": True},
        ):
            token_slug = connection.token_secret_slug
            if token_slug:
                try:
                    await db_replace_secret_value(conn, token_slug, encrypted, None)
                except SecretNotFoundError:
                    token_slug = None
            if not token_slug:
                token_slug = f"salesforce-token-{uuid.uuid4().hex[:16]}"
                await db_create_secret(
                    conn,
                    token_slug,
                    f"Jeton Salesforce — {connection.label}",
                    TOKEN_CATEGORY,
                    encrypted,
                )
            await conn.execute(
                "UPDATE db_connections SET token_secret_slug = $2, params = $3, identity = $4, "
                "server_version = $5, last_status = 'valid', last_error_code = NULL, "
                "last_checked_at = $6 WHERE id = $1",
                connection.id,
                token_slug,
                identity_params(connection.params, identity),
                db_identity.username,
                db_identity.server_version,
                datetime.now(UTC),
            )
    except asyncpg.UniqueViolationError:
        # Reconnecté sous un autre utilisateur, déjà porté par une autre connexion.
        raise SalesforceFlowError(DUPLICATE) from None
    log.info("salesforce_connection_reconnected", connection=connection.slug)
    stored = await db_get_db_connection(conn, connection.id)
    assert stored is not None
    return stored
