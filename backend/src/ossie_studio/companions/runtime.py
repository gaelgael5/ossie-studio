"""Ce qu'Ossie-studio attend d'un moteur de compagnon, quel qu'il soit.

Le gestionnaire de sessions (`sessions.py`) ne connaît que ce contrat ; Copilot
le remplit dans `copilot.py`, et les tests le remplissent avec un moteur simulé.
Un moteur ne reçoit jamais qu'**une** personne par session : son jeton chez le
fournisseur, et l'adresse et le jeton de la surface MCP émis pour elle.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol

from ossie_studio.crypto import SecretValue

EventType = Literal["delta", "message", "tool_start", "tool_end", "error", "done"]


@dataclass(frozen=True)
class CompanionEvent:
    """Un fragment de la réponse, relayé tel quel au navigateur (streaming)."""

    type: EventType
    text: str | None = None
    tool: str | None = None
    tool_call_id: str | None = None
    success: bool | None = None
    code: str | None = None

    def payload(self) -> dict[str, object]:
        data = {
            "type": self.type,
            "text": self.text,
            "tool": self.tool,
            "tool_call_id": self.tool_call_id,
            "success": self.success,
            "code": self.code,
        }
        return {k: v for k, v in data.items() if v is not None}


@dataclass(frozen=True)
class SessionSpec:
    user_id: uuid.UUID
    companion_id: str
    provider_token: SecretValue = field(repr=False)
    mcp_url: str
    mcp_token: SecretValue = field(repr=False)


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
