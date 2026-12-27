"""Règle d'inclusion pour qui a `profiles:write` sans être administrateur (ticket 2ea36fe8).

Décision de Gael du 11/12/2026 : « il ne distribue jamais plus que ce qu'il a ». Un
non-administrateur ne fait entrer personne dans une équipe dont il n'a pas les droits, ne
donne à une équipe (ni à un rattachement d'espace) qu'un profil dont il a toutes les
capacités, n'ajoute à un profil aucune capacité qui lui manque, et jamais le profil
Administrateur. L'administrateur n'est pas touché.
"""

from __future__ import annotations

import uuid

import pytest
import structlog
from fastapi import FastAPI
from httpx import AsyncClient, Response
from structlog.testing import capture_logs

from ossie_studio.api import users as users_api
from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.oidc.mapping import apply_role_mapping, db_create_mapping
from ossie_studio.users.service import (
    PinRemovalRefusedError,
    db_remove_pin,
    search_key,
)
from tests.conftest import bootstrap_admin, create_plain_user, login
from tests.space_connection_helpers import insert_space

_PASSWORD = "mot-de-passe-inclusion"
_MANAGER = ["users:read", "users:write", "profiles:read", "profiles:write", "spaces:read"]


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def _profile(
    app: FastAPI, caps: list[str], kinds: str = "{}", *, name: str | None = None
) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities, kind_rights) VALUES ($1, $2, $3::jsonb) "
            "RETURNING id",
            name or f"Profil {uuid.uuid4().hex[:6]}",
            caps,
            kinds,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _admin_profile(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval("SELECT id FROM profiles WHERE is_admin")
    assert isinstance(value, uuid.UUID)
    return value


async def _manager(app: FastAPI, client: AsyncClient, caps: list[str] | None = None) -> uuid.UUID:
    """Un non-administrateur au profil `caps` (gestion des profils par défaut), connecté sur
    `client` à la place de l'administrateur."""
    profile_id = await _profile(app, caps if caps is not None else _MANAGER)
    email = f"gest-{uuid.uuid4().hex[:6]}@example.org"
    await create_plain_user(app, email, _PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile_id
        )
    await login(client, email, _PASSWORD)
    assert isinstance(user_id, uuid.UUID)
    return user_id


async def _team(app: FastAPI, profile_id: uuid.UUID | None = None) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO teams (name, slug, profile_id) VALUES ($1, $1, $2) RETURNING id",
            f"equipe-{uuid.uuid4().hex[:8]}",
            profile_id,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _space(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        connection_id = await conn.fetchval("SELECT id FROM connections LIMIT 1")
        if connection_id is None:
            await conn.execute(
                "INSERT INTO secrets (slug, label, category, value_encrypted) "
                "VALUES ('gh-inclusion', 'x', 'github', '\\x00')"
            )
            connection_id = await conn.fetchval(
                "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
                "last_status) VALUES ('GH', 'gh-inclusion', 'github', 'https://github.com', "
                "'gh-inclusion', 'moi', 'valid') RETURNING id"
            )
        value = await insert_space(
            conn,
            name=f"espace-{uuid.uuid4().hex[:8]}",
            like=connection_id,
            repo_url=f"https://github.com/o/{uuid.uuid4().hex[:8]}",
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _attach(
    app: FastAPI, space_id: uuid.UUID, team_id: uuid.UUID, profile_id: uuid.UUID
) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            space_id,
            team_id,
            profile_id,
        )


async def _join(app: FastAPI, user_id: uuid.UUID, team_id: uuid.UUID) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            user_id,
            team_id,
        )


async def _teams_of(app: FastAPI, user_id: uuid.UUID) -> set[uuid.UUID]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch("SELECT team_id FROM user_teams WHERE user_id = $1", user_id)
    return {r["team_id"] for r in rows}


async def _team_profile(app: FastAPI, team_id: uuid.UUID) -> uuid.UUID | None:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval("SELECT profile_id FROM teams WHERE id = $1", team_id)
    assert value is None or isinstance(value, uuid.UUID)
    return value


async def _attached(app: FastAPI, space_id: uuid.UUID, team_id: uuid.UUID) -> uuid.UUID | None:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "SELECT profile_id FROM space_team_profiles WHERE space_id = $1 AND team_id = $2",
            space_id,
            team_id,
        )
    assert value is None or isinstance(value, uuid.UUID)
    return value


async def _caps_of_profile(app: FastAPI, profile_id: uuid.UUID) -> list[str]:
    async with app.state.pool.acquire() as conn:
        caps = await conn.fetchval("SELECT capabilities FROM profiles WHERE id = $1", profile_id)
    return sorted(caps or [])


def _refused(response: Response, code: str) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["error"] == code


# --- Chemin 1 : entrer (ou faire entrer) dans une équipe -----------------------------------


async def test_entrer_dans_une_equipe_administrateur_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    team = await _team(app, await _admin_profile(app))
    me = await _manager(app, admin)
    response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(team)})
    _refused(response, "grant_exceeds_own_rights")
    assert await _teams_of(app, me) == set()
    # Toujours pas administrateur.
    assert (await admin.get("/api/secrets")).status_code == 403


