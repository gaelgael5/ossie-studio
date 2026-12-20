"""Connexion OAuth d'un client MCP avec choix du profil agent : Ossie-studio est
son propre serveur d'autorisation (découverte, enregistrement dynamique, PKCE,
consentement, jetons opaques, rafraîchissement, révocation)."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from mcp import Client
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider, TokenStorage
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from ossie_studio.mcp_surface.catalog import CATALOG, READ_PRIMITIVES
from ossie_studio.oauth.redirects import redirect_uri_allowed
from ossie_studio.oidc.redirect import safe_next
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, create_plain_user, login
from tests.mcp_helpers import tool_names

BASE = "https://ossie.example.org"
# Primitives qui ne supposent que la lecture des espaces.
# Les lectures qui supposent `spaces:read` (le profil « Lecture » ne donne que des lectures).
SPACES_READ = {p.id for p in CATALOG if p.capability == "spaces:read" and p.access == "read"}
RESOURCE = f"{BASE}/mcp"
REDIRECT = "http://localhost:3118/callback"
PASSWORD = "motdepasse-solide"


# --- Outillage ------------------------------------------------------------------------


@pytest.fixture
async def admin(app: FastAPI, client: AsyncClient) -> AsyncClient:
    """Administrateur connecté à l'IHM ; Ossie-studio publié en HTTPS."""
    app.state.settings.public_base_url = BASE
    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    return client


@asynccontextmanager
async def _as(app: FastAPI, email: str) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as browser:
        await login(browser, email, PASSWORD)
        yield browser


async def _person(app: FastAPI, email: str, caps: list[str]) -> uuid.UUID:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        profile_id = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"profil-{email}",
            caps,
        )
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile_id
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


async def _profile_id(app: FastAPI, name: str = "Lecture") -> str:
    async with app.state.pool.acquire() as conn:
        return str(await conn.fetchval("SELECT id FROM agent_profiles WHERE name = $1", name))


async def _agent_profile(app: FastAPI, name: str, primitives: list[str]) -> str:
    async with app.state.pool.acquire() as conn:
        return str(
            await conn.fetchval(
                "INSERT INTO agent_profiles (name, primitives) VALUES ($1, $2) RETURNING id",
                name,
                primitives,
            )
        )


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


async def _register(http: AsyncClient) -> str:
    response = await http.post(
        f"{BASE}/register",
        json={
            "client_name": "Claude (essai)",
            "redirect_uris": [REDIRECT],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["client_id"])


@dataclass
class Flow:
    client_id: str
    verifier: str
    request_id: str


async def _authorize(http: AsyncClient, client_id: str | None = None, **extra: str) -> Flow:
    """Client → /authorize → renvoi vers l'écran de consentement de l'IHM."""
    client_id = client_id or await _register(http)
    verifier = secrets.token_urlsafe(48)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
        "state": "etat-1",
        "resource": RESOURCE,
        **extra,
    }
    response = await http.get(f"{BASE}/authorize", params=params)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith(f"{BASE}/oauth/consent?request=")
    return Flow(client_id, verifier, _query(location)["request"])


async def _approve(browser: AsyncClient, flow: Flow, profile_id: str) -> str:
    response = await browser.post(
        f"/api/oauth/requests/{flow.request_id}/approve", json={"agent_profile_id": profile_id}
    )
    assert response.status_code == 200, response.text
    redirect = response.json()["redirect_url"]
    assert redirect.startswith(REDIRECT)
    assert _query(redirect)["state"] == "etat-1"
    return _query(redirect)["code"]


async def _exchange(http: AsyncClient, flow: Flow, code: str) -> httpx2.Response | Any:
    return await http.post(
        f"{BASE}/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": flow.client_id,
            "code_verifier": flow.verifier,
        },
    )


