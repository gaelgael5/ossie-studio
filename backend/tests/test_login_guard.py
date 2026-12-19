"""Garde de la connexion par mot de passe (ticket c47365dc) : un flot anonyme sur
`/api/login` ne gèle plus l'application, les essais répétés sur une adresse sont
freinés, et chaque échec est journalisé."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api import session as session_api
from ossie_studio.auth.login_guard import LoginGuard
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, create_plain_user

_SLOW = 0.3


def _slow_verification(*_args: object) -> bool:
    """Un calcul argon2 lent, rendu déterministe : la durée compte, pas le résultat."""
    time.sleep(_SLOW)
    return False


async def test_un_flot_anonyme_de_connexions_ne_gele_pas_les_autres_routes(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Attaque : 300 tentatives simultanées, sans compte. Avant, chacune gardait une
    connexion à la base pendant le calcul du mot de passe : le pool plein, toutes les
    autres routes répondaient 503 tant que durait le flot."""
    await bootstrap_admin(client)
    await client.post("/api/logout")
    monkeypatch.setattr("ossie_studio.auth.service.verify_password", _slow_verification)
    monkeypatch.setattr(
        "ossie_studio.auth.service.waste_time_like_a_verification", _slow_verification
    )
    # Une route qui attend plus de 2 s une connexion est refusée (503). Sans la garde, le
    # flot tiendrait le pool des dizaines de secondes ; 2 s laisse de la marge à une
    # machine chargée (tests en parallèle) sans masquer le défaut.
    app.state.pool.acquire_timeout = 2.0

    async def attempt(n: int) -> int:
        body = {"email": f"visiteur{n}@example.com", "password": "au-hasard"}
        return (await client.post("/api/login", json=body)).status_code

    flood = [asyncio.create_task(attempt(n)) for n in range(300)]
    await asyncio.sleep(_SLOW)
    probe = await client.get("/api/session")
    statuses = await asyncio.gather(*flood)
    assert probe.status_code == 200, probe.text
    # Les tentatives en trop sont refusées tout de suite, jamais par un pool plein.
    assert set(statuses) <= {401, 429}, set(statuses)
    assert 429 in statuses


async def test_apres_plusieurs_echecs_l_adresse_attend_puis_le_bon_mot_de_passe_passe(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    await create_plain_user(app, "lecteur@example.com", "autre-mot-de-passe")
    now = [1000.0]
    app.state.login_guard = LoginGuard(free_failures=3, base_delay=60.0, clock=lambda: now[0])
    wrong = {"email": ADMIN_EMAIL, "password": "faux-mot-de-passe"}
    right = {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    for _ in range(3):
        assert (await client.post("/api/login", json=wrong)).status_code == 401
    # Même le bon mot de passe attend : sinon le frein ne freinerait rien.
    for body in (right, {**right, "email": ADMIN_EMAIL.upper()}):
        throttled = await client.post("/api/login", json=body)
        assert throttled.status_code == 429, throttled.text
        assert throttled.json()["error"] == "login_throttled"
        assert throttled.json()["error_args"]["seconds"] == 60
    # Une autre adresse n'est pas concernée.
    other = {"email": "lecteur@example.com", "password": "autre-mot-de-passe"}
    assert (await client.post("/api/login", json=other)).status_code == 200
    await client.post("/api/logout")
    now[0] += 61
    assert (await client.post("/api/login", json=right)).status_code == 200
    await client.post("/api/logout")
    # Le succès efface le compteur : un nouvel échec ne bloque pas.
    assert (await client.post("/api/login", json=wrong)).status_code == 401
    assert (await client.post("/api/login", json=right)).status_code == 200


def test_le_delai_double_a_chaque_echec_et_reste_plafonne() -> None:
    """Jamais de blocage définitif : le délai a un plafond, et s'efface avec le temps."""
    now = [0.0]
    guard = LoginGuard(
        free_failures=2, base_delay=10.0, max_delay=35.0, window=100.0, clock=lambda: now[0]
    )
    delays = []
    for _ in range(5):
        guard.record_failure("a@example.com")
        delays.append(guard.retry_after("a@example.com"))
    assert delays == [None, 10, 20, 35, 35]
    now[0] += 200
    assert guard.retry_after("a@example.com") is None
    assert guard.record_failure("a@example.com") == 1


def test_reglage_par_defaut_cinq_echecs_puis_une_minute_qui_double_jusqu_a_quinze() -> None:
    """Décision de Gael : 5 échecs en 15 min, puis 1 min de refus, 2, 4, 8, 15 au plus ;
    15 min sans échec effacent le compteur."""
    now = [0.0]
    guard = LoginGuard(clock=lambda: now[0])
    delays = []
    for _ in range(10):
        guard.record_failure("a@example.com")
        delays.append(guard.retry_after("a@example.com"))
    assert delays == [None, None, None, None, 60, 120, 240, 480, 900, 900]
    now[0] += 900 + 15 * 60
    assert guard.retry_after("a@example.com") is None
    assert guard.record_failure("a@example.com") == 1


def test_la_memoire_des_echecs_est_bornee() -> None:
    guard = LoginGuard(max_tracked=50)
    for n in range(500):
        guard.record_failure(f"v{n}@example.com")
    assert len(guard._failures) == 50


class _Journal:
    """Faux journaliseur : la configuration garde chaque journaliseur à sa première
    utilisation, `structlog.testing.capture_logs` ne verrait rien."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def _record(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    info = warning = error = debug = exception = _record


async def test_un_echec_est_journalise_sans_le_mot_de_passe(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    journal = _Journal()
    monkeypatch.setattr(session_api, "log", journal)
    body = {"email": ADMIN_EMAIL, "password": "secret-a-ne-pas-ecrire"}
    assert (await client.post("/api/login", json=body)).status_code == 401
    failed = [fields for event, fields in journal.events if event == "login_failed"]
    assert len(failed) == 1
    assert failed[0]["email"] == ADMIN_EMAIL
    assert failed[0]["failures"] == 1
    assert "secret-a-ne-pas-ecrire" not in repr(journal.events)
