"""Sessions de compagnon : une par personne et par compagnon, jamais partagée.

Une session est ouverte au premier message, avec le jeton de la personne chez le
fournisseur et un jeton MCP émis pour elle ; elle reste vivante entre deux
messages (le moteur garde le fil de la conversation) et se ferme sur inactivité,
sur demande, ou à l'arrêt de l'application — en révoquant son jeton MCP.

Un seul tour à la fois par session : un second message pendant qu'une réponse
s'écrit est refusé (`companion_busy`) plutôt que mis en file, pour que l'écran
n'affiche jamais deux réponses entremêlées.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

import asyncpg
import structlog

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import BY_ID
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import (
    CompanionEvent,
    CompanionRuntime,
    RuntimeSession,
    SessionSpec,
)
from ossie_studio.companions.service import (
    CompanionLink,
    db_get_link,
    db_is_accepted,
    db_issue_mcp_token,
    db_revoke_mcp_token,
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
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_used: float = field(default_factory=time.monotonic)
    # Session neuve : le moteur ne connaît pas encore la conversation stockée.
    fresh: bool = True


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
        async with live.lock:
            if live.fresh:
                prompt = replay + prompt
                live.fresh = False
            try:
                async for event in live.session.send(prompt):
                    yield event
            finally:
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
        async with self._opening.setdefault((user_id, companion_id), asyncio.Lock()):
            live = self._live.get((user_id, companion_id))
            if live is None:
                live = await self._open(runtime, user_id, companion_id, mcp_url)
                self._live[(user_id, companion_id)] = live
        if live.lock.locked():
            raise CompanionError(errors.COMPANION_BUSY)
        return live

    def _runtime(self, companion_id: str) -> CompanionRuntime:
        runtime = self._runtimes.get(companion_id)
        if companion_id not in BY_ID or runtime is None:
            raise CompanionError(errors.COMPANION_UNKNOWN)
        return runtime

    async def _open(
        self, runtime: CompanionRuntime, user_id: uuid.UUID, companion_id: str, mcp_url: str
    ) -> _Live:
        async with self._pool.acquire() as conn:
            link = await db_get_link(conn, self._crypto, user_id, companion_id)
        token = _usable_token(link)
        await runtime.check_access(token)
        async with self._pool.acquire() as conn:
            mcp_token = await db_issue_mcp_token(conn, user_id, companion_id, mcp_url)
        spec = SessionSpec(user_id, companion_id, token, mcp_url, mcp_token)
        try:
            session = await runtime.open(spec)
        except BaseException:
            await self._revoke(mcp_token)
            raise
        log.info("companion_session_opened", companion_id=companion_id, user_id=str(user_id))
        return _Live(session=session, mcp_token=mcp_token)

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


def _usable_token(link: CompanionLink | None) -> SecretValue:
    """Le jeton de la personne chez le fournisseur, s'il est utilisable."""
    if link is None or link.token is None:
        raise CompanionError(errors.COMPANION_TOKEN_MISSING)
    if link.token_expires_at is not None and link.token_expires_at <= datetime.now(UTC):
        raise CompanionError(errors.COMPANION_TOKEN_EXPIRED)
    return link.token
