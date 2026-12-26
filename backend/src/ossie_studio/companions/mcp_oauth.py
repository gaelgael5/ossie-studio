"""Accès OAuth d'une personne à un MCP supplémentaire (ticket e1c4c9ae).

« Se connecter » : au lieu de saisir un jeton, la personne s'identifie chez l'éditeur du
MCP, et le serveur obtient pour elle un jeton d'accès (et de quoi le renouveler). Le
parcours est celui de la spécification MCP (autorisation OAuth 2.1) :

1. **découverte** — le MCP dit où est décrite sa protection (RFC 9728 : en-tête
   `WWW-Authenticate` de son refus, ou adresses « well-known »), cette description nomme
   le serveur d'autorisation, dont on lit les métadonnées (RFC 8414) ;
2. **départ** — on envoie le navigateur chez le serveur d'autorisation, avec un état à
   usage unique lié à la personne, un défi PKCE (S256) et la ressource visée (RFC 8707) ;
3. **retour** — sur l'adresse de retour fixe d'Ossie-studio, on consomme l'état, on
   vérifie l'émetteur (RFC 9207) et on échange le code contre les jetons ;
4. **rangement** — les jetons deviennent un secret de la catégorie `mcp_oauth` dont la
   personne est propriétaire, créé par le serveur, branché sur ce MCP ;
5. **renouvellement** — à l'usage, quand le jeton d'accès est échu.

Garde-fous :

- tous les appels sortants passent par `mcp_net.outbound_client` : HTTPS seulement,
  adresses privées, locales et de métadonnées refusées après résolution du nom, aucune
  redirection suivie, délais courts, réponses bornées. Les adresses lues dans les
  métadonnées d'un serveur sont des adresses « saisies par un tiers » comme les autres ;
- **émetteur** : celui des métadonnées doit être celui que le MCP a nommé ; **ressource** :
  celle que le MCP déclare doit couvrir son URL — sinon le parcours s'arrête ;
- PKCE obligatoire : un serveur d'autorisation qui n'annonce pas S256 est refusé ;
- l'**état** n'est gardé que haché, avec ce qu'il faut pour finir le parcours, chiffré ;
  il est consommé au premier retour, quel qu'en soit le résultat, et ne vaut que pour la
  personne qui l'a ouvert ;
- le secret de l'application (réglé par l'administrateur, ou obtenu par l'enregistrement
  automatique) ne part que vers le point d'échange **redécouvert** depuis l'URL du MCP —
  jamais vers une adresse qu'un secret de la personne contiendrait ;
- aucun jeton, code, état ni vérificateur n'est journalisé ni rendu au navigateur.

L'application : celle que l'administrateur a saisie sur la fiche du MCP (identifiant, et
secret s'il y en a un), sinon l'enregistrement automatique (RFC 7591) en client public.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import re
import secrets as random
import time
import uuid
import weakref
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import asyncpg
import httpx2
import structlog
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    get_client_metadata_scopes,
    issuers_match,
)
from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url
from mcp.types import LATEST_PROTOCOL_VERSION
from pydantic import ValidationError

from ossie_studio.audit.service import CREATED, UPDATED, audited
from ossie_studio.companions.mcp_access import (
    EXPIRED,
    MISSING,
    READY,
    RENEWABLE,
    Access,
    OAuthGrant,
    parse_grant,
    probe,
)
from ossie_studio.companions.mcp_catalog import (
    CHECK_EXPIRED,
    CHECK_REFUSED,
    CHECK_UNREACHABLE,
    GLOBAL,
    INDIVIDUAL,
    OAUTH_CATEGORY,
    TOKEN_FORM,
    VALIDATED,
    Activation,
    McpServer,
    db_get_activation,
    db_get_server,
    db_set_access,
)
from ossie_studio.companions.mcp_client import list_tools
from ossie_studio.companions.mcp_global import store_global_grant
from ossie_studio.companions.mcp_net import Observation, host_of, outbound_client
from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.models import User
from ossie_studio.secretstore.service import (
    SecretNotFoundError,
    SecretSlugTakenError,
    db_create_secret,
    db_get_owned_secret,
    db_get_secret,
    db_replace_secret_value,
)

log = structlog.get_logger(__name__)

CALLBACK_PATH = "/api/companion-mcp/oauth/callback"
# Durée de vie d'un parcours ouvert : le temps de s'identifier chez l'éditeur.
FLOW_TTL = timedelta(minutes=10)
METADATA_MAX_BYTES = 256 * 1024
TOKEN_MAX_BYTES = 64 * 1024
URL_MAX = 2000
REQUEST_TIMEOUT = 12.0
# Les métadonnées d'un serveur, gardées un moment pour les renouvellements (un parcours
# « Se connecter » les relit toujours).
DISCOVERY_TTL = 600.0
DISCOVERY_CACHE_MAX = 256
# En cours de session : pas plus d'un renouvellement par MCP dans cet intervalle.
RENEW_PAUSE = 20.0
CLIENT_NAME = "Ossie-studio"
CLIENT_SECRET_CATEGORY = "mcp_oauth_client"  # noqa: S105 — nom d'une catégorie
CLIENT_ID_FORM = re.compile(r"^[\x21-\x7e]{1,300}$")
_REGISTERED_ID = re.compile(r"^[\x20-\x7e]{1,2000}$")

BASIC = "client_secret_basic"
POST = "client_secret_post"
PUBLIC = "none"

# Où le retour ramène la personne : jamais une adresse libre.
RETURN_PERSONALIZATION = "personalization"
RETURN_ADMIN = "admin"
RETURNS = (RETURN_PERSONALIZATION, RETURN_ADMIN)

# Refus rendus à l'écran.
UNSUPPORTED = "companion_mcp_oauth_unsupported"
METADATA_INVALID = "companion_mcp_oauth_metadata_invalid"
CLIENT_REQUIRED = "companion_mcp_oauth_client_required"
REGISTRATION_FAILED = "companion_mcp_oauth_registration_failed"
DENIED = "companion_mcp_oauth_denied"
STATE_INVALID = "companion_mcp_oauth_state"
FAILED = "companion_mcp_oauth_failed"
PRIVATE = "companion_mcp_url_private"
UNREACHABLE = "companion_mcp_unreachable"
NOT_FOUND = "companion_mcp_not_found"

Acquire = Callable[[], AbstractAsyncContextManager[Any]]


class OAuthError(Exception):
    """Le parcours s'arrête ; `code` est le refus à montrer, `return_to` la page où
    ramener la personne quand le parcours l'avait déjà dit."""

    def __init__(self, code: str, return_to: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.return_to = return_to


# --- Appels sortants ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Reply:
    # « answered » : une réponse est arrivée ; « blocked » : adresse refusée par la
    # garde ; « unreachable » : pas de réponse.
    outcome: str
    status: int = 0
    body: bytes = b""


def _https(url: str) -> bool:
    """Une adresse lue dans des métadonnées : HTTPS, avec un hôte, sans identifiants."""
    if not url or len(url) > URL_MAX or re.search(r"[\x00-\x20\x7f]", url):
        return False
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
        )
    except ValueError:
        return False


