"""Faux serveurs MCP distants, en mémoire, pour les tests des MCP supplémentaires
(ticket e1c4c9ae).

`FakeNet` remplace le transport des appels sortants (`mcp_net.transport_factory`) : un
nom d'hôte enregistré mène à son faux serveur ; un nom en `.test` ou `.invalid` non
enregistré est injoignable ; tout le reste (adresses littérales, `localhost`) passe par
le **vrai** transport gardé, qui le refuse avant toute connexion s'il n'est pas public.
Aucun appel réseau réel.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx2
import pytest
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations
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
        elif self.token is not None and authorization != f"Bearer {self.token}":
            response = JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": self.www_authenticate},
            )
        if response is not None:
            await response(scope, receive, send)
            return
        await self._manager.handle_request(scope, receive, send)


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
