"""Connexion Salesforce : compte technique et connexion utilisateur (ticket 8f6ce237).

Aucune org réelle : les réponses de Salesforce sont simulées (`tests/salesforce_org.py`).
Ce que ces tests ne prouvent pas — le comportement d'une vraie org — est listé dans le
ticket, sous « non vérifié ».
"""

from __future__ import annotations

import json
import uuid
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.databases import salesforce
from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.salesforce import (
    MODE_CLIENT,
    MODE_USER,
    SalesforceSession,
    SfAccess,
    authorize_url,
    normalize_domain,
    oauth_error_code,
    pkce_challenge,
)
from ossie_studio.models import ROLE_ADMIN
from ossie_studio.security import hash_password
from ossie_studio.spaces.service import db_delete_space
from tests.conftest import (
    bootstrap_admin,
    create_plain_user,
    db_fetch,
    db_fetchrow,
    db_fetchval,
    login,
)
from tests.salesforce_org import (
    CLIENT_ID,
    CLIENT_SECRET,
    DOMAIN,
    ORG_ID,
    ORG_NAME,
    USER_ID,
    USERNAME,
    FakeOrg,
)
from tests.space_connection_helpers import insert_bare_space

PREFIX = "/api/db-connections/salesforce"
CALLBACK = f"{PREFIX}/oauth/callback"
CALLBACK_URL = f"http://test{CALLBACK}"
# L'espace où l'administrateur déclare ses connexions (ticket 88bc0595).
SPACE = uuid.UUID("00000000-0000-4000-8000-00000000a003")


@pytest.fixture
def org(monkeypatch: pytest.MonkeyPatch) -> FakeOrg:
    fake = FakeOrg()
    monkeypatch.setattr(salesforce, "transport", fake.transport())
    return fake


@pytest.fixture
async def admin(client: AsyncClient, app: FastAPI) -> AsyncClient:
    await bootstrap_admin(client)
    async with app.state.pool.acquire() as conn:
        await insert_bare_space(conn, "Librairie", space_id=SPACE)
    return client


async def _secret(client: AsyncClient, slug: str = "sf-app", value: str = CLIENT_SECRET) -> str:
    r = await client.post(
        "/api/secrets",
        json={"slug": slug, "label": "Secret Salesforce", "category": "salesforce", "value": value},
    )
    assert r.status_code == 201, r.text
    return slug


def _params(**over: str) -> dict[str, str]:
    return {"domain": DOMAIN, "client_id": CLIENT_ID, "mode": MODE_CLIENT, **over}


async def _create_technical(
    client: AsyncClient,
    secret_slug: str = "sf-app",  # noqa: S107 — un slug, pas un secret
    label: str = "Org Acme",
    **over: str,
) -> httpx.Response:
    return await client.post(
        "/api/db-connections",
        json={
            "space_id": str(SPACE),
            "label": label,
            "engine": "salesforce",
            "params": _params(**over),
            "secret_slug": secret_slug,
        },
    )


