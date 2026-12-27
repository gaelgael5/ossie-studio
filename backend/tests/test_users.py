from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from ossie_studio.users.service import (
    AdminLockoutError,
    db_assign_profile,
    db_lock_admin_holders,
    search_key,
)
from tests.conftest import bootstrap_admin, create_plain_user, login
from tests.space_connection_helpers import insert_space


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def _insert_user(app: FastAPI, email: str, display_name: str = "") -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "INSERT INTO users (email, role, display_name, search_key) "
            "VALUES ($1, 'user', $2, $3) RETURNING id",
            email,
            display_name,
            search_key(display_name, email),
        )
    assert isinstance(user_id, uuid.UUID)
    return user_id


async def _admin_user_id(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval("SELECT id FROM users WHERE role = 'admin'")
    assert isinstance(value, uuid.UUID)
    return value


async def _profile(admin: AsyncClient, name: str, caps: list[str]) -> str:
    created = await admin.post("/api/profiles", json={"name": name, "capabilities": caps})
    return created.json()["id"]


async def test_recherche_insensible_casse_et_accents(admin: AsyncClient, app: FastAPI) -> None:
    await _insert_user(app, "jose@example.org", "José Pérez")
    await _insert_user(app, "autre@example.org", "Quelqu'un d'autre")
    # Par le nom, sans accents ni casse.
    by_name = await admin.get("/api/users", params={"q": "perez"})
    assert by_name.status_code == 200
    emails = [u["email"] for u in by_name.json()["users"]]
    assert "jose@example.org" in emails
    assert "autre@example.org" not in emails
    # Par l'email partiel.
    by_email = await admin.get("/api/users", params={"q": "JOSE@"})
    assert [u["email"] for u in by_email.json()["users"]] == ["jose@example.org"]


async def test_identifiant_ou_parametre_mal_forme_refus_nomme(admin: AsyncClient) -> None:
    """Ticket c8d91e9d : un identifiant d'adresse qui n'est pas un UUID, ou un paramètre
    de requête d'un type faux, est refusé au format de l'application, champ nommé, et non
    au format `{"detail": [...]}` de FastAPI que l'écran ne savait pas lire."""
    malformed = await admin.delete("/api/users/pas-un-uuid/pin")
    assert malformed.status_code == 422
    assert malformed.json() == {
        "error": "invalid_request",
        "error_args": {"problems": [{"field": "user_id", "type": "uuid_parsing"}]},
    }
    paged = await admin.get("/api/users", params={"limit": "beaucoup"})
    assert paged.status_code == 422
    assert paged.json() == {
        "error": "invalid_request",
        "error_args": {"problems": [{"field": "limit", "type": "int_parsing"}]},
    }


async def test_aucun_resultat(admin: AsyncClient) -> None:
    response = await admin.get("/api/users", params={"q": "introuvable-xyz"})
    assert response.status_code == 200
    assert response.json()["users"] == []
    assert response.json()["total"] == 0


async def test_filtre_par_profil(admin: AsyncClient, app: FastAPI) -> None:
    pid = await _profile(admin, "Lecteur", ["secrets:read"])
    user_id = await _insert_user(app, "lecteur@example.org", "Lecteur Un")
    await admin.put(f"/api/users/{user_id}/profile", json={"profile_id": pid})
    filtered = await admin.get("/api/users", params={"profile_id": pid})
    assert [u["email"] for u in filtered.json()["users"]] == ["lecteur@example.org"]


async def test_assignation_effective_a_la_requete_suivante(
    admin: AsyncClient, app: FastAPI
) -> None:
    pid = await _profile(admin, "Lecteur secrets", ["secrets:read"])
    await create_plain_user(app, "membre@example.org", "mot-de-passe-simple")
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'membre@example.org'")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as member:
        await login(member, "membre@example.org", "mot-de-passe-simple")
        # Avant assignation : pas de capacité.
        assert (await member.get("/api/secrets")).status_code == 403
        await admin.put(f"/api/users/{user_id}/profile", json={"profile_id": pid})
        # Après, sans reconnexion : la capacité vaut.
        assert (await member.get("/api/secrets")).status_code == 200


async def test_anti_verrouillage_dernier_admin(admin: AsyncClient, app: FastAPI) -> None:
    pid = await _profile(admin, "Standard", ["secrets:read"])
    admin_id = await _admin_user_id(app)
    response = await admin.put(f"/api/users/{admin_id}/profile", json={"profile_id": pid})
    assert response.status_code == 409
    assert response.json()["error"] == "admin_lockout"


# --- Garder un administrateur actif (ticket d42bfe5b) ---------------------------------------


async def _second_admin(app: FastAPI) -> uuid.UUID:
    """Un autre compte actif au profil Administrateur."""
    user_id = await _insert_user(app, f"admin-{uuid.uuid4().hex[:6]}@example.org")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET profile_id = (SELECT id FROM profiles WHERE is_admin) WHERE id = $1",
            user_id,
        )
    return user_id


