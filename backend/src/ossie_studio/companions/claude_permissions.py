"""Décision avant chaque appel d'outil d'une session Claude (tickets 9ab86ed6 et 038ecb28).

Le moteur demande la permission avant d'appeler un outil (`can_use_tool` du SDK). Refusé par
défaut : seuls passent les outils de la surface MCP d'Ossie-studio, l'outil des skills de la
session et les outils permis des MCP supplémentaires relayés — chacun selon le décideur de
la session (`spec.confirm`), sauf l'outil des skills, qui ne fait que rendre un texte.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny, ToolPermissionContext
from claude_agent_sdk.types import CanUseTool, PermissionResult

from ossie_studio.companions.claude_mcp import NOT_ALLOWED, tool_prefix
from ossie_studio.companions.runtime import (
    Confirmer,
    ExternalMcp,
    ExternalToolRequest,
    ToolRequest,
)

# Nom du serveur MCP dans la session : le moteur voit les outils « mcp__ossie__<primitive> ».
MCP_SERVER = "ossie"
TOOL_PREFIX = f"mcp__{MCP_SERVER}__"


def permission_handler(
    confirm: Confirmer,
    *,
    free_tools: frozenset[str] = frozenset(),
    external: Sequence[ExternalMcp] = (),
) -> CanUseTool:
    """Avant chaque appel d'outil, le moteur demande la permission : seuls les outils de
    la surface MCP d'Ossie-studio peuvent passer, et chacun selon `confirm` (lecture : tout
    de suite ; écriture : après « Accepter » dans le volet). Constaté avec le vrai moteur :
    un outil marqué « lecture seule » passe aussi par ici.

    Ticket 038ecb28 : `free_tools`, l'outil des skills de la session, qui ne fait que
    rendre un texte (comme l'outil `skill` de Copilot, sans confirmation) ; `external`, les
    MCP supplémentaires relayés, dont chaque appel va à `confirm` comme demande externe."""

    async def can_use(
        tool_name: str, arguments: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResult:
        call_id = context.tool_use_id or tool_name
        if tool_name in free_tools:
            return PermissionResultAllow()
        server = next((s for s in external if tool_name.startswith(tool_prefix(s))), None)
        if server is not None:
            return await _external(confirm, server, tool_name, arguments, call_id)
        tool = tool_name.removeprefix(TOOL_PREFIX)
        # Refusé par défaut : tout ce qui n'est pas un outil d'Ossie-studio (outil intégré
        # resté actif malgré `tools=[]`, autre MCP) ne demande même pas la personne.
        if not tool_name.startswith(TOOL_PREFIX) or not tool:
            return PermissionResultDeny(message="Only the Ossie-studio tools are available.")
        if await confirm(ToolRequest(tool, dict(arguments), call_id)):
            return PermissionResultAllow()
        return PermissionResultDeny(message="The user refused this change.")

    return can_use


async def _external(
    confirm: Confirmer, server: ExternalMcp, name: str, arguments: dict[str, Any], call_id: str
) -> PermissionResult:
    # Le serveur est reconnu à son préfixe exact, jamais en coupant le nom sur « __ » : un
    # nom d'outil peut en contenir. Un outil que l'administrateur n'a pas permis est refusé
    # sans rien demander, même si le moteur le présente.
    tool = name.removeprefix(tool_prefix(server))
    if tool not in server.tools:
        return PermissionResultDeny(message=NOT_ALLOWED)
    if await confirm(ExternalToolRequest(tool, dict(arguments), call_id, server=server.name)):
        return PermissionResultAllow()
    return PermissionResultDeny(message="The user refused this call.")
