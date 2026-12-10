"""Renouvellement du jeton GitHub de la personne (ticket b0c3d25b) : une application OAuth
qui fait expirer les jetons (8 heures) rend aussi un jeton de renouvellement (6 mois) ; le
compagnon Copilot continue de fonctionner sans que la personne relie son compte à nouveau.

GitHub est simulé par un point d'échange de jetons qui enregistre les requêtes et fait
tourner les jetons de renouvellement comme le vrai : chacun ne sert qu'une fois, un ancien
jeton rejoué est refusé (sans quoi une double dépense passerait inaperçue)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import copilot_token, errors
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.copilot_token import RENEW_MARGIN, CopilotTokens
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.service import db_save_token
from ossie_studio.crypto import SecretValue
from ossie_studio.forges import github_copilot
from ossie_studio.forges.github_copilot import refresh_grant
from tests.conftest import db_fetchrow
from tests.test_companion_linking import CALLBACK, CLIENT_SECRET, START, _configure
from tests.test_companions import FakeRuntime, _browser, _events, _person, _say

ME = "/api/me/companions"
EIGHT_HOURS = 28800
SIX_MONTHS = 15897600


# --- Doublures ---------------------------------------------------------------------------


class FakeGitHub:
    """Point d'échange de jetons de GitHub (`/login/oauth/access_token`) et API d'identité.

    `mode` : `ok`, `refused` (réponse 200 avec `error`, comme GitHub), `down` (injoignable).
    `gate` retient les renouvellements, pour en mettre deux en concurrence."""

    def __init__(self) -> None:
        self.refreshes: list[dict[str, list[str]]] = []
        self.valid = {"ghr_1"}
        self.counter = 1
        self.mode = "ok"
        self.gate: asyncio.Event | None = None
        # Code de retour → expirant (avec jeton de renouvellement) ou non.
        self.expiring_codes = {"code-ana"}

    def factory(self) -> Callable[[], httpx.AsyncClient]:
        return lambda: httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.com" and request.url.path == "/login/oauth/access_token":
            form = parse_qs(request.content.decode())
            if form.get("grant_type") == ["refresh_token"]:
                return await self._refresh(form)
            return self._exchange(form)
        if request.url.path == "/user":
            # Le login, jamais le jeton : la page le montre.
            return httpx.Response(200, json={"login": "octo-ana"})
        return httpx.Response(200, json={})

    def _exchange(self, form: dict[str, list[str]]) -> httpx.Response:
        if form["code"][0] in self.expiring_codes:
            return httpx.Response(200, json=self._grant("ghu_1", "ghr_1"))
        return httpx.Response(200, json={"access_token": "gho_fixe", "token_type": "bearer"})

    async def _refresh(self, form: dict[str, list[str]]) -> httpx.Response:
        self.refreshes.append(form)
        if self.gate is not None:
            await self.gate.wait()
        if self.mode == "down":
            raise httpx.ConnectError("GitHub injoignable")
        used = form["refresh_token"][0]
        if self.mode == "refused" or used not in self.valid:
            return httpx.Response(
                200,
                json={"error": "bad_refresh_token", "error_description": f"jeton {used} refusé"},
            )
        self.valid.discard(used)
        self.counter += 1
        refresh = f"ghr_{self.counter}"
        self.valid.add(refresh)
        return httpx.Response(200, json=self._grant(f"ghu_{self.counter}", refresh))

    @staticmethod
    def _grant(access: str, refresh: str) -> dict[str, Any]:
        return {
            "access_token": access,
            "expires_in": EIGHT_HOURS,
            "refresh_token": refresh,
            "refresh_token_expires_in": SIX_MONTHS,
            "token_type": "bearer",
            "scope": "",
        }


class Journal:
    """Faux journaliseur (la configuration garde chaque journaliseur à sa première
    utilisation : `capture_logs` ne verrait rien)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def _record(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    info = warning = error = debug = exception = _record

    def names(self) -> list[str]:
        return [name for name, _ in self.events]


@pytest.fixture
def github(app: FastAPI) -> FakeGitHub:
    fake = FakeGitHub()
    app.state.http_client_factory = fake.factory()
    return fake


@pytest.fixture
def runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> Journal:
    fake = Journal()
    monkeypatch.setattr(copilot_token, "log", fake)
    monkeypatch.setattr(github_copilot, "log", fake)
    return fake


# --- Outillage ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


async def _linked(
    app: FastAPI,
    email: str,
    *,
    token: str = "ghu_1",  # noqa: S107 — jeton factice du faux GitHub
    expires_in: timedelta | None,
    refresh: str | None = "ghr_1",
    refresh_expires_in: timedelta = timedelta(days=180),
) -> tuple[uuid.UUID, AsyncClient]:
    """Une personne reliée, avec le jeton et l'échéance voulus (déjà échu si négatif)."""
    user_id = await _person(app, email, ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        await db_save_token(
            conn,
            app.state.crypto,
            user_id,
            GITHUB_COPILOT,
            SecretValue(token),
            _now() + expires_in if expires_in is not None else None,
            email,
            refresh=SecretValue(refresh) if refresh is not None else None,
            refresh_expires_at=_now() + refresh_expires_in if refresh is not None else None,
        )
    return user_id, await _browser(app, email)


async def _stored(app: FastAPI, user_id: uuid.UUID) -> dict[str, Any]:
    row = await db_fetchrow(
        app,
        "SELECT token_encrypted, token_expires_at, refresh_token_encrypted, "
        "refresh_token_expires_at FROM companion_links WHERE user_id = $1",
        user_id,
    )
    assert row is not None
    crypto = app.state.crypto
    refresh = row["refresh_token_encrypted"]
    return {
        "token": crypto.decrypt(row["token_encrypted"]).reveal(),
        "token_expires_at": row["token_expires_at"],
        "refresh": crypto.decrypt(refresh).reveal() if refresh is not None else None,
        "refresh_expires_at": row["refresh_token_expires_at"],
        "refresh_blob": bytes(refresh) if refresh is not None else None,
    }


def _deltas(response: httpx.Response) -> list[str]:
    return [e["text"] for e in _events(response) if e["type"] == "delta"]


def _errors(response: httpx.Response) -> list[str]:
    return [e["code"] for e in _events(response) if e["type"] == "error"]


async def _oauth_link(http: AsyncClient, code: str) -> httpx.Response:
    start = await http.get(START)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    return await http.get(CALLBACK, params={"code": code, "state": state})


# --- Critère 1 : stocké chiffré, pour la personne seule, jamais rendu ----------------------


async def test_liaison_expirante_le_jeton_de_renouvellement_est_enregistre_chiffre_jamais_rendu(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    ana = await _browser(app, "ana@example.org")
    assert (await _oauth_link(ana, "code-ana")).status_code == 303

    stored = await _stored(app, user_id)
    assert stored["token"] == "ghu_1"
    assert stored["refresh"] == "ghr_1"
    assert b"ghr_1" not in stored["refresh_blob"]
    assert abs(stored["token_expires_at"] - (_now() + timedelta(hours=8))) < timedelta(minutes=1)
    six_months = _now() + timedelta(seconds=SIX_MONTHS)
    assert abs(stored["refresh_expires_at"] - six_months) < timedelta(minutes=1)
    for url in (ME, "/api/companions"):
        body = (await ana.get(url)).text
        assert "ghr_1" not in body and "ghu_1" not in body
    assert github.refreshes == []


# --- Critère 2 : jeton échu, le message suivant aboutit, les jetons sont remplacés ---------


async def test_jeton_echu_le_message_suivant_renouvelle_et_aboutit(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    user_id, ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))

    response = await _say(ana, "bonjour")

    assert _deltas(response)[0] == "ghu_2"
    assert _errors(response) == []
    assert len(github.refreshes) == 1
    form = github.refreshes[0]
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == ["ghr_1"]
    assert form["client_id"] == ["Iv1.app"]
    assert form["client_secret"] == [CLIENT_SECRET]
    stored = await _stored(app, user_id)
    assert (stored["token"], stored["refresh"]) == ("ghu_2", "ghr_2")
    assert stored["token_expires_at"] > _now() + timedelta(hours=7)


async def test_jeton_bientot_echu_renouvele_avant_l_echeance(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    soon = RENEW_MARGIN - timedelta(minutes=5)
    user_id, ana = await _linked(app, "ana@example.org", expires_in=soon)

    assert _deltas(await _say(ana, "bonjour"))[0] == "ghu_2"
    assert (await _stored(app, user_id))["refresh"] == "ghr_2"


async def test_jeton_encore_loin_de_l_echeance_aucun_renouvellement(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    later = RENEW_MARGIN + timedelta(minutes=30)
    _user_id, ana = await _linked(app, "ana@example.org", expires_in=later)

    assert _deltas(await _say(ana, "bonjour"))[0] == "ghu_1"
    assert github.refreshes == []


# --- Critère 3 : session ouverte avant l'échéance, encore active après ---------------------


async def test_session_ouverte_avant_l_echeance_le_tour_suivant_aboutit_avec_le_nouveau_jeton(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    user_id, ana = await _linked(app, "ana@example.org", expires_in=timedelta(hours=7))
    assert _deltas(await _say(ana, "premier message"))[0] == "ghu_1"
    # Le temps passe : la session est restée ouverte, le jeton arrive à échéance.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE companion_links SET token_expires_at = now() - interval '1 minute' "
            "WHERE user_id = $1",
            user_id,
        )

    response = await _say(ana, "second message")

    assert _errors(response) == []
    deltas = _deltas(response)
    assert deltas[0] == "ghu_2"
    # La session rouverte reçoit le fil stocké : la conversation continue.
    assert "premier message" in deltas[1]
    assert len(runtime.sessions) == 2
    assert runtime.sessions[0].closed
    assert runtime.sessions[1].spec.provider_token == SecretValue("ghu_2")
    assert len(github.refreshes) == 1


# --- Critère 4 : deux demandes simultanées, un seul renouvellement -------------------------


async def test_deux_demandes_simultanees_un_seul_renouvellement_meme_jeton(
    app: FastAPI, github: FakeGitHub
) -> None:
    await _configure(app)
    user_id, _ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))
    tokens = CopilotTokens(app.state.pool, app.state.crypto, github.factory())
    github.gate = asyncio.Event()

    first = asyncio.create_task(tokens.resolve(user_id, GITHUB_COPILOT))
    second = asyncio.create_task(tokens.resolve(user_id, GITHUB_COPILOT))
    for _ in range(200):
        if github.refreshes:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    github.gate.set()

    assert await first == await second == SecretValue("ghu_2")
    assert len(github.refreshes) == 1
    stored = await _stored(app, user_id)
    assert (stored["token"], stored["refresh"]) == ("ghu_2", "ghr_2")
    # La liaison reste valide : une demande suivante n'appelle plus GitHub.
    assert await tokens.resolve(user_id, GITHUB_COPILOT) == SecretValue("ghu_2")
    assert len(github.refreshes) == 1


async def test_demande_abandonnee_pendant_le_renouvellement_le_jeton_rendu_est_garde(
    app: FastAPI, github: FakeGitHub
) -> None:
    """Navigateur parti pendant l'appel à GitHub : le jeton de renouvellement est déjà
    dépensé chez GitHub, la réponse ne doit pas être perdue."""
    await _configure(app)
    user_id, _ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))
    tokens = CopilotTokens(app.state.pool, app.state.crypto, github.factory())
    github.gate = asyncio.Event()

    waiting = asyncio.create_task(tokens.resolve(user_id, GITHUB_COPILOT))
    for _ in range(200):
        if github.refreshes:
            break
        await asyncio.sleep(0.01)
    waiting.cancel()
    github.gate.set()
    for _ in range(200):
        if (await _stored(app, user_id))["refresh"] == "ghr_2":
            break
        await asyncio.sleep(0.01)

    assert (await _stored(app, user_id))["refresh"] == "ghr_2"
    assert await tokens.resolve(user_id, GITHUB_COPILOT) == SecretValue("ghu_2")


