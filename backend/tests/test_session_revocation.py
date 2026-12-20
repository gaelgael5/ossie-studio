"""Ticket M2 (recherche de failles du 17/12/2026) : un accès volé ne survit pas à la
réaction de la victime ou de l'administrateur.

- « Se déconnecter » révoque la session côté serveur : une copie du cookie n'est plus
  reconnue, les autres appareils de la personne restent connectés.
- Réinitialiser le mot de passe coupe aussi les connexions OAuth et les jetons des
  compagnons.
- Un administrateur peut désactiver un compte : plus de connexion, tout ce qui agit en son
  nom est coupé ; il peut le réactiver.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.companions.service import db_issue_mcp_token, resolve_companion_token
from ossie_studio.crypto import SecretValue
from ossie_studio.oauth.service import (
    db_issue_tokens,
    db_upsert_connection,
    resolve_oauth_token,
)
from ossie_studio.signup import service as signup_service
from tests.conftest import ADMIN_EMAIL, bootstrap_admin, create_plain_user, db_fetchval, login

RESOURCE = "https://ossie.example.org/mcp"
EMAIL = "ana@example.org"
PASSWORD = "motdepasse-solide-1"


def _browser(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def ana_id(client: AsyncClient, app: FastAPI) -> uuid.UUID:
    """Administrateur connecté sur `client` ; Ana, compte à mot de passe."""
    await bootstrap_admin(client)
    await create_plain_user(app, EMAIL, PASSWORD)
    found = await db_fetchval(app, "SELECT id FROM users WHERE email = $1", EMAIL)
    assert isinstance(found, uuid.UUID)
    return found


@dataclass
class Access:
    oauth: str
    companion: SecretValue


async def _grant(app: FastAPI, user_id: uuid.UUID) -> Access:
    """Ce que Mallory obtient avec le mot de passe d'Ana : une connexion OAuth (un agent
    MCP) et un jeton de compagnon, tous deux valides."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO oauth_clients (client_id, client_name, metadata) "
            "VALUES ('agent-x', 'Agent', '{}'::jsonb) ON CONFLICT DO NOTHING"
        )
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) "
            "VALUES ('agent-ana', '{}', true) RETURNING id"
        )
        connection = await db_upsert_connection(conn, user_id, "agent-x", profile)
        oauth = await db_issue_tokens(conn, connection, [], RESOURCE)
        await conn.execute(
            "INSERT INTO companion_acceptances (companion_id) VALUES ('compagnon-x') "
            "ON CONFLICT DO NOTHING"
        )
        await conn.execute(
            "INSERT INTO companion_links (user_id, companion_id) VALUES ($1, 'compagnon-x') "
            "ON CONFLICT DO NOTHING",
            user_id,
        )
        companion = await db_issue_mcp_token(conn, user_id, "compagnon-x", RESOURCE)
        access = Access(oauth.access_token, companion)
    assert await _still_works(app, access) == (True, True)
    return access


async def _still_works(app: FastAPI, access: Access) -> tuple[bool, bool]:
    async with app.state.pool.acquire() as conn:
        oauth = await resolve_oauth_token(conn, access.oauth, RESOURCE)
        companion = await resolve_companion_token(conn, access.companion.reveal(), RESOURCE)
    return oauth is not None, companion is not None


async def _authenticated(browser: AsyncClient) -> bool:
    return bool((await browser.get("/api/session")).json()["authenticated"])


# --- « Se déconnecter » ----------------------------------------------------------------------


async def test_deconnexion_revoque_la_copie_du_cookie_et_garde_les_autres_appareils(
    app: FastAPI, ana_id: uuid.UUID
) -> None:
    async with _browser(app) as shared, _browser(app) as mallory, _browser(app) as phone:
        await login(shared, EMAIL, PASSWORD)
        await login(phone, EMAIL, PASSWORD)
        # Mallory copie le cookie de session du poste partagé, avant la déconnexion.
        mallory.cookies.update(shared.cookies)
        assert await _authenticated(mallory)

        assert (await shared.post("/api/logout")).status_code == 200

        assert not await _authenticated(shared)
        assert not await _authenticated(mallory)
        # L'autre appareil d'Ana reste connecté : seule cette session est fermée.
        assert await _authenticated(phone)


async def test_session_d_avant_les_identifiants_fermee_avec_toutes_les_autres(
    app: FastAPI, ana_id: uuid.UUID
) -> None:
    """Une session ouverte avant ce mécanisme n'a pas d'identifiant : la déconnexion ne
    peut pas la viser seule, toutes celles du compte sont coupées."""
    from ossie_studio.auth import sessions

    async with _browser(app) as legacy, _browser(app) as mallory, _browser(app) as other:
        real_open = sessions.open_session

        def open_without_id(request: object, user_id: uuid.UUID) -> None:
            real_open(request, user_id)  # type: ignore[arg-type]
            request.session.pop(sessions.SESSION_ID)  # type: ignore[attr-defined]

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("ossie_studio.api.session.open_session", open_without_id)
            await login(legacy, EMAIL, PASSWORD)
        await login(other, EMAIL, PASSWORD)
        mallory.cookies.update(legacy.cookies)

        await legacy.post("/api/logout")

        assert not await _authenticated(mallory)
        assert not await _authenticated(other)