async def test_entrer_dans_une_equipe_au_profil_plus_large_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    team = await _team(app, await _profile(app, ["users:read", "secrets:write"]))
    me = await _manager(app, admin)
    response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(team)})
    _refused(response, "grant_exceeds_own_rights")
    assert await _teams_of(app, me) == set()


async def test_entrer_dans_une_equipe_rattachee_a_un_espace_avec_plus_de_droits_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    # Le rattachement donne des droits sur cet espace : ils comptent aussi.
    team = await _team(app)
    await _attach(app, await _space(app), team, await _profile(app, ["curation:write"]))
    admin_team = await _team(app)
    await _attach(app, await _space(app), admin_team, await _admin_profile(app))
    me = await _manager(app, admin)
    for target in (team, admin_team):
        response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(target)})
        _refused(response, "grant_exceeds_own_rights")
    assert await _teams_of(app, me) == set()


async def test_entrer_dans_une_equipe_dont_on_a_les_droits_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    space = await _space(app)
    team = await _team(app, await _profile(app, ["users:read"]))
    spaced = await _team(app)
    await _attach(app, space, spaced, await _profile(app, ["spaces:read", "curation:read"]))
    me = await _manager(app, admin, [*_MANAGER, "curation:read"])
    for target in (team, spaced):
        response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(target)})
        assert response.status_code == 200, response.text
    assert await _teams_of(app, me) == {team, spaced}


# --- Chemin 2 : donner un profil à une équipe ----------------------------------------------


async def test_donner_le_profil_administrateur_a_son_equipe_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    team = await _team(app)
    me = await _manager(app, admin)
    await _join(app, me, team)
    admin_profile = await _admin_profile(app)
    response = await admin.put(
        f"/api/teams/{team}/profile", json={"profile_id": str(admin_profile)}
    )
    _refused(response, "grant_exceeds_own_rights")
    assert await _team_profile(app, team) is None
    assert (await admin.get("/api/secrets")).status_code == 403


async def test_donner_a_une_equipe_un_profil_plus_large_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    team = await _team(app)
    wider = await _profile(app, ["users:read", "secrets:write"])
    # Le réglage par type étend aussi : « modifier » les Applications, sans
    # `cartographie:write`.
    extending = await _profile(
        app, ["cartographie:read"], '{"cartographie-objet:application": ["update"]}'
    )
    await _manager(app, admin, [*_MANAGER, "cartographie:read"])
    for profile in (wider, extending):
        response = await admin.put(f"/api/teams/{team}/profile", json={"profile_id": str(profile)})
        _refused(response, "grant_exceeds_own_rights")
    assert await _team_profile(app, team) is None


async def test_donner_a_une_equipe_un_profil_inclus_ou_retirer_le_profil_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    team = await _team(app)
    narrower = await _profile(
        app, ["users:read", "cartographie:read"], '{"cartographie-objet:serveur": ["view"]}'
    )
    await _manager(app, admin, [*_MANAGER, "cartographie:read"])
    response = await admin.put(f"/api/teams/{team}/profile", json={"profile_id": str(narrower)})
    assert response.status_code == 200, response.text
    assert await _team_profile(app, team) == narrower
    response = await admin.put(f"/api/teams/{team}/profile", json={"profile_id": None})
    assert response.status_code == 200, response.text
    assert await _team_profile(app, team) is None


# --- Chemin 2 bis : rattacher une équipe à un espace avec un profil -------------------------


async def test_rattacher_une_equipe_a_un_espace_avec_plus_de_droits_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    space = await _space(app)
    team = await _team(app)
    me = await _manager(app, admin)
    await _join(app, me, team)
    for profile in (await _admin_profile(app), await _profile(app, ["curation:write"])):
        response = await admin.put(
            f"/api/spaces/{space}/teams/{team}", json={"profile_id": str(profile)}
        )
        _refused(response, "grant_exceeds_own_rights")
    assert await _attached(app, space, team) is None


async def test_rattacher_une_equipe_avec_des_droits_tenus_sur_cet_espace_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    # `curation:write` n'est pas dans son profil, mais il le tient sur cet espace par sa
    # propre équipe : il peut le donner sur cet espace, pas sur un autre.
    space, other = await _space(app), await _space(app)
    mine, target = await _team(app), await _team(app)
    me = await _manager(app, admin)
    await _join(app, me, mine)
    await _attach(app, space, mine, await _profile(app, ["curation:write"]))
    writer = await _profile(app, ["spaces:read", "curation:write"])
    response = await admin.put(
        f"/api/spaces/{space}/teams/{target}", json={"profile_id": str(writer)}
    )
    assert response.status_code == 200, response.text
    assert await _attached(app, space, target) == writer
    response = await admin.put(
        f"/api/spaces/{other}/teams/{target}", json={"profile_id": str(writer)}
    )
    _refused(response, "grant_exceeds_own_rights")
    assert await _attached(app, other, target) is None


# --- Chemin 3 : créer, dupliquer, modifier un profil, le marquer par défaut ----------------


