from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import (
    bootstrap_admin,
    create_plain_user,
    db_fetchrow,
    db_fetchval,
    login,
    wire_fake_idp,
)
from tests.fake_forge import GITHUB_LOGIN, GOOD_TOKEN, fake_github_app
from tests.space_connection_helpers import insert_bare_space, insert_space

URL = "https://github.com"
# L'espace où l'administrateur déclare ses connexions (ticket 88bc0595) ; la connexion de
# son dépôt est une connexion de l'espace : les requêtes ci-dessous ne comptent que les
# connexions personnelles.
SPACE = uuid.UUID("00000000-0000-4000-8000-00000000a001")


@pytest.fixture
async def admin_client(client: AsyncClient, app: FastAPI) -> AsyncClient:
    # Le faux GitHub est branché via la fabrique de client HTTP sortant.
    wire_fake_idp(app, fake_github_app())
    await bootstrap_admin(client)
    async with app.state.pool.acquire() as conn:
        await insert_bare_space(conn, "Librairie", space_id=SPACE)
    return client


async def _secret(
    client: AsyncClient, slug: str = "gh", category: str = "github", value: str = GOOD_TOKEN
) -> str:
    response = await client.post(
        "/api/secrets",
        json={"slug": slug, "label": f"Jeton {slug}", "category": category, "value": value},
    )
    assert response.status_code == 201, response.text
    return slug


async def _create(
    client: AsyncClient, label: str = "GitHub perso", secret_slug: str | None = None
) -> str:
    if secret_slug is None:
        secret_slug = await _secret(client, slug=f"gh-{uuid.uuid4().hex[:8]}")
    response = await client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": label,
            "forge": "github",
            "url": URL,
            "secret_slug": secret_slug,
        },
    )
    assert response.status_code == 201, response.text
    return secret_slug


async def test_ajout_verifie_puis_enregistre_la_connexion(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    slug = await _create(admin_client)
    row = await db_fetchrow(
        app,
        "SELECT forge, identity, secret_slug FROM connections WHERE owner_id IS NOT NULL",
    )
    assert row is not None
    assert row["forge"] == "github"
    assert row["identity"] == GITHUB_LOGIN
    assert row["secret_slug"] == slug


async def test_reponse_ne_contient_ni_jeton_ni_slug_de_secret(admin_client: AsyncClient) -> None:
    slug = await _secret(admin_client, "gh-reponse")
    response = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "GitHub",
            "forge": "github",
            "url": URL,
            "secret_slug": slug,
        },
    )
    body = response.json()
    assert GOOD_TOKEN not in str(body)
    assert "secret_slug" not in body  # la réponse de création n'expose pas le slug
    assert body["identity"] == GITHUB_LOGIN


async def test_jeton_invalide_refuse_mais_garde_le_secret(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    # Un secret créé pour l'occasion reste, même si la connexion est refusée.
    slug = await _secret(admin_client, "gh-mauvais", value="mauvais")
    response = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "GitHub",
            "forge": "github",
            "url": URL,
            "secret_slug": slug,
        },
    )
    assert response.status_code == 400
    assert response.json()["error"] == "connection_token_invalid"
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL",
        )
        == 0
    )
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-mauvais'") == 1


async def test_secret_mauvaise_categorie_refuse(admin_client: AsyncClient, app: FastAPI) -> None:
    # Un secret gitlab ne peut pas servir une connexion github.
    await _secret(admin_client, "gl-x", category="gitlab")
    response = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "GitHub",
            "forge": "github",
            "url": URL,
            "secret_slug": "gl-x",
        },
    )
    assert response.status_code == 400
    assert response.json()["error"] == "connection_secret_invalid"
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL",
        )
        == 0
    )


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("label", "", "label_required"),
        ("forge", "bitbucket", "forge_invalid"),
        ("url", "pas-une-url", "url_invalid"),
        ("secret_slug", "", "token_required"),
    ],
)
async def test_champ_invalide_refuse(
    admin_client: AsyncClient, field: str, value: str, code: str
) -> None:
    data = {
        "label": "X",
        "forge": "github",
        "url": URL,
        "secret_slug": "gh-x",
        "space_id": str(SPACE),
    }
    data[field] = value
    response = await admin_client.post("/api/connections", json=data)
    assert response.status_code == 400
    assert code in response.json()["error_args"]["fields"]


async def test_doublon_meme_forge_url_identite_refuse(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    slug = await _create(admin_client)
    response = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "Doublon",
            "forge": "github",
            "url": URL,
            "secret_slug": slug,
        },
    )
    assert response.status_code == 409
    assert response.json()["error"] == "connection_duplicate"
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL",
        )
        == 1
    )


