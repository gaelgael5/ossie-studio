"""Le droit délégué `oidc:write` ne donne plus de session sur le compte administrateur.

L'attaque : un compte qui gère les connecteurs OIDC sans être administrateur déclarait un
connecteur vers un fournisseur d'identité qu'il contrôle, en choisissant un secret de client
partagé. Ce fournisseur affirmait l'adresse de l'administrateur, « vérifiée » : le pont email
rattachait l'identité au compte de l'administrateur et ouvrait sa session. Le secret du
client partait au passage au point /token de ce fournisseur. Même chose, par un connecteur
existant, en changeant ses domaines (l'écran de connexion y envoie les personnes de ces
domaines) ou ses revendications (une revendication que la personne règle elle-même chez le
fournisseur la fait correspondre au profil, ou à l'équipe, d'un administrateur).

La correction, en deux couches :
- déclarer un connecteur, et changer ce qui décide qui se connecte ou où part le secret
  (domaines, phrase de connexion, revendications des rôles et de l'équipe), est réservé à
  l'administrateur ; `oidc:write` garde les gestes sans danger (correspondances dans ses
  propres droits, ordre, suppression) ;
- un fournisseur ne se rattache jamais par l'email à un compte administrateur, sauf s'il fait
  autorité sur le domaine de l'adresse : domaine déclaré sur le connecteur, ce qu'un
  administrateur seul peut faire (cas accepté : `test_oidc_flow.py`,
  `test_login_complet_admin_garde_son_role`).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from starlette.requests import Request
from starlette.responses import Response as StarletteResponse

from ossie_studio.oidc.claims import VerifiedClaims
from ossie_studio.oidc.linking import LinkOutcome
from ossie_studio.oidc.service import resolve_federated_login
from tests.conftest import (
    ADMIN_EMAIL,
    bootstrap_admin,
    create_plain_user,
    db_fetchrow,
    db_fetchval,
    login,
    wire_fake_idp,
)
from tests.fake_idp import FakeIdP

ISSUER = "http://idp.test/realms/test"
PASSWORD = "mot-de-passe-solide"
SECRET_VALUE = "valeur-du-secret-du-client"
_MANAGER = ["oidc:read", "oidc:write", "profiles:read"]


class RecordingIdP(FakeIdP):
    """Le fournisseur de l'attaquant : note ce que le serveur envoie à son point /token."""

    def __init__(self) -> None:
        super().__init__()
        self.received: list[dict[str, str]] = []

    async def _token(self, request: Request) -> StarletteResponse:  # type: ignore[override]
        form = await request.form()
        self.received.append({key: str(value) for key, value in form.items()})
        return await super()._token(request)


async def _profile(app: FastAPI, caps: list[str]) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"Profil {uuid.uuid4().hex[:6]}",
            caps,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _person(app: FastAPI, email: str, profile_id: uuid.UUID | None) -> uuid.UUID:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile_id
        )
    assert isinstance(user_id, uuid.UUID)
    return user_id


async def _shared_oidc_secret(admin: AsyncClient) -> str:
    """Un secret OIDC de l'administrateur, partagé pour que d'autres puissent le choisir,
    vers le seul fournisseur de test (sa cible, faille H4)."""
    created = await admin.post(
        "/api/secrets",
        json={
            "slug": "oidc-commun",
            "label": "Secret IdP",
            "category": "oidc",
            "value": SECRET_VALUE,
        },
    )
    assert created.status_code == 201, created.text
    shared = await admin.put("/api/secrets/oidc-commun/shared", json={"shared": True})
    assert shared.status_code == 200, shared.text
    targets = await admin.put("/api/secrets/oidc-commun/targets", json={"targets": [ISSUER]})
    assert targets.status_code == 200, targets.text
    return "oidc-commun"


def _connector_body(secret_slug: str) -> dict[str, str]:
    return {
        "label": "Partenaire",
        "issuer": ISSUER,
        "client_id": "client-x",
        "client_secret_slug": secret_slug,
        "scopes": "openid email profile",
    }


async def _admin_connector(admin: AsyncClient) -> uuid.UUID:
    secret = await _shared_oidc_secret(admin)
    created = await admin.post("/api/oidc/connectors", json=_connector_body(secret))
    assert created.status_code == 201, created.text
    return uuid.UUID(created.json()["id"])


