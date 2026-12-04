"""Règles d'arrivée par domaine (epic 0b93ce3a, ticket 462a6bf1) : le paramétrage sur la
page Inscriptions et son application à la création d'un compte par inscription."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.signup import domain_rules
from ossie_studio.signup.domain_rules import RuleInput
from tests.conftest import bootstrap_admin, create_plain_user, db_fetch, db_fetchval, login
from tests.fake_listmonk import FakeListmonk
from tests.test_signup_flow import PASSWORD, _token, login_admin, ready  # noqa: F401
from tests.test_space_rights import _attach, _caps, _profile, _space


async def _team(app: FastAPI, name: str) -> uuid.UUID:
    value = await db_fetchval(
        app, "INSERT INTO teams (name, slug, origin) VALUES ($1, $1, 'manual') RETURNING id", name
    )
    assert isinstance(value, uuid.UUID)
    return value


async def _readers_team(app: FastAPI) -> tuple[uuid.UUID, uuid.UUID]:
    """« Équipe Lecteurs », rattachée à l'espace X avec le profil Lecteur."""
    team = await _team(app, "Équipe Lecteurs")
    space = await _space(app, "espace-x")
    await _attach(app, space, team, await _profile(app, "Lecteur", ["spaces:read"]))
    return team, space


async def _sign_up(client: AsyncClient, fake: FakeListmonk, email: str) -> str:
    asked = await client.post(
        "/api/auth/signup", json={"email": email, "display_name": "N", "password": PASSWORD}
    )
    assert asked.status_code == 200, asked.text
    return _token(fake.last_to(email))


async def _teams_of(app: FastAPI, email: str) -> list[tuple[str, str]]:
    rows = await db_fetch(
        app,
        "SELECT t.name, ut.origin FROM user_teams ut JOIN teams t ON t.id = ut.team_id "
        "JOIN users u ON u.id = ut.user_id WHERE lower(u.email) = lower($1)",
        email,
    )
    return [(r["name"], r["origin"]) for r in rows]


async def _save(client: AsyncClient, rules: list[dict[str, str]]) -> dict[str, object]:
    response = await client.put("/api/signup/domain-rules", json={"rules": rules})
    body = response.json()
    assert isinstance(body, dict)
    return {"status": response.status_code, **body}


# --- Paramétrage ---------------------------------------------------------------------------


