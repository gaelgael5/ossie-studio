"""Faille H4 : un secret partagé ne part que vers ses cibles autorisées (migration 0140).

L'attaque : l'administrateur partage le jeton de la forge de l'équipe pour que chacun puisse
y brancher une connexion. Mallory, qui peut créer des connexions, en crée une vers
`https://attacker.example` en choisissant ce secret ; la vérification de la connexion lui
envoie le jeton en `Authorization`. Même chose avec le mot de passe partagé d'une base, ou
le jeton partagé d'un serveur MCP branché sur un autre MCP du catalogue.

La règle (`secretstore/targets.py`) : l'administrateur des secrets lie un secret partagé à
ses cibles (origine http(s), ou `hôte:port` d'une base) ; il n'est choisi, puis envoyé,
que vers l'une d'elles — au choix comme à chaque envoi. Le secret d'une personne reste
utilisable par elle seule, où elle veut. Les imports par API sont éprouvés dans
`test_import_rest.py`.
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
from ossie_studio.secretstore.targets import http_target, parse_target
from ossie_studio.secretstore.usage_targets import db_settle_secret_targets
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchval, login
from tests.fake_mcp import GOOD_TOKEN as MCP_TOKEN
from tests.fake_mcp import FakeNet, fake_net

PASSWORD = "motdepasse-solide"
JETON = "ghp_jeton-de-la-forge-de-l-equipe"
MOT_DE_PASSE = "mot-de-passe-de-la-base-partagee"
FORGE = "https://forge.example.com"
ATTAQUANT = "https://attacker.example"
WRITER = ("connections:read", "connections:write")

Join = Callable[..., Awaitable[AsyncClient]]


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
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
    notée (hôte, en-tête `Authorization`). Le compte rendu dépend de l'hôte : deux
    connexions d'une même personne vers deux forges ne se confondent pas."""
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


async def _share(admin: AsyncClient, slug: str, shared: bool = True) -> dict[str, Any]:
    changed = await admin.put(f"/api/secrets/{slug}/shared", json={"shared": shared})
    assert changed.status_code == 200, changed.text
    body: dict[str, Any] = changed.json()
    return body


async def _targets(admin: AsyncClient, slug: str, targets: list[str]) -> dict[str, Any]:
    changed = await admin.put(f"/api/secrets/{slug}/targets", json={"targets": targets})
    assert changed.status_code == 200, changed.text
    body: dict[str, Any] = changed.json()
    return body


async def _connect(http: AsyncClient, url: str, secret: str, label: str = "Forge") -> Any:
    return await http.post(
        "/api/connections",
        json={"label": label, "forge": "github", "url": url, "secret_slug": secret},
    )


def _refusal(response: Any, secret: str, target: str) -> None:
    assert response.status_code == 409, response.text
    assert response.json() == {
        "error": "secret_target_not_allowed",
        "error_args": {"secret": secret, "target": target},
    }


def _sent_to(seen: list[tuple[str, str | None]], host: str) -> list[str | None]:
    return [authorization for seen_host, authorization in seen if seen_host == host]


# --- La forme d'une cible ---------------------------------------------------------------


def test_une_cible_http_est_l_origine_de_l_adresse() -> None:
    assert http_target("HTTPS://Forge.Example.COM:443/api/v3/") == FORGE
    assert http_target("https://forge.example.com:8443/x") == "https://forge.example.com:8443"
    assert http_target("http://forge.example.com:80") == "http://forge.example.com"
    assert http_target("https://user:mdp@forge.example.com/") == FORGE
    assert http_target("https://[2001:db8::1]:8443/") == "https://[2001:db8::1]:8443"
    # Rien qui ne soit une adresse http(s) avec un hôte : le secret partagé y est refusé.
    for refused in ("ftp://forge.example.com", "forge.example.com", "https://", "", None):
        assert http_target(refused) is None


def test_une_cible_saisie_est_une_origine_ou_hote_port() -> None:
    assert parse_target(" https://Forge.example.com/chemin ") == FORGE
    assert parse_target("DB.example.org:5432") == "db.example.org:5432"
    assert parse_target("192.0.2.10:1433") == "192.0.2.10:1433"
    for refused in ("db.example.org", "db.example.org:0", "db.example.org:99999", "a b:1", "x"):
        assert parse_target(refused) is None


# --- Connexions de forge ------------------------------------------------------------------


