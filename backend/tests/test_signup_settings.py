"""Paramétrage des inscriptions (epic « Inscription », ticket 1061cd69)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.signup import public_url
from ossie_studio.signup.settings import normalized_domains
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchval, login
from tests.fake_listmonk import URL, FakeListmonk, configure
from tests.test_grant_inclusion import _SIGNUP_MANAGER, _manager, _refused
from tests.test_grant_inclusion import _profile as _given_profile


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def _profile(app: FastAPI, name: str = "Lecteur", admin: bool = False) -> str:
    value = await db_fetchval(
        app, "INSERT INTO profiles (name, is_admin) VALUES ($1, $2) RETURNING id::text", name, admin
    )
    return str(value)


def test_domaines_normalises_et_comparaison() -> None:
    kept, refused = normalized_domains(
        ["Exemple.FR", " filiale.exemple.fr", "exemple.fr", "@autre.org"]
    )
    assert kept == ["exemple.fr", "filiale.exemple.fr", "autre.org"]
    assert refused == []
    assert normalized_domains(["pas un domaine", "a@b.fr", "sans-point"])[1] == [
        "pas un domaine",
        "a@b.fr",
        "sans-point",
    ]


async def test_rien_ne_change_par_defaut_et_la_route_publique_ne_dit_que_deux_booleens(
    admin_client: AsyncClient,
) -> None:
    body = (await admin_client.get("/api/signup/settings")).json()
    assert (body["signup_enabled"], body["reset_enabled"], body["link_minutes"]) == (
        False,
        False,
        60,
    )
    public = (await admin_client.get("/api/auth/signup-options")).json()
    assert public == {"inscription": False, "mot_de_passe_oublie": False}


async def test_accepter_exige_profil_et_serveur_de_mail(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    refused = await admin_client.put("/api/signup/settings", json={"signup_enabled": True})
    assert set(refused.json()["error_args"]["fields"]) == {
        "signup_profile_required",
        "signup_mail_required",
    }
    reset = await admin_client.put("/api/signup/settings", json={"reset_enabled": True})
    assert reset.json()["error_args"]["fields"] == ["signup_mail_required"]
    assert await db_fetchval(app, "SELECT count(*) FROM signup_settings") == 0


async def test_profil_administrateur_refuse(admin_client: AsyncClient, app: FastAPI) -> None:
    admin_profile = await db_fetchval(app, "SELECT id::text FROM profiles WHERE is_admin")
    refused = await admin_client.put("/api/signup/settings", json={"profile_id": admin_profile})
    assert "signup_profile_admin" in refused.json()["error_args"]["fields"]
    body = (await admin_client.get("/api/signup/settings")).json()
    assert admin_profile not in [p["id"] for p in body["profiles"]]


async def test_domaines_permis_n_existent_plus_sur_cette_route(admin_client: AsyncClient) -> None:
    # Ticket 572f1c2e : absorbés par les configurations d'inscription.
    refused = await admin_client.put("/api/signup/settings", json={"allowed_domains": []})
    assert refused.status_code == 422
    assert "allowed_domains" not in (await admin_client.get("/api/signup/settings")).json()


async def test_reglage_complet_puis_serveur_coupe_puis_profil_supprime(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await configure(admin_client, FakeListmonk(), app)
    await admin_client.put("/api/public-url", json={"public_url": "https://studio.exemple.fr"})
    profile = await _profile(app)
    saved = await admin_client.put(
        "/api/signup/settings",
        json={
            "signup_enabled": True,
            "profile_id": profile,
            "reset_enabled": True,
            "link_minutes": 30,
        },
    )
    assert saved.status_code == 200, saved.text
    public = (await admin_client.get("/api/auth/signup-options")).json()
    assert public == {"inscription": True, "mot_de_passe_oublie": True}
    assert "exemple.fr" not in str(public)
    # Serveur de mail coupé : plus rien n'est proposé, le réglage reste.
    await admin_client.put(
        "/api/mail/server", json={"enabled": False, "url": URL, "secret_slug": "listmonk"}
    )
    assert (await admin_client.get("/api/auth/signup-options")).json() == {
        "inscription": False,
        "mot_de_passe_oublie": False,
    }
    body = (await admin_client.get("/api/signup/settings")).json()
    assert body["signup_enabled"] is True and body["offered"]["suspended"] == "mail"
    # Corriger une durée reste possible, serveur coupé.
    fields = ("signup_enabled", "profile_id", "reset_enabled", "link_minutes")
    edited = {k: body[k] for k in fields} | {"link_minutes": 45}
    fixed = await admin_client.put("/api/signup/settings", json=edited)
    assert fixed.status_code == 200, fixed.text
    # Profil supprimé : l'inscription se suspend.
    await admin_client.put(
        "/api/mail/server",
        json={
            "enabled": True,
            "url": URL,
            "secret_slug": "listmonk",
            "from_email": "no-reply@ossie.test",
        },
    )
    await db_fetchval(app, "DELETE FROM profiles WHERE id = $1::uuid", profile)
    body = (await admin_client.get("/api/signup/settings")).json()
    assert body["profile_id"] is None and body["offered"]["suspended"] == "profile"
    assert (await admin_client.get("/api/auth/signup-options")).json()["inscription"] is False


async def test_duree_hors_bornes_refusee(admin_client: AsyncClient) -> None:
    refused = await admin_client.put("/api/signup/settings", json={"link_minutes": 5})
    assert "signup_minutes_invalid" in refused.json()["error_args"]["fields"]


async def test_sans_droit_de_modifier(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, "lecteur@ossie.test", "motdepasse-solide-1")
    await login(client, "lecteur@ossie.test", "motdepasse-solide-1")
    assert (await client.put("/api/signup/settings", json={})).status_code == 403
    # L'adresse publique, réglée sur la page Paramètres (03/12/2026), est réservée à
    # l'administrateur (`test_signup_links.py`).
    assert (await client.put("/api/public-url", json={"public_url": ""})).status_code == 403


async def test_sans_adresse_publique_rien_n_est_propose_puis_la_configuration_la_donne(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Liens des mails : sans adresse publique (page Paramètres ou PUBLIC_BASE_URL), ils
    n'auraient pas d'adresse sûre ; rien n'est proposé. Ouvrir la page ne relève plus
    l'adresse dans le `Referer` : un en-tête de requête ne la donne jamais."""
    await configure(admin_client, FakeListmonk(), app)
    profile = await _profile(app)
    body = {"signup_enabled": True, "profile_id": profile, "reset_enabled": True}
    saved = await admin_client.put("/api/signup/settings", json=body)
    assert saved.json()["offered"]["suspended"] == "url"
    assert (await admin_client.get("/api/auth/signup-options")).json()["inscription"] is False
    page = await admin_client.get(
        "/api/signup/settings", headers={"Referer": "https://studio.exemple.fr/inscriptions"}
    )
    assert page.json()["offered"]["suspended"] == "url"
    assert page.json()["public_url_source"] == "none"
    # PUBLIC_BASE_URL, posée au démarrage comme le fait `signup.public_url.load`.
    setattr(app.state, public_url.ENV_KEY, "https://studio.exemple.fr")
    public_url.apply(app, "")
    page = await admin_client.get("/api/signup/settings")
    assert page.json()["offered"] == {"signup": True, "reset": True, "suspended": None}
    assert page.json()["public_url_source"] == "config"
    assert page.json()["public_url_effective"] == "https://studio.exemple.fr"


