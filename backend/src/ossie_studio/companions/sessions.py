"""Sessions de compagnon : une par personne et par compagnon, jamais partagée.

Une session est ouverte au premier message, avec le jeton de la personne chez le
fournisseur et un jeton MCP émis pour elle ; elle reste vivante entre deux
messages (le moteur garde le fil de la conversation) et se ferme sur inactivité,
sur demande, ou à l'arrêt de l'application — en révoquant son jeton MCP.

Les consignes de la personne (rôle choisi, consignes personnelles : ticket 89ec7140)
sont lues à l'ouverture et valent pour toute la session : les changer n'agit que
sur la session suivante.

Un seul tour à la fois par session, pour que l'écran n'affiche jamais deux réponses
entremêlées. Un second message pendant qu'une réponse s'écrit attend son tour dans la
file de `turns.py` (ticket b44dd67c) et n'arrive ici qu'une fois le tour précédent fini
et rangé ; les refus `companion_busy` ci-dessous ne sont plus que des gardes.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field

import asyncpg
import httpx
import structlog

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import BY_ID
from ossie_studio.companions.choice import (
    ConnectionTarget,
    db_get_choice,
    protocol_of,
    resolve_connection_target,
)
from ossie_studio.companions.choice_rules import resolve_companion_permitted
from ossie_studio.companions.confirmations import Confirmations
from ossie_studio.companions.copilot_token import CopilotTokens
from ossie_studio.companions.dsl_skills import builtin_skills
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.mcp_session import attach_external_mcp
from ossie_studio.companions.personalization import db_get_personalization
from ossie_studio.companions.runtime import (
    CompanionEvent,
    CompanionRuntime,
    EngineModel,
    ModelCatalog,
    RuntimeSession,
    SessionSpec,
)
from ossie_studio.companions.service import (
    db_ensure_link,
    db_is_accepted,
    db_issue_mcp_token,
    db_revoke_mcp_token,
    resolve_companion_primitives,
)
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.db import PoolBusyError

log = structlog.get_logger(__name__)

# Au-delà, la session se ferme : le moteur libère sa mémoire et le jeton MCP est
# révoqué. Le prochain message en rouvre une (la conversation stockée viendra
# avec le ticket du volet).
IDLE_SECONDS = 30 * 60

SessionKey = tuple[uuid.UUID, str]


@dataclass
class _Live:
    session: RuntimeSession
    mcp_token: SecretValue = field(repr=False)
    confirmations: Confirmations = field(repr=False)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_used: float = field(default_factory=time.monotonic)
    # Session neuve : le moteur ne connaît pas encore la conversation stockée.
    fresh: bool = True
    # Session fermée (`_close`) : plus aucun tour ne peut s'y dérouler (ticket 1c640278).
    closed: bool = False
    # Moteur sur connexion (ticket 9ab86ed6) : l'empreinte de la connexion, de la clé et
    # du modèle avec lesquels la session s'est ouverte (`ConnectionTarget.binding`) ;
    # pour Copilot, l'empreinte du jeton GitHub de l'ouverture (`_token_binding`).
    binding: str = ""


class CompanionSessions:
    def __init__(
        self,
        pool: asyncpg.Pool,
        crypto: CryptoService,
        runtimes: Mapping[str, CompanionRuntime],
        http_factory: Callable[[], httpx.AsyncClient],
    ) -> None:
        self._pool = pool
        self._crypto = crypto
        self._runtimes = runtimes
        # Jeton GitHub de Copilot, renouvelé quand il expire (ticket b0c3d25b).
        self._tokens = CopilotTokens(pool, crypto, http_factory)
        self._live: dict[SessionKey, _Live] = {}
        # Garde l'ouverture, par personne et compagnon : deux premiers messages
        # simultanés n'ouvrent pas deux sessions, et l'ouverture lente de l'un
        # (appel au fournisseur) ne retient pas celle des autres.
        self._opening: dict[SessionKey, asyncio.Lock] = {}
        # Jetons MCP de sessions fermées dont la révocation a trouvé le pool épuisé
        # (ticket bcdd77c6) : retentée au prochain passage de la maintenance.
        self._unrevoked: list[SecretValue] = []

    async def stream(
        self,
        user_id: uuid.UUID,
        companion_id: str,
        prompt: str,
        mcp_url: str,
        replay: str = "",
    ) -> AsyncIterator[CompanionEvent]:
        """Prépare le tour — les refus (compagnon inconnu, non accepté, jeton,
        licence, tour en cours) sont levés ici, avant toute réponse — puis rend
        le générateur de la réponse. `replay` (les échanges stockés) n'est envoyé
        qu'au premier tour d'une session neuve, par exemple après un redémarrage."""
        live = await self._prepare(user_id, companion_id, mcp_url)
        return self._turn(live, user_id, companion_id, prompt, replay)

    async def _turn(
        self, live: _Live, user_id: uuid.UUID, companion_id: str, prompt: str, replay: str
    ) -> AsyncIterator[CompanionEvent]:
        # Verrou pris dans le générateur, non dans `stream` : un flux jamais
        # parcouru (navigateur parti avant la première ligne) ne le garde pas.
        if live.lock.locked():
            yield CompanionEvent(type="error", code=errors.COMPANION_BUSY, undelivered=True)
            yield CompanionEvent(type="done")
            return
        if live.closed:
            # Session fermée entre l'acceptation du tour et son premier pas (ticket
            # 1c640278) : le moteur déconnecté ne répondrait jamais. Le tour le dit et
            # finit, au lieu d'attendre une réponse qui ne viendra pas. Le message n'a pas
            # atteint le moteur : il ne sera pas rejoué (ticket b44dd67c).
            yield CompanionEvent(type="error", code=errors.COMPANION_TURN_FAILED, undelivered=True)
            yield CompanionEvent(type="done")
            return
        async with live.lock:
            if live.fresh:
                if replay:
                    # Les échanges rejoués peuvent porter des données d'Ossie-studio
                    # (ticket 8ef749fc) : la session les a donc vues.
                    live.confirmations.saw_ossie_data()
                prompt = replay + prompt
                live.fresh = False
            outbox = live.confirmations.new_turn()

            async def pump() -> None:
                # Les fragments du moteur et les demandes de confirmation partagent une
                # file : une demande s'affiche pendant que le moteur attend la réponse.
                try:
                    async for event in live.session.send(prompt):
                        await outbox.put(event)
                finally:
                    await outbox.put(None)

            task = asyncio.create_task(pump())
            try:
                while (event := await outbox.get()) is not None:
                    yield event
                    if event.type == "done":
                        break
            finally:
                # Tour fini ou abandonné : aucune demande restée sans réponse ne passe.
                live.confirmations.cancel_all()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                live.last_used = time.monotonic()
                log.info("companion_turn", companion_id=companion_id, user_id=str(user_id))

    async def _prepare(self, user_id: uuid.UUID, companion_id: str, mcp_url: str) -> _Live:
        runtime = self._runtime(companion_id)
        async with self._pool.acquire() as conn:
            accepted = await db_is_accepted(conn, companion_id)
        if not accepted:
            # Retiré du back-office pendant une session : elle ne survit pas.
            await self.reset(user_id, companion_id)
            raise CompanionError(errors.COMPANION_NOT_ACCEPTED)
        target = await self._target(user_id, companion_id)
        if target is None:
            token = await self._provider_token(user_id, companion_id)
            binding = _token_binding(token)
        else:
            token, binding = target.key, target.binding
        async with self._opening.setdefault((user_id, companion_id), asyncio.Lock()):
            live = self._live.get((user_id, companion_id))
            if live is not None and _outdated(live, binding):
                # Pour Copilot, un jeton renouvelé (ticket b0c3d25b) : la session ouverte
                # garde celui de son ouverture — le moteur le reçoit une fois, à la
                # création —, il deviendrait échu en pleine conversation. Elle est refaite
                # avec le nouveau, et reçoit le fil stocké à son premier tour (`fresh`).
                # Écarté : le fournisseur de jeton par session du Copilot SDK
                # (`github.token_provider`), expérimental, qui exige une échéance de plus
                # d'une heure — impossible pour un jeton qui n'expire pas.
                del self._live[(user_id, companion_id)]
                await self._close(live, user_id, companion_id, reason="connection_changed")
                live = None
            if live is None:
                live = await self._open(runtime, user_id, companion_id, mcp_url, token, target)
                live.binding = binding
                self._live[(user_id, companion_id)] = live
        if live.lock.locked():
            raise CompanionError(errors.COMPANION_BUSY)
        return live

    async def _target(self, user_id: uuid.UUID, companion_id: str) -> ConnectionTarget | None:
        """Connexion, clé et modèle d'un moteur sur connexion, revérifiés à chaque tour et
        non seulement à l'ouverture (ticket 9ab86ed6) : une connexion supprimée ou un
        modèle retiré ne servent plus, même à une session déjà ouverte. None : Copilot."""
        if not protocol_of(companion_id):
            await self._ensure_permitted(user_id, companion_id)
            return None
        try:
            async with self._pool.acquire() as conn:
                return await resolve_connection_target(conn, self._crypto, user_id, companion_id)
        except CompanionError:
            await self.reset(user_id, companion_id)
            raise

    async def _provider_token(self, user_id: uuid.UUID, companion_id: str) -> SecretValue:
        """Le jeton GitHub de la personne, vérifié à chaque tour et non seulement à
        l'ouverture (ticket b0c3d25b) : une session reste ouverte jusqu'à 30 minutes après
        le dernier message, l'échéance de 8 heures peut tomber pendant ce temps. Renouvelé
        s'il expire bientôt et que la liaison le permet."""
        live = self._live.get((user_id, companion_id))
        if live is not None and live.lock.locked():
            # Un tour est en cours : on ne renouvelle pas sous lui. Le second message serait
            # refusé « occupé » plus loin ; il l'est ici, avant tout appel à GitHub.
            raise CompanionError(errors.COMPANION_BUSY)
        try:
            return await self._tokens.resolve(user_id, companion_id)
        except CompanionError:
            # Jeton inutilisable : la session ouverte avec lui ne survit pas, comme
            # lorsqu'une connexion disparaît (`_target`).
            await self.reset(user_id, companion_id)
            raise

    async def _ensure_permitted(self, user_id: uuid.UUID, companion_id: str) -> None:
        """Copilot non permis par la règle de la personne (ticket ecde63ad) : refusé ici, à
        chaque tour, quoi qu'envoie le navigateur. Les moteurs sur connexion le sont par la
        liste de leurs connexions utilisables (`resolve_connection_target`) ; Copilot n'y
        passe pas, d'où ce contrôle à part. `COMPANION_CHOICE_REQUIRED` : le volet relit le
        choix et bascule ou demande de choisir ; la session ouverte ne survit pas."""
        async with self._pool.acquire() as conn:
            permitted = await resolve_companion_permitted(conn, user_id, companion_id)
        if not permitted:
            await self.reset(user_id, companion_id)
            raise CompanionError(errors.COMPANION_CHOICE_REQUIRED)

    async def engine_models(self, user_id: uuid.UUID, companion_id: str) -> list[EngineModel]:
        """Les modèles que ce moteur propose à cette personne (Copilot, ticket 6f84fe9f),
        lus avec son propre jeton, renouvelé s'il le faut : jamais la liste d'une autre.
        Ne touche pas à la session ouverte. Lève `CompanionError` : moteur sans liste à
        lui (`COMPANION_UNKNOWN`), jeton absent ou échu, liste illisible."""
        runtime = self._runtime(companion_id)
        if not isinstance(runtime, ModelCatalog):
            raise CompanionError(errors.COMPANION_UNKNOWN)
        token = await self._tokens.resolve(user_id, companion_id)
        return await runtime.models(token)

    def _runtime(self, companion_id: str) -> CompanionRuntime:
        runtime = self._runtimes.get(companion_id)
        if companion_id not in BY_ID or runtime is None:
            raise CompanionError(errors.COMPANION_UNKNOWN)
        return runtime

    async def _open(
        self,
        runtime: CompanionRuntime,
        user_id: uuid.UUID,
        companion_id: str,
        mcp_url: str,
        token: SecretValue,
        target: ConnectionTarget | None = None,
    ) -> _Live:
        if target is not None:
            async with self._pool.acquire() as conn:
                # Aucun compte à relier (ticket 9ab86ed6), mais une liaison quand même : le
                # jeton MCP de la session ne se résout qu'avec elle (profil agent accordé,
                # aucun tant que la personne n'en a pas choisi — fermé par défaut).
                await db_ensure_link(conn, user_id, companion_id)
        await runtime.check_access(token)
        async with self._pool.acquire() as conn:
            # Rôle choisi et consignes personnelles (ticket 89ec7140) : lus ici, une
            # fois. Un changement — de la personne ou, pour un rôle, d'un administrateur
            # — vaut pour la prochaine session, jamais pour celle qui est ouverte.
            custom = await db_get_personalization(conn, user_id)
            # Skills d'Ossie pour faire des DSL (08/12/2026), données à chaque session.
            builtin = await builtin_skills(conn, custom.skills)
            mcp_token = await db_issue_mcp_token(conn, user_id, companion_id, mcp_url)
            # Modèle choisi pour Copilot (ticket 6f84fe9f), lu ici, une fois, comme le reste
            # de la personnalisation : le changer vide la conversation et ferme la session
            # (`companion_choice.save_choice`), la suivante s'ouvre avec le nouveau. Le moteur
            # le revérifie contre la liste de la personne et prend son modèle par défaut
            # s'il n'est plus proposé. Un moteur sur connexion a le sien dans `target`.
            model = (
                target.model
                if target is not None
                else await _own_model(conn, user_id, companion_id)
            )
        confirmations = Confirmations(
            user_id, companion_id, lambda: self._allowed(user_id, companion_id)
        )
        spec = SessionSpec(
            user_id,
            companion_id,
            token,
            mcp_url,
            mcp_token,
            confirm=confirmations.decide,
            role_instructions=custom.role_instructions,
            personal_instructions=custom.personal_instructions,
            # Skills cochées et encore publiques (ticket e79a0079) : lues avec le reste de
            # la personnalisation, donc une fois ; cocher, décocher, valider, modifier ou
            # retirer une skill ne change que la session suivante.
            skills=custom.skills,
            builtin_skills=builtin,
            connection=target.connection if target is not None else None,
            model=model,
        )
        # MCP supplémentaires (ticket e1c4c9ae) : ceux que la personne a activés parmi le
        # catalogue validé, lus ici, une fois. Un MCP sans accès utilisable, refusé ou
        # injoignable est ignoré ; rien de tout cela n'empêche la session de s'ouvrir. Le
        # même choix pour tous les moteurs, Claude compris (ticket 038ecb28) : un accès
        # échu donne donc le même signalement qu'avec Copilot (état noté pour la page).
        spec = await attach_external_mcp(self._pool, self._crypto, spec, confirmations)
        try:
            session = await runtime.open(spec)
        except BaseException:
            await self._revoke(mcp_token)
            raise
        log.info("companion_session_opened", companion_id=companion_id, user_id=str(user_id))
        return _Live(session=session, mcp_token=mcp_token, confirmations=confirmations)

    async def _allowed(self, user_id: uuid.UUID, companion_id: str) -> set[str]:
        async with self._pool.acquire() as conn:
            return await resolve_companion_primitives(conn, self._crypto, user_id, companion_id)

    def resolve_confirmation(
        self, user_id: uuid.UUID, companion_id: str, call_id: str, accepted: bool
    ) -> bool:
        """La réponse de la personne à une demande de son propre compagnon."""
        live = self._live.get((user_id, companion_id))
        return live is not None and live.confirmations.resolve(call_id, accepted)

    async def reset(self, user_id: uuid.UUID, companion_id: str, reason: str = "reset") -> None:
        """Ferme la session de la personne (le prochain message en rouvre une). Oubliée dès
        l'appel, avant sa fermeture : même si celle-ci traîne, le tour suivant en ouvre une
        neuve. `reason` : pour la trace (`stalled` après un tour sans activité)."""
        live = self._live.pop((user_id, companion_id), None)
        if live is not None:
            await self._close(live, user_id, companion_id, reason=reason)

    async def close_companion(self, companion_id: str) -> None:
        """Ferme toutes les sessions d'un compagnon retiré du back-office."""
        for user_id, cid in [k for k in self._live if k[1] == companion_id]:
            live = self._live.pop((user_id, cid))
            await self._close(live, user_id, cid, reason="withdrawn")

    async def close_user(self, user_id: uuid.UUID, reason: str = "account_deleted") -> None:
        """Ferme toutes les sessions d'une personne dont le compte est supprimé (ticket
        5f912462), désactivé ou dont le mot de passe est réinitialisé (ticket M2) : un tour
        en cours ne doit plus rien écrire en son nom."""
        for uid, companion_id in [k for k in self._live if k[0] == user_id]:
            live = self._live.pop((uid, companion_id))
            await self._close(live, uid, companion_id, reason=reason)

    async def close_idle(self) -> None:
        await self._retry_revocations()
        limit = time.monotonic() - IDLE_SECONDS
        idle = [k for k, v in self._live.items() if v.last_used < limit and not v.lock.locked()]
        for user_id, companion_id in idle:
            live = self._live.pop((user_id, companion_id))
            await self._close(live, user_id, companion_id, reason="idle")

    async def close_all(self) -> None:
        for (user_id, companion_id), live in list(self._live.items()):
            await self._close(live, user_id, companion_id, reason="shutdown")
        self._live.clear()
        await self._retry_revocations()
        for runtime in self._runtimes.values():
            await runtime.stop()

    async def _close(self, live: _Live, user_id: uuid.UUID, companion_id: str, reason: str) -> None:
        live.closed = True
        live.confirmations.cancel_all()
        if live.lock.locked():
            # Un tour est en cours (ticket 1c640278). Une fois la session fermée, le moteur
            # ne lui enverra plus rien — Copilot ne distribue plus d'événement après sa
            # déconnexion — et le tour restait « en cours » jusqu'au redémarrage, volet
            # bloqué. Il est terminé ici, quel que soit le moteur : une erreur puis la fin,
            # dans sa propre file, pour qu'il se range par le chemin de tout tour (réponse
            # partielle et journal, une seule fois). Écarté : annuler sa tâche, qui ne
            # disait rien au navigateur et clôturait par un second chemin. Fait avant la
            # fermeture du moteur et la révocation, qui peuvent échouer.
            outbox = live.confirmations.outbox
            outbox.put_nowait(CompanionEvent(type="error", code=errors.COMPANION_TURN_FAILED))
            outbox.put_nowait(CompanionEvent(type="done"))
        try:
            await live.session.close()
        except Exception:
            # La session est oubliée de toute façon ; son jeton MCP est révoqué
            # ci-dessous, c'est ce qui coupe réellement son accès.
            log.warning("companion_close_failed", companion_id=companion_id, exc_info=True)
        await self._revoke(live.mcp_token)
        log.info(
            "companion_session_closed",
            companion_id=companion_id,
            user_id=str(user_id),
            reason=reason,
        )

    async def _revoke(self, token: SecretValue) -> None:
        """Révoque le jeton MCP d'une session fermée ou jamais ouverte.

        Pool épuisé (ticket bcdd77c6) : la session du moteur est déjà fermée, mais son jeton
        restait valable jusqu'à son expiration (12 h) et l'appelant recevait un 503. Le
        jeton est gardé pour être révoqué au prochain passage de la maintenance
        (`close_idle`, toutes les 5 minutes) ; la fermeture, elle, se termine."""
        try:
            async with self._pool.acquire() as conn:
                await db_revoke_mcp_token(conn, token)
        except PoolBusyError:
            self._unrevoked.append(token)
            log.warning("companion_revoke_deferred", pending=len(self._unrevoked))

    async def _retry_revocations(self) -> None:
        pending, self._unrevoked = self._unrevoked, []
        for token in pending:
            # Un nouvel échec remet le jeton dans la liste, pour le passage suivant.
            await self._revoke(token)
        if pending and not self._unrevoked:
            log.info("companion_revoke_caught_up", count=len(pending))


