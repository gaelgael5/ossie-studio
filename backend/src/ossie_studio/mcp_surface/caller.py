"""L'appelant d'une requête MCP : qui il est, et pour qui il agit.

La garde d'authentification (`guard.py`) le résout à partir du jeton présenté,
puis le pose dans une variable de contexte lue par les primitives. Deux sortes :

- **clé d'API** (`key`) : compte de service, sans personne pour qui il agit (ni
  brouillon ni écriture) ; droits = le profil agent de la clé, borné par les droits
  actuels de la personne qui l'a émise (décision de Gael, ticket M1 : une clé ne lit
  jamais plus que son émetteur à l'écran) ;
- **connexion OAuth** (`oauth`) : un client agit pour une personne ; droits =
  le profil agent choisi, borné par les capacités de cette personne ;
- **compagnon** (`companion`) : un agent IA hébergé par Ossie-studio converse
  avec une personne et agit pour elle ; mêmes droits qu'une connexion OAuth
  (profil agent accordé ∩ capacités), jamais de publication.

Les résolveurs (un par sorte de jeton) sont branchés par les tickets clés d'API
et OAuth ; sans résolveur, aucun jeton n'est accepté (fermé par défaut).
"""

from __future__ import annotations

import contextvars
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import asyncpg

CallerKind = Literal["key", "oauth", "companion"]


@dataclass(frozen=True)
class McpCaller:
    kind: CallerKind
    # Identifiant de la clé ou de la connexion : sert au journal, jamais le jeton.
    ref: str
    agent_profile_id: uuid.UUID
    # Connexion OAuth ou compagnon : la personne pour qui l'agent agit, et son
    # client (le compagnon : son identifiant au catalogue).
    user_id: uuid.UUID | None = None
    client_id: str | None = None
    # Clé d'API : la personne qui l'a émise. Ses droits, relus à chaque appel, bornent
    # ceux de la clé ; elle n'agit pas pour autant en son nom (`user_id` reste vide).
    issuer_id: uuid.UUID | None = None

    @property
    def rights_holder_id(self) -> uuid.UUID | None:
        """La personne dont les droits bornent l'appelant : celle pour qui il agit,
        sinon celle qui a émis la clé."""
        return self.user_id or self.issuer_id

    def log_fields(self) -> dict[str, str | None]:
        return {
            "caller_kind": self.kind,
            "caller_ref": self.ref,
            "user_id": str(self.user_id) if self.user_id else None,
            "client_id": self.client_id,
        }


class TokenRefusedError(Exception):
    """Jeton reconnu mais inutilisable ici, pour une raison que le client peut
    corriger (expiré → rafraîchir ; autre audience → bon serveur). Le motif est
    rendu dans le 401. Un jeton inconnu ou révoqué ne lève pas : il rend None,
    sans rien qui le distingue."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# Résolveur : (connexion, jeton présenté, adresse de la surface MCP attendue
# comme audience) → appelant, ou None s'il ne le reconnaît pas.
CallerResolver = Callable[[asyncpg.Connection, str, str], Awaitable[McpCaller | None]]

current_caller: contextvars.ContextVar[McpCaller | None] = contextvars.ContextVar(
    "mcp_current_caller", default=None
)
