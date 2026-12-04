"""Minuteur interne de la surveillance des branches (ticket ccb505f1).

Une passe par minute : les flux actifs dont l'heure est venue (`next_check_at`, en base)
sont vérifiés. Le rythme de chaque flux vit en base, pas en mémoire : après un
redémarrage, les flux reprennent leur rythme, et un flux en retard est vérifié à la
première passe. Le minuteur ne fait que signaler : jamais de collecte ni de mise à jour.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

import asyncpg
import structlog

from ossie_studio.branch_watch.service import HttpFactory, KnownCommits, check_watches
from ossie_studio.branch_watch.store import db_list_due
from ossie_studio.crypto import CryptoService

log = structlog.get_logger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC)


class BranchWatcher:
    TICK_SECONDS = 60.0

    def __init__(
        self,
        pool: asyncpg.Pool,
        crypto: CryptoService,
        http_factory: HttpFactory,
        known: KnownCommits,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._pool = pool
        self._crypto = crypto
        self._http_factory = http_factory
        self.known = known
        self._clock = clock

    async def run_due(self, now: datetime | None = None) -> int:
        """Une passe : vérifie les flux dont l'heure est venue ; rend leur nombre."""
        now = now or self._clock()
        async with self._pool.acquire() as conn:
            due = await db_list_due(conn, now)
            if due:
                await check_watches(conn, self._crypto, self._http_factory, self.known, due, now)
        return len(due)

    async def forever(self) -> None:
        while True:
            try:
                await self.run_due()
            except Exception as exc:
                # Une ligne, sans trace : les causes par flux sont déjà sur les flux.
                log.warning("branch_watch_pass_failed", error=type(exc).__name__)
            await asyncio.sleep(self.TICK_SECONDS)
