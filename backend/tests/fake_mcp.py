"""Faux serveurs MCP distants — et faux serveur d'autorisation OAuth —, en mémoire, pour
les tests des MCP supplémentaires (ticket e1c4c9ae).

`FakeNet` remplace le transport des appels sortants (`mcp_net.transport_factory`) : un
nom d'hôte enregistré mène à son faux serveur ; un nom en `.test` ou `.invalid` non
enregistré est injoignable ; tout le reste (adresses littérales, `localhost`) passe par
le **vrai** transport gardé, qui le refuse avant toute connexion s'il n'est pas public.
Aucun appel réseau réel.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any
from urllib.parse import unquote

import httpx2
import pytest
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response

from ossie_studio.companions import mcp_net

GOOD_TOKEN = "jeton-mcp-bon-4242"


def tool(name: str, description: str = "", *, read_only: bool | None = None) -> Tool:
    annotations = None if read_only is None else ToolAnnotations(read_only_hint=read_only)
    return Tool(
        name=name,
        description=description or f"Outil {name}",
        input_schema={"type": "object"},
        annotations=annotations,
    )


DEFAULT_TOOLS = (
    tool("search", "Cherche des pages", read_only=True),
    tool("create_page", "Crée une page", read_only=False),
    tool("delete_page", "Supprime une page"),
)


class FakeMcp:
    """Un serveur MCP (HTTP « streamable ») : ses outils, le jeton qu'il attend, et de
    quoi simuler ses pannes."""

    def __init__(
        self,
        tools: Sequence[Tool] = DEFAULT_TOOLS,
        *,
        token: str | None = GOOD_TOKEN,
        path: str = "/mcp",
        page_size: int = 0,
    ) -> None:
        self.tools = list(tools)
        # Jeton attendu (`Authorization: Bearer …`) ; None : serveur ouvert.
        self.token = token
        self.path = path
        self.page_size = page_size
        # (méthode, chemin, en-tête Authorization) de chaque requête reçue.
        self.seen: list[tuple[str, str, str | None]] = []
        # (outil, arguments) de chaque appel d'outil reçu.
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.www_authenticate = 'Bearer realm="fake"'
        # Jetons acceptés en plus de `token` : ceux qu'un faux serveur d'autorisation a
        # délivrés (et pas encore retirés).
        self.accepted: set[str] = set()
        # Documents JSON servis à d'autres chemins (la description de la protection du
        # MCP, RFC 9728).
        self.documents: dict[str, Any] = {}
        # Pannes simulées.
        self.forced_status: int | None = None
        self.redirect_to: str | None = None
        self.hang = False
        self.html = False
        self.huge = False

        async def on_list_tools(_ctx: Any, params: Any) -> ListToolsResult:
            start = int(params.cursor) if params is not None and params.cursor else 0
            if not self.page_size:
                return ListToolsResult(tools=self.tools)
            end = start + self.page_size
            return ListToolsResult(
                tools=self.tools[start:end],
                next_cursor=str(end) if end < len(self.tools) else None,
            )

        async def on_call_tool(_ctx: Any, params: Any) -> CallToolResult:
            self.calls.append((params.name, dict(params.arguments or {})))
            text = json.dumps({"called": params.name})
            return CallToolResult(content=[TextContent(type="text", text=text)])

        server = Server("fake", version="1", on_list_tools=on_list_tools, on_call_tool=on_call_tool)
        self._manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)

    @property
    def tokens_seen(self) -> set[str | None]:
        return {authorization for _, _, authorization in self.seen}

    @asynccontextmanager
    async def running(self) -> AsyncIterator[FakeMcp]:
        """Tient le serveur ouvert dans sa propre tâche (son groupe de tâches doit être
        ouvert et fermé par la même)."""
        ready, stop = asyncio.Event(), asyncio.Event()

        async def serve() -> None:
            async with self._manager.run():
                ready.set()
                await stop.wait()

        task = asyncio.create_task(serve())
        await ready.wait()
        try:
            yield self
        finally:
            stop.set()
            await task

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        headers = {k.decode(): v.decode() for k, v in scope["headers"]}
        authorization = headers.get("authorization")
        self.seen.append((scope["method"], scope["path"], authorization))
        response: Response | None = None
        if self.hang:
            await asyncio.sleep(3600)
        if self.redirect_to is not None:
            response = Response(status_code=307, headers={"Location": self.redirect_to})
        elif self.forced_status is not None:
            response = JSONResponse({"error": "forced"}, status_code=self.forced_status)
        elif scope["path"] in self.documents:
            response = JSONResponse(self.documents[scope["path"]])
        elif scope["path"] != self.path:
            response = JSONResponse({"error": "not found"}, status_code=404)
        elif self.html:
            response = PlainTextResponse(
                "<html><body>Bonjour</body></html>", media_type="text/html"
            )
        elif self.huge:
            pad = "x" * (mcp_net.MAX_RESPONSE_BYTES + 1024)
            response = Response(
                '{"jsonrpc": "2.0", "pad": "' + pad + '"}', media_type="application/json"
            )
        elif self.token is not None and authorization not in {
            f"Bearer {token}" for token in (self.token, *self.accepted)
        }:
            response = JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": self.www_authenticate},
            )
        if response is not None:
            await response(scope, receive, send)
            return
        await self._manager.handle_request(scope, receive, send)


class FakeAuthServer:
    """Un serveur d'autorisation OAuth 2.1, en mémoire, pour un faux MCP : métadonnées
    (RFC 8414), enregistrement automatique (RFC 7591), point d'échange avec PKCE, et
    renouvellement avec rotation du jeton. Il vérifie lui-même ce qu'un vrai serveur
    vérifierait (client, adresse de retour, PKCE, ressource) et retient tout ce qu'il a
    reçu. `authorize` joue le navigateur de la personne chez l'éditeur."""

    def __init__(self, mcp: FakeMcp, url: str, issuer: str = "https://as.test") -> None:
        self.mcp = mcp
        self.issuer = issuer
        self.resource = url
        self.registration = True
        self.pkce = True
        self.methods: list[str] | None = ["none", "client_secret_basic", "client_secret_post"]
        self.iss_parameter = True
        self.lifetime: int | None = 3600
        self.refreshable = True
        # Ce que les métadonnées disent d'autre que la vérité (tests des incohérences).
        self.metadata_changes: dict[str, Any] = {}
        # Pannes simulées.
        self.refuse_refresh = False
        self.token_status: int | None = None
        # Réponse brute du point d'échange : (statut, corps, type de contenu).
        self.token_raw: tuple[int, str, str] | None = None
        self.token_answer: dict[str, Any] | None = None
        self.hang = False
        # client_id → {"secret": str | None, "redirect_uris": [...], "method": str}
        self.clients: dict[str, dict[str, Any]] = {}
        self.codes: dict[str, dict[str, Any]] = {}
        self.refresh_tokens: dict[str, str] = {}
        self.registrations: list[dict[str, Any]] = []
        # Chaque demande au point d'échange : {"authorization": en-tête, **formulaire}.
        self.token_requests: list[dict[str, str]] = []
        self.seen: list[tuple[str, str]] = []
        self._count = 0
        host = httpx2.URL(url).host
        path = httpx2.URL(url).path
        self.protected_path = f"/.well-known/oauth-protected-resource{path}"
        mcp.documents[self.protected_path] = {
            "resource": url,
            "authorization_servers": [issuer],
            "scopes_supported": ["pages.read"],
        }
        mcp.www_authenticate = f'Bearer resource_metadata="https://{host}{self.protected_path}"'

    def add_client(
        self, client_id: str, secret: str | None, redirect_uri: str, method: str = ""
    ) -> None:
        """Une application enregistrée à la main chez l'éditeur."""
        self.clients[client_id] = {
            "secret": secret,
            "redirect_uris": [redirect_uri],
            "method": method or ("client_secret_basic" if secret else "none"),
        }

    def metadata(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "authorization_response_iss_parameter_supported": self.iss_parameter,
        }
        if self.registration:
            document["registration_endpoint"] = f"{self.issuer}/register"
        if self.pkce:
            document["code_challenge_methods_supported"] = ["S256"]
        if self.methods is not None:
            document["token_endpoint_auth_methods_supported"] = self.methods
        return {**document, **self.metadata_changes}

    def _next(self, kind: str) -> str:
        self._count += 1
        return f"{kind}-{self._count}-faux-oauth"

    def authorize(self, url: str, *, iss: str | None = "", deny: bool = False) -> str:
        """La personne s'identifie chez l'éditeur : rend l'adresse de retour où son
        navigateur est renvoyé (`iss` : ce que l'éditeur dit être ; '' : la vérité)."""
        parsed = httpx2.URL(url)
        assert str(parsed.copy_with(query=None)) == f"{self.issuer}/authorize", url
        query = dict(parsed.params)
        client = self.clients.get(query["client_id"])
        assert client is not None, "application inconnue de l'éditeur"
        assert query["redirect_uri"] in client["redirect_uris"], "adresse de retour non déclarée"
        assert query["response_type"] == "code"
        assert query["code_challenge_method"] == "S256" and query["code_challenge"]
        assert query["resource"] == self.resource
        answer = {"state": query["state"]}
        if deny:
            answer["error"] = "access_denied"
        else:
            code = self._next("code")
            self.codes[code] = {
                "client_id": query["client_id"],
                "redirect_uri": query["redirect_uri"],
                "challenge": query["code_challenge"],
                "resource": query["resource"],
            }
            answer["code"] = code
        said = self.issuer if iss == "" else iss
        if said is not None and self.iss_parameter:
            answer["iss"] = said
        return str(httpx2.URL(query["redirect_uri"]).copy_merge_params(answer))

    def revoke_access_tokens(self) -> None:
        """Les jetons d'accès délivrés ne valent plus rien auprès du MCP."""
        self.mcp.accepted.clear()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        request = Request(scope, receive)
        self.seen.append((request.method, request.url.path))
        if self.hang:
            await asyncio.sleep(3600)
        response = await self._respond(request)
        await response(scope, receive, send)

    async def _respond(self, request: Request) -> Response:
        path, method = request.url.path, request.method
        if (method, path) == ("GET", "/.well-known/oauth-authorization-server"):
            return JSONResponse(self.metadata())
        if (method, path) == ("POST", "/register") and self.registration:
            wanted = await request.json()
            self.registrations.append(wanted)
            client_id = self._next("client")
            self.clients[client_id] = {
                "secret": None,
                "redirect_uris": list(wanted["redirect_uris"]),
                "method": "none",
            }
            return JSONResponse(
                {**wanted, "client_id": client_id, "token_endpoint_auth_method": "none"},
                status_code=201,
            )
        if (method, path) == ("POST", "/token"):
            return await self._token(request)
        return JSONResponse({"error": "not_found"}, status_code=404)

    def _client(self, form: dict[str, str], authorization: str) -> str | None:
        """L'application qui se présente au point d'échange ; None si elle ne
        s'authentifie pas comme elle a été enregistrée."""
        if authorization.startswith("Basic "):
            pair = base64.b64decode(authorization.removeprefix("Basic ")).decode()
            client_id, _, secret = pair.partition(":")
            client_id, secret, used = unquote(client_id), unquote(secret), "client_secret_basic"
        else:
            client_id, secret = form.get("client_id", ""), form.get("client_secret", "")
            used = "client_secret_post" if secret else "none"
        client = self.clients.get(client_id)
        if client is None or client["method"] != used or (client["secret"] or "") != secret:
            return None
        return client_id

    async def _token(self, request: Request) -> Response:
        form = {key: str(value) for key, value in (await request.form()).items()}
        authorization = request.headers.get("authorization", "")
        self.token_requests.append({"authorization": authorization, **form})
        if self.token_status is not None:
            return JSONResponse({"error": "server_error"}, status_code=self.token_status)
        if self.token_raw is not None:
            status, body, media_type = self.token_raw
            return Response(body, status_code=status, media_type=media_type)
        client_id = self._client(form, authorization)
        if client_id is None:
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        if form.get("resource") != self.resource:
            return JSONResponse({"error": "invalid_target"}, status_code=400)
        if form.get("grant_type") == "authorization_code":
            code = self.codes.pop(form.get("code", ""), None)
            verifier = form.get("code_verifier", "")
            digest = hashlib.sha256(verifier.encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if (
                code is None
                or code["client_id"] != client_id
                or code["redirect_uri"] != form.get("redirect_uri")
                or code["challenge"] != challenge
            ):
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
        elif form.get("grant_type") == "refresh_token":
            owner = self.refresh_tokens.pop(form.get("refresh_token", ""), None)
            if self.refuse_refresh or owner != client_id:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
        else:
            return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)
        if self.token_answer is not None:
            return JSONResponse(self.token_answer)
        # Un nouveau jeton d'accès remplace les précédents auprès du MCP.
        access = self._next("acces")
        self.mcp.accepted.clear()
        self.mcp.accepted.add(access)
        answer: dict[str, Any] = {"access_token": access, "token_type": "Bearer"}
        if self.lifetime is not None:
            answer["expires_in"] = self.lifetime
        if self.refreshable:
            refresh = self._next("renouvellement")
            self.refresh_tokens[refresh] = client_id
            answer["refresh_token"] = refresh
        return JSONResponse(answer)