async def test_liste_affiche_identite_etat_et_secret(admin_client: AsyncClient) -> None:
    slug = await _create(admin_client)
    body = (await admin_client.get("/api/connections")).json()
    assert len(body["connections"]) == 1
    c = body["connections"][0]
    assert c["identity"] == GITHUB_LOGIN
    assert c["last_status"] == "valid"
    assert c["secret_slug"] == slug
    assert c["secret_used_by_others"] == 0
    assert GOOD_TOKEN not in str(body)


async def test_tester_remet_a_jour_l_etat(admin_client: AsyncClient, app: FastAPI) -> None:
    await _create(admin_client)
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    response = await admin_client.post(f"/api/connections/{connection_id}/test")
    assert response.status_code == 200
    assert response.json()["last_status"] == "valid"


async def _twin(app: FastAPI, source: uuid.UUID, owner: str) -> None:
    """Une seconde connexion, même forge et même adresse, au compte `GITHUB_LOGIN`.
    `owner` : `'same'` (même propriétaire que `source`) ou `'other'` (aucun). Dans le même
    espace : l'unicité vaut par propriétaire et par espace (ticket 88bc0595)."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
            "last_status, owner_id, space_id) SELECT 'B', 'b-conn', forge, url, secret_slug, "
            "$2, 'valid', CASE WHEN $3 = 'same' THEN owner_id END, space_id FROM connections "
            "WHERE id = $1",
            source,
            GITHUB_LOGIN,
            owner,
        )


async def test_tester_signale_un_compte_devenu_celui_d_une_autre_connexion(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket 4d787096 : le jeton de A désigne désormais le compte de B (même propriétaire,
    même forge, même adresse). « Tester » le dit en 200, sans réécrire l'identité de A ;
    avant, l'unicité levait `UniqueViolationError` (500)."""
    await _create(admin_client, label="A")
    first = await db_fetchval(
        app, "SELECT id FROM connections WHERE owner_id IS NOT NULL AND label = 'A'"
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE connections SET identity = 'ancien' WHERE id = $1", first)
    await _twin(app, first, "same")
    response = await admin_client.post(f"/api/connections/{first}/test")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["last_status"], body["last_error_code"]) == ("error", "connection_duplicate")
    assert body["identity"] == "ancien"