async def _own_model(conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str) -> str:
    """Le modèle choisi par la personne pour un moteur qui propose lui-même ses modèles
    (Copilot) ; vide sans choix pour ce moteur : son modèle par défaut."""
    choice = await db_get_choice(conn, user_id)
    if choice is None or choice.companion_id != companion_id:
        return ""
    return choice.model


def _outdated(live: _Live, binding: str) -> bool:
    """La session ouverte n'est plus la bonne (ticket 9ab86ed6) : connexion, clé ou modèle
    changés depuis l'ouverture — le moteur parle encore à l'ancienne adresse, avec
    l'ancienne clé —, jeton GitHub renouvelé pour Copilot (ticket b0c3d25b), ou moteur
    arrêté (`broken`, que seul le moteur Claude pose ; lu par `getattr` pour ne rien
    demander de plus aux autres moteurs). Elle est refaite ; un tour en cours, lui, finit
    sur l'ancienne."""
    stale = live.binding != binding or bool(getattr(live.session, "broken", False))
    return stale and not live.lock.locked()


def _token_binding(token: SecretValue) -> str:
    """Ce qui distingue le jeton GitHub d'une session de celui d'une autre (ticket
    b0c3d25b) : une empreinte courte, gardée en mémoire seulement et jamais journalisée —
    pas le jeton lui-même, qui n'a rien à faire hors de la session du moteur."""
    return "github:" + hashlib.sha256(token.reveal().encode()).hexdigest()[:16]
