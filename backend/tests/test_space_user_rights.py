"""Administrateur d'un espace et droit de supprimer un espace, accordés par personne et
par espace (décision de Gael, ticket 19a24032).

`spaces:delete` ne s'obtient que de trois façons : profil administrateur global, création
de l'espace, ou attribution par l'administrateur global ou un administrateur de l'espace.
Les profils (grille, copie, rattachement d'équipe) ne le donnent jamais."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.user_rights import db_grant_creator_rights
from tests.conftest import bootstrap_admin, create_plain_user, db_fetch, db_fetchval, login

PASSWORD = "motdepasse-solide"


async def _profile(app: FastAPI, name: str, caps: list[str]) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id", name, caps
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _person(app: FastAPI, email: str, profile_id: uuid.UUID | None = None) -> uuid.UUID:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile_id
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _space(app: FastAPI, name: str) -> uuid.UUID:
    """Un espace inséré en base, sans créateur connu (comme ceux d'avant le ticket)."""
    async with app.state.pool.acquire() as conn:
        connection_id = await conn.fetchval("SELECT id FROM connections LIMIT 1")
        if connection_id is None:
            await conn.execute(
                "INSERT INTO secrets (slug, label, category, value_encrypted) "
                "VALUES ('gh-admin-espace', 'x', 'github', '\\x00')"
            )
            connection_id = await conn.fetchval(
                "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
                "last_status) VALUES ('GH', 'gh', 'github', 'https://github.com', "
                "'gh-admin-espace', 'moi', 'valid') RETURNING id"
            )
        value = await conn.fetchval(
            "INSERT INTO git_spaces (name, connection_id, repo_url, last_probe_status) "
            "VALUES ($1, $2, $3, 'valid') RETURNING id",
            name,
            connection_id,
            f"https://github.com/o/{name}",
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _grant(app: FastAPI, space_id: uuid.UUID, user_id: uuid.UUID, right: str) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) VALUES ($1, $2, $3)",
            space_id,
            user_id,
            right,
        )


async def _caps(app: FastAPI, user_id: uuid.UUID, space_id: uuid.UUID | None) -> set[str]:
    async with app.state.pool.acquire() as conn:
        user = User.from_row(await conn.fetchrow("SELECT * FROM users WHERE id = $1", user_id))
        return await load_capabilities(conn, user, space_id)


@asynccontextmanager
async def _as(app: FastAPI, email: str) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client, email, PASSWORD)
        yield client


async def _right_audit(app: FastAPI) -> list[tuple[str, str]]:
    rows = await db_fetch(
        app,
        "SELECT action, object_label FROM audit_log WHERE object_type = 'space_right' ORDER BY id",
    )
    return [(r["action"], r["object_label"]) for r in rows]


# --- Attribution et retrait -----------------------------------------------------------