async def _send(
    method: str,
    url: str,
    *,
    form: Mapping[str, str] | None = None,
    json_body: Any = None,
    headers: Mapping[str, str] | None = None,
    max_bytes: int = METADATA_MAX_BYTES,
) -> _Reply:
    """Une requête vers une adresse donnée par un tiers. Ne lève pas ; ne journalise que
    l'hôte et la nature de l'échec."""
    if not _https(url):
        return _Reply("blocked")
    observation = Observation()
    try:
        async with (
            asyncio.timeout(REQUEST_TIMEOUT),
            outbound_client(observation, max_bytes=max_bytes) as client,
        ):
            response = await client.request(
                method,
                url,
                data=form,
                json=json_body,
                headers={"Accept": "application/json", **(headers or {})},
            )
            return _Reply("answered", response.status_code, response.content)
    except (httpx2.HTTPError, httpx2.InvalidURL, TimeoutError, OSError) as exc:
        log.info("companion_mcp_oauth_request_failed", host=host_of(url), error=type(exc).__name__)
        return _Reply("blocked" if observation.blocked else "unreachable")


def _json_object(body: bytes) -> dict[str, Any] | None:
    try:
        parsed = json.loads(body)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


# --- Découverte -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Endpoints:
    """Ce que la découverte a établi pour un MCP."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    # La ressource à nommer dans les demandes (RFC 8707).
    resource: str
    scope: str | None
    # Façons de s'authentifier au point d'échange ; None : non annoncées.
    auth_methods: tuple[str, ...] | None
    # Le serveur d'autorisation promet de dire qui il est au retour (RFC 9207).
    iss_supported: bool


@dataclass
class _Trouble:
    blocked: bool = False
    unreachable: bool = False

    def note(self, reply: _Reply) -> None:
        self.blocked = self.blocked or reply.outcome == "blocked"
        self.unreachable = self.unreachable or reply.outcome == "unreachable"


_DISCOVERED: dict[str, tuple[float, Endpoints]] = {}


def forget_discoveries() -> None:
    _DISCOVERED.clear()


def _www_field(header: str, name: str) -> str | None:
    """Un paramètre de l'en-tête `WWW-Authenticate` (entre guillemets ou non)."""
    match = re.search(rf'(?:^|[\s,]){name}=(?:"([^"]*)"|([^\s,]+))', header)
    if match is None:
        return None
    return match.group(1) or match.group(2) or None


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


_METADATA_HEADERS = {"MCP-Protocol-Version": LATEST_PROTOCOL_VERSION}


async def _protected_resource(
    server_url: str, hint: str | None, trouble: _Trouble
) -> ProtectedResourceMetadata | None:
    """La description de la protection du MCP (RFC 9728) : l'adresse que son refus a
    donnée, puis les adresses « well-known ». None : il n'en publie pas."""
    for url in build_protected_resource_metadata_discovery_urls(hint, server_url):
        reply = await _send("GET", url, headers=_METADATA_HEADERS)
        trouble.note(reply)
        if reply.outcome != "answered" or reply.status != 200:
            continue
        try:
            return ProtectedResourceMetadata.model_validate_json(reply.body)
        except ValidationError:
            continue
    return None


