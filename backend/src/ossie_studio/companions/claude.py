"""Compagnon Claude, par le Claude Agent SDK (ticket 9ab86ed6).

Le moteur parle le protocole Anthropic à l'adresse d'une connexion de modèles choisie par
la personne (l'API d'Anthropic en direct, ou la passerelle LiteLLM), avec la clé retenue
pour elle et le modèle qu'elle a choisi. Aucun outil propre au moteur, aucun réglage du
disque : voir `claude_options.py`.

Divergence volontaire avec Copilot (`copilot.py`), qui sert toutes les sessions par un seul
processus : ici **un sous-processus par session**. Le SDK n'a pas d'option de session pour
la clé, l'adresse ou les en-têtes : ils passent par l'environnement du sous-processus, qui
ne peut donc servir qu'une personne. Conséquence assumée : la mémoire d'un processus Claude
Code par session ouverte (fermée sur inactivité, `sessions.IDLE_SECONDS`).
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import structlog
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from ossie_studio.companions import errors
from ossie_studio.companions.claude_mcp import external_prompt, relay_servers
from ossie_studio.companions.claude_options import (
    TOOL_PREFIX,
    SessionFolder,
    build_env,
    session_options,
)
from ossie_studio.companions.claude_skills import SKILL_TOOL_NAME, SessionSkills
from ossie_studio.companions.copilot import INSTRUCTIONS
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import CompanionEvent, SessionSpec
from ossie_studio.crypto import SecretValue

log = structlog.get_logger(__name__)

# Ce qu'un tour abandonné en route a encore à rendre, au plus, avant le suivant.
DRAIN_SECONDS = 30.0


def turn_error_code(status: int | None, engine_error: str | None, text: str) -> str:
    """Le code à montrer pour un tour refusé par le service derrière la connexion. Lu sur
    le statut HTTP et le type d'erreur du moteur, jamais en relayant son texte (il porte le
    message brut de la passerelle et son adresse)."""
    if status == 401 or (engine_error == "authentication_failed" and status is None):
        return errors.COMPANION_KEY_REFUSED
    # 403 : la clé est connue mais n'a pas droit à ce modèle (LiteLLM, Anthropic) ;
    # 404 et « model_not_found » : le modèle n'existe pas derrière cette adresse.
    if status in (403, 404) or engine_error == "model_not_found":
        return errors.COMPANION_MODEL_REFUSED
    if status in (402, 429) or engine_error in ("rate_limit", "billing_error"):
        return errors.COMPANION_LIMIT_REACHED
    # LiteLLM rend un plafond de dépense atteint en 400, comme une requête mal formée :
    # seul son message les distingue. Lu ici pour en tirer le code, jamais relayé.
    if status == 400 and "budget" in text.lower():
        return errors.COMPANION_LIMIT_REACHED
    if (status is not None and status >= 500) or (
        status is None and engine_error in ("server_error", "unknown")
    ):
        return errors.COMPANION_PROVIDER_UNAVAILABLE
    return errors.COMPANION_TURN_FAILED


def shown_tool(name: str) -> str:
    """Le nom d'outil relayé au volet, le même qu'avec Copilot (ticket 038ecb28) : la
    primitive d'Ossie-studio, `skill` pour l'outil des skills, `<serveur>-<outil>` pour un
    MCP supplémentaire. Affichage seulement : aucune décision n'en dépend."""
    if name.startswith(TOOL_PREFIX):
        return name.removeprefix(TOOL_PREFIX)
    if name == SKILL_TOOL_NAME:
        return "skill"
    server, separator, tool = name.removeprefix("mcp__").partition("__")
    return f"{server}-{tool}" if name.startswith("mcp__") and separator else name


class TurnReader:
    """Messages du moteur → fragments relayés au navigateur, pour un tour. Les messages
    d'un sous-agent ne parlent pas à la personne ; un refus du service ne relaie que son
    code, à la fin du tour."""

    def __init__(self) -> None:
        self._engine_error: str | None = None

    def read(self, message: Any) -> list[CompanionEvent]:
        match message:
            case StreamEvent(parent_tool_use_id=None):
                return self._delta(message.event)
            case AssistantMessage(parent_tool_use_id=None):
                return self._assistant(message)
            case UserMessage(parent_tool_use_id=None) if isinstance(message.content, list):
                return [
                    CompanionEvent(
                        type="tool_end", tool_call_id=block.tool_use_id, success=not block.is_error
                    )
                    for block in message.content
                    if isinstance(block, ToolResultBlock)
                ]
            case ResultMessage():
                return self._result(message)
        return []

    @staticmethod
    def _delta(event: dict[str, Any]) -> list[CompanionEvent]:
        delta = event.get("delta") if event.get("type") == "content_block_delta" else None
        if isinstance(delta, dict) and delta.get("type") == "text_delta":
            return [CompanionEvent(type="delta", text=str(delta.get("text", "")))]
        return []

    def _assistant(self, message: AssistantMessage) -> list[CompanionEvent]:
        if message.error is not None:
            # Le texte d'un message d'erreur est fabriqué par le moteur à partir de la
            # réponse du service : il n'est pas relayé (ni à l'écran, ni dans la conversation).
            self._engine_error = str(message.error)
            return []
        events: list[CompanionEvent] = []
        text = "".join(b.text for b in message.content if isinstance(b, TextBlock))
        if text:
            events.append(CompanionEvent(type="message", text=text))
        for block in message.content:
            if isinstance(block, ToolUseBlock):
                tool = shown_tool(block.name)
                events.append(CompanionEvent(type="tool_start", tool=tool, tool_call_id=block.id))
        return events

    def _result(self, message: ResultMessage) -> list[CompanionEvent]:
        if not message.is_error and self._engine_error is None:
            return []
        code = turn_error_code(message.api_error_status, self._engine_error, message.result or "")
        log.warning(
            "companion_claude_turn_refused",
            status=message.api_error_status,
            engine_error=self._engine_error,
            subtype=message.subtype,
            code=code,
        )
        return [CompanionEvent(type="error", code=code)]


