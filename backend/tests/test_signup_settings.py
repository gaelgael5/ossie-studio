"""Paramétrage des inscriptions (epic « Inscription », ticket 1061cd69)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.signup.settings import SignupSettings, domain_allowed, normalized_domains
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchval, login
from tests.fake_listmonk import URL, FakeListmonk, configure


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
    rules = SignupSettings(allowed_domains=["exemple.fr"])
    assert domain_allowed(rules, "Jean@EXEMPLE.fr")
    assert not domain_allowed(rules, "jean@sous.exemple.fr")
    assert domain_allowed(SignupSettings(), "qui@importe.org")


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


async def test_domaine_invalide_cite_la_valeur(admin_client: AsyncClient) -> None:
    refused = await admin_client.put(
        "/api/signup/settings", json={"allowed_domains": ["exemple.fr", "a b.fr"]}
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "signup_domain_invalid"
    assert refused.json()["error_args"]["domain"] == "a b.fr"


async def test_reglage_complet_puis_serveur_coupe_puis_profil_supprime(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await configure(admin_client, FakeListmonk(), app)
    profile = await _profile(app)
    saved = await admin_client.put(
        "/api/signup/settings",
        headers={"Origin": "https://studio.exemple.fr"},
        json={
            "signup_enabled": True,
            "allowed_domains": ["Exemple.FR", "filiale.exemple.fr", "exemple.fr"],
            "profile_id": profile,
            "reset_enabled": True,
            "link_minutes": 30,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["allowed_domains"] == ["exemple.fr", "filiale.exemple.fr"]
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
    # Corriger un domaine reste possible, serveur coupé.
    fields = ("signup_enabled", "allowed_domains", "profile_id", "reset_enabled", "link_minutes")
    edited = {k: body[k] for k in fields} | {"allowed_domains": ["exemple.fr"]}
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
    # L'adresse publique, réglée sur la page Paramètres (03/12/2026), suit le même droit.
    assert (await client.put("/api/public-url", json={"public_url": ""})).status_code == 403


async def test_sans_adresse_de_l_application_rien_n_est_propose_puis_la_page_la_releve(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Liens des mails : sans `public_base_url` ni adresse relevée chez l'administrateur,
    ils seraient incomplets ; rien n'est proposé. Ouvrir la page la relève (Referer)."""
    await configure(admin_client, FakeListmonk(), app)
    profile = await _profile(app)
    body = {"signup_enabled": True, "profile_id": profile, "reset_enabled": True}
    saved = await admin_client.put("/api/signup/settings", json=body)
    assert saved.json()["offered"]["suspended"] == "url"
    assert (await admin_client.get("/api/auth/signup-options")).json()["inscription"] is False
    page = await admin_client.get(
        "/api/signup/settings", headers={"Referer": "https://studio.exemple.fr/inscriptions"}
    )
    assert page.json()["offered"] == {"signup": True, "reset": True, "suspended": None}
    stored = await db_fetchval(app, "SELECT app_url FROM signup_settings")
    assert stored == "https://studio.exemple.fr"
