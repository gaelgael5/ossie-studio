"""Connexions d'API d'un espace (epic 20eafba0, ticket 06e4a2f2).

Décision de Gael (17/12/2026) : un import par API cite une **connexion** (adresse de base
et secret) au lieu d'un secret et d'une adresse. Comme les autres connexions d'espace
(`space_connections.py`) :

- elle appartient à l'espace, pas à une personne, et part avec lui ;
- seuls l'administrateur global et un administrateur de l'espace la créent, la modifient,
  changent son secret et la suppriment ; qui déclare des sources dans l'espace la voit, la
  choisit pour un import et la teste, sans jamais voir son secret ;
- elle ne sert que dans son espace, pour tout le monde (`serves_space`) : un import cite
  le slug d'une connexion, et ce slug se cherche dans l'espace de l'import, à chaque
  exécution, avant de lire le secret ;
- son secret lui est propre (`secrets.space_id`), créé, remplacé et supprimé avec elle.

Elle porte l'adresse de base, la façon de s'authentifier (`auth_mode`) et ses réglages non
secrets (`auth`, ceux d'`imports/api_auth.py` : nom et emplacement d'une clé d'API ;
adresse du jeton, portée, audience et envoi de l'identifiant d'un client OAuth2). La
catégorie du secret découle du mode (`CATEGORY_OF_MODE`), celle que `imports/rest.py`
sait envoyer.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import asyncpg
import structlog
from urban_http import ExecuteResult, HttpRequestModel

from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.imports.api_auth import AuthSettings, auth_document, parse_auth
from ossie_studio.imports.api_send import execute
from ossie_studio.imports.rest import (
    APIKEY,
    BASIC,
    BEARER,
    OAUTH2,
    SECRET_AUTH,
    RestError,
    auth_for,
    send,
)
from ossie_studio.imports.rest_request import RestRequest, RestRequestError
from ossie_studio.models import ApiConnection, Secret
from ossie_studio.slugs import slugify

log = structlog.get_logger(__name__)

TABLE = "api_connections"
NONE = "none"
MODES = (NONE, BEARER, BASIC, APIKEY, OAUTH2)
# La catégorie du secret de chaque mode : celle que `rest.auth_for` sait envoyer.
CATEGORY_OF_MODE: dict[str, str] = {kind: category for category, kind in SECRET_AUTH.items()}
# Un réglage exigé par le mode : le nom d'une clé d'API, l'adresse du jeton OAuth2.
AUTH_INCOMPLETE = "api_connection_auth_incomplete"
# L'API a refusé l'authentification (401 ou 403) au test de la connexion.
AUTH_REFUSED = "api_connection_auth_refused"
VALID = "valid"
FAILED = "error"
# Le test n'attend pas autant qu'un import : il dit seulement si l'API répond.
VERIFY_TIMEOUT_MS = 15_000


def serves_space(connection: ApiConnection, space_id: uuid.UUID) -> bool:
    """La garde, comme `space_connections.serves_space` : cette connexion d'API ne sert
    que dans son espace, pour tout le monde, administrateur global compris."""
    return connection.space_id == space_id


def secret_category(mode: str) -> str | None:
    """La catégorie du secret d'une connexion de ce mode ; None sans authentification."""
    return CATEGORY_OF_MODE.get(mode)


def check_auth(mode: str, auth: Any) -> AuthSettings:
    """Les réglages non secrets d'un mode, vérifiés : RestRequestError
    `import_api_auth_invalid` (champ `auth.<nom>`) pour un réglage mal formé,
    `api_connection_auth_incomplete` pour un réglage que le mode exige et qui manque.
    Les réglages qui ne servent pas au mode sont retirés."""
    settings = parse_auth(auth or None)
    if mode == APIKEY:
        if not settings.name:
            raise RestRequestError(AUTH_INCOMPLETE, "auth.name")
        return AuthSettings(name=settings.name, location=settings.location)
    if mode == OAUTH2:
        if not settings.token_url:
            raise RestRequestError(AUTH_INCOMPLETE, "auth.token_url")
        return AuthSettings(
            token_url=settings.token_url,
            scope=settings.scope,
            audience=settings.audience,
            client_auth=settings.client_auth,
        )
    return AuthSettings()