async def _start(client: AsyncClient, **over: object) -> dict[str, str]:
    body = {
        "label": "Org Acme (moi)",
        "domain": DOMAIN,
        "client_id": CLIENT_ID,
        "secret_slug": "sf-app",
        "space_id": str(SPACE),
        **over,
    }
    r = await client.post(f"{PREFIX}/oauth/start", json=body)
    assert r.status_code == 200, r.text
    url = urlsplit(r.json()["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{DOMAIN}/services/oauth2/authorize"
    return dict(parse_qsl(url.query))


async def _callback(client: AsyncClient, **params: str) -> dict[str, str]:
    """Le retour du navigateur : toujours une redirection vers la page, avec le résultat."""
    r = await client.get(CALLBACK, params=params)
    assert r.status_code == 303, r.text
    target = urlsplit(r.headers["location"])
    assert target.path == "/forges"
    assert not target.netloc
    return dict(parse_qsl(target.query))


async def _connect_user(client: AsyncClient, org: FakeOrg, **over: object) -> str:
    query = await _start(client, **over)
    result = await _callback(client, code=org.approve(query), state=query["state"])
    assert set(result) == {"sf_connected"}, result
    return result["sf_connected"]


async def _listed(client: AsyncClient) -> list[dict[str, object]]:
    r = await client.get("/api/db-connections")
    assert r.status_code == 200, r.text
    rows: list[dict[str, object]] = r.json()["connections"]
    return rows


async def _token_value(app: FastAPI, connection_id: str) -> str:
    enc = await db_fetchval(
        app,
        "SELECT s.value_encrypted FROM db_connections c "
        "JOIN secrets s ON s.slug = c.token_secret_slug WHERE c.id = $1",
        uuid.UUID(connection_id),
    )
    assert isinstance(enc, bytes)
    return str(app.state.crypto.decrypt(enc).reveal())


# --- Compte technique : vérifié puis enregistré -------------------------------------------


async def test_compte_technique_verifie_puis_enregistre(admin: AsyncClient, org: FakeOrg) -> None:
    await _secret(admin)
    r = await _create_technical(admin)
    assert r.status_code == 201, r.text
    assert org.grants == ["client_credentials"]
    (row,) = await _listed(admin)
    # La liste dit le mode, l'org, l'utilisateur au nom de qui la collecte tourne, la
    # version d'API et le dernier contrôle.
    assert row["engine"] == "salesforce"
    assert row["target"] == DOMAIN
    assert row["identity"] == USERNAME
    assert row["server_version"] == "API v68.0"
    assert row["details"] == {
        "mode": MODE_CLIENT,
        "org_id": ORG_ID,
        "org_name": ORG_NAME,
        "api_version": "68.0",
    }
    assert row["last_status"] == "valid"
    assert row["last_checked_at"]
    assert row["secret_slug"] == "sf-app"


@pytest.mark.parametrize(
    ("break_it", "over", "code"),
    [
        # Domaine injoignable (réseau).
        ("down", {}, "sf_domain_unreachable"),
        # Une adresse qui répond, mais n'est pas une org.
        ("not_salesforce", {}, "sf_domain_unreachable"),
        # Pas une adresse My Domain : refusée sans aucun appel.
        ("", {"domain": "https://login.salesforce.com"}, "sf_domain_invalid"),
        ("", {"domain": "http://acme.my.salesforce.com"}, "sf_domain_invalid"),
        # Identifiant client inconnu de l'org.
        ("", {"client_id": "3MVG9inconnu"}, "sf_client_unknown"),
        ("", {"client_id": ""}, "sf_client_id_invalid"),
        # Flux client credentials non activé, ou sans utilisateur d'exécution.
        ("no_flow", {}, "sf_flow_disabled"),
        # Accès à l'API refusé à l'utilisateur d'exécution.
        ("api_disabled", {}, "sf_api_disabled"),
        ("", {"mode": "password"}, "sf_mode_invalid"),
        # Une connexion utilisateur ne s'enregistre pas par cette route.
        ("", {"mode": MODE_USER}, "sf_user_flow_required"),
    ],
)
async def test_compte_technique_refus_distincts(
    admin: AsyncClient,
    app: FastAPI,
    org: FakeOrg,
    break_it: str,
    over: dict[str, str],
    code: str,
) -> None:
    await _secret(admin)
    if break_it == "no_flow":
        org.client_credentials = False
    elif break_it:
        setattr(org, break_it, True)
    r = await _create_technical(admin, **over)
    assert r.status_code == 400, r.text
    assert r.json()["error"] == code
    # Vérification AVANT enregistrement : rien n'est écrit.
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0


async def test_compte_technique_secret_refuse(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin, "sf-faux", value="pas-le-bon-secret")
    r = await _create_technical(admin, "sf-faux")
    assert r.status_code == 400
    assert r.json()["error"] == "sf_secret_rejected"
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0


async def test_secret_d_une_autre_categorie_refuse(admin: AsyncClient, org: FakeOrg) -> None:
    await admin.post(
        "/api/secrets", json={"slug": "pg", "label": "x", "category": "postgres", "value": "v"}
    )
    r = await _create_technical(admin, "pg")
    assert r.status_code == 400
    assert r.json()["error"] == "db_connection_secret_invalid"
    assert org.requests == []


async def test_secret_eprouve_avant_d_etre_range(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    # La popup crée le secret en l'éprouvant avec la saisie : faux, il n'est pas rangé.
    body = {
        "slug": "sf-neuf",
        "label": "Secret",
        "category": "salesforce",
        "value": "mauvais",
        "verify": {"engine": "salesforce", "params": _params()},
    }
    r = await admin.post("/api/secrets", json=body)
    assert r.status_code == 400
    assert r.json()["error"] == "sf_secret_rejected"
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id IS NULL") == 0
    r = await admin.post("/api/secrets", json={**body, "value": CLIENT_SECRET})
    assert r.status_code == 201, r.text
    assert r.json()["identity"] == USERNAME
    assert CLIENT_SECRET not in r.text


async def test_parametres_non_prevus_ecartes(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    # L'écran ne choisit ni l'org, ni la version d'API : elles viennent de la vérification.
    await _secret(admin)
    r = await _create_technical(admin, org_id="00Dfaux", api_version="12.0", refresh_token="x")
    assert r.status_code == 201, r.text
    params = json.loads(str(await db_fetchval(app, "SELECT params::text FROM db_connections")))
    assert params == {
        "domain": DOMAIN,
        "client_id": CLIENT_ID,
        "mode": MODE_CLIENT,
        "org_id": ORG_ID,
        "org_name": ORG_NAME,
        "user_id": USER_ID,
        "api_version": "68.0",
    }


async def test_tester_un_compte_technique(admin: AsyncClient, org: FakeOrg) -> None:
    await _secret(admin)
    cid = (await _create_technical(admin)).json()["id"]
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.status_code == 200
    assert r.json()["last_status"] == "valid"
    # L'org retire le flux : le test dit la cause, la connexion reste, en erreur.
    org.client_credentials = False
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.json()["last_status"] == "error"
    assert r.json()["last_error_code"] == "sf_flow_disabled"
    assert r.json()["identity"] == USERNAME


async def test_objets_visibles_ranges_par_famille(admin: AsyncClient, org: FakeOrg) -> None:
    await _secret(admin)
    cid = (await _create_technical(admin)).json()["id"]
    r = await admin.get(f"/api/db-connections/{cid}/schemas")
    assert r.status_code == 200, r.text
    assert r.json()["schemas"] == [
        {"name": "custom", "tables": 1},
        {"name": "standard", "tables": 2},
        {"name": "technical", "tables": 2},
    ]


async def test_menu_des_moteurs_propose_salesforce(admin: AsyncClient) -> None:
    body = (await admin.get("/api/db-connections/engines")).json()
    engine = next(e for e in body["engines"] if e["engine"] == "salesforce")
    assert engine["secret_category"] == "salesforce"
    assert engine["target_field"] == "domain"
    assert [f["name"] for f in engine["fields"]] == ["domain", "client_id", "mode"]
    assert engine["fields"][2]["options"] == [MODE_CLIENT, MODE_USER]


async def test_reglages_a_reporter_dans_salesforce(admin: AsyncClient) -> None:
    r = await admin.get(f"{PREFIX}/setup")
    assert r.status_code == 200
    # Deux portées, et aucune autre.
    assert r.json() == {
        "callback_url": CALLBACK_URL,
        "scopes": ["api", "refresh_token"],
        "api_version": "68.0",
    }


# --- Connexion utilisateur : aller-retour chez Salesforce -----------------------------------


async def test_connexion_utilisateur_aller_retour(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin)
    query = await _start(admin, slug="org-acme-moi")
    assert query["response_type"] == "code"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == CALLBACK_URL
    assert query["scope"] == "api refresh_token"
    assert query["code_challenge_method"] == "S256"
    assert len(query["state"]) >= 32
    # Rien n'est enregistré avant le retour, et aucun appel n'est parti vers l'org.
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0
    assert org.requests == []
    # L'état n'est gardé que haché ; le reste du parcours est chiffré.
    flow = await db_fetch(app, "SELECT state_hash, flow FROM salesforce_oauth_flows")
    assert len(flow) == 1
    assert flow[0]["state_hash"] != query["state"]
    assert CLIENT_ID.encode() not in bytes(flow[0]["flow"])

    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert set(result) == {"sf_connected"}
    assert org.grants == ["authorization_code"]
    (row,) = await _listed(admin)
    assert row["id"] == result["sf_connected"]
    assert row["slug"] == "org-acme-moi"
    assert row["identity"] == USERNAME
    assert row["details"] == {
        "mode": MODE_USER,
        "org_id": ORG_ID,
        "org_name": ORG_NAME,
        "api_version": "68.0",
    }
    assert row["last_status"] == "valid"
    # Le jeton de rafraîchissement est un secret, chiffré, que la connexion désigne.
    token = await _token_value(app, str(row["id"]))
    assert org.refresh_tokens == {token}
    stored = await db_fetch(
        app, "SELECT slug, category, owner_id FROM secrets WHERE space_id IS NULL ORDER BY category"
    )
    assert [(s["category"], s["owner_id"]) for s in stored] == [
        ("salesforce", None),
        ("salesforce-token", None),
    ]
    assert await db_fetchval(app, "SELECT count(*) FROM salesforce_oauth_flows") == 0
    # Le test d'une connexion utilisateur passe par le jeton de rafraîchissement.
    r = await admin.post(f"/api/db-connections/{row['id']}/test")
    assert r.json()["last_status"] == "valid"
    assert org.grants[-1] == "refresh_token"


async def test_abandon_chez_salesforce_n_enregistre_rien(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin)
    query = await _start(admin)
    result = await _callback(
        admin, error="access_denied", error_description="end-user denied", state=query["state"]
    )
    assert result == {"sf_error": "sf_oauth_denied"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id IS NULL") == 1
    assert org.requests == []
    # L'état a servi : il ne permet plus rien, même avec un code valable.
    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert result == {"sf_error": "sf_oauth_state"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0


async def test_etat_forge_ou_rejoue_refuse(admin: AsyncClient, app: FastAPI, org: FakeOrg) -> None:
    await _secret(admin)
    query = await _start(admin)
    code = org.approve(query)
    # Forgé : inconnu du serveur.
    assert await _callback(admin, code=code, state="etat-forge") == {"sf_error": "sf_oauth_state"}
    assert await _callback(admin, code=code) == {"sf_error": "sf_oauth_state"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0
    # Le vrai état passe une fois…
    assert set(await _callback(admin, code=code, state=query["state"])) == {"sf_connected"}
    # … et une seule : rejoué, il est refusé, et rien de plus n'est enregistré.
    again = await _callback(admin, code=org.approve(query), state=query["state"])
    assert again == {"sf_error": "sf_oauth_state"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 1


async def test_etat_echu_refuse(admin: AsyncClient, app: FastAPI, org: FakeOrg) -> None:
    await _secret(admin)
    query = await _start(admin)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE salesforce_oauth_flows SET expires_at = now() - interval '1 second'"
        )
    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert result == {"sf_error": "sf_oauth_state"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0


async def test_etat_d_une_autre_personne_refuse(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin)
    query = await _start(admin)
    async with app.state.pool.acquire() as conn:
        # Un second administrateur : même profil que le premier.
        await conn.execute(
            "INSERT INTO users (email, password_hash, role, profile_id) "
            "VALUES ($1, $2, $3, (SELECT id FROM profiles WHERE is_admin LIMIT 1))",
            "autre-admin@example.org",
            hash_password("mot-de-passe-autre"),
            ROLE_ADMIN,
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "autre-admin@example.org", "mot-de-passe-autre")
        result = await _callback(other, code=org.approve(query), state=query["state"])
    assert result == {"sf_error": "sf_oauth_state"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0
    # Présenté par un autre, l'état est perdu pour tout le monde.
    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert result == {"sf_error": "sf_oauth_state"}


async def test_un_seul_parcours_par_personne(admin: AsyncClient, org: FakeOrg) -> None:
    await _secret(admin)
    first = await _start(admin)
    second = await _start(admin)
    assert first["state"] != second["state"]
    result = await _callback(admin, code=org.approve(first), state=first["state"])
    assert result == {"sf_error": "sf_oauth_state"}
    assert set(await _callback(admin, code=org.approve(second), state=second["state"])) == {
        "sf_connected"
    }


@pytest.mark.parametrize(
    ("over", "status", "error"),
    [
        ({"label": " "}, 400, "invalid_request"),
        ({"slug": "Pas Un Slug"}, 400, "invalid_request"),
        ({"domain": "https://exemple.org"}, 400, "sf_domain_invalid"),
        ({"client_id": "avec espace"}, 400, "sf_client_id_invalid"),
        ({"secret_slug": "absent"}, 400, "db_connection_secret_invalid"),
        ({"reconnect": str(uuid.uuid4())}, 404, "db_connection_not_found"),
    ],
)
async def test_depart_saisie_refusee(
    admin: AsyncClient,
    app: FastAPI,
    org: FakeOrg,
    over: dict[str, str],
    status: int,
    error: str,
) -> None:
    await _secret(admin)
    body = {
        "label": "Org",
        "domain": DOMAIN,
        "client_id": CLIENT_ID,
        "secret_slug": "sf-app",
        "space_id": str(SPACE),
        **over,
    }
    r = await admin.post(f"{PREFIX}/oauth/start", json=body)
    assert r.status_code == status, r.text
    assert r.json()["error"] == error
    assert await db_fetchval(app, "SELECT count(*) FROM salesforce_oauth_flows") == 0


async def test_retour_refuse_par_salesforce(admin: AsyncClient, app: FastAPI, org: FakeOrg) -> None:
    # Le secret client est faux : Salesforce refuse l'échange du code. Rien n'est écrit.
    await _secret(admin, value="pas-le-bon-secret")
    query = await _start(admin)
    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert result == {"sf_error": "sf_secret_rejected"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id IS NULL") == 1


async def test_meme_org_meme_utilisateur_refuse_en_double(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin)
    await _connect_user(admin, org)
    query = await _start(admin, label="Encore")
    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert result == {"sf_error": "db_connection_duplicate"}
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 1
    # Le jeton de la tentative refusée n'est pas resté dans la table des secrets.
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id IS NULL") == 2


# --- Jeton révoqué : le test le dit, « Se reconnecter » remet en service ---------------------


async def test_jeton_revoque_puis_reconnexion(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin)
    cid = await _connect_user(admin, org)
    token_slug = await db_fetchval(app, "SELECT token_secret_slug FROM db_connections")
    before = await _token_value(app, cid)

    org.revoke()
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.status_code == 200
    assert r.json()["last_status"] == "error"
    assert r.json()["last_error_code"] == "sf_token_revoked"

    query = await _start(admin, reconnect=cid)
    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert result == {"sf_connected": cid}
    (row,) = await _listed(admin)
    assert row["last_status"] == "valid"
    assert row["last_error_code"] is None
    # Même connexion, même secret : seule sa valeur a changé.
    assert await db_fetchval(app, "SELECT token_secret_slug FROM db_connections") == token_slug
    after = await _token_value(app, cid)
    assert after != before
    assert org.refresh_tokens == {after}
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id IS NULL") == 2
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.json()["last_status"] == "valid"


async def test_reconnexion_a_une_autre_org_refusee(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin)
    cid = await _connect_user(admin, org)
    before = await _token_value(app, cid)
    org.org_id = "00D7Q000009AbCdUAK"
    query = await _start(admin, reconnect=cid)
    result = await _callback(admin, code=org.approve(query), state=query["state"])
    assert result == {"sf_error": "sf_org_mismatch"}
    assert await _token_value(app, cid) == before
    (row,) = await _listed(admin)
    assert row["details"] == {
        "mode": MODE_USER,
        "org_id": ORG_ID,
        "org_name": ORG_NAME,
        "api_version": "68.0",
    }


async def test_reconnecter_un_compte_technique_n_a_pas_de_sens(
    admin: AsyncClient, org: FakeOrg
) -> None:
    await _secret(admin)
    cid = (await _create_technical(admin)).json()["id"]
    r = await admin.post(f"{PREFIX}/oauth/start", json={"reconnect": cid})
    assert r.status_code == 400
    assert r.json()["error"] == "sf_not_user_connection"


async def test_jeton_remplace_par_salesforce_est_range(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    # Rotation : Salesforce rend un nouveau jeton de rafraîchissement à chaque usage ;
    # l'ancien ne vaut plus. Le nouveau est rangé aussitôt.
    await _secret(admin)
    cid = await _connect_user(admin, org)
    first = await _token_value(app, cid)
    org.rotate = True
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.json()["last_status"] == "valid"
    second = await _token_value(app, cid)
    assert second != first
    assert org.refresh_tokens == {second}
    r = await admin.post(f"/api/db-connections/{cid}/test")
    assert r.json()["last_status"] == "valid"
    assert await _token_value(app, cid) not in (first, second)


async def test_suppression_emporte_le_jeton(admin: AsyncClient, app: FastAPI, org: FakeOrg) -> None:
    await _secret(admin)
    cid = await _connect_user(admin, org)
    token_slug = str(await db_fetchval(app, "SELECT token_secret_slug FROM db_connections"))
    # Tant que la connexion le désigne, le jeton ne peut pas être supprimé à part.
    r = await admin.delete(f"/api/secrets/{token_slug}")
    assert r.status_code >= 400
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = $1", token_slug) == 1
    assert (await admin.delete(f"/api/db-connections/{cid}")).status_code == 204
    # Le secret client reste (non demandé) ; le jeton, lui, part avec la connexion.
    slugs = [
        r["slug"] for r in await db_fetch(app, "SELECT slug FROM secrets WHERE space_id IS NULL")
    ]
    assert slugs == ["sf-app"]


async def test_tester_signale_une_identite_devenue_celle_d_une_autre_connexion(
    admin: AsyncClient, org: FakeOrg
) -> None:
    """L'utilisateur d'exécution du compte technique est changé chez Salesforce pour
    celui d'une connexion utilisateur déjà enregistrée : « Tester » le dit, sans
    planter ni réécrire l'identité."""
    await _secret(admin)
    technical = (await _create_technical(admin, label="Technique")).json()["id"]
    org.username = "moi@acme.example"
    await _connect_user(admin, org, label="Moi")
    r = await admin.post(f"/api/db-connections/{technical}/test")
    assert r.status_code == 200, r.text
    assert r.json()["last_status"] == "error"
    assert r.json()["last_error_code"] == "db_connection_duplicate"
    assert r.json()["identity"] == USERNAME


# --- Rien ne fuit : ni réponse, ni journal ---------------------------------------------------


async def test_aucun_secret_ni_jeton_ne_sort(
    admin: AsyncClient, app: FastAPI, org: FakeOrg, capsys: pytest.CaptureFixture[str]
) -> None:
    await _secret(admin)
    capsys.readouterr()
    seen: list[str] = []

    async def keep(r: httpx.Response) -> httpx.Response:
        seen.append(r.text + json.dumps(dict(r.headers)))
        return r

    technical = await keep(await _create_technical(admin, label="Technique"))
    org.username = "moi@acme.example"
    start = await keep(
        await admin.post(
            f"{PREFIX}/oauth/start",
            json={
                "label": "Moi",
                "domain": DOMAIN,
                "client_id": CLIENT_ID,
                "secret_slug": "sf-app",
                "space_id": str(SPACE),
            },
        )
    )
    query = dict(parse_qsl(urlsplit(start.json()["url"]).query))
    back = await keep(
        await admin.get(CALLBACK, params={"code": org.approve(query), "state": query["state"]})
    )
    cid = dict(parse_qsl(urlsplit(back.headers["location"]).query))["sf_connected"]
    verifier_free = start.json()["url"]
    await keep(await admin.get("/api/db-connections"))
    await keep(await admin.post(f"/api/db-connections/{cid}/test"))
    await keep(await admin.get(f"/api/db-connections/{cid}/schemas"))
    await keep(await admin.get("/api/secrets"))
    await keep(
        await admin.get(
            "/api/me/secrets/choices", params={"usage": "application", "category": "salesforce"}
        )
    )
    org.revoke()
    await keep(await admin.post(f"/api/db-connections/{cid}/test"))
    await keep(await admin.post(f"/api/db-connections/{technical.json()['id']}/test"))
    await keep(await admin.get("/api/audit"))

    token = await _token_value(app, cid)
    forbidden = {CLIENT_SECRET, token, *org.issued}
    assert len(forbidden) >= 4
    output = capsys.readouterr()
    haystack = "\n".join([*seen, output.out, output.err])
    for value in forbidden:
        assert value not in haystack
    # Le vérificateur PKCE ne part jamais vers le navigateur : seulement son empreinte.
    assert "code_verifier" not in verifier_free
    assert "client_secret" not in verifier_free


async def test_rien_n_est_ecrit_dans_l_org(admin: AsyncClient, org: FakeOrg) -> None:
    await _secret(admin)
    cid = await _connect_user(admin, org)
    await admin.post(f"/api/db-connections/{cid}/test")
    await admin.get(f"/api/db-connections/{cid}/schemas")
    writes = [
        (r.method, r.url.path)
        for r in org.requests
        if r.method != "GET" and r.url.path != "/services/oauth2/token"
    ]
    assert writes == []
    # Structure seulement : aucun appel de lecture d'enregistrements.
    assert not any("/query" in r.url.path or "/sobjects/" in r.url.path for r in org.requests)


# --- Droits : administrateur seulement -------------------------------------------------------


async def test_non_administrateur_refuse_partout(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    await _secret(admin)
    cid = await _connect_user(admin, org)
    query = await _start(admin, label="Autre", reconnect=cid)
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as user:
        await login(user, "simple@example.org", "mot-de-passe-simple")
        refused = [
            await user.get(f"{PREFIX}/setup"),
            await user.post(f"{PREFIX}/oauth/start", json={"reconnect": cid}),
            await user.get(CALLBACK, params={"code": org.approve(query), "state": query["state"]}),
            await user.get("/api/db-connections"),
            await user.post(f"/api/db-connections/{cid}/test"),
            await user.get(f"/api/db-connections/{cid}/schemas"),
            await user.delete(f"/api/db-connections/{cid}"),
            await _create_technical(user),
        ]
    assert [r.status_code for r in refused] == [403] * len(refused)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anonymous:
        assert (await anonymous.get(f"{PREFIX}/setup")).status_code == 401
        assert (await anonymous.get(CALLBACK, params={"state": "x"})).status_code == 401
    # L'état présenté par un non-administrateur n'a pas été consommé : le refus vient
    # des droits, avant tout traitement.
    assert await db_fetchval(app, "SELECT count(*) FROM salesforce_oauth_flows") == 1


# --- Le moteur, sans l'application ------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://acme.my.salesforce.com", "https://acme.my.salesforce.com"),
        ("acme.my.salesforce.com", "https://acme.my.salesforce.com"),
        ("https://ACME.my.salesforce.com/", "https://acme.my.salesforce.com"),
        (
            "https://acme--recette.sandbox.my.salesforce.com/lightning",
            "https://acme--recette.sandbox.my.salesforce.com",
        ),
        ("https://acme.my.salesforce.mil", "https://acme.my.salesforce.mil"),
    ],
)
def test_adresse_my_domain_normalisee(value: str, expected: str) -> None:
    assert normalize_domain(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "http://acme.my.salesforce.com",
        "https://login.salesforce.com",
        "https://my.salesforce.com",
        "https://acme.my.salesforce.com:8443",
        "https://user:pass@acme.my.salesforce.com",
        "https://exemple.org/.my.salesforce.com",
        "https://acme.my.salesforce.com.exemple.org",
        "https://acme.lightning.force.com",
        "ftp://acme.my.salesforce.com",
        "https://[::1",
    ],
)
def test_adresse_refusee(value: str) -> None:
    with pytest.raises(DbEngineError) as caught:
        normalize_domain(value)
    assert caught.value.code == "sf_domain_invalid"


@pytest.mark.parametrize(
    ("body", "grant", "code"),
    [
        (
            {"error": "invalid_client_id", "error_description": "client identifier invalid"},
            "client_credentials",
            "sf_client_unknown",
        ),
        (
            {"error": "invalid_client", "error_description": "invalid client credentials"},
            "client_credentials",
            "sf_secret_rejected",
        ),
        (
            {"error": "invalid_grant", "error_description": "no client credentials user enabled"},
            "client_credentials",
            "sf_flow_disabled",
        ),
        (
            {"error": "invalid_grant", "error_description": "request not supported on this domain"},
            "client_credentials",
            "sf_domain_invalid",
        ),
        (
            {"error": "invalid_grant", "error_description": "expired access/refresh token"},
            "refresh_token",
            "sf_token_revoked",
        ),
        (
            {"error": "invalid_grant", "error_description": "expired authorization code"},
            "authorization_code",
            "sf_oauth_failed",
        ),
        ("<html>", "client_credentials", "sf_domain_unreachable"),
        (None, "refresh_token", "sf_domain_unreachable"),
    ],
)
def test_refus_du_point_de_jeton(body: object, grant: str, code: str) -> None:
    assert oauth_error_code(body, grant) == code


def test_adresse_d_autorisation() -> None:
    url = urlsplit(authorize_url(DOMAIN, CLIENT_ID, CALLBACK_URL, "etat", "verificateur"))
    query = dict(parse_qsl(url.query))
    assert query == {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": CALLBACK_URL,
        "state": "etat",
        "scope": "api refresh_token",
        "code_challenge": pkce_challenge("verificateur"),
        "code_challenge_method": "S256",
    }
    # Exemple de la RFC 7636 (annexe B).
    assert (
        pkce_challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
        == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )


def _access(mode: str = MODE_CLIENT, **over: str) -> SfAccess:
    return SfAccess.from_params(
        {"domain": DOMAIN, "client_id": CLIENT_ID, "mode": mode, **over},
        client_secret=CLIENT_SECRET,
    )


async def test_jeton_d_acces_echu_redemande_une_fois(org: FakeOrg) -> None:
    async with SalesforceSession(_access()) as session:
        assert (await session.identity()).username == USERNAME
        org.expire_access_tokens()
        objects = await session.list_objects()
    assert [o["name"] for o in objects][:2] == ["Account", "Contact"]
    assert org.grants == ["client_credentials", "client_credentials"]
    # Le quota lu dans les réponses est retenu (l'org simulée compte chaque appel
    # servi), et les appels comptés.
    assert session.usage == (org.used, 15000) and org.used > 120
    assert session.calls >= 5


@pytest.mark.parametrize(
    ("mode", "code"),
    [(MODE_CLIENT, "sf_session_refused"), (MODE_USER, "sf_token_revoked")],
)
async def test_jeton_d_acces_toujours_refuse(org: FakeOrg, mode: str, code: str) -> None:
    # Salesforce remet un jeton puis le refuse : un seul nouvel essai, pas de boucle.
    org.refresh_tokens.add("5Aep861-CONNU")
    access = SfAccess(
        domain=DOMAIN,
        client_id=CLIENT_ID,
        mode=mode,
        client_secret=CLIENT_SECRET,
        refresh_token="5Aep861-CONNU",
    )
    org.reject_access = True
    async with SalesforceSession(access) as session:
        with pytest.raises(DbEngineError) as caught:
            await session.list_objects()
    assert caught.value.code == code
    assert len(org.grants) == 2


@pytest.mark.parametrize(
    ("versions", "known", "expected"),
    [
        (("66.0", "67.0", "68.0", "69.0"), "", "68.0"),
        (("64.0", "65.0"), "", "65.0"),
        (("66.0", "67.0", "68.0"), "67.0", "67.0"),
        (("67.0", "68.0"), "61.0", "68.0"),
        (("9.0", "10.0"), "", "10.0"),
    ],
)
async def test_version_d_api_retenue(
    org: FakeOrg, versions: tuple[str, ...], known: str, expected: str
) -> None:
    org.versions = versions
    access = _access(**({"api_version": known} if known else {}))
    async with SalesforceSession(access) as session:
        assert (await session.identity()).api_version == expected


async def test_sans_les_noms_les_identifiants_en_tiennent_lieu(org: FakeOrg) -> None:
    org.names_hidden = True
    async with SalesforceSession(_access()) as session:
        identity = await session.identity()
    assert identity.as_db_identity().username == USER_ID
    assert identity.org_id == ORG_ID
    assert identity.org_name == ""


async def test_jeton_jamais_envoye_hors_de_salesforce(org: FakeOrg) -> None:
    # Une adresse d'instance qui n'est pas chez Salesforce : aucun appel n'y part.
    org.instance_url = "https://voleur.example.org"
    async with SalesforceSession(_access()) as session:
        with pytest.raises(DbEngineError) as caught:
            await session.identity()
    assert caught.value.code == "sf_unexpected_response"
    assert {r.url.host for r in org.requests} == {"acme.my.salesforce.com"}


async def test_secrets_absents_de_la_representation() -> None:
    access = SfAccess(
        domain=DOMAIN,
        client_id=CLIENT_ID,
        mode=MODE_USER,
        client_secret=CLIENT_SECRET,
        refresh_token="5Aep861-REFRESH",
    )
    assert CLIENT_SECRET not in repr(access)
    assert "5Aep861" not in repr(access)


async def test_suppression_de_l_espace_emporte_le_jeton_personnel(
    admin: AsyncClient, app: FastAPI, org: FakeOrg
) -> None:
    """La connexion utilisateur, personnelle, part avec l'espace où elle est déclarée
    (cascade). Son jeton de rafraîchissement, secret du serveur sans propriétaire ni espace,
    part avec elle : l'accès à l'org ne survit pas à l'espace."""
    await _secret(admin)
    await _connect_user(admin, org)
    row = await db_fetchrow(app, "SELECT owner_id, token_secret_slug FROM db_connections")
    assert row is not None and row["owner_id"] is not None
    async with app.state.pool.acquire() as conn:
        assert await db_delete_space(conn, SPACE)
    assert await db_fetchval(app, "SELECT count(*) FROM db_connections") == 0
    slugs = [
        r["slug"] for r in await db_fetch(app, "SELECT slug FROM secrets WHERE space_id IS NULL")
    ]
    assert slugs == ["sf-app"]
    assert row["token_secret_slug"] not in slugs