async def _active_admins(app: FastAPI) -> set[uuid.UUID]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT u.id FROM users u JOIN profiles p ON p.id = u.profile_id "
            "WHERE p.is_admin AND u.disabled_at IS NULL"
        )
    return {r["id"] for r in rows}


async def test_un_administrateur_desactive_ne_compte_pas(admin: AsyncClient, app: FastAPI) -> None:
    pid = await _profile(admin, "Lecteur", ["spaces:read"])
    me = await _admin_user_id(app)
    other = await _second_admin(app)
    assert (await admin.put(f"/api/users/{other}/disabled", json={"disabled": True})).is_success
    # L'autre ne peut plus se connecter : je suis le dernier administrateur actif.
    refused = await admin.put(f"/api/users/{me}/profile", json={"profile_id": pid})
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "admin_lockout"
    assert await _active_admins(app) == {me}
    # Réactivé, il compte de nouveau : je peux partir.
    assert (await admin.put(f"/api/users/{other}/disabled", json={"disabled": False})).is_success
    accepted = await admin.put(f"/api/users/{me}/profile", json={"profile_id": pid})
    assert accepted.status_code == 200, accepted.text
    assert await _active_admins(app) == {other}


async def test_retirer_le_profil_d_un_autre_administrateur_actif_ou_desactive_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    pid = await _profile(admin, "Lecteur", ["spaces:read"])
    me = await _admin_user_id(app)
    active, disabled = await _second_admin(app), await _second_admin(app)
    assert (await admin.put(f"/api/users/{disabled}/disabled", json={"disabled": True})).is_success
    # Le compte désactivé d'abord : il ne compte pas, mais je reste, moi, actif.
    for target in (active, disabled):
        response = await admin.put(f"/api/users/{target}/profile", json={"profile_id": pid})
        assert response.status_code == 200, response.text
    assert await _active_admins(app) == {me}


async def test_deux_retraits_simultanes_un_seul_passe(admin: AsyncClient, app: FastAPI) -> None:
    pid = uuid.UUID(await _profile(admin, "Lecteur", ["spaces:read"]))
    first, second = await _admin_user_id(app), await _second_admin(app)
    async with app.state.pool.acquire() as one, app.state.pool.acquire() as two:
        # Le premier retrait est écrit, sa transaction pas encore validée : le second ne doit
        # pas décider sur l'ancien état, il attend.
        transaction = one.transaction()
        await transaction.start()
        await db_assign_profile(one, first, pid)
        late = asyncio.create_task(db_assign_profile(two, second, pid))
        done, _pending = await asyncio.wait({late}, timeout=0.5)
        waited = not done
        await transaction.commit()
        with pytest.raises(AdminLockoutError):
            await asyncio.wait_for(late, timeout=10)
    assert waited
    assert await _active_admins(app) == {second}


