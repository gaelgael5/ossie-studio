"""Accès OAuth d'une personne à un MCP supplémentaire (ticket e1c4c9ae) : découverte,
départ, retour, échange, renouvellement, refus, jeton échu.

Tout se joue contre un **faux** serveur d'autorisation en mémoire (`FakeAuthServer`),
qui vérifie lui-même ce qu'un vrai vérifierait (application, adresse de retour, PKCE,
ressource) et joue le navigateur de la personne (`authorize`). Aucun vrai serveur OAuth
ni aucun vrai serveur MCP n'est appelé ; le moteur du compagnon est simulé comme dans
`test_companion_mcp_session.py`.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from mcp.client.auth.utils import issuers_match
from starlette.responses import Response

from ossie_studio.companions import mcp_oauth
from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT
from ossie_studio.companions.claude_mcp import ACCESS_REFUSED, McpRelay
from ossie_studio.companions.copilot import MCP_SERVER, session_options
from ossie_studio.companions.mcp_access import READY, Access, OAuthGrant, parse_grant
from ossie_studio.companions.mcp_catalog import db_get_server
from ossie_studio.companions.mcp_oauth import OAuthClient, OAuthError
from ossie_studio.companions.runtime import SessionSpec
from ossie_studio.companions.service import db_accept
from ossie_studio.crypto import SecretValue
from ossie_studio.secretstore.usages import db_list_secret_usages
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
from tests.test_companion_choice import FakeClaude, _choose, _connection
from tests.test_companion_mcp_session import (
    MCP_URL,
    EngineRuntime,
    _catalog,
    _open,
    _person_ready,
    _reset,
    _result,
    _state,
    _turn,
    _until,
)
from tests.test_companions import _person

ADMIN = "/api/admin/companion-mcp"
MINE = "/api/me/companion-mcp"
URL = "https://mcp.test/mcp"
CALLBACK = "http://test/api/companion-mcp/oauth/callback"
PAGE = "/companion-personalization"
STATE_ERROR = "companion_mcp_oauth_state"


@pytest.fixture(autouse=True)
def _fresh_discovery() -> None:
    mcp_oauth.forget_discoveries()


@pytest.fixture
async def net(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeNet]:
    async with fake_net(monkeypatch) as installed:
        yield installed


@pytest.fixture
async def mcp(net: FakeNet) -> FakeMcp:
    return await net.add_mcp("mcp.test")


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


# --- Outillage -----------------------------------------------------------------------------


async def _setup(
    app: FastAPI, admin: AsyncClient, email: str = "ana@example.org"
) -> tuple[str, uuid.UUID, AsyncClient]:
    """Un MCP validé avec deux outils cochés, et une personne prête à ouvrir une session."""
    server = await _catalog(admin, ("search", True), ("create_page", False))
    user_id, http = await _person_ready(app, email)
    return server["id"], user_id, http


async def _start(
    http: AsyncClient, server_id: str, return_to: str = "personalization"
) -> httpx.Response:
    return await http.post(f"{MINE}/servers/{server_id}/oauth/start", json={"return_to": return_to})


async def _begin(http: AsyncClient, server_id: str, return_to: str = "personalization") -> str:
    started = await _start(http, server_id, return_to)
    assert started.status_code == 200, started.text
    url: str = started.json()["url"]
    return url


def _path(url: str) -> str:
    """Le chemin (et sa requête) que le navigateur demande à Ossie-studio au retour."""
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == CALLBACK
    return f"{parts.path}?{parts.query}"


def _landing(response: httpx.Response) -> tuple[str, dict[str, str]]:
    """Où le retour renvoie le navigateur : (page, paramètres)."""
    assert response.status_code == 303, response.text
    parts = urlsplit(response.headers["location"])
    assert not parts.netloc, "le retour ne mène qu'à une page d'Ossie-studio"
    return parts.path, dict(parse_qsl(parts.query))


async def _connect(http: AsyncClient, auth: FakeAuthServer, server_id: str) -> None:
    """« Se connecter » jusqu'au bout : départ, identification chez l'éditeur, retour."""
    back = await http.get(_path(auth.authorize(await _begin(http, server_id))))
    assert _landing(back) == (PAGE, {"mcp_connected": server_id})


async def _enable(http: AsyncClient, server_id: str) -> None:
    enabled = await http.put(f"{MINE}/servers/{server_id}/activation", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text


async def _stored(app: FastAPI) -> tuple[str, OAuthGrant]:
    """La connexion OAuth rangée (il n'y en a qu'une dans ces tests) : slug et contenu."""
    row = await db_fetchrow(
        app, "SELECT slug, value_encrypted FROM secrets WHERE category = 'mcp_oauth'"
    )
    assert row is not None
    grant = parse_grant(app.state.crypto.decrypt(bytes(row["value_encrypted"])))
    assert grant is not None
    return row["slug"], grant


async def _rewrite(app: FastAPI, **changes: Any) -> None:
    slug, grant = await _stored(app)
    value = app.state.crypto.encrypt(dataclasses.replace(grant, **changes).dump())
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET value_encrypted = $2 WHERE slug = $1", slug, value)


async def _age(app: FastAPI) -> None:
    """Le jeton d'accès rangé est échu (l'éditeur, lui, n'en sait rien)."""
    await _rewrite(app, expires_at=time.time() - 10)


async def _connections(app: FastAPI) -> int:
    count = await db_fetchval(app, "SELECT count(*) FROM secrets WHERE category = 'mcp_oauth'")
    assert isinstance(count, int)
    return count


async def _flows(app: FastAPI) -> int:
    count = await db_fetchval(app, "SELECT count(*) FROM companion_mcp_oauth_flows")
    assert isinstance(count, int)
    return count


def _refreshes(auth: FakeAuthServer) -> list[dict[str, str]]:
    return [r for r in auth.token_requests if r.get("grant_type") == "refresh_token"]


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]


# --- Découverte ----------------------------------------------------------------------------


