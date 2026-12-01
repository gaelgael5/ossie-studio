"""Page « Serveur de mail (Listmonk) » (epic « Inscription », ticket 97b00ec2)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mail.service import LANGUAGES, MESSAGES, all_templates
from tests.conftest import bootstrap_admin, create_plain_user, db_fetchval, login
from tests.fake_listmonk import TOKEN, URL, FakeListmonk, configure


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


async def _secret(client: AsyncClient) -> None:
    user, token = TOKEN.split(":", 1)
    response = await client.post(
        "/api/secrets",
        json={
            "slug": "listmonk",
            "label": "Listmonk",
            "category": "listmonk",
            "username": user,
            "value": token,
        },
    )
    assert response.status_code == 201


def test_l_expediteur_garde_un_nom_avec_parentheses() -> None:
    from ossie_studio.mail.service import MailServer

    server = MailServer(from_email="no-reply@ossie.test", from_name="Ossie Studio (test)")
    assert server.sender() == '"Ossie Studio (test)" <no-reply@ossie.test>'
    assert MailServer(from_email="a@b.fr", from_name="Ossie").sender() == "Ossie <a@b.fr>"


def test_chaque_message_a_un_modele_par_langue_avec_un_sujet() -> None:
    templates = all_templates()
    assert len(templates) == len(MESSAGES) * len(LANGUAGES)
    assert all(t.subject and "<html>" in t.body for t in templates)
    assert {t.name for t in templates} >= {
        "ossie-confirmation-inscription-fr",
        "ossie-compte-existant-en",
    }


async def test_activer_exige_adresse_identifiant_et_expediteur(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    refused = await admin_client.put("/api/mail/server", json={"enabled": True})
    assert refused.status_code == 400
    assert set(refused.json()["error_args"]["fields"]) == {
        "mail_url_required",
        "mail_secret_required",
        "mail_from_required",
    }
    assert await db_fetchval(app, "SELECT count(*) FROM mail_server") == 0
    # Un secret d'une autre catégorie n'est pas un identifiant Listmonk.
    await admin_client.post(
        "/api/secrets", json={"slug": "gh", "label": "GH", "category": "github", "value": "x"}
    )
    wrong = await admin_client.put("/api/mail/server", json={"secret_slug": "gh"})
    assert "mail_secret_invalid" in wrong.json()["error_args"]["fields"]


async def test_enregistrer_normalise_et_ne_rend_jamais_le_secret(admin_client: AsyncClient) -> None:
    await _secret(admin_client)
    saved = await admin_client.put(
        "/api/mail/server",
        json={
            "enabled": True,
            "url": f"{URL}/",
            "secret_slug": "listmonk",
            "from_email": "no-reply@ossie.test",
            "from_name": "Ossie Studio",
        },
    )
    assert saved.status_code == 200, saved.text
    body = (await admin_client.get("/api/mail/server")).json()
    assert body["url"] == URL and body["enabled"] is True
    assert body["secrets"] == [{"slug": "listmonk", "label": "Listmonk"}]
    assert TOKEN.split(":", 1)[1] not in str(body)
    # Le secret est utilisé : sa suppression est refusée.
    assert (await admin_client.delete("/api/secrets/listmonk")).status_code == 409


async def test_tester_la_connexion_trois_issues(admin_client: AsyncClient, app: FastAPI) -> None:
    fake = FakeListmonk()
    fake.wire(app)
    await _secret(admin_client)
    form = {"url": URL, "secret_slug": "listmonk"}
    assert (await admin_client.post("/api/mail/server/test", json=form)).json() == {"ok": True}
    # Identifiant faux : refusé par Listmonk, avec son motif.
    await admin_client.put(
        "/api/secrets/listmonk/value", json={"username": "ossie-api", "value": "faux"}
    )
    refused = await admin_client.post("/api/mail/server/test", json=form)
    assert refused.status_code == 502
    assert refused.json()["error"] == "mail_listmonk_refused"
    assert refused.json()["error_args"]["reason"] == "invalid API credentials"
    assert "faux" not in refused.text
    fake.down = True
    down = await admin_client.post("/api/mail/server/test", json=form)
    assert down.json()["error"] == "mail_listmonk_unreachable"


async def test_synchroniser_deux_fois_ne_double_rien(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    fake = FakeListmonk()
    await configure(admin_client, fake, app)
    expected = len(MESSAGES) * len(LANGUAGES)
    assert len(fake.templates) == expected
    again = (await admin_client.post("/api/mail/templates/sync")).json()
    assert (again["created"], again["updated"]) == (0, expected)
    assert len(fake.templates) == expected
    assert all(t["type"] == "tx" for t in fake.templates.values())


async def test_mail_de_test_en_mode_externe_avec_l_expediteur(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    fake = FakeListmonk()
    await configure(admin_client, fake, app)
    sent = await admin_client.post("/api/mail/test", json={"to": "gael@exemple.fr"})
    assert sent.status_code == 200, sent.text
    mail = fake.last_to("gael@exemple.fr")
    assert mail["subscriber_mode"] == "external"
    assert mail["template"] == "ossie-test-fr"
    assert mail["from_email"] == "Ossie Studio <no-reply@ossie.test>"
    bad = await admin_client.post("/api/mail/test", json={"to": "pas-une-adresse"})
    assert "mail_to_invalid" in bad.json()["error_args"]["fields"]


async def test_desactive_rien_n_est_envoye(admin_client: AsyncClient, app: FastAPI) -> None:
    fake = FakeListmonk()
    await configure(admin_client, fake, app)
    await admin_client.put(
        "/api/mail/server", json={"enabled": False, "url": URL, "secret_slug": "listmonk"}
    )
    refused = await admin_client.post("/api/mail/test", json={"to": "gael@exemple.fr"})
    assert refused.json()["error"] == "mail_disabled"
    assert fake.sent == []


async def test_sans_droit_de_modifier_lecture_seule(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, "lecteur@ossie.test", "motdepasse-solide-1")
    await login(client, "lecteur@ossie.test", "motdepasse-solide-1")
    assert (await client.put("/api/mail/server", json={"enabled": False})).status_code == 403


async def test_redirection_http_vers_https_donne_la_bonne_adresse(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Listmonk servi en https, adresse saisie en http : 301 ; on dit l'adresse à prendre."""
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        target = str(request.url).replace("http://", "https://", 1)
        return httpx.Response(301, headers={"Location": target})

    transport = httpx.MockTransport(handler)
    app.state.http_client_factory = lambda: AsyncClient(transport=transport)
    await _secret(admin_client)
    refused = await admin_client.post(
        "/api/mail/server/test", json={"url": "http://notif.exemple.fr", "secret_slug": "listmonk"}
    )
    assert refused.json()["error"] == "mail_listmonk_redirect"
    assert refused.json()["error_args"]["location"] == "https://notif.exemple.fr"