async def test_admin_global_accorde_puis_retire_spaces_delete(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    lecteur = await _profile(app, "Lecteur", ["spaces:read"])
    bob = await _person(app, "bob@x.org", lecteur)
    e1 = await _space(app, "e1")
    granted = await client.post(
        f"/api/spaces/{e1}/rights", json={"email": "Bob@X.org", "right": "spaces:delete"}
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["rights"] == [
        {"user_id": str(bob), "email": "bob@x.org", "display_name": "", "rights": ["spaces:delete"]}
    ]
    assert "spaces:delete" in await _caps(app, bob, e1)
    revoked = await client.delete(f"/api/spaces/{e1}/rights/{bob}/spaces:delete")
    assert revoked.status_code == 204
    assert "spaces:delete" not in await _caps(app, bob, e1)
    assert await _right_audit(app) == [
        ("created", "e1 · bob@x.org · spaces:delete"),
        ("deleted", "e1 · bob@x.org · spaces:delete"),
    ]


async def test_droit_accorde_permet_la_suppression_de_cet_espace_seulement(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    lecteur = await _profile(app, "Lecteur", ["spaces:read"])
    await _person(app, "cleo@x.org", lecteur)
    e1, e2 = await _space(app, "e1"), await _space(app, "e2")
    await client.post(
        f"/api/spaces/{e1}/rights", json={"email": "cleo@x.org", "right": "spaces:delete"}
    )
    async with _as(app, "cleo@x.org") as cleo:
        refused = await cleo.delete(f"/api/spaces/{e2}")
        allowed = await cleo.delete(f"/api/spaces/{e1}")
    assert refused.status_code == 403
    assert allowed.status_code == 204


async def test_admin_d_espace_accorde_sur_son_espace_et_pas_sur_un_autre(app: FastAPI) -> None:
    lecteur = await _profile(app, "Lecteur", ["spaces:read"])
    ana = await _person(app, "ana@x.org", lecteur)
    dan = await _person(app, "dan@x.org", lecteur)
    e1, e2 = await _space(app, "e1"), await _space(app, "e2")
    await _grant(app, e1, ana, "spaces:admin")
    async with _as(app, "ana@x.org") as client:
        on_mine = await client.post(
            f"/api/spaces/{e1}/rights", json={"email": "dan@x.org", "right": "spaces:admin"}
        )
        on_other = await client.post(
            f"/api/spaces/{e2}/rights", json={"email": "dan@x.org", "right": "spaces:delete"}
        )
        listing_other = await client.get(f"/api/spaces/{e2}/rights")
    assert on_mine.status_code == 200, on_mine.text
    assert on_other.status_code == 403
    assert listing_other.status_code == 403
    assert "spaces:admin" in await _caps(app, dan, e1)
    assert "spaces:delete" not in await _caps(app, dan, e2)


async def test_administrer_un_espace_ne_donne_pas_le_droit_de_le_supprimer(app: FastAPI) -> None:
    """Les deux droits sont des cases indépendantes, comme toutes les capacités."""
    lecteur = await _profile(app, "Lecteur", ["spaces:read"])
    eve = await _person(app, "eve@x.org", lecteur)
    e1 = await _space(app, "e1")
    await _grant(app, e1, eve, "spaces:admin")
    async with _as(app, "eve@x.org") as client:
        response = await client.delete(f"/api/spaces/{e1}")
    assert response.status_code == 403


async def test_sans_administration_attribution_refusee_meme_avec_profiles_write(
    app: FastAPI,
) -> None:
    gestion = await _profile(
        app, "Gestion", ["spaces:read", "profiles:write", "users:write", "spaces:create"]
    )
    await _person(app, "gus@x.org", gestion)
    await _person(app, "hal@x.org")
    e1 = await _space(app, "e1")
    async with _as(app, "gus@x.org") as client:
        granted = await client.post(
            f"/api/spaces/{e1}/rights", json={"email": "gus@x.org", "right": "spaces:delete"}
        )
        listing = await client.get(f"/api/spaces/{e1}/rights")
    assert granted.status_code == 403
    assert listing.status_code == 403
    assert await db_fetchval(app, "SELECT count(*) FROM space_user_rights") == 0


async def test_admin_d_espace_qui_ne_voit_pas_l_espace_refuse(app: FastAPI) -> None:
    ivy = await _person(app, "ivy@x.org")
    await _person(app, "jon@x.org")
    e1 = await _space(app, "e1")
    await _grant(app, e1, ivy, "spaces:admin")
    async with _as(app, "ivy@x.org") as client:
        response = await client.post(
            f"/api/spaces/{e1}/rights", json={"email": "jon@x.org", "right": "spaces:delete"}
        )
    assert response.status_code == 403


async def test_adresse_inconnue_404_et_droit_inconnu_refuse(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    await _person(app, "kai@x.org")
    e1 = await _space(app, "e1")
    unknown_user = await client.post(
        f"/api/spaces/{e1}/rights", json={"email": "personne@x.org", "right": "spaces:delete"}
    )
    unknown_right = await client.post(
        f"/api/spaces/{e1}/rights", json={"email": "kai@x.org", "right": "spaces:create"}
    )
    unknown_space = await client.post(
        f"/api/spaces/{uuid.uuid4()}/rights", json={"email": "kai@x.org", "right": "spaces:delete"}
    )
    assert unknown_user.status_code == 404
    assert unknown_user.json()["error"] == "user_not_found"
    assert unknown_right.status_code == 422
    assert unknown_space.status_code == 404
    assert unknown_space.json()["error"] == "space_not_found"
    assert await db_fetchval(app, "SELECT count(*) FROM space_user_rights") == 0
    assert await _right_audit(app) == []


async def test_attribution_deja_tenue_sans_seconde_ligne_d_audit(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    await _person(app, "lou@x.org")
    e1 = await _space(app, "e1")
    body = {"email": "lou@x.org", "right": "spaces:delete"}
    assert (await client.post(f"/api/spaces/{e1}/rights", json=body)).status_code == 200
    assert (await client.post(f"/api/spaces/{e1}/rights", json=body)).status_code == 200
    assert len(await _right_audit(app)) == 1


async def test_retrait_d_un_droit_absent_404_sans_audit(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    mia = await _person(app, "mia@x.org")
    e1 = await _space(app, "e1")
    absent = await client.delete(f"/api/spaces/{e1}/rights/{mia}/spaces:delete")
    unknown = await client.delete(f"/api/spaces/{e1}/rights/{mia}/spaces:create")
    assert absent.status_code == 404
    assert unknown.status_code == 404
    assert await _right_audit(app) == []


async def test_suppression_de_la_personne_ou_de_l_espace_retire_ses_droits(app: FastAPI) -> None:
    ned = await _person(app, "ned@x.org")
    e1, e2 = await _space(app, "e1"), await _space(app, "e2")
    await _grant(app, e1, ned, "spaces:delete")
    await _grant(app, e2, ned, "spaces:delete")
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM git_spaces WHERE id = $1", e1)
        assert await conn.fetchval("SELECT count(*) FROM space_user_rights") == 1
        await conn.execute("DELETE FROM users WHERE id = $1", ned)
        assert await conn.fetchval("SELECT count(*) FROM space_user_rights") == 0


# --- Les profils ne donnent jamais ces droits ----------------------------------------


async def test_spaces_delete_ne_se_coche_pas_dans_un_profil(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    response = await client.post(
        "/api/profiles", json={"name": "Démolisseur", "capabilities": ["spaces:delete"]}
    )
    assert response.status_code == 400
    assert response.json()["error_args"]["fields"] == ["capability_unknown"]


async def test_copie_du_profil_administrateur_sans_droits_d_espace(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    admin_profile = await db_fetchval(app, "SELECT id FROM profiles WHERE is_admin")
    copy = await client.post(f"/api/profiles/{admin_profile}/duplicate")
    assert copy.status_code == 201, copy.text
    caps = set(copy.json()["capabilities"])
    assert "spaces:delete" not in caps
    assert "spaces:admin" not in caps


async def test_profil_en_base_portant_spaces_delete_ne_donne_rien(app: FastAPI) -> None:
    """Un profil écrit en base hors de l'écran ne contourne pas la règle."""
    forge = await _profile(app, "Forgé", ["spaces:read", "spaces:delete", "spaces:admin"])
    olga = await _person(app, "olga@x.org", forge)
    e1 = await _space(app, "e1")
    caps = await _caps(app, olga, e1)
    assert "spaces:delete" not in caps
    assert "spaces:admin" not in caps
    async with _as(app, "olga@x.org") as client:
        assert (await client.delete(f"/api/spaces/{e1}")).status_code == 403


async def test_equipe_rattachee_avec_profil_administrateur_ne_donne_pas_ces_droits(
    app: FastAPI,
) -> None:
    lecteur = await _profile(app, "Lecteur", ["spaces:read"])
    # Le profil administrateur est unique (contrainte `uq_profile_admin`) : celui de la base.
    admin_profile = await db_fetchval(app, "SELECT id FROM profiles WHERE is_admin")
    pia = await _person(app, "pia@x.org", lecteur)
    e1 = await _space(app, "e1")
    async with app.state.pool.acquire() as conn:
        team_id = await conn.fetchval(
            "INSERT INTO teams (name, slug, origin) VALUES ('data', 'data', 'manual') RETURNING id"
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            pia,
            team_id,
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            e1,
            team_id,
            admin_profile,
        )
    caps = await _caps(app, pia, e1)
    assert "spaces:publish" in caps  # le rattachement vaut bien sur l'espace
    assert "spaces:delete" not in caps
    assert "spaces:admin" not in caps
    async with _as(app, "pia@x.org") as client:
        assert (await client.delete(f"/api/spaces/{e1}")).status_code == 403
        assert (
            await client.post(
                f"/api/spaces/{e1}/rights", json={"email": "pia@x.org", "right": "spaces:delete"}
            )
        ).status_code == 403


async def test_admin_global_tient_ces_droits_sur_tout_espace(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    e1 = await _space(app, "e1")
    admin_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'gael@example.org'")
    assert isinstance(admin_id, uuid.UUID)
    assert {"spaces:admin", "spaces:delete"} <= await _caps(app, admin_id, e1)
    # Hors espace, rien de plus que le catalogue : ces droits ne valent que sur un espace.
    assert "spaces:delete" not in await _caps(app, admin_id, None)
    listing = await client.get(f"/api/spaces/{e1}/rights")
    assert listing.status_code == 200
    assert listing.json() == {"rights": []}


# --- Fiche d'une personne (ticket b698df8e) -------------------------------------------


async def test_fiche_d_une_personne_montre_ses_droits_personnels_d_espace(
    client: AsyncClient, app: FastAPI
) -> None:
    """La liste des personnes montre, par espace, les droits tenus en personne (administrer,
    supprimer), à part des droits venus d'une équipe ; les droits reçus par le créateur
    d'un espace (`db_grant_creator_rights`, appelée à la création) y figurent aussi. La
    route reste réservée à `users:read`."""
    await bootstrap_admin(client)
    lecteur = await _profile(app, "Lecteur", ["spaces:read"])
    bob = await _person(app, "bob@x.org", lecteur)
    cleo = await _person(app, "cleo@x.org", lecteur)
    dan = await _person(app, "dan@x.org", lecteur)
    e1, e2, e3 = await _space(app, "e1"), await _space(app, "e2"), await _space(app, "e3")
    await _grant(app, e1, bob, "spaces:delete")
    await _grant(app, e2, cleo, "spaces:delete")
    await _grant(app, e2, cleo, "spaces:admin")
    async with app.state.pool.acquire() as conn:
        await db_grant_creator_rights(conn, e3, dan)

    listed = await client.get("/api/users")
    assert listed.status_code == 200, listed.text
    users = {u["email"]: u for u in listed.json()["users"]}
    assert users["bob@x.org"]["space_personal_rights"] == [
        {"space_id": str(e1), "space_name": "e1", "right": "spaces:delete"}
    ]
    assert users["cleo@x.org"]["space_personal_rights"] == [
        {"space_id": str(e2), "space_name": "e2", "right": "spaces:admin"},
        {"space_id": str(e2), "space_name": "e2", "right": "spaces:delete"},
    ]
    assert users["dan@x.org"]["space_personal_rights"] == [
        {"space_id": str(e3), "space_name": "e3", "right": "spaces:admin"},
        {"space_id": str(e3), "space_name": "e3", "right": "spaces:delete"},
    ]
    assert users["bob@x.org"]["space_rights"] == []
    async with _as(app, "bob@x.org") as bob_client:
        assert (await bob_client.get("/api/users")).status_code == 403