async def test_deux_onglets_au_moment_de_l_echeance_la_liaison_reste_valide(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    """Deux onglets, un message chacun, en même temps. Un seul tour à la fois par personne
    et compagnon (ticket 6c37b0a7) : le second attend son tour (ticket b44dd67c), puis
    aboutit ; les deux tours à la suite ne renouvellent le jeton qu'une fois."""
    await _configure(app)
    user_id, tab1 = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))
    tab2 = await _browser(app, "ana@example.org")

    responses = await asyncio.gather(_say(tab1, "un"), _say(tab2, "deux"))

    codes = [
        r.json()["error"] if r.status_code != 200 else (_errors(r) or ["ok"])[0] for r in responses
    ]
    assert codes == ["ok", "ok"]
    assert len(github.refreshes) == 1
    assert (await _stored(app, user_id))["refresh"] == "ghr_2"
    assert _errors(await _say(tab2, "trois")) == []
    assert len(github.refreshes) == 1


# --- Critère 5 : renouvellement refusé, la liaison expire, plus aucun appel ----------------


async def test_renouvellement_refuse_la_liaison_expire_et_n_est_plus_retentee(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    github.mode = "refused"
    user_id, ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))

    first = await _say(ana, "bonjour")
    second = await _say(ana, "encore")

    for response in (first, second):
        assert response.status_code == 409
        assert response.json()["error"] == errors.COMPANION_TOKEN_EXPIRED
    assert len(github.refreshes) == 1
    stored = await _stored(app, user_id)
    assert stored["refresh"] is None
    assert runtime.sessions == []


