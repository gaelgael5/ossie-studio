"""Points d'entrée OAuth, construits par le SDK MCP pour une adresse publique.

L'émetteur (RFC 8414) et l'audience des jetons dépendent de l'adresse publique
d'Ossie-studio : configurée (`PUBLIC_BASE_URL` ou la page Paramètres), jamais tirée de
l'en-tête `Host` hors boucle locale (ticket 13b64da9, `announced_base`) ; sans elle, ces
points d'entrée répondent 404. Le jeu de routes est construit par adresse, puis gardé.

L'émetteur doit être en HTTPS (sauf `localhost`, pour les essais) : sans
adresse HTTPS, ces points d'entrée répondent 404 et le journal le signale.
"""

from __future__ import annotations

from collections import OrderedDict
from urllib.parse import parse_qsl, urlsplit

import asyncpg
import structlog
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from pydantic import AnyHttpUrl, ConfigDict, TypeAdapter
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, Router
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ossie_studio.client_address import client_ip
from ossie_studio.crypto import CryptoService
from ossie_studio.mcp_surface.guard import MCP_PATH, announced_base
from ossie_studio.oauth.provider import CONSENT_PATH, OssieOAuthProvider
from ossie_studio.oauth.rate_limit import OAuthRateLimiter
from ossie_studio.oauth.service import SCOPE

log = structlog.get_logger(__name__)

OAUTH_PATHS = frozenset(
    {
        "/.well-known/oauth-authorization-server",
        f"/.well-known/oauth-protected-resource{MCP_PATH}",
        # Certains clients cherchent le document sans le chemin de la ressource.
        "/.well-known/oauth-protected-resource",
        "/authorize",
        "/token",
        "/register",
        "/revoke",
    }
)


# Adresses gardées telles quelles (sans barre finale ajoutée) : l'émetteur se
# compare caractère pour caractère (RFC 8414 / 9207).
_URL = TypeAdapter(AnyHttpUrl, config=ConfigDict(url_preserve_empty_path=True))


# Champs d'une réponse d'erreur OAuth (RFC 6749 § 4.1.2.1), repris de l'adresse de retour.
_ERROR_FIELDS = ("error", "error_description", "error_uri", "state")


class _AuthorizeWithoutForeignRedirect:
    """`/authorize` ne renvoie le navigateur que vers l'écran de consentement d'Ossie.

    Le SDK renvoie une erreur (`scope` invalide, PKCE absent…) vers l'adresse de retour du
    client, comme le permet la RFC 6749. Or le client s'enregistre sans compte, avec
    l'adresse de son choix : un lien `/authorize` au nom d'Ossie menait alors chez
    n'importe qui, sans que la personne ait rien vu (ticket M4). La RFC 9700 § 4.11.2 ne
    permet le renvoi automatique que vers une adresse de confiance ; aucune adresse
    enregistrée anonymement ne l'est. L'erreur est donc rendue ici, en 400, sans renvoi.
    Seul l'écran de consentement, où la personne voit à qui part l'accès, renvoie au client.

    Une classe et non une fonction : Starlette prendrait une fonction pour un point
    d'entrée qui reçoit une `Request`.
    """

    _REDIRECTS = frozenset({301, 302, 303, 307, 308})

    def __init__(self, app: ASGIApp, consent_url: str) -> None:
        self._app = app
        self._consent_url = consent_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        replaced = False

        async def send_or_replace(message: Message) -> None:
            nonlocal replaced
            if replaced:
                return  # corps de la redirection écartée
            if message["type"] == "http.response.start" and message["status"] in self._REDIRECTS:
                location = _location(message)
                if not location.startswith(self._consent_url):
                    replaced = True
                    await _error_page(location)(scope, receive, send)
                    return
            await send(message)

        await self._app(scope, receive, send_or_replace)


def _location(message: Message) -> str:
    for name, value in message.get("headers", []):
        if name.lower() == b"location":
            return str(value.decode("latin-1"))
    return ""


