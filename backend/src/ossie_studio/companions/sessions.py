"""Sessions de compagnon : une par personne et par compagnon, jamais partagée.

Une session est ouverte au premier message, avec le jeton de la personne chez le
fournisseur et un jeton MCP émis pour elle ; elle reste vivante entre deux
messages (le moteur garde le fil de la conversation) et se ferme sur inactivité,
sur demande, ou à l'arrêt de l'application — en révoquant son jeton MCP.

Les consignes de la personne (rôle choisi, consignes personnelles : ticket 89ec7140)
sont lues à l'ouverture et valent pour toute la session : les changer n'agit que
sur la session suivante.

Un seul tour à la fois par session : un second message pendant qu'une réponse
s'écrit est refusé (`companion_busy`) plutôt que mis en file, pour que l'écran
n'affiche jamais deux réponses entremêlées.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

import asyncpg
import structlog

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import BY_ID
from ossie_studio.companions.choice import ConnectionTarget, protocol_of, resolve_connection_target
from ossie_studio.companions.choice_rules import resolve_companion_permitted
from ossie_studio.companions.confirmations import Confirmations
from ossie_studio.companions.dsl_skills import builtin_skills
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.mcp_session import attach_external_mcp
from ossie_studio.companions.personalization import db_get_personalization
from ossie_studio.companions.runtime import (
    CompanionEvent,
    CompanionRuntime,
    RuntimeSession,
    SessionSpec,
)
from ossie_studio.companions.service import (
    CompanionLink,
    db_ensure_link,
    db_get_link,
    db_is_accepted,
    db_issue_mcp_token,
    db_revoke_mcp_token,
    resolve_companion_primitives,
)
from ossie_studio.crypto import CryptoService, SecretValue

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
    # vide pour Copilot.
    binding: str = ""


class CompanionSessions:
    def __init__(
        self,
        pool: asyncpg.Pool,
        crypto: CryptoService,
        runtimes: Mapping[str, CompanionRuntime],
    ) -> None:
        self._pool = pool
        self._crypto = crypto
        self._runtimes = runtimes
        self._live: dict[SessionKey, _Live] = {}
        # Garde l'ouverture, par personne et compagnon : deux premiers messages
        # simultanés n'ouvrent pas deux sessions, et l'ouverture lente de l'un
        # (appel au fournisseur) ne retient pas celle des autres.
        self._opening: dict[SessionKey, asyncio.Lock] = {}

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
            yield CompanionEvent(type="error", code=errors.COMPANION_BUSY)
            yield CompanionEvent(type="done")
            return
        if live.closed:
            # Session fermée entre l'acceptation du tour et son premier pas (ticket
            # 1c640278) : le moteur déconnecté ne répondrait jamais. Le tour le dit et
            # finit, au lieu d'attendre une réponse qui ne viendra pas.
            yield CompanionEvent(type="error", code=errors.COMPANION_TURN_FAILED)
            yield CompanionEvent(type="done")
            return
        async with live.lock:
            if live.fresh:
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
        binding = target.binding if target is not None else ""
        async with self._opening.setdefault((user_id, companion_id), asyncio.Lock()):
            live = self._live.get((user_id, companion_id))
            if live is not None and _outdated(live, binding):
                del self._live[(user_id, companion_id)]
                await self._close(live, user_id, companion_id, reason="connection_changed")
                live = None
            if live is None:
                live = await self._open(runtime, user_id, companion_id, mcp_url, target)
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
        target: ConnectionTarget | None = None,
    ) -> _Live:
        async with self._pool.acquire() as conn:
            if target is None:
                link = await db_get_link(conn, self._crypto, user_id, companion_id)
            else:
                # Aucun compte à relier (ticket 9ab86ed6), mais une liaison quand même : le
                # jeton MCP de la session ne se résout qu'avec elle (profil agent accordé,
                # aucun tant que la personne n'en a pas choisi — fermé par défaut).
                await db_ensure_link(conn, user_id, companion_id)
        token = _usable_token(link) if target is None else target.key
        await runtime.check_access(token)
        async with self._pool.acquire() as conn:
            # Rôle choisi et consignes personnelles (ticket 89ec7140) : lus ici, une
            # fois. Un changement — de la personne ou, pour un rôle, d'un administrateur
            # — vaut pour la prochaine session, jamais pour celle qui est ouverte.
            custom = await db_get_personalization(conn, user_id)
            # Skills d'Ossie pour faire des DSL (08/12/2026), données à chaque session.
            builtin = await builtin_skills(conn, custom.skills)
            mcp_token = await db_issue_mcp_token(conn, user_id, companion_id, mcp_url)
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
            model=target.model if target is not None else "",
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

    async def reset(self, user_id: uuid.UUID, companion_id: str) -> None:
        """Ferme la session de la personne (le prochain message en rouvre une)."""
        live = self._live.pop((user_id, companion_id), None)
        if live is not None:
            await self._close(live, user_id, companion_id, reason="reset")

    async def close_companion(self, companion_id: str) -> None:
        """Ferme toutes les sessions d'un compagnon retiré du back-office."""
        for user_id, cid in [k for k in self._live if k[1] == companion_id]:
            live = self._live.pop((user_id, cid))
            await self._close(live, user_id, cid, reason="withdrawn")

    async def close_idle(self) -> None:
        limit = time.monotonic() - IDLE_SECONDS
        idle = [k for k, v in self._live.items() if v.last_used < limit and not v.lock.locked()]
        for user_id, companion_id in idle:
            live = self._live.pop((user_id, companion_id))
            await self._close(live, user_id, companion_id, reason="idle")

    async def close_all(self) -> None:
        for (user_id, companion_id), live in list(self._live.items()):
            await self._close(live, user_id, companion_id, reason="shutdown")
        self._live.clear()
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
        async with self._pool.acquire() as conn:
            await db_revoke_mcp_token(conn, token)


def _outdated(live: _Live, binding: str) -> bool:
    """La session ouverte n'est plus la bonne (ticket 9ab86ed6) : connexion, clé ou modèle
    changés depuis l'ouverture — le moteur parle encore à l'ancienne adresse, avec
    l'ancienne clé —, ou moteur arrêté (`broken`, que seul le moteur Claude pose ; lu par
    `getattr` pour ne rien demander de plus aux autres moteurs). Elle est refaite ; un tour
    en cours, lui, finit sur l'ancienne."""
    stale = live.binding != binding or bool(getattr(live.session, "broken", False))
    return stale and not live.lock.locked()


def _usable_token(link: CompanionLink | None) -> SecretValue:
    """Le jeton de la personne chez le fournisseur, s'il est utilisable."""
    if link is None or link.token is None:
        raise CompanionError(errors.COMPANION_TOKEN_MISSING)
    if link.token_expires_at is not None and link.token_expires_at <= datetime.now(UTC):
        raise CompanionError(errors.COMPANION_TOKEN_EXPIRED)
    return link.token