# --- Désactiver ou supprimer le dernier administrateur actif (ticket c812e5e9) -------------
# Changer le profil, désactiver et supprimer passent par le même verrou et le même contrôle :
# lus chacun de leur côté, deux gestes simultanés laisseraient l'instance sans administrateur.

_ADMIN_PASSWORD = "mot-de-passe-second-admin"


@pytest.fixture
async def bob(admin: AsyncClient, app: FastAPI) -> AsyncIterator[tuple[uuid.UUID, AsyncClient]]:
    """Le second administrateur, connecté."""
    await create_plain_user(app, "bob@example.org", _ADMIN_PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = (SELECT id FROM profiles WHERE is_admin) "
            "WHERE email = 'bob@example.org' RETURNING id"
        )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "bob@example.org", _ADMIN_PASSWORD)
        yield user_id, second


def _remove(client: AsyncClient, gesture: str, user_id: uuid.UUID) -> Awaitable[Response]:
    if gesture == "disabled":
        return client.put(f"/api/users/{user_id}/disabled", json={"disabled": True})
    return client.post(f"/api/users/{user_id}/deletion", json={})


async def _waiting(app: FastAPI, count: int) -> None:
    """Attend que `count` gestes soient arrêtés sur le verrou (2 s au plus : sans verrou, ils
    ne s'arrêtent pas, et c'est le résultat qui le dit)."""
    for _ in range(40):
        async with app.state.pool.acquire() as conn:
            stopped = await conn.fetchval(
                "SELECT count(*) FROM pg_locks l JOIN pg_database d ON d.oid = l.database "
                "WHERE l.locktype = 'advisory' AND NOT l.granted AND d.datname = current_database()"
            )
        if stopped >= count:
            return
        await asyncio.sleep(0.05)


async def _user_audits(app: FastAPI, user_id: uuid.UUID) -> int:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "SELECT count(*) FROM audit_log WHERE object_type = 'user' AND object_id = $1",
            str(user_id),
        )
    return int(value)


@pytest.mark.parametrize("gesture", ["disabled", "deletion"])
async def test_ecarter_un_administrateur_pendant_qu_il_retire_le_profil_de_l_auteur(
    admin: AsyncClient, app: FastAPI, bob: tuple[uuid.UUID, AsyncClient], gesture: str
) -> None:
    pid = uuid.UUID(await _profile(admin, "Lecteur", ["spaces:read"]))
    alice, (bob_id, bob_client) = await _admin_user_id(app), bob
    async with app.state.pool.acquire() as conn:
        # Bob retire le profil d'Alice : écrit, pas encore validé.
        transaction = conn.transaction()
        await transaction.start()
        await db_assign_profile(conn, alice, pid)
        late = asyncio.ensure_future(_remove(admin, gesture, bob_id))
        await _waiting(app, 1)
        await transaction.commit()
        refused = await asyncio.wait_for(late, timeout=10)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "admin_lockout"
    assert await _active_admins(app) == {bob_id}
    # Rien n'a été écrit : ni journal, ni session coupée.
    assert await _user_audits(app, bob_id) == 0
    assert (await bob_client.get("/api/users")).status_code == 200