async def test_tester_ignore_la_connexion_d_un_autre_proprietaire(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket 4d787096, critère 4 : l'unicité est par propriétaire ; le même compte chez
    un autre propriétaire ne fait pas un doublon."""
    await _create(admin_client, label="A")
    first = await db_fetchval(
        app, "SELECT id FROM connections WHERE owner_id IS NOT NULL AND label = 'A'"
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE connections SET identity = 'ancien' WHERE id = $1", first)
    await _twin(app, first, "other")
    response = await admin_client.post(f"/api/connections/{first}/test")
    assert response.status_code == 200, response.text
    assert (response.json()["last_status"], response.json()["identity"]) == (
        "valid",
        GITHUB_LOGIN,
    )


async def test_suppression_sans_secret_le_conserve(admin_client: AsyncClient, app: FastAPI) -> None:
    await _create(admin_client, secret_slug=await _secret(admin_client, "gh-garde"))
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    response = await admin_client.delete(f"/api/connections/{connection_id}")
    assert response.status_code == 204
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL",
        )
        == 0
    )
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-garde'") == 1


async def test_suppression_avec_secret_le_retire(admin_client: AsyncClient, app: FastAPI) -> None:
    await _create(admin_client, secret_slug=await _secret(admin_client, "gh-jette"))
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    response = await admin_client.delete(f"/api/connections/{connection_id}?delete_secret=true")
    assert response.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-jette'") == 0


async def test_suppression_secret_partage_conserve(admin_client: AsyncClient, app: FastAPI) -> None:
    slug = await _secret(admin_client, "gh-partage")
    await _create(admin_client, label="A", secret_slug=slug)
    # Une seconde connexion partage le secret (même forge, URL, identité différente).
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status) "
            "VALUES ('B', 'b-conn', 'github', $1, $2, 'autre', 'valid')",
            URL,
            slug,
        )
    connection_id = await db_fetchval(
        app, "SELECT id FROM connections WHERE owner_id IS NOT NULL AND label = 'A'"
    )
    response = await admin_client.delete(f"/api/connections/{connection_id}?delete_secret=true")
    assert response.status_code == 204
    # Encore utilisé par la connexion B → conservé.
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'gh-partage'") == 1


async def test_suppression_inexistante_404(admin_client: AsyncClient) -> None:
    response = await admin_client.delete(f"/api/connections/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["error"] == "connection_not_found"


async def test_jeton_absent_des_logs(
    admin_client: AsyncClient, capfd: pytest.CaptureFixture[str]
) -> None:
    await _create(admin_client)
    logs = capfd.readouterr()
    assert GOOD_TOKEN not in (logs.out + logs.err)


@pytest.fixture
async def user_client(admin_client: AsyncClient, app: FastAPI) -> AsyncIterator[AsyncClient]:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "simple@example.org", "mot-de-passe-simple")
        yield second


async def test_non_admin_refus_403(user_client: AsyncClient) -> None:
    assert (await user_client.get("/api/connections")).status_code == 403
    creation = await user_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "X",
            "forge": "github",
            "url": URL,
            "secret_slug": "gh",
        },
    )
    assert creation.status_code == 403


# --- Alignement sur les maquettes : menu, dépôts, « utilisée par » -----------


async def test_menu_des_forges_liste_les_strategies(admin_client: AsyncClient) -> None:
    body = (await admin_client.get("/api/connections/forges")).json()
    specs = {f["forge"]: f for f in body["forges"]}
    assert set(specs) == {"github", "gitlab", "azure_devops"}
    assert specs["github"]["default_url"] == "https://github.com"
    assert specs["github"]["secret_category"] == "github"
    # Azure DevOps : URL d'organisation obligatoire, sans défaut.
    assert specs["azure_devops"]["default_url"] == ""
    assert specs["azure_devops"]["url_required"] is True


async def test_strategie_de_test_apparait_dans_le_menu(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ossie_studio.forges import registry
    from ossie_studio.forges.base import ForgeFormSpec

    class _FakeStrategy:
        def form_spec(self) -> ForgeFormSpec:
            return ForgeFormSpec(forge="forge_test", default_url="https://t", url_required=False)

    monkeypatch.setitem(registry._STRATEGIES, "forge_test", _FakeStrategy())  # type: ignore[arg-type]
    body = (await admin_client.get("/api/connections/forges")).json()
    assert "forge_test" in {f["forge"] for f in body["forges"]}


async def test_depots_lisibles_pagines(admin_client: AsyncClient, app: FastAPI) -> None:
    await _create(admin_client)
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    body = (await admin_client.get(f"/api/connections/{connection_id}/repositories")).json()
    # Le faux GitHub pagine : 100 + 1 → la pagination est gérée de bout en bout.
    assert body["total"] == 101
    assert any(r["full_name"].endswith("/last") for r in body["repositories"])
    # Adresse de clone fournie : c'est elle qu'un espace rattache (choisie dans la liste).
    assert body["repositories"][0]["clone_url"].startswith("https://github.com/")


def _forge_answers(app: FastAPI, handler: object) -> None:
    """La forge de la connexion répond par `handler` (ou ne répond pas)."""
    from httpx import MockTransport

    app.state.http_client_factory = lambda: AsyncClient(transport=MockTransport(handler))  # type: ignore[arg-type]


async def test_listes_forge_injoignable_ou_refus_erreur_nommee(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket 35a8631e : la forge ne répond pas → 400 `connection_url_unreachable`, pas
    500 ; elle refuse le droit (403) → 400 `forge_permission_denied`, pas « jeton
    invalide », avec une raison vide (l'écran l'insère dans son message)."""
    import httpx

    await _create(admin_client)
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    routes = (
        f"/api/connections/{connection_id}/repositories",
        f"/api/connections/{connection_id}/branches?repo=octocat/r",
    )

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("forge injoignable", request=request)

    _forge_answers(app, down)
    for route in routes:
        response = await admin_client.get(route)
        assert response.status_code == 400, response.text
        assert response.json()["error"] == "connection_url_unreachable"
    _forge_answers(app, lambda _r: httpx.Response(403, json={"message": "rate limit"}))
    for route in routes:
        response = await admin_client.get(route)
        assert response.status_code == 400, response.text
        assert response.json() == {
            "error": "forge_permission_denied",
            "error_args": {"reason": ""},
        }


async def test_adresse_qui_n_est_pas_une_forge_refus_nomme_a_la_creation_et_au_test(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket cfc6baf5, critères 1 et 4 : l'adresse répond 200 avec une page HTML
    (portail de connexion, autre site). Création : 400 nommé, rien d'enregistré. Test
    d'une connexion existante : 200, la connexion passe en erreur avec le code."""
    import httpx

    def portal(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Connexion</html>")

    slug = await _secret(admin_client, slug="gh-portail")
    wired = app.state.http_client_factory
    _forge_answers(app, portal)
    refused = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "Portail",
            "forge": "github",
            "url": URL,
            "secret_slug": slug,
        },
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "connection_url_unreachable"
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL",
        )
        == 0
    )
    app.state.http_client_factory = wired
    await _create(admin_client)
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    _forge_answers(app, portal)
    tested = await admin_client.post(f"/api/connections/{connection_id}/test")
    assert tested.status_code == 200, tested.text
    body = tested.json()
    assert (body["last_status"], body["last_error_code"]) == ("error", "connection_url_unreachable")