async def test_ajouter_a_son_profil_une_capacite_manquante_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    me = await _manager(app, admin)
    async with app.state.pool.acquire() as conn:
        mine = await conn.fetchval("SELECT profile_id FROM users WHERE id = $1", me)
    body: dict[str, object] = {"name": "Mon profil", "capabilities": [*_MANAGER, "secrets:write"]}
    response = await admin.put(f"/api/profiles/{mine}", json=body)
    _refused(response, "profile_exceeds_own_rights")
    assert response.json()["error_args"] == {"capabilities": ["secrets:write"]}
    assert await _caps_of_profile(app, mine) == sorted(_MANAGER)
    # Ni par le réglage par type.
    body = {
        "name": "Mon profil",
        "capabilities": _MANAGER,
        "kind_rights": {"asset": ["create"]},
    }
    _refused(await admin.put(f"/api/profiles/{mine}", json=body), "profile_exceeds_own_rights")
    assert (await admin.get("/api/secrets")).status_code == 403


async def test_modifier_un_profil_sans_rien_ajouter_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    # Un administrateur y a mis `secrets:write` : le garder en retirant autre chose n'ajoute
    # rien.
    target = await _profile(app, ["secrets:write", "users:read"])
    await _manager(app, admin)
    body = {"name": "Renommé", "capabilities": ["secrets:write"]}
    response = await admin.put(f"/api/profiles/{target}", json=body)
    assert response.status_code == 200, response.text
    assert await _caps_of_profile(app, target) == ["secrets:write"]


async def test_creer_ou_dupliquer_un_profil_plus_large_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    wider = await _profile(app, ["secrets:write"], name="Plus large")
    admin_profile = await _admin_profile(app)
    await _manager(app, admin)
    async with app.state.pool.acquire() as conn:
        before = await conn.fetchval("SELECT count(*) FROM profiles")
    body = {"name": "Nouveau", "capabilities": ["users:read", "secrets:write"]}
    _refused(await admin.post("/api/profiles", json=body), "profile_exceeds_own_rights")
    for source in (wider, admin_profile):
        response = await admin.post(f"/api/profiles/{source}/duplicate")
        _refused(response, "profile_exceeds_own_rights")
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM profiles") == before


async def test_creer_ou_dupliquer_un_profil_inclus_permis(admin: AsyncClient, app: FastAPI) -> None:
    narrower = await _profile(app, ["users:read"], name="Plus étroit")
    await _manager(app, admin)
    response = await admin.post("/api/profiles", json={"name": "Lecteur", "capabilities": []})
    assert response.status_code == 201, response.text
    response = await admin.post(f"/api/profiles/{narrower}/duplicate")
    assert response.status_code == 201, response.text


async def test_marquer_par_defaut_un_profil_plus_large_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    wider = await _profile(app, ["secrets:write"])
    narrower = await _profile(app, ["users:read"])
    await _manager(app, admin)
    _refused(await admin.post(f"/api/profiles/{wider}/default"), "grant_exceeds_own_rights")
    async with app.state.pool.acquire() as conn:
        assert not await conn.fetchval("SELECT is_default FROM profiles WHERE id = $1", wider)
    response = await admin.post(f"/api/profiles/{narrower}/default")
    assert response.status_code == 200, response.text


# --- L'administrateur n'est pas touché -----------------------------------------------------


async def test_l_administrateur_distribue_tout(admin: AsyncClient, app: FastAPI) -> None:
    admin_profile = await _admin_profile(app)
    wider = await _profile(app, ["secrets:write"])
    space, team = await _space(app), await _team(app)
    response = await admin.put(f"/api/teams/{team}/profile", json={"profile_id": str(wider)})
    assert response.status_code == 200, response.text
    response = await admin.put(
        f"/api/spaces/{space}/teams/{team}", json={"profile_id": str(admin_profile)}
    )
    assert response.status_code == 200, response.text
    response = await admin.post(
        "/api/profiles", json={"name": "Tout", "capabilities": ["secrets:write", "oidc:write"]}
    )
    assert response.status_code == 201, response.text
    response = await admin.post(f"/api/profiles/{admin_profile}/duplicate")
    assert response.status_code == 201, response.text
    me = await _insert_member(app)
    response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(team)})
    assert response.status_code == 200, response.text