async def test_secret_partage_sans_cible_n_est_envoye_a_aucune_forge_choisie(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]]
) -> None:
    """L'attaque : Mallory choisit le jeton partagé et une forge à elle. Le jeton ne part
    pas, et le refus dit pourquoi. Tant que l'administrateur n'a posé aucune cible, le
    secret partagé ne part nulle part."""
    await _admin_secret(admin, "forge-commune", "github", JETON)
    await _share(admin, "forge-commune")
    mallory = await join("mallory@example.org", WRITER)

    refused = await _connect(mallory, f"{ATTAQUANT}/", "forge-commune")
    _refusal(refused, "forge-commune", ATTAQUANT)
    assert _sent_to(forges, "attacker.example") == []
    assert await db_fetchval(admin_app(admin), "SELECT count(*) FROM connections") == 0


def admin_app(http: AsyncClient) -> FastAPI:
    transport = http._transport
    assert isinstance(transport, ASGITransport)
    app = transport.app
    assert isinstance(app, FastAPI)
    return app


async def test_secret_partage_lie_a_sa_forge_ne_part_que_vers_elle(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]]
) -> None:
    """Lié à la forge de l'équipe : Mallory y branche sa connexion ; vers son hôte à elle,
    refus nommé et rien ne part. L'administrateur est soumis à la même liste."""
    await _admin_secret(admin, "forge-commune", "github", JETON)
    await _share(admin, "forge-commune")
    shown = await _targets(admin, "forge-commune", ["https://Forge.example.com:443/api"])
    assert shown["allowed_targets"] == [FORGE]
    mallory = await join("mallory@example.org", WRITER)

    for http in (mallory, admin):
        _refusal(await _connect(http, ATTAQUANT, "forge-commune"), "forge-commune", ATTAQUANT)
    assert _sent_to(forges, "attacker.example") == []

    created = await _connect(mallory, FORGE, "forge-commune")
    assert created.status_code == 201, created.text
    assert _sent_to(forges, "forge.example.com") == [f"Bearer {JETON}"]


async def test_changer_l_adresse_d_une_connexion_n_emporte_pas_le_secret_partage(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]]
) -> None:
    """La connexion de Mallory, réglée vers la forge permise, ne peut pas ensuite partir
    vers son hôte : ni par la modification de la connexion, ni par une adresse changée en
    base (contrôle à l'envoi), ni après le retrait de la cible par l'administrateur."""
    app = admin_app(admin)
    await _admin_secret(admin, "forge-commune", "github", JETON)
    await _share(admin, "forge-commune")
    await _targets(admin, "forge-commune", [FORGE])
    mallory = await join("mallory@example.org", WRITER)
    created = await _connect(mallory, FORGE, "forge-commune")
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    moved = await mallory.put(
        f"/api/connections/{cid}",
        json={"label": "Forge", "url": ATTAQUANT, "secret_slug": "forge-commune"},
    )
    _refusal(moved, "forge-commune", ATTAQUANT)

    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE connections SET url = $1 WHERE id = $2", ATTAQUANT, uuid.UUID(cid)
        )
    for answer in (
        await mallory.post(f"/api/connections/{cid}/test"),
        await mallory.get(f"/api/connections/{cid}/repositories"),
        await mallory.get(f"/api/connections/{cid}/branches", params={"repo": "a/b"}),
    ):
        _refusal(answer, "forge-commune", ATTAQUANT)
    assert _sent_to(forges, "attacker.example") == []

    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE connections SET url = $1 WHERE id = $2", FORGE, uuid.UUID(cid))
    assert (await mallory.post(f"/api/connections/{cid}/test")).status_code == 200
    await _targets(admin, "forge-commune", [])
    _refusal(await mallory.post(f"/api/connections/{cid}/test"), "forge-commune", FORGE)


async def test_le_secret_d_une_personne_part_ou_elle_veut(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]]
) -> None:
    """Rien ne change pour le secret d'une personne : elle seule le choisit, et l'envoie
    vers la forge de son choix. Un secret de l'administrateur non partagé non plus."""
    mallory = await join("mallory@example.org", WRITER)
    mine = await mallory.post(
        "/api/me/secrets",
        json={"slug": "mon-jeton", "label": "Mon jeton", "category": "github", "value": JETON},
    )
    assert mine.status_code == 201, mine.text
    assert (await _connect(mallory, ATTAQUANT, "mon-jeton")).status_code == 201
    await _admin_secret(admin, "reserve", "github", JETON)
    assert (await _connect(admin, ATTAQUANT, "reserve")).status_code == 201


# --- Connexions de base -----------------------------------------------------------------