async def _authorization_server(
    issuer: str | None, server_url: str, trouble: _Trouble
) -> OAuthMetadata | None:
    """Les métadonnées du serveur d'autorisation (RFC 8414, ou OpenID Connect)."""
    for url in build_oauth_authorization_server_metadata_discovery_urls(issuer, server_url):
        reply = await _send("GET", url, headers=_METADATA_HEADERS)
        trouble.note(reply)
        if reply.outcome != "answered":
            continue
        if reply.status >= 500:
            trouble.unreachable = True
            return None
        if reply.status != 200:
            continue
        try:
            return OAuthMetadata.model_validate_json(reply.body)
        except ValidationError:
            continue
    return None


async def discover(server_url: str, *, cached: bool = False) -> Endpoints:
    """Où et comment obtenir un accès à ce MCP. Lève `OAuthError`."""
    if cached:
        known = _DISCOVERED.get(server_url)
        if known is not None and known[0] > time.monotonic():
            return known[1]
    # Sans accès : le refus du MCP dit où trouver la description de sa protection.
    listing = await list_tools(server_url, None, first_page_only=True, max_seconds=REQUEST_TIMEOUT)
    if listing.outcome == "blocked":
        raise OAuthError(PRIVATE)
    if listing.outcome == "unreachable":
        raise OAuthError(UNREACHABLE)
    trouble = _Trouble()
    hint = _www_field(listing.www_authenticate, "resource_metadata")
    protected = await _protected_resource(server_url, hint, trouble)
    resource = resource_url_from_server_url(server_url)
    issuer_hint: str | None = None
    if protected is not None:
        declared = str(protected.resource)
        # La ressource déclarée doit être ce MCP (ou le couvrir) : sinon le jeton
        # serait demandé pour autre chose que lui.
        if not check_resource_allowed(requested_resource=resource, configured_resource=declared):
            log.warning("companion_mcp_oauth_resource_mismatch", host=host_of(server_url))
            raise OAuthError(METADATA_INVALID)
        resource = declared
        issuer_hint = str(protected.authorization_servers[0])
    metadata = await _authorization_server(issuer_hint, server_url, trouble)
    if metadata is None:
        if trouble.blocked:
            raise OAuthError(PRIVATE)
        raise OAuthError(UNREACHABLE if trouble.unreachable else UNSUPPORTED)
    # L'émetteur des métadonnées doit être celui que le MCP a nommé (RFC 8414 §3.3) ;
    # sans description de la protection, celui de l'origine du MCP.
    issuer = str(metadata.issuer)
    if not issuers_match(issuer, issuer_hint or _origin(server_url)):
        log.warning("companion_mcp_oauth_issuer_mismatch", host=host_of(server_url))
        raise OAuthError(METADATA_INVALID)
    authorization, token = str(metadata.authorization_endpoint), str(metadata.token_endpoint)
    registration = str(metadata.registration_endpoint) if metadata.registration_endpoint else None
    if not _https(authorization) or not _https(token):
        raise OAuthError(UNSUPPORTED)
    if "S256" not in (metadata.code_challenge_methods_supported or []):
        # Sans PKCE annoncé, on ne part pas (spécification MCP).
        raise OAuthError(UNSUPPORTED)
    if "code" not in metadata.response_types_supported:
        raise OAuthError(UNSUPPORTED)
    grants = metadata.grant_types_supported
    if grants is not None and "authorization_code" not in grants:
        raise OAuthError(UNSUPPORTED)
    methods = metadata.token_endpoint_auth_methods_supported
    found = Endpoints(
        issuer=issuer,
        authorization_endpoint=authorization,
        token_endpoint=token,
        registration_endpoint=registration if registration and _https(registration) else None,
        resource=resource,
        scope=get_client_metadata_scopes(
            _www_field(listing.www_authenticate, "scope"),
            protected,
            metadata,
            ["authorization_code", "refresh_token"],
        ),
        auth_methods=tuple(methods) if methods is not None else None,
        iss_supported=metadata.authorization_response_iss_parameter_supported is True,
    )
    if len(_DISCOVERED) >= DISCOVERY_CACHE_MAX:
        _DISCOVERED.clear()
    _DISCOVERED[server_url] = (time.monotonic() + DISCOVERY_TTL, found)
    return found


# --- L'application (le « client » OAuth) ------------------------------------------------------


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    # Comment le secret est présenté au point d'échange ; `none` : client public.
    method: str = PUBLIC
    secret: SecretValue | None = field(default=None, repr=False)


def _secret_method(methods: tuple[str, ...] | None, wanted: object = None) -> str:
    if wanted in (BASIC, POST):
        return str(wanted)
    if methods is None or BASIC in methods:
        return BASIC
    return POST if POST in methods else BASIC