async def _insert_member(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        email = f"membre-{uuid.uuid4().hex[:6]}@example.org"
        value = await conn.fetchval(
            "INSERT INTO users (email, role, search_key) VALUES ($1, 'user', $2) RETURNING id",
            email,
            search_key("", email),
        )
    assert isinstance(value, uuid.UUID)
    return value


# --- Ticket fe7a46f9 : correspondance de rôle OIDC et configuration d'inscription ----------
# Décision de Gael du 11/12/2026 : « même règle d'inclusion que 2ea36fe8 pour oidc:write
# (correspondance de rôle) et settings:write (équipe d'inscription) : un non-administrateur ne
# donne jamais plus que ce qu'il a, et jamais le profil Administrateur. Rien ne change pour
# les administrateurs. »

_OIDC_MANAGER = ["oidc:read", "oidc:write", "users:read"]
_SIGNUP_MANAGER = ["settings:read", "settings:write", "users:read", "spaces:read"]


async def _connector(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        slug = f"oidc-{uuid.uuid4().hex}"
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ($1, 'Secret', 'oidc', '\\x00'::bytea)",
            slug,
        )
        value = await conn.fetchval(
            "INSERT INTO oidc_connectors (label, issuer, client_id, client_secret_slug) "
            "VALUES ('IdP', $1, 'cid', $2) RETURNING id",
            f"http://idp.test/{uuid.uuid4()}",
            slug,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _mappings(app: FastAPI, connector: uuid.UUID) -> list[str]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT role_value FROM oidc_role_mappings WHERE connector_id = $1 ORDER BY 1",
            connector,
        )
    return [r["role_value"] for r in rows]


async def _signup_configs(client: AsyncClient) -> list[dict[str, object]]:
    configs = (await client.get("/api/signup/configs")).json()["configs"]
    assert isinstance(configs, list)
    return configs


async def test_correspondance_de_role_plus_large_que_ses_droits_refusee(
    admin: AsyncClient, app: FastAPI
) -> None:
    connector = await _connector(app)
    admin_profile = await _admin_profile(app)
    wider = await _profile(app, ["users:write"])
    # Le réglage par genre étend : « créer » des assets à un profil de lecture.
    extends = await _profile(app, ["users:read"], '{"asset": ["create"]}')
    included = await _profile(app, ["users:read"])
    await _manager(app, admin, _OIDC_MANAGER)
    url = f"/api/oidc/connectors/{connector}/mappings"
    for role, profile in (("admins", admin_profile), ("ecrivains", wider), ("etend", extends)):
        response = await admin.post(url, json={"role_value": role, "profile_id": str(profile)})
        _refused(response, "grant_exceeds_own_rights")
    assert await _mappings(app, connector) == []  # rien n'est écrit
    response = await admin.post(url, json={"role_value": "lecteurs", "profile_id": str(included)})
    assert response.status_code == 201, response.text
    assert await _mappings(app, connector) == ["lecteurs"]


async def test_configuration_d_inscription_plus_large_que_ses_droits_refusee(
    admin: AsyncClient, app: FastAPI
) -> None:
    wider = await _profile(app, ["users:write"])
    included = await _profile(app, ["users:read"])
    broad_team = await _team(app, wider)
    space, attached_team = await _space(app), await _team(app)
    await _attach(app, space, attached_team, await _profile(app, ["sources:declare"]))
    await _manager(app, admin, _SIGNUP_MANAGER)
    for target in (
        {"team_id": str(broad_team)},
        {"team_id": str(attached_team)},  # droits sur un espace qu'il n'a pas
        {"profile_id": str(wider)},
    ):
        response = await admin.put(
            "/api/signup/configs", json={"configs": [{"domains": ["exemple.fr"], **target}]}
        )
        _refused(response, "grant_exceeds_own_rights")
    assert await _signup_configs(admin) == []  # rien n'est écrit
    response = await admin.put(
        "/api/signup/configs",
        json={"configs": [{"domains": ["exemple.fr"], "profile_id": str(included)}]},
    )
    assert response.status_code == 200, response.text


async def test_configuration_d_un_administrateur_gardee_telle_quelle_n_empeche_pas_d_enregistrer(
    admin: AsyncClient, app: FastAPI
) -> None:
    """Seules les configurations nouvelles ou modifiées comptent : celle qu'un administrateur
    a posée reste enregistrable telle quelle, mais elle ne s'étend pas à d'autres domaines."""
    broad_team = await _team(app, await _profile(app, ["users:write"]))
    included = await _profile(app, ["users:read"])
    set_by_admin = {"domains": ["filiale.fr"], "team_id": str(broad_team)}
    response = await admin.put("/api/signup/configs", json={"configs": [set_by_admin]})
    assert response.status_code == 200, response.text
    await _manager(app, admin, _SIGNUP_MANAGER)
    added = {"domains": ["exemple.fr"], "profile_id": str(included)}
    response = await admin.put("/api/signup/configs", json={"configs": [set_by_admin, added]})
    assert response.status_code == 200, response.text
    widened = {"domains": ["filiale.fr", "autre.fr"], "team_id": str(broad_team)}
    response = await admin.put("/api/signup/configs", json={"configs": [widened, added]})
    _refused(response, "grant_exceeds_own_rights")
    assert len(await _signup_configs(admin)) == 2


async def test_l_administrateur_regle_correspondances_et_inscriptions_comme_avant(
    admin: AsyncClient, app: FastAPI
) -> None:
    connector = await _connector(app)
    response = await admin.post(
        f"/api/oidc/connectors/{connector}/mappings",
        json={"role_value": "admins", "profile_id": str(await _admin_profile(app))},
    )
    assert response.status_code == 201, response.text
    broad_team = await _team(app, await _profile(app, ["secrets:write"]))
    response = await admin.put(
        "/api/signup/configs",
        json={"configs": [{"domains": ["exemple.fr"], "team_id": str(broad_team)}]},
    )
    assert response.status_code == 200, response.text


# --- Ticket B6 (1a84cad1) : droits par type, et retrait du profil Administrateur -------------

# Le profil d'équipe du gestionnaire : la cartographie, mais le type « rayon » en lecture seule.
_RESTRICTED_CARTO = '{"cartographie-objet:rayon": ["view"]}'


async def _restricted_manager(app: FastAPI, client: AsyncClient) -> uuid.UUID:
    """Un gestionnaire qui tient `cartographie:write` par une équipe dont le profil lui
    interdit d'écrire le type « rayon »."""
    me = await _manager(app, client)
    carto = await _profile(app, ["cartographie:read", "cartographie:write"], _RESTRICTED_CARTO)
    await _join(app, me, await _team(app, carto))
    return me


async def test_attribuer_un_profil_aux_droits_par_type_plus_larges_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    other = await _insert_member(app)
    # Mêmes capacités que les siennes, sans la restriction sur « rayon ».
    wider = await _profile(app, ["cartographie:read", "cartographie:write"])
    narrower = await _profile(app, ["cartographie:read"])
    await _restricted_manager(app, admin)
    response = await admin.put(f"/api/users/{other}/profile", json={"profile_id": str(wider)})
    _refused(response, "grant_exceeds_own_rights")
    team = await _team(app)
    response = await admin.put(f"/api/teams/{team}/profile", json={"profile_id": str(wider)})
    _refused(response, "grant_exceeds_own_rights")
    _refused(await admin.post(f"/api/profiles/{wider}/default"), "grant_exceeds_own_rights")
    # Dans ses droits : permis comme avant.
    response = await admin.put(f"/api/users/{other}/profile", json={"profile_id": str(narrower)})
    assert response.status_code == 200, response.text


async def test_modifier_un_profil_aux_droits_par_type_plus_larges_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    await _restricted_manager(app, admin)
    caps = [*_MANAGER, "cartographie:read", "cartographie:write"]
    response = await admin.post("/api/profiles", json={"name": "Plus large", "capabilities": caps})
    _refused(response, "profile_exceeds_own_rights")
    assert response.json()["error_args"]["kind_rights"] == [
        "cartographie-objet:rayon=create",
        "cartographie-objet:rayon=delete",
        "cartographie-objet:rayon=update",
    ]
    # Reprendre sa propre restriction : permis.
    body = {
        "name": "Aussi étroit",
        "capabilities": caps,
        "kind_rights": {"cartographie-objet:rayon": ["view"]},
    }
    response = await admin.post("/api/profiles", json=body)
    assert response.status_code == 201, response.text


async def _admin_member(app: FastAPI) -> uuid.UUID:
    email = f"adm-{uuid.uuid4().hex[:6]}@example.org"
    await create_plain_user(app, email, _PASSWORD)
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "UPDATE users SET profile_id = (SELECT id FROM profiles WHERE is_admin) "
            "WHERE email = $1 RETURNING id",
            email,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def test_un_non_administrateur_ne_retire_pas_le_profil_administrateur(
    admin: AsyncClient, app: FastAPI
) -> None:
    other_admin = await _admin_member(app)
    admin_team = await _team(app, await _admin_profile(app))
    member = await _insert_member(app)
    await _join(app, member, admin_team)
    narrower = await _profile(app, ["users:read"])
    await _manager(app, admin)
    # Il reste deux administrateurs : l'anti-verrouillage ne refuserait rien.
    response = await admin.put(
        f"/api/users/{other_admin}/profile", json={"profile_id": str(narrower)}
    )
    _refused(response, "admin_removal_needs_admin")
    response = await admin.delete(f"/api/users/{member}/teams/{admin_team}")
    _refused(response, "admin_removal_needs_admin")
    response = await admin.put(f"/api/teams/{admin_team}/profile", json={"profile_id": None})
    _refused(response, "admin_removal_needs_admin")
    _refused(await admin.delete(f"/api/teams/{admin_team}"), "admin_removal_needs_admin")
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT p.is_admin FROM users u JOIN profiles p ON p.id = u.profile_id WHERE u.id = $1",
            other_admin,
        )
    assert await _teams_of(app, member) == {admin_team}
    assert await _team_profile(app, admin_team) == await _admin_profile(app)
    # Une équipe ordinaire se défait comme avant.
    plain = await _team(app)
    await _join(app, member, plain)
    response = await admin.delete(f"/api/users/{member}/teams/{plain}")
    assert response.status_code == 200, response.text