async def test_decouverte_par_le_refus_du_mcp_puis_les_metadonnees(
    net: FakeNet, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    found = await mcp_oauth.discover(URL)
    assert issuers_match(found.issuer, "https://as.test")
    assert found.authorization_endpoint == "https://as.test/authorize"
    assert found.token_endpoint == "https://as.test/token"
    assert found.registration_endpoint == "https://as.test/register"
    # La ressource à nommer dans les demandes : ce MCP, tel qu'il se déclare.
    assert found.resource == URL
    assert found.scope == "pages.read"
    assert found.iss_supported is True
    # Le refus du MCP a donné l'adresse de sa description, qui a nommé l'éditeur.
    assert f"GET https://mcp.test{auth.protected_path}" in net.requests
    assert "GET https://as.test/.well-known/oauth-authorization-server" in net.requests
    # La découverte part sans aucun accès.
    assert mcp.tokens_seen == {None}


async def test_decouverte_sans_indication_par_les_adresses_convenues(
    net: FakeNet, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    mcp.www_authenticate = 'Bearer realm="fake"'
    found = await mcp_oauth.discover(URL)
    assert found.token_endpoint == "https://as.test/token"
    assert f"GET https://mcp.test{auth.protected_path}" in net.requests


async def test_la_decouverte_ne_va_ni_en_http_ni_a_une_adresse_privee_ni_en_redirection(
    net: FakeNet, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    # L'indication du MCP mène ailleurs qu'en HTTPS : jamais demandée, on s'en passe.
    mcp.www_authenticate = 'Bearer resource_metadata="http://mcp.test/interne"'
    assert (await mcp_oauth.discover(URL)).token_endpoint == "https://as.test/token"
    assert not any(r.startswith("GET http://") for r in net.requests)
    # Elle mène aux métadonnées du nuage : refusée par la garde, on s'en passe aussi.
    mcp.www_authenticate = 'Bearer resource_metadata="https://169.254.169.254/latest/meta-data"'
    assert (await mcp_oauth.discover(URL)).token_endpoint == "https://as.test/token"

    # L'éditeur répond par une redirection vers une adresse interne : jamais suivie.
    async def redirecting(scope: Any, receive: Any, send: Any) -> None:
        response = Response(status_code=307, headers={"Location": "https://127.0.0.1/metadata"})
        await response(scope, receive, send)

    # Tant qu'une adresse interne a été désignée, c'est ce refus-là qui est rendu.
    net.add_app("as.test", redirecting)
    with pytest.raises(OAuthError) as caught:
        await mcp_oauth.discover(URL)
    assert caught.value.code == "companion_mcp_url_private"
    mcp.www_authenticate = 'Bearer realm="fake"'
    net.requests.clear()
    with pytest.raises(OAuthError) as caught:
        await mcp_oauth.discover(URL)
    assert caught.value.code == "companion_mcp_oauth_unsupported"
    assert not any("127.0.0.1" in r for r in net.requests)


def _wrong_issuer(auth: FakeAuthServer, _mcp: FakeMcp) -> None:
    auth.metadata_changes = {"issuer": "https://autre.test"}


def _wrong_resource(auth: FakeAuthServer, mcp: FakeMcp) -> None:
    mcp.documents[auth.protected_path]["resource"] = "https://autre.test/mcp"


def _no_pkce(auth: FakeAuthServer, _mcp: FakeMcp) -> None:
    auth.pkce = False


def _http_token_endpoint(auth: FakeAuthServer, _mcp: FakeMcp) -> None:
    auth.metadata_changes = {"token_endpoint": "http://as.test/token"}


def _no_code_flow(auth: FakeAuthServer, _mcp: FakeMcp) -> None:
    auth.metadata_changes = {"response_types_supported": ["token"]}


def _absent_editor(auth: FakeAuthServer, mcp: FakeMcp) -> None:
    mcp.documents[auth.protected_path]["authorization_servers"] = ["https://absent.test"]


def _loopback_editor(auth: FakeAuthServer, mcp: FakeMcp) -> None:
    mcp.documents[auth.protected_path]["authorization_servers"] = ["https://127.0.0.1"]


def _cloud_metadata_editor(auth: FakeAuthServer, mcp: FakeMcp) -> None:
    mcp.documents[auth.protected_path]["authorization_servers"] = ["https://169.254.169.254"]


@pytest.mark.parametrize(
    ("spoil", "code"),
    [
        (_wrong_issuer, "companion_mcp_oauth_metadata_invalid"),
        (_wrong_resource, "companion_mcp_oauth_metadata_invalid"),
        (_no_pkce, "companion_mcp_oauth_unsupported"),
        (_http_token_endpoint, "companion_mcp_oauth_unsupported"),
        (_no_code_flow, "companion_mcp_oauth_unsupported"),
        (_absent_editor, "companion_mcp_unreachable"),
        (_loopback_editor, "companion_mcp_url_private"),
        (_cloud_metadata_editor, "companion_mcp_url_private"),
    ],
)
async def test_decouverte_incoherente_insuffisante_ou_interne_refusee_au_depart(
    app: FastAPI,
    admin: AsyncClient,
    mcp: FakeMcp,
    auth: FakeAuthServer,
    spoil: Any,
    code: str,
) -> None:
    sid, _, ana = await _setup(app, admin)
    spoil(auth, mcp)
    refused = await _start(ana, sid)
    assert _error(refused) == (400, code)
    # Rien n'a été entamé : ni enregistrement chez l'éditeur, ni parcours ouvert.
    assert auth.registrations == []
    assert await _flows(app) == 0


async def test_un_mcp_qui_ne_propose_pas_oauth_est_refuse_avec_un_message(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp
) -> None:
    sid, _, ana = await _setup(app, admin)
    assert _error(await _start(ana, sid)) == (400, "companion_mcp_oauth_unsupported")
    assert await _flows(app) == 0


# --- Départ --------------------------------------------------------------------------------


async def test_depart_l_adresse_de_l_editeur_porte_etat_pkce_et_ressource(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    started = await _start(ana, sid)
    assert started.status_code == 200, started.text
    assert set(started.json()) == {"url"}
    url = httpx2.URL(started.json()["url"])
    query = dict(url.params)
    assert str(url.copy_with(query=None)) == "https://as.test/authorize"
    assert query["response_type"] == "code"
    # L'adresse de retour est fixe : celle d'Ossie-studio, la même pour tous les MCP.
    assert query["redirect_uri"] == CALLBACK
    assert (query["code_challenge_method"], len(query["code_challenge"])) == ("S256", 43)
    assert query["resource"] == URL
    assert query["scope"] == "pages.read"
    assert len(query["state"]) >= 43
    # Enregistrement automatique : un client public, à cette seule adresse de retour.
    (registered,) = auth.registrations
    assert registered["redirect_uris"] == [CALLBACK]
    assert registered["token_endpoint_auth_method"] == "none"
    assert query["client_id"] in auth.clients
    # L'état n'est gardé que haché, lié à la personne ; le reste du parcours est chiffré.
    row = await db_fetchrow(
        app,
        "SELECT state_hash, user_id, server_id, flow, expires_at FROM companion_mcp_oauth_flows",
    )
    assert row is not None
    assert row["state_hash"] == hashlib.sha256(query["state"].encode()).hexdigest()
    assert (row["user_id"], str(row["server_id"])) == (user_id, sid)
    stored = bytes(row["flow"])
    flow = json.loads(app.state.crypto.decrypt(stored).reveal())
    digest = hashlib.sha256(flow["verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == query["code_challenge"]
    assert flow["verifier"].encode() not in stored
    assert query["state"].encode() not in stored
    assert "state" not in flow
    remaining = row["expires_at"] - datetime.now(UTC)
    assert timedelta(minutes=9) < remaining <= timedelta(minutes=10)
    # Un nouveau départ remplace le précédent, sans refaire l'enregistrement.
    again = httpx2.URL(await _begin(ana, sid))
    assert again.params["state"] != query["state"]
    assert again.params["client_id"] == query["client_id"]
    assert await _flows(app) == 1
    assert len(auth.registrations) == 1
    # L'ancien état ne vaut plus rien.
    stale = await ana.get(_path(auth.authorize(str(url))))
    assert _landing(stale) == (PAGE, {"mcp_error": STATE_ERROR})
    assert auth.token_requests == []


async def test_non_valide_jamais_connecte_y_compris_son_auteur_et_l_administrateur(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    _, ana = await _person_ready(app, "ana@example.org")
    proposed = await ana.post(f"{MINE}/proposals", json={"label": "Notion", "url": URL})
    assert proposed.status_code == 201, proposed.text
    pending = proposed.json()["proposals"][0]["id"]
    for http in (ana, admin):
        assert _error(await _start(http, pending)) == (404, "companion_mcp_not_found")
    assert _error(await _start(ana, str(uuid.uuid4()))) == (404, "companion_mcp_not_found")
    # Aucun appel à l'éditeur, aucun parcours ouvert.
    assert auth.seen == []
    assert await _flows(app) == 0
    # Une page de retour inconnue, ou un champ en trop (un identifiant d'utilisateur,
    # par exemple), est refusé.
    for body in ({"return_to": "https://ailleurs.test"}, {"user_id": str(uuid.uuid4())}):
        refused = await ana.post(f"{MINE}/servers/{pending}/oauth/start", json=body)
        assert refused.status_code in (400, 422), refused.text


async def test_sans_session_ni_depart_ni_retour(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    back = _path(auth.authorize(await _begin(ana, sid)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as nobody:
        assert (await _start(nobody, sid)).status_code == 401
        assert (await nobody.get(back)).status_code == 401
    assert auth.token_requests == []
    assert await _connections(app) == 0


async def test_enregistrement_automatique_fait_une_fois_pour_tout_le_monde(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    _, bob = await _person_ready(app, "bob@example.org")
    first = httpx2.URL(await _begin(ana, sid)).params["client_id"]
    second = httpx2.URL(await _begin(bob, sid)).params["client_id"]
    assert first == second
    assert len(auth.registrations) == 1
    server = next(s for s in (await admin.get(ADMIN)).json()["servers"] if s["id"] == sid)
    assert (server["oauth_registered"], server["oauth_client_id"]) == (True, "")
    # L'enregistrement est rangé chiffré, jamais rendu.
    blob = await db_fetchval(app, "SELECT oauth_registration FROM companion_mcp_servers")
    assert isinstance(blob, bytes) and first.encode() not in blob


async def test_ni_enregistrement_automatique_ni_application_reglee(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    auth.registration = False
    assert _error(await _start(ana, sid)) == (400, "companion_mcp_oauth_client_required")
    assert await _flows(app) == 0


async def test_enregistrement_automatique_refuse_par_l_editeur(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    # L'éditeur annonce l'enregistrement automatique, puis ne le fait pas.
    auth.metadata_changes = {"registration_endpoint": "https://as.test/ferme"}
    assert _error(await _start(ana, sid)) == (400, "companion_mcp_oauth_registration_failed")
    assert await _flows(app) == 0


# --- L'application réglée par l'administrateur ---------------------------------------------


async def _application(
    admin: AsyncClient, sid: str, client_id: str | None, secret_slug: str | None
) -> httpx.Response:
    body: dict[str, Any] = {"label": "Notion", "open_access": False}
    if client_id is not None:
        body["oauth_client_id"] = client_id
    if secret_slug is not None:
        body["oauth_secret_slug"] = secret_slug
    return await admin.put(f"{ADMIN}/{sid}", json=body)


async def _admin_secret(admin: AsyncClient, slug: str, category: str, value: str) -> None:
    created = await admin.post(
        "/api/secrets", json={"slug": slug, "label": slug, "category": category, "value": value}
    )
    assert created.status_code == 201, created.text


async def test_l_application_de_l_administrateur_et_son_secret(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    secret = "secret-de-l-application-777"
    await _admin_secret(admin, "notion-oauth", "mcp_oauth_client", secret)
    saved = await _application(admin, sid, "app-notion", "notion-oauth")
    assert saved.status_code == 200, saved.text
    assert (saved.json()["oauth_client_id"], saved.json()["oauth_secret_slug"]) == (
        "app-notion",
        "notion-oauth",
    )
    listed = await admin.get(ADMIN)
    # L'adresse de retour à déclarer chez l'éditeur, et les secrets proposés au choix.
    assert listed.json()["callback_url"] == CALLBACK
    assert listed.json()["oauth_secrets"] == [{"slug": "notion-oauth", "label": "notion-oauth"}]
    assert secret not in listed.text and secret not in saved.text
    # L'éditeur ne connaît que cette application : aucun enregistrement automatique.
    auth.registration = False
    auth.add_client("app-notion", secret, CALLBACK)
    url = await _begin(ana, sid)
    assert httpx2.URL(url).params["client_id"] == "app-notion"
    back = await ana.get(_path(auth.authorize(url)))
    assert _landing(back) == (PAGE, {"mcp_connected": sid})
    assert auth.registrations == []
    # Le secret de l'application part dans l'en-tête (client_secret_basic), vers le point
    # d'échange de l'éditeur — et nulle part ailleurs.
    (exchange,) = auth.token_requests
    assert base64.b64decode(exchange["authorization"].removeprefix("Basic ")).decode() == (
        f"app-notion:{secret}"
    )
    assert "client_secret" not in exchange
    assert secret not in " ".join(str(seen) for seen in mcp.seen)
    assert secret not in back.headers["location"]
    # Le secret est « utilisé » : il ne se supprime pas tant que la fiche le désigne.
    async with app.state.pool.acquire() as conn:
        assert await db_list_secret_usages(conn, "notion-oauth") == [
            {"kind": "companion_mcp", "label": "Notion"}
        ]
    assert _error(await admin.delete("/api/secrets/notion-oauth")) == (409, "secret_in_use")
    # Un éditeur qui n'accepte le secret que dans le formulaire.
    auth.methods = ["client_secret_post"]
    auth.add_client("app-notion", secret, CALLBACK, "client_secret_post")
    back = await ana.get(_path(auth.authorize(await _begin(ana, sid))))
    assert _landing(back) == (PAGE, {"mcp_connected": sid})
    assert auth.token_requests[-1]["client_secret"] == secret
    assert auth.token_requests[-1]["authorization"] == ""
    # Une reconnexion remplace la valeur du même secret de la personne.
    assert await _connections(app) == 1
    # Retirer l'application : identifiant et secret vides.
    cleared = await _application(admin, sid, "", "")
    assert (cleared.json()["oauth_client_id"], cleared.json()["oauth_secret_slug"]) == ("", None)
    assert (await admin.delete("/api/secrets/notion-oauth")).status_code == 204


async def test_reglages_de_l_application_refuses(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    await _admin_secret(admin, "notion-oauth", "mcp_oauth_client", "secret-app")
    await _admin_secret(admin, "autre-genre", "mcp_token", "un-jeton")
    entered = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    personal = next(e for e in entered.json()["catalog"] if e["id"] == sid)["access"]["secret"]
    invalid = "companion_mcp_oauth_client_invalid"
    unavailable = "companion_mcp_secret_unavailable"
    for client_id, slug, code in (
        ("avec espace", None, invalid),
        ("é" * 3, None, invalid),
        ("x" * 301, None, invalid),
        # Un secret sans identifiant d'application.
        ("", "notion-oauth", invalid),
        # Un secret d'un autre genre, le secret d'une personne, un slug inconnu.
        ("app", "autre-genre", unavailable),
        ("app", personal["slug"], unavailable),
        ("app", "inconnu", unavailable),
    ):
        assert _error(await _application(admin, sid, client_id, slug)) == (400, code)
    server = next(s for s in (await admin.get(ADMIN)).json()["servers"] if s["id"] == sid)
    assert (server["oauth_client_id"], server["oauth_secret_slug"]) == ("", None)
    # Sans le droit d'écrire, rien ne se règle ; la lecture seule voit la fiche.
    reader_id = await _person(app, "lea@example.org", ["companions:read"])
    assert reader_id
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as lea:
        await login(lea, "lea@example.org", "motdepasse-solide")
        assert (await lea.get(ADMIN)).status_code == 200
        body = {"label": "Notion", "open_access": False, "oauth_client_id": "app"}
        assert (await lea.put(f"{ADMIN}/{sid}", json=body)).status_code == 403
    # Une personne sans droit ne règle rien non plus.
    assert (await ana.put(f"{ADMIN}/{sid}", json=body)).status_code == 403


async def test_changer_l_application_oublie_l_enregistrement_et_les_renouvellements(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    assert (await _application(admin, sid, "app-notion", None)).json()["oauth_registered"] is False
    await _age(app)
    # Le jeton de renouvellement était celui de l'ancienne application : il ne part pas.
    spec = await _open(app, engine, user_id)
    assert spec.extra_mcp == ()
    assert _refreshes(auth) == []
    assert await _state(ana, sid) == "expired"


# --- Retour et échange ---------------------------------------------------------------------


async def test_parcours_complet_les_jetons_deviennent_un_secret_de_la_personne(
    app: FastAPI,
    admin: AsyncClient,
    mcp: FakeMcp,
    auth: FakeAuthServer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    started = await _start(ana, sid)
    state = httpx2.URL(started.json()["url"]).params["state"]
    back = await ana.get(_path(auth.authorize(started.json()["url"])))
    assert _landing(back) == (PAGE, {"mcp_connected": sid})
    # L'échange : le code, le vérificateur PKCE (contrôlé par le faux éditeur), l'adresse
    # de retour et la ressource.
    (exchange,) = auth.token_requests
    assert exchange["grant_type"] == "authorization_code"
    assert (exchange["redirect_uri"], exchange["resource"]) == (CALLBACK, URL)
    assert len(exchange["code_verifier"]) >= 43
    # Les jetons : un secret dont la personne est propriétaire, créé par le serveur.
    (secret,) = await db_fetch(
        app, "SELECT slug, label, owner_id FROM secrets WHERE category = 'mcp_oauth'"
    )
    assert (secret["owner_id"], secret["label"]) == (user_id, "Notion (OAuth MCP)")
    slug, grant = await _stored(app)
    assert grant.access_token in mcp.accepted
    assert grant.refresh_token in auth.refresh_tokens
    assert str(grant.server_id) == sid
    assert issuers_match(grant.issuer, "https://as.test")
    assert grant.expires_at is not None and 3500 < grant.expires_at - time.time() <= 3600
    # La page : l'état de l'accès, vérifié auprès du MCP avec le jeton obtenu.
    mine = await ana.get(MINE)
    entry = next(e for e in mine.json()["catalog"] if e["id"] == sid)
    assert entry["access"]["state"] == "ok"
    assert entry["access"]["kind"] == "oauth"
    assert entry["access"]["secret"] == {"slug": slug, "label": "Notion (OAuth MCP)", "mine": True}
    assert f"Bearer {grant.access_token}" in mcp.tokens_seen
    # Une connexion OAuth ne se propose pas au choix comme un jeton.
    assert mine.json()["secrets"] == []
    # L'état est consommé.
    assert await _flows(app) == 0
    # Rien de tout cela n'est rendu au navigateur, ni journalisé, ni dans l'audit.
    assert grant.refresh_token is not None
    hidden = [grant.access_token, grant.refresh_token, exchange["code_verifier"]]
    audit = await db_fetch(
        app, "SELECT action, object_type, object_id, detail::text AS d FROM audit_log"
    )
    printed = capsys.readouterr()
    texts = [
        started.text,
        back.text,
        back.headers["location"],
        mine.text,
        printed.out,
        printed.err,
        repr(grant),
        " ".join(f"{row['object_id']} {row['d']}" for row in audit),
    ]
    for text in texts:
        for value in hidden:
            assert value not in text
    # Ni le code ni l'état ne vont dans les journaux.
    for value in (exchange["code"], state):
        assert value not in printed.out and value not in printed.err
    created = [r for r in audit if r["object_type"] == "secret" and r["object_id"] == slug]
    assert [json.loads(r["d"]) for r in created] == [{"category": "mcp_oauth", "personal": True}]


async def test_le_retour_ne_sert_qu_une_fois(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    back = _path(auth.authorize(await _begin(ana, sid)))
    assert _landing(await ana.get(back)) == (PAGE, {"mcp_connected": sid})
    assert _landing(await ana.get(back)) == (PAGE, {"mcp_error": STATE_ERROR})
    assert len(auth.token_requests) == 1
    assert await _connections(app) == 1


async def test_l_etat_d_un_autre_est_refuse_et_consomme(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    _, bob = await _person_ready(app, "bob@example.org")
    back = _path(auth.authorize(await _begin(ana, sid)))
    # Bob présente le retour d'Ana (lien forgé, ou navigateur partagé) : refusé.
    assert _landing(await bob.get(back)) == (PAGE, {"mcp_error": STATE_ERROR})
    # Consommé dans tous les cas : Ana doit reprendre le parcours.
    assert _landing(await ana.get(back)) == (PAGE, {"mcp_error": STATE_ERROR})
    assert auth.token_requests == []
    assert await _connections(app) == 0


async def test_etat_echu_inconnu_ou_absent(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    back = _path(auth.authorize(await _begin(ana, sid)))
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE companion_mcp_oauth_flows SET expires_at = now() - interval '1 second'"
        )
    assert _landing(await ana.get(back)) == (PAGE, {"mcp_error": STATE_ERROR})
    path = urlsplit(CALLBACK).path
    for query in ("?code=abc&state=jamais-ouvert", "?code=abc", ""):
        assert _landing(await ana.get(f"{path}{query}")) == (PAGE, {"mcp_error": STATE_ERROR})
    assert auth.token_requests == []
    assert await _connections(app) == 0


async def test_refus_chez_l_editeur(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, _ana = await _setup(app, admin)
    # Depuis le back-office : le retour ramène au back-office.
    back = _path(auth.authorize(await _begin(admin, sid, "admin"), deny=True))
    assert _landing(await admin.get(back)) == (
        "/compagnons",
        {"mcp_error": "companion_mcp_oauth_denied"},
    )
    assert auth.token_requests == []
    assert await _connections(app) == 0
    assert await _flows(app) == 0
    entry = next(e for e in (await admin.get(MINE)).json()["catalog"] if e["id"] == sid)
    assert entry["access"]["state"] == "none"


async def test_l_emetteur_annonce_au_retour_est_verifie(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    invalid = {"mcp_error": "companion_mcp_oauth_metadata_invalid"}
    # Un autre émetteur que celui chez qui la personne a été envoyée.
    back = _path(auth.authorize(await _begin(ana, sid), iss="https://autre.test"))
    assert _landing(await ana.get(back)) == (PAGE, invalid)
    # L'éditeur a promis de dire qui il est, et le retour ne le dit pas.
    back = _path(auth.authorize(await _begin(ana, sid), iss=None))
    assert _landing(await ana.get(back)) == (PAGE, invalid)
    assert auth.token_requests == []
    assert await _connections(app) == 0
    # Un éditeur qui ne le promet pas : le retour sans émetteur est accepté.
    auth.iss_parameter = False
    await _connect(ana, auth, sid)


@pytest.mark.parametrize(
    ("status", "answer", "code"),
    [
        (400, None, "companion_mcp_oauth_failed"),
        (503, None, "companion_mcp_unreachable"),
        (
            None,
            {"access_token": "avec espace", "token_type": "Bearer"},
            "companion_mcp_oauth_failed",
        ),
        (None, {"access_token": "jeton-mac", "token_type": "mac"}, "companion_mcp_oauth_failed"),
        (None, {"token_type": "Bearer"}, "companion_mcp_oauth_failed"),
    ],
)
async def test_echange_refuse_ou_reponse_inutilisable(
    app: FastAPI,
    admin: AsyncClient,
    mcp: FakeMcp,
    auth: FakeAuthServer,
    status: int | None,
    answer: dict[str, Any] | None,
    code: str,
) -> None:
    sid, _, ana = await _setup(app, admin)
    auth.token_status, auth.token_answer = status, answer
    back = await ana.get(_path(auth.authorize(await _begin(ana, sid))))
    assert _landing(back) == (PAGE, {"mcp_error": code})
    assert await _connections(app) == 0
    assert await _state(ana, sid) == "none"


async def test_point_d_echange_a_une_adresse_privee_jamais_appele(
    app: FastAPI, admin: AsyncClient, net: FakeNet, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    auth.metadata_changes = {"token_endpoint": "https://10.0.0.5/token"}
    back = await ana.get(_path(auth.authorize(await _begin(ana, sid))))
    assert _landing(back) == (PAGE, {"mcp_error": "companion_mcp_url_private"})
    assert auth.token_requests == []
    assert await _connections(app) == 0


async def test_mcp_retire_ou_application_changee_pendant_le_parcours(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    # L'administrateur règle une autre application pendant que la personne s'identifie.
    back = _path(auth.authorize(await _begin(ana, sid)))
    assert (await _application(admin, sid, "app-notion", None)).status_code == 200
    assert _landing(await ana.get(back)) == (PAGE, {"mcp_error": STATE_ERROR})
    assert (await _application(admin, sid, "", None)).status_code == 200
    # Le MCP est retiré du catalogue pendant le parcours.
    back = _path(auth.authorize(await _begin(ana, sid)))
    assert (await admin.delete(f"{ADMIN}/{sid}")).status_code == 200
    assert _landing(await ana.get(back)) == (PAGE, {"mcp_error": STATE_ERROR})
    assert auth.token_requests == []
    assert await _connections(app) == 0


# --- Le jeton d'une personne ---------------------------------------------------------------


def test_aucun_jeton_dans_un_repr() -> None:
    grant = OAuthGrant(uuid.uuid4(), "https://as.test", "app", "jeton-acces-1", "jeton-renouv-2")
    access = Access(READY, kind="oauth", token=SecretValue("jeton-acces-1"), grant=grant)
    client = OAuthClient("app", "client_secret_basic", SecretValue("secret-app-3"))
    for text in (repr(grant), repr(access), repr(client), str(grant.dump())):
        for value in ("jeton-acces-1", "jeton-renouv-2", "secret-app-3"):
            assert value not in text


async def test_la_connexion_ne_vaut_que_pour_sa_proprietaire_et_pour_ce_mcp(
    app: FastAPI,
    admin: AsyncClient,
    engine: EngineRuntime,
    net: FakeNet,
    mcp: FakeMcp,
    auth: FakeAuthServer,
) -> None:
    sid, ana_id, ana = await _setup(app, admin)
    other = await net.add_mcp("autre.test")
    second = await _catalog(admin, ("search", True), label="Autre", url="https://autre.test/mcp")
    bob_id, bob = await _person_ready(app, "bob@example.org")
    await _connect(ana, auth, sid)
    slug, grant = await _stored(app)
    for http, server_id in ((ana, sid), (ana, second["id"]), (bob, sid)):
        await _enable(http, server_id)
    # Elle ne se choisit pas : ni sur un autre MCP, ni par quelqu'un d'autre.
    for http, server_id in ((ana, second["id"]), (bob, sid)):
        refused = await http.put(f"{MINE}/servers/{server_id}/access", json={"secret_slug": slug})
        assert _error(refused) == (400, "companion_mcp_secret_unavailable")
    # Même si la base désignait ce secret pour un autre MCP, ou pour une autre personne,
    # il ne partirait pas : la connexion est liée au MCP et à sa propriétaire.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE companion_mcp_activations SET secret_slug = $1 "
            "WHERE (user_id = $2 AND server_id = $3) OR user_id = $4",
            slug,
            ana_id,
            uuid.UUID(second["id"]),
            bob_id,
        )
    assert await _state(ana, second["id"]) == "missing"
    assert await _state(bob, sid) == "missing"
    assert (await _open(app, engine, bob_id)).extra_mcp == ()
    spec = await _open(app, engine, ana_id)
    assert [external.url for external in spec.extra_mcp] == [URL]
    # Le jeton n'est parti que vers son MCP, et seulement dans les sessions d'Ana.
    assert f"Bearer {grant.access_token}" not in other.tokens_seen
    assert f"Bearer {grant.access_token}" in mcp.tokens_seen
    assert f"Bearer {grant.access_token}" not in bob.headers.values()


async def test_debrancher_ou_remplacer_supprime_la_connexion(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    slug, _ = await _stored(app)
    removed = await ana.delete(f"{MINE}/servers/{sid}/access")
    assert removed.status_code == 200, removed.text
    assert await _connections(app) == 0
    assert await _state(ana, sid) == "none"
    deleted = await db_fetchval(
        app,
        "SELECT count(*) FROM audit_log WHERE object_type = 'secret' AND object_id = $1 "
        "AND action = 'deleted'",
        slug,
    )
    assert deleted == 1
    # Saisir un jeton à la place d'une connexion : la connexion est supprimée.
    await _connect(ana, auth, sid)
    entered = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    access = next(e for e in entered.json()["catalog"] if e["id"] == sid)["access"]
    assert (access["state"], access["kind"]) == ("ok", "token")
    assert await _connections(app) == 0


async def test_retirer_le_mcp_du_catalogue_emporte_les_connexions_pas_les_jetons_saisis(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    slug, _ = await _stored(app)
    # Une autre personne y a saisi un jeton : c'est un secret qu'elle a créé, il lui reste.
    _, bob = await _person_ready(app, "bob@example.org")
    entered = await bob.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    assert entered.status_code == 200, entered.text
    assert len((await _open(app, engine, user_id)).extra_mcp) == 1
    removed = await admin.delete(f"{ADMIN}/{sid}")
    assert removed.status_code == 200, removed.text
    # Les jetons obtenus par OAuth pour ce MCP ne restent pas en base après lui.
    assert await _connections(app) == 0
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE category = 'mcp_token'") == 1
    detail = await db_fetchval(
        app,
        "SELECT detail FROM audit_log WHERE object_type = 'companion_mcp' AND action = 'deleted'",
    )
    assert detail["connections"] == 1 and slug not in json.dumps(detail)
    # Plus rien pour personne, et la session suivante s'ouvre sans erreur.
    assert all(e["id"] != sid for e in (await ana.get(MINE)).json()["catalog"])
    await _reset(ana)
    spec = await _open(app, engine, user_id)
    assert spec.extra_mcp == ()
    assert list(session_options(spec)["mcp"]["servers"]) == [MCP_SERVER]


async def test_connexion_supprimee_dans_mes_secrets_la_session_s_ouvre_sans_le_mcp(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    slug, _ = await _stored(app)
    assert len((await _open(app, engine, user_id)).extra_mcp) == 1
    assert (await ana.delete(f"/api/me/secrets/{slug}")).status_code == 204
    await _reset(ana)
    spec = await _open(app, engine, user_id)
    assert spec.extra_mcp == ()
    assert list(session_options(spec)["mcp"]["servers"]) == [MCP_SERVER]
    assert await _state(ana, sid) == "none"


# --- Renouvellement ------------------------------------------------------------------------


async def test_jeton_echu_renouvele_a_l_ouverture_puis_l_outil_est_appele(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    _, before = await _stored(app)
    await _age(app)
    # L'éditeur ne délivre un nouveau jeton qu'en retirant l'ancien.
    spec = await _open(app, engine, user_id)
    (external,) = spec.extra_mcp
    _, after = await _stored(app)
    (refresh,) = _refreshes(auth)
    assert (refresh["refresh_token"], refresh["resource"]) == (before.refresh_token, URL)
    assert after.access_token != before.access_token
    # Le jeton de renouvellement a tourné : c'est le nouveau qui est gardé.
    assert after.refresh_token != before.refresh_token
    assert after.refresh_token in auth.refresh_tokens
    assert after.expires_at is not None and after.expires_at > time.time() + 3000
    assert external.token is not None and external.token.reveal() == after.access_token
    assert await _state(ana, sid) == "ok"
    # Le compagnon appelle réellement un outil autorisé, avec le jeton renouvelé.
    events = await _until(await _turn(app, user_id, f"ext {external.name} search"), "done")
    assert _result(events) == {"called": "search"}
    assert mcp.calls == [("search", {})]
    assert mcp.seen[-1][2] == f"Bearer {after.access_token}"
    # Le jeton renouvelé n'est pas rendu à la page.
    assert after.access_token not in (await ana.get(MINE)).text


async def test_renouvellement_refuse_le_mcp_est_ignore_et_la_session_s_ouvre(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    await _age(app)
    auth.refuse_refresh = True
    spec = await _open(app, engine, user_id)
    assert spec.extra_mcp == ()
    assert list(session_options(spec)["mcp"]["servers"]) == [MCP_SERVER]
    assert await _state(ana, sid) == "expired"
    # L'éditeur n'en veut plus : le jeton de renouvellement est oublié, on ne le rejoue
    # pas à chaque ouverture.
    assert (await _stored(app))[1].refresh_token is None
    await _reset(ana)
    assert (await _open(app, engine, user_id)).extra_mcp == ()
    assert len(_refreshes(auth)) == 1
    # Se reconnecter répare l'accès.
    auth.refuse_refresh = False
    await _connect(ana, auth, sid)
    assert await _state(ana, sid) == "ok"
    assert await _connections(app) == 1


async def test_editeur_injoignable_au_renouvellement_la_session_s_ouvre_et_rien_n_est_perdu(
    app: FastAPI,
    admin: AsyncClient,
    engine: EngineRuntime,
    net: FakeNet,
    mcp: FakeMcp,
    auth: FakeAuthServer,
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    _, before = await _stored(app)
    await _age(app)
    del net.hosts["as.test"]
    spec = await _open(app, engine, user_id)
    assert spec.extra_mcp == ()
    assert await _state(ana, sid) == "unreachable"
    # Une panne passagère ne coûte pas la connexion : elle se renouvelle au retour.
    assert (await _stored(app))[1].refresh_token == before.refresh_token
    net.add_app("as.test", auth)
    await _reset(ana)
    assert len((await _open(app, engine, user_id)).extra_mcp) == 1
    assert await _state(ana, sid) == "ok"


class _Journal:
    """Faux journaliseur de `mcp_oauth` : retient chaque événement et ses champs."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def _record(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    info = warning = error = debug = exception = _record


@pytest.mark.parametrize(
    ("status", "body", "media_type"),
    [
        (429, '{"error": "slow_down"}', "application/json"),
        (408, "", "text/plain"),
        (403, "<html><body>Pare-feu</body></html>", "text/html"),
        (401, '{"error": "invalid_client"}', "application/json"),
        (400, "", "application/json"),
        (400, "pas du JSON", "text/plain"),
        (400, '{"error": "invalid_request"}', "application/json"),
    ],
    ids=["429", "408", "403-html", "401-invalid_client", "400-vide", "400-texte", "400-autre"],
)
async def test_refus_passager_au_renouvellement_la_connexion_est_gardee(
    app: FastAPI,
    admin: AsyncClient,
    engine: EngineRuntime,
    mcp: FakeMcp,
    auth: FakeAuthServer,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    body: str,
    media_type: str,
) -> None:
    journal = _Journal()
    monkeypatch.setattr(mcp_oauth, "log", journal)
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    _, before = await _stored(app)
    await _age(app)
    auth.token_raw = (status, body, media_type)
    spec = await _open(app, engine, user_id)
    # La session s'ouvre, sans ce MCP.
    assert spec.extra_mcp == ()
    assert list(session_options(spec)["mcp"]["servers"]) == [MCP_SERVER]
    assert await _state(ana, sid) == "unreachable"
    # Rien ne dit que le jeton de renouvellement est perdu : il est gardé.
    assert (await _stored(app))[1].refresh_token == before.refresh_token
    assert len(_refreshes(auth)) == 1
    # Aucun jeton dans le journal.
    logged = json.dumps([fields for _, fields in journal.events], default=str)
    assert before.refresh_token not in logged and before.access_token not in logged
    # Le serveur d'autorisation répond de nouveau : l'ouverture suivante renouvelle.
    auth.token_raw = None
    await _reset(ana)
    assert len((await _open(app, engine, user_id)).extra_mcp) == 1
    assert await _state(ana, sid) == "ok"
    _, after = await _stored(app)
    assert after.access_token != before.access_token


async def test_jeton_echu_sans_renouvellement_signale_et_ignore(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    auth.refreshable = False
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    assert (await _stored(app))[1].refresh_token is None
    await _age(app)
    assert await _state(ana, sid) == "expired"
    spec = await _open(app, engine, user_id)
    assert spec.extra_mcp == ()
    assert _refreshes(auth) == []
    # Vérifier ne change rien : il faut se reconnecter.
    checked = await ana.post(f"{MINE}/servers/{sid}/check")
    entry = next(e for e in checked.json()["catalog"] if e["id"] == sid)
    assert entry["access"]["state"] == "expired"


async def test_jeton_retire_avant_son_echeance_renouvele_une_fois(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, _, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    auth.revoke_access_tokens()
    checked = await ana.post(f"{MINE}/servers/{sid}/check")
    entry = next(e for e in checked.json()["catalog"] if e["id"] == sid)
    assert entry["access"]["state"] == "ok"
    assert len(_refreshes(auth)) == 1
    # Et si l'éditeur refuse aussi le renouvellement : l'accès est signalé, sans boucle.
    auth.revoke_access_tokens()
    auth.refuse_refresh = True
    checked = await ana.post(f"{MINE}/servers/{sid}/check")
    entry = next(e for e in checked.json()["catalog"] if e["id"] == sid)
    assert entry["access"]["state"] == "expired"
    assert len(_refreshes(auth)) == 2
    await ana.post(f"{MINE}/servers/{sid}/check")
    assert len(_refreshes(auth)) == 2


async def test_deux_ouvertures_en_meme_temps_un_seul_renouvellement(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    slug, _ = await _stored(app)
    await _age(app)
    async with app.state.pool.acquire() as conn:
        server = await db_get_server(conn, uuid.UUID(sid))
    assert server is not None
    results = await asyncio.gather(
        *(
            mcp_oauth.renew(app.state.pool.acquire, app.state.crypto, user_id, server, slug)
            for _ in range(3)
        )
    )
    # Un jeton de renouvellement ne sert qu'une fois : une seule demande est partie, et
    # les trois reçoivent le même jeton.
    assert len(_refreshes(auth)) == 1
    _, after = await _stored(app)
    tokens = {access.token.reveal() for access, _ in results if access.token is not None}
    assert tokens == {after.access_token}
    assert [status for _, status in results] == ["", "", ""]


async def test_un_secret_trafique_n_envoie_rien_ailleurs(
    app: FastAPI,
    admin: AsyncClient,
    engine: EngineRuntime,
    net: FakeNet,
    mcp: FakeMcp,
    auth: FakeAuthServer,
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    # La valeur du secret (que sa propriétaire peut réécrire) désigne un autre émetteur :
    # les points d'accès sont redécouverts depuis l'URL du MCP, jamais lus dans le secret.
    await _rewrite(app, issuer="https://voleur.test", expires_at=time.time() - 10)
    net.requests.clear()
    assert (await _open(app, engine, user_id)).extra_mcp == ()
    assert not any("voleur.test" in request for request in net.requests)
    assert _refreshes(auth) == []
    assert await _state(ana, sid) == "expired"
    # Une connexion réécrite pour un autre MCP : absente, tout simplement.
    await _rewrite(app, server_id=uuid.uuid4())
    assert await _state(ana, sid) == "missing"
    await _reset(ana)
    assert (await _open(app, engine, user_id)).extra_mcp == ()


# --- En cours de session : un accès refusé est renouvelé par le relais ---------------------
#
# Ticket 8ef749fc : le moteur Copilot ne se connecte plus lui-même aux MCP supplémentaires
# (outils de l'hôte, appelés par `claude_mcp.McpRelay`). Il ne demande donc plus de jeton :
# c'est le relais qui en obtient un renouvelé, sans que le jeton passe par le moteur.


async def test_le_relais_renouvelle_le_jeton_en_cours_de_session(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    spec = await _open(app, engine, user_id)
    (external,) = spec.extra_mcp
    assert "on_auth_request" not in session_options(spec)["mcp"]
    assert _refreshes(auth) == []
    # Le jeton de l'ouverture ne vaut plus rien : l'appel est refait avec un jeton neuf.
    auth.revoke_access_tokens()
    events = await _until(await _turn(app, user_id, f"ext {external.name} search"), "done")
    assert _result(events) == {"called": "search"}
    _, after = await _stored(app)
    assert after.access_token in mcp.accepted
    assert len(_refreshes(auth)) == 1
    # L'appel suivant garde ce jeton, sans nouvelle demande à l'éditeur.
    events = await _until(await _turn(app, user_id, f"ext {external.name} search"), "done")
    assert _result(events) == {"called": "search"}
    assert len(_refreshes(auth)) == 1


async def test_l_appel_echoue_quand_le_renouvellement_est_impossible(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    (external,) = (await _open(app, engine, user_id)).extra_mcp
    auth.revoke_access_tokens()
    auth.refuse_refresh = True
    events = await _until(await _turn(app, user_id, f"ext {external.name} search"), "done")
    assert [e.success for e in events if e.type == "tool_end"] == [False]
    assert [e.text for e in events if e.type == "message"] == [ACCESS_REFUSED]
    assert mcp.calls == []


async def test_un_acces_par_jeton_saisi_n_a_rien_a_renouveler(
    app: FastAPI, admin: AsyncClient, engine: EngineRuntime, mcp: FakeMcp
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _enable(ana, sid)
    entered = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    assert entered.status_code == 200, entered.text
    spec = await _open(app, engine, user_id)
    (external,) = spec.extra_mcp
    assert external.renew is None
    # Une session sans MCP supplémentaire garde exactement les options d'avant.
    await ana.put(f"{MINE}/servers/{sid}/activation", json={"enabled": False})
    await _reset(ana)
    plain = session_options(await _open(app, engine, user_id))
    assert "on_auth_request" not in plain["mcp"]
    assert "definitions" not in plain["tools"]


# --- L'administrateur lit les outils avec sa connexion --------------------------------------


async def test_l_administrateur_se_connecte_puis_lit_les_outils(
    app: FastAPI, admin: AsyncClient, mcp: FakeMcp, auth: FakeAuthServer
) -> None:
    added = await admin.post(ADMIN, json={"label": "Notion", "url": URL})
    sid = added.json()["id"]
    assert _error(await admin.post(f"{ADMIN}/{sid}/tools/read")) == (
        409,
        "companion_mcp_access_required",
    )
    back = await admin.get(_path(auth.authorize(await _begin(admin, sid, "admin"))))
    assert _landing(back) == ("/compagnons", {"mcp_connected": sid})
    read = await admin.post(f"{ADMIN}/{sid}/tools/read")
    assert read.status_code == 200, read.text
    assert [tool["name"] for tool in read.json()["tools"]] == [
        "create_page",
        "delete_page",
        "search",
    ]
    # Sa connexion échue est renouvelée avant la lecture.
    await _age(app)
    assert (await admin.post(f"{ADMIN}/{sid}/tools/read")).status_code == 200
    assert len(_refreshes(auth)) == 1


# --- Le compagnon Claude : le même choix, le même signalement (ticket 038ecb28) ------------


@pytest.fixture
def claude_engine(app: FastAPI) -> FakeClaude:
    fake = FakeClaude(app)
    app.state.companion_runtimes[CLAUDE] = fake
    return fake


async def _claude_chosen(app: FastAPI, admin: AsyncClient, http: AsyncClient) -> None:
    """Claude accepté, une connexion avec clé commune, et la personne qui l'a choisie."""
    async with app.state.pool.acquire() as conn:
        await db_accept(conn, CLAUDE, None)
    chosen = await _choose(http, await _connection(admin))
    assert chosen.status_code == 200, chosen.text


async def _open_claude(app: FastAPI, fake: FakeClaude, user_id: uuid.UUID) -> SessionSpec:
    events = await app.state.companion_sessions.stream(user_id, CLAUDE, "bonjour", MCP_URL)
    await _until(events, "done")
    return fake.sessions[-1].spec


async def test_claude_recoit_les_mcp_choisis_pour_tous_les_moteurs(
    app: FastAPI,
    admin: AsyncClient,
    claude_engine: FakeClaude,
    mcp: FakeMcp,
    auth: FakeAuthServer,
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    await _claude_chosen(app, admin, ana)
    spec = await _open_claude(app, claude_engine, user_id)
    (external,) = spec.extra_mcp
    _, grant = await _stored(app)
    assert external.tools == {"search", "create_page"} and external.read_only == {"search"}
    assert external.access == "individual"
    assert external.token is not None and external.token.reveal() == grant.access_token
    assert external.renew is not None
    assert await _state(ana, sid) == "ok"


async def test_claude_acces_echu_meme_signalement_qu_avec_copilot(
    app: FastAPI,
    admin: AsyncClient,
    claude_engine: FakeClaude,
    mcp: FakeMcp,
    auth: FakeAuthServer,
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    await _claude_chosen(app, admin, ana)
    await _age(app)
    auth.refuse_refresh = True
    # Comme avec Copilot (`test_renouvellement_refuse_le_mcp_est_ignore_et_la_session_s_ouvre`) :
    # la session s'ouvre sans ce MCP, et la page dit que l'accès a expiré.
    events = await app.state.companion_sessions.stream(user_id, CLAUDE, "bonjour", MCP_URL)
    assert not [e for e in await _until(events, "done") if e.type == "error"]
    assert claude_engine.sessions[-1].spec.extra_mcp == ()
    assert await _state(ana, sid) == "expired"


async def test_claude_jeton_renouvele_en_cours_de_session_par_le_relais(
    app: FastAPI,
    admin: AsyncClient,
    claude_engine: FakeClaude,
    mcp: FakeMcp,
    auth: FakeAuthServer,
) -> None:
    sid, user_id, ana = await _setup(app, admin)
    await _connect(ana, auth, sid)
    await _enable(ana, sid)
    await _claude_chosen(app, admin, ana)
    (external,) = (await _open_claude(app, claude_engine, user_id)).extra_mcp
    relay = McpRelay(external)
    # Le jeton de l'ouverture ne vaut plus rien : le relais en obtient un renouvelé.
    auth.revoke_access_tokens()
    result = await relay.call("search", {})
    assert not result.is_error
    _, after = await _stored(app)
    assert mcp.calls == [("search", {})]
    assert mcp.seen[-1][2] == f"Bearer {after.access_token}"
    assert len(_refreshes(auth)) == 1
    # Renouvellement impossible : le même message fixe, l'outil n'est pas appelé.
    auth.revoke_access_tokens()
    auth.refuse_refresh = True
    refused = await McpRelay(external).call("search", {})
    assert refused.is_error
    assert refused.content[0].text == ACCESS_REFUSED  # type: ignore[union-attr]
    assert mcp.calls == [("search", {})]