async def _registration(
    conn: asyncpg.Connection, crypto: CryptoService, server_id: uuid.UUID
) -> dict[str, Any] | None:
    """L'enregistrement automatique obtenu auparavant pour ce MCP, s'il y en a un."""
    blob: bytes | None = await conn.fetchval(
        "SELECT oauth_registration FROM companion_mcp_servers WHERE id = $1", server_id
    )
    if blob is None:
        return None
    try:
        return _json_object(crypto.decrypt(blob).reveal().encode())
    except DecryptionFailedError:
        log.warning("companion_mcp_oauth_registration_unreadable", server_id=str(server_id))
        return None


async def _register(endpoints: Endpoints, redirect_uri: str) -> dict[str, Any]:
    """Enregistrement automatique (RFC 7591) : un client public, à cette seule adresse
    de retour."""
    assert endpoints.registration_endpoint is not None
    wanted: dict[str, Any] = {
        "client_name": CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": PUBLIC,
        "application_type": "web",
    }
    if endpoints.scope:
        wanted["scope"] = endpoints.scope
    reply = await _send(
        "POST", endpoints.registration_endpoint, json_body=wanted, max_bytes=TOKEN_MAX_BYTES
    )
    answer = _json_object(reply.body) if reply.status in (200, 201) else None
    client_id = (answer or {}).get("client_id")
    if answer is None or not isinstance(client_id, str) or not _REGISTERED_ID.fullmatch(client_id):
        log.info("companion_mcp_oauth_registration_failed", status=reply.status)
        raise OAuthError(REGISTRATION_FAILED)
    secret = answer.get("client_secret")
    if not isinstance(secret, str) or not TOKEN_FORM.fullmatch(secret):
        secret = None
    return {
        "v": 1,
        "issuer": endpoints.issuer,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": secret,
        "method": (
            _secret_method(endpoints.auth_methods, answer.get("token_endpoint_auth_method"))
            if secret
            else PUBLIC
        ),
    }


async def resolve_client(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    server: McpServer,
    endpoints: Endpoints,
    redirect_uri: str | None,
    *,
    register: bool,
) -> OAuthClient:
    """L'application au nom de laquelle Ossie-studio parle au serveur d'autorisation :
    celle de l'administrateur si elle est réglée, sinon l'enregistrement automatique
    (`register` : le faire s'il manque ; `redirect_uri` nul : ne pas le recontrôler)."""
    if server.oauth_client_id:
        secret: SecretValue | None = None
        if server.oauth_secret_slug:
            stored = await db_get_secret(conn, server.oauth_secret_slug)
            # Le secret de l'application est un secret de l'administrateur, de sa
            # catégorie : jamais celui d'une personne, jamais un autre genre de secret.
            if (
                stored is None
                or stored.owner_id is not None
                or stored.category != CLIENT_SECRET_CATEGORY
            ):
                raise OAuthError(CLIENT_REQUIRED)
            try:
                secret = crypto.decrypt(stored.value_encrypted)
            except DecryptionFailedError:
                raise OAuthError(CLIENT_REQUIRED) from None
        method = _secret_method(endpoints.auth_methods) if secret is not None else PUBLIC
        return OAuthClient(server.oauth_client_id, method, secret)
    known = await _registration(conn, crypto, server.id)
    if (
        known is not None
        and isinstance(known.get("client_id"), str)
        and issuers_match(str(known.get("issuer")), endpoints.issuer)
        and (redirect_uri is None or known.get("redirect_uri") == redirect_uri)
    ):
        secret_text = known.get("client_secret")
        return OAuthClient(
            known["client_id"],
            str(known.get("method") or PUBLIC) if secret_text else PUBLIC,
            SecretValue(secret_text) if isinstance(secret_text, str) and secret_text else None,
        )
    if not register or redirect_uri is None or endpoints.registration_endpoint is None:
        raise OAuthError(CLIENT_REQUIRED)
    fresh = await _register(endpoints, redirect_uri)
    # Rangé chiffré sur la fiche du MCP ; sans effet si l'administrateur vient de régler
    # sa propre application.
    await conn.execute(
        "UPDATE companion_mcp_servers SET oauth_registration = $2, updated_at = now() "
        "WHERE id = $1 AND oauth_client_id = ''",
        server.id,
        crypto.encrypt(SecretValue(json.dumps(fresh))),
    )
    log.info("companion_mcp_oauth_registered", server=server.session_name)
    return OAuthClient(
        fresh["client_id"],
        fresh["method"],
        SecretValue(fresh["client_secret"]) if fresh["client_secret"] else None,
    )


# --- Départ ---------------------------------------------------------------------------------