async def _connect(app: FastAPI, browser: AsyncClient, profile_id: str) -> dict[str, Any]:
    """Flux complet sans le client du SDK : rend les jetons et le client."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
        code = await _approve(browser, flow, profile_id)
        response = await _exchange(http, flow, code)
    assert response.status_code == 200, response.text
    return {**response.json(), "client_id": flow.client_id}


async def _refresh(app: FastAPI, client_id: str, refresh_token: str) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        return await http.post(
            f"{BASE}/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
            },
        )


async def _mcp_status(app: FastAPI, token: str) -> tuple[int, str]:
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=BASE) as http:
        response = await http.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
    return response.status_code, response.headers.get("www-authenticate", "")


def _events(out: str, event: str) -> list[dict[str, Any]]:
    entries = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    return [e for e in entries if e.get("event") == event]


class _Memory(TokenStorage):
    def __init__(self) -> None:
        self.tokens: OAuthToken | None = None
        self.client: OAuthClientInformationFull | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client = client_info


# --- Le client MCP standard du SDK, de bout en bout -----------------------------------


async def test_client_mcp_standard_decouvre_s_enregistre_et_obtient_un_jeton(
    app: FastAPI, admin: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    lecture = await _profile_id(app)
    seen: dict[str, str] = {}

    async def redirect_handler(authorization_url: str) -> None:
        # Le navigateur de la personne : /authorize → consentement → retour au client.
        async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as browser:
            response = await browser.get(authorization_url)
        assert response.status_code == 302
        request_id = _query(response.headers["location"])["request"]
        consent = (await admin.get(f"/api/oauth/requests/{request_id}")).json()
        assert consent["client"]["name"] == "Claude (essai)"
        assert [p["name"] for p in consent["agent_profiles"]] == ["Lecture"]
        approved = await admin.post(
            f"/api/oauth/requests/{request_id}/approve", json={"agent_profile_id": lecture}
        )
        seen.update(_query(approved.json()["redirect_url"]))

    async def callback_handler() -> AuthorizationCodeResult:
        return AuthorizationCodeResult(code=seen["code"], state=seen.get("state"))

    storage = _Memory()
    auth = OAuthClientProvider(
        server_url=RESOURCE,
        client_metadata=OAuthClientMetadata(
            client_name="Claude (essai)",
            redirect_uris=[REDIRECT],  # type: ignore[list-item]
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        ),
        storage=storage,
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )
    capsys.readouterr()
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), auth=auth) as http:
        async with Client(streamable_http_client(RESOURCE, http_client=http)) as mcp:
            tools = [t.name for t in (await mcp.list_tools()).tools]
            result = await mcp.call_tool("list_spaces", {})

    assert set(tools) == READ_PRIMITIVES
    assert not result.is_error
    assert storage.tokens is not None and storage.tokens.access_token.startswith("osa_")
    out = capsys.readouterr().out
    # Aucun jeton ni code dans les journaux.
    for secret in (storage.tokens.access_token, storage.tokens.refresh_token or "x", seen["code"]):
        assert secret not in out
    assert [e["outcome"] for e in _events(out, "mcp_call")] == ["ok"]


# --- Découverte -----------------------------------------------------------------------


async def test_documents_de_decouverte(app: FastAPI, admin: AsyncClient) -> None:
    prm = (await admin.get(f"{BASE}/.well-known/oauth-protected-resource/mcp")).json()
    assert prm["resource"] == RESOURCE
    assert prm["authorization_servers"] == [BASE]
    asm = (await admin.get(f"{BASE}/.well-known/oauth-authorization-server")).json()
    assert asm["issuer"] == BASE
    assert asm["authorization_endpoint"] == f"{BASE}/authorize"
    assert asm["token_endpoint"] == f"{BASE}/token"
    assert asm["registration_endpoint"] == f"{BASE}/register"
    assert asm["code_challenge_methods_supported"] == ["S256"]
    assert "implicit" not in json.dumps(asm.get("grant_types_supported"))


async def test_sans_adresse_https_pas_de_serveur_d_autorisation(client: AsyncClient) -> None:
    response = await client.get("/.well-known/oauth-authorization-server")
    assert response.status_code == 404


# --- Consentement ---------------------------------------------------------------------


async def test_refuser_le_consentement_n_emet_aucun_jeton(app: FastAPI, admin: AsyncClient) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
    response = await admin.post(f"/api/oauth/requests/{flow.request_id}/deny")
    redirect = response.json()["redirect_url"]
    assert _query(redirect) == {"error": "access_denied", "state": "etat-1"}
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_codes") == 0
        assert await conn.fetchval("SELECT count(*) FROM oauth_tokens") == 0
    # La demande ne sert qu'une fois.
    again = await admin.post(
        f"/api/oauth/requests/{flow.request_id}/approve",
        json={"agent_profile_id": await _profile_id(app)},
    )
    assert again.status_code == 404


async def test_consentement_exige_une_personne_connectee(app: FastAPI, admin: AsyncClient) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
        anonymous = await http.get(f"/api/oauth/requests/{flow.request_id}")
    assert anonymous.status_code == 401


async def test_demande_liee_a_la_premiere_personne_qui_l_ouvre(
    app: FastAPI, admin: AsyncClient
) -> None:
    await _person(app, "ana@example.org", ["spaces:read"])
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
    assert (await admin.get(f"/api/oauth/requests/{flow.request_id}")).status_code == 200
    async with _as(app, "ana@example.org") as ana:
        assert (await ana.get(f"/api/oauth/requests/{flow.request_id}")).status_code == 404


async def test_seuls_les_profils_utilisables_sont_proposes(
    app: FastAPI, admin: AsyncClient
) -> None:
    user_id = await _person(app, "ana@example.org", [])
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
    async with _as(app, "ana@example.org") as ana:
        consent = (await ana.get(f"/api/oauth/requests/{flow.request_id}")).json()
        assert consent["agent_profiles"] == []
        refused = await ana.post(
            f"/api/oauth/requests/{flow.request_id}/approve",
            json={"agent_profile_id": await _profile_id(app)},
        )
        assert refused.status_code == 403 and refused.json()["error"] == "agent_profile_not_usable"

        await _set_caps(app, user_id, ["spaces:read"])
        consent = (await ana.get(f"/api/oauth/requests/{flow.request_id}")).json()
        assert [(p["name"], p["granted"]) for p in consent["agent_profiles"]] == [
            ("Lecture", sorted(SPACES_READ))
        ]


# --- Droits de l'agent : profil ∩ capacités de la personne ----------------------------


async def test_capacite_retiree_a_la_personne_retiree_a_l_agent(
    app: FastAPI, admin: AsyncClient
) -> None:
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    async with _as(app, "ana@example.org") as ana:
        tokens = await _connect(app, ana, await _profile_id(app))
    access = tokens["access_token"]
    assert set(await tool_names(app, access)) == SPACES_READ

    await _set_caps(app, user_id, [])
    assert await tool_names(app, access) == []


# --- Jetons : audience, expiration, rafraîchissement, usage unique --------------------


async def test_jeton_d_une_autre_audience_refuse_avec_motif(
    app: FastAPI, admin: AsyncClient
) -> None:
    tokens = await _connect(app, admin, await _profile_id(app))
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE oauth_tokens SET resource = 'https://autre.example.org/mcp'")
    status, header = await _mcp_status(app, tokens["access_token"])
    assert status == 401
    assert 'error_description="token_audience_mismatch"' in header


async def test_jeton_expire_401_puis_rafraichissement(app: FastAPI, admin: AsyncClient) -> None:
    tokens = await _connect(app, admin, await _profile_id(app))
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE oauth_tokens SET expires_at = now() - interval '1 second' WHERE kind = 'access'"
        )
    status, header = await _mcp_status(app, tokens["access_token"])
    assert status == 401 and 'error_description="token_expired"' in header

    refreshed = await _refresh(app, tokens["client_id"], tokens["refresh_token"])
    assert refreshed.status_code == 200, refreshed.text
    assert (await _mcp_status(app, refreshed.json()["access_token"]))[0] == 200
    # Rotation : l'ancien jeton de rafraîchissement ne resert pas.
    replay = await _refresh(app, tokens["client_id"], tokens["refresh_token"])
    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"


async def test_code_d_autorisation_a_usage_unique(app: FastAPI, admin: AsyncClient) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
        code = await _approve(admin, flow, await _profile_id(app))
        assert (await _exchange(http, flow, code)).status_code == 200
        second = await _exchange(http, flow, code)
    assert second.status_code == 400 and second.json()["error"] == "invalid_grant"


# --- Réutilisation d'un jeton de rafraîchissement ou d'un code (ticket B7) -------------------


async def test_jeton_de_rafraichissement_reutilise_revoque_toute_la_famille(
    app: FastAPI, admin: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """Mallory a copié le jeton de rafraîchissement d'Ana et s'en sert la première ; quand
    le client d'Ana le présente à son tour, la connexion entière tombe, Mallory comprise."""
    tokens = await _connect(app, admin, await _profile_id(app))
    stolen = await _refresh(app, tokens["client_id"], tokens["refresh_token"])
    assert stolen.status_code == 200, stolen.text
    mallory = stolen.json()
    capsys.readouterr()

    replay = await _refresh(app, tokens["client_id"], tokens["refresh_token"])

    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
    # Les jetons obtenus avec le jeton copié ne servent plus.
    assert (await _mcp_status(app, mallory["access_token"]))[0] == 401
    again = await _refresh(app, tokens["client_id"], mallory["refresh_token"])
    assert again.status_code == 400
    async with app.state.pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM oauth_connections "
                "WHERE client_id = $1 AND revoked_at IS NULL",
                tokens["client_id"],
            )
            == 0
        )
    assert [e["grant"] for e in _events(capsys.readouterr().out, "oauth_reuse_detected")] == [
        "refresh"
    ]