@pytest.mark.parametrize("gesture", ["disabled", "deletion"])
async def test_deux_administrateurs_qui_s_ecartent_l_un_l_autre_un_seul_passe(
    admin: AsyncClient, app: FastAPI, bob: tuple[uuid.UUID, AsyncClient], gesture: str
) -> None:
    alice, (bob_id, bob_client) = await _admin_user_id(app), bob
    async with app.state.pool.acquire() as conn:
        # Chacun a émis une clé d'API : la révoquer vise aussi la ligne de l'autre compte. Pris
        # après elle, le verrou laisserait les deux gestes se bloquer mutuellement.
        agent = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives) VALUES ('agent', '{}') RETURNING id"
        )
        for user_id, prefix in ((alice, "cle-a"), (bob_id, "cle-b")):
            await conn.execute(
                "INSERT INTO api_keys (label, prefix, key_hash, created_by, agent_profile_id) "
                "VALUES ($1, $1, $1, $2, $3)",
                prefix,
                user_id,
                agent,
            )
        transaction = conn.transaction()
        await transaction.start()
        await db_lock_admin_holders(conn)
        both = asyncio.gather(_remove(admin, gesture, bob_id), _remove(bob_client, gesture, alice))
        await _waiting(app, 2)
        await transaction.commit()
        answers = await asyncio.wait_for(both, timeout=10)
    assert sorted(a.status_code for a in answers) == [200, 409], [a.text for a in answers]
    assert next(a for a in answers if a.status_code == 409).json()["error"] == "admin_lockout"
    assert len(await _active_admins(app)) == 1


@pytest.mark.parametrize("gesture", ["disabled", "deletion"])
async def test_un_administrateur_d_equipe_n_ecarte_pas_le_dernier_profil_administrateur(
    admin: AsyncClient, app: FastAPI, gesture: str
) -> None:
    # L'auteur est administrateur par son équipe : il agit, mais ne compte pas.
    alice = await _admin_user_id(app)
    me = await _manager(app, admin, ["users:read"])
    team = await _team(app, await _admin_profile_id(app))
    async with app.state.pool.acquire() as conn:
        await conn.execute("INSERT INTO user_teams (user_id, team_id) VALUES ($1, $2)", me, team)
    refused = await _remove(admin, gesture, alice)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "admin_lockout"
    assert await _active_admins(app) == {alice}


@pytest.mark.parametrize("gesture", ["disabled", "deletion"])
async def test_ecarter_un_compte_qui_n_est_pas_le_dernier_administrateur_permis(
    admin: AsyncClient, app: FastAPI, gesture: str
) -> None:
    alice, other = await _admin_user_id(app), await _second_admin(app)
    plain = await _insert_user(app, "simple@example.org")
    asleep = await _second_admin(app)
    assert (await _remove(admin, "disabled", asleep)).status_code == 200
    # Un autre administrateur actif, un compte ordinaire, un administrateur déjà désactivé.
    for target in (other, plain, asleep):
        response = await _remove(admin, gesture, target)
        assert response.status_code == 200, response.text
    assert await _active_admins(app) == {alice}


@pytest.fixture
async def user_client(admin: AsyncClient, app: FastAPI) -> AsyncIterator[AsyncClient]:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "simple@example.org", "mot-de-passe-simple")
        yield second


async def test_non_admin_refuse(user_client: AsyncClient) -> None:
    assert (await user_client.get("/api/users")).status_code == 403


# --- Donner des droits (décision de Gael, ticket a3d3957d) ---------------------------------
# « exiger profiles:write : users:write ne suffit plus, 403 pour rattacher à une équipe
# porteuse d'un profil ou attribuer un profil administrateur » et « un non-administrateur ne
# peut attribuer qu'un profil dont il a lui-même toutes les capacités ».

_MANAGER_PASSWORD = "mot-de-passe-gestion"