def _hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def start(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user_id: uuid.UUID,
    server: McpServer,
    redirect_uri: str,
    return_to: str,
    target: str = INDIVIDUAL,
) -> str:
    """Ouvre un parcours pour cette personne et ce MCP ; rend l'adresse du serveur
    d'autorisation où envoyer son navigateur. Lève `OAuthError`.

    `target` : l'accès que le parcours remplira — celui de la personne, ou l'accès global
    du MCP (ticket 21ea221f : l'administrateur s'identifie avec le compte qu'il a choisi,
    en général un compte de service). Le même parcours sert aux deux ; seul le rangement
    final diffère. La cible est gardée dans le parcours chiffré, jamais relue dans la
    demande de retour."""
    endpoints = await discover(server.url)
    client = await resolve_client(conn, crypto, server, endpoints, redirect_uri, register=True)
    state = random.token_urlsafe(32)
    verifier = random.token_urlsafe(64)
    flow = {
        "v": 1,
        "verifier": verifier,
        "issuer": endpoints.issuer,
        "token_endpoint": endpoints.token_endpoint,
        "resource": endpoints.resource,
        "scope": endpoints.scope,
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "iss_supported": endpoints.iss_supported,
        "auth_methods": list(endpoints.auth_methods)
        if endpoints.auth_methods is not None
        else None,
        "return_to": return_to if return_to in RETURNS else RETURN_PERSONALIZATION,
        "target": GLOBAL if target == GLOBAL else INDIVIDUAL,
    }
    async with conn.transaction():
        # Les parcours échus, et le précédent de cette personne sur ce MCP : un seul
        # parcours ouvert à la fois.
        await conn.execute(
            "DELETE FROM companion_mcp_oauth_flows "
            "WHERE expires_at < now() OR (user_id = $1 AND server_id = $2)",
            user_id,
            server.id,
        )
        await conn.execute(
            "INSERT INTO companion_mcp_oauth_flows "
            "(state_hash, user_id, server_id, flow, expires_at) VALUES ($1, $2, $3, $4, $5)",
            _hash(state),
            user_id,
            server.id,
            crypto.encrypt(SecretValue(json.dumps(flow))),
            datetime.now(UTC) + FLOW_TTL,
        )
    query = {
        "response_type": "code",
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
        "resource": endpoints.resource,
    }
    if endpoints.scope:
        query["scope"] = endpoints.scope
    separator = "&" if urlsplit(endpoints.authorization_endpoint).query else "?"
    log.info("companion_mcp_oauth_started", server=server.session_name)
    return f"{endpoints.authorization_endpoint}{separator}{urlencode(query)}"


# --- Échange et renouvellement --------------------------------------------------------------


async def _token(
    endpoint: str, form: Mapping[str, str], client: OAuthClient
) -> tuple[str, dict[str, Any] | None]:
    """Demande au point d'échange. Rend (« ok », réponse), ou (« rejected » | « refused »
    | « invalid » | « blocked » | « unreachable », None).

    « rejected » : le serveur d'autorisation dit que l'autorisation présentée (code ou
    jeton de renouvellement) n'est plus valable (`invalid_grant`, RFC 6749 §5.2).
    « refused » : toute autre réponse 4xx (limite de débit, délai, application refusée,
    page d'un pare-feu…), qui ne dit rien du jeton présenté."""
    data = dict(form)
    headers: dict[str, str] = {}
    if client.secret is not None and client.method == BASIC:
        pair = f"{quote(client.client_id, safe='')}:{quote(client.secret.reveal(), safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode("ascii")
    else:
        data["client_id"] = client.client_id
        if client.secret is not None:
            data["client_secret"] = client.secret.reveal()
    reply = await _send("POST", endpoint, form=data, headers=headers, max_bytes=TOKEN_MAX_BYTES)
    if reply.outcome != "answered":
        return reply.outcome, None
    if reply.status != 200:
        refusal = (_json_object(reply.body) or {}).get("error")
        log.info(
            "companion_mcp_oauth_token_refused",
            host=host_of(endpoint),
            status=reply.status,
            # Le code d'erreur OAuth seulement, borné : jamais la description libre.
            error=re.sub(r"[^a-z_]", "", str(refusal))[:40] if isinstance(refusal, str) else "",
        )
        if not 400 <= reply.status < 500:
            return "unreachable", None
        return ("rejected" if refusal == "invalid_grant" else "refused"), None
    answer = _json_object(reply.body)
    return ("ok", answer) if answer is not None else ("invalid", None)


def _grant(
    answer: Mapping[str, Any],
    *,
    server_id: uuid.UUID,
    issuer: str,
    client_id: str,
    scope: str | None,
    previous: OAuthGrant | None = None,
) -> OAuthGrant | None:
    """La connexion que décrit une réponse du point d'échange ; None si elle est
    inutilisable (jeton absent, d'un autre type que Bearer, ou qui n'a pas sa place dans
    un en-tête HTTP)."""
    access, kind = answer.get("access_token"), answer.get("token_type")
    if not isinstance(access, str) or not TOKEN_FORM.fullmatch(access):
        return None
    if not isinstance(kind, str) or kind.lower() != "bearer":
        return None
    refresh = answer.get("refresh_token")
    if not isinstance(refresh, str) or not TOKEN_FORM.fullmatch(refresh):
        # Aucun nouveau jeton de renouvellement : l'ancien reste valable (RFC 6749 §6).
        refresh = previous.refresh_token if previous is not None else None
    lifetime = answer.get("expires_in")
    expires_at: float | None = None
    if isinstance(lifetime, str) and lifetime.isdigit():
        lifetime = int(lifetime)
    if isinstance(lifetime, int | float) and not isinstance(lifetime, bool) and lifetime > 0:
        expires_at = time.time() + float(lifetime)
    granted = answer.get("scope")
    return OAuthGrant(
        server_id=server_id,
        issuer=issuer,
        client_id=client_id,
        access_token=access,
        refresh_token=refresh,
        expires_at=expires_at,
        scope=granted if isinstance(granted, str) else scope,
    )