async def test_jeton_de_renouvellement_echu_aucun_appel_la_liaison_expire(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    _user_id, ana = await _linked(
        app,
        "ana@example.org",
        expires_in=timedelta(minutes=-1),
        refresh_expires_in=timedelta(minutes=-1),
    )

    response = await _say(ana, "bonjour")

    assert response.json()["error"] == errors.COMPANION_TOKEN_EXPIRED
    assert github.refreshes == []


async def test_renouvellement_concurrent_perdant_n_efface_pas_le_jeton_du_gagnant(
    app: FastAPI, github: FakeGitHub
) -> None:
    """Un autre processus a déjà dépensé le jeton de renouvellement (GitHub refuse
    l'ancien) et écrit le nouveau : le refus ne doit pas effacer ce dernier."""
    await _configure(app)
    user_id, _ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))
    tokens = CopilotTokens(app.state.pool, app.state.crypto, github.factory())
    github.gate = asyncio.Event()
    waiting = asyncio.create_task(tokens.resolve(user_id, GITHUB_COPILOT))
    for _ in range(200):
        if github.refreshes:
            break
        await asyncio.sleep(0.01)
    # Pendant ce temps, l'autre processus a renouvelé : GitHub ne connaît plus « ghr_1 ».
    github.valid = {"ghr_9"}
    async with app.state.pool.acquire() as conn:
        await db_save_token(
            conn,
            app.state.crypto,
            user_id,
            GITHUB_COPILOT,
            SecretValue("ghu_9"),
            _now() + timedelta(hours=8),
            "ana",
            refresh=SecretValue("ghr_9"),
            refresh_expires_at=_now() + timedelta(days=180),
        )
    github.gate.set()

    assert await waiting == SecretValue("ghu_9")
    assert (await _stored(app, user_id))["refresh"] == "ghr_9"


