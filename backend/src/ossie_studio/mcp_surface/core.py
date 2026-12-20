"""Noyau des primitives MCP : contexte d'exécution, refus nommé, déclaration
d'une implémentation (arguments attendus + code)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import asyncpg
from pydantic import BaseModel, ConfigDict
from starlette.datastructures import State

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.models import User


class PrimitiveError(Exception):
    """Refus nommé d'une primitive (code stable + détails), lu par l'agent."""

    def __init__(self, code: str, **detail: object) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class PrimitiveContext:
    conn: asyncpg.Connection
    caller: McpCaller
    # Connexion OAuth : la personne pour qui l'agent agit. Clé d'API : None.
    user: User | None
    state: State
    # La personne dont les droits actuels bornent les lectures : `user`, ou pour une clé
    # d'API la personne qui l'a émise (ticket M1). None : aucun droit.
    rights_user: User | None = None


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Implementation:
    args_model: type[BaseModel]
    run: Callable[[PrimitiveContext, Any], Awaitable[dict[str, Any]]]


def agent_name(ctx: PrimitiveContext) -> str:
    """Le nom de l'agent tel qu'il est tracé (messages de commit, décisions) :
    son client OAuth, sinon la référence de sa connexion ou de sa clé."""
    return ctx.caller.client_id or ctx.caller.ref