def _error_page(location: str) -> JSONResponse:
    query = dict(parse_qsl(urlsplit(location).query))
    body = {k: query[k] for k in _ERROR_FIELDS if k in query}
    body.setdefault("error", "invalid_request")
    log.warning("oauth_authorize_error_not_redirected", error=body["error"][:64])
    return JSONResponse(body, status_code=400, headers={"Cache-Control": "no-store"})


def _routes(provider: OssieOAuthProvider) -> list[Route]:
    issuer = _URL.validate_python(provider.base_url)
    sdk_routes = create_auth_routes(
        provider,
        issuer_url=issuer,
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]
        ),
        revocation_options=RevocationOptions(enabled=True),
    )
    consent_url = f"{provider.base_url}{CONSENT_PATH}?"
    routes = [
        Route(
            r.path,
            _AuthorizeWithoutForeignRedirect(r.app, consent_url),
            methods=sorted(r.methods or ()),
        )
        if r.path == "/authorize"
        else r
        for r in sdk_routes
    ]
    metadata = create_protected_resource_routes(
        resource_url=_URL.validate_python(provider.resource),
        authorization_servers=[issuer],
        scopes_supported=[SCOPE],
        resource_name="Ossie-studio",
    )
    # Même document, aussi à l'adresse sans chemin de ressource.
    root_alias = [
        Route("/.well-known/oauth-protected-resource", r.endpoint, methods=r.methods)
        for r in metadata
    ]
    return [*routes, *metadata, *root_alias]


async def _not_available(scope: Scope, receive: Receive, send: Send) -> None:
    await JSONResponse({"error": "not_found"}, status_code=404)(scope, receive, send)


# Jeux de routes gardés, par adresse publique. Sans `PUBLIC_BASE_URL`, l'adresse vient de
# l'en-tête `Host` de la requête, que l'appelant choisit : la mémoire est donc bornée, les
# adresses les moins récemment servies sont oubliées (ticket B7).
MAX_CACHED_ROUTERS = 16


class OAuthEndpoints:
    """Application ASGI des points d'entrée OAuth, aiguillée par la garde MCP."""

    paths = OAUTH_PATHS

    def __init__(
        self,
        pool: asyncpg.Pool,
        crypto: CryptoService,
        rate_limiter: OAuthRateLimiter | None = None,
    ) -> None:
        self._pool = pool
        self._crypto = crypto
        self._routers: OrderedDict[str, Router] = OrderedDict()
        self.rate_limiter = rate_limiter or OAuthRateLimiter()

    def _router_for(self, base: str) -> Router | None:
        router = self._routers.get(base)
        if router is not None:
            self._routers.move_to_end(base)
            return router
        provider = OssieOAuthProvider(self._pool, self._crypto, base)
        try:
            router = Router(routes=_routes(provider))
        except ValueError:
            log.warning("oauth_issuer_invalid", base=base[:200])
            return None
        self._routers[base] = router
        while len(self._routers) > MAX_CACHED_ROUTERS:
            self._routers.popitem(last=False)
        return router

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        client = client_ip(request)
        # Le pré-vol CORS d'un `/register` ne compte pas : un enregistrement vaut un appel.
        retry_after = (
            None
            if scope.get("method") == "OPTIONS"
            else self.rate_limiter.hit(scope.get("path", ""), client)
        )
        if retry_after is not None:
            log.warning("oauth_rate_limited", path=scope.get("path", ""), client=client)
            response = JSONResponse(
                {"error": "rate_limited", "error_description": "too many requests"},
                status_code=429,
                headers={"Retry-After": str(retry_after), "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        base = announced_base(request)
        if base is None:
            log.warning("oauth_public_url_missing")
        router = None if base is None else self._router_for(base)
        if router is None:
            await _not_available(scope, receive, send)
            return
        await router(scope, receive, send)
