"""Ce qu'Ossie-studio attend d'un moteur de compagnon, quel qu'il soit.

Le gestionnaire de sessions (`sessions.py`) ne connaît que ce contrat ; Copilot
le remplit dans `copilot.py`, Claude dans `claude.py` (ticket 9ab86ed6), et les tests
le remplissent avec un moteur simulé. Un moteur ne reçoit jamais qu'**une** personne
par session : son jeton chez le fournisseur, et l'adresse et le jeton de la surface MCP
émis pour elle — plus, pour un moteur sur une connexion de modèles, la connexion et le
modèle qu'elle a choisis.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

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
    # Demande de confirmation : l'espace visé (slug et nom), quand ce n'est pas celui de la
    # conversation (ticket b8198b6f). Absent : le même, ou rien à en dire.
    other_space: dict[str, str] | None = None
    # Erreur d'un tour dont le message n'a jamais atteint le moteur (session fermée ou
    # occupée au premier pas, ticket b44dd67c) : le message n'est pas rejoué. Jamais
    # transmis au navigateur.
    undelivered: bool = False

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
            "other_space": self.other_space,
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
class SessionConnection:
    """La connexion de modèles d'une session (moteur Claude, ticket 9ab86ed6) : l'adresse
    où parler au modèle, et l'en-tête d'identité que la connexion nomme (vide : aucun),
    avec la valeur qui désigne la personne dans la console de la passerelle. La clé
    retenue n'y est pas : c'est le `provider_token` de la session."""

    connection_id: uuid.UUID
    base_url: str
    identity_header: str = ""
    identity_value: str = field(default="", repr=False)


@dataclass(frozen=True)
class SessionSpec:
    user_id: uuid.UUID
    companion_id: str
    # Le secret de la personne chez le fournisseur : son jeton GitHub pour Copilot ; pour
    # un moteur sur une connexion de modèles (ticket 9ab86ed6), la clé retenue pour elle
    # (`connections.resolve_connection_key`). Gardé à cette place plutôt qu'en champ de
    # `connection` : Copilot et ses tests construisent la spécification par position.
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
    # Skills livrées par Ossie (faire des DSL, 08/12/2026), données à chaque session en plus
    # de celles cochées ; une skill cochée du même nom les remplace (`dsl_skills.py`).
    builtin_skills: tuple[SessionSkill, ...] = field(default=(), repr=False)
    # MCP supplémentaires (ticket e1c4c9ae) : ceux que la personne a activés parmi le
    # catalogue validé par l'administrateur, avec leurs outils autorisés et son accès.
    # Lus une fois à l'ouverture (`mcp_session.py`). Vide : la session n'a que le MCP
    # d'Ossie-studio, qui, lui, est toujours là (`mcp_url`, `mcp_token`).
    extra_mcp: tuple[ExternalMcp, ...] = field(default=(), repr=False)
    # Connexion de modèles et modèle choisis par la personne (ticket 9ab86ed6), relus et
    # revérifiés côté serveur à chaque ouverture (`choice.py`). Copilot n'a pas de
    # connexion : None.
    connection: SessionConnection | None = field(default=None, repr=False)
    # Pour Copilot (ticket 6f84fe9f), le modèle choisi par la personne parmi ceux que le
    # moteur lui propose ; vide : le modèle par défaut du moteur, comme avant. Le moteur le
    # revérifie à l'ouverture contre la liste de la personne (`ModelCatalog`).
    model: str = ""


@dataclass(frozen=True)
class SessionSkill:
    """Une skill donnée à une session, au format des Agent Skills : le contenu d'un
    `SKILL.md`. Que du texte : une skill ne porte ni outil, ni fichier, ni droit."""

    name: str
    description: str = field(repr=False)
    instructions: str = field(repr=False)


@dataclass(frozen=True)
class ToolDefinition:
    """Ce que le moteur voit d'un outil d'un MCP supplémentaire : la description et le
    schéma d'entrée figés à la validation par l'administrateur (ticket 8ef749fc), jamais
    ce que le serveur en dit au moment de la session."""

    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExternalMcp:
    """Un MCP distant branché sur la session en plus de celui d'Ossie-studio (ticket
    e1c4c9ae). HTTP distant seulement : il n'existe ni commande ni type de transport."""

    # Nom du serveur dans la session : tiré d'un identifiant (`x` + 8 chiffres
    # hexadécimaux), jamais du libellé libre, jamais « ossie ».
    name: str
    # Libellé du catalogue, pour l'écran et les consignes.
    label: str
    url: str
    # Les seuls outils que le compagnon peut appeler : ceux cochés par l'administrateur.
    tools: frozenset[str]
    # Parmi eux, ceux qu'il a marqués « lecture seule » : sans confirmation tant que la
    # session n'a lu aucune donnée d'Ossie-studio (ticket 8ef749fc).
    # Tout autre appel est confirmé dans le volet.
    read_only: frozenset[str] = frozenset()
    # L'accès de la personne (`Authorization: Bearer`) ; None : serveur ouvert.
    token: SecretValue | None = field(default=None, repr=False)
    # Accès OAuth : rend un jeton renouvelé quand le serveur refuse celui-ci en cours de
    # session (None : rien à renouveler, ou renouvellement impossible).
    renew: Callable[[], Awaitable[SecretValue | None]] | None = field(default=None, repr=False)
    # L'accès retenu à l'ouverture (ticket 21ea221f) : « individual » (celui de la
    # personne) ou « global » (celui fourni par l'administrateur, pour tout le monde).
    # `tools`, `read_only` et `token` sont déjà ceux de cet accès : un moteur n'a rien à
    # choisir, il branche ce qu'il reçoit.
    access: str = "individual"
    # Les outils tels que le moteur les présente au modèle : ceux de `tools`, avec leur
    # version validée (ticket 8ef749fc). Un outil sans définition n'est pas présenté.
    definitions: tuple[ToolDefinition, ...] = ()


@dataclass(frozen=True)
class ExternalToolRequest(ToolRequest):
    """Le compagnon veut appeler un outil d'un MCP supplémentaire (`server` : son nom
    dans la session). Jamais confondu avec une primitive d'Ossie-studio, même homonyme."""

    server: str = ""


@dataclass(frozen=True)
class ExternalConfirm(CompanionEvent):
    """Demande de confirmation d'un appel à un MCP supplémentaire ; `server` : son
    libellé, pour que la personne sache où part l'appel."""

    server: str | None = None

    def payload(self) -> dict[str, object]:
        data = super().payload()
        if self.server is not None:
            data["server"] = self.server
        return data


@dataclass(frozen=True)
class EngineModel:
    """Un modèle que le moteur propose à une personne (ticket 6f84fe9f) : l'identifiant
    passé tel quel à l'ouverture d'une session, et le nom lisible montré dans le volet."""

    id: str
    name: str = ""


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


@runtime_checkable
class ModelCatalog(Protocol):
    """Un moteur qui propose lui-même ses modèles à chaque personne (Copilot, ticket
    6f84fe9f), au lieu des connexions de modèles réglées par un administrateur."""

    async def models(self, token: SecretValue) -> list[EngineModel]:
        """Les modèles proposés au titulaire de `token`, et à lui seul : jamais une liste
        partagée entre personnes. Lève `CompanionError(COMPANION_MODELS_UNAVAILABLE)` si
        la liste ne peut pas être lue."""
        ...
