"""Aiguillage et garde d'authentification de la surface MCP.

Posé **devant** toute la pile de l'IHM : une requête vers `/mcp` ne traverse ni
le middleware de session ni le routeur `/api`. Conséquences voulues :

- un cookie de session de l'IHM n'ouvre pas la surface MCP (il n'est pas lu) ;
- un jeton MCP n'ouvre aucune route de l'IHM (elles ne lisent que la session).

Seul l'en-tête `Authorization: Bearer <jeton>` est lu ; jamais l'URL. Sans
jeton reconnu par un résolveur → 401 conforme à la spécification MCP, avec
`WWW-Authenticate` désignant le document de métadonnées de ressource protégée.
Inconnu, révoqué ou expiré : la même réponse, rien ne les distingue.
"""

from __future__ import annotations

import ipaddress

import structlog
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ossie_studio.db import PoolBusyError
from ossie_studio.errors import DATABASE_BUSY
from ossie_studio.mcp_surface.caller import (
    CallerResolver,
    McpCaller,
    TokenRefusedError,
    current_caller,
)

log = structlog.get_logger(__name__)

MCP_PATH = "/mcp"
_MCP_PATHS = frozenset({MCP_PATH, f"{MCP_PATH}/"})
PROTECTED_RESOURCE_METADATA_PATH = f"/.well-known/oauth-protected-resource{MCP_PATH}"


def public_base(request: Request) -> str:
    """Adresse publique d'Ossie-studio : configurée, ou à défaut celle de la requête."""
    base = (getattr(request.app.state.settings, "public_base_url", "") or "").strip()
    return (base or str(request.base_url)).rstrip("/")


def resource_url(request: Request) -> str:
    """Adresse de la surface MCP : ce que les clients déclarent, et l'audience des jetons."""
    return f"{public_base(request)}{MCP_PATH}"


def _loopback(host: str) -> bool:
    name = host.strip("[]").rstrip(".").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def announced_base(request: Request) -> str | None:
    """Adresse que la surface MCP annonce à qui n'est pas authentifié (document de la
    ressource protégée dans `WWW-Authenticate`, émetteur et documents OAuth) ; None s'il
    n'y en a pas.

    Ticket 13b64da9 : ces adresses sont servies à n'importe qui. Tirées de l'en-tête `Host`,
    une requête `Host: attaquant.example` faisait annoncer l'hôte de son choix : un client
    MCP, ou un cache placé devant, était envoyé s'authentifier chez lui. Elles viennent donc
    de l'adresse réglée (`PUBLIC_BASE_URL` ou la page Paramètres), jamais de la requête —
    sauf un hôte de boucle locale (`localhost`, `127.0.0.1`, `::1`), pour un essai sur le
    poste : il ne mène qu'à la machine du client. Sans adresse réglée, la surface n'annonce
    rien et les points d'entrée OAuth ne sont pas servis ; un jeton valide (clé d'API,
    compagnon) reste reçu."""
    base = (getattr(request.app.state.settings, "public_base_url", "") or "").strip()
    if base:
        return base.rstrip("/")
    if _loopback(request.url.hostname or ""):
        return str(request.base_url).rstrip("/")
    return None


def _bearer(scope: Scope) -> tuple[bool, str | None]:
    """(un en-tête Authorization est présent ?, jeton Bearer ou None)."""
    values = [v for k, v in scope.get("headers", []) if k.lower() == b"authorization"]
    if not values:
        return False, None
    if len(values) > 1:
        return True, None
    scheme, _, token = values[0].decode("latin-1").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        return True, None
    return True, token


def _unauthorized(request: Request, presented: bool, reason: str | None = None) -> JSONResponse:
    # RFC 6750 §3.1 : sans jeton, pas de code d'erreur ; jeton refusé →
    # invalid_token, avec le motif quand le client peut y remédier. Le document de la
    # ressource protégée n'est désigné que sur une adresse réglée (`announced_base`).
    base = announced_base(request)
    params = (
        [] if base is None else [f'resource_metadata="{base}{PROTECTED_RESOURCE_METADATA_PATH}"']
    )
    body: dict[str, str] = {"error": "invalid_token" if presented else "unauthenticated"}
    if presented:
        params.insert(0, 'error="invalid_token"')
    if reason is not None:
        params.insert(1, f'error_description="{reason}"')
        body["error_description"] = reason
    challenge = "Bearer " + ", ".join(params) if params else "Bearer"
    return JSONResponse(body, status_code=401, headers={"WWW-Authenticate": challenge})


async def _resolve(request: Request, token: str) -> McpCaller | None:
    resolvers: list[CallerResolver] = request.app.state.mcp_resolvers
    resource = resource_url(request)
    async with request.app.state.pool.acquire() as conn:
        for resolver in resolvers:
            caller = await resolver(conn, token, resource)
            if caller is not None:
                return caller
    return None


async def _busy_as_503(handler: ASGIApp, scope: Scope, receive: Receive, send: Send) -> None:
    """Pool de connexions épuisé (ticket 924b77ee) : 503 `database_busy`, comme l'API.

    Fait ici parce que `/mcp` et les points d'entrée OAuth sont servis hors de la pile de
    l'IHM : le gestionnaire d'erreurs de l'application ne les couvre pas, et un jeton qui
    n'a pas pu être vérifié finissait en 500 — ni un 401 (le jeton est peut-être bon), ni
    une cause lisible par le client."""
    started = False

    async def tracking_send(message: Message) -> None:
        nonlocal started
        started = True
        await send(message)

    try:
        await handler(scope, receive, tracking_send)
    except PoolBusyError:
        # Réponse déjà commencée : plus rien à dire au client, l'erreur remonte telle quelle.
        if started:
            raise
        await JSONResponse({"error": DATABASE_BUSY}, status_code=503)(scope, receive, send)


class McpSurfaceMiddleware:
    """Envoie `/mcp` à la surface MCP (derrière la garde), les points d'entrée
    OAuth à leur application, et le reste à l'IHM."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = scope["path"]
            if path in _MCP_PATHS:
                await _busy_as_503(self._mcp, scope, receive, send)
                return
            # Points d'entrée OAuth (découverte, autorisation, jetons) : publics,
            # servis eux aussi hors de la pile de l'IHM.
            oauth = getattr(scope["app"].state, "oauth_endpoints", None)
            if oauth is not None and path in oauth.paths:
                await _busy_as_503(oauth, scope, receive, send)
                return
        await self.app(scope, receive, send)

    async def _mcp(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        presented, token = _bearer(scope)
        try:
            caller = await _resolve(request, token) if token is not None else None
        except TokenRefusedError as refused:
            log.info("mcp_unauthenticated", reason=refused.reason)
            await _unauthorized(request, True, refused.reason)(scope, receive, send)
            return
        if caller is None:
            log.info("mcp_unauthenticated", reason="invalid" if presented else "missing")
            await _unauthorized(request, presented)(scope, receive, send)
            return
        reset = current_caller.set(caller)
        try:
            await request.app.state.mcp_session_manager.handle_request(scope, receive, send)
        finally:
            current_caller.reset(reset)
