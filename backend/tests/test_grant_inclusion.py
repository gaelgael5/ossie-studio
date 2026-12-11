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
from fastapi import FastAPI
from httpx import AsyncClient, Response

from ossie_studio.users.service import search_key
from tests.conftest import bootstrap_admin, create_plain_user, login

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
        value = await conn.fetchval(
            "INSERT INTO git_spaces (name, connection_id, repo_url, last_probe_status) "
            "VALUES ($1, $2, $3, 'valid') RETURNING id",
            f"espace-{uuid.uuid4().hex[:8]}",
            connection_id,
            f"https://github.com/o/{uuid.uuid4().hex[:8]}",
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
