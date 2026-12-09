"""Socle des compagnons (enabler d990a3d2) : sessions par personne, accès par la
seule surface MCP, droits relus à chaque appel, refus nommés au démarrage.

Le moteur du compagnon est simulé (aucune CLI Copilot) mais ses appels d'outils
traversent la vraie surface MCP avec le jeton émis pour la personne ; GitHub est
simulé par un transport HTTP."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.copilot import CopilotRuntime, session_options
from ossie_studio.companions.runtime import CompanionEvent, SessionSpec, ToolRequest
from ossie_studio.companions.service import (
    CompanionLink,
    db_accept,
    db_set_link,
    db_withdraw,
)
from ossie_studio.crypto import SecretValue
from ossie_studio.forges.github_copilot import check_copilot_access
from ossie_studio.mcp_surface.catalog import CATALOG, PUBLISHING, Primitive
from tests.conftest import create_plain_user, login
from tests.mcp_helpers import mcp_client

PASSWORD = "motdepasse-solide"
GOOD = "gho_bon"
REVOKED = "gho_revoque"
NO_LICENSE = "gho_sans_licence"


# --- Doublures ---------------------------------------------------------------------


def _fake_github(request: httpx.Request) -> httpx.Response:
    token = request.headers["Authorization"].removeprefix("Bearer ")
    if token == REVOKED:
        return httpx.Response(401, json={"message": "Bad credentials"})
    if request.url.path == "/user":
        return httpx.Response(200, json={"login": token})
    if token == NO_LICENSE:
        return httpx.Response(404, json={"message": "Not Found"})
    return httpx.Response(200, json={"copilot_plan": "individual"})


def _github_factory() -> Callable[[], httpx.AsyncClient]:
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(_fake_github))


class FakeSession:
    """Rejoue un script : « call <primitive> [json] » (plusieurs séparés par « && »)
    demande la permission comme le moteur réel (`spec.confirm`), puis appelle l'outil
    par la vraie surface MCP ; tout autre texte est renvoyé, marqué du jeton."""

    def __init__(self, app: FastAPI, spec: SessionSpec) -> None:
        self.app = app
        self.spec = spec
        self.closed = False

    async def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        if prompt.startswith("call "):
            for index, step in enumerate(prompt.split(" && "), start=1):
                async for event in self._call(step, f"c{index}"):
                    yield event
        else:
            for word in (self.spec.provider_token.reveal(), prompt):
                await asyncio.sleep(0.01)  # laisse l'autre session s'intercaler
                yield CompanionEvent(type="delta", text=word)
        yield CompanionEvent(type="done")

    async def _call(self, step: str, call_id: str) -> AsyncIterator[CompanionEvent]:
        _, name, *rest = step.split(" ", 2)
        args = json.loads(rest[0]) if rest else {}
        yield CompanionEvent(type="tool_start", tool=name, tool_call_id=call_id)
        if not await self.spec.confirm(ToolRequest(name, args, call_id)):
            yield CompanionEvent(type="tool_end", tool_call_id=call_id, success=False)
            yield CompanionEvent(type="message", text='{"error": "refused_by_user"}')
            return
        async with mcp_client(self.app, self.spec.mcp_token.reveal()) as client:
            result = await client.call_tool(name, args)
        yield CompanionEvent(type="tool_end", tool_call_id=call_id, success=not result.is_error)
        yield CompanionEvent(type="message", text=result.content[0].text)

    async def close(self) -> None:
        self.closed = True


class FakeRuntime(CopilotRuntime):
    """Le vrai contrôle d'accès GitHub, une session simulée à la place de la CLI."""

    def __init__(self, app: FastAPI) -> None:
        super().__init__(_github_factory())
        self.app = app
        self.sessions: list[FakeSession] = []

    async def open(self, spec: SessionSpec) -> FakeSession:  # type: ignore[override]
        session = FakeSession(self.app, spec)
        self.sessions.append(session)
        return session

    async def stop(self) -> None:
        return None


@pytest.fixture
def runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


# --- Outillage ---------------------------------------------------------------------


async def _profile_id(app: FastAPI, slug: str) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = $1", slug)
    assert isinstance(value, uuid.UUID)
    return value


async def _person(app: FastAPI, email: str, caps: list[str]) -> uuid.UUID:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id", email, caps
        )
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile
        )
    assert isinstance(user_id, uuid.UUID)
    return user_id


async def _set_caps(app: FastAPI, user_id: uuid.UUID, caps: list[str]) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = $2 "
            "WHERE id = (SELECT profile_id FROM users WHERE id = $1)",
            user_id,
            caps,
        )


async def _link(
    app: FastAPI,
    user_id: uuid.UUID,
    token: str | None,
    *,
    profile: str = "lecture",
    expires_at: datetime | None = None,
) -> None:
    link = CompanionLink(
        user_id=user_id,
        companion_id=GITHUB_COPILOT,
        agent_profile_id=await _profile_id(app, profile),
        token=SecretValue(token) if token is not None else None,
        token_expires_at=expires_at,
    )
    async with app.state.pool.acquire() as conn:
        await db_set_link(conn, app.state.crypto, link)