async def test_relie_a_nouveau_pendant_le_renouvellement_la_nouvelle_liaison_l_emporte(
    app: FastAPI, github: FakeGitHub
) -> None:
    await _configure(app)
    user_id, _ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))
    tokens = CopilotTokens(app.state.pool, app.state.crypto, github.factory())
    github.gate = asyncio.Event()
    waiting = asyncio.create_task(tokens.resolve(user_id, GITHUB_COPILOT))
    for _ in range(200):
        if github.refreshes:
            break
        await asyncio.sleep(0.01)
    async with app.state.pool.acquire() as conn:
        await db_save_token(
            conn,
            app.state.crypto,
            user_id,
            GITHUB_COPILOT,
            SecretValue("ghu_relie"),
            _now() + timedelta(hours=8),
            "ana",
            refresh=SecretValue("ghr_relie"),
            refresh_expires_at=_now() + timedelta(days=180),
        )
    github.gate.set()

    assert await waiting == SecretValue("ghu_relie")
    stored = await _stored(app, user_id)
    assert (stored["token"], stored["refresh"]) == ("ghu_relie", "ghr_relie")


# --- Critère 6 : GitHub injoignable, la liaison est gardée --------------------------------


async def test_github_injoignable_fournisseur_indisponible_puis_reprise(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    github.mode = "down"
    user_id, ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))

    response = await _say(ana, "bonjour")

    assert response.status_code == 502
    assert response.json()["error"] == errors.COMPANION_PROVIDER_UNAVAILABLE
    assert (await _stored(app, user_id))["refresh"] == "ghr_1"
    github.mode = "ok"
    assert _deltas(await _say(ana, "bonjour"))[0] == "ghu_2"


