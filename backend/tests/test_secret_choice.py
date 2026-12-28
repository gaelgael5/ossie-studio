"""Le choix d'un secret, sans partage ni cibles (ticket b8e6820c).

Trois sortes de secrets : celui d'une personne, qu'elle seule choisit ; celui d'une
connexion d'espace, que personne ne choisit pour un autre objet ; celui de l'application,
que seul l'administrateur de l'instance choisit. Plus aucun secret ne se partage, et les
cibles autorisées (faille H4, migration 0140) ont disparu : un secret ne part que vers
l'adresse de l'objet qui le contient.

Les attaques de la faille H4 restent éprouvées ici avec le nouveau modèle. Mallory, qui
peut créer des connexions, choisit le jeton de la forge de l'administrateur et une adresse
à elle ; ou le mot de passe d'une base de l'administrateur ; ou le jeton MCP de
l'administrateur sur un autre MCP du catalogue. Chaque fois, le secret répond comme un slug
inconnu, et rien ne part.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, MockTransport

from ossie_studio.databases.base import DbIdentity
from ossie_studio.databases.postgres import PostgresEngine
from ossie_studio.models import User
from ossie_studio.secretstore.access import (
    db_application_choices,
    db_application_secret,
    db_list_selectable_secrets,
    db_usable_secret,
    secret_actor,
)
from ossie_studio.secretstore.destinations import host_destination, http_destination
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchrow, db_fetchval, login
from tests.fake_mcp import GOOD_TOKEN as MCP_TOKEN
from tests.fake_mcp import FakeNet, fake_net
from tests.space_connection_helpers import add_space_forge, insert_bare_space, insert_space

PASSWORD = "motdepasse-solide"
JETON = "ghp_jeton-de-la-forge-de-l-equipe"
MOT_DE_PASSE = "mot-de-passe-de-la-base-de-l-equipe"
FORGE = "https://forge.example.com"
ATTAQUANT = "https://attacker.example"
# Ticket 88bc0595 : une connexion personnelle se déclare dans un espace où l'on déclare des
# sources ; chacun en a le droit ici, pour que seul le choix du secret le retienne.
WRITER = ("connections:read", "connections:write", "sources:declare")
SPACE = uuid.UUID("00000000-0000-4000-8000-00000000a008")

Join = Callable[..., Awaitable[AsyncClient]]


@pytest.fixture
async def admin(client: AsyncClient, app: FastAPI) -> AsyncClient:
    await bootstrap_admin(client)
    async with app.state.pool.acquire() as conn:
        await insert_bare_space(conn, "Librairie", space_id=SPACE)
    return client


@pytest.fixture
async def join(app: FastAPI) -> AsyncIterator[Join]:
    """Ouvre la session d'une personne, avec les capacités de `caps`."""
    opened: list[AsyncClient] = []

    async def _join(email: str, caps: Sequence[str] = ()) -> AsyncClient:
        await create_plain_user(app, email, PASSWORD)
        if caps:
            async with app.state.pool.acquire() as conn:
                profile = await conn.fetchval(
                    "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
                    email,
                    list(caps),
                )
                await conn.execute(
                    "UPDATE users SET profile_id = $2 WHERE email = $1", email, profile
                )
        http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        opened.append(http)
        await login(http, email, PASSWORD)
        return http

    yield _join
    for http in opened:
        await http.aclose()


@pytest.fixture
def forges(app: FastAPI) -> list[tuple[str, str | None]]:
    """Toutes les forges du monde répondent comme GitHub Enterprise ; chaque requête est
    notée (hôte, en-tête `Authorization`)."""
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers.get("Authorization")))
        if request.url.path.endswith("/user"):
            return httpx.Response(200, json={"login": f"compte-{request.url.host}"})
        return httpx.Response(200, json=[])

    app.state.http_client_factory = lambda: AsyncClient(transport=MockTransport(handler))
    return seen


async def _admin_secret(admin: AsyncClient, slug: str, category: str, value: str) -> None:
    created = await admin.post(
        "/api/secrets",
        json={"slug": slug, "label": f"Secret {slug}", "category": category, "value": value},
    )
    assert created.status_code == 201, created.text


async def _connect(http: AsyncClient, url: str, secret: str, label: str = "Forge") -> Any:
    return await http.post(
        "/api/connections",
        json={
            "label": label,
            "forge": "github",
            "url": url,
            "secret_slug": secret,
            "space_id": str(SPACE),
        },
    )


def _unknown(response: Any, slug: str) -> None:
    """La réponse d'un secret qu'on ne peut pas choisir : celle d'un slug inconnu."""
    assert response.status_code == 400, response.text
    assert response.json() == {
        "error": "connection_secret_invalid",
        "error_args": {"slug": slug},
    }


