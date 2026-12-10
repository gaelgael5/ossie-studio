"""Les connexions MCP d'une session « OpenAI et compatibles » (ticket a9f3cfea).

Le MCP d'Ossie-studio, par HTTP avec le jeton de la session, et les MCP supplémentaires de la
session, chacun avec l'accès retenu pour la personne (`mcp_session.py`). Les outils qu'ils
donnent au modèle sont construits par `openai_tools.py`.

Les connexions vivent dans une tâche à elles (`McpLink`) : le client MCP exige d'être ouvert
et fermé dans la même tâche, alors qu'une session est ouverte, servie et fermée par des
requêtes différentes.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx2
import structlog
from agents import FunctionTool
from agents.mcp import MCPServerStreamableHttp

from ossie_studio.companions import mcp_net
from ossie_studio.companions.openai_tools import Outcomes, external_tools, ossie_tools
from ossie_studio.companions.runtime import ExternalMcp, SessionSpec
from ossie_studio.crypto import SecretValue

log = structlog.get_logger(__name__)

# Une primitive d'Ossie peut écrire dans Git : plus que les 5 s de délai par défaut du SDK.
MCP_CALL_SECONDS = 120.0
MCP_CONNECT_SECONDS = 15.0
# Réponse d'un MCP supplémentaire, au plus : bornée comme toute réponse d'une adresse saisie
# par un tiers (`mcp_net`), plus large que pour une liste d'outils.
EXTERNAL_MAX_BYTES = 16 * 1024 * 1024


class _RenewingBearer(httpx2.Auth):
    """L'accès d'une personne à un MCP supplémentaire. Un refus (401) en cours de session
    redemande un jeton à `renew` (connexion OAuth) et rejoue la requête une fois ; sans
    renouvellement possible, le refus reste un refus."""

    def __init__(
        self, token: SecretValue, renew: Callable[[], Awaitable[SecretValue | None]] | None
    ) -> None:
        self._token = token
        self._renew = renew

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        request.headers["Authorization"] = f"Bearer {self._token.reveal()}"
        response = yield request
        if response.status_code != 401 or self._renew is None:
            return
        try:
            fresh = await self._renew()
        except Exception as exc:
            log.warning("companion_openai_mcp_renew_failed", error=type(exc).__name__)
            return
        if fresh is None:
            return
        self._token = fresh
        request.headers["Authorization"] = f"Bearer {fresh.reveal()}"
        yield request


def _guarded_http(
    headers: dict[str, str] | None = None, timeout: Any = None, auth: Any = None
) -> httpx2.AsyncClient:
    """Client HTTP d'un MCP supplémentaire. Les appels partent maintenant du processus
    d'Ossie-studio, et non d'un moteur à part : les règles des adresses saisies par un tiers
    s'appliquent (`mcp_net` : HTTPS, adresses publiques, pas de redirection, réponses
    bornées, mandataire ignoré). Transport relu à chaque appel (les tests le remplacent)."""
    transport = mcp_net.ObservingTransport(
        mcp_net.transport_factory(), mcp_net.Observation(), EXTERNAL_MAX_BYTES
    )
    return httpx2.AsyncClient(
        transport=transport,
        headers=headers or {},
        timeout=timeout if timeout is not None else httpx2.Timeout(MCP_CALL_SECONDS),
        auth=auth,
        follow_redirects=False,
        trust_env=False,
    )


def _ossie_server(spec: SessionSpec) -> MCPServerStreamableHttp:
    return MCPServerStreamableHttp(
        params={
            "url": spec.mcp_url,
            "headers": {"Authorization": f"Bearer {spec.mcp_token.reveal()}"},
            "timeout": MCP_CONNECT_SECONDS,
            "sse_read_timeout": MCP_CALL_SECONDS,
        },
        name="ossie",
        client_session_timeout_seconds=MCP_CALL_SECONDS,
    )


def _external_server(server: ExternalMcp) -> MCPServerStreamableHttp:
    params: dict[str, Any] = {
        "url": server.url,
        "timeout": MCP_CONNECT_SECONDS,
        "sse_read_timeout": MCP_CALL_SECONDS,
        "httpx_client_factory": _guarded_http,
    }
    if server.token is not None:
        params["auth"] = _RenewingBearer(server.token, server.renew)
    return MCPServerStreamableHttp(
        params=params,  # type: ignore[arg-type]
        name=server.name,
        client_session_timeout_seconds=MCP_CALL_SECONDS,
    )


@dataclass
class Connected:
    """Ce que la session a pu brancher : ses outils MCP et les MCP supplémentaires joints."""

    tools: list[FunctionTool]
    externals: list[ExternalMcp]


class McpLink:
    """Les connexions MCP d'une session, ouvertes et fermées par une seule tâche."""

    def __init__(self, spec: SessionSpec, outcomes: Outcomes) -> None:
        self._spec = spec
        self._outcomes = outcomes
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> Connected:
        """Branche le MCP d'Ossie (lève s'il ne répond pas) et les MCP supplémentaires
        (ignorés s'ils ne répondent pas, comme à leur vérification d'ouverture)."""
        ready: asyncio.Future[Connected] = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._hold(ready))
        try:
            return await ready
        except BaseException:
            await self.stop()
            raise

    async def _hold(self, ready: asyncio.Future[Connected]) -> None:
        async with contextlib.AsyncExitStack() as stack:
            try:
                ossie = await stack.enter_async_context(_ossie_server(self._spec))
                tools = await ossie_tools(ossie, self._spec.confirm, self._outcomes)
                externals = await self._externals(stack, tools)
            except BaseException as exc:
                if not ready.done():
                    ready.set_exception(exc)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                return
            ready.set_result(Connected(tools, externals))
            await self._stop.wait()

    async def _externals(
        self, stack: contextlib.AsyncExitStack, tools: list[FunctionTool]
    ) -> list[ExternalMcp]:
        joined: list[ExternalMcp] = []
        taken = {tool.name for tool in tools}
        for external in self._spec.extra_mcp:
            try:
                server = await stack.enter_async_context(_external_server(external))
                found = await external_tools(server, external, self._spec.confirm, self._outcomes)
            except Exception as exc:
                log.info(
                    "companion_mcp_skipped",
                    server=external.name,
                    reason="unreachable",
                    error=type(exc).__name__,
                )
                continue
            fresh = [tool for tool in found if tool.name not in taken]
            if fresh:
                taken.update(tool.name for tool in fresh)
                tools.extend(fresh)
                joined.append(external)
        return joined

    async def stop(self) -> None:
        """Ferme les connexions (dans leur tâche) ; sans effet la fois suivante."""
        task, self._task = self._task, None
        if task is None:
            return
        self._stop.set()
        try:
            async with asyncio.timeout(MCP_CONNECT_SECONDS):
                await asyncio.shield(task)
        except TimeoutError:
            task.cancel()
        except Exception as exc:
            log.warning("companion_openai_mcp_close_failed", error=type(exc).__name__)