# --- Retirer la marque « fixé à la main » (ticket 6ee24588) --------------------------------
# Sans la marque, la connexion OIDC suivante remplace le profil par celui des rôles : retirer
# la marque change le profil, en différé, et suit donc les mêmes refus.


async def _pin(app: FastAPI, user_id: uuid.UUID) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE users SET profile_pinned = true WHERE id = $1", user_id)


async def _pinned(app: FastAPI, user_id: uuid.UUID) -> bool:
    async with app.state.pool.acquire() as conn:
        return bool(await conn.fetchval("SELECT profile_pinned FROM users WHERE id = $1", user_id))


async def _unpin_audits(app: FastAPI, user_id: uuid.UUID) -> int:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "SELECT count(*) FROM audit_log WHERE object_id = $1 "
            "AND detail->>'change' = 'unpinned'",
            str(user_id),
        )
    return int(value)


async def _role_connector(
    app: FastAPI, mappings: dict[str, uuid.UUID], claim: str = "roles"
) -> uuid.UUID:
    """Un connecteur dont les rôles donnent ces profils ; claim vide : il n'en lit aucun."""
    connector = await _connector(app)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE oidc_connectors SET roles_claim = $2 WHERE id = $1", connector, claim
        )
        for role, profile_id in mappings.items():
            await db_create_mapping(conn, connector, role, profile_id)
    return connector