async def test_payload_sans_compteur_d_usage(admin_client: AsyncClient) -> None:
    await _create(admin_client)
    c = (await admin_client.get("/api/connections")).json()["connections"][0]
    # Une connexion personnelle ne sert ni de dépôt à un espace (ticket fd8c350e) ni à
    # une source (ticket d6c0e8f2) : aucun compteur « utilisée par ».
    assert "used_by_spaces" not in c
    assert "used_by_sources" not in c


# --- Slug de la connexion : saisi (déduit du libellé côté interface) -------------


async def test_slug_fourni_est_enregistre_tel_quel(admin_client: AsyncClient, app: FastAPI) -> None:
    secret_slug = await _secret(admin_client, "gh-slug")
    response = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "GitHub perso",
            "slug": "forge-maison",
            "forge": "github",
            "url": URL,
            "secret_slug": secret_slug,
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["slug"] == "forge-maison"
    assert (
        await db_fetchval(app, "SELECT slug FROM connections WHERE owner_id IS NOT NULL")
        == "forge-maison"
    )


async def test_slug_absent_deduit_du_libelle(admin_client: AsyncClient, app: FastAPI) -> None:
    await _create(admin_client, label="Forge Équipe Data")
    assert (
        await db_fetchval(app, "SELECT slug FROM connections WHERE owner_id IS NOT NULL")
        == "forge-equipe-data"
    )


@pytest.mark.parametrize("slug", ["Majuscules", "avec espace", "-bord", "double--tiret", "a_b"])
async def test_slug_invalide_refuse_avant_toute_verification(
    admin_client: AsyncClient, app: FastAPI, slug: str
) -> None:
    secret_slug = await _secret(admin_client, "gh-invalide")
    response = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "X",
            "slug": slug,
            "forge": "github",
            "url": URL,
            "secret_slug": secret_slug,
        },
    )
    assert response.status_code == 400
    assert "connection_slug_invalid" in response.json()["error_args"]["fields"]
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL",
        )
        == 0
    )


async def test_slug_deja_pris_refuse(admin_client: AsyncClient, app: FastAPI) -> None:
    await _create(admin_client, label="GitHub perso")  # slug déduit : github-perso
    secret_slug = await _secret(admin_client, "gh-autre")
    response = await admin_client.post(
        "/api/connections",
        json={
            "space_id": str(SPACE),
            "label": "Autre",
            "slug": "github-perso",
            "forge": "github",
            "url": "https://github.example.org",
            "secret_slug": secret_slug,
        },
    )
    assert response.status_code == 409
    assert response.json()["error"] == "connection_slug_taken"
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM connections WHERE owner_id IS NOT NULL",
        )
        == 1
    )


