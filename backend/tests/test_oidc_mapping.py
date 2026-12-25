from __future__ import annotations

import asyncio
import uuid

import pytest
import structlog
from fastapi import FastAPI
from httpx import AsyncClient
from structlog.testing import capture_logs

from ossie_studio.oidc import mapping
from ossie_studio.oidc.mapping import (
    apply_role_mapping,
    db_create_mapping,
    resolve_mapped_profile,
)
from ossie_studio.oidc.roles import extract_roles, navigate_claim, roles_from_claims
from tests.conftest import bootstrap_admin

# --- Lecture du claim (point d'adaptation isolé) -----------------------------


def test_extract_roles_des_deux_formes() -> None:
    assert extract_roles(["ossie-admins", "dev"]) == ["ossie-admins", "dev"]  # Keycloak
    assert extract_roles({"ossie-admins": {}, "dev": {}}) == ["ossie-admins", "dev"]  # Zitadel
    assert extract_roles("pas une liste") == []  # autre forme → aucun rôle
    assert extract_roles(42) == []


def test_navigate_claim_pointe() -> None:
    claims = {"realm_access": {"roles": ["a"]}}
    assert navigate_claim(claims, "realm_access.roles") == ["a"]
    assert navigate_claim(claims, "realm_access.absent") is None
    assert navigate_claim({}, "x") is None


def test_roles_from_claims() -> None:
    assert roles_from_claims({"groups": ["g1"]}, "groups") == ["g1"]
    assert roles_from_claims({}, "groups") == []
    assert roles_from_claims({"groups": "mauvaise forme"}, "groups") == []


# --- Helpers DB --------------------------------------------------------------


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


async def _profile(app: FastAPI, name: str, is_admin: bool = False) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        if is_admin:
            value = await conn.fetchval("SELECT id FROM profiles WHERE is_admin")
        else:
            value = await conn.fetchval(
                "INSERT INTO profiles (name) VALUES ($1) RETURNING id", name
            )
    assert isinstance(value, uuid.UUID)
    return value


async def _user(app: FastAPI, email: str, profile_id: uuid.UUID, pinned: bool = False) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO users (email, role, profile_id, profile_pinned) "
            "VALUES ($1, 'user', $2, $3) RETURNING id",
            email,
            profile_id,
            pinned,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _user_profile(app: FastAPI, user_id: uuid.UUID) -> uuid.UUID | None:
    async with app.state.pool.acquire() as conn:
        return await conn.fetchval("SELECT profile_id FROM users WHERE id = $1", user_id)


# --- Résolution et application ----------------------------------------------


async def test_ordre_premiere_correspondance_gagne(app: FastAPI) -> None:
    cid = await _connector(app)
    p1 = await _profile(app, "P1")
    p2 = await _profile(app, "P2")
    async with app.state.pool.acquire() as conn:
        await db_create_mapping(conn, cid, "a", p1)
        await db_create_mapping(conn, cid, "b", p2)
        assert await resolve_mapped_profile(conn, cid, ["b", "a"]) == p1  # a est en premier
        assert await resolve_mapped_profile(conn, cid, ["b"]) == p2
        assert await resolve_mapped_profile(conn, cid, ["autre"]) is None


async def test_application_et_profil_fixe(app: FastAPI) -> None:
    cid = await _connector(app)
    default = await _profile(app, "Défaut")
    target = await _profile(app, "Cible")
    async with app.state.pool.acquire() as conn:
        await db_create_mapping(conn, cid, "dev", target)
    # Non fixé : la correspondance s'applique.
    user = await _user(app, "libre@example.org", default, pinned=False)
    async with app.state.pool.acquire() as conn:
        await apply_role_mapping(conn, cid, ["dev"], user)
    assert await _user_profile(app, user) == target
    # Fixé à la main : la correspondance ne change rien.
    pinned_user = await _user(app, "fixe@example.org", default, pinned=True)
    async with app.state.pool.acquire() as conn:
        await apply_role_mapping(conn, cid, ["dev"], pinned_user)
    assert await _user_profile(app, pinned_user) == default


async def test_anti_verrouillage_dernier_admin(app: FastAPI) -> None:
    cid = await _connector(app)
    admin_profile = await _profile(app, "", is_admin=True)
    other = await _profile(app, "Sans")
    async with app.state.pool.acquire() as conn:
        await db_create_mapping(conn, cid, "retro", other)
    # Seul administrateur, non fixé : la correspondance ne doit pas le rétrograder.
    sole_admin = await _user(app, "admin@example.org", admin_profile, pinned=False)
    async with app.state.pool.acquire() as conn:
        await apply_role_mapping(conn, cid, ["retro"], sole_admin)
    assert await _user_profile(app, sole_admin) == admin_profile


