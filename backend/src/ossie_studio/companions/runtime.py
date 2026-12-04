"""Ce qu'Ossie-studio attend d'un moteur de compagnon, quel qu'il soit.

Le gestionnaire de sessions (`sessions.py`) ne connaît que ce contrat ; Copilot
le remplit dans `copilot.py`, et les tests le remplissent avec un moteur simulé.
Un moteur ne reçoit jamais qu'**une** personne par session : son jeton chez le
fournisseur, et l'adresse et le jeton de la surface MCP émis pour elle.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from ossie_studio.crypto import SecretValue

EventType = Literal[
    "delta", "message", "tool_start", "tool_end", "confirm", "confirmed", "error", "done"
]


@dataclass(frozen=True)
class CompanionEvent:
    """Un fragment de la réponse, relayé tel quel au navigateur (streaming)."""

    type: EventType
    text: str | None = None
    tool: str | None = None
    tool_call_id: str | None = None
    success: bool | None = None
    code: str | None = None
    # Demande de confirmation d'une écriture (ticket 33ce53bb) : ses arguments, et si
    # la primitive est marquée destructrice.
    arguments: dict[str, Any] | None = None
    destructive: bool | None = None

    def payload(self) -> dict[str, object]:
        data = {
            "type": self.type,
            "text": self.text,
            "tool": self.tool,
            "tool_call_id": self.tool_call_id,
            "success": self.success,
            "code": self.code,
            "arguments": self.arguments,
            "destructive": self.destructive,
        }
        return {k: v for k, v in data.items() if v is not None}


@dataclass(frozen=True)
class ToolRequest:
    """Le compagnon veut appeler cet outil de la surface MCP (nom de la primitive)."""

    tool: str
    arguments: dict[str, Any]
    call_id: str


# Rend True si l'appel peut partir. Le moteur l'appelle AVANT chaque appel d'outil ;
# c'est le gestionnaire de sessions qui décide (lecture : oui ; écriture : la personne).
Confirmer = Callable[[ToolRequest], Awaitable[bool]]


async def _no_confirmation(_request: ToolRequest) -> bool:
    return False


@dataclass(frozen=True)
class SessionSpec:
    user_id: uuid.UUID
    companion_id: str
    provider_token: SecretValue = field(repr=False)
    mcp_url: str
    mcp_token: SecretValue = field(repr=False)
    # Fermé par défaut : sans décideur branché, aucun outil ne part.
    confirm: Confirmer = field(default=_no_confirmation, repr=False)
    # Personnalisation de la personne (ticket 89ec7140), lue une fois à l'ouverture de
    # la session : les consignes du rôle qu'elle a choisi, puis les siennes. Vides : le
    # moteur ne reçoit que ses consignes de base. Assemblées par `instructions.py`.
    role_instructions: str = field(default="", repr=False)
    personal_instructions: str = field(default="", repr=False)
    # Skills que la personne a cochées et qui sont encore publiques (ticket e79a0079),
    # lues elles aussi une fois à l'ouverture. Chaque moteur les met sous la forme qu'il
    # attend (Copilot : `copilot_skills.py`). Vide : le moteur ne charge aucune skill.
    skills: tuple[SessionSkill, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class SessionSkill:
    """Une skill donnée à une session, au format des Agent Skills : le contenu d'un
    `SKILL.md`. Que du texte : une skill ne porte ni outil, ni fichier, ni droit."""

    name: str
    description: str = field(repr=False)
    instructions: str = field(repr=False)


class RuntimeSession(Protocol):
    def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        """Envoie un message et rend la réponse au fil de l'eau, jusqu'à `done`."""
        ...

    async def close(self) -> None: ...


class CompanionRuntime(Protocol):
    async def open(self, spec: SessionSpec) -> RuntimeSession:
        """Ouvre une session. Lève `CompanionError` si le fournisseur la refuse."""
        ...

    async def check_access(self, token: SecretValue) -> None:
        """Vérifie le jeton de la personne chez le fournisseur avant d'ouvrir.
        Lève `CompanionError` (révoqué, sans licence, fournisseur injoignable)."""
        ...

    async def stop(self) -> None: ...
