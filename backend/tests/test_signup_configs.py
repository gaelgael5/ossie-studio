"""Configurations d'inscription (epic 0b93ce3a, ticket 572f1c2e ; prolonge 462a6bf1) : le
paramétrage sur la page Inscriptions, le choix d'une configuration à l'arrivée et son
application à la création d'un compte par inscription. L'OIDC : `test_oidc_arrival.py`."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.app import create_app
from ossie_studio.signup import configs as configs_module
from ossie_studio.signup.arrival import Arrival, db_join_arrival_team, db_resolve_arrival
from tests.conftest import (
    bootstrap_admin,
    create_plain_user,
    db_fetch,
    db_fetchval,
    login,
    make_settings,
)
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


async def _config(
    app: FastAPI,
    domains: list[str],
    *,
    team: uuid.UUID | None = None,
    profile: uuid.UUID | None = None,
) -> uuid.UUID:
    """Une configuration posée directement en base (sans passer par la page)."""
    config = await db_fetchval(
        app,
        "INSERT INTO signup_configs (team_id, profile_id, position) "
        "VALUES ($1, $2, (SELECT count(*) FROM signup_configs)) RETURNING id",
        team,
        profile,
    )
    for domain in domains:
        await db_fetchval(
            app,
            "INSERT INTO signup_config_domains (domain, config_id) VALUES ($1, $2) RETURNING 1",
            domain,
            config,
        )
    assert isinstance(config, uuid.UUID)
    return config


async def _plain_profile(app: FastAPI, name: str) -> uuid.UUID:
    value = await db_fetchval(app, "INSERT INTO profiles (name) VALUES ($1) RETURNING id", name)
    assert isinstance(value, uuid.UUID)
    return value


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


async def _profile_of(app: FastAPI, email: str) -> object:
    return await db_fetchval(
        app,
        "SELECT p.name FROM users u JOIN profiles p ON p.id = u.profile_id "
        "WHERE lower(email) = lower($1)",
        email,
    )


async def _save(client: AsyncClient, configs: list[dict[str, Any]]) -> dict[str, Any]:
    response = await client.put("/api/signup/configs", json={"configs": configs})
    body = response.json()
    assert isinstance(body, dict)
    return {"status": response.status_code, **body}


# --- Paramétrage ---------------------------------------------------------------------------


async def test_configurations_enregistrees_normalisees_avec_les_acces_de_l_equipe(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    team, space = await _readers_team(app)
    guest = await _plain_profile(app, "Invité")
    saved = await _save(
        client,
        [
            {"domains": [" @Exemple.FR ", "filiale.fr", ""], "team_id": str(team)},
            {"domains": [], "profile_id": str(guest)},
        ],
    )
    assert saved["status"] == 200, saved
    first, default = saved["configs"]
    assert first["domains"] == ["exemple.fr", "filiale.fr"]
    assert first["team_name"] == "Équipe Lecteurs" and first["profile_id"] is None
    assert first["spaces"] == [{"space_id": str(space), "space": "espace-x", "profile": "Lecteur"}]
    assert default["domains"] == [] and default["profile_name"] == "Invité"
    assert default["team_id"] is None and default["spaces"] == []
    # Les équipes proposées portent aussi leurs accès ; les profils, jamais l'administrateur.
    [offered] = saved["teams"]
    assert offered["id"] == str(team) and offered["spaces"][0]["profile"] == "Lecteur"
    assert "Administrateur" not in [p["name"] for p in saved["profiles"]]
    assert (await client.get("/api/signup/configs")).json()["configs"] == saved["configs"]
    detail = await db_fetchval(
        app, "SELECT detail::text FROM audit_log WHERE object_id = 'configurations-inscription'"
    )
    assert "exemple.fr, filiale.fr → équipe Équipe Lecteurs" in str(detail)
    assert "(tous) → profil Invité" in str(detail)


@pytest.mark.parametrize(
    ("configs", "code", "args"),
    [
        ([{"domains": ["exemple fr"]}], "signup_domain_invalid", {"domain": "exemple fr"}),
        (
            [{"domains": ["exemple.fr"]}, {"domains": ["EXEMPLE.fr"]}],
            "signup_config_domain_duplicate",
            {"domain": "exemple.fr"},
        ),
        ([{"domains": []}, {"domains": [" "]}], "signup_config_default_duplicate", {}),
    ],
)
async def test_domaines_refuses_avec_la_valeur_fautive(
    client: AsyncClient,
    app: FastAPI,
    configs: list[dict[str, Any]],
    code: str,
    args: dict[str, str],
) -> None:
    await bootstrap_admin(client)
    team = str(await _team(app, "T"))
    refused = await _save(client, [c | {"team_id": team} for c in configs])
    assert refused["status"] == 400
    assert refused["error"] == code and refused.get("error_args", {}) == args
    assert (await client.get("/api/signup/configs")).json()["configs"] == []


async def test_equipe_et_profil_ensemble_refuses(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    team, profile = str(await _team(app, "T")), str(await _plain_profile(app, "P"))
    config = {"domains": [], "team_id": team, "profile_id": profile}
    assert (await _save(client, [config]))["error"] == "signup_config_target_invalid"


async def test_configuration_sans_equipe_ni_profil_acceptee(
    client: AsyncClient, app: FastAPI
) -> None:
    # Gael, 05/12/2026 : l'équipe d'arrivée est « non obligatoire » ; sans elle, l'arrivant
    # est accepté et ne voit rien.
    await bootstrap_admin(client)
    response = await client.put(
        "/api/signup/configs", json={"configs": [{"domains": ["exemple.fr"]}]}
    )
    assert response.status_code == 200, response.text
    [saved] = response.json()["configs"]
    assert saved["domains"] == ["exemple.fr"]
    assert saved["team_id"] is None and saved["profile_id"] is None
    assert await _arrival(app, "a@exemple.fr") == Arrival(by_domain=True)
    assert await _arrival(app, "a@autre.fr") is None


async def test_equipe_ou_profil_inconnu_ou_administrateur_refuse(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    ghost = str(uuid.uuid4())
    refused = await _save(client, [{"domains": [], "team_id": ghost}])
    assert refused["error"] == "signup_config_team_unknown"
    assert refused["error_args"] == {"team": ghost}
    refused = await _save(client, [{"domains": [], "profile_id": ghost}])
    assert refused["error"] == "signup_config_profile_unknown"
    admin = await db_fetchval(app, "SELECT id::text FROM profiles WHERE is_admin")
    refused = await _save(client, [{"domains": [], "profile_id": admin}])
    assert refused["error"] == "signup_config_profile_admin"


async def _team_with_profile(app: FastAPI, name: str, profile: object) -> uuid.UUID:
    """Une équipe qui porte un profil global (`teams.profile_id`)."""
    team = await _team(app, name)
    await db_fetchval(
        app, "UPDATE teams SET profile_id = $2 WHERE id = $1 RETURNING 1", team, profile
    )
    return team


async def test_equipe_au_profil_administrateur_refusee_et_rien_enregistre(
    client: AsyncClient, app: FastAPI
) -> None:
    # Ticket ffdb14e7 : le profil Administrateur arrive aussi par l'équipe désignée, et
    # il suffit de `settings:write` pour enregistrer une configuration.
    await bootstrap_admin(client)
    readers = await _team(app, "Lecteurs")
    admin_profile = await db_fetchval(app, "SELECT id FROM profiles WHERE is_admin")
    direction = await _team_with_profile(app, "Direction", admin_profile)
    await create_plain_user(app, "reglages@ossie.test", "motdepasse-solide-1")
    await db_fetchval(
        app,
        "UPDATE users SET profile_id = $1 WHERE email = 'reglages@ossie.test' RETURNING 1",
        await _profile(app, "Réglages", ["settings:read", "settings:write"]),
    )
    await login(client, "reglages@ossie.test", "motdepasse-solide-1")

    refused = await _save(
        client,
        [
            {"domains": ["exemple.fr"], "team_id": str(readers)},
            {"domains": ["direction.fr"], "team_id": str(direction)},
        ],
    )

    assert refused["status"] == 400
    assert refused["error"] == "signup_config_team_admin"
    assert refused["error_args"] == {"team": "Direction"}
    # La liste est enregistrée en entier ou pas du tout.
    assert await db_fetchval(app, "SELECT count(*) FROM signup_configs") == 0


async def test_equipe_au_profil_non_administrateur_acceptee(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    reader = await _profile(app, "Lecteur", ["spaces:read"])
    team = await _team_with_profile(app, "Lecteurs", reader)
    saved = await _save(client, [{"domains": ["exemple.fr"], "team_id": str(team)}])
    assert saved["status"] == 200, saved
    assert [c["team_name"] for c in saved["configs"]] == ["Lecteurs"]


# Décision de Gael, ticket ffdb14e7 : refuser de donner le profil Administrateur à une équipe
# visée par une configuration d'inscription ; les cas déjà en base sont signalés au démarrage.


async def test_profil_administrateur_refuse_a_une_equipe_visee_par_une_inscription(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    team = await _team(app, "Arrivants")
    await _save(client, [{"domains": ["exemple.fr"], "team_id": str(team)}])
    admin_profile = await db_fetchval(app, "SELECT id::text FROM profiles WHERE is_admin")
    refused = await client.put(f"/api/teams/{team}/profile", json={"profile_id": admin_profile})
    assert refused.status_code == 409
    assert refused.json() == {
        "error": "team_profile_admin_in_signup_config",
        "error_args": {"count": 1},
    }
    assert await db_fetchval(app, "SELECT profile_id FROM teams WHERE id = $1", team) is None


async def test_profil_non_administrateur_ou_retrait_permis_a_une_equipe_d_inscription(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    team = await _team(app, "Arrivants lecteurs")
    await _save(client, [{"domains": ["exemple.fr"], "team_id": str(team)}])
    reader = await _profile(app, "Lecteur inscription", ["spaces:read"])
    ok = await client.put(f"/api/teams/{team}/profile", json={"profile_id": str(reader)})
    assert ok.status_code == 200, ok.text
    assert await db_fetchval(app, "SELECT profile_id FROM teams WHERE id = $1", team) == reader
    cleared = await client.put(f"/api/teams/{team}/profile", json={"profile_id": None})
    assert cleared.status_code == 200, cleared.text


async def test_profil_administrateur_permis_a_une_equipe_hors_inscription(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    team = await _team(app, "Direction libre")
    admin_profile = await db_fetchval(app, "SELECT id::text FROM profiles WHERE is_admin")
    ok = await client.put(f"/api/teams/{team}/profile", json={"profile_id": admin_profile})
    assert ok.status_code == 200, ok.text


async def test_demarrage_signale_les_equipes_d_inscription_deja_administratrices(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    admin_profile = await db_fetchval(app, "SELECT id FROM profiles WHERE is_admin")
    direction = await _team_with_profile(app, "Direction", admin_profile)
    await _config(app, ["direction.fr"], team=direction)
    await _config(app, [], team=direction)
    sane = await _team_with_profile(app, "Lecteurs", await _plain_profile(app, "Lecteur seul"))
    await _config(app, ["lecteurs.fr"], team=sane)
    capsys.readouterr()
    async with app.state.pool.acquire() as conn:
        found = await configs_module.db_report_admin_signup_teams(conn)
    assert found == [{"team": "Direction", "configs": 2}]
    warned = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if '"signup_config_admin_team"' in line
    ]
    assert [(w["level"], w["team"], w["configs"]) for w in warned] == [("warning", "Direction", 2)]


async def test_demarrage_de_l_application_signale_l_equipe_administratrice(
    tmp_path: Path, test_database: str, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = make_settings(tmp_path, test_database)
    first_app = create_app(settings)
    async with LifespanManager(first_app, startup_timeout=60):
        admin_profile = await db_fetchval(first_app, "SELECT id FROM profiles WHERE is_admin")
        direction = await _team_with_profile(first_app, "Direction", admin_profile)
        await _config(first_app, ["direction.fr"], team=direction)
    capsys.readouterr()
    second_app = create_app(settings)
    async with LifespanManager(second_app, startup_timeout=60):
        warned = [
            json.loads(line)
            for line in capsys.readouterr().out.splitlines()
            if '"signup_config_admin_team"' in line
        ]
    assert [(w["level"], w["team"]) for w in warned] == [("warning", "Direction")]


async def test_demarrage_sans_equipe_administratrice_ne_signale_rien(
    app: FastAPI, capsys: pytest.CaptureFixture[str]
) -> None:
    await _config(app, ["exemple.fr"], team=await _team(app, "Simple"))
    capsys.readouterr()
    async with app.state.pool.acquire() as conn:
        assert await configs_module.db_report_admin_signup_teams(conn) == []
    assert "signup_config_admin_team" not in capsys.readouterr().out


async def test_equipe_supprimee_emporte_sa_configuration(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    team = await _team(app, "T")
    await _save(client, [{"domains": ["exemple.fr"], "team_id": str(team)}])
    await db_fetchval(app, "DELETE FROM teams WHERE id = $1 RETURNING 1", team)
    body = (await client.get("/api/signup/configs")).json()
    assert body["configs"] == [] and body["teams"] == []
    assert await db_fetchval(app, "SELECT count(*) FROM signup_config_domains") == 0


async def test_profil_d_une_configuration_non_supprimable(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    profile = await _plain_profile(app, "Invité")
    await _save(client, [{"domains": [], "profile_id": str(profile)}])
    refused = await client.delete(f"/api/profiles/{profile}")
    assert refused.status_code == 409
    assert refused.json()["error"] == "profile_in_signup_config"


async def test_equipe_d_une_configuration_non_supprimable_par_la_page(
    client: AsyncClient, app: FastAPI
) -> None:
    """Ticket dc11f53b : supprimer l'équipe de la seule configuration emportait celle-ci
    (cascade) et « aucune configuration → aucune contrainte » ouvrait l'inscription à
    toutes les adresses."""
    await bootstrap_admin(client)
    team = await _team(app, "Collaborateurs")
    other = await _team(app, "Autres")
    await _save(client, [{"domains": ["exemple.fr"], "team_id": str(team)}])

    refused = await client.delete(f"/api/teams/{team}")
    assert refused.status_code == 409
    assert refused.json() == {"error": "team_in_signup_config", "error_args": {"count": 1}}
    assert await db_fetchval(app, "SELECT count(*) FROM teams WHERE id = $1", team) == 1
    async with app.state.pool.acquire() as conn:
        assert await db_resolve_arrival(conn, "x@ailleurs.com", verified=True) is None

    # Une équipe qu'aucune configuration ne vise se supprime comme avant.
    assert (await client.delete(f"/api/teams/{other}")).status_code == 200
    # L'équipe retirée de la configuration, sa suppression passe.
    await _save(client, [{"domains": ["exemple.fr"]}])
    assert (await client.delete(f"/api/teams/{team}")).status_code == 200
    async with app.state.pool.acquire() as conn:
        assert await db_resolve_arrival(conn, "x@ailleurs.com", verified=True) is None


async def test_sans_droit_de_modifier_lecture_seule(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, "lecteur@ossie.test", "motdepasse-solide-1")
    await login(client, "lecteur@ossie.test", "motdepasse-solide-1")
    assert (await client.put("/api/signup/configs", json={"configs": []})).status_code == 403


async def test_champ_inattendu_refuse(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    response = await client.put("/api/signup/configs", json={"configs": [], "x": 1})
    assert response.status_code in (400, 422)


# --- Choix d'une configuration à l'arrivée -------------------------------------------------


async def _arrival(app: FastAPI, email: str, *, verified: bool = True) -> Arrival | None:
    async with app.state.pool.acquire() as conn:
        return await db_resolve_arrival(conn, email, verified=verified)


async def test_aucune_configuration_aucune_contrainte_meme_adresse_non_verifiee(
    app: FastAPI,
) -> None:
    # Gael, 05/12/2026 : « oui on accepte s'il s'est connecté en oidc. »
    assert await _arrival(app, "a@nimporte.org") == Arrival()
    assert await _arrival(app, "a@nimporte.org", verified=False) == Arrival()


async def test_domaine_exact_prioritaire_puis_configuration_sans_domaine(app: FastAPI) -> None:
    team = await _team(app, "T")
    guest = await _plain_profile(app, "Invité")
    await _config(app, ["exemple.fr"], team=team)
    # Seulement des configurations à domaine : les autres sont refusés.
    assert await _arrival(app, "a@autre.fr") is None
    assert await _arrival(app, "a@filiale.exemple.fr") is None
    await _config(app, [], profile=guest)
    assert await _arrival(app, "A@Exemple.FR") == Arrival(team, None, by_domain=True)
    assert await _arrival(app, "a@autre.fr") == Arrival(None, guest)


async def test_adresse_non_verifiee_ne_matche_jamais_un_domaine(app: FastAPI) -> None:
    team = await _team(app, "T")
    await _config(app, ["exemple.fr"], team=team)
    assert await _arrival(app, "a@exemple.fr", verified=False) is None
    guest = await _plain_profile(app, "Invité")
    await _config(app, [], profile=guest)
    assert await _arrival(app, "a@exemple.fr", verified=False) == Arrival(None, guest)


async def test_rattachement_idempotent_et_rien_sans_equipe(app: FastAPI) -> None:
    team = await _team(app, "T")
    await create_plain_user(app, "e@exemple.fr", "motdepasse-solide-1")
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'e@exemple.fr'")
        await db_join_arrival_team(conn, user_id, Arrival(None, uuid.uuid4()))
        assert await conn.fetchval("SELECT count(*) FROM user_teams") == 0
        await db_join_arrival_team(conn, user_id, Arrival(team, None, by_domain=True))
        await db_join_arrival_team(conn, user_id, Arrival(team, None, by_domain=True))
        assert await conn.fetchval("SELECT origin FROM user_teams") == "domain"
        assert await conn.fetchval("SELECT count(*) FROM user_teams") == 1


# --- Application à l'inscription ------------------------------------------------------------


async def _with_team_config(client: AsyncClient, app: FastAPI) -> uuid.UUID:
    """Remplace la configuration de la fixture `ready` par « exemple.fr → Équipe Lecteurs »."""
    await login_admin(client)
    team, space = await _readers_team(app)
    saved = await _save(client, [{"domains": ["exemple.fr"], "team_id": str(team)}])
    assert saved["status"] == 200, saved
    await client.post("/api/logout")
    return space


async def test_inscription_confirmee_entre_dans_l_equipe_du_domaine(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    space = await _with_team_config(client, app)
    token = await _sign_up(client, ready, "A@exemple.fr")
    # Avant le clic sur le lien : ni compte, ni rattachement.
    count = "SELECT count(*) FROM users WHERE lower(email) = 'a@exemple.fr'"
    assert await db_fetchval(app, count) == 0
    assert await db_fetchval(app, "SELECT count(*) FROM user_teams") == 0
    confirmed = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    assert await _teams_of(app, "a@exemple.fr") == [("Équipe Lecteurs", "domain")]
    # Le profil global reste le « Profil attribué » de la page.
    assert await _profile_of(app, "a@exemple.fr") == "Lecteur inscrit"
    # Rangée en minuscules à la création (décision de Gael, ticket 75931cee).
    user_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'a@exemple.fr'")
    assert isinstance(user_id, uuid.UUID)
    assert "spaces:read" in await _caps(app, user_id, space)


async def test_domaine_non_couvert_refuse_puis_accueilli_par_la_configuration_sans_domaine(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    await _with_team_config(client, app)
    refused = await client.post(
        "/api/auth/signup", json={"email": "b@autre.fr", "display_name": "B", "password": PASSWORD}
    )
    assert refused.json()["error"] == "signup_domain_refused"
    await login_admin(client)
    team = (await client.get("/api/signup/configs")).json()["configs"][0]["team_id"]
    guest = await _plain_profile(app, "Invité")
    await _save(
        client,
        [
            {"domains": ["exemple.fr"], "team_id": team},
            {"domains": [], "profile_id": str(guest)},
        ],
    )
    await client.post("/api/logout")
    for email in ("b@autre.fr", "c@filiale.exemple.fr"):
        token = await _sign_up(client, ready, email)
        confirmed = await client.post("/api/auth/signup/confirm", json={"token": token})
        assert confirmed.status_code == 200, confirmed.text
        await client.post("/api/logout")
        assert await _teams_of(app, email) == []
        assert await _profile_of(app, email) == "Invité"


async def test_configuration_retiree_entre_demande_et_confirmation_refuse(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    await _with_team_config(client, app)
    token = await _sign_up(client, ready, "f@exemple.fr")
    other = await _team(app, "Autre")
    await db_fetchval(app, "DELETE FROM signup_configs RETURNING 1")
    await _config(app, ["ailleurs.fr"], team=other)
    refused = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert refused.json()["error"] == "signup_domain_refused"
    assert await db_fetchval(app, "SELECT count(*) FROM users WHERE email = 'f@exemple.fr'") == 0


async def test_configuration_retiree_ne_touche_pas_les_comptes_existants(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    await _with_team_config(client, app)
    token = await _sign_up(client, ready, "d@exemple.fr")
    await client.post("/api/auth/signup/confirm", json={"token": token})
    await client.post("/api/logout")
    await login_admin(client)
    await _save(client, [])
    assert await _teams_of(app, "d@exemple.fr") == [("Équipe Lecteurs", "domain")]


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
        await db_join_arrival_team(conn, user_id, Arrival(team, None, by_domain=True))
        await apply_team_mapping(conn, connector, "groups", {"groups": ["autre"]}, user_id)
        origins = {r["origin"] for r in await conn.fetch("SELECT origin FROM user_teams")}
    assert origins == {"domain", "oidc"}


# --- Migration 0081 : reprise des règles et des domaines permis -----------------------------


async def _replay_migration(app: FastAPI, rules: list[tuple[str, uuid.UUID]]) -> None:
    """Rejoue la partie « reprise » de 0081 sur un état d'avant (table des règles 0074
    recréée) : la base des tests est déjà migrée."""
    from ossie_studio.db import migrate

    [found] = [m for m in migrate.file_load_migrations() if m.name == "0081_signup_configs.sql"]
    replay = found.sql[found.sql.index("DO $$") :]
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "CREATE TABLE domain_team_rules (domain text PRIMARY KEY, team_id uuid NOT NULL)"
        )
        await conn.executemany("INSERT INTO domain_team_rules VALUES ($1, $2)", rules)
        await conn.execute(replay)


async def _configs_now(app: FastAPI) -> list[tuple[tuple[str, ...], object, object]]:
    async with app.state.pool.acquire() as conn:
        listed = await configs_module.db_list_configs(conn)
    return [(tuple(c["domains"]), c["team_name"], c["profile_name"]) for c in listed]  # type: ignore[arg-type]


async def test_migration_reprend_regles_et_domaines_permis_sans_perte(app: FastAPI) -> None:
    t1, t2 = await _team(app, "T1"), await _team(app, "T2")
    profile = await _plain_profile(app, "Lecteur inscrit")
    await db_fetchval(
        app,
        "INSERT INTO signup_settings (id, allowed_domains, profile_id) "
        "VALUES (1, '{exemple.fr,autre.fr}', $1) RETURNING 1",
        profile,
    )
    await _replay_migration(app, [("exemple.fr", t1), ("filiale.fr", t1), ("b.fr", t2)])
    assert sorted(await _configs_now(app), key=str) == sorted(
        [
            (("exemple.fr", "filiale.fr"), "T1", None),
            (("b.fr",), "T2", None),
            (("autre.fr",), None, "Lecteur inscrit"),
        ],
        key=str,
    )
    exists = await db_fetchval(app, "SELECT to_regclass('domain_team_rules') IS NOT NULL")
    assert exists is False


async def test_migration_regles_sans_domaines_permis_garde_tout_le_monde(app: FastAPI) -> None:
    t1 = await _team(app, "T1")
    default = await db_fetchval(app, "SELECT name FROM profiles WHERE is_default")
    await _replay_migration(app, [("exemple.fr", t1)])
    assert await _configs_now(app) == [(("exemple.fr",), "T1", None), ((), None, default)]


async def test_migration_rien_de_configure_rien_de_cree(app: FastAPI) -> None:
    await _replay_migration(app, [])
    assert await _configs_now(app) == []