# --- Rôle perdu (décision de Gael, ticket 577667cd) ---------------------------
# « Oui, profil par défaut à chaque connexion, sauf profil fixé à la main, sauf connecteur
# sans correspondance de rôles, et jamais pour le dernier administrateur. »


async def _mapped_connector(app: FastAPI, role: str, profile_id: uuid.UUID) -> uuid.UUID:
    """Un connecteur réglé : claim de rôles lu, une correspondance."""
    cid = await _connector(app)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE oidc_connectors SET roles_claim = 'roles' WHERE id = $1", cid)
        await db_create_mapping(conn, cid, role, profile_id)
    return cid


async def _default_profile(app: FastAPI) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval("SELECT id FROM profiles WHERE is_default")
    assert isinstance(value, uuid.UUID)
    return value


async def _apply(app: FastAPI, cid: uuid.UUID, roles: list[str], user: uuid.UUID) -> None:
    async with app.state.pool.acquire() as conn:
        await apply_role_mapping(conn, cid, roles, user)


async def test_role_perdu_retour_au_profil_par_defaut(app: FastAPI) -> None:
    target = await _profile(app, "Cible")
    cid = await _mapped_connector(app, "dev", target)
    default = await _default_profile(app)
    user = await _user(app, "lea@example.org", target)
    # Rôles sans correspondance : retour au profil par défaut.
    await _apply(app, cid, ["autre"], user)
    assert await _user_profile(app, user) == default
    # Le rôle revient : la correspondance s'applique de nouveau.
    await _apply(app, cid, ["dev"], user)
    assert await _user_profile(app, user) == target
    # Aucun rôle (claim vide, absent ou de forme inattendue) : profil par défaut aussi.
    await _apply(app, cid, [], user)
    assert await _user_profile(app, user) == default


async def test_role_perdu_profil_venu_d_une_inscription_ramene_au_defaut(app: FastAPI) -> None:
    # La décision ne fait pas d'exception pour un profil donné par une configuration
    # d'inscription (non fixé à la main) : il est ramené au défaut, lui aussi.
    arrival_profile = await _profile(app, "Arrivée")
    cid = await _mapped_connector(app, "dev", await _profile(app, "Mappé"))
    user = await _user(app, "arrivee@example.org", arrival_profile)
    await _apply(app, cid, ["sans-correspondance"], user)
    assert await _user_profile(app, user) == await _default_profile(app)


async def test_role_perdu_profil_fixe_a_la_main_inchange(app: FastAPI) -> None:
    target = await _profile(app, "Fixé")
    cid = await _mapped_connector(app, "dev", await _profile(app, "Autre"))
    user = await _user(app, "fixe-perdu@example.org", target, pinned=True)
    await _apply(app, cid, ["autre"], user)
    await _apply(app, cid, [], user)
    assert await _user_profile(app, user) == target


async def test_role_perdu_connecteur_sans_correspondance_inchange(app: FastAPI) -> None:
    kept = await _profile(app, "Gardé")
    cid = await _connector(app)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE oidc_connectors SET roles_claim = 'roles' WHERE id = $1", cid)
    user = await _user(app, "sans-corresp@example.org", kept)
    await _apply(app, cid, ["autre"], user)
    await _apply(app, cid, [], user)
    assert await _user_profile(app, user) == kept


async def test_role_perdu_connecteur_sans_claim_de_roles_inchange(app: FastAPI) -> None:
    # Des correspondances, mais aucun claim de rôles réglé : aucune correspondance n'est
    # possible, le connecteur compte comme « sans correspondance » (critère 3 du ticket).
    kept = await _profile(app, "Gardé sans claim")
    cid = await _connector(app)
    async with app.state.pool.acquire() as conn:
        await db_create_mapping(conn, cid, "dev", await _profile(app, "Jamais"))
    user = await _user(app, "sans-claim@example.org", kept)
    await _apply(app, cid, [], user)
    assert await _user_profile(app, user) == kept
    # Un claim fait d'espaces ne se lit pas non plus : toujours « sans correspondance ».
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE oidc_connectors SET roles_claim = '   ' WHERE id = $1", cid)
    await _apply(app, cid, [], user)
    assert await _user_profile(app, user) == kept


async def test_role_perdu_dernier_administrateur_jamais_retrograde(app: FastAPI) -> None:
    admin_profile = await _profile(app, "", is_admin=True)
    cid = await _mapped_connector(app, "ossie-admins", admin_profile)
    sole_admin = await _user(app, "seul-admin@example.org", admin_profile)
    await _apply(app, cid, ["autre"], sole_admin)
    await _apply(app, cid, [], sole_admin)
    assert await _user_profile(app, sole_admin) == admin_profile


async def test_role_perdu_administrateur_qui_n_est_pas_le_dernier_retrograde(
    app: FastAPI,
) -> None:
    admin_profile = await _profile(app, "", is_admin=True)
    cid = await _mapped_connector(app, "ossie-admins", admin_profile)
    await _user(app, "autre-admin@example.org", admin_profile)
    lea = await _user(app, "lea-admin@example.org", admin_profile)
    await _apply(app, cid, ["autre"], lea)
    assert await _user_profile(app, lea) == await _default_profile(app)