def _sent_to(seen: list[tuple[str, str | None]], host: str) -> list[str | None]:
    return [authorization for seen_host, authorization in seen if seen_host == host]


async def _user(app: FastAPI, email: str) -> User:
    row = await db_fetchrow(app, "SELECT * FROM users WHERE email = $1", email)
    assert row is not None
    return User.from_row(row)


async def _admin_user(app: FastAPI) -> User:
    email = await db_fetchval(app, "SELECT email FROM users WHERE is_bootstrap")
    return await _user(app, str(email))


# --- La destination d'un secret de connexion ----------------------------------------------


def test_une_destination_http_est_l_origine_de_l_adresse() -> None:
    """La destination sert à exiger de nouveau le secret quand l'adresse d'une connexion
    d'espace change d'hôte (`secret_required_new_address`)."""
    assert http_destination("HTTPS://Forge.Example.COM:443/api/v3/") == FORGE
    assert http_destination("https://forge.example.com:8443/x") == f"{FORGE}:8443"
    assert http_destination("http://forge.example.com:80") == "http://forge.example.com"
    assert http_destination("https://user:mdp@forge.example.com/") == FORGE
    assert http_destination("https://[2001:db8::1]:8443/") == "https://[2001:db8::1]:8443"
    for refused in ("ftp://forge.example.com", "forge.example.com", "https://", "", None):
        assert http_destination(refused) is None


def test_une_destination_de_base_est_hote_port() -> None:
    assert host_destination("DB.example.org", 5432) == "db.example.org:5432"
    assert host_destination("192.0.2.10", "1433") == "192.0.2.10:1433"
    assert host_destination("2001:db8::1", 5432) == "[2001:db8::1]:5432"
    for host, port in (("db.example.org", 0), ("db.example.org", 99999), ("a b", 1), ("", 1)):
        assert host_destination(host, port) is None


# --- Le partage et les cibles n'existent plus ----------------------------------------------


async def test_ni_partage_ni_cibles_dans_le_coffre(admin: AsyncClient, join: Join) -> None:
    """Critère 2 : les routes du partage et des cibles n'existent plus, pour personne ; la
    liste des secrets ne parle plus ni de partage, ni de cibles, ni d'imports qui citent."""
    await _admin_secret(admin, "forge-commune", "github", JETON)
    delegue = await join("delegue@example.org", ("secrets:read", "secrets:write"))
    for http in (admin, delegue):
        for path, body in (
            ("/api/secrets/forge-commune/shared", {"shared": True}),
            ("/api/secrets/forge-commune/targets", {"targets": [ATTAQUANT]}),
        ):
            answer = await http.put(path, json=body)
            assert answer.status_code in (404, 405), (path, answer.text)
    listed = (await admin.get("/api/secrets")).json()["secrets"]
    assert [set(row) for row in listed] == [{"slug", "label", "category", "updated_at", "used_by"}]


# --- Connexions de forge ------------------------------------------------------------------


async def test_le_jeton_de_l_administrateur_n_est_choisi_par_personne_d_autre(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]]
) -> None:
    """L'attaque de la faille H4 : Mallory choisit le jeton de l'administrateur et une
    forge à elle. Le jeton répond comme un slug inconnu ; rien ne part, rien n'est créé.
    Vers la forge de l'équipe non plus."""
    await _admin_secret(admin, "forge-commune", "github", JETON)
    mallory = await join("mallory@example.org", WRITER)

    for url in (f"{ATTAQUANT}/", FORGE):
        _unknown(await _connect(mallory, url, "forge-commune"), "forge-commune")
    assert forges == []
    personal = "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL"
    assert await db_fetchval(admin_app(admin), personal) == 0
    # L'administrateur de l'instance, lui, le choisit.
    assert (await _connect(admin, FORGE, "forge-commune")).status_code == 201
    assert _sent_to(forges, "forge.example.com") == [f"Bearer {JETON}"]


def admin_app(http: AsyncClient) -> FastAPI:
    transport = http._transport
    assert isinstance(transport, ASGITransport)
    app = transport.app
    assert isinstance(app, FastAPI)
    return app


async def test_changer_l_adresse_n_emporte_pas_le_secret_de_l_administrateur(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]]
) -> None:
    """Une connexion de Mallory qui citait le jeton de l'administrateur (partagé avant la
    migration 0145) ne peut pas partir vers son hôte : la modification d'adresse exige de
    pouvoir choisir le secret en place (ticket 381fa462)."""
    app = admin_app(admin)
    await _admin_secret(admin, "forge-commune", "github", JETON)
    mallory = await join("mallory@example.org", WRITER)
    cid = await db_fetchval(
        app,
        "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status, "
        "owner_id) VALUES ('Forge', 'forge', 'github', $1, 'forge-commune', 'mallory', "
        "'valid', (SELECT id FROM users WHERE email = 'mallory@example.org')) RETURNING id",
        FORGE,
    )
    moved = await mallory.put(
        f"/api/connections/{cid}",
        json={"label": "Forge", "url": ATTAQUANT, "secret_slug": "forge-commune"},
    )
    _unknown(moved, "forge-commune")
    assert forges == []
    assert await db_fetchval(app, "SELECT url FROM connections WHERE id = $1", cid) == FORGE


