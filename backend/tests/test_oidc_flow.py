from __future__ import annotations

import uuid

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from ossie_studio.models import ROLE_ADMIN
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    bootstrap_admin,
    db_fetch,
    db_fetchval,
    login,
    wire_fake_idp,
)
from tests.fake_idp import FakeIdP, split_query

ISSUER = "http://idp.test/realms/test"
SECRET = "client-secret-ultra-confidentiel"


@pytest.fixture
def idp() -> FakeIdP:
    return FakeIdP()


@pytest.fixture
async def flow(
    client: AsyncClient, app: FastAPI, idp: FakeIdP
) -> tuple[AsyncClient, FakeIdP, uuid.UUID]:
    """App amorcée, connecteur ajouté, prête pour un login OIDC."""
    wire_fake_idp(app, idp.app())
    await bootstrap_admin(client)
    await client.post(
        "/api/secrets",
        json={"slug": "oidc-sec", "label": "Secret IdP", "category": "oidc", "value": SECRET},
    )
    await client.post(
        "/api/oidc/connectors",
        json={
            "label": "Mon IdP",
            "issuer": ISSUER,
            "client_id": "client-x",
            "client_secret_slug": "oidc-sec",
            "scopes": "openid email profile",
        },
    )
    connector_id = await db_fetchval(app, "SELECT id FROM oidc_connectors")
    await client.post("/api/logout")
    return client, idp, connector_id


async def _run_login(client: AsyncClient, idp: FakeIdP, connector_id: uuid.UUID) -> object:
    """Déroule login → autorisation (faux IdP) → callback, comme un navigateur."""
    start = await client.get(f"/auth/oidc/{connector_id}/login")
    assert start.status_code == 303
    authz_url = start.headers["location"]
    async with AsyncClient(
        transport=ASGITransport(app=idp.app()), base_url="http://idp.test"
    ) as idp_client:
        redirect = await idp_client.get(authz_url)
    callback_url = redirect.headers["location"]
    return await client.get(callback_url)