# --- Le « Profil attribué » ne dépasse pas les droits de qui le fixe -------------------------


async def test_reglages_ne_font_pas_naitre_des_comptes_plus_puissants_qu_eux(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Attaque : un compte qui n'a que le droit de modifier les réglages choisit comme
    « Profil attribué » un profil plus large que le sien (gestion des comptes, lecture des
    secrets…), active l'inscription, puis s'inscrit sous une autre adresse : le compte créé
    reçoit ce profil. Même règle que les configurations d'inscription (ticket fe7a46f9) :
    un non-administrateur ne donne jamais plus que ce qu'il a, et rien n'est enregistré."""
    wider = await _given_profile(app, ["users:write", "secrets:read"])
    # Le réglage par genre étend : « créer » des assets à un profil de lecture.
    extends = await _given_profile(app, ["users:read"], '{"asset": ["create"]}')
    included = await _given_profile(app, ["users:read"])
    await _manager(app, admin_client, _SIGNUP_MANAGER)
    for profile in (wider, extends):
        refused = await admin_client.put("/api/signup/settings", json={"profile_id": str(profile)})
        _refused(refused, "grant_exceeds_own_rights")
    assert await db_fetchval(app, "SELECT count(*) FROM signup_settings") == 0
    accepted = await admin_client.put("/api/signup/settings", json={"profile_id": str(included)})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["profile_id"] == str(included)


async def test_profil_attribue_par_l_administrateur_garde_tel_quel_n_empeche_pas_d_enregistrer(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Seul un profil nouveau ou changé compte, comme pour les configurations : celui
    qu'un administrateur a fixé reste enregistrable tel quel (corriger une durée), mais le
    quitter puis y revenir, c'est le fixer soi-même."""
    wider = await _given_profile(app, ["users:write"])
    included = await _given_profile(app, ["users:read"])
    body = {"profile_id": str(wider), "link_minutes": 30}
    by_admin = await admin_client.put("/api/signup/settings", json=body)
    assert by_admin.status_code == 200, by_admin.text
    await _manager(app, admin_client, _SIGNUP_MANAGER)
    kept = await admin_client.put("/api/signup/settings", json={**body, "link_minutes": 45})
    assert kept.status_code == 200, kept.text
    other = await _given_profile(app, ["secrets:read"])
    _refused(
        await admin_client.put("/api/signup/settings", json={"profile_id": str(other)}),
        "grant_exceeds_own_rights",
    )
    left = await admin_client.put("/api/signup/settings", json={"profile_id": str(included)})
    assert left.status_code == 200, left.text
    _refused(await admin_client.put("/api/signup/settings", json=body), "grant_exceeds_own_rights")
    assert await db_fetchval(app, "SELECT profile_id::text FROM signup_settings") == str(included)


async def test_rouvrir_les_inscriptions_avec_un_profil_plus_large_que_le_sien_est_refuse(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket H2, décision de Gael du 20/12/2026 : un administrateur a fixé un profil large
    puis fermé les inscriptions. Un compte qui n'a que `settings:write` ne peut pas les
    rouvrir avec ce profil, qu'il ne pourrait pas donner : ce serait faire naître des
    comptes plus puissants que lui. Il peut toujours enregistrer le reste de la page,
    inscriptions fermées, ou les rouvrir avec un profil qu'il peut donner."""
    await configure(admin_client, FakeListmonk(), app)
    await admin_client.put("/api/public-url", json={"public_url": "https://studio.example.org"})
    wider = await _given_profile(app, ["users:write"])
    included = await _given_profile(app, ["users:read"])
    closed = {"profile_id": str(wider), "signup_enabled": False, "link_minutes": 30}
    by_admin = await admin_client.put("/api/signup/settings", json=closed)
    assert by_admin.status_code == 200, by_admin.text
    await _manager(app, admin_client, _SIGNUP_MANAGER)
    kept = await admin_client.put("/api/signup/settings", json={**closed, "link_minutes": 45})
    assert kept.status_code == 200, kept.text
    _refused(
        await admin_client.put("/api/signup/settings", json={**closed, "signup_enabled": True}),
        "grant_exceeds_own_rights",
    )
    assert await db_fetchval(app, "SELECT signup_enabled FROM signup_settings") is False
    reopened = {"profile_id": str(included), "signup_enabled": True}
    accepted = await admin_client.put("/api/signup/settings", json=reopened)
    assert accepted.status_code == 200, accepted.text