# --- Mot de passe réinitialisé ---------------------------------------------------------------


async def test_reinitialisation_coupe_connexions_oauth_et_jetons_du_compagnon(
    app: FastAPI, client: AsyncClient, ana_id: uuid.UUID
) -> None:
    access = await _grant(app, ana_id)
    async with app.state.pool.acquire() as conn:
        token = await signup_service._new_token(
            conn, signup_service.RESET, EMAIL, 30, user_id=ana_id
        )
    done = await client.post(
        "/api/auth/password/reset", json={"token": token, "password": "nouveau-mot-de-passe"}
    )
    assert done.status_code == 200, done.text
    assert await _still_works(app, access) == (False, False)
    assert (
        await db_fetchval(
            app,
            "SELECT count(*) FROM oauth_connections WHERE user_id = $1 AND revoked_at IS NULL",
            ana_id,
        )
        == 0
    )


# --- Compte désactivé ------------------------------------------------------------------------


async def test_compte_desactive_ne_se_connecte_plus_et_tout_est_coupe(
    app: FastAPI, client: AsyncClient, ana_id: uuid.UUID
) -> None:
    access = await _grant(app, ana_id)
    async with _browser(app) as ana:
        await login(ana, EMAIL, PASSWORD)

        disabled = await client.put(f"/api/users/{ana_id}/disabled", json={"disabled": True})

        assert disabled.status_code == 200, disabled.text
        assert not await _authenticated(ana)
        refused = await ana.post("/api/login", json={"email": EMAIL, "password": PASSWORD})
        assert refused.status_code == 401
        assert refused.json()["error"] == "invalid_credentials"
        assert await _still_works(app, access) == (False, False)

        # Réactivé : Ana se connecte de nouveau ; ce qui a été coupé ne revient pas.
        enabled = await client.put(f"/api/users/{ana_id}/disabled", json={"disabled": False})
        assert enabled.status_code == 200, enabled.text
        await login(ana, EMAIL, PASSWORD)
        assert await _authenticated(ana)
        assert await _still_works(app, access) == (False, False)
    changes = await db_fetchval(
        app,
        "SELECT string_agg(detail->>'change', ',' ORDER BY at) FROM audit_log "
        "WHERE object_id = $1 AND detail ? 'change'",
        str(ana_id),
    )
    assert changes == "disabled,enabled"


async def test_desactiver_reserve_aux_administrateurs_et_jamais_soi_meme(
    app: FastAPI, client: AsyncClient, ana_id: uuid.UUID
) -> None:
    admin_id = await db_fetchval(app, "SELECT id FROM users WHERE is_bootstrap")
    self_disable = await client.put(f"/api/users/{admin_id}/disabled", json={"disabled": True})
    assert self_disable.status_code == 409
    assert self_disable.json()["error"] == "account_disable_self"
    unknown = await client.put(f"/api/users/{uuid.uuid4()}/disabled", json={"disabled": True})
    assert unknown.status_code == 404
    async with _browser(app) as ana:
        await login(ana, EMAIL, PASSWORD)
        forbidden = await ana.put(f"/api/users/{admin_id}/disabled", json={"disabled": True})
        assert forbidden.status_code == 403
    assert await db_fetchval(app, "SELECT count(*) FROM users WHERE disabled_at IS NOT NULL") == 0


async def test_jetons_refuses_si_le_compte_est_desactive_sans_revocation(
    app: FastAPI, client: AsyncClient, ana_id: uuid.UUID
) -> None:
    """Seconde barrière (décision de Gael, 20/12/2026) : la reconnaissance d'un jeton OAuth
    ou du compagnon relit l'état du compte, même si sa révocation n'a pas eu lieu."""
    access = await _grant(app, ana_id)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE users SET disabled_at = now() WHERE id = $1", ana_id)
    assert await _still_works(app, access) == (False, False)


async def test_liste_des_utilisateurs_montre_le_compte_desactive(
    client: AsyncClient, ana_id: uuid.UUID
) -> None:
    """L'écran d'administration montre l'état, pour proposer « Réactiver »."""
    await client.put(f"/api/users/{ana_id}/disabled", json={"disabled": True})
    users = {u["email"]: u for u in (await client.get("/api/users")).json()["users"]}
    assert users[EMAIL]["disabled_at"] is not None
    assert users[ADMIN_EMAIL]["disabled_at"] is None