async def test_login_complet_nouvel_arrivant_cree_un_compte(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    client, idp, connector_id = flow
    idp.set_next_user(sub="sub-neuf", email="neuf@example.org", email_verified=True)
    response = await _run_login(client, idp, connector_id)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    session = (await client.get("/api/session")).json()
    assert session["authenticated"] is True
    assert session["user"]["email"] == "neuf@example.org"
    assert len(await db_fetch(app, "SELECT id FROM users")) == 2


async def test_login_complet_admin_garde_son_role(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    """Le connecteur déclare le domaine de l'adresse de l'administrateur : il fait autorité
    sur elle, le pont email peut atteindre ce compte (sinon refusé, voir
    `test_oidc_reglages_admin.py`)."""
    client, idp, connector_id = flow
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    routed = await client.put(
        f"/api/oidc/connectors/{connector_id}/login-routing",
        json={"email_domains": "example.org"},
    )
    assert routed.status_code == 200, routed.text
    await client.post("/api/logout")
    idp.set_next_user(sub="sub-admin", email=ADMIN_EMAIL, email_verified=True)
    response = await _run_login(client, idp, connector_id)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    users = await db_fetch(app, "SELECT role FROM users")
    assert len(users) == 1  # pas de doublon : rattaché au compte admin
    assert users[0]["role"] == ROLE_ADMIN


async def test_login_complet_email_non_verifie_refuse(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    """Une configuration à domaine existe : une adresse non vérifiée n'en profite jamais."""
    from tests.test_signup_configs import _config

    client, idp, connector_id = flow
    await _config(app, ["example.org"])
    idp.set_next_user(sub="sub-x", email="neuf@example.org", email_verified=False)
    response = await _run_login(client, idp, connector_id)
    assert response.status_code == 303
    assert split_query(response.headers["location"])["error"] == "oidc_email_unverified"


async def test_login_complet_email_non_verifie_sans_configuration_accepte(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    """Gael, 05/12/2026 : « oui on accepte s'il s'est connecté en oidc. » Sans aucune
    configuration, le compte est créé, sans équipe."""
    client, idp, connector_id = flow
    idp.set_next_user(sub="sub-z", email="neuf@example.org", email_verified=False)
    response = await _run_login(client, idp, connector_id)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    teams = await db_fetchval(
        app,
        "SELECT count(*) FROM user_teams ut JOIN users u ON u.id = ut.user_id "
        "WHERE u.email = 'neuf@example.org'",
    )
    assert teams == 0


async def test_login_complet_domaine_non_couvert_refuse(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    """Ticket 572f1c2e : des configurations d'inscription existent et aucune ne couvre
    l'arrivant → retour à la connexion avec un code traduit, aucun compte créé."""
    from tests.test_signup_configs import _config, _team

    client, idp, connector_id = flow
    await _config(app, ["ailleurs.fr"], team=await _team(app, "T"))
    idp.set_next_user(sub="sub-y", email="neuf@example.org", email_verified=True)
    response = await _run_login(client, idp, connector_id)
    assert split_query(response.headers["location"])["error"] == "oidc_signup_refused"
    assert len(await db_fetch(app, "SELECT id FROM users")) == 1


async def test_deuxieme_login_email_change_meme_compte(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    client, idp, connector_id = flow
    idp.set_next_user(sub="sub-stable", email="personne@example.org", email_verified=True)
    await _run_login(client, idp, connector_id)
    await client.post("/api/logout")
    idp.set_next_user(sub="sub-stable", email="personne-renommee@example.org", email_verified=True)
    response = await _run_login(client, idp, connector_id)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    identities = await db_fetch(app, "SELECT id FROM user_identities")
    assert len(identities) == 1  # retrouvé par (issuer, sub), aucun doublon


async def _down(_: object) -> Response:
    return Response("indisponible", status_code=503)


@pytest.mark.parametrize("panne", ["injoignable", "autre_emetteur"])
async def test_decouverte_en_panne_au_retour_ramene_a_la_connexion(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI, panne: str
) -> None:
    """Ticket 626fd6aa : la découverte qui échoue au retour donnait une page 500."""
    client, idp, connector_id = flow
    idp.set_next_user(sub="sub-p", email="panne@example.org", email_verified=True)
    start = await client.get(f"/auth/oidc/{connector_id}/login")
    async with AsyncClient(
        transport=ASGITransport(app=idp.app()), base_url="http://idp.test"
    ) as idp_client:
        callback_url = (await idp_client.get(start.headers["location"])).headers["location"]
    if panne == "injoignable":
        wire_fake_idp(app, Starlette(routes=[Route("/{path:path}", _down)]))
    else:
        idp.issuer = "http://idp.test/realms/autre"
    response = await client.get(callback_url)
    assert response.status_code == 303
    assert split_query(response.headers["location"])["error"] == "oidc_issuer_unreachable"
    assert (await client.get("/api/session")).json()["authenticated"] is False
    # L'état du parcours est consommé : le même retour ne peut pas être rejoué.
    again = await client.get(callback_url)
    assert split_query(again.headers["location"])["error"] == "oidc_flow_invalid"


async def _callback_url(client: AsyncClient, idp: FakeIdP, connector_id: uuid.UUID) -> str:
    idp.set_next_user(sub="sub-r", email="retour@example.org", email_verified=True)
    start = await client.get(f"/auth/oidc/{connector_id}/login")
    async with AsyncClient(
        transport=ASGITransport(app=idp.app()), base_url="http://idp.test"
    ) as idp_client:
        return str((await idp_client.get(start.headers["location"])).headers["location"])


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def warning(self, event: str, **fields: object) -> None:
        self.events.append((event, fields))

    def info(self, event: str, **fields: object) -> None:
        self.events.append((event, fields))


async def _refused_then_consumed(client: AsyncClient, callback_url: str, code: str) -> None:
    response = await client.get(callback_url)
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert split_query(location)["error"] == code
    assert SECRET not in location
    assert (await client.get("/api/session")).json()["authenticated"] is False
    again = await client.get(callback_url)
    assert split_query(again.headers["location"])["error"] == "oidc_flow_invalid"


async def test_secret_client_indechiffrable_au_retour_ramene_a_la_connexion(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 35e6323c : le secret du client ne se déchiffre plus (clé de chiffrement
    changée) ; avant, `DecryptionFailedError` donnait une page 500 et l'état restait."""
    from ossie_studio.oidc import login_routes

    client, idp, connector_id = flow
    callback_url = await _callback_url(client, idp, connector_id)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE secrets SET value_encrypted = 'illisible'::bytea WHERE slug = 'oidc-sec'"
        )
    recorder = _Recorder()
    monkeypatch.setattr(login_routes, "log", recorder)
    await _refused_then_consumed(client, callback_url, "oidc_client_secret_unreadable")
    assert ("oidc_client_secret_unreadable", {"connector_id": str(connector_id)}) in (
        recorder.events
    )


async def test_secret_client_d_un_connecteur_insupprimable(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    """Ticket 2b73e7cb (Examen) : le secret désigné par un connecteur ne peut pas être
    supprimé (clé étrangère `fk_oidc_connectors_secret`, ON DELETE RESTRICT, migration
    0016 ; l'API refuse en amont par `secret_in_use`). Le retour OIDC ne peut donc pas
    rencontrer `SecretNotFoundError` par une suppression."""
    async with app.state.pool.acquire() as conn:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await conn.execute("DELETE FROM secrets WHERE slug = 'oidc-sec'")
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'oidc-sec'") == 1


async def test_secret_client_introuvable_au_retour_ramene_a_la_connexion(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Décision de Gael, ticket 2b73e7cb : rattrapage défensif. La clé étrangère empêche de
    supprimer le secret d'un connecteur, mais une course (connecteur repointé puis ancien
    secret supprimé pendant le retour) fait lever `SecretNotFoundError` : même retour que
    le secret indéchiffrable, état consommé ; avant, page 500."""
    from ossie_studio.oidc import login_routes
    from ossie_studio.secretstore.service import SecretNotFoundError

    client, idp, connector_id = flow
    callback_url = await _callback_url(client, idp, connector_id)

    async def vanished(_conn: object, _crypto: object, slug: str, **_: object) -> object:
        raise SecretNotFoundError(slug)

    monkeypatch.setattr(login_routes, "resolve_secret_value", vanished)
    recorder = _Recorder()
    monkeypatch.setattr(login_routes, "log", recorder)
    await _refused_then_consumed(client, callback_url, "oidc_client_secret_unreadable")
    assert ("oidc_client_secret_unreadable", {"connector_id": str(connector_id)}) in (
        recorder.events
    )


@pytest.mark.parametrize(
    "jwks", ['{"keys": [{"n": "x"}]}', '{"autre": 1}', "[1]", '"texte"', "pas du json"]
)
async def test_jwks_mal_forme_au_retour_ramene_a_la_connexion(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID],
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    jwks: str,
) -> None:
    """Ticket 35e6323c : un JWKS mal formé (clé sans `kty`, sans `keys`, pas un objet,
    pas du JSON) ramène à la connexion avec un code distinct du secret illisible ;
    avant, l'erreur de joserfc donnait une page 500."""
    from ossie_studio.oidc import login_routes

    client, idp, connector_id = flow
    callback_url = await _callback_url(client, idp, connector_id)

    async def broken(_: object) -> Response:
        return Response(jwks, media_type="application/json")

    wire_fake_idp(
        app,
        Starlette(
            routes=[
                Route("/realms/test/.well-known/openid-configuration", idp._discovery),
                Route("/jwks", broken),
                Route("/token", idp._token, methods=["POST"]),
            ]
        ),
    )
    recorder = _Recorder()
    monkeypatch.setattr(login_routes, "log", recorder)
    await _refused_then_consumed(client, callback_url, "oidc_issuer_unreachable")
    assert [e for e, _f in recorder.events] == ["oidc_jwks_invalid"]


async def test_login_oidc_d_un_compte_desactive_refuse(
    flow: tuple[AsyncClient, FakeIdP, uuid.UUID], app: FastAPI
) -> None:
    """Ticket M2 : un compte désactivé par un administrateur ne se connecte plus, même
    par son fournisseur d'identité."""
    client, idp, connector_id = flow
    idp.set_next_user(sub="sub-coupe", email="coupe@example.org", email_verified=True)
    await _run_login(client, idp, connector_id)
    await client.post("/api/logout")
    await db_fetchval(
        app, "UPDATE users SET disabled_at = now() WHERE email = 'coupe@example.org' RETURNING 1"
    )
    response = await _run_login(client, idp, connector_id)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?error=oidc_account_disabled"
    assert (await client.get("/api/session")).json()["authenticated"] is False