async def test_modification_reverifie_et_garde_slug_et_forge(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await _create(admin_client, label="GitHub perso")
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    nouveau = await _secret(admin_client, "gh-nouveau")
    await db_execute_sql(app, "UPDATE connections SET last_status = 'error', last_error_code = 'x'")
    response = await admin_client.put(
        f"/api/connections/{connection_id}",
        json={"label": "GitHub pro", "url": URL + "/", "secret_slug": nouveau},
    )
    assert response.status_code == 200, response.text
    row = await db_fetchrow(
        app,
        "SELECT label, slug, forge, url, secret_slug, last_status FROM connections "
        "WHERE owner_id IS NOT NULL",
    )
    assert row is not None
    assert (row["label"], row["slug"], row["forge"]) == ("GitHub pro", "github-perso", "github")
    assert (row["url"], row["secret_slug"], row["last_status"]) == (URL, nouveau, "valid")


async def test_modification_refusee_par_la_forge_ne_change_rien(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    ancien = await _create(admin_client, label="GitHub perso")
    connection_id = await db_fetchval(app, "SELECT id FROM connections WHERE owner_id IS NOT NULL")
    mauvais = await _secret(admin_client, "gh-mauvais-edit", value="mauvais")
    response = await admin_client.put(
        f"/api/connections/{connection_id}",
        json={"label": "Autre", "url": URL, "secret_slug": mauvais},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "connection_token_invalid"
    row = await db_fetchrow(
        app,
        "SELECT label, secret_slug FROM connections WHERE owner_id IS NOT NULL",
    )
    assert row is not None
    assert (row["label"], row["secret_slug"]) == ("GitHub perso", ancien)


async def test_modification_connexion_inconnue_404(admin_client: AsyncClient) -> None:
    response = await admin_client.put(
        f"/api/connections/{uuid.uuid4()}",
        json={"label": "X", "url": URL, "secret_slug": "gh"},
    )
    assert response.status_code == 404


async def db_execute_sql(app: FastAPI, sql: str) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(sql)


async def test_audit_creation_modification_suppression(admin_client: AsyncClient) -> None:
    # Ticket cf4434da : chaque écriture d'une connexion laisse une ligne d'audit.
    await _create(admin_client)
    connection_id = (await admin_client.get("/api/connections")).json()["connections"][0]["id"]
    secret = (await admin_client.get("/api/connections")).json()["connections"][0]["secret_slug"]
    r = await admin_client.put(
        f"/api/connections/{connection_id}",
        json={"label": "Renommée", "url": URL, "secret_slug": secret},
    )
    assert r.status_code == 200, r.text
    r = await admin_client.delete(f"/api/connections/{connection_id}?delete_secret=true")
    assert r.status_code == 204
    events = (await admin_client.get("/api/audit")).json()["events"]
    assert [(e["action"], e["object_type"]) for e in events] == [
        ("deleted", "secret"),
        ("deleted", "connection"),
        ("updated", "connection"),
        ("created", "connection"),
        ("created", "secret"),
    ]
    assert events[1]["object_label"] == "Renommée"
    assert GOOD_TOKEN not in (await admin_client.get("/api/audit")).text


# --- Les connexions personnelles ne servent plus à déclarer une source (ticket d6c0e8f2) :
# le formulaire propose les connexions de l'espace. `sources:declare` n'ouvre donc plus la
# lecture des connexions personnelles ni de leurs dépôts, branches et schémas : il faut
# `connections:read`, et chacun n'y voit que les siennes.

_ZOE_PASSWORD = "mot-de-passe-zoe"


@asynccontextmanager
async def _by_team(app: FastAPI, email: str, caps: list[str]) -> AsyncIterator[AsyncClient]:
    """Une personne sans profil, dont une équipe rattachée à un espace donne `caps`."""
    await create_plain_user(app, email, _ZOE_PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id", email, caps
        )
        team = await conn.fetchval(
            "INSERT INTO teams (name, slug) VALUES ($1, $1) RETURNING id",
            f"equipe-{uuid.uuid4().hex[:8]}",
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            user_id,
            team,
        )
        space = await insert_space(
            conn,
            name=f"finance-{uuid.uuid4().hex[:6]}",
            like=await conn.fetchval(
                "SELECT id FROM connections WHERE owner_id IS NOT NULL LIMIT 1"
            ),
            repo_url=f"{URL}/o/{uuid.uuid4().hex[:8]}",
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            space,
            team,
            profile,
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        await login(http, email, _ZOE_PASSWORD)
        yield http


async def test_declarer_des_sources_n_ouvre_plus_les_connexions_personnelles(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await _create(admin_client, "Personnelle")
    forge = str(
        await db_fetchval(
            app, "SELECT id FROM connections WHERE owner_id IS NOT NULL AND label = 'Personnelle'"
        )
    )
    base = await db_fetchval(
        app,
        "INSERT INTO db_connections (label, slug, engine, target, secret_slug, identity, "
        "owner_id) SELECT 'Base', 'pg-p', 'postgres', 'pg-p', secret_slug, 'x', owner_id "
        "FROM connections WHERE owner_id IS NOT NULL AND label = 'Personnelle' RETURNING id",
    )
    for email, caps in (
        ("zoe@example.org", ["sources:read", "sources:declare"]),
        ("lea@example.org", ["sources:read"]),
    ):
        async with _by_team(app, email, caps) as http:
            for route in (
                "/api/connections",
                f"/api/connections/{forge}/repositories",
                f"/api/connections/{forge}/branches?repo={GITHUB_LOGIN}/r1",
                "/api/db-connections",
                f"/api/db-connections/{base}/schemas",
            ):
                assert (await http.get(route)).status_code == 403, (email, route)
            # Rien en écriture, ni la gestion des forges.
            assert (await http.get("/api/connections/forges")).status_code == 403
            created = await http.post(
                "/api/connections",
                json={
                    "space_id": str(SPACE),
                    "label": "X",
                    "forge": "github",
                    "url": URL,
                    "secret_slug": "gh",
                },
            )
            assert created.status_code == 403
