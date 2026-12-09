from __future__ import annotations

import asyncio
from pathlib import Path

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


def test_volume_inscriptible_detecte(tmp_path: Path) -> None:
    status = check_volume_writable("work", tmp_path)
    assert status.writable is True


def test_volume_absent_detecte(tmp_path: Path) -> None:
    status = check_volume_writable("work", tmp_path / "nexiste-pas")
    assert status.writable is False
    assert status.detail == "répertoire absent"
