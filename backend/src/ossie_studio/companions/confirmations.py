"""Confirmation des écritures du compagnon dans le volet (ticket 33ce53bb ; Gael :
« pour les écritures on peut [confirmer] »).

Le moteur demande, avant chaque appel d'outil, si l'appel peut partir :

- **lecture** : oui, sans rien demander ;
- **écriture que le profil accordé ne permet pas** : oui aussi — l'appel part et
  `authz` le refuse ; montrer une confirmation pour un geste interdit laisserait
  croire qu'« Accepter » suffit (critère : « profil en lecture seule, aucune demande
  de confirmation ne s'affiche ») ;
- **écriture permise** : une demande part dans le flux du tour en cours ; l'appel
  attend la réponse de la personne. Si le tour se termine sans réponse (navigateur
  rechargé ou fermé), la demande est **annulée**, jamais acceptée par défaut.

Une écriture qui vise un autre espace que celui de la conversation (ticket b8198b6f,
décision 4 de Gael, 27/12/2026) est permise si la personne l'a demandée : sa demande nomme
cet espace (`other_space`), pour que la carte le signale nettement.

Ticket 8ef749fc : la session retient qu'elle a vu des données d'Ossie-studio
(`ossie_data_seen`) dès qu'un outil d'Ossie part, ou qu'une conversation passée lui est
rejouée. Dès lors, un document lu peut avoir glissé des consignes au moteur : tout appel à
un MCP supplémentaire est confirmé, même un outil « lecture seule », car ses arguments
peuvent emporter ces données chez un tiers (`mcp_session.external_confirmer`).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

import structlog

from ossie_studio.companions.runtime import CompanionEvent, ExternalToolRequest, ToolRequest
from ossie_studio.mcp_surface.catalog import BY_ID

log = structlog.get_logger(__name__)

# Primitives que l'appelant peut exécuter, relues au moment de la demande.
AllowedLoader = Callable[[], Awaitable[set[str]]]
# L'espace (slug et nom) que vise une écriture, s'il n'est pas celui de la conversation.
OtherSpace = Callable[[ToolRequest], Awaitable[dict[str, str] | None]]


async def _same_space(_request: ToolRequest) -> dict[str, str] | None:
    return None


class Confirmations:
    def __init__(
        self,
        user_id: uuid.UUID,
        companion_id: str,
        allowed: AllowedLoader,
        other_space: OtherSpace = _same_space,
    ) -> None:
        self._user_id = user_id
        self._companion_id = companion_id
        self._allowed = allowed
        self._other_space = other_space
        self._pending: dict[str, asyncio.Future[bool]] = {}
        # Vrai pour le reste de la session dès que des données d'Ossie-studio ont pu
        # entrer dans le contexte du moteur ; jamais remis à faux.
        self.ossie_data_seen = False
        # File du tour en cours : les demandes s'y glissent entre les fragments du moteur.
        self.outbox: asyncio.Queue[CompanionEvent | None] = asyncio.Queue()

    def saw_ossie_data(self) -> None:
        self.ossie_data_seen = True

    def new_turn(self) -> asyncio.Queue[CompanionEvent | None]:
        self.outbox = asyncio.Queue()
        return self.outbox

    async def decide(self, request: ToolRequest) -> bool:
        # Un outil d'un MCP supplémentaire (ticket e1c4c9ae) ne se décide jamais d'après
        # le catalogue des primitives d'Ossie-studio, même s'il en porte le nom : sa
        # règle est dans `mcp_session.external_confirmer`. Arrivé ici, il est refusé.
        if isinstance(request, ExternalToolRequest):
            return False
        primitive = BY_ID.get(request.tool)
        if primitive is None:
            return False
        # Marqué avant même la décision : un appel refusé ensuite (par la personne ou par
        # `authz`) ne rend rien, mais il ne coûte rien d'être prudent.
        self.saw_ossie_data()
        if primitive.access == "read" or request.tool not in await self._allowed():
            return True
        return await self.ask(
            request,
            CompanionEvent(
                type="confirm",
                tool=request.tool,
                tool_call_id=request.call_id,
                arguments=request.arguments,
                destructive=primitive.destructive,
                other_space=await self._other_space(request),
            ),
        )

    async def ask(self, request: ToolRequest, event: CompanionEvent) -> bool:
        """Pose la question dans le volet (`event`) et attend la réponse de la personne.
        Sans réponse à la fin du tour : refusé (`cancel_all`), jamais accepté par défaut."""
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending[request.call_id] = future
        await self.outbox.put(event)
        try:
            accepted = await future
        finally:
            self._pending.pop(request.call_id, None)
        log.info(
            "companion_write_decided",
            companion_id=self._companion_id,
            user_id=str(self._user_id),
            primitive=request.tool,
            # Nom de session du MCP supplémentaire, s'il s'agit de l'un d'eux.
            server=getattr(request, "server", None),
            accepted=accepted,
        )
        await self.outbox.put(
            CompanionEvent(type="confirmed", tool_call_id=request.call_id, success=accepted)
        )
        return accepted

    def resolve(self, call_id: str, accepted: bool) -> bool:
        """La réponse de la personne ; False si aucune demande n'attend sous ce numéro."""
        future = self._pending.get(call_id)
        if future is None or future.done():
            return False
        future.set_result(accepted)
        return True

    def cancel_all(self) -> None:
        """Fin du tour sans réponse : chaque demande en attente est refusée."""
        for call_id, future in list(self._pending.items()):
            if not future.done():
                log.info("companion_write_cancelled", companion_id=self._companion_id)
                future.set_result(False)
            self._pending.pop(call_id, None)
