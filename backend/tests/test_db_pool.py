"""Le pool de connexions borne l'attente d'une connexion (ticket 924b77ee) : pool épuisé,
la prise est refusée après un délai — par un refus nommé — au lieu d'attendre sans fin."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.types import Message, Receive, Scope, Send

from ossie_studio.db import PoolBusyError, create_pool
from ossie_studio.mcp_surface.caller import McpCaller
from tests.conftest import key_issuer_id
from tests.mcp_helpers import call_tool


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


async def test_pool_epuise_apres_la_garde_l_outil_mcp_rend_database_busy(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket bcdd77c6, cas 2 : la garde de `/mcp` a obtenu sa connexion, puis le pool
    s'épuise avant que l'outil prenne la sienne. L'appel ressortait en erreur interne du
    SDK MCP, sans nom ; il rend une erreur d'outil `database_busy`."""
    pool = app.state.pool
    async with pool.acquire() as conn:
        profile = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await key_issuer_id(conn)
    token = "test-key-token-pool-epuise"
    caller = McpCaller(kind="key", ref="key-1", agent_profile_id=profile, issuer_id=admin_id)

    async def resolver(_conn: asyncpg.Connection, presented: str, _res: str) -> McpCaller | None:
        return caller if presented == token else None

    app.state.mcp_resolvers.append(resolver)
    pool.acquire_timeout = 0.2
    manager = app.state.mcp_session_manager
    serve = manager.handle_request
    held: list[asyncpg.Connection] = []

    async def exhausted_for_tools(scope: Scope, receive: Receive, send: Send) -> None:
        # Appelé par la garde une fois l'appelant reconnu (sa connexion est rendue) : pour
        # un appel d'outil, toutes les connexions sont prises avant que l'outil s'exécute.
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        if b'"tools/call"' in body:
            held.extend(await _take_all(pool))
        replay: list[Message] = [{"type": "http.request", "body": body, "more_body": False}]

        async def replayed() -> Message:
            return replay.pop() if replay else await receive()

        await serve(scope, replayed, send)

    monkeypatch.setattr(manager, "handle_request", exhausted_for_tools)
    try:
        result = await asyncio.wait_for(call_tool(app, token, "list_spaces"), 10)
    finally:
        for conn in held:
            await pool.release(conn)
    assert held, "l'appel d'outil est bien passé par la garde"
    assert result.is_error
    assert result.structured_content == {"error": "database_busy"}


async def test_pool_epuise_un_point_d_entree_oauth_repond_503_database_busy(
    app: FastAPI,
) -> None:
    """Ticket bcdd77c6, critère 3 : `/token` lit le client en base avant tout ; pool épuisé,
    la réponse est le 503 nommé de la garde, pas une erreur 500."""
    base = "https://ossie.example.org"
    app.state.settings.public_base_url = base
    pool = app.state.pool
    pool.acquire_timeout = 0.2
    form = {
        "grant_type": "authorization_code",
        "client_id": "client-inconnu",
        "code": "code",
        "redirect_uri": "http://localhost:3118/callback",
        "code_verifier": "v" * 43,
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url=base) as http:
        held = await _take_all(pool)
        try:
            response = await asyncio.wait_for(http.post("/token", data=form), 5)
        finally:
            for conn in held:
                await pool.release(conn)
        assert response.status_code == 503
        assert response.json() == {"error": "database_busy"}
        # Pool rendu : le même appel reçoit la réponse ordinaire d'un client inconnu.
        again = await http.post("/token", data=form)
    assert again.status_code == 401