async def _default_within(app: FastAPI, caps: list[str]) -> None:
    """Le profil par défaut n'a que ces capacités."""
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE profiles SET capabilities = $1 WHERE is_default", caps)


async def test_retirer_la_marque_d_un_administrateur_refuse(
    admin: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(users_api, "log", structlog.get_logger())
    carol = await _admin_member(app)
    await _pin(app, carol)
    staff = await _profile(app, ["users:read"])
    connector = await _role_connector(app, {"admins": await _admin_profile(app), "staff": staff})
    await _manager(app, admin)
    with capture_logs() as logs:
        response = await admin.delete(f"/api/users/{carol}/pin")
    _refused(response, "admin_removal_needs_admin")
    assert await _pinned(app, carol)
    assert await _unpin_audits(app, carol) == 0
    assert [(e["reason"], e["user_id"]) for e in logs if e["event"] == "user_grant_refused"] == [
        ("admin_removal_needs_admin", str(carol))
    ]
    # Sa connexion suivante, avec un rôle plus étroit, ne lui retire donc rien.
    async with app.state.pool.acquire() as conn:
        await apply_role_mapping(conn, connector, ["staff"], carol)
        still = await conn.fetchval("SELECT profile_id FROM users WHERE id = $1", carol)
    assert still == await _admin_profile(app)


async def test_retirer_sa_propre_marque_quand_un_role_donne_plus_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    await _default_within(app, ["users:read"])
    wider = await _profile(app, [*_MANAGER, "secrets:read"])
    await _role_connector(app, {"gestion": wider})
    me = await _manager(app, admin)
    await _pin(app, me)
    _refused(await admin.delete(f"/api/users/{me}/pin"), "grant_exceeds_own_rights")
    assert await _pinned(app, me)
    assert await _unpin_audits(app, me) == 0


async def test_retirer_la_marque_quand_le_profil_par_defaut_donne_plus_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    # Sans rôle correspondant, la connexion donne le profil par défaut : il compte aussi.
    await _default_within(app, ["users:read", "secrets:read"])
    await _role_connector(app, {"lecture": await _profile(app, ["users:read"])})
    member = await _insert_member(app)
    await _pin(app, member)
    await _manager(app, admin)
    _refused(await admin.delete(f"/api/users/{member}/pin"), "grant_exceeds_own_rights")
    assert await _pinned(app, member)


async def test_retirer_la_marque_dans_ses_droits_permis(admin: AsyncClient, app: FastAPI) -> None:
    await _default_within(app, ["users:read"])
    await _role_connector(app, {"lecture": await _profile(app, ["users:read"])})
    # Un connecteur qui ne lit aucun rôle ne donne aucun profil : il n'empêche rien.
    await _role_connector(app, {"admins": await _admin_profile(app)}, claim=" ")
    member = await _insert_member(app)
    await _pin(app, member)
    me = await _manager(app, admin)
    await _pin(app, me)
    for target in (member, me):
        response = await admin.delete(f"/api/users/{target}/pin")
        assert response.status_code == 200, response.text
        assert not await _pinned(app, target)
        assert await _unpin_audits(app, target) == 1
    unknown = await admin.delete(f"/api/users/{uuid.uuid4()}/pin")
    assert unknown.status_code == 404 and unknown.json()["error"] == "user_not_found"


async def test_retirer_la_marque_sans_correspondance_de_role_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    # Aucun connecteur ne donne de profil : le profil par défaut ne revient pas non plus.
    await _default_within(app, ["secrets:read"])
    member = await _insert_member(app)
    await _pin(app, member)
    await _manager(app, admin)
    assert (await admin.delete(f"/api/users/{member}/pin")).status_code == 200
    assert not await _pinned(app, member)


async def test_retirer_la_marque_d_un_compte_sans_marque_repond_comme_avant(
    admin: AsyncClient, app: FastAPI
) -> None:
    other_admin = await _admin_member(app)
    await _role_connector(app, {"admins": await _admin_profile(app)})
    await _manager(app, admin)
    # Rien ne change : aucune raison de refuser.
    assert (await admin.delete(f"/api/users/{other_admin}/pin")).json() == {"ok": True}


async def test_l_administrateur_retire_toute_marque(admin: AsyncClient, app: FastAPI) -> None:
    await _role_connector(app, {"admins": await _admin_profile(app)})
    for target in (await _admin_member(app), await _insert_member(app)):
        await _pin(app, target)
        assert (await admin.delete(f"/api/users/{target}/pin")).status_code == 200
        assert not await _pinned(app, target)


async def test_le_refus_de_la_marque_vaut_pour_tout_appelant_du_service(
    admin: AsyncClient, app: FastAPI
) -> None:
    carol = await _admin_member(app)
    await _pin(app, carol)
    me = await _manager(app, admin)
    async with app.state.pool.acquire() as conn:
        author = await db_get_user_by_id(conn, me)
        assert author is not None
        with pytest.raises(PinRemovalRefusedError) as refused:
            await db_remove_pin(conn, author, carol)
    assert refused.value.code == "admin_removal_needs_admin"
    assert await _pinned(app, carol)


# --- Ticket F1 (f5a6eb7e) : retirer ou réordonner une correspondance de rôle OIDC ----------
# Retirer ou déplacer une correspondance change le profil que reçoivent, à leur connexion
# suivante, les comptes dont les rôles en désignent plusieurs. Règle retenue : si l'une des
# correspondances du connecteur donne un profil que l'auteur n'aurait pas pu donner, il ne
# retire ni ne réordonne celles de ce connecteur.


async def _ordered_mappings(app: FastAPI, connector: uuid.UUID) -> list[tuple[str, uuid.UUID]]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT role_value, id FROM oidc_role_mappings WHERE connector_id = $1 "
            "ORDER BY position",
            connector,
        )
    return [(r["role_value"], r["id"]) for r in rows]


