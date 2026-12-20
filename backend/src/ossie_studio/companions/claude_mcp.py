"""MCP supplémentaires d'une session Claude (ticket 038ecb28).

Ce que la session reçoit est décidé ailleurs, une fois pour tous les moteurs : les MCP que
la personne a activés, avec l'accès retenu (individuel ou global) et les outils permis pour
cet accès (`mcp_session.load_external_mcp`, ticket 21ea221f). Ce module ne refait pas ce
choix : il branche les `ExternalMcp` tels qu'il les reçoit.

Divergence volontaire avec Copilot (`mcp_copilot.py`), qui déclare chaque MCP au moteur
comme serveur HTTP distant avec sa liste d'outils : Claude Code n'a pas de liste d'outils
par serveur ; il proposerait au modèle **tous** les outils du serveur distant, et le ticket
interdit qu'un outil non permis soit visible du modèle. Chaque MCP supplémentaire passe
donc par un **relais en processus** (un serveur MCP du SDK, `type: "sdk"`) :

- à la connexion du moteur, le relais présente les seuls outils permis, dans la version
  que l'administrateur a validée (`ExternalMcp.definitions`, ticket 8ef749fc) : nom,
  description, schéma d'entrée. Il ne relit jamais la liste du serveur distant, dont une
  description changée après la validation n'atteint donc pas le modèle ; ce que le
  serveur dit d'un outil (« lecture seule »…) n'est pas relayé non plus ;
- à chaque appel, il revérifie l'outil, puis appelle le serveur distant lui-même, par le
  client sortant gardé de `mcp_net.py` (HTTPS, adresses publiques, réponses bornées) ;
- l'accès de la personne reste dans la mémoire du serveur : ni dans un fichier de la
  session, ni dans la ligne de commande, ni dans l'environnement du moteur ;
- un accès refusé en cours de session (jeton OAuth échu) : un jeton renouvelé est essayé
  une fois (`ExternalMcp.renew`), sinon l'appel
  échoue avec un message fixe — jamais un parcours d'autorisation lancé d'ici.

La confirmation de chaque appel n'est pas faite ici : le moteur demande la permission avant
d'appeler un outil (`claude_options.permission_handler`), et la décision revient à
`spec.confirm`, le décideur commun (`mcp_session.external_confirmer`).

`McpRelay` ne dépend pas de Claude : le moteur Copilot s'en sert pour ses outils
(`mcp_copilot.py`, ticket 8ef749fc).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import httpx2
import structlog
from claude_agent_sdk import McpSdkServerConfig
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

from ossie_studio.companions.claude_skills import SKILLS_SERVER
from ossie_studio.companions.mcp_catalog import RESERVED_SESSION_NAME
from ossie_studio.companions.mcp_net import (
    CONNECT_TIMEOUT,
    Observation,
    host_of,
    outbound_client,
)
from ossie_studio.companions.mcp_session import external_instructions
from ossie_studio.companions.runtime import ExternalMcp
from ossie_studio.crypto import SecretValue

log = structlog.get_logger(__name__)

# Réponses fixes rendues au modèle : jamais le texte d'une erreur, qui porterait l'adresse
# du serveur, voire un extrait de sa réponse.
NOT_ALLOWED = "This tool is not allowed by the Ossie-studio administrator."
ACCESS_REFUSED = (
    "The MCP server refused the user's access (expired or revoked). The user can reconnect it "
    "in Ossie-studio, in the companion's MCP settings."
)
UNREACHABLE = "The MCP server could not be reached. Try again later."
UNCERTAIN = (
    "The MCP server did not give a usable answer in time: the call may or may not have been "
    "carried out. Check with the user before calling it again."
)

# Limites d'un appel d'outil ; le relais ne lit jamais la liste des outils (ticket 8ef749fc).
CALL_TIMEOUT = 120.0
CALL_READ_TIMEOUT = 110.0
CALL_MAX_BYTES = 8 * 1024 * 1024

# Noms qu'un MCP supplémentaire ne prend jamais dans la session.
_RESERVED = frozenset({RESERVED_SESSION_NAME, SKILLS_SERVER})


def _error(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


class McpRelay:
    """Le relais d'un MCP supplémentaire pour une session : son accès du moment (renouvelé
    au besoin) et ses seuls outils permis."""

    def __init__(self, server: ExternalMcp) -> None:
        self._server = server
        self._token = server.token
        self._renewing = asyncio.Lock()

    async def _client_call(self, token: SecretValue | None, tool: str, args: Any) -> Any:
        """Une connexion au serveur distant le temps d'une opération : ouverte et fermée par
        la même tâche (le moteur appelle les outils depuis des tâches qui ne durent pas)."""
        observation = Observation()
        headers = {"Authorization": f"Bearer {token.reveal()}"} if token is not None else {}
        # Un appel d'outil a ses propres limites, plus larges que celles d'une liste
        # d'outils : une recherche ou une écriture peut prendre du temps et rendre plus.
        try:
            async with (
                asyncio.timeout(CALL_TIMEOUT),
                outbound_client(observation, headers, max_bytes=CALL_MAX_BYTES) as http,
            ):
                http.timeout = httpx2.Timeout(CALL_READ_TIMEOUT, connect=CONNECT_TIMEOUT)
                transport = streamable_http_client(self._server.url, http_client=http)
                async with Client(
                    transport, cache=None, read_timeout_seconds=CALL_READ_TIMEOUT
                ) as client:
                    return await client.call_tool(tool, args)
        except Exception as exc:
            if isinstance(exc, TimeoutError):
                observation.timed_out = True
            # Seuls l'hôte et la nature de l'erreur sont journalisés : jamais l'adresse
            # complète, une réponse du serveur ni le jeton.
            log.info(
                "companion_claude_mcp_failed",
                server=self._server.name,
                host=host_of(self._server.url),
                denied=observation.denied,
                error=type(exc).__name__,
            )
            return observation

    async def _run(self, tool: str, args: Any = None) -> Any:
        used = self._token
        outcome = await self._client_call(used, tool, args)
        if not (isinstance(outcome, Observation) and outcome.denied):
            return outcome
        token = await self._renewed(used)
        if token is None:
            return outcome
        return await self._client_call(token, tool, args)

    async def _renewed(self, refused: SecretValue | None) -> SecretValue | None:
        """Un jeton plus neuf que celui que le serveur vient de refuser, ou None. Une seule
        demande à la fois par MCP : deux appels refusés en même temps n'en font qu'une."""
        if self._server.renew is None:
            return None
        async with self._renewing:
            if self._token != refused:
                return self._token
            try:
                token = await self._server.renew()
            except Exception as exc:
                log.warning(
                    "companion_mcp_auth_renew_failed",
                    server=self._server.name,
                    error=type(exc).__name__,
                )
                return None
            if token is None or token == refused:
                return None
            self._token = token
            return token

    async def list_tools(self) -> list[Tool]:
        """Les outils permis, dans leur version validée par l'administrateur ; le serveur
        distant n'est pas interrogé (ticket 8ef749fc)."""
        allowed = self._server.tools
        return [
            Tool(
                name=tool.name,
                description=tool.description,
                input_schema=dict(tool.input_schema) or {"type": "object"},
            )
            for tool in self._server.definitions
            if tool.name in allowed
        ]

    async def call(self, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        # Défense en profondeur : le moteur ne connaît pas d'autre outil que ceux de la
        # liste, et sa demande de permission a déjà été refusée pour tout autre.
        if tool not in self._server.tools:
            log.warning("companion_mcp_tool_refused", server=self._server.name, tool=tool[:128])
            return _error(NOT_ALLOWED)
        outcome = await self._run(tool, arguments)
        if isinstance(outcome, Observation):
            if outcome.denied:
                return _error(ACCESS_REFUSED)
            # Sans réponse à temps, ou réponse trop grande : l'appel est peut-être fait
            # chez le serveur. « Réessayez » pousserait le modèle à refaire une écriture.
            return _error(UNCERTAIN if outcome.timed_out or outcome.too_large else UNREACHABLE)
        result: CallToolResult = outcome
        return CallToolResult(content=result.content, is_error=result.is_error)

    def sdk_server(self) -> McpSdkServerConfig:
        async def on_list_tools(_ctx: Any, _params: Any) -> ListToolsResult:
            return ListToolsResult(tools=await self.list_tools())

        async def on_call_tool(_ctx: Any, params: Any) -> CallToolResult:
            return await self.call(params.name, dict(params.arguments or {}))

        server = Server(
            self._server.name,
            version="1",
            on_list_tools=on_list_tools,
            on_call_tool=on_call_tool,
        )
        return McpSdkServerConfig(type="sdk", name=self._server.name, instance=server)


def _branchable(servers: Sequence[ExternalMcp]) -> list[ExternalMcp]:
    """Les MCP à relayer : au moins un outil permis, un nom qui n'est pas réservé ; un seul
    par nom (comme `mcp_copilot.with_external_mcp`)."""
    kept: dict[str, ExternalMcp] = {}
    for server in servers:
        if server.tools and server.name not in _RESERVED and server.name not in kept:
            kept[server.name] = server
    return list(kept.values())


def relay_servers(servers: Sequence[ExternalMcp]) -> dict[str, McpSdkServerConfig]:
    """Un relais par MCP supplémentaire de la session, à ajouter à ses serveurs MCP."""
    return {server.name: McpRelay(server).sdk_server() for server in _branchable(servers)}


def tool_prefix(server: ExternalMcp) -> str:
    return f"mcp__{server.name}__"


def external_prompt(servers: Sequence[ExternalMcp]) -> str:
    """Les consignes communes sur les MCP supplémentaires, avec les noms d'outils que voit
    Claude (`mcp__<serveur>__<outil>`, et non `<serveur>-<outil>` comme Copilot)."""
    return external_instructions(_branchable(servers), tool_names="'mcp__<server>__<tool>'")
