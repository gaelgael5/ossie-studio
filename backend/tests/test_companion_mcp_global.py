"""MCP supplémentaires : accès global, individuel ou les deux (ticket 21ea221f).

Le moteur du compagnon est simulé (`EngineRuntime` des tests de session) : il ne connaît
que les serveurs et les outils que les vraies options de session lui donnent, demande la
permission par le vrai contrôle, puis appelle réellement l'outil sur un faux serveur MCP
en mémoire, qui retient le jeton reçu. Aucun appel réseau réel.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import mcp_oauth, mcp_session
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.confirmations import Confirmations
from ossie_studio.companions.mcp_access import OAuthGrant, parse_grant
from ossie_studio.companions.mcp_session import external_confirmer
from ossie_studio.companions.runtime import ExternalToolRequest, ToolRequest
from ossie_studio.crypto import SecretValue
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    bootstrap_admin,
    db_fetch,
    db_fetchrow,
    db_fetchval,
    login,
)
from tests.fake_mcp import GOOD_TOKEN, FakeAuthServer, FakeMcp, FakeNet, fake_net
from tests.test_companion_mcp_session import (
    CarelessSession,
    EngineRuntime,
    _catalog,
    _decide,
    _enable,
    _ext,
    _hosted,
    _open,
    _person_ready,
    _reset,
    _result,
    _turn,
    _until,
)
from tests.test_companions import _browser, _person, _set_caps

ADMIN = "/api/admin/companion-mcp"
MINE = "/api/me/companion-mcp"
URL = "https://mcp.test/mcp"
CALLBACK = "http://test/api/companion-mcp/oauth/callback"
GLOBAL_TOKEN = "jeton-global-compte-de-service-7777"
MIGRATIONS = Path(__file__).parents[1] / "src/ossie_studio/db/migrations"
MIGRATION = (MIGRATIONS / "0103_companion_mcp_access_modes.sql").read_text()


@pytest.fixture(autouse=True)
def _fresh_discovery() -> None:
    mcp_oauth.forget_discoveries()


@pytest.fixture
async def net(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeNet]:
    async with fake_net(monkeypatch) as installed:
        yield installed


@pytest.fixture
async def mcp(net: FakeNet) -> FakeMcp:
    server = await net.add_mcp("mcp.test")
    # Le compte de service de l'accès global a son propre jeton chez l'éditeur.
    server.accepted.add(GLOBAL_TOKEN)
    return server


@pytest.fixture
def auth(net: FakeNet, mcp: FakeMcp) -> FakeAuthServer:
    server = FakeAuthServer(mcp, URL)
    net.add_app("as.test", server)
    return server


@pytest.fixture
def engine(app: FastAPI) -> EngineRuntime:
    fake = EngineRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    return client


class Journal:
    """Faux journaliseur (la configuration garde chaque journaliseur à sa première
    utilisation : `capture_logs` ne verrait rien)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def _record(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    info = warning = error = debug = exception = _record

    def named(self, event: str) -> list[dict[str, Any]]:
        return [fields for name, fields in self.events if name == event]


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> Journal:
    fake = Journal()
    monkeypatch.setattr(mcp_session, "log", fake)
    return fake


# --- Outillage -----------------------------------------------------------------------------


async def _modes(admin: AsyncClient, sid: str, *, individual: bool, glob: bool) -> dict[str, Any]:
    response = await admin.put(
        f"{ADMIN}/{sid}/modes", json={"individual": individual, "global": glob}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _tools(admin: AsyncClient, sid: str, mode: str, *tools: tuple[str, bool]) -> None:
    response = await admin.put(
        f"{ADMIN}/{sid}/tools",
        json={"mode": mode, "tools": [{"name": n, "read_only": r} for n, r in tools]},
    )
    assert response.status_code == 200, response.text


async def _global_token(admin: AsyncClient, sid: str, token: str = GLOBAL_TOKEN) -> dict[str, Any]:
    response = await admin.put(f"{ADMIN}/{sid}/global/token", json={"token": token})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _global_only(admin: AsyncClient) -> dict[str, Any]:
    """Un MCP en accès global seul : jeton du compte de service, outil de lecture."""
    server = await _catalog(admin)
    await _modes(admin, server["id"], individual=False, glob=True)
    await _tools(admin, server["id"], "global", ("search", True))
    await _global_token(admin, server["id"])
    return server


async def _both(admin: AsyncClient) -> dict[str, Any]:
    """Les deux : lecture pour l'accès global, lecture et écriture pour l'individuel."""
    server = await _catalog(admin, ("search", True), ("create_page", False))
    await _modes(admin, server["id"], individual=True, glob=True)
    await _tools(admin, server["id"], "global", ("search", True))
    await _global_token(admin, server["id"])
    return server


async def _entry(http: AsyncClient, sid: str) -> dict[str, Any]:
    body = (await http.get(MINE)).json()
    entry: dict[str, Any] = next(e for e in body["catalog"] if e["id"] == sid)
    return entry


async def _admin_row(admin: AsyncClient, sid: str) -> dict[str, Any]:
    body = (await admin.get(ADMIN)).json()
    row: dict[str, Any] = next(s for s in body["servers"] if s["id"] == sid)
    return row


def _landing(response: httpx.Response) -> tuple[str, dict[str, str]]:
    assert response.status_code == 303, response.text
    parts = urlsplit(response.headers["location"])
    assert not parts.netloc
    return parts.path, dict(parse_qsl(parts.query))


def _callback_path(url: str) -> str:
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == CALLBACK
    return f"{parts.path}?{parts.query}"


async def _connect_global(admin: AsyncClient, auth: FakeAuthServer, sid: str) -> None:
    started = await admin.post(f"{ADMIN}/{sid}/global/oauth/start")
    assert started.status_code == 200, started.text
    back = await admin.get(_callback_path(auth.authorize(started.json()["url"])))
    assert _landing(back) == ("/compagnons", {"mcp_connected": sid})


async def _global_grant(app: FastAPI, sid: str) -> tuple[str, OAuthGrant]:
    row = await db_fetchrow(
        app,
        "SELECT s.slug, s.value_encrypted, s.owner_id, s.category FROM secrets s "
        "JOIN companion_mcp_servers m ON m.global_secret_slug = s.slug WHERE m.id = $1",
        uuid.UUID(sid),
    )
    assert row is not None
    assert row["owner_id"] is None and row["category"] == "mcp_oauth"
    grant = parse_grant(app.state.crypto.decrypt(row["value_encrypted"]))
    assert grant is not None
    return row["slug"], grant


# --- Décision 7 : les MCP déjà au catalogue -----------------------------------------------


async def test_la_migration_range_les_mcp_existants_en_acces_individuel_avec_leurs_outils(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    """Les lignes d'avant la migration : un MCP avec deux outils cochés, une personne qui
    l'a activé avec son jeton, une autre qui a branché un jeton sans l'activer."""
    ana_id, ana = await _person_ready(app, "ana@example.org")
    bob_id, _ = await _person_ready(app, "bob@example.org")
    admin_id = await db_fetchval(app, "SELECT id FROM users WHERE email = $1", ADMIN_EMAIL)
    async with app.state.pool.acquire() as conn:
        # Le schéma d'avant 0103, tel que 0078 l'avait laissé.
        await conn.execute(
            "ALTER TABLE companion_mcp_servers DROP COLUMN individual_access, "
            "DROP COLUMN global_access, DROP COLUMN global_secret_slug, "
            "DROP COLUMN global_check_status, DROP COLUMN global_checked_at;"
            "ALTER TABLE companion_mcp_allowed_tools "
            "DROP CONSTRAINT companion_mcp_allowed_tools_pkey, "
            "DROP COLUMN mode, ADD PRIMARY KEY (server_id, name);"
            "UPDATE companion_mcp_activations SET enabled = false WHERE enabled IS NULL;"
            "ALTER TABLE companion_mcp_activations ALTER COLUMN enabled SET DEFAULT false, "
            "ALTER COLUMN enabled SET NOT NULL"
        )
        sid = await conn.fetchval(
            "INSERT INTO companion_mcp_servers (session_name, label, url, url_key, status, "
            "proposed_by, decided_by, decided_at) VALUES ('x0a0b0c0d', 'Notion', $1, $2, "
            "'validated', $3, $3, now()) RETURNING id",
            URL,
            "https://mcp.test/mcp",
            admin_id,
        )
        await conn.execute(
            "INSERT INTO companion_mcp_allowed_tools (server_id, name, read_only) "
            "VALUES ($1, 'search', true), ($1, 'create_page', false)",
            sid,
        )
        for person, slug, enabled in ((ana_id, "mcp-ana", True), (bob_id, "mcp-bob", False)):
            await conn.execute(
                "INSERT INTO secrets (slug, label, category, value_encrypted, owner_id) "
                "VALUES ($1, 'Jeton', 'mcp_token', $2, $3)",
                slug,
                app.state.crypto.encrypt(SecretValue(GOOD_TOKEN)),
                person,
            )
            await conn.execute(
                "INSERT INTO companion_mcp_activations (user_id, server_id, enabled, secret_slug) "
                "VALUES ($1, $2, $3, $4)",
                person,
                sid,
                enabled,
                slug,
            )
        await conn.execute(MIGRATION)
    row = await db_fetchrow(
        app,
        "SELECT individual_access, global_access, global_secret_slug "
        "FROM companion_mcp_servers WHERE id = $1",
        sid,
    )
    assert row is not None
    assert (row["individual_access"], row["global_access"], row["global_secret_slug"]) == (
        True,
        False,
        None,
    )
    modes = await db_fetch(
        app, "SELECT name, mode, read_only FROM companion_mcp_allowed_tools ORDER BY name"
    )
    assert [(r["name"], r["mode"], r["read_only"]) for r in modes] == [
        ("create_page", "individual", False),
        ("search", "individual", True),
    ]
    # Même comportement qu'avant : Ana a ses deux outils avec son jeton, Bob (jeton
    # branché, jamais activé) n'a rien.
    (external,) = (await _open(app, engine, ana_id)).extra_mcp
    assert external.tools == {"search", "create_page"} and external.read_only == {"search"}
    assert external.token == SecretValue(GOOD_TOKEN)
    assert external.access == "individual"
    assert (await _open(app, engine, bob_id)).extra_mcp == ()
    assert (await _entry(ana, str(sid)))["enabled"] is True


# --- Accès global seul ---------------------------------------------------------------------


async def test_acces_global_seul_une_personne_qui_n_a_rien_fait_lit_et_n_ecrit_pas(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _global_only(admin)
    name = server["session_name"]
    user_id, ana = await _person_ready(app, "ana@example.org")
    (external,) = (await _open(app, engine, user_id)).extra_mcp
    assert external.access == "global"
    assert external.tools == {"search"} and external.read_only == {"search"}
    assert external.token == SecretValue(GLOBAL_TOKEN)
    assert set(_hosted(engine.sessions[-1].options)) == {f"{name}-search"}
    mcp.seen.clear()
    events = await _until(await _turn(app, user_id, f"ext {name} search"), "done")
    assert _result(events) == {"called": "search"}
    assert mcp.tokens_seen == {f"Bearer {GLOBAL_TOKEN}"}
    # Aucun outil d'écriture ne lui est proposé : le moteur ne le connaît pas.
    events = await _until(await _turn(app, user_id, f"ext {name} create_page"), "done")
    assert _result(events) == {"error": "unknown_tool"}
    assert mcp.calls == [("search", {})]
    entry = await _entry(ana, server["id"])
    assert entry["enabled"] is True and entry["individual"] is False
    assert entry["global"] == {
        "state": "ok",
        "tools": [{"name": "search", "read_only": True, "suspended": False}],
    }
    assert entry["uses"] == "global"
    # Jamais le jeton global, ni son secret, dans ce que la personne reçoit.
    text = json.dumps((await ana.get(MINE)).json())
    slug = await db_fetchval(
        app, "SELECT global_secret_slug FROM companion_mcp_servers WHERE id = $1",
        uuid.UUID(server["id"]),
    )  # fmt: skip
    assert GLOBAL_TOKEN not in text and slug not in text


async def test_un_moteur_fautif_n_appelle_pas_un_outil_non_permis_sur_l_acces_global(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    engine.session_class = CarelessSession
    server = await _global_only(admin)
    user_id, _ = await _person_ready(app, "ana@example.org")
    await _open(app, engine, user_id)
    events = await _until(
        await _turn(app, user_id, f"ext {server['session_name']} create_page"), "done"
    )
    assert _result(events) == {"error": "refused"}
    assert mcp.calls == []


async def test_eteindre_le_mcp_global_dans_sa_personnalisation_le_retire_pour_elle_seule(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _global_only(admin)
    ana_id, ana = await _person_ready(app, "ana@example.org")
    bob_id, _ = await _person_ready(app, "bob@example.org")
    off = await ana.put(f"{MINE}/servers/{server['id']}/activation", json={"enabled": False})
    assert off.status_code == 200, off.text
    assert (await _entry(ana, server["id"]))["enabled"] is False
    assert (await _open(app, engine, ana_id)).extra_mcp == ()
    assert [e.access for e in (await _open(app, engine, bob_id)).extra_mcp] == ["global"]
    # Rallumé : la session suivante le reprend.
    await ana.put(f"{MINE}/servers/{server['id']}/activation", json={"enabled": True})
    await _reset(ana)
    assert len((await _open(app, engine, ana_id)).extra_mcp) == 1


async def test_sur_un_mcp_global_seul_aucun_acces_individuel_ne_se_branche(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp
) -> None:
    server = await _global_only(admin)
    sid = server["id"]
    _, ana = await _person_ready(app, "ana@example.org")
    refused = [
        await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN}),
        await ana.put(f"{MINE}/servers/{sid}/access", json={"secret_slug": "nimporte"}),
        await ana.post(f"{MINE}/servers/{sid}/oauth/start", json={"return_to": "personalization"}),
    ]
    assert [(r.status_code, r.json()["error"]) for r in refused] == [
        (409, "companion_mcp_individual_not_allowed")
    ] * 3
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE owner_id IS NOT NULL") == 0


# --- Les deux ------------------------------------------------------------------------------


async def test_les_deux_l_acces_individuel_remplace_le_global_et_part_avec_son_propre_jeton(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _both(admin)
    sid, name = server["id"], server["session_name"]
    ana_id, _ = await _person_ready(app, "ana@example.org")
    bob_id, bob = await _person_ready(app, "bob@example.org")
    # Ana n'a rien branché : l'accès global, ses seuls outils.
    (ana_ext,) = (await _open(app, engine, ana_id)).extra_mcp
    assert (ana_ext.access, ana_ext.tools, ana_ext.token) == (
        "global",
        {"search"},
        SecretValue(GLOBAL_TOKEN),
    )
    # Bob branche son jeton (sans toucher à l'interrupteur) : l'individuel, écriture
    # comprise, et une seule connexion à ce MCP dans sa session.
    entered = await bob.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    assert entered.status_code == 200, entered.text
    (bob_ext,) = (await _open(app, engine, bob_id)).extra_mcp
    assert (bob_ext.access, bob_ext.tools, bob_ext.read_only, bob_ext.token) == (
        "individual",
        {"search", "create_page"},
        {"search"},
        SecretValue(GOOD_TOKEN),
    )
    assert (await _entry(bob, sid))["uses"] == "individual"
    mcp.seen.clear()
    events = await _turn(app, bob_id, f'ext {name} create_page {{"title": "Bilan"}}')
    await _until(events, "confirm")
    assert mcp.calls == []
    assert await _decide(bob, "e1", True) == 204
    await _until(events, "done")
    assert mcp.calls == [("create_page", {"title": "Bilan"})]
    assert mcp.tokens_seen == {f"Bearer {GOOD_TOKEN}"}
    # Il supprime son accès individuel : à la session suivante, l'accès global.
    assert (await bob.delete(f"{MINE}/servers/{sid}/access")).status_code == 200
    await _reset(bob)
    (again,) = (await _open(app, engine, bob_id)).extra_mcp
    assert (again.access, again.tools) == ("global", {"search"})
    assert again.token == SecretValue(GLOBAL_TOKEN)


async def test_l_admin_retire_l_individuel_ceux_qui_en_avaient_un_retombent_sur_le_global(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _both(admin)
    user_id, ana = await _person_ready(app, "ana@example.org")
    await _enable(ana, server["id"])
    assert [e.access for e in (await _open(app, engine, user_id)).extra_mcp] == ["individual"]
    await _modes(admin, server["id"], individual=False, glob=True)
    await _reset(ana)
    (external,) = (await _open(app, engine, user_id)).extra_mcp
    assert (external.access, external.token) == ("global", SecretValue(GLOBAL_TOKEN))
    # Et sans accès global non plus (individuel seul, sans jeton) : plus rien.
    await _modes(admin, server["id"], individual=True, glob=False)
    await ana.delete(f"{MINE}/servers/{server['id']}/access")
    await _reset(ana)
    assert (await _open(app, engine, user_id)).extra_mcp == ()


async def test_individuel_seul_un_jeton_global_saisi_n_est_jamais_utilise(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _catalog(admin, ("search", True))
    await _tools(admin, server["id"], "global", ("search", True))
    await _global_token(admin, server["id"])
    user_id, ana = await _person_ready(app, "ana@example.org")
    assert (await _open(app, engine, user_id)).extra_mcp == ()
    entry = await _entry(ana, server["id"])
    assert entry["enabled"] is False and entry["global"] is None and entry["individual"] is True


# --- Accès global indisponible -------------------------------------------------------------


async def test_acces_global_refuse_la_session_s_ouvre_et_l_etat_se_voit(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _global_only(admin)
    mcp.accepted.discard(GLOBAL_TOKEN)  # le compte de service a été révoqué
    user_id, ana = await _person_ready(app, "ana@example.org")
    events = await _until(await _turn(app, user_id, "bonjour"), "done")
    assert not [e for e in events if e.type == "error"]
    assert engine.sessions[-1].spec.extra_mcp == ()
    entry = await _entry(ana, server["id"])
    assert entry["global"]["state"] == "unavailable" and entry["uses"] == "global"
    assert (await _admin_row(admin, server["id"]))["global"]["state"] == "refused"


async def test_les_deux_un_acces_individuel_refuse_retombe_sur_le_global(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _both(admin)
    user_id, ana = await _person_ready(app, "ana@example.org")
    await _enable(ana, server["id"], token="jeton-perime")
    (external,) = (await _open(app, engine, user_id)).extra_mcp
    assert (external.access, external.token) == ("global", SecretValue(GLOBAL_TOKEN))
    assert (await _entry(ana, server["id"]))["access"]["state"] == "refused"


async def test_les_deux_un_acces_individuel_peut_etre_valide_le_global_ne_le_remplace_pas(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    """Injoignable n'est pas invalide : la connexion OAuth de la personne est échue et
    l'éditeur est en panne passagère pour la renouveler. Son accès peut être tout à fait
    valide : l'accès global ne prend pas sa place (interdit du ticket)."""
    server = await _both(admin)
    sid = server["id"]
    user_id, ana = await _person_ready(app, "ana@example.org")
    started = await ana.post(
        f"{MINE}/servers/{sid}/oauth/start", json={"return_to": "personalization"}
    )
    assert started.status_code == 200, started.text
    back = await ana.get(_callback_path(auth.authorize(started.json()["url"])))
    assert _landing(back) == ("/companion-personalization", {"mcp_connected": sid})
    row = await db_fetchrow(
        app,
        "SELECT slug, value_encrypted FROM secrets WHERE category = 'mcp_oauth' AND owner_id = $1",
        user_id,
    )
    assert row is not None
    grant = parse_grant(app.state.crypto.decrypt(row["value_encrypted"]))
    assert grant is not None
    aged = app.state.crypto.encrypt(
        OAuthGrant(**{**grant.__dict__, "expires_at": time.time() - 10}).dump()
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE secrets SET value_encrypted = $2 WHERE slug = $1", row["slug"], aged
        )
    auth.token_status = 503
    mcp.seen.clear()
    assert (await _open(app, engine, user_id)).extra_mcp == ()
    assert f"Bearer {GLOBAL_TOKEN}" not in mcp.tokens_seen
    # L'éditeur revient : la session suivante prend bien son accès individuel.
    auth.token_status = None
    await _reset(ana)
    (external,) = (await _open(app, engine, user_id)).extra_mcp
    assert external.access == "individual"


# --- Journal -------------------------------------------------------------------------------


async def test_le_journal_note_la_personne_qui_utilise_l_acces_global_sans_aucun_jeton(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, journal: Journal
) -> None:
    server = await _global_only(admin)
    name = server["session_name"]
    user_id, _ = await _person_ready(app, "ana@example.org")
    await _open(app, engine, user_id)
    assert journal.named("companion_mcp_global_used") == [{"user_id": str(user_id), "server": name}]
    await _until(await _turn(app, user_id, f"ext {name} search"), "done")
    assert journal.named("companion_mcp_global_call") == [
        {"user_id": str(user_id), "server": name, "tool": "search", "allowed": True}
    ]
    assert GLOBAL_TOKEN not in repr(journal.events)


async def test_le_decideur_journalise_seulement_les_appels_faits_avec_l_acces_global(
    journal: Journal,
) -> None:
    user_id = uuid.uuid4()

    async def base(_request: ToolRequest) -> bool:
        return False

    confirmations = Confirmations(user_id, GITHUB_COPILOT, lambda: _none())
    servers = [_ext("x00000001", access="global"), _ext("x00000002")]
    decide = external_confirmer(base, confirmations, servers, user_id=user_id)
    assert await decide(ExternalToolRequest("search", {}, "c1", server="x00000001")) is True
    assert await decide(ExternalToolRequest("search", {}, "c2", server="x00000002")) is True
    assert await decide(ExternalToolRequest("delete_page", {}, "c3", server="x00000001")) is False
    assert journal.named("companion_mcp_global_call") == [
        {"user_id": str(user_id), "server": "x00000001", "tool": "search", "allowed": True},
        {"user_id": str(user_id), "server": "x00000001", "tool": "delete_page", "allowed": False},
    ]


async def _none() -> set[str]:
    return set()


# --- Réservé à l'administrateur ------------------------------------------------------------


async def test_une_personne_non_administratrice_ne_voit_ni_ne_modifie_l_acces_global(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp
) -> None:
    server = await _global_only(admin)
    sid = server["id"]
    await _person(app, "eve@example.org", ["spaces:read", "secrets:read"])
    eve = await _browser(app, "eve@example.org")
    attempts = [
        await eve.get(ADMIN),
        await eve.put(f"{ADMIN}/{sid}/modes", json={"individual": True, "global": False}),
        await eve.put(f"{ADMIN}/{sid}/global/token", json={"token": "le-mien"}),
        await eve.delete(f"{ADMIN}/{sid}/global"),
        await eve.post(f"{ADMIN}/{sid}/global/oauth/start"),
        await eve.post(f"{ADMIN}/{sid}/global/check"),
        await eve.put(f"{ADMIN}/{sid}/tools", json={"mode": "global", "tools": []}),
        await eve.post(f"{ADMIN}/{sid}/tools/read?mode=global"),
    ]
    assert [r.status_code for r in attempts] == [403] * len(attempts)
    row = await _admin_row(admin, sid)
    assert row["global_access"] is True and row["global_tools"] == [
        {"name": "search", "read_only": True, "suspended": False}
    ]
    # Même avec `secrets:read`, le jeton global n'est rendu nulle part ; et aucune route
    # d'administration ne le rend non plus.
    for http in (eve, admin):
        for path in (MINE, ADMIN, "/api/secrets", "/api/me/secrets"):
            assert GLOBAL_TOKEN not in (await http.get(path)).text


async def test_le_jeton_global_ne_se_choisit_jamais_comme_acces_individuel(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    server = await _both(admin)
    sid = server["id"]
    slug = await db_fetchval(
        app, "SELECT global_secret_slug FROM companion_mcp_servers WHERE id = $1", uuid.UUID(sid)
    )
    assert await db_fetchval(app, "SELECT category FROM secrets WHERE slug = $1", slug) == (
        "mcp_global_token"
    )
    # Pas même par l'administrateur de l'instance : sa catégorie ne se choisit pas ici.
    user_id, ana = await _person_ready(app, "ana@example.org")
    for http in (admin, ana):
        chosen = await http.put(f"{MINE}/servers/{sid}/access", json={"secret_slug": slug})
        assert (chosen.status_code, chosen.json()["error"]) == (
            400,
            "companion_mcp_secret_unavailable",
        )
        assert slug not in json.dumps((await http.get(MINE)).json()["secrets"])
    # Une ligne forcée en base ne le fait pas partir avec les outils de l'individuel.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_mcp_activations (user_id, server_id, enabled, secret_slug) "
            "VALUES ($1, $2, true, $3)",
            user_id,
            uuid.UUID(sid),
            slug,
        )
    (external,) = (await _open(app, engine, user_id)).extra_mcp
    assert (external.access, external.tools) == ("global", {"search"})


async def test_au_moins_un_mode_d_acces(app: FastAPI, admin: AsyncClient, mcp: FakeMcp) -> None:
    server = await _catalog(admin)
    response = await admin.put(
        f"{ADMIN}/{server['id']}/modes", json={"individual": False, "global": False}
    )
    assert (response.status_code, response.json()["error"]) == (
        400,
        "companion_mcp_access_mode_required",
    )
    row = await _admin_row(admin, server["id"])
    assert (row["individual_access"], row["global_access"]) == (True, False)


async def test_une_entree_d_audit_par_changement_de_mode_d_acces_global_ou_d_outils(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp
) -> None:
    server = await _catalog(admin)
    sid = server["id"]

    async def details() -> list[dict[str, Any]]:
        rows = await db_fetch(
            app,
            "SELECT detail FROM audit_log WHERE object_type = 'companion_mcp' "
            "AND object_id = $1 AND action = 'updated' ORDER BY id",
            sid,
        )
        return [dict(r["detail"]) for r in rows]

    await _modes(admin, sid, individual=True, glob=True)
    await _modes(admin, sid, individual=True, glob=True)  # rien ne change : rien de noté
    await _tools(admin, sid, "global", ("search", True))
    await _global_token(admin, sid)
    await _global_token(admin, sid, "autre-jeton-global")
    assert (await admin.delete(f"{ADMIN}/{sid}/global")).status_code == 200
    assert await details() == [
        {"change": "access_modes", "individual": True, "global": True},
        {"change": "tools", "mode": "global", "tools": ["search"], "read_only": ["search"]},
        {"change": "global_access", "kind": "token", "action": "set"},
        {"change": "global_access", "kind": "token", "action": "replaced"},
        {"change": "global_access", "kind": "token", "action": "removed"},
    ]
    text = json.dumps(await details())
    assert GLOBAL_TOKEN not in text and "autre-jeton-global" not in text
    # Le jeton retiré ne reste pas en base.
    assert await _secrets(app, "mcp_global_token") == 0


async def _secrets(app: FastAPI, category: str) -> int:
    count = await db_fetchval(app, "SELECT count(*) FROM secrets WHERE category = $1", category)
    assert isinstance(count, int)
    return count


async def test_retirer_le_mcp_supprime_le_secret_de_l_acces_global(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp
) -> None:
    server = await _global_only(admin)
    assert await _secrets(app, "mcp_global_token") == 1
    assert (await admin.delete(f"{ADMIN}/{server['id']}")).status_code == 200
    assert await _secrets(app, "mcp_global_token") == 0


async def test_l_outil_lu_avec_l_acces_global_pour_composer_ses_outils_permis(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp
) -> None:
    server = await _global_only(admin)
    mcp.seen.clear()
    read = await admin.post(f"{ADMIN}/{server['id']}/tools/read?mode=global")
    assert read.status_code == 200, read.text
    listed = {t["name"]: t for t in read.json()["tools"]}
    assert listed["search"]["allowed"] is True and listed["search"]["read_only"] is True
    assert listed["create_page"]["allowed"] is False
    # Ce que le serveur dit de ses outils : seul un « lecture seule » déclaré est repéré ;
    # un outil qui ne dit rien (delete_page) est traité comme une écriture.
    assert [listed[n]["read_only_hint"] for n in ("search", "create_page", "delete_page")] == [
        True,
        False,
        False,
    ]
    assert mcp.tokens_seen == {f"Bearer {GLOBAL_TOKEN}"}


# --- Accès global par OAuth ----------------------------------------------------------------


async def test_acces_global_par_oauth_avec_un_compte_choisi_par_l_administrateur(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    server = await _catalog(admin)
    sid = server["id"]
    await _modes(admin, sid, individual=False, glob=True)
    await _tools(admin, sid, "global", ("search", True))
    await _connect_global(admin, auth, sid)
    slug, grant = await _global_grant(app, sid)
    row = await _admin_row(admin, sid)
    assert row["global"]["kind"] == "oauth" and row["global"]["state"] == "ok"
    assert grant.access_token not in json.dumps(row)
    # Aucune connexion OAuth personnelle de l'administrateur n'a été créée.
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE owner_id IS NOT NULL") == 0
    user_id, _ = await _person_ready(app, "ana@example.org")
    (external,) = (await _open(app, engine, user_id)).extra_mcp
    assert (external.access, external.token) == ("global", SecretValue(grant.access_token))
    assert external.renew is not None
    audit = await db_fetch(
        app,
        "SELECT detail FROM audit_log WHERE object_type = 'companion_mcp' AND object_id = $1 "
        "AND detail->>'change' = 'global_access'",
        sid,
    )
    assert [dict(r["detail"]) for r in audit] == [
        {"change": "global_access", "kind": "oauth", "action": "set"}
    ]
    assert slug


async def test_acces_global_oauth_echu_renouvele_une_fois_pour_tout_le_monde(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    server = await _catalog(admin)
    sid = server["id"]
    await _modes(admin, sid, individual=False, glob=True)
    await _tools(admin, sid, "global", ("search", True))
    await _connect_global(admin, auth, sid)
    slug, grant = await _global_grant(app, sid)
    aged = app.state.crypto.encrypt(
        OAuthGrant(**{**grant.__dict__, "expires_at": time.time() - 10}).dump()
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET value_encrypted = $2 WHERE slug = $1", slug, aged)
    ana_id, _ = await _person_ready(app, "ana@example.org")
    bob_id, _ = await _person_ready(app, "bob@example.org")
    (ana_ext,) = (await _open(app, engine, ana_id)).extra_mcp
    (bob_ext,) = (await _open(app, engine, bob_id)).extra_mcp
    _, renewed = await _global_grant(app, sid)
    assert ana_ext.token == bob_ext.token == SecretValue(renewed.access_token)
    assert renewed.access_token != grant.access_token
    assert len([r for r in auth.token_requests if r.get("grant_type") == "refresh_token"]) == 1


async def test_acces_global_oauth_revoque_message_et_etat_sans_casser_la_session(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    server = await _catalog(admin)
    sid = server["id"]
    await _modes(admin, sid, individual=False, glob=True)
    await _tools(admin, sid, "global", ("search", True))
    await _connect_global(admin, auth, sid)
    auth.revoke_access_tokens()
    auth.refuse_refresh = True
    user_id, ana = await _person_ready(app, "ana@example.org")
    events = await _until(await _turn(app, user_id, "bonjour"), "done")
    assert not [e for e in events if e.type == "error"]
    assert engine.sessions[-1].spec.extra_mcp == ()
    assert (await _entry(ana, sid))["global"]["state"] == "unavailable"
    assert (await _admin_row(admin, sid))["global"]["state"] == "expired"


async def test_le_retour_oauth_global_exige_encore_le_droit_d_administrer(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    server = await _catalog(admin)
    sid = server["id"]
    await _modes(admin, sid, individual=False, glob=True)
    # Une personne qui administre les compagnons ouvre le parcours, puis perd ce droit
    # avant d'en revenir.
    operator = await _person(app, "op@example.org", ["companions:read", "companions:write"])
    op = await _browser(app, "op@example.org")
    started = await op.post(f"{ADMIN}/{sid}/global/oauth/start")
    assert started.status_code == 200, started.text
    back_url = auth.authorize(started.json()["url"])
    await _set_caps(app, operator, ["spaces:read"])
    landing = _landing(await op.get(_callback_path(back_url)))
    assert landing == ("/compagnons", {"mcp_error": "companion_mcp_oauth_state"})
    assert (await _admin_row(admin, sid))["global"]["kind"] == ""
    assert await _secrets(app, "mcp_oauth") == 0
    # Le code reçu n'a même pas été échangé.
    assert auth.token_requests == []