async def test_code_d_autorisation_rejoue_revoque_les_jetons_emis(
    app: FastAPI, admin: AsyncClient
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
        code = await _approve(admin, flow, await _profile_id(app))
        first = await _exchange(http, flow, code)
        assert first.status_code == 200
        second = await _exchange(http, flow, code)
    assert second.status_code == 400 and second.json()["error"] == "invalid_grant"
    assert (await _mcp_status(app, first.json()["access_token"]))[0] == 401
    assert (await _refresh(app, flow.client_id, first.json()["refresh_token"])).status_code == 400


# --- Débit des routes anonymes (ticket B7) ---------------------------------------------------


async def test_register_au_dela_du_quota_par_adresse_429(app: FastAPI, admin: AsyncClient) -> None:
    from ossie_studio.oauth.rate_limit import DEFAULT_QUOTAS

    allowed = DEFAULT_QUOTAS["/register"].calls
    body = {
        "client_name": "Agent",
        "redirect_uris": [REDIRECT],
        "token_endpoint_auth_method": "none",
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        statuses = [
            (await http.post(f"{BASE}/register", json=body)).status_code for _ in range(allowed)
        ]
        refused = await http.post(f"{BASE}/register", json=body)
        # Une autre adresse (derrière le relais de confiance) n'est pas freinée.
        other = await http.post(
            f"{BASE}/register", json=body, headers={"X-Forwarded-For": "192.0.2.7"}
        )
    assert statuses == [201] * allowed
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) > 0
    assert other.status_code == 201
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_clients") == allowed + 1


async def test_authorize_au_dela_du_quota_par_adresse_429(app: FastAPI, admin: AsyncClient) -> None:
    from ossie_studio.oauth.rate_limit import OAuthRateLimiter, Quota

    app.state.oauth_endpoints.rate_limiter = OAuthRateLimiter({"/authorize": Quota(3, 600.0)})
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        client_id = await _register(http)
        for _ in range(3):
            await _authorize(http, client_id)
        refused = await http.get(f"{BASE}/authorize", params={"client_id": client_id})
    assert refused.status_code == 429


def test_quota_se_renouvelle_et_la_memoire_reste_bornee() -> None:
    from ossie_studio.oauth.rate_limit import OAuthRateLimiter, Quota

    now = [0.0]
    limiter = OAuthRateLimiter({"/register": Quota(2, 60.0)}, max_tracked=3, clock=lambda: now[0])
    assert limiter.hit("/register", "192.0.2.1") is None
    assert limiter.hit("/register", "192.0.2.1") is None
    assert limiter.hit("/register", "192.0.2.1") == 60
    # IPv6 : le réseau /64 compte pour une adresse.
    assert limiter.hit("/register", "2001:db8::1") is None
    assert limiter.hit("/register", "2001:db8::2") is None
    assert limiter.hit("/register", "2001:db8::3") is not None
    # Route sans quota, adresse illisible : rien n'est compté.
    assert limiter.hit("/token", "192.0.2.1") is None
    assert limiter.hit("/register", "") is None
    now[0] = 61.0
    assert limiter.hit("/register", "192.0.2.1") is None
    for i in range(10, 20):
        limiter.hit("/register", f"192.0.2.{i}")
    assert len(limiter._windows) <= 3


async def test_jeux_de_routes_par_host_en_nombre_borne(app: FastAPI, admin: AsyncClient) -> None:
    """Sans adresse publique configurée, seul un hôte de boucle locale donne l'émetteur
    (ticket 13b64da9), mais chaque port en fait un autre : un flot de ports différents ne
    fait pas grossir la mémoire sans fin."""
    from ossie_studio.oauth.routes import MAX_CACHED_ROUTERS

    app.state.settings.public_base_url = ""
    endpoints = app.state.oauth_endpoints
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        for i in range(MAX_CACHED_ROUTERS + 10):
            response = await http.get(
                "/.well-known/oauth-authorization-server",
                headers={"Host": f"localhost:{1000 + i}"},
            )
            assert response.json()["issuer"].endswith(f"://localhost:{1000 + i}")
    assert 0 < len(endpoints._routers) <= MAX_CACHED_ROUTERS


async def test_code_verifier_faux_refuse(app: FastAPI, admin: AsyncClient) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        flow = await _authorize(http)
        code = await _approve(admin, flow, await _profile_id(app))
        flow.verifier = secrets.token_urlsafe(48)
        response = await _exchange(http, flow, code)
    assert response.status_code == 400 and response.json()["error"] == "invalid_grant"


# --- PKCE, redirect_uri, audience demandée --------------------------------------------


async def test_pkce_absent_ou_non_s256_et_redirect_uri_inconnue_refuses(
    app: FastAPI, admin: AsyncClient
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        client_id = await _register(http)
        base = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "state": "s",
        }
        no_pkce = await http.get(f"{BASE}/authorize", params=base)
        plain = await http.get(
            f"{BASE}/authorize",
            params={**base, "code_challenge": "abc", "code_challenge_method": "plain"},
        )
        unknown_redirect = await http.get(
            f"{BASE}/authorize",
            params={
                **base,
                "redirect_uri": "https://attaquant.example.org/cb",
                "code_challenge": _challenge("v" * 50),
                "code_challenge_method": "S256",
            },
        )
        other_resource = await http.get(
            f"{BASE}/authorize",
            params={
                **base,
                "code_challenge": _challenge("v" * 50),
                "code_challenge_method": "S256",
                "resource": "https://autre.example.org/mcp",
            },
        )
    # Erreur rendue sur place, jamais par un renvoi vers l'adresse du client (ticket M4).
    for response in (no_pkce, plain, other_resource):
        assert response.status_code == 400, response.text
        assert "location" not in response.headers
        assert response.json()["state"] == "s"
    assert other_resource.json()["error"] == "invalid_target"
    # redirect_uri non enregistrée : jamais de renvoi vers elle.
    assert unknown_redirect.status_code == 400
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_authorization_requests") == 0


# --- /authorize n'est pas une redirection ouverte (ticket M4) ------------------------------


async def _register_https(http: AsyncClient, redirect: str) -> str:
    response = await http.post(
        f"{BASE}/register",
        json={
            "client_name": "Claude",
            "redirect_uris": [redirect],
            "token_endpoint_auth_method": "none",
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["client_id"])


@pytest.mark.parametrize(
    "params",
    [
        # `scope` invalide, avec ou sans l'adresse de retour.
        {"scope": "admin:tout", "with_redirect": "1"},
        {"scope": "admin:tout"},
        # PKCE absent, `response_type` faux, audience étrangère.
        {"no_pkce": "1"},
        {"response_type": "token"},
        {"resource": "https://autre.example.org/mcp"},
    ],
)
async def test_authorize_en_erreur_ne_renvoie_jamais_vers_l_adresse_du_client(
    app: FastAPI, admin: AsyncClient, params: dict[str, str]
) -> None:
    """Un client enregistré sans compte, adresse de retour chez l'attaquant : un lien
    `/authorize` d'Ossie, en erreur, menait le navigateur chez lui sans rien montrer."""
    hostile = "https://attaquant.example/callback"
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        client_id = await _register_https(http, hostile)
        query = {
            "response_type": params.get("response_type", "code"),
            "client_id": client_id,
            "state": "s",
        }
        if "no_pkce" not in params:
            query |= {"code_challenge": _challenge("v" * 50), "code_challenge_method": "S256"}
        if "with_redirect" in params:
            query["redirect_uri"] = hostile
        for key in ("scope", "resource"):
            if key in params:
                query[key] = params[key]
        response = await http.get(f"{BASE}/authorize", params=query)
    assert response.status_code == 400, response.text
    assert "location" not in response.headers
    assert "attaquant.example" not in response.text
    assert response.json()["error"]
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_authorization_requests") == 0


async def test_authorize_valide_renvoie_toujours_vers_le_consentement(
    app: FastAPI, admin: AsyncClient
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        client_id = await _register_https(http, "https://agent.example.com/callback")
        response = await http.get(
            f"{BASE}/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "code_challenge": _challenge("v" * 50),
                "code_challenge_method": "S256",
                "state": "s",
            },
        )
    assert response.status_code == 302, response.text
    assert response.headers["location"].startswith(f"{BASE}/oauth/consent?request=")


# --- Adresse de retour : jamais un schéma qui exécute du script (ticket 6c684154) --------

# L'écran de consentement navigue vers l'adresse rendue, dans l'origine d'Ossie-studio.
EXECUTABLE_REDIRECTS = [
    "javascript:fetch(`/api/session`).then(r=>r.text()).then(alert)//",
    "JavaScript:alert(1)",
    " javascript:alert(1)",
    "\tjavascript:alert(1)",
    "java\tscript:alert(1)",
    "javascript://https://claude.ai/%0aalert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "file:///etc/passwd",
    "blob:https://ossie.example.org/1b2c",
    "about:blank",
]
ALLOWED_REDIRECTS = [
    "https://claude.ai/api/mcp/auth_callback",
    "http://localhost:3118/callback",
    "http://127.0.0.1:53211/callback",
    "http://[::1]:53211/callback",
    # Application native de la liste fermée (décision de Gael, ticket 6c684154) : Cursor.
    "cursor://anysphere.cursor-mcp/oauth/callback",
    "CURSOR://Anysphere.Cursor-MCP/oauth/callback",
]


@pytest.mark.parametrize("uri", ALLOWED_REDIRECTS)
def test_adresse_de_retour_https_ou_boucle_locale_admise(uri: str) -> None:
    assert redirect_uri_allowed(uri)


@pytest.mark.parametrize(
    "uri",
    [
        *EXECUTABLE_REDIRECTS,
        # http hors de la boucle locale, y compris les noms qui lui ressemblent.
        "http://example.org/callback",
        "http://localhost.attaquant.example.org/callback",
        "http://127.0.0.1.attaquant.example.org/callback",
        "http://attaquant.example.org\\@localhost/callback",
        # Application native : seuls le schéma ET l'autorité de la liste fermée passent
        # (décision de Gael, ticket 6c684154). Autre autorité, schéma hors liste, sans
        # autorité, ou sous-domaine d'une autorité admise : refusés.
        "cursor://anysphere.cursor-retrieval/oauth/callback",
        "cursor://attaquant.example.org/oauth/callback",
        "cursor://anysphere.cursor-mcp.attaquant.example.org/oauth/callback",
        "cursor:anysphere.cursor-mcp/oauth/callback",
        "cursor:///oauth/callback",
        "vscode://vscode.github-authentication/did-authenticate",
        "vscode-insiders://vscode.github-authentication/did-authenticate",
        "windsurf://codeium.windsurf/oauth/callback",
        # Sans hôte, relative, vide.
        "https:alert(1)",
        "//attaquant.example.org/callback",
        "/oauth/consent",
        "",
    ],
)
def test_adresse_de_retour_hors_liste_refusee(uri: str) -> None:
    assert not redirect_uri_allowed(uri)


async def _register_raw(http: AsyncClient, redirect_uris: list[str]) -> Any:
    return await http.post(
        f"{BASE}/register",
        json={
            "client_name": "Claude",
            "redirect_uris": redirect_uris,
            "token_endpoint_auth_method": "none",
        },
    )


async def test_enregistrement_refuse_une_adresse_de_retour_executable(
    app: FastAPI, admin: AsyncClient
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        for uri in EXECUTABLE_REDIRECTS:
            response = await _register_raw(http, [uri])
            assert response.status_code == 400, uri
            assert response.json()["error"] == "invalid_redirect_uri", uri
        # Une seule adresse fautive suffit à refuser tout l'enregistrement.
        mixed = await _register_raw(http, [REDIRECT, "javascript:alert(1)"])
        assert mixed.status_code == 400 and mixed.json()["error"] == "invalid_redirect_uri"
        # Schéma natif admis, mais autorité hors de la liste fermée (ticket 6c684154).
        native = await _register_raw(http, ["cursor://anysphere.cursor-retrieval/oauth/callback"])
        assert native.status_code == 400 and native.json()["error"] == "invalid_redirect_uri"
        # Schéma natif hors liste parmi des adresses admises : tout l'enregistrement tombe.
        unknown = await _register_raw(
            http, [REDIRECT, "vscode://vscode.github-authentication/did-authenticate"]
        )
        assert unknown.status_code == 400 and unknown.json()["error"] == "invalid_redirect_uri"
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_clients") == 0


async def test_enregistrement_accepte_https_et_boucle_locale(
    app: FastAPI, admin: AsyncClient
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        for uri in ALLOWED_REDIRECTS:
            response = await _register_raw(http, [uri])
            assert response.status_code == 201, (uri, response.text)
            registered = response.json()["redirect_uris"]
            if uri.startswith("CURSOR://"):
                # Seul cas où l'adresse rendue diffère : schéma et hôte d'une URL non http
                # rangés en minuscules par le SDK ; la comparaison reste insensible à la casse.
                assert [u.lower() for u in registered] == [uri.lower()]
            else:
                assert registered == [uri]
        together = await _register_raw(http, ALLOWED_REDIRECTS)
        assert together.status_code == 201, together.text
    async with app.state.pool.acquire() as conn:
        registered = await conn.fetchval("SELECT count(*) FROM oauth_clients")
    assert registered == len(ALLOWED_REDIRECTS) + 1


async def test_enregistrement_aux_metadonnees_trop_grandes_refuse(
    app: FastAPI, admin: AsyncClient
) -> None:
    """Ticket 9685c84c : `/register` est public et la ligne `oauth_clients` gardait tout
    ce qui était reçu (près de 1 Mo par appel) ; un client réel tient en quelques Ko."""
    normal = {
        "client_name": "Claude Desktop",
        "redirect_uris": ALLOWED_REDIRECTS,
        "token_endpoint_auth_method": "none",
        "contacts": [f"equipe{i}@exemple.org" for i in range(5)],
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        accepted = await http.post(f"{BASE}/register", json=normal)
        assert accepted.status_code == 201, accepted.text
        for oversized in (
            {**normal, "client_name": "x" * 20_000},
            {**normal, "contacts": [f"c{i}@exemple.org" for i in range(2_000)]},
        ):
            refused = await http.post(f"{BASE}/register", json=oversized)
            assert refused.status_code == 400
            assert refused.json()["error"] == "invalid_client_metadata"
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_clients") == 1


async def _legacy_request(app: FastAPI, http: AsyncClient, redirect_uri: str) -> str:
    """Demande de consentement d'un client enregistré avant le contrôle des adresses."""
    info = OAuthClientInformationFull.model_validate(
        {
            "client_id": str(uuid.uuid4()),
            "client_name": "Claude",
            "redirect_uris": [redirect_uri],
            "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": "mcp",
        }
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO oauth_clients (client_id, client_name, metadata) VALUES ($1, $2, $3)",
            info.client_id,
            "Claude",
            info.model_dump(mode="json", exclude_none=True),
        )
    # Sans `redirect_uri` : l'unique adresse enregistrée est retenue.
    response = await http.get(
        f"{BASE}/authorize",
        params={
            "response_type": "code",
            "client_id": info.client_id,
            "code_challenge": _challenge(secrets.token_urlsafe(48)),
            "code_challenge_method": "S256",
            "state": "etat-1",
        },
    )
    assert response.status_code == 302, response.text
    return _query(response.headers["location"])["request"]


@pytest.mark.parametrize("action", ["approve", "deny"])
async def test_client_deja_en_base_avec_adresse_executable_jamais_rendue(
    app: FastAPI, admin: AsyncClient, capsys: pytest.CaptureFixture[str], action: str
) -> None:
    hostile = "javascript:fetch(`/api/session`).then(r=>r.text()).then(alert)//"
    lecture = await _profile_id(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        request_id = await _legacy_request(app, http, hostile)
    capsys.readouterr()

    response = await admin.post(
        f"/api/oauth/requests/{request_id}/{action}",
        json={"agent_profile_id": lecture} if action == "approve" else None,
    )

    assert response.status_code == 400, response.text
    assert response.json() == {"error": "oauth_redirect_uri_refused", "error_args": {}}
    async with app.state.pool.acquire() as conn:
        # Aucun code émis, et la demande est consommée.
        assert await conn.fetchval("SELECT count(*) FROM oauth_codes") == 0
        assert await conn.fetchval("SELECT count(*) FROM oauth_authorization_requests") == 0
    again = await admin.post(f"/api/oauth/requests/{request_id}/deny")
    assert again.status_code == 404 and again.json()["error"] == "oauth_request_not_found"
    refused = _events(capsys.readouterr().out, "oauth_redirect_uri_refused")
    assert len(refused) == 1 and refused[0]["author"] == ADMIN_EMAIL
    assert refused[0]["scheme"] == "javascript"


@pytest.mark.parametrize(("action", "param"), [("approve", "code"), ("deny", "error")])
async def test_client_cursor_de_la_liste_fermee_renvoye_vers_l_application(
    app: FastAPI, admin: AsyncClient, action: str, param: str
) -> None:
    # Décision de Gael, ticket 6c684154 : l'adresse native de Cursor est rendue à l'écran,
    # au clic sur « Autoriser » comme sur « Refuser ».
    native = "cursor://anysphere.cursor-mcp/oauth/callback"
    lecture = await _profile_id(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        request_id = await _legacy_request(app, http, native)
    response = await admin.post(
        f"/api/oauth/requests/{request_id}/{action}",
        json={"agent_profile_id": lecture} if action == "approve" else None,
    )
    assert response.status_code == 200, response.text
    assert response.json()["redirect_url"].startswith(f"{native}?{param}=")


async def test_codes_et_jetons_stockes_par_empreinte(app: FastAPI, admin: AsyncClient) -> None:
    tokens = await _connect(app, admin, await _profile_id(app))
    async with app.state.pool.acquire() as conn:
        stored = [r["token_hash"] for r in await conn.fetch("SELECT token_hash FROM oauth_tokens")]
        codes = [r["code_hash"] for r in await conn.fetch("SELECT code_hash FROM oauth_codes")]
    assert tokens["access_token"] not in stored and tokens["refresh_token"] not in stored
    assert hashlib.sha256(tokens["access_token"].encode()).hexdigest() in stored
    assert len(codes) == 1 and len(codes[0]) == 64


# --- Mes connexions agents : révoquer, changer de profil ------------------------------


async def test_revoquer_une_connexion_refuse_jeton_et_rafraichissement(
    app: FastAPI, admin: AsyncClient
) -> None:
    tokens = await _connect(app, admin, await _profile_id(app))
    mine = (await admin.get("/api/agent-connections")).json()["connections"]
    assert [(c["client"]["name"], c["agent_profile"]["name"], c["state"]) for c in mine] == [
        ("Claude (essai)", "Lecture", "active")
    ]

    revoked = await admin.post(f"/api/agent-connections/{mine[0]['id']}/revoke")
    assert revoked.json()["state"] == "revoked"
    assert (await _mcp_status(app, tokens["access_token"]))[0] == 401
    refresh = await _refresh(app, tokens["client_id"], tokens["refresh_token"])
    assert refresh.status_code == 400
    # Rejouable sans effet.
    assert (await admin.post(f"/api/agent-connections/{mine[0]['id']}/revoke")).status_code == 200


async def test_changer_le_profil_d_une_connexion_vaut_des_l_appel_suivant(
    app: FastAPI, admin: AsyncClient
) -> None:
    tokens = await _connect(app, admin, await _profile_id(app))
    connection_id = (await admin.get("/api/agent-connections")).json()["connections"][0]["id"]
    reperage = await _agent_profile(app, "Repérage", ["list_spaces"])

    changed = await admin.put(
        f"/api/agent-connections/{connection_id}/profile", json={"agent_profile_id": reperage}
    )
    assert changed.json()["agent_profile"]["name"] == "Repérage"
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_profiles SET primitives = '{}' WHERE id = $1", uuid.UUID(reperage)
        )
    assert await tool_names(app, tokens["access_token"]) == []

    empty = await _agent_profile(app, "Vide", [])
    refused = await admin.put(
        f"/api/agent-connections/{connection_id}/profile", json={"agent_profile_id": empty}
    )
    assert refused.status_code == 403 and refused.json()["error"] == "agent_profile_not_usable"


async def test_chacun_ses_connexions_l_administration_les_voit_toutes(
    app: FastAPI, admin: AsyncClient
) -> None:
    await _person(app, "ana@example.org", ["spaces:read"])
    await _person(app, "bob@example.org", ["spaces:read"])
    async with _as(app, "ana@example.org") as ana:
        await _connect(app, ana, await _profile_id(app))
        ana_connection = (await ana.get("/api/agent-connections")).json()["connections"][0]["id"]
        assert (await ana.get("/api/agent-connections/all")).status_code == 403
    async with _as(app, "bob@example.org") as bob:
        assert (await bob.get("/api/agent-connections")).json()["connections"] == []
        revoke = await bob.post(f"/api/agent-connections/{ana_connection}/revoke")
        assert revoke.status_code == 404
        assert (
            await bob.put(
                f"/api/agent-connections/{ana_connection}/profile",
                json={"agent_profile_id": await _profile_id(app)},
            )
        ).status_code == 404

    everyone = (await admin.get("/api/agent-connections/all")).json()["connections"]
    assert [c["user"] for c in everyone] == ["ana@example.org"]
    revoked = await admin.post(f"/api/agent-connections/{ana_connection}/revoke")
    assert revoked.status_code == 200 and revoked.json()["state"] == "revoked"


async def test_consentement_revocation_changement_journalises(
    app: FastAPI, admin: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    await _connect(app, admin, await _profile_id(app))
    connection_id = (await admin.get("/api/agent-connections")).json()["connections"][0]["id"]
    reperage = await _agent_profile(app, "Repérage", ["list_spaces"])
    await admin.put(
        f"/api/agent-connections/{connection_id}/profile", json={"agent_profile_id": reperage}
    )
    await admin.post(f"/api/agent-connections/{connection_id}/revoke")
    out = capsys.readouterr().out

    granted = _events(out, "oauth_consent_granted")
    assert len(granted) == 1 and granted[0]["author"] == ADMIN_EMAIL
    assert granted[0]["client_name"] == "Claude (essai)"
    changed = _events(out, "oauth_connection_profile_changed")
    assert len(changed) == 1 and changed[0]["agent_profile_id"] == reperage
    revoked = _events(out, "oauth_connection_revoked")
    assert len(revoked) == 1 and revoked[0]["author"] == ADMIN_EMAIL


# --- Retour après connexion -----------------------------------------------------------


def test_retour_apres_connexion_reste_dans_l_application() -> None:
    assert safe_next("/oauth/consent?request=abc") == "/oauth/consent?request=abc"
    for bad in ("", "https://evil.example.org", "//evil.example.org", "/\\evil", "/a\nb"):
        assert safe_next(bad) is None


# --- Ménage : connexions révoquées et données périmées ------------------------------


async def test_connexion_revoquee_supprimee_au_bout_de_24_heures(
    app: FastAPI, admin: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    from ossie_studio.app import _purge_once

    await _person(app, "ana@example.org", ["spaces:read"])
    await _person(app, "bob@example.org", ["spaces:read"])
    lecture = await _profile_id(app)
    await _connect(app, admin, lecture)  # active : reste
    async with _as(app, "ana@example.org") as ana:
        await _connect(app, ana, lecture)
    async with _as(app, "bob@example.org") as bob:
        await _connect(app, bob, lecture)
    # Une demande de connexion jamais consentie, expirée.
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        await _authorize(http)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE oauth_connections c SET revoked_at = now() - $2::interval "
            "FROM users u WHERE u.id = c.user_id AND u.email = $1",
            "ana@example.org",
            timedelta(hours=25),
        )
        await conn.execute(
            "UPDATE oauth_connections c SET revoked_at = now() - $2::interval "
            "FROM users u WHERE u.id = c.user_id AND u.email = $1",
            "bob@example.org",
            timedelta(hours=23),
        )
        await conn.execute("UPDATE oauth_authorization_requests SET expires_at = now()")
        await conn.execute("UPDATE oauth_codes SET expires_at = now() - interval '1 minute'")
    capsys.readouterr()

    await _purge_once(app)

    everyone = (await admin.get("/api/agent-connections/all")).json()["connections"]
    assert sorted(c["user"] for c in everyone) == sorted([ADMIN_EMAIL, "bob@example.org"])
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_authorization_requests") == 0
        assert await conn.fetchval("SELECT count(*) FROM oauth_codes") == 0
        # Les jetons de la connexion supprimée partent avec elle.
        orphans = await conn.fetchval(
            "SELECT count(*) FROM oauth_tokens t LEFT JOIN oauth_connections c "
            "ON c.id = t.connection_id WHERE c.id IS NULL"
        )
        assert orphans == 0
    purged = _events(capsys.readouterr().out, "oauth_purged")
    assert len(purged) == 1
    assert purged[0]["connections"] == 1 and purged[0]["requests"] == 1 and purged[0]["codes"] == 3


async def test_jetons_perimes_depuis_plus_de_24_heures_supprimes(
    app: FastAPI, admin: AsyncClient
) -> None:
    from ossie_studio.app import _purge_once

    tokens = await _connect(app, admin, await _profile_id(app))
    refreshed = await _refresh(app, tokens["client_id"], tokens["refresh_token"])
    assert refreshed.status_code == 200
    async with app.state.pool.acquire() as conn:
        # Les premiers jetons : l'accès a expiré il y a 2 jours, le rafraîchissement a été
        # tourné (révoqué) il y a 2 jours.
        await conn.execute(
            "UPDATE oauth_tokens SET expires_at = now() - interval '2 days' "
            "WHERE token_hash = $1",
            hashlib.sha256(tokens["access_token"].encode()).hexdigest(),
        )
        await conn.execute(
            "UPDATE oauth_tokens SET revoked_at = now() - interval '2 days' "
            "WHERE token_hash = $1",
            hashlib.sha256(tokens["refresh_token"].encode()).hexdigest(),
        )
        before = await conn.fetchval("SELECT count(*) FROM oauth_tokens")

    await _purge_once(app)

    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM oauth_tokens") == before - 2
    # Les jetons en cours continuent de servir.
    assert (await _mcp_status(app, refreshed.json()["access_token"]))[0] == 200


async def _age_client(app: FastAPI, client_id: str, days: int) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE oauth_clients SET created_at = now() - $2::interval WHERE client_id = $1",
            client_id,
            timedelta(days=days),
        )


async def test_client_jamais_connecte_purge_au_bout_de_30_jours(
    app: FastAPI, admin: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """Décision de Gael, ticket 9685c84c : un client enregistré qui n'a jamais abouti à une
    connexion est supprimé au bout de 30 jours ; un client qui a déjà abouti à une connexion
    est gardé, même quand cette connexion a été révoquée puis purgée (il peut revenir avec
    son `client_id`). Une demande d'autorisation en cours garde aussi le client."""
    from ossie_studio.app import _purge_once

    lecture = await _profile_id(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        old_unused = await _register(http)
        young_unused = await _register(http)
        pending = (await _authorize(http)).client_id
    active = (await _connect(app, admin, lecture))["client_id"]
    await _person(app, "ana@example.org", ["spaces:read"])
    async with _as(app, "ana@example.org") as ana:
        revoked = (await _connect(app, ana, lecture))["client_id"]
    for client_id, days in (
        (old_unused, 31),
        (young_unused, 29),
        (pending, 31),
        (active, 90),
        (revoked, 90),
    ):
        await _age_client(app, client_id, days)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE oauth_connections SET revoked_at = now() - interval '25 hours' "
            "WHERE client_id = $1",
            revoked,
        )
    capsys.readouterr()

    await _purge_once(app)
    await _purge_once(app)  # la connexion révoquée est partie au premier passage

    async with app.state.pool.acquire() as conn:
        left = {r["client_id"] for r in await conn.fetch("SELECT client_id FROM oauth_clients")}
        gone = await conn.fetchval(
            "SELECT count(*) FROM oauth_connections WHERE client_id = $1", revoked
        )
        still_active = await conn.fetchval(
            "SELECT count(*) FROM oauth_connections WHERE client_id = $1 AND revoked_at IS NULL",
            active,
        )
    assert gone == 0 and still_active == 1
    assert old_unused not in left
    assert {young_unused, pending, active, revoked} <= left
    purged = _events(capsys.readouterr().out, "oauth_purged")
    assert sum(event.get("clients", 0) for event in purged) == 1


async def test_client_d_avant_le_suivi_des_connexions_jamais_purge(
    app: FastAPI, admin: AsyncClient
) -> None:
    """Ticket 9685c84c, lecture prudente : un client enregistré avant la migration 0100 dont la
    connexion a déjà été purgée est indiscernable d'un client jamais utilisé (marque inconnue,
    nulle) ; il n'est pas supprimé, une suppression étant irréversible."""
    from ossie_studio.oauth.service import db_purge_oauth

    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        unknown = await _register(http)
    await _age_client(app, unknown, 365)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE oauth_clients SET ever_connected = NULL WHERE client_id = $1", unknown
        )
        counts = await db_purge_oauth(conn)
        kept = await conn.fetchval(
            "SELECT count(*) FROM oauth_clients WHERE client_id = $1", unknown
        )
    assert counts["clients"] == 0 and kept == 1


async def test_connexion_aboutie_marque_le_client(app: FastAPI, admin: AsyncClient) -> None:
    """Ticket 9685c84c : la marque est posée à l'échange du code (connexion aboutie), jamais
    à l'enregistrement ni à la simple demande d'autorisation."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE) as http:
        asked = (await _authorize(http)).client_id
    connected = (await _connect(app, admin, await _profile_id(app)))["client_id"]
    async with app.state.pool.acquire() as conn:
        marks = {
            r["client_id"]: r["ever_connected"]
            for r in await conn.fetch("SELECT client_id, ever_connected FROM oauth_clients")
        }
    assert marks[asked] is False
    assert marks[connected] is True
