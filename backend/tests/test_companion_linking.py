"""Relier son compte au compagnon et choisir le profil agent accordé (ticket 97a9e0c6) :
flux OAuth GitHub (refus, abandon, état forgé, sans licence : rien d'enregistré),
profil choisi pris en compte au prochain appel d'outil, aucun accès sans profil,
déliaison, isolement entre personnes."""

from __future__ import annotations

import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.crypto import SecretValue
from tests.conftest import db_fetchrow
from tests.test_companions import (
    NO_LICENSE,
    FakeRuntime,
    _browser,
    _events,
    _person,
    _say,
    _tool_result,
)

ME = "/api/me/companions"
START = f"/api/companions/{GITHUB_COPILOT}/oauth/start"
CALLBACK = f"/api/companions/{GITHUB_COPILOT}/oauth/callback"
CLIENT_SECRET = "secret-de-l-application-oauth"
# Code de retour → jeton que GitHub rend pour lui.
CODES = {"code-ana": "gho_ana", "code-bob": "gho_bob", "code-sans-licence": NO_LICENSE}


def _github(request: httpx.Request) -> httpx.Response:
    if request.url.host == "github.com" and request.url.path == "/login/oauth/access_token":
        form = parse_qs(request.content.decode())
        assert form["client_secret"] == [CLIENT_SECRET]
        token = CODES.get(form["code"][0])
        if token is None:
            return httpx.Response(200, json={"error": "bad_verification_code"})
        return httpx.Response(200, json={"access_token": token, "token_type": "bearer"})
    token = request.headers["Authorization"].removeprefix("Bearer ")
    if request.url.path == "/user":
        return httpx.Response(200, json={"login": token.removeprefix("gho_")})
    if token == NO_LICENSE:
        return httpx.Response(404, json={"message": "Not Found"})
    return httpx.Response(200, json={})


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    app.state.http_client_factory = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(_github)
    )
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def _configure(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ('gh-app', 'App', 'github_oauth', $1)",
            app.state.crypto.encrypt(SecretValue(CLIENT_SECRET)),
        )
        await conn.execute(
            "INSERT INTO companion_settings (companion_id, client_id, secret_slug) "
            "VALUES ($1, 'Iv1.app', 'gh-app')",
            GITHUB_COPILOT,
        )
        await conn.execute(
            "INSERT INTO companion_acceptances (companion_id) VALUES ($1)", GITHUB_COPILOT
        )


async def _user(app: FastAPI, email: str, caps: list[str] | None = None) -> AsyncClient:
    await _person(app, email, caps if caps is not None else ["spaces:read"])
    return await _browser(app, email)


async def _link(http: AsyncClient, code: str) -> httpx.Response:
    start = await http.get(START)
    assert start.status_code == 303
    target = urlparse(start.headers["location"])
    assert target.netloc == "github.com"
    query = parse_qs(target.query)
    assert query["client_id"] == ["Iv1.app"]
    assert query["redirect_uri"] == [f"http://test{CALLBACK}"]
    return await http.get(CALLBACK, params={"code": code, "state": query["state"][0]})


def _back(response: httpx.Response) -> dict[str, list[str]]:
    assert response.status_code == 303
    location = urlparse(response.headers["location"])
    assert location.path == "/agent-connections"
    return parse_qs(location.query)