class ClaudeSession:
    def __init__(self, client: Any, folder: SessionFolder) -> None:
        self._client = client
        self._folder = folder
        # Un tour abandonné avant sa fin laisse ses derniers messages dans le flux du
        # moteur : le tour suivant les lit d'abord, sinon il rendrait la fin du précédent.
        self._unfinished = False
        # Le moteur s'est arrêté ou son flux est coupé (processus tué, mémoire) : la
        # session ne servira plus. Le gestionnaire de sessions la remplace au tour suivant
        # (`sessions._prepare`), par une session neuve qui reçoit la reprise de la
        # conversation — plutôt qu'une reconnexion ici, qui perdrait le fil sans le dire.
        self.broken = False

    async def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        try:
            if self._unfinished:
                await self._drain()
            self._unfinished = True
            await self._client.query(prompt)
            reader = TurnReader()
            async for message in self._client.receive_response():
                for event in reader.read(message):
                    yield event
            self._unfinished = False
        except Exception as exc:
            self.broken = True
            log.warning("companion_claude_engine_failed", error=type(exc).__name__)
            yield CompanionEvent(type="error", code=errors.COMPANION_PROVIDER_UNAVAILABLE)
        yield CompanionEvent(type="done")

    async def _drain(self) -> None:
        with contextlib.suppress(Exception):
            await self._client.interrupt()
        try:
            async with asyncio.timeout(DRAIN_SECONDS):
                async for _message in self._client.receive_response():
                    pass
        except TimeoutError:
            log.warning("companion_claude_drain_timeout")
        self._unfinished = False

    async def close(self) -> None:
        try:
            await self._client.disconnect()
        finally:
            # Le répertoire de la session part avec elle, quelle que soit la raison de la
            # fermeture (inactivité, « Nouvelle conversation », arrêt, retrait) — et même
            # si le moteur n'a pas pu être arrêté proprement.
            self._folder.remove()


ClientFactory = Callable[[ClaudeAgentOptions], Any]


class ClaudeRuntime:
    """`client_factory` et `root` : pour les tests (un faux client, un répertoire jetable)."""

    def __init__(
        self, client_factory: ClientFactory = ClaudeSDKClient, root: Path | None = None
    ) -> None:
        self._client_factory = client_factory
        self._root = root
        self._own_root: Path | None = None

    async def check_access(self, token: SecretValue) -> None:
        """Rien à vérifier avant d'ouvrir : un appel de vérification coûterait un appel
        facturé, et une passerelle n'ouvre pas toujours sa liste de modèles à toutes les
        clés. Une clé refusée est dite clairement au premier tour (`COMPANION_KEY_REFUSED`)."""
        return None

    def _parent(self) -> Path:
        if self._root is not None:
            return self._root
        if self._own_root is None:
            # Une racine par processus du serveur, retirée à son arrêt (`stop`).
            self._own_root = Path(tempfile.mkdtemp(prefix="ossie-claude-"))
        return self._own_root

    async def open(self, spec: SessionSpec) -> ClaudeSession:
        if spec.connection is None or not spec.model:
            # Le gestionnaire de sessions ne l'ouvre jamais ainsi ; fermé par défaut.
            raise CompanionError(errors.COMPANION_CHOICE_REQUIRED)
        folder = SessionFolder.create(self._parent())
        try:
            # Les mêmes skills que Copilot (celles d'Ossie, puis celles cochées par la
            # personne) et ses MCP supplémentaires tels que `mcp_session` les a choisis
            # (ticket 038ecb28) : servis par des serveurs en processus, propres à la session.
            skills = SessionSkills((*spec.builtin_skills, *spec.skills))
            servers = {**skills.servers(), **relay_servers(spec.extra_mcp)}
            appendix = "\n\n".join(
                part for part in (skills.instructions(), external_prompt(spec.extra_mcp)) if part
            )
            # Les mêmes consignes de base que Copilot : elles ne disent rien du moteur,
            # seulement les règles d'Ossie-studio (outils « ossie », brouillon,
            # confirmation de chaque écriture, jamais de publication).
            folder.write(spec, INSTRUCTIONS, appendix)
            options = session_options(spec, folder, build_env(spec, folder), servers)
            client = self._client_factory(options)
            await client.connect()
        except BaseException as exc:
            # Ouverture refusée ou abandonnée (navigateur parti, arrêt) : rien ne reste.
            folder.remove()
            if not isinstance(exc, Exception):
                raise
            log.warning("companion_claude_open_failed", error=type(exc).__name__)
            raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE) from exc
        return ClaudeSession(client, folder)

    async def stop(self) -> None:
        # Chaque session arrête son propre processus (`ClaudeSession.close`) ; reste la
        # racine des répertoires de session de ce processus du serveur.
        if self._own_root is not None:
            # À l'arrêt du serveur, un reste non supprimable n'a plus personne à prévenir :
            # les jetons MCP qu'il contient sont révoqués par la fermeture des sessions.
            shutil.rmtree(self._own_root, ignore_errors=True)
            self._own_root = None