async def test_github_injoignable_jeton_encore_valide_la_conversation_continue(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    """Renouvellement anticipé qui échoue : le jeton actuel vaut encore, il sert."""
    await _configure(app)
    github.mode = "down"
    soon = RENEW_MARGIN - timedelta(minutes=5)
    user_id, ana = await _linked(app, "ana@example.org", expires_in=soon)

    assert _deltas(await _say(ana, "bonjour"))[0] == "ghu_1"
    assert (await _stored(app, user_id))["refresh"] == "ghr_1"


async def test_secret_de_l_application_absent_rien_n_est_efface(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE companion_settings SET secret_slug = NULL")
    user_id, ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))

    response = await _say(ana, "bonjour")

    assert response.json()["error"] == errors.COMPANION_NOT_ACCEPTED
    assert github.refreshes == []
    assert (await _stored(app, user_id))["refresh"] == "ghr_1"


# --- Critères 7 et 10 : sans jeton de renouvellement, rien ne change ----------------------


async def test_application_sans_expiration_aucun_appel_de_renouvellement(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    ana = await _browser(app, "ana@example.org")
    await _oauth_link(ana, "code-sans-expiration")

    stored = await _stored(app, user_id)
    assert (stored["token"], stored["token_expires_at"], stored["refresh"]) == (
        "gho_fixe",
        None,
        None,
    )
    assert _deltas(await _say(ana, "un"))[0] == "gho_fixe"
    assert _deltas(await _say(ana, "deux"))[0] == "gho_fixe"
    assert len(runtime.sessions) == 1
    assert github.refreshes == []


async def test_relier_a_nouveau_sans_expiration_efface_l_ancien_jeton_de_renouvellement(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    ana = await _browser(app, "ana@example.org")
    await _oauth_link(ana, "code-ana")
    assert (await _stored(app, user_id))["refresh"] == "ghr_1"

    await _oauth_link(ana, "code-sans-expiration")

    stored = await _stored(app, user_id)
    assert (stored["refresh"], stored["refresh_expires_at"]) == (None, None)


async def test_liaison_d_avant_le_ticket_fonctionne_jusqu_a_l_echeance_puis_demande_de_relier(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    soon = RENEW_MARGIN - timedelta(minutes=5)
    user_id, ana = await _linked(app, "ana@example.org", expires_in=soon, refresh=None)
    assert _deltas(await _say(ana, "bonjour"))[0] == "ghu_1"

    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE companion_links SET token_expires_at = now() - interval '1 minute' "
            "WHERE user_id = $1",
            user_id,
        )
    response = await _say(ana, "encore")

    assert response.json()["error"] == errors.COMPANION_TOKEN_EXPIRED
    assert github.refreshes == []
    # La session ouverte avec le jeton échu ne survit pas.
    assert runtime.sessions[0].closed


# --- Critère 8 : délier supprime les deux jetons ------------------------------------------


async def test_delier_supprime_le_jeton_d_acces_et_le_jeton_de_renouvellement(
    app: FastAPI, github: FakeGitHub, runtime: FakeRuntime
) -> None:
    await _configure(app)
    user_id, ana = await _linked(app, "ana@example.org", expires_in=timedelta(hours=7))

    assert (await ana.delete(f"{ME}/{GITHUB_COPILOT}")).status_code == 204

    row = await db_fetchrow(app, "SELECT 1 FROM companion_links WHERE user_id = $1", user_id)
    assert row is None


async def test_delier_pendant_le_renouvellement_la_liaison_n_est_pas_recreee(
    app: FastAPI, github: FakeGitHub
) -> None:
    await _configure(app)
    user_id, _ana = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))
    tokens = CopilotTokens(app.state.pool, app.state.crypto, github.factory())
    github.gate = asyncio.Event()
    waiting = asyncio.create_task(tokens.resolve(user_id, GITHUB_COPILOT))
    for _ in range(200):
        if github.refreshes:
            break
        await asyncio.sleep(0.01)
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM companion_links WHERE user_id = $1", user_id)
    github.gate.set()

    with pytest.raises(CompanionError) as refused:
        await waiting
    assert refused.value.code == errors.COMPANION_TOKEN_MISSING
    row = await db_fetchrow(app, "SELECT 1 FROM companion_links WHERE user_id = $1", user_id)
    assert row is None