async def _lecture(app: FastAPI) -> str:
    async with app.state.pool.acquire() as conn:
        return str(await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'"))


# --- Relier -------------------------------------------------------------------------------


async def test_relier_enregistre_le_jeton_chiffre_jamais_rendu(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    back = _back(await _link(ana, "code-ana"))
    assert back == {"companion_linked": [GITHUB_COPILOT], "login": ["ana"]}

    me = await ana.get(ME)
    assert "gho_ana" not in me.text
    entry = me.json()["companions"][0]
    assert entry == {
        "id": GITHUB_COPILOT,
        "label": "GitHub Copilot",
        # Ajouté par le ticket 9ab86ed6 : Copilot demande un compte, Claude non.
        "needs_account": True,
        "linked": True,
        "provider_login": "ana",
        "agent_profile_id": None,
    }
    row = await db_fetchrow(app, "SELECT token_encrypted FROM companion_links")
    assert row is not None and b"gho_ana" not in bytes(row["token_encrypted"])
    assert (await ana.get("/api/companions")).json()[0]["linked"] is True


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"error": "access_denied"}, errors.COMPANION_OAUTH_DENIED),
        ({}, errors.COMPANION_OAUTH_DENIED),
        ({"code": "code-inconnu"}, errors.COMPANION_OAUTH_FAILED),
        ({"code": "code-sans-licence"}, errors.COMPANION_NO_LICENSE),
    ],
)
async def test_refus_abandon_echec_ou_sans_licence_rien_n_est_enregistre(
    app: FastAPI, fake_runtime: FakeRuntime, params: dict[str, str], code: str
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    start = await ana.get(START)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    back = _back(await ana.get(CALLBACK, params={**params, "state": state}))
    assert back == {"companion_error": [code]}
    assert await db_fetchrow(app, "SELECT 1 FROM companion_links") is None


async def test_etat_forge_ou_rejoue_refuse(app: FastAPI, fake_runtime: FakeRuntime) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    # Sans départ : aucun état en session.
    back = _back(await ana.get(CALLBACK, params={"code": "code-ana", "state": "forge"}))
    assert back == {"companion_error": [errors.COMPANION_OAUTH_FAILED]}
    # Un retour valide ne se rejoue pas : l'état est consommé.
    start = await ana.get(START)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    await ana.get(CALLBACK, params={"code": "code-ana", "state": state})
    replay = _back(await ana.get(CALLBACK, params={"code": "code-ana", "state": state}))
    assert replay == {"companion_error": [errors.COMPANION_OAUTH_FAILED]}


async def test_compagnon_non_accepte_ne_se_relie_pas(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    ana = await _user(app, "ana@example.org")
    assert _back(await ana.get(START)) == {"companion_error": [errors.COMPANION_NOT_ACCEPTED]}
    assert (await ana.get(ME)).json()["companions"] == []


# --- Profil agent accordé ------------------------------------------------------------------


async def test_sans_profil_le_compagnon_converse_mais_tout_outil_est_refuse(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    await _link(ana, "code-ana")
    events = _events(await _say(ana, "bonjour"))
    assert any(e["type"] == "delta" for e in events)
    success, payload = _tool_result(_events(await _say(ana, "call list_spaces")))
    assert not success and payload["error"] == "primitive_forbidden"


async def test_changer_de_profil_vaut_au_prochain_appel_sans_relancer(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    await _link(ana, "code-ana")
    lecture = await _lecture(app)

    chosen = await ana.put(
        f"{ME}/{GITHUB_COPILOT}/agent-profile", json={"agent_profile_id": lecture}
    )
    assert chosen.status_code == 200
    assert chosen.json()["companions"][0]["agent_profile_id"] == lecture
    assert _tool_result(_events(await _say(ana, "call list_spaces")))[0]

    await ana.put(f"{ME}/{GITHUB_COPILOT}/agent-profile", json={"agent_profile_id": None})
    success, payload = _tool_result(_events(await _say(ana, "call list_spaces")))
    assert not success and payload["error"] == "primitive_forbidden"
    assert len(fake_runtime.sessions) == 1  # même session, droits relus


async def test_profil_inutilisable_par_la_personne_refuse(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org", caps=[])  # aucune capacité
    await _link(ana, "code-ana")
    me = (await ana.get(ME)).json()
    assert me["agent_profiles"] == []
    response = await ana.put(
        f"{ME}/{GITHUB_COPILOT}/agent-profile", json={"agent_profile_id": await _lecture(app)}
    )
    assert response.status_code == 403
    assert response.json()["error"] == "agent_profile_not_usable"


async def test_choisir_un_profil_sans_compte_relie_refuse(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    response = await ana.put(
        f"{ME}/{GITHUB_COPILOT}/agent-profile", json={"agent_profile_id": await _lecture(app)}
    )
    assert response.status_code == 409
    assert response.json()["error"] == errors.COMPANION_TOKEN_MISSING


# --- Délier et isolement -------------------------------------------------------------------


async def test_delier_supprime_le_jeton_et_le_volet_demande_de_relier(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    await _link(ana, "code-ana")
    _events(await _say(ana, "bonjour"))

    assert (await ana.delete(f"{ME}/{GITHUB_COPILOT}")).status_code == 204
    assert await db_fetchrow(app, "SELECT 1 FROM companion_links") is None
    assert fake_runtime.sessions[0].closed
    assert (await ana.get("/api/companions")).json()[0]["linked"] is False
    response = await _say(ana, "encore")
    assert response.json()["error"] == errors.COMPANION_TOKEN_MISSING


async def test_personne_ne_voit_ni_ne_modifie_la_liaison_d_un_autre(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _configure(app)
    ana = await _user(app, "ana@example.org")
    bob = await _user(app, "bob@example.org")
    await _link(ana, "code-ana")

    assert (await bob.get(ME)).json()["companions"][0]["linked"] is False
    await bob.delete(f"{ME}/{GITHUB_COPILOT}")
    assert (await ana.get(ME)).json()["companions"][0]["provider_login"] == "ana"
    # Relier le sien n'écrase pas celui de l'autre.
    await _link(bob, "code-bob")
    rows = await db_fetchrow(app, "SELECT count(*) AS n FROM companion_links")
    assert rows is not None and rows["n"] == 2


async def test_profil_accorde_a_un_compagnon_compte_comme_en_service(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    from ossie_studio.agent_profiles.service import db_agent_profile_usage

    await _configure(app)
    ana = await _user(app, "ana@example.org")
    await _link(ana, "code-ana")
    lecture = await _lecture(app)
    await ana.put(f"{ME}/{GITHUB_COPILOT}/agent-profile", json={"agent_profile_id": lecture})
    async with app.state.pool.acquire() as conn:
        usage = await db_agent_profile_usage(conn, uuid.UUID(lecture))
    assert usage.in_use
    assert "github-copilot (ana@example.org)" in usage.connections