async def _accept(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        await db_accept(conn, GITHUB_COPILOT, None)


async def _browser(app: FastAPI, email: str) -> AsyncClient:
    http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(http, email, PASSWORD)
    return http


async def _say(http: AsyncClient, text: str, companion: str = GITHUB_COPILOT) -> httpx.Response:
    return await http.post(f"/api/companions/{companion}/messages", json={"text": text})


def _events(response: httpx.Response) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def _tool_result(events: list[dict[str, Any]]) -> tuple[bool, dict[str, Any]]:
    end = next(e for e in events if e["type"] == "tool_end")
    message = next(e for e in events if e["type"] == "message")
    return bool(end["success"]), json.loads(message["text"])


async def _ready(app: FastAPI, email: str, caps: list[str], token: str = GOOD) -> AsyncClient:
    user_id = await _person(app, email, caps)
    await _link(app, user_id, token)
    return await _browser(app, email)


# --- Sessions par personne ------------------------------------------------------------


async def test_deux_personnes_conversent_en_meme_temps_chacune_avec_son_jeton(
    app: FastAPI, runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"], token="gho_ana")
    bob = await _ready(app, "bob@example.org", ["spaces:read"], token="gho_bob")

    r_ana, r_bob = await asyncio.gather(_say(ana, "bonjour"), _say(bob, "salut"))

    assert [e["text"] for e in _events(r_ana) if e["type"] == "delta"] == ["gho_ana", "bonjour"]
    assert [e["text"] for e in _events(r_bob) if e["type"] == "delta"] == ["gho_bob", "salut"]
    tokens = sorted(s.spec.provider_token.reveal() for s in runtime.sessions)
    assert tokens == ["gho_ana", "gho_bob"]
    assert runtime.sessions[0].spec.mcp_token != runtime.sessions[1].spec.mcp_token


async def test_la_session_est_reprise_au_message_suivant_puis_fermee_sur_demande(
    app: FastAPI, runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await _say(ana, "un"))
    _events(await _say(ana, "deux"))
    assert len(runtime.sessions) == 1

    assert (await ana.delete(f"/api/companions/{GITHUB_COPILOT}/session")).status_code == 204
    assert runtime.sessions[0].closed
    # Son jeton MCP est révoqué : il n'ouvre plus la surface.
    token = runtime.sessions[0].spec.mcp_token.reveal()
    with pytest.raises(Exception):  # noqa: B017 — le client MCP lève sur un 401
        async with mcp_client(app, token) as client:
            await client.list_tools()
    _events(await _say(ana, "trois"))
    assert len(runtime.sessions) == 2


# --- Droits : ceux de la personne, par la surface MCP ---------------------------------


async def test_le_compagnon_lit_par_la_surface_mcp_au_nom_de_la_personne(
    app: FastAPI, runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    success, payload = _tool_result(_events(await _say(ana, "call list_spaces")))
    assert success
    assert payload["spaces"] == []


async def test_profil_lecture_seule_l_ecriture_est_refusee_comme_erreur_d_outil(
    app: FastAPI, runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    success, payload = _tool_result(_events(await _say(ana, "call resolve_merge")))
    assert not success
    assert payload["error"] == "primitive_forbidden"


async def test_capacite_retiree_pendant_la_conversation_refusee_a_l_appel_suivant(
    app: FastAPI, runtime: FakeRuntime
) -> None:
    await _accept(app)
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    await _link(app, user_id, GOOD)
    ana = await _browser(app, "ana@example.org")
    assert _tool_result(_events(await _say(ana, "call list_spaces")))[0]

    await _set_caps(app, user_id, [])
    success, payload = _tool_result(_events(await _say(ana, "call list_spaces")))
    assert not success
    assert payload["error"] == "primitive_forbidden"
    assert len(runtime.sessions) == 1  # même session, droits relus


async def test_aucune_primitive_qui_publie_n_est_donnee_a_un_compagnon(
    app: FastAPI, runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ossie_studio.mcp_surface import authz

    # Une primitive de lecture marquée « publie » : donnée au profil, jamais au compagnon.
    monkeypatch.setattr(authz, "PUBLISHING", frozenset({"list_spaces"}))
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    success, payload = _tool_result(_events(await _say(ana, "call list_spaces")))
    assert not success
    assert payload["error"] == "primitive_forbidden"


def test_le_catalogue_ne_contient_aucune_primitive_qui_publie() -> None:
    assert frozenset() == PUBLISHING
    assert all(isinstance(p, Primitive) and not p.publishes for p in CATALOG)


# --- Refus nommés au démarrage ---------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "expires_in", "code"),
    [
        (None, None, errors.COMPANION_TOKEN_MISSING),
        (GOOD, timedelta(hours=-1), errors.COMPANION_TOKEN_EXPIRED),
        (REVOKED, None, errors.COMPANION_TOKEN_REVOKED),
        (NO_LICENSE, None, errors.COMPANION_NO_LICENSE),
    ],
)
async def test_jeton_inutilisable_la_session_ne_demarre_pas_avec_un_code_distinct(
    app: FastAPI,
    runtime: FakeRuntime,
    token: str | None,
    expires_in: timedelta | None,
    code: str,
) -> None:
    await _accept(app)
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    expires_at = datetime.now(UTC) + expires_in if expires_in is not None else None
    await _link(app, user_id, token, expires_at=expires_at)
    ana = await _browser(app, "ana@example.org")

    response = await _say(ana, "bonjour")
    assert response.status_code == 409
    assert response.json()["error"] == code
    assert runtime.sessions == []
    # Le serveur tient : la personne suivante converse normalement.
    bob = await _ready(app, "bob@example.org", ["spaces:read"])
    _events(await _say(bob, "bonjour"))


async def test_personne_jamais_reliee_jeton_absent(app: FastAPI, runtime: FakeRuntime) -> None:
    await _accept(app)
    await _person(app, "ana@example.org", ["spaces:read"])
    ana = await _browser(app, "ana@example.org")
    response = await _say(ana, "bonjour")
    assert response.json()["error"] == errors.COMPANION_TOKEN_MISSING


async def test_compagnon_absent_du_catalogue_ne_demarre_pas(
    app: FastAPI, runtime: FakeRuntime
) -> None:
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    response = await _say(ana, "bonjour", companion="inconnu")
    assert response.status_code == 404
    assert response.json()["error"] == errors.COMPANION_UNKNOWN


async def test_compagnon_non_accepte_ne_demarre_pas(app: FastAPI, runtime: FakeRuntime) -> None:
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    response = await _say(ana, "bonjour")
    assert response.status_code == 403
    assert response.json()["error"] == errors.COMPANION_NOT_ACCEPTED
    assert runtime.sessions == []


async def test_compagnon_retire_en_cours_de_session_coupe_son_acces(
    app: FastAPI, runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await _say(ana, "bonjour"))
    token = runtime.sessions[0].spec.mcp_token.reveal()
    async with app.state.pool.acquire() as conn:
        await db_withdraw(conn, GITHUB_COPILOT)

    # Le jeton MCP de la session n'ouvre plus rien, et le message suivant est refusé.
    with pytest.raises(Exception):  # noqa: B017 — le client MCP lève sur un 401
        async with mcp_client(app, token) as client:
            await client.list_tools()
    response = await _say(ana, "encore")
    assert response.json()["error"] == errors.COMPANION_NOT_ACCEPTED
    assert runtime.sessions[0].closed


async def test_sans_session_de_l_ihm_401(app: FastAPI, runtime: FakeRuntime) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        assert (await _say(http, "bonjour")).status_code == 401
        # L'identification précède la validation du corps : un anonyme n'apprend rien du
        # format attendu (ticket 924b77ee, la route n'a plus la connexion de la requête).
        malformed = await http.post(
            f"/api/companions/{GITHUB_COPILOT}/messages", json={"texte": "bonjour"}
        )
        assert malformed.status_code == 401
        events = await http.get(f"/api/companions/{GITHUB_COPILOT}/turn/events")
        assert events.status_code == 401


# --- Vérification GitHub et options du moteur -----------------------------------------


async def test_github_injoignable_fournisseur_indisponible() -> None:
    def down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refusé")

    with pytest.raises(errors.CompanionError) as refused:
        await check_copilot_access(
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(down)), SecretValue(GOOD)
        )
    assert refused.value.code == errors.COMPANION_PROVIDER_UNAVAILABLE


async def test_github_reponse_inattendue_fournisseur_indisponible() -> None:
    def broken(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(errors.CompanionError) as refused:
        await check_copilot_access(
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(broken)), SecretValue(GOOD)
        )
    assert refused.value.code == errors.COMPANION_PROVIDER_UNAVAILABLE


def test_options_de_session_copilot_seule_la_surface_mcp_avec_le_jeton_de_la_personne() -> None:
    spec = SessionSpec(
        user_id=uuid.uuid4(),
        companion_id=GITHUB_COPILOT,
        provider_token=SecretValue("gho_ana"),
        mcp_url="https://ossie.example/mcp",
        mcp_token=SecretValue("osc_ana"),
    )
    options = session_options(spec)
    assert options["github"]["token"] == "gho_ana"
    assert options["enable_config_discovery"] is False
    servers = options["mcp"]["servers"]
    assert list(servers) == ["ossie"]
    assert servers["ossie"]["url"] == "https://ossie.example/mcp"
    assert servers["ossie"]["headers"] == {"Authorization": "Bearer osc_ana"}
    assert list(options["tools"]["available_tools"]) == ["mcp:*"]
    # Ni jeton ni secret dans la représentation de la demande (journaux).
    assert "gho_ana" not in repr(spec)
    assert "osc_ana" not in repr(spec)