async def _federated_login(
    app: FastAPI, idp: FakeIdP, connector_id: uuid.UUID
) -> tuple[Response, dict[str, Any]]:
    """Un navigateur anonyme passe par le fournisseur (départ, autorisation, retour) : la
    réponse du retour, puis la session qu'il a ensuite."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as browser:
        start = await browser.get(f"/auth/oidc/{connector_id}/login")
        assert start.status_code == 303, start.text
        async with AsyncClient(
            transport=ASGITransport(app=idp.app()), base_url="http://idp.test"
        ) as idp_client:
            back = (await idp_client.get(start.headers["location"])).headers["location"]
        done = await browser.get(back)
        session: dict[str, Any] = (await browser.get("/api/session")).json()
        return done, session


def _refused(response: Response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["error"] == "forbidden"


async def test_oidc_write_ne_declare_pas_un_fournisseur_pour_prendre_le_compte_admin(
    app: FastAPI, client: AsyncClient
) -> None:
    """Mallory gère les connecteurs (`oidc:write`) sans être administratrice. Elle déclare
    un connecteur vers SON fournisseur, avec le secret partagé de l'administrateur : la
    déclaration est refusée, rien n'est écrit, et son fournisseur ne reçoit jamais le secret
    (avant la correction : connecteur créé, puis session ouverte sur le compte admin)."""
    idp = RecordingIdP()
    wire_fake_idp(app, idp.app())
    await bootstrap_admin(client)
    secret = await _shared_oidc_secret(client)
    await client.post("/api/logout")

    await _person(app, "mallory@example.com", await _profile(app, _MANAGER))
    await login(client, "mallory@example.com", PASSWORD)
    _refused(await client.post("/api/oidc/connectors", json=_connector_body(secret)))
    assert await db_fetchval(app, "SELECT count(*) FROM oidc_connectors") == 0
    assert idp.received == []


async def test_oidc_write_ne_change_ni_qui_se_connecte_ni_ou_part_le_secret(
    app: FastAPI, client: AsyncClient
) -> None:
    """Sur le connecteur d'un administrateur, Mallory ne peut ni s'approprier un domaine
    d'email (l'écran de connexion y enverrait ces personnes), ni changer la phrase de
    connexion, ni faire lire les rôles ou l'équipe dans une revendication qu'une personne
    règle elle-même chez le fournisseur, ni faire sonder une adresse de découverte."""
    wire_fake_idp(app, FakeIdP().app())
    await bootstrap_admin(client)
    connector_id = await _admin_connector(client)
    await client.put(
        f"/api/oidc/connectors/{connector_id}/roles-claim", json={"roles_claim": "groups"}
    )
    await client.put(
        f"/api/oidc/connectors/{connector_id}/team-claim", json={"team_claim": "department"}
    )
    await client.post("/api/logout")

    await _person(app, "mallory@example.com", await _profile(app, _MANAGER))
    await login(client, "mallory@example.com", PASSWORD)
    url = f"/api/oidc/connectors/{connector_id}"
    _refused(
        await client.put(
            f"{url}/login-routing",
            json={"email_domains": "example.org", "login_prompt": "Continuez ici"},
        )
    )
    _refused(await client.put(f"{url}/roles-claim", json={"roles_claim": "name"}))
    _refused(await client.put(f"{url}/team-claim", json={"team_claim": "name"}))
    _refused(
        await client.post(
            "/api/oidc/connectors/check-discovery", json={"issuer": "http://attacker.example"}
        )
    )
    row = await db_fetchrow(
        app,
        "SELECT email_domains, login_prompt, roles_claim, team_claim FROM oidc_connectors",
    )
    assert row is not None
    assert (list(row["email_domains"]), row["login_prompt"]) == ([], "")
    assert (row["roles_claim"], row["team_claim"]) == ("groups", "department")


async def test_oidc_write_garde_les_gestes_sans_danger(app: FastAPI, client: AsyncClient) -> None:
    """Ce qui reste à `oidc:write` : lire, ajouter une correspondance vers un profil dans
    ses propres droits (jamais l'Administrateur), la déplacer, la retirer, retirer un
    connecteur (une porte d'entrée en moins, jamais en plus)."""
    wire_fake_idp(app, FakeIdP().app())
    await bootstrap_admin(client)
    connector_id = await _admin_connector(client)
    await client.post("/api/logout")
    admin_profile = await db_fetchval(app, "SELECT id FROM profiles WHERE is_admin")
    within = await _profile(app, ["oidc:read"])

    await _person(app, "lea@example.com", await _profile(app, _MANAGER))
    await login(client, "lea@example.com", PASSWORD)
    url = f"/api/oidc/connectors/{connector_id}"
    assert (await client.get("/api/oidc/connectors")).status_code == 200
    beyond = await client.post(
        f"{url}/mappings", json={"role_value": "admins", "profile_id": str(admin_profile)}
    )
    assert (beyond.status_code, beyond.json()["error"]) == (403, "grant_exceeds_own_rights")
    ids = []
    for role in ("lecteurs", "libraires"):
        added = await client.post(
            f"{url}/mappings", json={"role_value": role, "profile_id": str(within)}
        )
        assert added.status_code == 201, added.text
        ids.append(added.json()["id"])
    assert (await client.put(f"{url}/mappings", json={"order": ids[::-1]})).status_code == 200
    assert (await client.delete(f"{url}/mappings/{ids[0]}")).status_code == 204
    assert (await client.delete(url)).status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM oidc_connectors") == 0


async def test_un_fournisseur_ne_se_rattache_pas_par_l_email_au_compte_admin(
    app: FastAPI, client: AsyncClient
) -> None:
    """Défense en profondeur : même sur un connecteur déclaré par l'administrateur (un
    partenaire, sans domaine), le fournisseur qui affirme l'adresse « vérifiée » de
    l'administrateur n'ouvre pas sa session et ne s'épingle pas à son compte. Un compte
    ordinaire se rattache toujours par son adresse vérifiée, comme avant."""
    idp = FakeIdP()
    wire_fake_idp(app, idp.app())
    await bootstrap_admin(client)
    connector_id = await _admin_connector(client)
    await client.post("/api/logout")

    idp.set_next_user(sub="attaquant-1", email=ADMIN_EMAIL, email_verified=True)
    done, session = await _federated_login(app, idp, connector_id)
    assert (done.status_code, done.headers["location"]) == (
        303,
        "/login?error=oidc_admin_link_refused",
    )
    assert session["authenticated"] is False
    assert await db_fetchval(app, "SELECT count(*) FROM user_identities") == 0

    lea = await _person(app, "lea@example.org", await _profile(app, ["oidc:read"]))
    idp.set_next_user(sub="lea-1", email="lea@example.org", email_verified=True)
    done, session = await _federated_login(app, idp, connector_id)
    assert (done.status_code, done.headers["location"]) == (303, "/")
    assert session["user"]["email"] == "lea@example.org"
    assert await db_fetchval(app, "SELECT user_id FROM user_identities") == lea


async def test_administrateur_par_une_equipe_protege_aussi(app: FastAPI) -> None:
    """Le profil Administrateur porté par une équipe compte autant que le profil personnel :
    pas de pont email vers ce compte sans domaine qui fasse autorité."""
    admin_profile = await db_fetchval(app, "SELECT id FROM profiles WHERE is_admin")
    user_id = await _person(app, "chef@example.org", None)
    async with app.state.pool.acquire() as conn:
        team_id = await conn.fetchval(
            "INSERT INTO teams (name, slug, profile_id) VALUES ('Direction', 'direction', $1) "
            "RETURNING id",
            admin_profile,
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            user_id,
            team_id,
        )
        claims = VerifiedClaims(subject="s-chef", email="chef@example.org", email_verified=True)
        refused = await resolve_federated_login(conn, ISSUER, claims, email_domains=["example.com"])
        assert refused.outcome is LinkOutcome.REFUSED_ADMIN_BRIDGE
        assert await conn.fetchval("SELECT count(*) FROM user_identities") == 0
        vouched = await resolve_federated_login(conn, ISSUER, claims, email_domains=["example.org"])
        assert (vouched.outcome, vouched.user_id) == (LinkOutcome.LINKED_EXISTING, user_id)
