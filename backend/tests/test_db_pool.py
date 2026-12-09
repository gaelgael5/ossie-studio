"""Le pool de connexions borne l'attente d'une connexion (ticket 924b77ee) : pool épuisé,
la prise est refusée après un délai — par un refus nommé — au lieu d'attendre sans fin."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.db import PoolBusyError, create_pool


def _dsn(test_database: str) -> str:
    return test_database.replace("postgresql+asyncpg://", "postgresql://")


@pytest.fixture
async def quick_pool(test_database: str) -> AsyncIterator[asyncpg.Pool]:
    """Un pool au délai d'attente très court, pour ne pas faire durer les tests."""
    pool = await create_pool(_dsn(test_database), acquire_timeout=0.2)
    try:
        yield pool
    finally:
        # `terminate`, pas `close` : un test en échec peut laisser des connexions sorties.
        pool.terminate()


async def _take_all(pool: asyncpg.Pool) -> list[asyncpg.Connection]:
    return [await pool.acquire() for _ in range(pool.get_max_size())]


async def test_pool_epuise_la_prise_est_refusee_apres_le_delai_sous_ses_trois_formes(
    quick_pool: asyncpg.Pool,
) -> None:
    held = await _take_all(quick_pool)
    started = time.monotonic()
    with pytest.raises(PoolBusyError):
        async with quick_pool.acquire():
            pass
    with pytest.raises(PoolBusyError):
        await quick_pool.acquire()
    # Les raccourcis du pool (`fetchval`…) prennent leur connexion par le même chemin.
    with pytest.raises(PoolBusyError):
        await quick_pool.fetchval("SELECT 1")
    waited = time.monotonic() - started
    assert 0.6 <= waited < 3, f"trois attentes de 0,2 s, pas {waited:.1f} s"
    # Les attentes refusées n'ont rien retenu : une connexion rendue est aussitôt reprise.
    await quick_pool.release(held.pop())
    assert await quick_pool.fetchval("SELECT 1") == 1
    for conn in held:
        await quick_pool.release(conn)
    assert quick_pool.get_idle_size() == quick_pool.get_size()


async def test_une_connexion_rendue_avant_le_delai_est_obtenue_sans_refus(
    test_database: str,
) -> None:
    pool = await create_pool(_dsn(test_database), acquire_timeout=5.0)
    try:
        held = await _take_all(pool)

        async def give_back() -> None:
            await asyncio.sleep(0.1)
            await pool.release(held.pop())

        giving = asyncio.create_task(give_back())
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT 1") == 1
        await giving
        for conn in held:
            await pool.release(conn)
    finally:
        pool.terminate()


async def test_un_delai_donne_a_la_prise_remplace_celui_du_pool(test_database: str) -> None:
    pool = await create_pool(_dsn(test_database), acquire_timeout=30.0)
    try:
        held = await _take_all(pool)
        started = time.monotonic()
        with pytest.raises(PoolBusyError):
            await pool.acquire(timeout=0.1)
        assert time.monotonic() - started < 3
        for conn in held:
            await pool.release(conn)
    finally:
        pool.terminate()


async def test_pool_epuise_une_route_repond_503_database_busy_puis_reprend(
    app: FastAPI, client: AsyncClient
) -> None:
    pool = app.state.pool
    pool.acquire_timeout = 0.2
    held = await _take_all(pool)
    try:
        # Borné : sans délai d'attente, cette requête ne revenait jamais.
        response = await asyncio.wait_for(client.get("/api/session"), 5)
    finally:
        for conn in held:
            await pool.release(conn)
    assert response.status_code == 503
    assert response.json() == {"error": "database_busy", "error_args": {}}
    assert (await client.get("/api/session")).status_code == 200


async def test_pool_epuise_la_surface_mcp_repond_503_database_busy(
    app: FastAPI, client: AsyncClient
) -> None:
    pool = app.state.pool
    pool.acquire_timeout = 0.2
    held = await _take_all(pool)
    try:
        response = await asyncio.wait_for(
            client.post("/mcp", headers={"Authorization": "Bearer osk_inconnu"}, json={}), 5
        )
    finally:
        for conn in held:
            await pool.release(conn)
    # Ni 401 (le jeton n'a pas pu être vérifié), ni 500 : la cause est dite.
    assert response.status_code == 503
    assert response.json() == {"error": "database_busy"}