def settings_of(connection: ApiConnection) -> AuthSettings:
    """Les réglages enregistrés de la connexion, tels que l'appel les lit."""
    return parse_auth(connection.auth or None)


def auth_stored(settings: AuthSettings) -> dict[str, Any]:
    return auth_document(settings) or {}


def secret_value(mode: str, identifier: str, secret: str) -> str:
    """La valeur rangée du secret d'un mode : le jeton ou la clé tels quels ;
    `identifiant:mot de passe` (Basic) ou `identifiant du client:secret du client` (OAuth2),
    la forme que lit `rest.auth_for`."""
    if mode in (BASIC, OAUTH2):
        return f"{identifier}:{secret}"
    return secret


def verify(
    base_url: str,
    mode: str,
    settings: AuthSettings,
    value: SecretValue | None,
    *,
    run: Callable[[HttpRequestModel], ExecuteResult] = execute,
) -> None:
    """Le test d'une connexion : un `GET` de l'adresse de base, avec son authentification
    (le jeton OAuth2 est d'abord demandé à l'adresse du jeton de la connexion), par l'envoi
    gardé des imports (`api_send` : adresses publiques ou admises, aucune redirection
    suivie). Bloquant : à lancer dans un fil, sous `api_send.admitting`.

    L'API a répondu, quel que soit son statut sauf 401 et 403 (une adresse de base n'est
    pas toujours une ressource) : la connexion est valide. Sinon RestError : 401 ou 403
    (`api_connection_auth_refused`), jeton OAuth2 refusé, hôte injoignable ou interdit,
    délai dépassé. Le secret ne part qu'à l'adresse de base et à l'adresse du jeton."""
    category = secret_category(mode)
    auth = None
    if category is not None:
        if value is None:
            raise RestError("api_connection_secret_missing", 400)
        auth = auth_for(category, value, settings)
    request = RestRequest(method="GET", path="", url=base_url, timeout_ms=VERIFY_TIMEOUT_MS)
    sent = send(request, auth, run=run)
    status: int = sent.response.status
    if status in (401, 403):
        raise RestError(AUTH_REFUSED, 400, http_status=status)


# --- Lectures, toujours dans un espace --------------------------------------------------


async def db_list_api_connections(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> list[ApiConnection]:
    rows = await conn.fetch(
        "SELECT * FROM api_connections WHERE space_id = $1 ORDER BY label, slug", space_id
    )
    return [ApiConnection.from_row(row) for row in rows]


async def db_get_api_connection(
    conn: asyncpg.Connection, space_id: uuid.UUID, connection_id: uuid.UUID
) -> ApiConnection | None:
    """La connexion d'API `connection_id` de cet espace ; None pour une inconnue comme pour
    celle d'un autre espace (son existence n'est pas révélée)."""
    row = await conn.fetchrow(
        "SELECT * FROM api_connections WHERE id = $1 AND space_id = $2", connection_id, space_id
    )
    return ApiConnection.from_row(row) if row is not None else None


async def db_api_connection_by_slug(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str
) -> ApiConnection | None:
    """La connexion d'API que cite le slug `slug` dans l'espace `space_id` : celle de
    l'espace, jamais une autre (garde appliquée par la requête et revérifiée). Chaque
    exécution d'un import la lit ici avant de lire son secret."""
    if not slug:
        return None
    row = await conn.fetchrow(
        "SELECT * FROM api_connections WHERE space_id = $1 AND slug = $2", space_id, slug
    )
    found = ApiConnection.from_row(row) if row is not None else None
    return found if found is not None and serves_space(found, space_id) else None


async def db_connection_secret(
    conn: asyncpg.Connection, crypto: CryptoService, connection: ApiConnection
) -> SecretValue | None:
    """La valeur du secret de la connexion : le sien, de son espace, jamais un autre (la
    requête porte l'espace de la connexion). None sans authentification ou si le secret
    a disparu."""
    if not connection.secret_slug:
        return None
    row = await conn.fetchrow(
        "SELECT * FROM secrets WHERE slug = $1 AND space_id = $2",
        connection.secret_slug,
        connection.space_id,
    )
    return crypto.decrypt(Secret.from_row(row).value_encrypted) if row is not None else None


async def db_api_slug_exists(conn: asyncpg.Connection, space_id: uuid.UUID, slug: str) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM api_connections WHERE space_id = $1 AND slug = $2", space_id, slug
        )
    )