async def _mapping_audits(app: FastAPI, connector: uuid.UUID) -> int:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "SELECT count(*) FROM audit_log WHERE object_type = 'oidc_connector' "
            "AND object_id = $1 AND detail->>'change' IN ('mapping_deleted', 'mappings_reordered')",
            str(connector),
        )
    return int(value)


async def test_supprimer_une_correspondance_vers_administrateur_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    staff = await _profile(app, ["users:read"], name="Equipe")
    connector = await _role_connector(
        app, {"admins": await _admin_profile(app), "staff": staff}, claim="groups"
    )
    mapped_admin = await _admin_member(app)  # profil venu des rôles : non fixé à la main
    await _admin_member(app)  # l'instance garde un autre administrateur
    (_, admin_mapping), _ = await _ordered_mappings(app, connector)
    await _manager(app, admin, _OIDC_MANAGER)
    response = await admin.delete(f"/api/oidc/connectors/{connector}/mappings/{admin_mapping}")
    _refused(response, "grant_exceeds_own_rights")
    assert [r for r, _ in await _ordered_mappings(app, connector)] == ["admins", "staff"]
    assert await _mapping_audits(app, connector) == 0
    # La connexion suivante de l'administratrice lui laisse donc son profil.
    async with app.state.pool.acquire() as conn:
        await apply_role_mapping(conn, connector, ["admins", "staff"], mapped_admin)
        kept = await conn.fetchval("SELECT profile_id FROM users WHERE id = $1", mapped_admin)
    assert kept == await _admin_profile(app)


async def test_reordonner_les_correspondances_d_un_connecteur_vers_administrateur_refuse(
    admin: AsyncClient, app: FastAPI
) -> None:
    staff = await _profile(app, ["users:read"])
    connector = await _role_connector(app, {"admins": await _admin_profile(app), "staff": staff})
    before = await _ordered_mappings(app, connector)
    await _manager(app, admin, _OIDC_MANAGER)
    order = [str(mapping) for _, mapping in reversed(before)]
    response = await admin.put(f"/api/oidc/connectors/{connector}/mappings", json={"order": order})
    _refused(response, "grant_exceeds_own_rights")
    assert await _ordered_mappings(app, connector) == before
    assert await _mapping_audits(app, connector) == 0


async def test_correspondances_dans_ses_droits_supprimees_et_reordonnees_comme_avant(
    admin: AsyncClient, app: FastAPI
) -> None:
    readers = await _profile(app, ["users:read"])
    oidc_readers = await _profile(app, ["oidc:read"])
    connector = await _role_connector(app, {"a": readers, "b": oidc_readers, "c": readers})
    await _manager(app, admin, _OIDC_MANAGER)
    url = f"/api/oidc/connectors/{connector}/mappings"
    (_, first), (_, second), (_, third) = await _ordered_mappings(app, connector)
    response = await admin.put(url, json={"order": [str(third), str(first), str(second)]})
    assert response.status_code == 200, response.text
    assert [r for r, _ in await _ordered_mappings(app, connector)] == ["c", "a", "b"]
    response = await admin.delete(f"{url}/{first}")
    assert response.status_code == 204, response.text
    assert [r for r, _ in await _ordered_mappings(app, connector)] == ["c", "b"]


async def test_supprimer_la_correspondance_d_un_autre_connecteur_ne_supprime_rien(
    admin: AsyncClient, app: FastAPI
) -> None:
    readers = await _profile(app, ["users:read"])
    route_connector = await _role_connector(app, {"a": readers})
    other = await _role_connector(app, {"b": readers})
    [(_, other_mapping)] = await _ordered_mappings(app, other)
    url = f"/api/oidc/connectors/{route_connector}/mappings"
    for author in ("admin", "manager"):
        if author == "manager":
            await _manager(app, admin, _OIDC_MANAGER)
        for mapping in (other_mapping, uuid.uuid4()):
            response = await admin.delete(f"{url}/{mapping}")
            assert response.status_code == 404, response.text
            assert response.json()["error"] == "mapping_not_found"
    assert [r for r, _ in await _ordered_mappings(app, other)] == ["b"]
    assert await _mapping_audits(app, route_connector) == 0


