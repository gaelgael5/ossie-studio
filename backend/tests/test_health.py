from __future__ import annotations

import asyncio
from pathlib import Path

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio import health
from ossie_studio.health import resolve_health
from ossie_studio.volumes import check_volume_writable
from tests.conftest import make_settings


async def test_health_endpoint_200_quand_tout_va(client: AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["database"]["reachable"] is True
    assert body["database"]["up_to_date"] is True
    assert all(v["writable"] for v in body["volumes"])


async def test_health_503_si_volume_absent(
    app: FastAPI, tmp_path: Path, test_database: str
) -> None:
    # Settings dont le volume de travail pointe un répertoire inexistant.
    settings = make_settings(tmp_path, test_database)
    object.__setattr__(settings, "work_volume_path", tmp_path / "absent")
    report = await resolve_health(app.state.pool, settings)
    assert report.ok is False
    work = next(v for v in report.volumes if v.name == "work")
    assert work.writable is False
    assert work.detail is not None


async def test_health_503_sans_attendre_quand_le_pool_est_epuise(
    app: FastAPI, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 924b77ee : pool épuisé, la sonde reçoit un 503 dans son propre délai, au
    lieu d'attendre une connexion sans fin (elle-même ne revenait jamais)."""
    monkeypatch.setattr(health, "PROBE_ACQUIRE_SECONDS", 0.2)
    pool = app.state.pool
    # Le délai général est laissé long : c'est celui de la sonde qui doit jouer.
    pool.acquire_timeout = 30.0
    held = [await pool.acquire() for _ in range(pool.get_max_size())]
    try:
        response = await asyncio.wait_for(client.get("/api/health"), 5)
    finally:
        for conn in held:
            await pool.release(conn)
    assert response.status_code == 503
    body = response.json()
    assert body["ok"] is False
    assert body["database"]["reachable"] is False
    assert "connexion" in body["database"]["detail"]
    assert (await client.get("/api/health")).status_code == 200


class _FailingPool:
    """Un pool dont l'acquisition lève `error` (base injoignable, pool qui ferme…)."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def acquire(self, timeout: float | None = None) -> _FailingPool:
        return self

    async def __aenter__(self) -> None:
        raise self.error

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def warning(self, event: str, **fields: object) -> None:
        self.events.append((event, fields))


async def test_base_injoignable_detail_public_sans_texte_interne(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ticket 412b059a, critère 3 : la réponse publique ne recopie plus l'exception
    (adresse et port internes ici) ; la cause complète va au journal du serveur."""
    recorder = _Recorder()
    monkeypatch.setattr(health, "log", recorder)
    error = OSError("Connect call failed ('10.9.8.7', 5432)")
    status = await health._db_check(_FailingPool(error))  # type: ignore[arg-type]
    assert status.reachable is False
    assert "10.9.8.7" not in str(status) and "5432" not in str(status)
    assert [e for e, _f in recorder.events] == ["health_database_unreachable"]
    assert "10.9.8.7" in str(recorder.events[0][1])


async def test_pool_qui_ferme_rend_injoignable_pas_500(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ticket 412b059a, critère 2 : une erreur du pilote hors `PostgresError` (« pool is
    closing » pendant l'arrêt) rend la base injoignable (503), jamais une exception (500)."""
    monkeypatch.setattr(health, "log", _Recorder())
    pool = _FailingPool(asyncpg.InterfaceError("pool is closing"))
    status = await health._db_check(pool)  # type: ignore[arg-type]
    assert (status.reachable, status.up_to_date) == (False, False)
    assert "closing" not in str(status)


def test_volume_inscriptible_detecte(tmp_path: Path) -> None:
    status = check_volume_writable("work", tmp_path)
    assert status.writable is True


def test_volume_absent_detecte(tmp_path: Path) -> None:
    status = check_volume_writable("work", tmp_path / "nexiste-pas")
    assert status.writable is False
    assert status.detail == "répertoire absent"