# --- Critère 9 : journaux sans aucun jeton ni secret --------------------------------------


async def test_journaux_du_renouvellement_sans_aucune_valeur_de_jeton(
    app: FastAPI, github: FakeGitHub, journal: Journal
) -> None:
    await _configure(app)
    tokens = CopilotTokens(app.state.pool, app.state.crypto, github.factory())
    ana, _ = await _linked(app, "ana@example.org", expires_in=timedelta(minutes=-1))
    await tokens.resolve(ana, GITHUB_COPILOT)
    github.mode = "down"
    bob, _ = await _linked(app, "bob@example.org", expires_in=timedelta(minutes=-1))
    with pytest.raises(CompanionError):
        await tokens.resolve(bob, GITHUB_COPILOT)
    github.mode = "refused"
    with pytest.raises(CompanionError):
        await tokens.resolve(bob, GITHUB_COPILOT)

    names = journal.names()
    assert "companion_token_refreshed" in names
    assert "companion_token_refresh_unreachable" in names
    assert "companion_token_refresh_refused" in names
    everything = repr(journal.events)
    for secret in ("ghu_", "ghr_", CLIENT_SECRET, "refusé"):
        assert secret not in everything


# --- Le point d'échange de GitHub : trois issues distinctes -------------------------------


def _replying(response: httpx.Response | Exception) -> Callable[[], httpx.AsyncClient]:
    def handle(_request: httpx.Request) -> httpx.Response:
        if isinstance(response, Exception):
            raise response
        return response

    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (httpx.Response(200, json={"error": "bad_refresh_token"}), errors.COMPANION_TOKEN_EXPIRED),
        (
            httpx.Response(200, json={"error": "incorrect_client_credentials"}),
            errors.COMPANION_TOKEN_EXPIRED,
        ),
        (httpx.Response(400, json={"error": "unauthorized"}), errors.COMPANION_TOKEN_EXPIRED),
        (httpx.Response(429, json={}), errors.COMPANION_PROVIDER_UNAVAILABLE),
        # Sans champ `error`, ce n'est pas un verdict de GitHub : rien ne doit être effacé.
        (httpx.Response(403, text="<html>proxy</html>"), errors.COMPANION_PROVIDER_UNAVAILABLE),
        (httpx.Response(403, json={"message": "rate"}), errors.COMPANION_PROVIDER_UNAVAILABLE),
        (httpx.Response(200, json={}), errors.COMPANION_PROVIDER_UNAVAILABLE),
        (httpx.Response(503, text="indisponible"), errors.COMPANION_PROVIDER_UNAVAILABLE),
        (httpx.Response(200, text="<html>"), errors.COMPANION_PROVIDER_UNAVAILABLE),
        (httpx.ConnectTimeout("lent"), errors.COMPANION_PROVIDER_UNAVAILABLE),
    ],
)
async def test_renouvellement_refus_definitif_ou_panne_passagere(
    reply: httpx.Response | Exception, code: str
) -> None:
    with pytest.raises(CompanionError) as refused:
        await refresh_grant(_replying(reply), "Iv1.app", SecretValue("s"), SecretValue("ghr_1"))
    assert refused.value.code == code


async def test_renouvellement_sans_nouveau_jeton_de_renouvellement_garde_l_absence() -> None:
    """Application dont on a décoché l'expiration entre-temps : GitHub rend un jeton sans
    échéance et sans jeton de renouvellement."""
    reply = httpx.Response(200, json={"access_token": "gho_x", "token_type": "bearer"})
    grant = await refresh_grant(_replying(reply), "Iv1.app", SecretValue("s"), SecretValue("r"))
    assert (grant.token, grant.expires_in, grant.refresh_token) == (
        SecretValue("gho_x"),
        None,
        None,
    )
