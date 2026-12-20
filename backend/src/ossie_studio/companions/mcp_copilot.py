"""Ce que le moteur Copilot reçoit pour les MCP supplémentaires (ticket e1c4c9ae).

`with_external_mcp` enveloppe `copilot.session_options` : les options d'une session sans
MCP supplémentaire sont exactement celles d'avant, et le MCP d'Ossie-studio (`ossie`)
n'est jamais remplacé ni modifié.

Ticket 8ef749fc (Gael, 20/12/2026) : le moteur ne se connecte plus lui-même aux MCP
supplémentaires. Déclarés comme serveurs HTTP distants, il en lisait la liste d'outils, et
donc une description que le serveur pouvait changer après la validation de
l'administrateur. Chaque outil permis est désormais un **outil de l'hôte** (`custom`),
comme pour Claude (`claude_mcp.McpRelay`) :

- nommé `<serveur>-<outil>`, comme avant, avec la description et le schéma d'entrée
  validés par l'administrateur (`ExternalMcp.definitions`), jamais relus chez le serveur ;
- à chaque appel, la décision revient d'abord à `spec.confirm` (lecture seule marquée par
  l'administrateur, et aucune donnée d'Ossie-studio lue : oui ; le reste : confirmation
  dans le volet) ; un refus ne touche jamais le serveur ;
- puis le relais appelle le serveur distant lui-même, par le client sortant gardé de
  `mcp_net.py`, avec l'accès de la personne, renouvelé une fois s'il est refusé en cours
  de session (connexion OAuth). L'accès ne passe jamais par le moteur.

Le contrôle des permissions du moteur n'a donc rien de plus à laisser passer : il ne
connaît toujours que les outils d'Ossie-studio. L'indication « lecture seule » que le
serveur donne d'un outil n'est pas lue : elle n'est pas fiable.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from copilot import Tool, ToolSet
from copilot.tools import ToolInvocation, ToolResult

from ossie_studio.companions.claude_mcp import McpRelay
from ossie_studio.companions.mcp_session import external_instructions
from ossie_studio.companions.runtime import (
    Confirmer,
    ExternalMcp,
    ExternalToolRequest,
    SessionSpec,
    ToolDefinition,
)

OptionsBuilder = Callable[[SessionSpec], dict[str, Any]]

REFUSED = "The user refused this call."


def _text(result: Any) -> str:
    return "\n".join(
        item.text if getattr(item, "type", "") == "text" else item.model_dump_json()
        for item in result.content
    )


def external_tool(
    server: ExternalMcp, definition: ToolDefinition, relay: McpRelay, confirm: Confirmer
) -> Tool:
    """Un outil permis d'un MCP supplémentaire, tel que le moteur le voit et l'appelle."""
    public = f"{server.name}-{definition.name}"

    async def handler(invocation: ToolInvocation) -> ToolResult:
        arguments = invocation.arguments if isinstance(invocation.arguments, dict) else {}
        call_id = str(invocation.tool_call_id or public)
        request = ExternalToolRequest(definition.name, dict(arguments), call_id, server=server.name)
        # La décision précède tout appel : un refus ne touche jamais le serveur.
        if not await confirm(request):
            return ToolResult(text_result_for_llm=REFUSED, result_type="rejected")
        result = await relay.call(definition.name, dict(arguments))
        return ToolResult(
            text_result_for_llm=_text(result),
            result_type="failure" if result.is_error else "success",
        )

    return Tool(
        name=public,
        description=definition.description,
        handler=handler,
        parameters=dict(definition.input_schema) or {"type": "object", "properties": {}},
        # Le contrôle est fait dans `handler`, par le décideur de la session.
        skip_permission=True,
    )


def external_tools(servers: list[ExternalMcp], confirm: Confirmer) -> list[Tool]:
    tools: list[Tool] = []
    for server in servers:
        relay = McpRelay(server)
        tools.extend(
            external_tool(server, definition, relay, confirm)
            for definition in server.definitions
            if definition.name in server.tools
        )
    return tools


def with_external_mcp(build: OptionsBuilder) -> OptionsBuilder:
    """Ajoute aux options d'une session ses MCP supplémentaires (voir le module)."""

    @functools.wraps(build)
    def session_options(spec: SessionSpec) -> dict[str, Any]:
        options = build(spec)
        declared: dict[str, Any] = options["mcp"]["servers"]
        added: dict[str, ExternalMcp] = {}
        for server in spec.extra_mcp:
            # Un nom déjà pris — celui du MCP d'Ossie-studio en premier lieu — n'est
            # jamais repris ; un MCP sans outil permis n'est pas branché.
            if server.name in declared or server.name in added or not server.definitions:
                continue
            added[server.name] = server
        if not added:
            return options
        tools = external_tools(list(added.values()), spec.confirm)
        available = ToolSet()
        for tool in tools:
            available.add_custom(tool.name)
        options["tools"] = {
            **options["tools"],
            "definitions": [*(options["tools"].get("definitions") or []), *tools],
            "available_tools": [*options["tools"]["available_tools"], *available],
        }
        message = options["system_message"]
        options["system_message"] = {
            **message,
            "content": f"{message['content']}\n\n{external_instructions(list(added.values()))}",
        }
        return options

    return session_options
