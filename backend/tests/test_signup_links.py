"""Liens des mails de l'inscription et du mot de passe oublié : seul un administrateur
choisit où ils mènent (l'adresse publique) et par où ils partent (le serveur de mail).

Attaque : un compte qui n'a que `settings:write` mettait sa propre adresse comme adresse
publique, ou son propre serveur Listmonk, puis demandait « mot de passe oublié » pour
l'administrateur. Le lien envoyé, avec son jeton, menait chez lui (un clic suffisait), ou
le mail lui-même partait chez lui (sans aucun clic) : le compte administrateur était pris.
Variante : sans adresse publique réglée, l'adresse des liens était relevée dans l'en-tête
`Origin` ou `Referer` de qui enregistrait ou ouvrait la page Inscriptions."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import ADMIN_EMAIL, bootstrap_admin
from tests.fake_listmonk import URL, FakeListmonk, configure
from tests.test_grant_inclusion import _manager

ATTACKER = "https://attacker.example"
APP = "https://studio.example.org"
_SETTINGS_WRITER = ["settings:read", "settings:write"]


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


def _other(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _settings_writer(app: FastAPI) -> AsyncClient:
    """Un compte non administrateur qui a le droit de modifier les réglages, connecté sur
    son propre client (l'administrateur garde le sien)."""
    attacker = _other(app)
    await _manager(app, attacker, _SETTINGS_WRITER)
    return attacker


async def _reset_offered(admin: AsyncClient, app: FastAPI) -> FakeListmonk:
    """Serveur de mail branché, « mot de passe oublié » proposé, adresse publique réglée
    par l'administrateur."""
    fake = FakeListmonk()
    await configure(admin, fake, app)
    saved = await admin.put("/api/public-url", json={"public_url": APP})
    assert saved.status_code == 200, saved.text
    enabled = await admin.put("/api/signup/settings", json={"reset_enabled": True})
    assert enabled.status_code == 200, enabled.text
    return fake


async def _admin_reset_link(app: FastAPI, fake: FakeListmonk) -> str:
    asked = await _other(app).post("/api/auth/password/forgot", json={"email": ADMIN_EMAIL})
    assert asked.status_code == 200, asked.text
    return str(fake.last_to(ADMIN_EMAIL)["data"]["lien"])


async def test_un_compte_de_reglages_ne_detourne_pas_le_lien_par_l_adresse_publique(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    fake = await _reset_offered(admin_client, app)
    attacker = await _settings_writer(app)

    hijack = await attacker.put("/api/public-url", json={"public_url": ATTACKER})

    assert hijack.status_code == 403, hijack.text
    assert app.state.settings.public_base_url == APP
    link = await _admin_reset_link(app, fake)
    assert link.startswith(f"{APP}/mot-de-passe/nouveau?jeton="), link
    # La lecture reste ouverte au droit de lecture des réglages : rien de secret.
    read = await attacker.get("/api/public-url")
    assert read.status_code == 200 and read.json()["public_url"] == APP


async def test_un_compte_de_reglages_ne_detourne_pas_les_mails_par_le_serveur_de_mail(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    fake = await _reset_offered(admin_client, app)
    # Un identifiant partagé : n'importe qui peut le choisir (ticket 8b109524), vers le seul
    # serveur de mail réglé (sa cible, faille H4).
    shared = await admin_client.put("/api/secrets/listmonk/shared", json={"shared": True})
    assert shared.status_code == 200, shared.text
    targets = await admin_client.put("/api/secrets/listmonk/targets", json={"targets": [URL]})
    assert targets.status_code == 200, targets.text
    probes: list[str] = []

    def recording(request: httpx.Request) -> httpx.Response:
        probes.append(str(request.url))
        return fake.handler(request)

    app.state.http_client_factory = lambda: AsyncClient(transport=httpx.MockTransport(recording))
    attacker = await _settings_writer(app)
    hijack = {
        "enabled": True,
        "url": "https://listmonk.attacker.example",
        "secret_slug": "listmonk",
        "from_email": "no-reply@example.org",
    }

    saved = await attacker.put("/api/mail/server", json=hijack)
    # Le test de connexion part vers l'adresse saisie : une sonde du réseau interne.
    probed = await attacker.post(
        "/api/mail/server/test", json={"url": "http://192.0.2.10:8080", "secret_slug": "listmonk"}
    )

    assert saved.status_code == 403, saved.text
    assert probed.status_code == 403, probed.text
    assert probes == []
    assert (await admin_client.get("/api/mail/server")).json()["url"] == URL
    link = await _admin_reset_link(app, fake)
    assert link.startswith(f"{APP}/mot-de-passe/nouveau?jeton="), link


async def test_l_adresse_des_liens_ne_vient_jamais_d_un_en_tete_de_la_requete(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Sans adresse publique (page Paramètres ou PUBLIC_BASE_URL), rien n'est proposé :
    ni l'en-tête `Origin` d'un enregistrement, ni le `Referer` d'une page ouverte, même par
    l'administrateur, ne fournissent plus l'adresse des liens."""
    fake = FakeListmonk()
    await configure(admin_client, fake, app)
    attacker = await _settings_writer(app)

    saved = await attacker.put(
        "/api/signup/settings", headers={"Origin": ATTACKER}, json={"reset_enabled": True}
    )
    await attacker.get("/api/signup/settings", headers={"Referer": f"{ATTACKER}/inscriptions"})
    await attacker.get("/api/public-url", headers={"Origin": ATTACKER})
    await admin_client.get("/api/signup/settings", headers={"Origin": APP})

    assert saved.status_code == 200, saved.text
    assert saved.json()["offered"]["suspended"] == "url"
    assert (await admin_client.get("/api/auth/signup-options")).json()[
        "mot_de_passe_oublie"
    ] is False
    refused = await _other(app).post("/api/auth/password/forgot", json={"email": ADMIN_EMAIL})
    assert refused.json()["error"] == "signup_disabled"
    assert fake.sent == []
    # L'administrateur règle l'adresse publique : le lien la suit, jamais l'en-tête.
    await admin_client.put("/api/public-url", json={"public_url": APP})
    link = await _admin_reset_link(app, fake)
    assert link.startswith(f"{APP}/mot-de-passe/nouveau?jeton="), link


async def test_un_compte_de_reglages_garde_le_reste_du_serveur_de_mail(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Lecture du réglage, synchronisation des modèles et mail de test restent à
    `settings:write` : ils se servent du serveur enregistré par l'administrateur."""
    fake = await _reset_offered(admin_client, app)
    attacker = await _settings_writer(app)
    assert (await attacker.get("/api/mail/server")).status_code == 200
    assert (await attacker.post("/api/mail/templates/sync")).status_code == 200
    sent = await attacker.post("/api/mail/test", json={"to": "test@example.org"})
    assert sent.status_code == 200, sent.text
    assert fake.last_to("test@example.org")["template"] == "ossie-test-fr"
    # L'administrateur, lui, teste comme avant.
    tested = await admin_client.post(
        "/api/mail/server/test", json={"url": URL, "secret_slug": "listmonk"}
    )
    assert tested.json() == {"ok": True}