@dataclass(frozen=True)
class Finished:
    server: McpServer
    return_to: str
    secret_slug: str
    grant: OAuthGrant = field(repr=False)
    # `global` : l'accès global du MCP a été rempli (ticket 21ea221f).
    target: str = INDIVIDUAL


async def finish(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    redirect_uri: str,
    *,
    state: str,
    code: str,
    iss: str | None,
    error: str,
    may_global: bool = False,
) -> Finished:
    """Le retour du serveur d'autorisation : consomme l'état, vérifie, échange le code,
    range les jetons comme un secret de la personne et le branche sur le MCP — ou, pour
    un parcours ouvert sur l'accès global, comme l'accès global du MCP. `may_global` :
    la personne administre encore les compagnons, relu au retour par la route."""
    if not state:
        raise OAuthError(STATE_INVALID)
    # Usage unique : l'état est consommé dès qu'il est présenté, quoi qu'il arrive.
    row = await conn.fetchrow(
        "DELETE FROM companion_mcp_oauth_flows WHERE state_hash = $1 "
        "RETURNING user_id, server_id, flow, expires_at",
        _hash(state),
    )
    if row is None or row["user_id"] != user.id or row["expires_at"] <= datetime.now(UTC):
        # Inconnu, déjà utilisé, échu, ou ouvert par quelqu'un d'autre : même réponse.
        raise OAuthError(STATE_INVALID)
    try:
        flow = _json_object(crypto.decrypt(row["flow"]).reveal().encode())
    except DecryptionFailedError:
        flow = None
    if flow is None or flow.get("v") != 1 or flow.get("redirect_uri") != redirect_uri:
        raise OAuthError(STATE_INVALID)
    return_to = str(flow.get("return_to"))
    try:
        return await _exchange(
            conn, crypto, user, row["server_id"], flow, code, iss, error, may_global
        )
    except OAuthError as exc:
        raise OAuthError(exc.code, return_to) from None


async def _exchange(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    server_id: uuid.UUID,
    flow: Mapping[str, Any],
    code: str,
    iss: str | None,
    error: str,
    may_global: bool = False,
) -> Finished:
    issuer = str(flow["issuer"])
    target = GLOBAL if flow.get("target") == GLOBAL else INDIVIDUAL
    if target == GLOBAL and not may_global:
        # Le droit d'administrer a pu être retiré pendant le parcours : rien n'est
        # échangé, l'accès global ne change pas (le code reçu n'est jamais utilisé).
        log.warning("companion_mcp_oauth_global_refused")
        raise OAuthError(STATE_INVALID)
    # RFC 9207 : si le serveur d'autorisation dit qui il est, ce doit être celui à qui
    # la personne a été envoyée ; s'il a promis de le dire, il doit le dire.
    if iss is not None and iss != issuer and not issuers_match(iss, issuer):
        log.warning("companion_mcp_oauth_iss_mismatch")
        raise OAuthError(METADATA_INVALID)
    if iss is None and flow.get("iss_supported") is True:
        raise OAuthError(METADATA_INVALID)
    if error or not code:
        log.info("companion_mcp_oauth_denied", reason=re.sub(r"[^a-z_]", "", error)[:40])
        raise OAuthError(DENIED)
    activation = await db_get_activation(conn, user.id, server_id)
    if activation is None or activation.server.status != VALIDATED:
        # Retiré du catalogue pendant le parcours.
        raise OAuthError(NOT_FOUND)
    server = activation.server
    methods = flow.get("auth_methods")
    # Tout vient du parcours ouvert au départ (gardé chiffré côté serveur) : rien n'est
    # relu dans la demande de retour.
    endpoints = Endpoints(
        issuer=issuer,
        authorization_endpoint="",
        token_endpoint=str(flow["token_endpoint"]),
        registration_endpoint=None,
        resource=str(flow["resource"]),
        scope=flow.get("scope") if isinstance(flow.get("scope"), str) else None,
        auth_methods=tuple(str(m) for m in methods) if isinstance(methods, list) else None,
        iss_supported=False,
    )
    redirect_uri = str(flow["redirect_uri"])
    client = await resolve_client(conn, crypto, server, endpoints, redirect_uri, register=False)
    if client.client_id != flow.get("client_id"):
        # L'application a changé pendant le parcours : il faut le reprendre.
        raise OAuthError(STATE_INVALID)
    outcome, answer = await _token(
        endpoints.token_endpoint,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": str(flow["verifier"]),
            "resource": endpoints.resource,
        },
        client,
    )
    if outcome == "blocked":
        raise OAuthError(PRIVATE)
    if outcome == "unreachable":
        raise OAuthError(UNREACHABLE)
    grant = (
        _grant(
            answer,
            server_id=server.id,
            issuer=issuer,
            client_id=client.client_id,
            scope=endpoints.scope,
        )
        if answer is not None
        else None
    )
    if grant is None:
        raise OAuthError(FAILED)
    if target == GLOBAL:
        slug = await store_global_grant(conn, crypto, user, server, grant)
    else:
        slug = await _store(conn, crypto, user, activation, grant)
    log.info("companion_mcp_oauth_connected", server=server.session_name, target=target)
    return Finished(server, str(flow.get("return_to")), slug, grant, target)


