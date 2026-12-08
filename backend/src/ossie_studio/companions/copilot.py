"""Compagnon GitHub Copilot, par le Copilot SDK (`microsoft-copilot-sdk`).

Un seul processus moteur (la CLI Copilot, lancée à la demande) sert toutes les
sessions ; chaque session porte **son** jeton GitHub (option de session, jamais
celle du client), ce qui isole les personnes l'une de l'autre dans le moteur.

Le moteur tourne en mode `empty` : aucun outil intégré (ni shell, ni fichiers, ni
serveur MCP GitHub), et aucune configuration découverte sur disque. Le seul outil
qu'il voit est la surface MCP d'Ossie-studio, déclarée avec le jeton émis pour la
personne. Raison : le ticket interdit tout chemin d'accès qui contourne `/mcp`.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import structlog
from copilot import CopilotClient, RuntimeConnection, ToolSet
from copilot.rpc import PermissionDecisionApproveOnce, PermissionDecisionReject
from copilot.session_events import (
    AssistantMessageData,
    AssistantMessageDeltaData,
    SessionErrorData,
    SessionIdleData,
    ToolExecutionCompleteData,
    ToolExecutionStartData,
)

from ossie_studio.companions import errors
from ossie_studio.companions.copilot_skills import SkillsFolder
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.instructions import session_instructions
from ossie_studio.companions.mcp_copilot import with_external_mcp
from ossie_studio.companions.runtime import CompanionEvent, Confirmer, SessionSpec, ToolRequest
from ossie_studio.crypto import SecretValue
from ossie_studio.forges.github_copilot import check_copilot_access

log = structlog.get_logger(__name__)

# Nom du serveur MCP dans la session : les outils y sont vus « ossie-<primitive> ».
MCP_SERVER = "ossie"

INSTRUCTIONS = (
    "You are a companion inside Ossie-studio, a tool that builds a semantic layer from data "
    "sources versioned in Git spaces. You act for the signed-in user, only through the 'ossie' "
    "tools. Your writes go to the user's draft: nothing is published until the user publishes "
    "it in Ossie-studio, and you can never publish: when asked to publish, say so and point the "
    "user to the publication page of Ossie-studio. Each change you make is confirmed by the user "
    "first; if a change is refused, do not retry it, ask what they want instead. If a tool is "
    "refused for lack of rights, tell the user which right is missing. Answer in the user's "
    "language."
)


def _event(event: Any) -> CompanionEvent | None:
    """Événement du moteur → fragment relayé au navigateur (None : ignoré)."""
    data = event.data
    match data:
        case AssistantMessageDeltaData():
            return CompanionEvent(type="delta", text=data.delta_content)
        case AssistantMessageData():
            return CompanionEvent(type="message", text=data.content)
        case ToolExecutionStartData():
            return CompanionEvent(
                type="tool_start", tool=data.tool_name, tool_call_id=data.tool_call_id
            )
        case ToolExecutionCompleteData():
            return CompanionEvent(
                type="tool_end", tool_call_id=data.tool_call_id, success=data.success
            )
        case SessionErrorData():
            log.warning("companion_copilot_error", error_type=data.error_type)
            return CompanionEvent(type="error", code=errors.COMPANION_TURN_FAILED)
        case SessionIdleData():
            return CompanionEvent(type="done")
    return None


class CopilotSession:
    def __init__(self, session: Any, on_close: Callable[[], None] = lambda: None) -> None:
        self._session = session
        # Ce qui part avec la session : le répertoire de ses skills (ticket e79a0079).
        self._on_close = on_close
        self._queue: asyncio.Queue[CompanionEvent] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        session.on(lambda e: loop.call_soon_threadsafe(self._push, e))

    def _push(self, event: Any) -> None:
        # Les sous-agents du moteur ne parlent pas à la personne.
        if event.agent_id:
            return
        mapped = _event(event)
        if mapped is not None:
            self._queue.put_nowait(mapped)

    async def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        await self._session.send(prompt)
        while True:
            event = await self._queue.get()
            yield event
            if event.type == "done":
                return

    async def close(self) -> None:
        try:
            await self._session.disconnect()
        finally:
            self._on_close()


def permission_handler(confirm: Confirmer) -> Any:
    """Avant chaque appel d'outil, le moteur demande la permission : seuls les outils de
    la surface MCP d'Ossie-studio peuvent passer, et chacun selon `confirm` (lecture :
    tout de suite ; écriture : après « Accepter » dans le volet)."""

    async def on_request(request: Any, _invocation: Any) -> Any:
        if getattr(request, "kind", None) != "mcp" or request.server_name != MCP_SERVER:
            return PermissionDecisionReject(feedback="Only the Ossie-studio tools are available.")
        tool = str(request.tool_name).removeprefix(f"{MCP_SERVER}-")
        ask = ToolRequest(tool, dict(request.args or {}), str(request.tool_call_id or tool))
        if await confirm(ask):
            return PermissionDecisionApproveOnce()
        return PermissionDecisionReject(feedback="The user refused this change.")

    return on_request


# MCP supplémentaires de la personne (ticket e1c4c9ae) : `with_external_mcp` les ajoute
# aux options ci-dessous — un serveur HTTP distant de plus par MCP, avec les seuls outils
# cochés par l'administrateur — et revérifie chacun de leurs appels. Sans MCP
# supplémentaire, les options sont exactement celles-ci ; `ossie` n'est jamais remplacé.
@with_external_mcp
def session_options(spec: SessionSpec) -> dict[str, Any]:
    """Options d'ouverture d'une session pour cette personne (testées sans moteur)."""
    return {
        "github": {"token": spec.provider_token.reveal(), "telemetry_enabled": False},
        "mcp": {
            "servers": {
                MCP_SERVER: {
                    "type": "http",
                    "url": spec.mcp_url,
                    "headers": {"Authorization": f"Bearer {spec.mcp_token.reveal()}"},
                    "tools": ["*"],
                }
            }
        },
        "tools": {"available_tools": ToolSet().add_mcp("*")},
        "enable_config_discovery": False,
        # Toute écriture est bornée par `authz`, tombe dans le brouillon, et n'est faite
        # qu'après confirmation dans le volet (ticket 33ce53bb).
        "permissions": {"on_request": permission_handler(spec.confirm)},
        "events": {"streaming": True},
        # Consignes de base, puis celles du rôle choisi, puis celles de la personne
        # (ticket 89ec7140) : fixées ici, à l'ouverture, pour toute la session.
        "system_message": {"mode": "append", "content": session_instructions(INSTRUCTIONS, spec)},
    }


class CopilotRuntime:
    def __init__(self, http_factory: Callable[[], httpx.AsyncClient]) -> None:
        self._http_factory = http_factory
        self._client: CopilotClient | None = None
        self._starting = asyncio.Lock()

    async def check_access(self, token: SecretValue) -> None:
        await check_copilot_access(self._http_factory, token)

    async def open(self, spec: SessionSpec) -> CopilotSession:
        client = await self._started()
        # Skills d'Ossie (faire des DSL, 08/12/2026) et skills cochées par la personne
        # (ticket e79a0079) : écrites dans un répertoire
        # propre à cette session, donné au moteur avec elle (`copilot_skills.py`). La
        # session le supprime en se fermant, quelle que soit la raison ; une ouverture
        # refusée ou abandonnée ne le laisse pas derrière elle.
        folder = SkillsFolder()
        try:
            folder.write((*spec.builtin_skills, *spec.skills))
            session = await client.create_session(**folder.options(session_options(spec)))
        except BaseException as exc:
            folder.remove()
            if not isinstance(exc, Exception):
                raise
            log.warning("companion_copilot_open_failed", error=type(exc).__name__)
            raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE) from exc
        return CopilotSession(session, on_close=folder.remove)

    async def _started(self) -> CopilotClient:
        async with self._starting:
            if self._client is None:
                # Aucun compte « connecté » côté moteur : il n'utilise que les
                # jetons passés par session. État du moteur hors des volumes.
                client = CopilotClient(
                    mode="empty",
                    github={"use_logged_in_user": False},
                    runtime=RuntimeConnection.for_default(
                        base_directory=tempfile.mkdtemp(prefix="copilot-")
                    ),
                )
                await client.start()
                self._client = client
            return self._client

    async def stop(self) -> None:
        if self._client is not None:
            await self._client.stop()
            self._client = None
