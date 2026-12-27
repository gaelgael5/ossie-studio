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

Un tour par personne et compagnon à la fois, jamais deux (tickets 6c37b0a7, 88e928a7 :
le fil et le journal d'un tour ne se mêlent pas à ceux d'un autre). Un message arrivé
pendant un tour n'est plus refusé « occupé » : il attend son tour dans une file, côté
serveur (ticket b44dd67c, Gael le 10/12/2026 : « Faire attendre le second »), et part
tout seul, dans l'ordre d'arrivée, une fois le tour précédent fini et rangé — même si le
navigateur s'est fermé entre-temps, comme un tour déjà lancé (citation ci-dessus). Son
flux commence par `queued`, puis `started` quand son tour commence ; la file est bornée
(réglage `queue_max` du compagnon, `MAX_WAITING` par défaut).

Une conversation par espace (ticket b8198b6f, Gael 27/12/2026), mais toujours une seule
réponse à la fois par personne et compagnon, tous espaces confondus : les appels d'outils
de l'agent n'arrivent qu'avec la personne et le compagnon, et se rattachent au tour en
cours ; deux réponses en même temps fausseraient le journal. La file est donc commune, et
chaque tour porte l'espace de son envoi (`TurnJob.space_id`), qui ne change plus.

Un tour qui ne reçoit plus aucune activité pendant le délai réglé dans le back-office du
compagnon (`turn_idle_minutes`) se termine en erreur (`companion_turn_stalled`), se range
comme tout tour, et la file repart (retours de Gael du 11/12/2026). L'activité, c'est
chaque fragment du tour (texte, appel ou résultat d'outil, demande de confirmation…) et
chaque outil d'Ossie qui s'exécute pour la personne avec ce compagnon (`tool_running`).
Pas une durée totale : un long travail actif n'est jamais coupé. Pendant qu'une écriture
attend la confirmation de la personne (entre `confirm` et `confirmed`), le délai est
suspendu ; il repart en entier à sa réponse (second tour de revue, 11/12/2026). Une
confirmation n'a pas d'échéance à elle : elle attend la réponse ou la fin du tour.

Le dernier tour lancé reste consultable jusqu'au suivant (le navigateur revenu après la
fin voit qu'il est fini et relit la conversation), et quelques tours récents le restent
par l'identifiant que le navigateur leur a donné (`find`). Un redémarrage du serveur
interrompt les tours en cours et vide la file : la conversation garde ce qui a été rangé,
rien de plus.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import structlog

from ossie_studio.companions import errors
from ossie_studio.companions.conversation import ALL_SPACES, ReplyRecorder, SpaceScope
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import CompanionEvent
from ossie_studio.companions.settings import QUEUE_MAX, TURN_IDLE_MINUTES

log = structlog.get_logger(__name__)

TurnKey = tuple[uuid.UUID, str]
Finish = Callable[[ReplyRecorder], Awaitable[None]]
# Ce qui se fait quand vient le tour d'un message en attente, et non à son envoi : ouvrir
# la session, écrire le message dans le fil… Rend la réponse à suivre et ce qui la range ;
# lève si le tour ne peut pas commencer (session refusée, fournisseur indisponible).
Launch = Callable[[], Awaitable[tuple[AsyncIterator[CompanionEvent], Finish]]]
# Range un message en attente dont le tour ne commencera pas, avec son code, comme un
# message dont le tour échoue : dans la conversation du compagnon nommé (le sien, ou celui
# que la personne a sous les yeux après une remise à zéro), toujours dans l'espace de son
# envoi, et au journal.
Unsent = Callable[[str, str], Awaitable[None]]

# Messages en attente au plus par personne et compagnon, en plus du tour en cours, sans
# réglage du compagnon (critère 9 du ticket b44dd67c ; réglable depuis le 11/12/2026,
# `settings.QUEUE_MAX`) : au-delà, l'envoi est refusé (`companion_queue_full`).
MAX_WAITING = QUEUE_MAX.default
# Tours récents retrouvés par l'identifiant du navigateur (`find`) : de quoi reconnaître
# tous les messages de la plus longue file permise finis pendant une coupure, et rien de
# plus — chacun garde ses fragments en mémoire.
RECENT_TURNS = QUEUE_MAX.high + 2
# Délai sans activité d'un tour sans réglage du compagnon, en secondes.
IDLE_SECONDS = TURN_IDLE_MINUTES.default * 60.0


@dataclass
class TurnJob:
    turn_id: uuid.UUID
    # Le message de la personne, pour le réafficher au navigateur revenu.
    text: str
    attachments: list[dict[str, object]]
    client_turn_id: str = ""
    # L'espace d'où le message a été envoyé ; None : aucun espace choisi. Celui de sa
    # conversation, même si la personne en regarde un autre depuis (ticket b8198b6f).
    space_id: uuid.UUID | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    _changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    task: asyncio.Task[None] | None = None
    # Arrivé pendant un autre tour (ticket b44dd67c) : son flux commence par `queued`.
    queued: bool = False
    # Son tour a commencé : message écrit dans le fil, moteur appelé. Faux tant qu'il
    # attend ; le reste s'il est retiré de la file ou si son tour n'a pas pu commencer.
    started: bool = True
    # Son rang dans la file, 1 pour le prochain à partir (tenu par `TurnJobs`).
    position: int = 0
    # Son message, une fois écrit dans le fil au début de son tour : une remise à zéro
    # pendant ce tour récrit après le vidage les refus rangés depuis (`reset_conversations`).
    question_id: int | None = None
    # Au-delà de ce délai sans aucune activité, le tour est terminé (`companion_turn_stalled`).
    idle_seconds: float = IDLE_SECONDS
    # L'échéance de l'arrêt sans activité, tant que le tour relaie le moteur (`_relay`).
    _watch: asyncio.Timeout | None = field(default=None, repr=False)
    # Confirmations d'écriture posées à la personne et sans réponse encore (identifiants
    # d'appel) : tant qu'il y en a, le délai sans activité est suspendu.
    _asking: set[str] = field(default_factory=set, repr=False)

    def state(self) -> dict[str, Any]:
        state = "done" if self.done else "running" if self.started else "queued"
        data: dict[str, Any] = {
            "state": state,
            "turn_id": str(self.turn_id),
            "client_turn_id": self.client_turn_id,
            "text": self.text,
            "attachments": self.attachments,
            "events": len(self.events),
            "started": self.started,
            "space_id": None if self.space_id is None else str(self.space_id),
        }
        if state == "queued":
            data["position"] = self.position
        return data

    async def _push(self, payload: dict[str, Any] | None) -> None:
        async with self._changed:
            if payload is None:
                self.done = True
            else:
                self.events.append({**payload, "seq": len(self.events)})
            self._changed.notify_all()

    async def _notify(self) -> None:
        async with self._changed:
            self._changed.notify_all()

    async def follow(self, after: int = 0) -> AsyncIterator[dict[str, Any]]:
        """Les fragments à partir du numéro `after`, puis la suite jusqu'à la fin. Pour un
        message mis en attente : `queued` (son rang) tant qu'il attend, puis `started` si
        son tour commence — deux événements sans numéro, avant les fragments du tour."""
        if self.queued:
            if not self.started and not self.done:
                yield {"type": "queued", "position": self.position}
            async with self._changed:
                await self._changed.wait_for(lambda: self.started or self.done)
            if self.started:
                yield {"type": "started"}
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
        « Nouvelle conversation » l'attend avant de vider (ticket 1c640278), et le message
        en attente suivant avant de partir (ticket b44dd67c)."""
        async with self._changed:
            await self._changed.wait_for(lambda: self.done)


@dataclass
class Waiting:
    """Un message en attente de son tour : ce qui le lance, et ce qui le range s'il ne part
    jamais."""

    job: TurnJob
    launch: Launch
    unsent: Unsent


class TurnJobs:
    """Les tours de chaque personne avec chaque compagnon : celui qui tourne, celui qu'un
    envoi accepté retient avant de le lancer, et la file des messages en attente.

    Un seul processus sert tout (plusieurs processus serveur : hors du ticket b44dd67c) ;
    les contrôles et réservations se font sans attente entre eux, donc sans entrelacement."""

    def __init__(self) -> None:
        self._jobs: dict[TurnKey, TurnJob] = {}
        # Tours acceptés dont la tâche n'est pas encore lancée (ticket 6c37b0a7).
        self._reserved: dict[TurnKey, TurnJob] = {}
        # Messages en attente, dans l'ordre d'arrivée (ticket b44dd67c)…
        self._waiting: dict[TurnKey, deque[Waiting]] = {}
        # … celui dont le tour se lance (ouverture de la session, écriture du message)…
        self._launching: dict[TurnKey, TurnJob] = {}
        # … et la tâche qui les fait partir l'un après l'autre, tant qu'il en reste.
        self._drainers: dict[TurnKey, asyncio.Task[None]] = {}
        self._recent: dict[TurnKey, OrderedDict[str, TurnJob]] = {}
        # Réveille qui attend qu'un tour retenu ou en lancement parte, ou soit rendu.
        self._moves: dict[TurnKey, asyncio.Event] = {}
        # Outils d'Ossie en cours d'exécution, par personne et compagnon (`tool_running`).
        self._tools: dict[TurnKey, int] = {}

    def get(self, key: TurnKey) -> TurnJob | None:
        """Le dernier tour lancé : en cours, ou fini."""
        return self._jobs.get(key)

    def find(self, key: TurnKey, client_turn_id: str) -> TurnJob | None:
        """Le tour qu'un navigateur a envoyé sous cet identifiant : en attente, en cours, ou
        fini parmi les plus récents. None : inconnu — jamais arrivé, ou trop ancien."""
        if not client_turn_id:
            return None
        for job in (*self.waiting(key), self._jobs.get(key)):
            if job is not None and job.client_turn_id == client_turn_id:
                return job
        recent = self._recent.get(key)
        return recent.get(client_turn_id) if recent is not None else None

    def waiting(self, key: TurnKey) -> list[TurnJob]:
        """Les messages qui attendent leur tour, le prochain à partir d'abord."""
        launching = self._launching.get(key)
        line = [item.job for item in self._waiting.get(key, ())]
        return [launching, *line] if launching is not None else line

    def _running(self, key: TurnKey) -> bool:
        job = self._jobs.get(key)
        return job is not None and not job.done

    def _busy(self, key: TurnKey) -> bool:
        return (
            key in self._reserved
            or self._running(key)
            or key in self._launching
            or bool(self._waiting.get(key))
        )

    def admit(
        self,
        key: TurnKey,
        job: TurnJob,
        launch: Launch,
        unsent: Unsent,
        max_waiting: int = MAX_WAITING,
    ) -> bool:
        """Accepte le message de la personne pour ce compagnon. Vrai : rien ne tourne ni
        n'attend, le tour est retenu, à lancer par `start` ou à rendre par `release` — le
        chemin d'avant la file, inchangé. Faux : le message attend son tour et `launch` le
        lancera ; au-delà de `max_waiting` messages en attente (réglage `queue_max` du
        compagnon), lève `companion_queue_full`.

        Retenir dès l'acceptation, avant toute écriture (ticket 6c37b0a7) : le verrou de
        la session n'est pris qu'au premier pas du tour, après l'ouverture de la session
        et deux écritures en base. Contrôle et réservation se font ici dans le même pas,
        sans attente entre les deux : deux envois simultanés ne lancent jamais deux tours,
        et l'ordre d'arrivée est celui de la file, même entre deux onglets."""
        if not self._busy(key):
            self._reserved[key] = job
            return True
        line = self._waiting.setdefault(key, deque())
        if len(line) >= max_waiting:
            if not line:
                del self._waiting[key]
            raise CompanionError(errors.COMPANION_QUEUE_FULL)
        job.queued, job.started = True, False
        line.append(Waiting(job, launch, unsent))
        self._renumber(key)
        if key not in self._drainers:
            self._drainers[key] = asyncio.create_task(self._drain(key))
        return False

    def release(self, key: TurnKey) -> None:
        """Rend un tour retenu qui ne démarrera pas (refus de la session, échec avant
        `start`) : sans cela, la personne resterait « occupée » jusqu'au redémarrage, et
        sa file bloquée. Le message en attente suivant part."""
        self._reserved.pop(key, None)
        self._wake(key)

    def start(
        self, key: TurnKey, job: TurnJob, events: AsyncIterator[CompanionEvent], finish: Finish
    ) -> TurnJob:
        # Jamais à la place d'un tour encore en cours (ticket 6c37b0a7) : `/turn`
        # désignerait le nouveau, et plus aucun navigateur ne pourrait suivre l'ancien.
        if self._running(key):
            raise CompanionError(errors.COMPANION_BUSY)
        # Le tour retenu devient le tour lancé : c'est lui, désormais, qui retient la clé.
        self._reserved.pop(key, None)
        self._run(key, job, events, finish)
        return job

    def _run(
        self, key: TurnKey, job: TurnJob, events: AsyncIterator[CompanionEvent], finish: Finish
    ) -> None:
        job.started = True

        async def run() -> None:
            # Le navigateur qui suit un message en attente apprend que son tour commence.
            await job._notify()
            recorder = ReplyRecorder()
            try:
                if not await self._relay(key, job, events, recorder):
                    # Plus aucune activité pendant le délai réglé (retours de Gael du
                    # 11/12/2026) : le tour se termine comme un tour en échec — erreur, fin,
                    # réponse partielle rangée — et la file repart une fois rangé.
                    log.warning(
                        "companion_turn_stalled",
                        turn_id=str(job.turn_id),
                        idle_seconds=job.idle_seconds,
                    )
                    recorder.error = errors.COMPANION_TURN_STALLED
                    await job._push({"type": "error", "code": errors.COMPANION_TURN_STALLED})
                    await job._push({"type": "done"})
            except Exception as exc:
                log.warning("companion_turn_failed", error=type(exc).__name__)
                recorder.error = recorder.error or "companion_turn_failed"
                await job._push({"type": "error", "code": "companion_turn_failed"})
                await job._push({"type": "done"})
            finally:
                # Lecture arrêtée en route (tour sans activité) : le moteur relâche ce qu'il
                # tient (verrou de la session, demandes de confirmation) avant le rangement,
                # donc avant que le tour suivant ne parte.
                await _close(events)
                try:
                    await finish(recorder)
                except Exception as exc:
                    # La réponse n'a pas pu être rangée (base coupée ou, depuis le ticket
                    # 924b77ee, pool épuisé au-delà du délai) : dit ici, la tâche détachée
                    # n'a personne à qui lever. Le tour se termine quand même, ci-dessous.
                    log.error(
                        "companion_turn_not_stored",
                        turn_id=str(job.turn_id),
                        error=type(exc).__name__,
                    )
                finally:
                    await job._push(None)

        # Détachée de la requête : la coupure du navigateur n'arrête que sa lecture.
        job.task = asyncio.create_task(run())
        self._jobs[key] = job
        self._remember(key, job)
        self._wake(key)

    async def _relay(
        self,
        key: TurnKey,
        job: TurnJob,
        events: AsyncIterator[CompanionEvent],
        recorder: ReplyRecorder,
    ) -> bool:
        """Relaie les fragments du moteur jusqu'à la fin du tour. Faux : le tour est resté
        sans aucune activité pendant `job.idle_seconds` — ni fragment, ni outil d'Ossie en
        cours — et sa lecture a été arrêtée.

        L'échéance est celle d'`asyncio.timeout`, repoussée à chaque activité (`_rearm`) :
        à l'expiration, la lecture du moteur est annulée dans cette tâche même, là où elle
        attend son prochain fragment ; le moteur se termine comme un tour abandonné."""
        try:
            async with asyncio.timeout(None) as watch:
                job._watch = watch
                try:
                    self._rearm(key, job)
                    async for event in events:
                        recorder.add(event)
                        _note_confirmation(job, event)
                        await job._push(event.payload())
                        self._rearm(key, job)
                finally:
                    job._watch = None
        except TimeoutError:
            # Un délai propre au moteur (lecture HTTP, appel d'outil) lève aussi
            # TimeoutError : seule l'échéance d'ici veut dire « sans activité ».
            if watch.expired():
                return False
            raise
        return True

    def _rearm(self, key: TurnKey, job: TurnJob) -> None:
        """Repousse l'arrêt du tour sans activité : à `idle_seconds` d'ici, ou à plus tard
        tant qu'un outil d'Ossie s'exécute pour cette personne et ce compagnon, ou qu'une
        écriture attend sa confirmation."""
        watch = job._watch
        if watch is None or watch.expired():
            return
        if self._tools.get(key) or job._asking:
            watch.reschedule(None)
        else:
            watch.reschedule(asyncio.get_running_loop().time() + job.idle_seconds)

    @contextlib.contextmanager
    def tool_running(self, key: TurnKey) -> Iterator[None]:
        """Un outil d'Ossie s'exécute pour cette personne et ce compagnon (surface MCP) :
        c'est de l'activité. Le tour en cours n'est pas arrêté tant qu'il tourne, aussi long
        soit-il, et son délai repart de la fin de l'outil.

        Seuls les outils d'Ossie se voient ainsi : un outil d'un MCP supplémentaire, appelé
        par le moteur sans passer par Ossie, ne compte que par les fragments du moteur
        (`tool_start`, `tool_end`) et par ses propres délais."""
        self._tools[key] = self._tools.get(key, 0) + 1
        self._touch(key)
        try:
            yield
        finally:
            left = self._tools.get(key, 1) - 1
            if left > 0:
                self._tools[key] = left
            else:
                self._tools.pop(key, None)
            self._touch(key)

    def _touch(self, key: TurnKey) -> None:
        job = self._jobs.get(key)
        if job is not None and not job.done:
            self._rearm(key, job)

    def _remember(self, key: TurnKey, job: TurnJob) -> None:
        if not job.client_turn_id:
            return
        recent = self._recent.setdefault(key, OrderedDict())
        recent[job.client_turn_id] = job
        recent.move_to_end(job.client_turn_id)
        while len(recent) > RECENT_TURNS:
            recent.popitem(last=False)

    def _renumber(self, key: TurnKey) -> None:
        for rank, job in enumerate(self.waiting(key), start=1):
            job.position = rank

    def _wake(self, key: TurnKey) -> None:
        moved = self._moves.pop(key, None)
        if moved is not None:
            moved.set()

    async def _moved(self, key: TurnKey) -> None:
        await self._moves.setdefault(key, asyncio.Event()).wait()

    async def _until_free(self, key: TurnKey) -> None:
        """Attend que plus aucun tour ne soit retenu, en cours ou en train de se ranger
        (`settled`) : le message suivant ne part jamais pendant un autre tour. Un tour
        terminé de n'importe quelle façon — fin, erreur du moteur, délai dépassé, session
        fermée — libère la file."""
        while True:
            if key in self._reserved:
                await self._moved(key)
                continue
            job = self._jobs.get(key)
            if job is not None and not job.done:
                await job.settled()
                continue
            return

    async def _drain(self, key: TurnKey) -> None:
        """Fait partir les messages en attente l'un après l'autre, dans l'ordre d'arrivée.
        Un lancement qui échoue n'arrête pas la file : le suivant part quand même."""
        try:
            while True:
                await self._until_free(key)
                line = self._waiting.get(key)
                if not line:
                    return
                item = line.popleft()
                if not line:
                    del self._waiting[key]
                self._launching[key] = item.job
                try:
                    events, finish = await item.launch()
                except Exception as exc:
                    del self._launching[key]
                    self._renumber(key)
                    self._wake(key)
                    if isinstance(exc, CompanionError):
                        code = exc.code
                    else:
                        log.warning("companion_queued_turn_not_started", error=type(exc).__name__)
                        code = errors.COMPANION_TURN_FAILED
                    await self._refuse(key, item, code)
                    continue
                del self._launching[key]
                self._run(key, item.job, events, finish)
                self._renumber(key)
        finally:
            self._drainers.pop(key, None)

    async def _refuse(
        self, key: TurnKey, item: Waiting, code: str, shown_in: str | None = None
    ) -> None:
        """Un message dont le tour ne commencera pas (lancement refusé, retiré de la file) :
        rangé comme un message dont le tour échoue — dans la conversation, avec son erreur,
        et au journal (Gael, 11/12/2026 : « je préfère qu'il apparaisse avec l'erreur ») —,
        puis son flux dit l'erreur et finit. Jamais envoyé au compagnon. `shown_in` : le
        compagnon dont la conversation l'affiche, le sien par défaut."""
        try:
            await item.unsent(code, shown_in or key[1])
        except Exception as exc:
            log.error(
                "companion_queued_turn_not_stored",
                turn_id=str(item.job.turn_id),
                error=type(exc).__name__,
            )
        await item.job._push({"type": "error", "code": code})
        await item.job._push({"type": "done"})
        await item.job._push(None)
        self._remember(key, item.job)

    def drop_waiting(self, key: TurnKey, scope: SpaceScope = ALL_SPACES) -> list[Waiting]:
        """Retire de la file les messages qui attendent encore dans les conversations visées
        (« Nouvelle conversation » : celle d'un espace ; changement de moteur : toutes) :
        partis après le vidage, ils répondraient dans une conversation qui ne les attend
        plus. Ceux des autres espaces gardent leur place, dans leur ordre. Celui dont le
        tour se lance déjà n'est pas concerné : voir `launched`.

        Ils ne sont pas encore rangés : `refuse_dropped` le fait une fois la conversation
        vidée, pour qu'ils restent visibles, avec leur raison, dans celle qui suit. En
        attendant, leur flux dit toujours « en attente » et leur identifiant les retrouve
        (`find`)."""
        line = self._waiting.pop(key, None)
        if not line:
            return []
        dropped = [item for item in line if scope.covers(item.job.space_id)]
        kept = deque(item for item in line if not scope.covers(item.job.space_id))
        if kept:
            self._waiting[key] = kept
        self._renumber(key)
        for item in dropped:
            self._remember(key, item.job)
        return dropped

    async def refuse_dropped(self, key: TurnKey, dropped: list[Waiting], shown_in: str) -> None:
        """Range les messages retirés par `drop_waiting` dans la conversation `shown_in`,
        chacun avec `companion_queue_dropped`, et le dit dans leur flux."""
        for item in dropped:
            await self._refuse(key, item, errors.COMPANION_QUEUE_DROPPED, shown_in)

    async def launched(self, key: TurnKey, scope: SpaceScope = ALL_SPACES) -> None:
        """Rend la main quand plus aucun message des conversations visées n'est entre son
        acceptation et le début de son tour (envoi retenu, message de la file qui se
        lance) : « Nouvelle conversation » l'attend, pour que ce tour-là soit terminé et
        rangé avant le vidage, au lieu d'écrire son message et sa réponse après lui."""
        while any(
            job is not None and scope.covers(job.space_id)
            for job in (self._reserved.get(key), self._launching.get(key))
        ):
            await self._moved(key)

    async def close_all(self) -> None:
        for task in self._drainers.values():
            task.cancel()
        for job in self._jobs.values():
            if job.task is not None and not job.task.done():
                job.task.cancel()
        self._drainers.clear()
        self._jobs.clear()
        self._reserved.clear()
        self._waiting.clear()
        self._launching.clear()
        self._recent.clear()
        self._tools.clear()


def _note_confirmation(job: TurnJob, event: CompanionEvent) -> None:
    """Suit les confirmations d'écriture en attente de la personne, d'après le flux même
    qu'elle voit : `confirm` pose la question, `confirmed` porte sa réponse — ou le refus
    d'une question restée sans réponse à la fin du tour."""
    call_id = event.tool_call_id or ""
    if event.type == "confirm":
        job._asking.add(call_id)
    elif event.type == "confirmed":
        job._asking.discard(call_id)


async def _close(events: AsyncIterator[CompanionEvent]) -> None:
    """Ferme la réponse du moteur si sa lecture s'est arrêtée en route. Sans effet sur une
    réponse lue jusqu'au bout, ou déjà close par l'erreur qui l'a interrompue."""
    aclose = getattr(events, "aclose", None)
    if aclose is None:
        return
    try:
        await aclose()
    except Exception as exc:
        log.warning("companion_turn_not_closed", error=type(exc).__name__)