async def _store(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    activation: Activation,
    grant: OAuthGrant,
) -> str:
    """Range la connexion comme un secret dont la personne est propriétaire, créé par le
    serveur, et le branche sur le MCP ; rend son slug. Une reconnexion remplace la valeur
    du même secret. Secret et branchement vont ensemble : si le MCP a quitté le catalogue
    entre-temps, rien n'est gardé."""
    server = activation.server
    encrypted = crypto.encrypt(grant.dump())
    current = (
        await db_get_owned_secret(conn, activation.secret_slug, user.id)
        if activation.secret_slug is not None
        else None
    )
    if current is not None and current.category == OAUTH_CATEGORY:
        detail = {"change": "value_replaced", "personal": True}
        async with audited(conn, user, UPDATED, "secret", current.slug, current.label, detail):
            await db_replace_secret_value(conn, current.slug, encrypted, user.id)
            if not await db_set_access(conn, user.id, server.id, current.slug):
                raise OAuthError(NOT_FOUND)
        return current.slug
    label = f"{server.label} (OAuth MCP)"
    for _ in range(5):
        slug = f"mcp-oauth-{server.session_name[1:]}-{random.token_hex(3)}"
        try:
            detail = {"category": OAUTH_CATEGORY, "personal": True}
            async with audited(conn, user, CREATED, "secret", slug, label, detail):
                await db_create_secret(conn, slug, label, OAUTH_CATEGORY, encrypted, user.id)
                if not await db_set_access(conn, user.id, server.id, slug):
                    raise OAuthError(NOT_FOUND)
            return slug
        except SecretSlugTakenError:
            continue
    raise OAuthError(FAILED)


_LOCKS: weakref.WeakValueDictionary[tuple[uuid.UUID | None, uuid.UUID], asyncio.Lock] = (
    weakref.WeakValueDictionary()
)


def using(conn: asyncpg.Connection) -> Acquire:
    """Pour `renew` depuis une route : la connexion de la requête, déjà tenue."""

    @asynccontextmanager
    async def same() -> Any:
        yield conn

    return same


async def renew(
    acquire: Acquire,
    crypto: CryptoService,
    user_id: uuid.UUID | None,
    server: McpServer,
    secret_slug: str,
    *,
    stale: SecretValue | None = None,
) -> tuple[Access, str]:
    """Renouvelle la connexion OAuth de la personne à ce MCP si elle est échue (ou si le
    jeton `stale`, que le serveur vient de refuser, est toujours celui du secret).

    Rend l'accès à utiliser et, s'il n'est pas utilisable, le résultat à noter :
    `expired` (il faut se reconnecter) ou `unreachable` (panne passagère). Ne lève pas.
    Une seule demande à la fois par personne et par MCP : un jeton de renouvellement ne
    sert souvent qu'une fois.

    `user_id` est le **propriétaire** du secret : None pour l'accès global d'un MCP
    (ticket 21ea221f), secret sans propriétaire. Le verrou est alors `(None, MCP)`,
    partagé par toutes les personnes qui ouvrent une session en même temps : avec un
    verrou par personne, deux ouvertures dépenseraient le même jeton de renouvellement à
    usage unique, et la perdante l'effacerait pour tout le monde."""
    lock = _LOCKS.setdefault((user_id, server.id), asyncio.Lock())
    async with lock:
        try:
            return await _renew(acquire, crypto, user_id, server, secret_slug, stale)
        except (OAuthError, SecretNotFoundError, asyncpg.PostgresError) as exc:
            log.info(
                "companion_mcp_oauth_renew_failed",
                server=server.session_name,
                error=exc.code if isinstance(exc, OAuthError) else type(exc).__name__,
            )
            passing = isinstance(exc, OAuthError) and exc.code in (PRIVATE, UNREACHABLE)
            return Access(RENEWABLE, kind="oauth"), CHECK_UNREACHABLE if passing else CHECK_EXPIRED


