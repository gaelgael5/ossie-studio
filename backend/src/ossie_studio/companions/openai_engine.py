"""Compagnon « OpenAI et compatibles », par l'OpenAI Agents SDK (ticket a9f3cfea).

Le moteur parle le protocole OpenAI **Chat Completions** (décision 2 : la seule API que
Mammouth, LiteLLM, Ollama et vLLM ont en commun, l'API Responses est hors du ticket) à
l'adresse d'une connexion choisie par la personne, avec la clé retenue pour elle et le
modèle qu'elle a choisi. Son client (`openai_client.py`) et ses outils (`openai_tools.py`)
sont propres à la session.

Divergences volontaires avec les deux autres moteurs :

- avec Copilot et Claude, un programme à part tient la conversation ; ici, le SDK tourne
  dans le processus du serveur et Chat Completions ne garde rien d'un appel à l'autre. La
  session tient donc elle-même la conversation (`OpenAISession._history`), et ne l'avance
  qu'à la fin d'un tour réussi : un tour refusé ou abandonné ne laisse pas derrière lui un
  appel d'outil sans réponse, que le service refuserait au tour suivant ;
- aucun processus par session (contrairement à Claude) : rien de propre à la personne ne
  passe par un environnement, son client et ses connexions MCP vivent dans la session.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any

import openai
import structlog
from agents import Agent, ItemHelpers, Runner, Tool
from agents.models.openai_chatcompletions import OpenAIChatCompletionsModel
from agents.stream_events import StreamEvent

from ossie_studio.companions import errors
from ossie_studio.companions.copilot import INSTRUCTIONS
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.instructions import session_instructions
from ossie_studio.companions.mcp_session import external_instructions
from ossie_studio.companions.openai_client import disable_tracing, run_config, session_client
from ossie_studio.companions.openai_mcp import McpLink
from ossie_studio.companions.openai_skills import skills_tool
from ossie_studio.companions.openai_tools import OSSIE_PREFIX, Outcomes, safe_call_id
from ossie_studio.companions.runtime import CompanionEvent, SessionSpec
from ossie_studio.crypto import SecretValue

log = structlog.get_logger(__name__)

# Allers-retours modèle ↔ outils dans un tour, au plus : un modèle qui boucle sur un outil
# s'arrête avec un message, au lieu de consommer sans fin la clé de la personne.
MAX_TURNS = 30

# « Ce modèle ne sait pas appeler d'outils », tel que le disent les services courants :
# Ollama (« does not support tools »), OpenRouter (« No endpoints found that support tool
# use »), vLLM (« "auto" tool choice requires --enable-auto-tool-choice »).
_NO_TOOLS = re.compile(
    r"support[a-z]*\W+(?:\w+\W+){0,3}tool"
    r"|tool\w*\W+(?:\w+\W+){0,3}support"
    r"|enable-auto-tool-choice",
    re.IGNORECASE,
)


def _service_text(exc: openai.APIStatusError) -> str:
    return f"{exc.message} {exc.body}"


def turn_error_code(exc: BaseException) -> str:
    """Le code à montrer pour un tour refusé par le service derrière la connexion. Lu sur le
    statut HTTP, jamais en relayant le texte du service (il cite parfois un morceau de la
    clé, l'adresse ou le message brut de la passerelle)."""
    if isinstance(exc, openai.APIStatusError):
        status, text = exc.status_code, _service_text(exc)
        # Avant « modèle refusé » : OpenRouter dit « pas d'outils » par un 404.
        if status in (400, 404, 422) and _NO_TOOLS.search(text):
            return errors.COMPANION_MODEL_NO_TOOLS
        if status == 401:
            return errors.COMPANION_KEY_REFUSED
        # 403 : la clé n'a pas droit à ce modèle (LiteLLM) ; 404 : modèle inconnu ici.
        if status in (403, 404):
            return errors.COMPANION_MODEL_REFUSED
        if status in (402, 429):
            return errors.COMPANION_LIMIT_REACHED
        # LiteLLM rend un plafond de dépense atteint en 400 : seul son texte le distingue.
        if status == 400 and "budget" in text.lower():
            return errors.COMPANION_LIMIT_REACHED
        if status >= 500:
            return errors.COMPANION_PROVIDER_UNAVAILABLE
        return errors.COMPANION_TURN_FAILED
    if isinstance(exc, openai.APIConnectionError):  # injoignable, délai dépassé
        return errors.COMPANION_PROVIDER_UNAVAILABLE
    return errors.COMPANION_TURN_FAILED


def _get(item: Any, key: str) -> str:
    value = item.get(key) if isinstance(item, dict) else getattr(item, key, None)
    return str(value or "")


class TurnReader:
    """Événements du SDK → fragments relayés au navigateur, pour un tour."""

    def __init__(self, outcomes: Outcomes) -> None:
        self._outcomes = outcomes

    def read(self, event: StreamEvent) -> list[CompanionEvent]:
        if event.type == "raw_response_event":
            data = event.data
            if getattr(data, "type", "") == "response.output_text.delta":
                return [CompanionEvent(type="delta", text=str(getattr(data, "delta", "")))]
            return []
        if event.type != "run_item_stream_event":
            return []
        raw = event.item.raw_item
        match event.name:
            case "message_output_created":
                text = ItemHelpers.text_message_output(event.item)  # type: ignore[arg-type]
                return [CompanionEvent(type="message", text=text)] if text else []
            case "tool_called":
                # Les outils d'Ossie s'affichent sous le nom de leur primitive, comme avec
                # Claude ; ceux d'un MCP supplémentaire sous « <serveur>-<outil> ».
                tool = _get(raw, "name").removeprefix(OSSIE_PREFIX)
                call_id = safe_call_id(_get(raw, "call_id"))
                return [CompanionEvent(type="tool_start", tool=tool, tool_call_id=call_id)]
            case "tool_output":
                call_id = safe_call_id(_get(raw, "call_id"))
                success = self._outcomes.pop(call_id)
                return [CompanionEvent(type="tool_end", tool_call_id=call_id, success=success)]
        return []


class OpenAISession:
    def __init__(
        self, agent: Agent[Any], client: openai.AsyncOpenAI, link: McpLink, outcomes: Outcomes
    ) -> None:
        self._agent = agent
        self._client = client
        self._link = link
        self._outcomes = outcomes
        self._history: list[Any] = []

    async def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        turn_input = [*self._history, {"role": "user", "content": prompt}]
        result = Runner.run_streamed(
            self._agent, turn_input, max_turns=MAX_TURNS, run_config=run_config()
        )
        reader = TurnReader(self._outcomes)
        try:
            async for event in result.stream_events():
                for companion_event in reader.read(event):
                    yield companion_event
            self._history = result.to_input_list()
        except Exception as exc:
            code = turn_error_code(exc)
            status = exc.status_code if isinstance(exc, openai.APIStatusError) else None
            log.warning(
                "companion_openai_turn_refused",
                status=status,
                error=type(exc).__name__,
                code=code,
            )
            yield CompanionEvent(type="error", code=code)
        finally:
            # Tour abandonné (navigateur parti, session fermée) : l'exécution s'arrête là,
            # rien n'en est gardé dans la conversation.
            if not result.is_complete:
                result.cancel()
            self._outcomes.by_call.clear()
        yield CompanionEvent(type="done")

    async def close(self) -> None:
        try:
            await self._link.stop()
        finally:
            await self._client.close()


class OpenAIRuntime:
    def __init__(self) -> None:
        # Fait dès la création du moteur, avant toute session (voir `openai_client`).
        disable_tracing()

    async def check_access(self, token: SecretValue) -> None:
        """Rien à vérifier avant d'ouvrir, comme pour Claude : un appel de vérification
        serait facturé, et une clé refusée est dite clairement au premier tour."""
        return None

    async def open(self, spec: SessionSpec) -> OpenAISession:
        if spec.connection is None or not spec.model:
            # Le gestionnaire de sessions ne l'ouvre jamais ainsi ; fermé par défaut.
            raise CompanionError(errors.COMPANION_CHOICE_REQUIRED)
        outcomes = Outcomes()
        link = McpLink(spec, outcomes)
        client: openai.AsyncOpenAI | None = None
        try:
            client = session_client(spec)
            connected = await link.start()
            skill_tool, skill_text = skills_tool(spec)
            tools: list[Tool] = [*connected.tools, *([skill_tool] if skill_tool else [])]
            # Les mêmes consignes de base que Copilot et Claude, puis rôle et consignes
            # personnelles (ticket 89ec7140), skills, MCP supplémentaires réellement joints.
            text = "\n\n".join(
                part
                for part in (
                    session_instructions(INSTRUCTIONS, spec),
                    skill_text,
                    external_instructions(connected.externals),
                )
                if part
            )
            agent: Agent[Any] = Agent(
                name="ossie-companion",
                instructions=text,
                # Une instance de modèle, jamais un nom : un nom serait résolu par le
                # fournisseur par défaut du SDK, donc par son client global.
                model=OpenAIChatCompletionsModel(model=spec.model, openai_client=client),
                tools=tools,
            )
        except BaseException as exc:
            # Ouverture refusée ou abandonnée : ni connexion MCP, ni client ne restent.
            await link.stop()
            if client is not None:
                await client.close()
            if not isinstance(exc, Exception):
                raise
            log.warning("companion_openai_open_failed", error=type(exc).__name__)
            raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE) from exc
        log.info(
            "companion_openai_session_opened",
            tools=len(tools),
            externals=[e.name for e in connected.externals],
        )
        return OpenAISession(agent, client, link, outcomes)

    async def stop(self) -> None:
        # Chaque session ferme son client et ses connexions (`OpenAISession.close`).
        return None