async def test_mot_de_passe_partage_d_une_base_ne_part_que_vers_son_hote(
    admin: AsyncClient, join: Join, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mallory choisit le mot de passe partagé d'une base et saisit l'hôte d'une machine à
    elle : le moteur n'est même pas appelé. Vers l'hôte et le port permis, oui."""
    sent: list[tuple[str, str]] = []

    async def verify(_self: Any, params: dict[str, str], secret_value: str) -> DbIdentity:
        sent.append((f"{params.get('host')}:{params.get('port')}", secret_value))
        return DbIdentity(username="lecteur", server_version="16")

    monkeypatch.setattr(PostgresEngine, "verify", verify)
    await _admin_secret(admin, "base-commune", "postgres", MOT_DE_PASSE)
    await _share(admin, "base-commune")
    mallory = await join("mallory@example.org", WRITER)

    def body(host: str, port: str = "5432") -> dict[str, Any]:
        params = {"host": host, "port": port, "database": "boutique", "username": "lecteur"}
        return {"label": "Boutique", "engine": "postgres", "params": params} | {
            "secret_slug": "base-commune"
        }

    refused = await mallory.post("/api/db-connections", json=body("192.0.2.66"))
    _refusal(refused, "base-commune", "192.0.2.66:5432")
    assert sent == []

    await _targets(admin, "base-commune", ["192.0.2.10:5432"])
    _refusal(
        await mallory.post("/api/db-connections", json=body("192.0.2.10", "6543")),
        "base-commune",
        "192.0.2.10:6543",
    )
    assert sent == []
    created = await mallory.post("/api/db-connections", json=body("192.0.2.10", ""))
    assert created.status_code == 201, created.text
    assert sent == [("192.0.2.10:", MOT_DE_PASSE)]

    # À l'envoi aussi : l'hôte changé en base, la vérification refuse avant le moteur.
    cid = created.json()["id"]
    async with admin_app(admin).state.pool.acquire() as conn:
        await conn.execute(
            'UPDATE db_connections SET params = params || \'{"host": "192.0.2.66"}\'::jsonb '
            "WHERE id = $1",
            uuid.UUID(cid),
        )
    tested = await mallory.post(f"/api/db-connections/{cid}/test")
    _refusal(tested, "base-commune", "192.0.2.66:5432")
    assert len(sent) == 1


# --- Jeton partagé d'un serveur MCP --------------------------------------------------------


@pytest.fixture
async def net(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeNet]:
    async with fake_net(monkeypatch) as installed:
        yield installed


async def test_jeton_mcp_partage_ne_se_branche_que_sur_son_serveur(
    admin: AsyncClient, join: Join, net: FakeNet
) -> None:
    """Le jeton partagé du MCP de l'équipe, branché par Mallory sur un autre MCP du
    catalogue (le sien, validé par mégarde) : refusé, le jeton ne lui est pas envoyé."""
    team = await net.add_mcp("mcp.example.com")
    other = await net.add_mcp("attacker.example")
    servers = []
    for label, url in (("Équipe", "https://mcp.example.com/mcp"), ("Autre", f"{ATTAQUANT}/mcp")):
        added = await admin.post("/api/admin/companion-mcp", json={"label": label, "url": url})
        assert added.status_code == 201, added.text
        servers.append(added.json()["id"])
    await _admin_secret(admin, "mcp-commun", "mcp_token", MCP_TOKEN)
    await _share(admin, "mcp-commun")
    mallory = await join("mallory@example.org")

    chosen = await mallory.put(
        f"/api/me/companion-mcp/servers/{servers[1]}/access", json={"secret_slug": "mcp-commun"}
    )
    _refusal(chosen, "mcp-commun", ATTAQUANT)
    assert f"Bearer {MCP_TOKEN}" not in other.tokens_seen

    await _targets(admin, "mcp-commun", ["https://mcp.example.com"])
    _refusal(
        await mallory.put(
            f"/api/me/companion-mcp/servers/{servers[1]}/access",
            json={"secret_slug": "mcp-commun"},
        ),
        "mcp-commun",
        ATTAQUANT,
    )
    ok = await mallory.put(
        f"/api/me/companion-mcp/servers/{servers[0]}/access", json={"secret_slug": "mcp-commun"}
    )
    assert ok.status_code == 200, ok.text
    assert f"Bearer {MCP_TOKEN}" in team.tokens_seen
    assert f"Bearer {MCP_TOKEN}" not in other.tokens_seen


# --- Objet de l'application : réglage d'un compagnon ---------------------------------------


async def test_secret_partage_d_un_objet_de_l_application_suit_ses_cibles(
    admin: AsyncClient, join: Join
) -> None:
    """Le secret d'application OAuth du compagnon Copilot part vers GitHub : partagé et
    lié ailleurs, il est refusé même à qui règle les compagnons."""
    await _admin_secret(admin, "app-oauth", "github_oauth", "secret-de-l-application")
    await _share(admin, "app-oauth")
    await _targets(admin, "app-oauth", [FORGE])
    lea = await join("lea@example.org", ("companions:read", "companions:write"))
    body = {"client_id": "Iv1.abc", "secret_slug": "app-oauth"}
    _refusal(
        await lea.put("/api/admin/companions/github-copilot/settings", json=body),
        "app-oauth",
        "https://github.com",
    )
    await _targets(admin, "app-oauth", [FORGE, "https://github.com"])
    saved = await lea.put("/api/admin/companions/github-copilot/settings", json=body)
    assert saved.status_code == 200, saved.text


# --- Écran des secrets : poser les cibles ---------------------------------------------------


async def test_seul_l_administrateur_des_secrets_pose_les_cibles(
    admin: AsyncClient, join: Join
) -> None:
    await _admin_secret(admin, "forge-commune", "github", JETON)
    mallory = await join("mallory@example.org", ("secrets:read", *WRITER))
    refused = await mallory.put("/api/secrets/forge-commune/targets", json={"targets": [ATTAQUANT]})
    assert refused.status_code == 403
    bad = await admin.put(
        "/api/secrets/forge-commune/targets", json={"targets": [FORGE, "pas une cible"]}
    )
    assert (bad.status_code, bad.json()) == (
        400,
        {"error": "secret_target_invalid", "error_args": {"target": "pas une cible"}},
    )
    shown = await _targets(admin, "forge-commune", [FORGE, " https://forge.example.com/ ", ""])
    assert shown["allowed_targets"] == [FORGE]
    listed = (await admin.get("/api/secrets")).json()["secrets"]
    assert [s["allowed_targets"] for s in listed] == [[FORGE]]
    # Le secret d'une personne n'a pas de cibles : il répond comme un slug inconnu.
    mine = await mallory.post(
        "/api/me/secrets",
        json={"slug": "mon-jeton", "label": "Mon jeton", "category": "github", "value": JETON},
    )
    assert mine.status_code == 201, mine.text
    assert (
        await admin.put("/api/secrets/mon-jeton/targets", json={"targets": [FORGE]})
    ).status_code == 404


async def test_partager_un_secret_deja_utilise_le_lie_a_ses_usages(
    admin: AsyncClient, forges: list[tuple[str, str | None]]
) -> None:
    """Partager ne casse pas ce qui marche : le secret prend pour cibles celles des objets
    qui le désignent déjà (ici la connexion de l'administrateur)."""
    await _admin_secret(admin, "forge-commune", "github", JETON)
    assert (await _connect(admin, f"{FORGE}/", "forge-commune")).status_code == 201
    shared = await _share(admin, "forge-commune")
    assert shared["allowed_targets"] == [FORGE]


# --- Reprise de l'existant (démarrage) ----------------------------------------------------


async def test_reprise_les_secrets_partages_utilises_gardent_leurs_cibles(
    admin: AsyncClient, join: Join, forges: list[tuple[str, str | None]], app: FastAPI
) -> None:
    """Rien ne casse à la mise à jour : un secret partagé déjà utilisé reçoit les cibles de
    ses usages ; un secret partagé sans usage n'en reçoit aucune (personne d'autre que
    l'administrateur ne s'en sert tant qu'il n'en pose pas) ; une liste déjà posée n'est
    jamais recalculée."""
    await _admin_secret(admin, "forge-commune", "github", JETON)
    await _admin_secret(admin, "inutilise", "github", JETON)
    await _admin_secret(admin, "deja-regle", "github", JETON)
    mallory = await join("mallory@example.org", WRITER)
    assert (await _connect(admin, f"{FORGE}:443/", "forge-commune")).status_code == 201
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET shared = true, allowed_targets = NULL")
        await conn.execute("UPDATE secrets SET allowed_targets = '{}' WHERE slug = 'deja-regle'")
        settled = await db_settle_secret_targets(conn, app.state.workdir_manager.root)
        assert settled == {"forge-commune": [FORGE], "inutilise": []}
        rows = await conn.fetch("SELECT slug, allowed_targets FROM secrets ORDER BY slug")
        assert [(r["slug"], r["allowed_targets"]) for r in rows] == [
            ("deja-regle", []),
            ("forge-commune", [FORGE]),
            ("inutilise", []),
        ]
        assert await db_settle_secret_targets(conn, app.state.workdir_manager.root) == {}
    assert (await _connect(mallory, FORGE, "forge-commune", "Mienne")).status_code == 201
    _refusal(await _connect(mallory, FORGE, "inutilise", "Autre"), "inutilise", FORGE)
