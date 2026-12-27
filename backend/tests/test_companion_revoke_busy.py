"""Ticket bcdd77c6, cas 3 : la révocation du jeton MCP d'une session fermée qui trouve le
pool épuisé n'échoue plus. La session est fermée quand même, et le jeton est révoqué au
passage suivant de la maintenance au lieu de rester valable jusqu'à son expiration."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from httpx import AsyncClient

from ossie_studio.companions.confirmations import Confirmations
from ossie_studio.companions.sessions import CompanionSessions, _Live
from ossie_studio.crypto import SecretValue
from ossie_studio.db import PoolBusyError
from ossie_studio.oauth.service import digest


class _Conn:
    def __init__(self, revoked: list[str]) -> None:
        self._revoked = revoked

    async def execute(self, sql: str, *args: Any) -> str:
        assert "revoked_at = now()" in sql
        self._revoked.append(args[0])
        return "UPDATE 1"


class _BusyPool:
    """Pool épuisé tant que `busy` est vrai : chaque prise lève `PoolBusyError`."""

    def __init__(self) -> None:
        self.busy = True
        self.revoked: list[str] = []

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[_Conn]:
        if self.busy:
            raise PoolBusyError
        yield _Conn(self.revoked)


async def _nothing_allowed() -> set[str]:
    return set()


class _Session:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


async def test_revocation_sur_pool_epuise_retentee_par_la_maintenance() -> None:
    pool = _BusyPool()
    sessions = CompanionSessions(pool, None, {}, AsyncClient)  # type: ignore[arg-type]
    user = uuid.uuid4()
    token = SecretValue("cmp_jeton-de-la-session")
    engine = _Session()
    confirmations = Confirmations(user, "claude", _nothing_allowed)
    live = _Live(session=engine, mcp_token=token, confirmations=confirmations)  # type: ignore[arg-type]
    sessions._live[(user, "claude", None)] = live

    # Fermeture pendant que le pool est épuisé : plus de PoolBusyError (un 503 pour
    # l'appelant), la session du moteur est fermée et oubliée.
    await sessions.reset(user, "claude")
    assert engine.closed
    assert (user, "claude", None) not in sessions._live
    assert pool.revoked == []

    # Passage de maintenance encore sur un pool épuisé : le jeton reste en attente.
    await sessions.close_idle()
    assert pool.revoked == []

    # Pool rendu : le passage suivant révoque le jeton, une seule fois.
    pool.busy = False
    await sessions.close_idle()
    assert pool.revoked == [digest(token.reveal())]
    await sessions.close_idle()
    assert pool.revoked == [digest(token.reveal())]


async def test_revocation_en_attente_faite_a_l_arret() -> None:
    pool = _BusyPool()
    sessions = CompanionSessions(pool, None, {}, AsyncClient)  # type: ignore[arg-type]
    await sessions._revoke(SecretValue("cmp_jeton-ouverture-ratee"))
    assert pool.revoked == []
    pool.busy = False
    await sessions.close_all()
    assert pool.revoked == [digest("cmp_jeton-ouverture-ratee")]
