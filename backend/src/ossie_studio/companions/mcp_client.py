"""Ce que le serveur d'Ossie-studio demande lui-même à un MCP supplémentaire
(ticket e1c4c9ae) : la liste de ses outils. Elle sert trois fois —

- à la **proposition**, sans accès : l'adresse répond-elle comme un MCP ? ;
- à la **lecture des outils** par l'administrateur, avec son propre accès : la liste
  dans laquelle il coche les outils autorisés ;
- à la **vérification d'un accès** (sur demande, et à l'ouverture d'une session) : le
  jeton de la personne est-il accepté ? ;
- à l'**ouverture d'une session** (ticket 8ef749fc) : chaque outil permis est-il encore
  celui que l'administrateur a validé (`RemoteTool.fingerprint`) ?

Aucun outil n'est jamais appelé d'ici : les appels sont faits par le moteur du
compagnon, dans la session. Transport : HTTP « streamable » seulement (jamais de
processus local, jamais l'ancien transport SSE). Les règles des appels sortants sont
celles de `mcp_net.py`.

Le client MCP rend la même erreur pour un refus d'accès et pour une panne : c'est
`mcp_net.Observation` (les statuts HTTP vus) qui les distingue.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

import structlog
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from ossie_studio.companions.mcp_net import READ_TIMEOUT, Observation, host_of, outbound_client
from ossie_studio.crypto import SecretValue

log = structlog.get_logger(__name__)

# Noms d'outils qu'un administrateur peut cocher : ceux que le moteur du compagnon
# accepte dans la liste d'outils d'un serveur. Un outil au nom différent (un point, par
# exemple) est compté à part et n'est pas proposé.
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

MAX_PAGES = 10
MAX_TOOLS = 500
DESCRIPTION_MAX = 500
# Délai de toute l'opération (connexion, poignée de main, pages).
OPERATION_TIMEOUT = 20.0
# À l'ouverture d'une session : la vérification ne doit pas la retarder.
SESSION_CHECK_TIMEOUT = 6.0

Outcome = Literal["ok", "denied", "blocked", "unreachable", "redirect", "too_large", "not_mcp"]


@dataclass(frozen=True)
class RemoteTool:
    name: str
    description: str
    # Ce que le serveur dit de l'outil. Une indication, jamais une garantie : elle ne
    # fait que pré-remplir la case « lecture seule » de l'administrateur.
    read_only_hint: bool
    # Schéma d'entrée tel que le serveur le donne : il atteint le moteur (descriptions
    # des paramètres comprises), il est donc figé avec la description (ticket 8ef749fc).
    input_schema: dict[str, Any] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return tool_fingerprint(self.description, self.input_schema)


def tool_fingerprint(description: str, input_schema: dict[str, Any]) -> str:
    """Empreinte de ce que le moteur voit d'un outil : sa description (telle que
    l'administrateur la lit) et son schéma d'entrée. Clés triées : l'ordre dans lequel le
    serveur les écrit ne compte pas."""
    canonical = json.dumps(
        {"description": description, "input_schema": input_schema},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class ToolListing:
    outcome: Outcome
    tools: tuple[RemoteTool, ...] = ()
    # Outils au nom non accepté (voir `TOOL_NAME`) : ignorés, comptés pour l'écran.
    ignored: int = 0
    # La liste a été coupée (trop de pages ou trop d'outils).
    truncated: bool = False
    # En-tête du refus d'accès : point de départ de la découverte OAuth.
    www_authenticate: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome == "ok"


def _outcome(observation: Observation) -> Outcome:
    """Pourquoi l'échange a échoué, d'après ce que le transport a vu."""
    if observation.blocked:
        return "blocked"
    if observation.denied:
        return "denied"
    if observation.too_large:
        return "too_large"
    if not observation.answered:
        return "unreachable"
    if observation.redirected and not any(200 <= s < 300 for s in observation.statuses):
        return "redirect"
    return "not_mcp"


def _schema(tool: Any) -> dict[str, Any]:
    schema = getattr(tool, "input_schema", None)
    return dict(schema) if isinstance(schema, dict) else {"type": "object"}


async def list_tools(
    url: str,
    token: SecretValue | None,
    *,
    first_page_only: bool = False,
    max_seconds: float = OPERATION_TIMEOUT,
) -> ToolListing:
    """Lit la liste des outils du MCP à cette adresse, avec ce jeton s'il y en a un.
    Ne lève jamais pour une panne ou un refus du serveur : le résultat dit ce qui s'est
    passé. Le jeton ne va ni dans le résultat ni dans les journaux."""
    observation = Observation()
    headers = {"Authorization": f"Bearer {token.reveal()}"} if token is not None else {}
    tools: dict[str, RemoteTool] = {}
    ignored = 0
    truncated = False
    try:
        async with (
            asyncio.timeout(max_seconds),
            outbound_client(observation, headers) as http,
            Client(
                streamable_http_client(url, http_client=http),
                cache=None,
                read_timeout_seconds=READ_TIMEOUT,
            ) as client,
        ):
            cursor: str | None = None
            for page_number in range(1 if first_page_only else MAX_PAGES):
                page = await client.list_tools(cursor=cursor)
                for tool in page.tools:
                    if not TOOL_NAME.fullmatch(tool.name):
                        ignored += 1
                        continue
                    if len(tools) >= MAX_TOOLS:
                        truncated = True
                        break
                    hint = tool.annotations.read_only_hint if tool.annotations else None
                    tools[tool.name] = RemoteTool(
                        name=tool.name,
                        description=" ".join((tool.description or "").split())[:DESCRIPTION_MAX],
                        read_only_hint=hint is True,
                        input_schema=_schema(tool),
                    )
                cursor = page.next_cursor
                if not cursor or truncated:
                    break
                if page_number == MAX_PAGES - 1:
                    truncated = True
    except Exception as exc:
        # Refus, panne, délai dépassé, réponse qui n'est pas celle d'un MCP : classé par
        # ce que le transport a vu. Seuls l'hôte et la nature de l'erreur sont journalisés.
        outcome = _outcome(observation)
        log.info(
            "companion_mcp_list_failed",
            host=host_of(url),
            outcome=outcome,
            error=type(exc).__name__,
        )
        return ToolListing(outcome=outcome, www_authenticate=observation.www_authenticate)
    return ToolListing(
        outcome="ok",
        tools=tuple(sorted(tools.values(), key=lambda t: t.name)),
        ignored=ignored,
        truncated=truncated,
    )