async def _renew(
    acquire: Acquire,
    crypto: CryptoService,
    user_id: uuid.UUID | None,
    server: McpServer,
    secret_slug: str,
    stale: SecretValue | None,
) -> tuple[Access, str]:
    async with acquire() as conn:
        secret = await db_get_owned_secret(conn, secret_slug, user_id)
    if secret is None or secret.category != OAUTH_CATEGORY:
        return Access(MISSING), ""
    try:
        grant = parse_grant(crypto.decrypt(secret.value_encrypted))
    except DecryptionFailedError:
        grant = None
    if grant is None or grant.server_id != server.id:
        return Access(MISSING), ""
    refused = stale is not None and SecretValue(grant.access_token) == stale
    if not grant.expired and not refused:
        # Encore bon — ou renouvelé entre-temps par une autre ouverture de session.
        token = SecretValue(grant.access_token)
        return Access(READY, kind="oauth", secret=secret, token=token, grant=grant), ""
    if not grant.refresh_token:
        return Access(EXPIRED, kind="oauth", secret=secret, grant=grant), CHECK_EXPIRED
    # Le point d'échange est redécouvert depuis l'URL du MCP, jamais lu dans le secret.
    endpoints = await discover(server.url, cached=True)
    if not issuers_match(grant.issuer, endpoints.issuer):
        raise OAuthError(METADATA_INVALID)
    async with acquire() as conn:
        client = await resolve_client(conn, crypto, server, endpoints, None, register=False)
    if client.client_id != grant.client_id:
        # L'application a changé : ce jeton de renouvellement n'est plus le sien.
        raise OAuthError(CLIENT_REQUIRED)
    outcome, answer = await _token(
        endpoints.token_endpoint,
        {
            "grant_type": "refresh_token",
            "refresh_token": grant.refresh_token,
            "resource": endpoints.resource,
        },
        client,
    )
    if outcome in ("blocked", "unreachable", "refused"):
        # Rien ne dit que le jeton de renouvellement est perdu (limite de débit, délai,
        # pare-feu…) : il est gardé, et retenté à l'ouverture suivante.
        raise OAuthError(UNREACHABLE)
    renewed = (
        _grant(
            answer,
            server_id=server.id,
            issuer=grant.issuer,
            client_id=grant.client_id,
            scope=grant.scope,
            previous=grant,
        )
        if answer is not None
        else None
    )
    async with acquire() as conn:
        if renewed is None:
            if outcome == "rejected":
                # Le serveur d'autorisation dit que ce jeton n'est plus valable
                # (`invalid_grant`) : inutile de le rejouer à chaque ouverture. La
                # personne devra se reconnecter.
                dead = dataclasses.replace(grant, refresh_token=None)
                await db_replace_secret_value(
                    conn, secret_slug, crypto.encrypt(dead.dump()), user_id
                )
            return Access(EXPIRED, kind="oauth", secret=secret, grant=grant), CHECK_EXPIRED
        await db_replace_secret_value(conn, secret_slug, crypto.encrypt(renewed.dump()), user_id)
    log.info("companion_mcp_oauth_renewed", server=server.session_name)
    token = SecretValue(renewed.access_token)
    return Access(READY, kind="oauth", secret=secret, token=token, grant=renewed), ""


async def checked_access(
    acquire: Acquire,
    crypto: CryptoService,
    user_id: uuid.UUID | None,
    server: McpServer,
    access: Access,
    *,
    max_seconds: float,
) -> tuple[Access, str]:
    """L'accès prêt à servir, et ce que le MCP en dit maintenant (le résultat à noter ;
    '' : rien n'a été demandé au serveur, l'accès n'étant pas utilisable).

    Un jeton saisi est simplement vérifié. Une connexion OAuth est renouvelée d'abord si
    elle est échue, et une fois encore si le MCP refuse un jeton que l'on croyait bon
    (révoqué, ou échu plus tôt qu'annoncé). Ne lève pas."""
    if access.state == RENEWABLE and access.secret is not None:
        access, failed = await renew(acquire, crypto, user_id, server, access.secret.slug)
        if not access.usable:
            return access, failed
    if not access.usable:
        return access, ""
    status = await probe(server, access, max_seconds=max_seconds)
    if (
        status == CHECK_REFUSED
        and access.secret is not None
        and access.token is not None
        and access.grant is not None
        and access.grant.refresh_token
    ):
        renewed, failed = await renew(
            acquire, crypto, user_id, server, access.secret.slug, stale=access.token
        )
        if not renewed.usable:
            return renewed, failed
        access = renewed
        status = await probe(server, access, max_seconds=max_seconds)
    return access, status


def session_renewer(
    pool: asyncpg.Pool,
    crypto: CryptoService,
    user_id: uuid.UUID | None,
    server_id: uuid.UUID,
    secret_slug: str,
    first: SecretValue,
) -> Callable[[], Awaitable[SecretValue | None]]:
    """De quoi redonner un jeton au moteur quand le MCP refuse celui de l'ouverture
    (échu en cours de session). None : la connexion n'est plus renouvelable — secret
    supprimé, MCP retiré du catalogue, renouvellement refusé ; le moteur fera sans ce
    MCP. Jamais de parcours interactif d'ici : seulement le jeton de renouvellement."""
    held = [first]
    # Quand le jeton tenu a été obtenu par un renouvellement fait d'ici.
    renewed_at = [float("-inf")]

    async def again() -> SecretValue | None:
        if time.monotonic() - renewed_at[0] < RENEW_PAUSE:
            # Le jeton vient d'être renouvelé : on le redonne tel quel. Un MCP qui
            # refuse un jeton tout neuf ne fait pas repartir une demande chez l'éditeur
            # à chaque fois.
            return held[0]
        async with pool.acquire() as conn:
            server = await db_get_server(conn, server_id)
        if server is None or server.status != VALIDATED:
            return None
        access, _ = await renew(pool.acquire, crypto, user_id, server, secret_slug, stale=held[0])
        if access.token is None:
            return None
        if access.token != held[0]:
            renewed_at[0] = time.monotonic()
        held[0] = access.token
        return access.token

    return again