async def _free_slug(conn: asyncpg.Connection, space_id: uuid.UUID, base: str) -> str:
    slug, counter = base, 2
    while await db_api_slug_exists(conn, space_id, slug):
        slug = f"{base}-{counter}"
        counter += 1
    return slug


# --- Écritures ------------------------------------------------------------------------


class ApiConnectionSlugTakenError(Exception):
    pass


async def db_create_api_connection(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    *,
    label: str,
    slug: str,
    base_url: str,
    auth_mode: str,
    auth: dict[str, Any],
    secret_slug: str | None,
    status: str,
    error_code: str | None,
) -> ApiConnection:
    """Enregistre la connexion, déjà vérifiée par l'appelant (`status` : le résultat de
    son test). Slug vide : déduit du libellé et rendu libre dans l'espace. Slug pris :
    `ApiConnectionSlugTakenError`."""
    if not slug:
        slug = await _free_slug(conn, space_id, slugify(label, fallback="api"))
    try:
        row = await conn.fetchrow(
            "INSERT INTO api_connections (space_id, label, slug, base_url, auth_mode, auth, "
            "secret_slug, last_status, last_error_code, last_checked_at) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) RETURNING *",
            space_id,
            label,
            slug,
            base_url,
            auth_mode,
            auth,
            secret_slug,
            status,
            error_code,
            datetime.now(UTC),
        )
    except asyncpg.UniqueViolationError as exc:
        raise ApiConnectionSlugTakenError from exc
    log.info("api_connection_created", space_id=str(space_id), mode=auth_mode)
    return ApiConnection.from_row(row)


async def db_update_api_connection(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    label: str,
    base_url: str,
    auth_mode: str,
    auth: dict[str, Any],
    secret_slug: str | None,
    status: str,
    error_code: str | None,
) -> ApiConnection | None:
    """Modifie la connexion de l'espace, déjà vérifiée par l'appelant. Le slug est figé
    (les imports le citent)."""
    row = await conn.fetchrow(
        "UPDATE api_connections SET label = $3, base_url = $4, auth_mode = $5, auth = $6, "
        "secret_slug = $7, last_status = $8, last_error_code = $9, last_checked_at = $10, "
        "updated_at = now() WHERE id = $1 AND space_id = $2 RETURNING *",
        connection_id,
        space_id,
        label,
        base_url,
        auth_mode,
        auth,
        secret_slug,
        status,
        error_code,
        datetime.now(UTC),
    )
    return ApiConnection.from_row(row) if row is not None else None


async def db_set_api_status(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    status: str,
    error_code: str | None,
) -> None:
    """L'état du dernier test de la connexion."""
    await conn.execute(
        "UPDATE api_connections SET last_status = $3, last_error_code = $4, "
        "last_checked_at = $5 WHERE id = $1 AND space_id = $2",
        connection_id,
        space_id,
        status,
        error_code,
        datetime.now(UTC),
    )


async def db_delete_api_connection(
    conn: asyncpg.Connection, space_id: uuid.UUID, connection_id: uuid.UUID
) -> bool:
    """Supprime la connexion de l'espace, puis son secret : il ne servait qu'à elle. False
    si l'espace n'a pas cette connexion. À appeler dans une transaction."""
    row = await conn.fetchrow(
        "DELETE FROM api_connections WHERE id = $1 AND space_id = $2 RETURNING secret_slug",
        connection_id,
        space_id,
    )
    if row is None:
        return False
    if row["secret_slug"]:
        await conn.execute(
            "DELETE FROM secrets WHERE space_id = $1 AND slug = $2", space_id, row["secret_slug"]
        )
    log.info("api_connection_deleted", space_id=str(space_id))
    return True


async def db_delete_space_secret(conn: asyncpg.Connection, space_id: uuid.UUID, slug: str) -> None:
    """Supprime un secret de connexion de l'espace devenu inutile (mode passé à « aucune
    authentification »). À appeler après que la connexion a cessé de le désigner."""
    await conn.execute("DELETE FROM secrets WHERE space_id = $1 AND slug = $2", space_id, slug)