async def _db_profile(app: FastAPI, name: str, caps: list[str]) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id", name, caps
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _admin_profile_id(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval("SELECT id FROM profiles WHERE is_admin")
    assert isinstance(value, uuid.UUID)
    return value


async def _manager(app: FastAPI, client: AsyncClient, caps: list[str]) -> uuid.UUID:
    """Un compte qui porte un profil aux capacités `caps`, connecté sur `client`."""
    profile_id = await _db_profile(app, f"Gestion {uuid.uuid4().hex[:6]}", caps)
    email = f"gest-{uuid.uuid4().hex[:6]}@example.org"
    await create_plain_user(app, email, _MANAGER_PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile_id
        )
    await login(client, email, _MANAGER_PASSWORD)
    assert isinstance(user_id, uuid.UUID)
    return user_id


async def _profile_of(app: FastAPI, user_id: uuid.UUID) -> uuid.UUID | None:
    async with app.state.pool.acquire() as conn:
        return await conn.fetchval("SELECT profile_id FROM users WHERE id = $1", user_id)


async def _team(app: FastAPI, profile_id: uuid.UUID | None = None) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO teams (name, slug, profile_id) VALUES ($1, $1, $2) RETURNING id",
            f"equipe-{uuid.uuid4().hex[:8]}",
            profile_id,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _attach_team_to_space(app: FastAPI, team_id: uuid.UUID, profile_id: uuid.UUID) -> None:
    async with app.state.pool.acquire() as conn:
        connection_id = await conn.fetchval("SELECT id FROM connections LIMIT 1")
        if connection_id is None:
            await conn.execute(
                "INSERT INTO secrets (slug, label, category, value_encrypted) "
                "VALUES ('gh-users', 'x', 'github', '\\x00')"
            )
            connection_id = await conn.fetchval(
                "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
                "last_status) VALUES ('GH', 'gh-users', 'github', 'https://github.com', "
                "'gh-users', 'moi', 'valid') RETURNING id"
            )
        space_id = await insert_space(
            conn,
            name=f"espace-{uuid.uuid4().hex[:8]}",
            like=connection_id,
            repo_url=f"https://github.com/o/{uuid.uuid4().hex[:8]}",
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            space_id,
            team_id,
            profile_id,
        )


async def _teams_of(app: FastAPI, user_id: uuid.UUID) -> list[uuid.UUID]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch("SELECT team_id FROM user_teams WHERE user_id = $1", user_id)
    return [r["team_id"] for r in rows]


async def test_assign_profile_administrateur_sans_profiles_write_refuse_403(
    admin: AsyncClient, app: FastAPI
) -> None:
    admin_profile = await _admin_profile_id(app)
    me = await _manager(app, admin, ["users:read", "users:write"])
    response = await admin.put(f"/api/users/{me}/profile", json={"profile_id": str(admin_profile)})
    assert response.status_code == 403
    assert response.json()["error"] == "grant_needs_profiles_write"
    assert await _profile_of(app, me) != admin_profile
    # Ni pour soi, ni pour un autre.
    other = await _insert_user(app, "autre-compte@example.org")
    response = await admin.put(
        f"/api/users/{other}/profile", json={"profile_id": str(admin_profile)}
    )
    assert response.status_code == 403
    assert await _profile_of(app, other) is None


async def test_assign_profile_administrateur_non_admin_avec_profiles_write_refuse_403(
    admin: AsyncClient, app: FastAPI
) -> None:
    # Le droit fort ne suffit pas : un non-administrateur n'a pas « toutes les capacités »
    # du profil Administrateur (qui les a toutes, y compris celles ajoutées après coup).
    admin_profile = await _admin_profile_id(app)
    me = await _manager(app, admin, ["users:read", "users:write", "profiles:write"])
    response = await admin.put(f"/api/users/{me}/profile", json={"profile_id": str(admin_profile)})
    assert response.status_code == 403
    assert response.json()["error"] == "grant_exceeds_own_rights"
    assert await _profile_of(app, me) != admin_profile


async def test_assign_profile_capacite_que_l_auteur_n_a_pas_refuse_403(
    admin: AsyncClient, app: FastAPI
) -> None:
    wider = await _db_profile(app, "Plus large", ["users:read", "secrets:write"])
    await _manager(app, admin, ["users:read", "users:write", "profiles:write"])
    other = await _insert_user(app, "cible@example.org")
    response = await admin.put(f"/api/users/{other}/profile", json={"profile_id": str(wider)})
    assert response.status_code == 403
    assert response.json()["error"] == "grant_exceeds_own_rights"
    assert await _profile_of(app, other) is None


async def test_assign_profile_inclus_dans_les_capacites_de_l_auteur_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    narrower = await _db_profile(app, "Plus étroit", ["users:read"])
    empty = await _db_profile(app, "Sans capacité", [])
    await _manager(app, admin, ["users:read", "users:write"])
    other = await _insert_user(app, "cible-ok@example.org")
    for profile in (narrower, empty):
        response = await admin.put(f"/api/users/{other}/profile", json={"profile_id": str(profile)})
        assert response.status_code == 200, response.text
        assert await _profile_of(app, other) == profile


async def test_assign_profile_administrateur_par_un_administrateur_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    admin_profile = await _admin_profile_id(app)
    wider = await _db_profile(app, "Large", ["secrets:write", "profiles:write"])
    other = await _insert_user(app, "promu@example.org")
    for profile in (wider, admin_profile):
        response = await admin.put(f"/api/users/{other}/profile", json={"profile_id": str(profile)})
        assert response.status_code == 200, response.text
        assert await _profile_of(app, other) == profile


async def test_add_team_porteuse_d_un_profil_sans_profiles_write_refuse_403(
    admin: AsyncClient, app: FastAPI
) -> None:
    admin_team = await _team(app, await _admin_profile_id(app))
    reader_team = await _team(app, await _db_profile(app, "Lecture", ["users:read"]))
    me = await _manager(app, admin, ["users:read", "users:write"])
    for team in (admin_team, reader_team):
        response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(team)})
        assert response.status_code == 403
        assert response.json()["error"] == "grant_needs_profiles_write"
    assert await _teams_of(app, me) == []
    # Toujours pas administrateur : la gestion des utilisateurs reste refusée hors de son
    # profil (les réglages, par exemple).
    assert (await admin.get("/api/secrets")).status_code == 403