class _Router(httpx2.AsyncBaseTransport):
    def __init__(self, net: FakeNet) -> None:
        self._net = net
        self._real: httpx2.AsyncBaseTransport | None = None

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        host = request.url.host
        self._net.requests.append(f"{request.method} {request.url}")
        app = self._net.hosts.get(host)
        if app is not None:
            return await httpx2.ASGITransport(app=app).handle_async_request(request)
        if host.endswith((".test", ".invalid")):
            raise httpx2.ConnectError("unknown host")
        # Adresse littérale, `localhost`… : le vrai transport, donc la vraie garde.
        if self._real is None:
            self._real = mcp_net.GuardedTransport()
        return await self._real.handle_async_request(request)

    async def aclose(self) -> None:
        if self._real is not None:
            await self._real.aclose()


class FakeNet:
    """Le réseau vu par les appels sortants pendant un test."""

    def __init__(self) -> None:
        self.hosts: dict[str, Any] = {}
        # « MÉTHODE URL » de chaque requête sortante, tous hôtes confondus.
        self.requests: list[str] = []
        self._stack = AsyncExitStack()

    def transport(self) -> httpx2.AsyncBaseTransport:
        return _Router(self)

    async def add_mcp(self, host: str, **options: Any) -> FakeMcp:
        fake = await self._stack.enter_async_context(FakeMcp(**options).running())
        self.hosts[host] = fake
        return fake

    def add_app(self, host: str, app: Any) -> None:
        self.hosts[host] = app

    def requests_to(self, host: str) -> list[str]:
        return [r for r in self.requests if httpx2.URL(r.split(" ", 1)[1]).host == host]

    async def aclose(self) -> None:
        await self._stack.aclose()


@asynccontextmanager
async def fake_net(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeNet]:
    """Installe un faux réseau pour la durée du test."""
    net = FakeNet()
    monkeypatch.setattr(mcp_net, "transport_factory", net.transport)
    try:
        yield net
    finally:
        await net.aclose()
