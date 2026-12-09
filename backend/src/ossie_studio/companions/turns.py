"""Un tour du compagnon qui survit à la connexion (Gael, 08/12/2026 : « je travaille
souvent dans le train […] il faut que quand il y a coupure ou même si je ferme mon
navigateur, les demandes qui sont parties persistent jusqu'à l'achèvement complet de la
tâche ; il faut que pour la conversation, si le réseau revient, le système rattrape les
messages manqués »).

Le tour tourne dans une tâche du serveur, détachée de la requête : il consomme toute la
réponse du moteur, la range (conversation, journal) à la fin, que le navigateur soit là
ou non. Chaque fragment reçoit un numéro (`seq`) ; le navigateur qui revient demande la
suite à partir du dernier numéro reçu (`follow`), et voit les fragments manqués puis la
suite en direct.

Un tour par personne et compagnon ; le dernier reste consultable jusqu'au suivant (le
navigateur revenu après la fin voit qu'il est fini et relit la conversation). Un
redémarrage du serveur interrompt les tours en cours : la conversation garde ce qui a été
rangé, rien de plus.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import structlog

from ossie_studio.companions import errors
from ossie_studio.companions.conversation import ReplyRecorder
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import CompanionEvent

log = structlog.get_logger(__name__)

TurnKey = tuple[uuid.UUID, str]
Finish = Callable[[ReplyRecorder], Awaitable[None]]


@dataclass
class TurnJob:
    turn_id: uuid.UUID
    # Le message de la personne, pour le réafficher au navigateur revenu.
    text: str
    attachments: list[dict[str, object]]
    client_turn_id: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    _changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    task: asyncio.Task[None] | None = None

    def state(self) -> dict[str, Any]:
        return {
            "state": "done" if self.done else "running",
            "turn_id": str(self.turn_id),
            "client_turn_id": self.client_turn_id,
            "text": self.text,
            "attachments": self.attachments,
            "events": len(self.events),
        }

    async def _push(self, payload: dict[str, Any] | None) -> None:
        async with self._changed:
            if payload is None:
                self.done = True
            else:
                self.events.append({**payload, "seq": len(self.events)})
            self._changed.notify_all()

    async def follow(self, after: int = 0) -> AsyncIterator[dict[str, Any]]:
        """Les fragments à partir du numéro `after`, puis la suite jusqu'à la fin."""
        index = max(0, after)
        while True:
            async with self._changed:
                while index >= len(self.events) and not self.done:
                    await self._changed.wait()
                batch = self.events[index:]
                finished = self.done
            for payload in batch:
                yield payload
            index += len(batch)
            if finished and index >= len(self.events):
                return

    async def settled(self) -> None:
        """Rend la main une fois le tour fini **et rangé** (réponse et journal écrits) :
        « Nouvelle conversation » l'attend avant de vider (ticket 1c640278)."""
        async with self._changed:
            await self._changed.wait_for(lambda: self.done)


class TurnJobs:
    def __init__(self) -> None:
        self._jobs: dict[TurnKey, TurnJob] = {}
        # Tours acceptés dont la tâche n'est pas encore lancée (ticket 6c37b0a7).
        self._reserved: set[TurnKey] = set()

    def get(self, key: TurnKey) -> TurnJob | None:
        return self._jobs.get(key)

    def _running(self, key: TurnKey) -> bool:
        job = self._jobs.get(key)
        return job is not None and not job.done

    def reserve(self, key: TurnKey) -> None:
        """Retient le tour de la personne avec ce compagnon dès l'acceptation de son
        message, avant toute écriture ; lève `companion_busy` si un tour est déjà retenu
        ou n'a pas fini de se ranger. À rendre (`release`) si le tour ne démarre pas.

        Le verrou de la session ne suffit pas (ticket 6c37b0a7) : il n'est pris qu'au
        premier pas du tour, après l'ouverture de la session et deux écritures en base.
        Un second envoi arrivé entre-temps passait le contrôle : message stocké deux fois,
        et `/turn` désignait le tour refusé pendant que le vrai tournait sans témoin.
        Contrôle et réservation se font ici dans le même pas, sans attente entre les deux."""
        if key in self._reserved or self._running(key):
            raise CompanionError(errors.COMPANION_BUSY)
        self._reserved.add(key)

    def release(self, key: TurnKey) -> None:
        """Rend un tour retenu qui ne démarrera pas (refus de la session, échec avant
        `start`) : sans cela, la personne resterait « occupée » jusqu'au redémarrage."""
        self._reserved.discard(key)

    def start(
        self,
        key: TurnKey,
        turn_id: uuid.UUID,
        text: str,
        attachments: list[dict[str, object]],
        client_turn_id: str,
        events: AsyncIterator[CompanionEvent],
        finish: Finish,
    ) -> TurnJob:
        # Jamais à la place d'un tour encore en cours (ticket 6c37b0a7) : `/turn`
        # désignerait le nouveau, et plus aucun navigateur ne pourrait suivre l'ancien.
        if self._running(key):
            raise CompanionError(errors.COMPANION_BUSY)
        # Le tour retenu devient le tour lancé : c'est lui, désormais, qui retient la clé.
        self._reserved.discard(key)
        job = TurnJob(
            turn_id=turn_id, text=text, attachments=attachments, client_turn_id=client_turn_id
        )

        async def run() -> None:
            recorder = ReplyRecorder()
            try:
                async for event in events:
                    recorder.add(event)
                    await job._push(event.payload())
            except Exception as exc:
                log.warning("companion_turn_failed", error=type(exc).__name__)
                recorder.error = recorder.error or "companion_turn_failed"
                await job._push({"type": "error", "code": "companion_turn_failed"})
                await job._push({"type": "done"})
            finally:
                try:
                    await finish(recorder)
                except Exception as exc:
                    # La réponse n'a pas pu être rangée (base coupée ou, depuis le ticket
                    # 924b77ee, pool épuisé au-delà du délai) : dit ici, la tâche détachée
                    # n'a personne à qui lever. Le tour se termine quand même, ci-dessous.
                    log.error(
                        "companion_turn_not_stored", turn_id=str(turn_id), error=type(exc).__name__
                    )
                finally:
                    await job._push(None)

        # Détachée de la requête : la coupure du navigateur n'arrête que sa lecture.
        job.task = asyncio.create_task(run())
        self._jobs[key] = job
        return job

    async def close_all(self) -> None:
        for job in self._jobs.values():
            if job.task is not None and not job.task.done():
                job.task.cancel()
        self._jobs.clear()
        self._reserved.clear()