async def test_add_team_rattachee_a_un_espace_sans_profiles_write_refuse_403(
    admin: AsyncClient, app: FastAPI
) -> None:
    # Écueil du ticket : un rattachement d'espace donne des droits (sur cet espace) ; ne pas
    # regarder seulement `teams.profile_id`.
    team = await _team(app)
    await _attach_team_to_space(app, team, await _admin_profile_id(app))
    me = await _manager(app, admin, ["users:read", "users:write"])
    response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(team)})
    assert response.status_code == 403
    assert response.json()["error"] == "grant_needs_profiles_write"
    assert await _teams_of(app, me) == []


async def test_add_team_sans_profil_ni_espace_permis_avec_users_write(
    admin: AsyncClient, app: FastAPI
) -> None:
    team = await _team(app)
    me = await _manager(app, admin, ["users:read", "users:write"])
    response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(team)})
    assert response.status_code == 200, response.text
    assert await _teams_of(app, me) == [team]


async def test_add_team_porteuse_d_un_profil_avec_profiles_write_permis(
    admin: AsyncClient, app: FastAPI
) -> None:
    team = await _team(app, await _db_profile(app, "Lecture seule", ["users:read"]))
    spaced = await _team(app)
    await _attach_team_to_space(app, spaced, await _db_profile(app, "Espace", ["curation:read"]))
    # Il tient lui-même ce que les deux équipes donnent (règle d'inclusion, ticket 2ea36fe8).
    me = await _manager(
        app, admin, ["users:read", "users:write", "profiles:write", "curation:read"]
    )
    for target in (team, spaced):
        response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(target)})
        assert response.status_code == 200, response.text
    assert sorted(await _teams_of(app, me)) == sorted([team, spaced])


async def test_add_team_inconnue_reste_404(admin: AsyncClient, app: FastAPI) -> None:
    me = await _manager(app, admin, ["users:read", "users:write"])
    response = await admin.post(f"/api/users/{me}/teams", json={"team_id": str(uuid.uuid4())})
    assert response.status_code == 404
    assert response.json()["error"] == "team_not_found"
