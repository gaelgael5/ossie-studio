from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Generator
from types import TracebackType
from typing import Any

import asyncpg
import structlog

log = structlog.get_logger(__name__)

# Attente maximale d'une connexion libre (ticket 924b77ee). Sans borne, un pool épuisé
# gelait toute l'application, sonde de santé comprise, jusqu'au redémarrage : mieux vaut
# refuser une requête que les retenir toutes. Valeur PROVISOIRE — le ticket réserve le
# choix du délai à Gael ; assez longue pour absorber une pointe, assez courte pour que la
# personne voie une erreur plutôt qu'un écran qui tourne.
ACQUIRE_TIMEOUT_SECONDS = 10.0


class PoolBusyError(Exception):
    """Aucune connexion du pool ne s'est libérée dans le délai.

    Classe à part, volontairement pas un `TimeoutError` : celui-ci est aussi levé par les
    appels réseau (forges, fournisseurs), et les `except TimeoutError` qui les entourent
    prendraient un pool épuisé pour une forge lente. L'API le traduit en 503
    `database_busy` (`errors.pool_busy_handler`)."""


async def _init_connection(conn: asyncpg.Connection) -> None:
    # jsonb ↔ dict/list transparents : on lit et écrit du JSON natif, pas du texte.
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


class _BoundedAcquire:
    """Ce que rend `BoundedPool.acquire()` : s'emploie comme celui d'asyncpg (`async with`
    ou `await`), l'attente de la connexion en moins."""

    def __init__(self, pool: asyncpg.Pool, inner: Any, seconds: float) -> None:
        self._pool = pool
        self._inner = inner
        self._seconds = seconds

    async def _bounded(self, waiting: Awaitable[Any]) -> Any:
        # Le délai est tenu ici et non passé à asyncpg (`acquire(timeout=…)`) : asyncpg le
        # réapplique à la remise de la connexion, ce qui ferait aussi échouer la sortie
        # d'un `async with` — seule l'attente doit être bornée.
        try:
            async with asyncio.timeout(self._seconds):
                return await waiting
        except TimeoutError as exc:
            log.warning(
                "db_pool_busy",
                waited_seconds=self._seconds,
                size=self._pool.get_size(),
                idle=self._pool.get_idle_size(),
            )
            raise PoolBusyError(f"aucune connexion libre après {self._seconds:g} s") from exc

    async def __aenter__(self) -> asyncpg.Connection:
        return await self._bounded(self._inner.__aenter__())

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._inner.__aexit__(exc_type, exc, tb)

    async def _awaited(self) -> asyncpg.Connection:
        return await self._inner

    def __await__(self) -> Generator[Any, None, asyncpg.Connection]:
        return self._bounded(self._awaited()).__await__()


class BoundedPool(asyncpg.Pool):  # type: ignore[misc]  # asyncpg n'est pas typé
    """Le pool d'asyncpg, dont toute prise de connexion est bornée dans le temps.

    Borne posée ici, au seul point de passage, et non dans `deps.get_conn` : la sonde de
    santé, la surface MCP, OAuth et les tâches de fond prennent leurs connexions au pool
    directement, et une requête qui en tient déjà une peut en demander une seconde — c'est
    cette seconde prise, sans délai, qui transformait un pool plein en interblocage."""

    def __init__(self, *args: Any, acquire_timeout: float, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Public : lu à chaque prise, les tests le raccourcissent.
        self.acquire_timeout = acquire_timeout

    def acquire(self, *, timeout: float | None = None) -> Any:
        """`timeout` remplace le délai du pool pour cette prise (la sonde de santé en
        donne un plus court)."""
        seconds = self.acquire_timeout if timeout is None else timeout
        return _BoundedAcquire(self, super().acquire(), seconds)


async def create_pool(
    dsn: str, *, acquire_timeout: float = ACQUIRE_TIMEOUT_SECONDS
) -> asyncpg.Pool:
    # `asyncpg.create_pool` ne sait pas rendre une sous-classe : le pool est construit
    # comme lui (ses valeurs par défaut de `max_queries` et de durée d'inactivité sont
    # recopiées), puis initialisé par `await`.
    pool = BoundedPool(
        dsn,
        acquire_timeout=acquire_timeout,
        min_size=1,
        max_size=10,
        max_queries=50000,
        max_inactive_connection_lifetime=300.0,
        init=_init_connection,
        loop=None,
        connection_class=asyncpg.Connection,
        record_class=asyncpg.Record,
    )
    await pool
    return pool
