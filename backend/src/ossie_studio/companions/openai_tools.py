"""Les outils d'une session « OpenAI et compatibles » (ticket a9f3cfea), et rien d'autre.

Le SDK n'a aucun outil tant qu'on ne lui en donne pas (ni terminal, ni fichiers, ni outil
hébergé : décision 7). Il reçoit ici, et seulement ici :

- les outils du MCP d'Ossie-studio, par HTTP avec le jeton de la session, nommés
  `ossie-<primitive>` comme pour Copilot (les consignes parlent des outils « ossie ») ;
- les outils **permis par l'administrateur** de chaque MCP supplémentaire de la session
  (`SessionSpec.extra_mcp`, choix global ou individuel déjà fait par `mcp_session.py`),
  dans la version qu'il a validée (`ExternalMcp.definitions`, ticket 8ef749fc), nommés
  `<serveur>-<outil>` comme le disent `mcp_session.external_instructions` ;
- l'outil `load_skill`, qui rend le texte d'une skill de la session (décision 5,
  `openai_skills.py`).

Chaque appel d'outil MCP passe d'abord par `spec.confirm` (lecture : tout de suite ; écriture
: après « Accepter » dans le volet). Divergence volontaire avec l'intégration MCP du SDK
(`Agent.mcp_servers`) : son mécanisme d'approbation interrompt l'exécution et la reprend
plus tard, alors que la confirmation d'Ossie attend la personne au milieu du tour. Les outils
sont donc construits ici, chacun lié à SON serveur par fermeture — jamais retrouvé d'après
son nom, qu'un outil homonyme pourrait imiter.

Les connexions aux serveurs MCP sont dans `openai_mcp.py`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import structlog
from agents import FunctionTool
from agents.exceptions import UserError
from agents.mcp import MCPServerStreamableHttp
from agents.tool_context import ToolContext
from mcp.shared.exceptions import MCPError

from ossie_studio.companions.runtime import (
    Confirmer,
    ExternalMcp,
    ExternalToolRequest,
    ToolRequest,
)

log = structlog.get_logger(__name__)

OSSIE_PREFIX = "ossie-"
# Ce que l'API Chat Completions admet comme nom d'outil.
_TOOL_NAME_MAX = 64

REFUSED = "The user refused this change."
FAILED = "The tool call failed."
_FAILURE_MAX = 500


@dataclass
class Outcomes:
    """Issue de chaque appel d'outil du tour, par identifiant d'appel : lue pour dire au
    volet si l'outil a réussi (`tool_end`)."""

    by_call: dict[str, bool] = field(default_factory=dict)

    def pop(self, call_id: str) -> bool:
        return self.by_call.pop(call_id, False)


# Un identifiant d'appel qui peut servir tel quel : il devient un segment d'adresse
# (`POST /confirmations/{id}`) et la clé de la demande de confirmation.
_SAFE_CALL_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def safe_call_id(raw: str) -> str:
    """L'identifiant d'un appel d'outil tel que le volet le voit. Celui du service est gardé
    s'il est sûr ; sinon (un « / », un « ? », trop long : constaté possible, le SDK le passe
    tel quel) un identifiant tiré de lui, toujours le même, pour que l'outil, sa demande de
    confirmation et son issue restent reliés dans le volet."""
    if _SAFE_CALL_ID.fullmatch(raw):
        return raw
    return "call-" + hashlib.sha256(raw.encode()).hexdigest()[:24]


def tool_arguments(input_json: str) -> dict[str, Any]:
    try:
        parsed = json.loads(input_json) if input_json else {}
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _schema(tool: Any) -> dict[str, Any]:
    schema = dict(getattr(tool, "input_schema", None) or {"type": "object"})
    # Le protocole d'OpenAI veut des `properties`, que MCP n'exige pas.
    schema.setdefault("properties", {})
    return schema


def _output(result: Any) -> str:
    parts = [
        item.text if getattr(item, "type", "") == "text" else item.model_dump_json()
        for item in result.content
    ]
    return "\n".join(parts)


def _failure(exc: Exception) -> str:
    """Ce que le modèle apprend d'un appel qui n'a pas abouti. L'erreur du serveur MCP
    (arguments refusés…) et celle du SDK (paramètre obligatoire manquant, connexion perdue :
    il les écrit lui-même, sans adresse ni jeton) lui disent quoi corriger ; toute autre
    exception reste muette, son texte pourrait porter une adresse."""
    if isinstance(exc, MCPError | UserError):
        return f"{FAILED} {str(exc)[:_FAILURE_MAX]}"
    return FAILED


Asker = Callable[[dict[str, Any], str], ToolRequest]


def _mcp_tool(
    server: MCPServerStreamableHttp,
    remote: Any,
    public: str,
    ask: Asker,
    confirm: Confirmer,
    outcomes: Outcomes,
) -> FunctionTool:
    async def invoke(context: ToolContext[Any], input_json: str) -> str:
        call_id = safe_call_id(context.tool_call_id)
        arguments = tool_arguments(input_json)
        # La décision précède tout appel : un refus ne touche jamais le serveur.
        if not await confirm(ask(arguments, call_id)):
            outcomes.by_call[call_id] = False
            return REFUSED
        try:
            result = await server.call_tool(remote.name, arguments)
        except Exception as exc:
            # Seule la nature de l'erreur va au journal (ni arguments, ni adresse).
            log.warning("companion_openai_tool_failed", tool=public, error=type(exc).__name__)
            outcomes.by_call[call_id] = False
            return _failure(exc)
        outcomes.by_call[call_id] = not result.is_error
        return _output(result)

    return FunctionTool(
        name=public,
        description=str(getattr(remote, "description", "") or ""),
        params_json_schema=_schema(remote),
        on_invoke_tool=invoke,
        # Schémas MCP pris tels quels : le mode strict d'OpenAI les réécrirait, et tous les
        # services compatibles ne le connaissent pas.
        strict_json_schema=False,
    )


async def ossie_tools(
    server: MCPServerStreamableHttp, confirm: Confirmer, outcomes: Outcomes
) -> list[FunctionTool]:
    tools: list[FunctionTool] = []
    for remote in await server.list_tools():
        primitive = str(remote.name)
        public = f"{OSSIE_PREFIX}{primitive}"
        if len(public) > _TOOL_NAME_MAX:
            continue

        def ask(arguments: dict[str, Any], call_id: str, primitive: str = primitive) -> ToolRequest:
            return ToolRequest(primitive, arguments, call_id)

        tools.append(_mcp_tool(server, remote, public, ask, confirm, outcomes))
    return tools


async def external_tools(
    server: MCPServerStreamableHttp, external: ExternalMcp, confirm: Confirmer, outcomes: Outcomes
) -> list[FunctionTool]:
    tools: list[FunctionTool] = []
    # Seuls les outils cochés par l'administrateur pour l'accès retenu sont proposés, dans
    # la version qu'il a validée (ticket 8ef749fc) : la liste du serveur n'est pas relue
    # ici, un outil qu'il ajoute, renomme ou réécrit n'existe pas pour le modèle.
    for remote in external.definitions:
        name = remote.name
        public = f"{external.name}-{name}"
        if name not in external.tools or len(public) > _TOOL_NAME_MAX:
            continue

        def ask(
            arguments: dict[str, Any], call_id: str, name: str = name, owner: str = external.name
        ) -> ToolRequest:
            return ExternalToolRequest(name, arguments, call_id, server=owner)

        tools.append(_mcp_tool(server, remote, public, ask, confirm, outcomes))
    return tools