async def test_le_secret_d_une_personne_part_ou_elle_veut(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]]
) -> None:
    """Critère 4 : le secret d'une personne, elle seule le choisit, pour ses connexions
    personnelles, vers la forge de son choix. Ni l'administrateur ni une autre personne ne
    le choisissent."""
    mallory = await join("mallory@example.org", WRITER)
    bob = await join("bob@example.org", WRITER)
    mine = await mallory.post(
        "/api/me/secrets",
        json={"slug": "mon-jeton", "label": "Mon jeton", "category": "github", "value": JETON},
    )
    assert mine.status_code == 201, mine.text
    assert (await _connect(mallory, ATTAQUANT, "mon-jeton")).status_code == 201
    for other in (bob, admin):
        _unknown(await _connect(other, FORGE, "mon-jeton", "Autre"), "mon-jeton")
    assert _sent_to(forges, "forge.example.com") == []


# --- Connexions de base -----------------------------------------------------------------


async def test_le_mot_de_passe_d_une_base_de_l_administrateur_n_est_choisi_par_personne(
    admin: AsyncClient, join: Join, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mallory choisit le mot de passe d'une base de l'administrateur et l'hôte d'une
    machine à elle : refusé comme un slug inconnu, le moteur n'est même pas appelé."""
    sent: list[tuple[str, str]] = []

    async def verify(_self: Any, params: dict[str, str], secret_value: str) -> DbIdentity:
        sent.append((f"{params.get('host')}:{params.get('port')}", secret_value))
        return DbIdentity(username="lecteur", server_version="16")

    monkeypatch.setattr(PostgresEngine, "verify", verify)
    await _admin_secret(admin, "base-commune", "postgres", MOT_DE_PASSE)
    mallory = await join("mallory@example.org", WRITER)

    def body(host: str) -> dict[str, Any]:
        params = {"host": host, "port": "5432", "database": "boutique", "username": "lecteur"}
        return {"label": "Boutique", "engine": "postgres", "params": params} | {
            "secret_slug": "base-commune",
            "space_id": str(SPACE),
        }

    for host in ("192.0.2.66", "192.0.2.10"):
        refused = await mallory.post("/api/db-connections", json=body(host))
        assert (refused.status_code, refused.json()["error"]) == (
            400,
            "db_connection_secret_invalid",
        )
    assert sent == []
    created = await admin.post("/api/db-connections", json=body("192.0.2.10"))
    assert created.status_code == 201, created.text
    assert sent == [("192.0.2.10:5432", MOT_DE_PASSE)]


# --- Jeton d'un serveur MCP ----------------------------------------------------------------


@pytest.fixture
async def net(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeNet]:
    async with fake_net(monkeypatch) as installed:
        yield installed


async def test_le_jeton_mcp_de_l_administrateur_n_est_branche_par_personne_d_autre(
    admin: AsyncClient, join: Join, net: FakeNet
) -> None:
    """Le jeton MCP de l'administrateur, branché par Mallory sur un autre MCP du
    catalogue : refusé, sur ce MCP comme sur celui de l'équipe, et le jeton ne part pas.
    Son propre jeton, Mallory le branche."""
    team = await net.add_mcp("mcp.example.com")
    other = await net.add_mcp("attacker.example")
    servers = []
    for label, url in (("Équipe", "https://mcp.example.com/mcp"), ("Autre", f"{ATTAQUANT}/mcp")):
        added = await admin.post("/api/admin/companion-mcp", json={"label": label, "url": url})
        assert added.status_code == 201, added.text
        servers.append(added.json()["id"])
    await _admin_secret(admin, "mcp-commun", "mcp_token", MCP_TOKEN)
    mallory = await join("mallory@example.org")

    for server in servers:
        chosen = await mallory.put(
            f"/api/me/companion-mcp/servers/{server}/access", json={"secret_slug": "mcp-commun"}
        )
        assert (chosen.status_code, chosen.json()["error"]) == (
            400,
            "companion_mcp_secret_unavailable",
        )
    assert f"Bearer {MCP_TOKEN}" not in team.tokens_seen
    assert f"Bearer {MCP_TOKEN}" not in other.tokens_seen

    mine = await mallory.post(
        "/api/me/secrets",
        json={"slug": "mon-mcp", "label": "Mon MCP", "category": "mcp_token", "value": MCP_TOKEN},
    )
    assert mine.status_code == 201, mine.text
    ok = await mallory.put(
        f"/api/me/companion-mcp/servers/{servers[0]}/access", json={"secret_slug": "mon-mcp"}
    )
    assert ok.status_code == 200, ok.text
    assert f"Bearer {MCP_TOKEN}" in team.tokens_seen
    assert f"Bearer {MCP_TOKEN}" not in other.tokens_seen


# --- Objet de l'application : réglage d'un compagnon ---------------------------------------


async def test_le_secret_d_un_objet_de_l_application_n_est_choisi_que_par_l_administrateur(
    admin: AsyncClient, join: Join
) -> None:
    """Le secret d'application OAuth du compagnon Copilot : qui règle les compagnons sans
    être administrateur de l'instance ne le choisit pas (il n'est pas enregistré) ;
    l'administrateur, oui."""
    await _admin_secret(admin, "app-oauth", "github_oauth", "secret-de-l-application")
    lea = await join("lea@example.org", ("companions:read", "companions:write"))
    body = {"client_id": "Iv1.abc", "secret_slug": "app-oauth"}
    url = "/api/admin/companions/github-copilot/settings"

    def copilot(answer: Any) -> Any:
        return next(c for c in answer.json()["companions"] if c["id"] == "github-copilot")

    refused = await lea.put(url, json=body)
    assert refused.status_code == 200, refused.text
    assert copilot(refused)["secret_slug"] is None
    saved = await admin.put(url, json=body)
    assert copilot(saved)["secret_slug"] == "app-oauth"


# --- Le secret d'une connexion d'espace n'est choisi par aucun autre objet -----------------


async def test_le_secret_d_une_connexion_d_espace_n_est_choisi_par_aucun_objet(
    admin: AsyncClient, join: Join, app: FastAPI, forges: list[tuple[str, str | None]]
) -> None:
    """Critère 5 : ni pour une connexion personnelle, ni pour un objet de l'application,
    ni pour un usage fait au nom d'une personne, pas même par l'administrateur de
    l'instance."""
    await _admin_secret(admin, "depot", "github", JETON)
    assert (await _connect(admin, FORGE, "depot", "Dépôt")).status_code == 201
    async with app.state.pool.acquire() as conn:
        like = await conn.fetchval("SELECT id FROM connections WHERE secret_slug = 'depot'")
        space = await insert_space(conn, name="romans", like=like, repo_url=f"{FORGE}/acme/romans")
    connection = await add_space_forge(app, space, slug="forge-espace", url=FORGE, token=JETON)
    slug = connection.secret_slug
    mallory = await join("mallory@example.org", WRITER)
    forges.clear()

    for http in (admin, mallory):
        _unknown(await _connect(http, ATTAQUANT, slug, "Vol"), slug)
        assert slug not in (await http.get("/api/me/secrets/choices")).text
    assert forges == []

    admin_user = await _admin_user(app)
    async with app.state.pool.acquire() as conn:
        actor = await secret_actor(conn, admin_user)
        assert actor.admin
        assert await db_usable_secret(conn, actor, slug) is None
        assert await db_application_secret(conn, admin_user, slug) is None
        for personal in (True, False):
            listed = await db_list_selectable_secrets(conn, actor, "github", personal=personal)
            assert slug not in [s.slug for s in listed]
        choices = await db_application_choices(conn, admin_user, "github")
        assert slug not in [c["slug"] for c in choices]
        row = await conn.fetchrow("SELECT owner_id, space_id FROM secrets WHERE slug = $1", slug)
    assert row is not None and (row["owner_id"], row["space_id"]) == (None, space)


async def test_un_delegue_des_secrets_ne_choisit_aucun_secret(
    admin: AsyncClient, join: Join, app: FastAPI
) -> None:
    """Critère 3, au niveau de la règle : `secrets:read` / `secrets:write` gèrent le coffre,
    sans donner le choix d'un secret de l'application (faille H11). Les routes sont
    éprouvées dans `test_secret_delegates.py`."""
    await _admin_secret(admin, "commun", "github", JETON)
    await join("delegue@example.org", ("secrets:read", "secrets:write", *WRITER))
    delegue = await _user(app, "delegue@example.org")
    async with app.state.pool.acquire() as conn:
        actor = await secret_actor(conn, delegue)
        assert (actor.admin, actor.admin_write) == (False, True)
        assert await db_usable_secret(conn, actor, "commun") is None
        assert await db_application_secret(conn, delegue, "commun") is None
        for personal in (True, False):
            assert await db_list_selectable_secrets(conn, actor, personal=personal) == []
        assert await db_application_choices(conn, delegue, "github") == []