async def test_regle_enregistree_normalisee_avec_les_acces_de_l_equipe(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    team, space = await _readers_team(app)
    saved = await _save(client, [{"domain": " @Exemple.FR ", "team_id": str(team)}])
    assert saved["status"] == 200, saved
    [rule] = saved["rules"]  # type: ignore[misc]
    assert rule["domain"] == "exemple.fr" and rule["team_name"] == "Équipe Lecteurs"
    assert rule["spaces"] == [{"space_id": str(space), "space": "espace-x", "profile": "Lecteur"}]
    # Les équipes proposées portent aussi leurs accès.
    [offered] = saved["teams"]  # type: ignore[misc]
    assert offered["id"] == str(team) and offered["spaces"][0]["profile"] == "Lecteur"
    assert (await client.get("/api/signup/domain-rules")).json()["rules"] == saved["rules"]
    # Journalisée (page Historique).
    assert (
        await db_fetchval(app, "SELECT count(*) FROM audit_log WHERE object_id = 'regles-domaine'")
        == 1
    )


@pytest.mark.parametrize(
    ("domains", "code", "value"),
    [
        (["exemple fr"], "signup_domain_invalid", "exemple fr"),
        (["a@b@c"], "signup_domain_invalid", "a@b@c"),
        (["exemple.fr", "EXEMPLE.fr"], "signup_rule_domain_duplicate", "exemple.fr"),
    ],
)
async def test_domaine_refuse_avec_la_valeur_fautive(
    client: AsyncClient, app: FastAPI, domains: list[str], code: str, value: str
) -> None:
    await bootstrap_admin(client)
    team = await _team(app, "T")
    refused = await _save(client, [{"domain": d, "team_id": str(team)} for d in domains])
    assert refused["status"] == 400
    assert refused["error"] == code and refused["error_args"] == {"domain": value}  # type: ignore[comparison-overlap]
    assert (await client.get("/api/signup/domain-rules")).json()["rules"] == []


async def test_equipe_inconnue_refusee(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    ghost = str(uuid.uuid4())
    refused = await _save(client, [{"domain": "exemple.fr", "team_id": ghost}])
    assert refused["error"] == "signup_rule_team_unknown"
    assert refused["error_args"] == {"team": ghost}


async def test_une_equipe_pour_plusieurs_domaines_et_liste_remplacee(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    team = str(await _team(app, "T"))
    both = [{"domain": "b.fr", "team_id": team}, {"domain": "a.fr", "team_id": team}]
    assert [r["domain"] for r in (await _save(client, both))["rules"]] == ["a.fr", "b.fr"]  # type: ignore[attr-defined]
    assert (await _save(client, []))["rules"] == []


async def test_equipe_supprimee_emporte_ses_regles(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    team = await _team(app, "T")
    await _save(client, [{"domain": "exemple.fr", "team_id": str(team)}])
    await db_fetchval(app, "DELETE FROM teams WHERE id = $1", team)
    body = (await client.get("/api/signup/domain-rules")).json()
    assert body["rules"] == [] and body["teams"] == []


async def test_sans_droit_de_modifier_lecture_seule(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, "lecteur@ossie.test", "motdepasse-solide-1")
    await login(client, "lecteur@ossie.test", "motdepasse-solide-1")
    assert (await client.put("/api/signup/domain-rules", json={"rules": []})).status_code == 403


async def test_champ_inattendu_refuse(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    response = await client.put("/api/signup/domain-rules", json={"rules": [], "x": 1})
    assert response.status_code in (400, 422)


# --- Application à l'inscription ------------------------------------------------------------


async def _with_rule(client: AsyncClient, app: FastAPI) -> tuple[uuid.UUID, uuid.UUID]:
    await login_admin(client)
    team, space = await _readers_team(app)
    assert (await _save(client, [{"domain": "exemple.fr", "team_id": str(team)}]))["status"] == 200
    await client.post("/api/logout")
    return team, space


async def test_inscription_confirmee_entre_dans_l_equipe_du_domaine(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    _team_id, space = await _with_rule(client, app)
    token = await _sign_up(client, ready, "A@exemple.fr")
    # Avant le clic sur le lien : ni compte, ni rattachement.
    assert await db_fetchval(app, "SELECT count(*) FROM users WHERE email = 'A@exemple.fr'") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM user_teams") == 0
    confirmed = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    assert await _teams_of(app, "a@exemple.fr") == [("Équipe Lecteurs", "domain")]
    user_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'A@exemple.fr'")
    assert isinstance(user_id, uuid.UUID)
    assert "spaces:read" in await _caps(app, user_id, space)


async def test_domaine_sans_regle_compte_sans_equipe(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    await _with_rule(client, app)
    await login_admin(client)
    # exemple.fr seul est permis par la fixture : on ouvre aux autres domaines.
    settings = (await client.get("/api/signup/settings")).json()
    kept = {
        k: settings[k] for k in ("signup_enabled", "profile_id", "reset_enabled", "link_minutes")
    }
    assert (await client.put("/api/signup/settings", json=kept)).status_code == 200
    await client.post("/api/logout")
    for email in ("b@autre.fr", "c@filiale.exemple.fr"):
        token = await _sign_up(client, ready, email)
        assert (
            await client.post("/api/auth/signup/confirm", json={"token": token})
        ).status_code == 200
        await client.post("/api/logout")
        assert await _teams_of(app, email) == []
        profile = await db_fetchval(
            app,
            "SELECT p.name FROM users u JOIN profiles p ON p.id = u.profile_id WHERE email = $1",
            email,
        )
        assert profile == "Lecteur inscrit"


async def test_regle_retiree_ne_touche_pas_les_comptes_existants(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    await _with_rule(client, app)
    token = await _sign_up(client, ready, "d@exemple.fr")
    await client.post("/api/auth/signup/confirm", json={"token": token})
    await client.post("/api/logout")
    await login_admin(client)
    await _save(client, [])
    assert await _teams_of(app, "d@exemple.fr") == [("Équipe Lecteurs", "domain")]


async def test_application_directe_idempotente_et_sans_regle(app: FastAPI) -> None:
    team = await _team(app, "T")
    await create_plain_user(app, "e@exemple.fr", "motdepasse-solide-1")
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'e@exemple.fr'")
        assert await domain_rules.db_apply_rule(conn, user_id, "e@exemple.fr") is None
        await domain_rules.db_replace_rules(conn, [RuleInput("exemple.fr", team)], user_id)
        assert await domain_rules.db_apply_rule(conn, user_id, "E@Exemple.FR") == team
        assert await domain_rules.db_apply_rule(conn, user_id, "e@exemple.fr") == team
        assert await conn.fetchval("SELECT count(*) FROM user_teams") == 1


async def test_synchronisation_oidc_ne_retire_pas_un_rattachement_du_domaine(app: FastAPI) -> None:
    from ossie_studio.teams.service import apply_team_mapping

    team = await _team(app, "Domaine")
    await create_plain_user(app, "f@exemple.fr", "motdepasse-solide-1")
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'f@exemple.fr'")
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ('oidc-s', 'x', 'oidc', '\\x00')"
        )
        connector = await conn.fetchval(
            "INSERT INTO oidc_connectors (label, issuer, client_id, client_secret_slug) "
            "VALUES ('C', 'https://idp.test', 'x', 'oidc-s') RETURNING id"
        )
        await domain_rules.db_replace_rules(conn, [RuleInput("exemple.fr", team)], user_id)
        await domain_rules.db_apply_rule(conn, user_id, "f@exemple.fr")
        await apply_team_mapping(conn, connector, "groups", {"groups": ["autre"]}, user_id)
        origins = {r["origin"] for r in await conn.fetch("SELECT origin FROM user_teams")}
    assert origins == {"domain", "oidc"}