async def test_l_administrateur_supprime_et_reordonne_toute_correspondance(
    admin: AsyncClient, app: FastAPI
) -> None:
    staff = await _profile(app, ["users:read"])
    connector = await _role_connector(app, {"admins": await _admin_profile(app), "staff": staff})
    url = f"/api/oidc/connectors/{connector}/mappings"
    (_, admin_mapping), (_, staff_mapping) = await _ordered_mappings(app, connector)
    response = await admin.put(url, json={"order": [str(staff_mapping), str(admin_mapping)]})
    assert response.status_code == 200, response.text
    assert (await admin.delete(f"{url}/{admin_mapping}")).status_code == 204
    assert [r for r, _ in await _ordered_mappings(app, connector)] == ["staff"]


# --- Cause n° 6 (aae92938) : la règle est dans le service, pour tout appelant -------------
# Chaque fonction gardée du service refuse elle-même, avant d'écrire, avec le même code que
# sa route. La liste des chemins d'écriture est tenue par `test_grant_write_paths.py`.

_EVERY_MANAGER = [*_MANAGER, "oidc:read", "oidc:write", "settings:read", "settings:write"]


async def test_chaque_fonction_gardee_refuse_ce_que_l_auteur_ne_peut_pas_donner(
    admin: AsyncClient, app: FastAPI
) -> None:
    from ossie_studio.oidc.mapping import create_mapping, order_mappings, remove_mapping
    from ossie_studio.profiles.edits import edit_profile, mark_default_profile, new_profile
    from ossie_studio.profiles.service import db_get_profile
    from ossie_studio.teams.rights import (
        add_member,
        attach_space_team,
        change_team_profile,
        remove_member,
        remove_team,
    )
    from ossie_studio.users.grants import GrantRefusedError
    from ossie_studio.users.service import assign_user_profile

    wider_id = await _profile(app, ["secrets:write"])
    wide_team, admin_team = await _team(app, wider_id), await _team(app, await _admin_profile(app))
    plain_team, space = await _team(app), await _space(app)
    member = await _insert_member(app)
    await _join(app, member, admin_team)
    connector = await _role_connector(app, {"large": wider_id})
    [(_, mapping)] = await _ordered_mappings(app, connector)
    me = await _manager(app, admin, _EVERY_MANAGER)
    async with app.state.pool.acquire() as conn:
        author = await db_get_user_by_id(conn, me)
        wider = await db_get_profile(conn, wider_id)
        mine = await db_get_profile(conn, await _profile(app, ["users:read"]))
        # Sur un espace, seules les capacités déclinables par espace comptent.
        on_space = await db_get_profile(conn, await _profile(app, ["sources:declare"]))
        assert author is not None and wider is not None
        assert mine is not None and on_space is not None
        attempts = {
            "assign_user_profile": assign_user_profile(conn, author, member, wider),
            "add_member": add_member(conn, author, member, wide_team),
            "remove_member": remove_member(conn, author, member, admin_team),
            "remove_team": remove_team(conn, author, admin_team),
            "change_team_profile": change_team_profile(conn, author, plain_team, wider),
            "attach_space_team": attach_space_team(conn, author, space, plain_team, on_space),
            "new_profile": new_profile(conn, author, "Plus large", "", ["secrets:write"]),
            "edit_profile": edit_profile(conn, author, mine, mine.name, "", ["secrets:write"], {}),
            "mark_default_profile": mark_default_profile(conn, author, wider),
            "create_mapping": create_mapping(conn, author, connector, "autre", wider),
            "remove_mapping": remove_mapping(conn, author, connector, mapping),
            "order_mappings": order_mappings(conn, author, connector, [mapping]),
        }
        codes: dict[str, str] = {}
        for name, attempt in attempts.items():
            try:
                await attempt
                codes[name] = "accepté"
            except GrantRefusedError as refused:
                codes[name] = refused.code
    assert codes == {
        "assign_user_profile": "grant_exceeds_own_rights",
        "add_member": "grant_exceeds_own_rights",
        "remove_member": "admin_removal_needs_admin",
        "remove_team": "admin_removal_needs_admin",
        "change_team_profile": "grant_exceeds_own_rights",
        "attach_space_team": "grant_exceeds_own_rights",
        "new_profile": "profile_exceeds_own_rights",
        "edit_profile": "profile_exceeds_own_rights",
        "mark_default_profile": "grant_exceeds_own_rights",
        "create_mapping": "grant_exceeds_own_rights",
        "remove_mapping": "grant_exceeds_own_rights",
        "order_mappings": "grant_exceeds_own_rights",
    }
    # Rien n'est écrit.
    assert await _teams_of(app, member) == {admin_team}
    assert await _team_profile(app, plain_team) is None
    assert await _attached(app, space, plain_team) is None
    assert await _mappings(app, connector) == ["large"]