async def test_role_perdu_un_administrateur_desactive_ne_compte_pas(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ticket d42bfe5b : le seul autre administrateur est désactivé, il ne peut rien réparer.
    monkeypatch.setattr(mapping, "log", structlog.get_logger())
    admin_profile = await _profile(app, "", is_admin=True)
    cid = await _mapped_connector(app, "ossie-admins", admin_profile)
    disabled = await _user(app, "desactive@example.org", admin_profile)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE users SET disabled_at = now() WHERE id = $1", disabled)
    last = await _user(app, "dernier-actif@example.org", admin_profile)
    with capture_logs() as logs:
        await _apply(app, cid, ["autre"], last)
    assert await _user_profile(app, last) == admin_profile
    assert [(e["event"], e["user_id"]) for e in logs] == [
        ("oidc_mapping_admin_lockout_skipped", str(last))
    ]


async def test_role_perdu_deux_connexions_simultanees_un_administrateur_reste(
    app: FastAPI,
) -> None:
    admin_profile = await _profile(app, "", is_admin=True)
    cid = await _mapped_connector(app, "ossie-admins", admin_profile)
    lea = await _user(app, "lea-ensemble@example.org", admin_profile)
    max_ = await _user(app, "max-ensemble@example.org", admin_profile)
    async with app.state.pool.acquire() as one, app.state.pool.acquire() as two:
        transaction = one.transaction()
        await transaction.start()
        await apply_role_mapping(one, cid, [], lea)
        late = asyncio.create_task(apply_role_mapping(two, cid, [], max_))
        await asyncio.wait({late}, timeout=0.5)
        await transaction.commit()
        await asyncio.wait_for(late, timeout=10)
    assert await _user_profile(app, lea) == await _default_profile(app)
    assert await _user_profile(app, max_) == admin_profile


async def test_role_perdu_sans_profil_par_defaut_compte_sans_profil(app: FastAPI) -> None:
    # Repli : aucun profil ne porte la marque « par défaut » (état anormal). Le compte perd
    # son profil plutôt que de garder celui que le rôle donnait — comme un compte créé à
    # la première connexion dans ce même état.
    target = await _profile(app, "Cible sans défaut")
    cid = await _mapped_connector(app, "dev", target)
    user = await _user(app, "sans-defaut@example.org", target)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE profiles SET is_default = false WHERE is_default")
    await _apply(app, cid, ["autre"], user)
    assert await _user_profile(app, user) is None


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def test_api_claim_et_correspondances(admin: AsyncClient, app: FastAPI) -> None:
    cid = await _connector(app)
    pid = (await admin.post("/api/profiles", json={"name": "Admins", "capabilities": []})).json()[
        "id"
    ]
    claim = await admin.put(
        f"/api/oidc/connectors/{cid}/roles-claim", json={"roles_claim": "realm_access.roles"}
    )
    assert claim.status_code == 200
    added = await admin.post(
        f"/api/oidc/connectors/{cid}/mappings",
        json={"role_value": "ossie-admins", "profile_id": pid},
    )
    assert added.status_code == 201
    dup = await admin.post(
        f"/api/oidc/connectors/{cid}/mappings",
        json={"role_value": "ossie-admins", "profile_id": pid},
    )
    assert dup.status_code == 409
    assert dup.json()["error"] == "mapping_duplicate"
    # La liste reflète le claim et les correspondances.
    connectors = (await admin.get("/api/oidc/connectors")).json()["connectors"]
    connector = next(c for c in connectors if c["id"] == str(cid))
    assert connector["roles_claim"] == "realm_access.roles"
    assert [m["role_value"] for m in connector["mappings"]] == ["ossie-admins"]
    # Supprimer un profil visé par une correspondance est refusé.
    refused = await admin.delete(f"/api/profiles/{pid}")
    assert refused.status_code == 409
    assert refused.json()["error"] == "profile_in_mapping"
    # Supprimer la correspondance puis le profil redevient possible.
    assert (
        await admin.delete(f"/api/oidc/connectors/{cid}/mappings/{added.json()['id']}")
    ).status_code == 204
    assert (await admin.delete(f"/api/profiles/{pid}")).status_code == 204


async def test_api_retirer_la_marque(admin: AsyncClient, app: FastAPI) -> None:
    default = await _profile(app, "Défaut2")
    user = await _user(app, "fixe2@example.org", default, pinned=True)
    removed = await admin.delete(f"/api/users/{user}/pin")
    assert removed.status_code == 200
    async with app.state.pool.acquire() as conn:
        pinned = await conn.fetchval("SELECT profile_pinned FROM users WHERE id = $1", user)
    assert pinned is False
