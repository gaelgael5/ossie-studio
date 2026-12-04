"""Page « Serveur de mail (Listmonk) » (epic « Inscription », ticket 97b00ec2)."""

from __future__ import annotations

import re

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mail.preview import SAMPLE_DATA, PreviewError, preview, render
from ossie_studio.mail.service import (
    LANGUAGES,
    MESSAGES,
    all_templates,
    find_template,
    load_template,
)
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


# --- Modèles de messages : aperçu (Gael : « voir les templates que je synchronise ») -----

CONFIRMATION = "/api/mail/templates/confirmation-inscription/fr"


async def test_la_liste_range_les_cultures_sous_chaque_message(admin_client: AsyncClient) -> None:
    listed = await admin_client.get("/api/mail/templates")
    assert listed.status_code == 200, listed.text
    messages = listed.json()["messages"]
    assert [m["message"] for m in messages] == list(MESSAGES)
    for message in messages:
        assert [t["language"] for t in message["templates"]] == list(LANGUAGES)
        # Rien n'a encore été poussé dans Listmonk.
        assert all(t["state"] == "missing" and t["synced_at"] is None for t in message["templates"])


async def test_l_etat_suit_l_empreinte_poussee_dans_listmonk(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await configure(admin_client, FakeListmonk(), app)
    expected = len(MESSAGES) * len(LANGUAGES)
    states = [
        t
        for m in (await admin_client.get("/api/mail/templates")).json()["messages"]
        for t in m["templates"]
    ]
    assert len(states) == expected
    assert all(t["state"] == "synced" and t["synced_at"] for t in states)
    # Le modèle a changé depuis (mise à jour d'Ossie) : l'empreinte poussée n'est plus la
    # bonne. Il est à synchroniser de nouveau, et le compteur de l'écran ne le compte plus.
    pool = app.state.pool
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE mail_templates SET fingerprint = 'ancienne' "
            "WHERE message = 'confirmation-inscription' AND language = 'fr'"
        )
    detail = (await admin_client.get(CONFIRMATION)).json()
    assert detail["state"] == "outdated" and detail["synced_at"]
    other = (await admin_client.get("/api/mail/templates/confirmation-inscription/en")).json()
    assert other["state"] == "synced"
    counted = (await admin_client.get("/api/mail/server")).json()["templates"]
    assert (len(counted["synced"]), counted["expected"]) == (expected - 1, expected)
    # Une nouvelle synchronisation le remet à jour.
    await admin_client.post("/api/mail/templates/sync")
    assert (await admin_client.get(CONFIRMATION)).json()["state"] == "synced"


async def test_un_modele_montre_sa_source_et_son_nom_dans_listmonk(
    admin_client: AsyncClient,
) -> None:
    detail = (await admin_client.get(CONFIRMATION)).json()
    assert detail["name"] == "ossie-confirmation-inscription-fr"
    assert detail["subject"] == "Confirmez votre adresse pour créer votre compte Ossie Studio"
    # La source telle qu'elle est poussée dans Listmonk : les variables y sont encore.
    assert detail["body"] == load_template("confirmation-inscription", "fr").body
    assert "{{ .Tx.Data.nom }}" in detail["body"] and "{{ .Tx.Data.lien }}" in detail["body"]
    assert detail["state"] == "missing" and detail["synced_at"] is None


async def test_l_apercu_est_rempli_avec_les_valeurs_d_exemple(admin_client: AsyncClient) -> None:
    shown = (await admin_client.get(CONFIRMATION)).json()["preview"]
    assert shown["subject"] == "Confirmez votre adresse pour créer votre compte Ossie Studio"
    assert "<p>Bonjour Camille Exemple,</p>" in shown["html"]
    assert 'href="https://ossie.example/lien-d-exemple"' in shown["html"]
    assert "reste valable 60 minutes" in shown["html"]
    assert "{{" not in shown["html"]
    # « Compte existant » a deux formes : l'exemple est un compte avec mot de passe.
    existing = (await admin_client.get("/api/mail/templates/compte-existant/fr")).json()
    assert "Connectez-vous avec votre mot de passe" in existing["preview"]["html"]
    assert "fournisseur d'identité" not in existing["preview"]["html"]
    assert 'href="https://ossie.example/login"' in existing["preview"]["html"]


def test_l_apercu_sait_rendre_chaque_modele_et_chaque_valeur_d_exemple_sert() -> None:
    used: set[str] = set()
    for template in all_templates():
        shown = preview(template)
        assert "{{" not in shown.subject and "{{" not in shown.html, template.name
        used |= set(re.findall(r"\.Tx\.Data\.(\w+)", template.subject + template.body))
    assert used == set(SAMPLE_DATA)


def test_l_apercu_choisit_la_partie_du_modele_selon_la_valeur() -> None:
    template = load_template("compte-existant", "fr")
    by_provider = preview(template, {**SAMPLE_DATA, "oidc": True}).html
    assert "fournisseur d'identité" in by_provider
    assert "Connectez-vous avec votre mot de passe" not in by_provider
    source = "{{ if .Tx.Data.a }}A{{ if .Tx.Data.b }}B{{ else }}C{{ end }}{{ else }}D{{ end }}."
    assert render(source, {"a": True, "b": False}, escape=True) == "AC."
    assert render(source, {"a": False, "b": True}, escape=True) == "D."
    assert render("{{ if .Tx.Data.a }}A{{ end }}.", {"a": ""}, escape=True) == "."


def test_une_valeur_n_est_jamais_lue_comme_du_balisage() -> None:
    """Rien d'exécutable ne vient d'une valeur : elle est échappée, dans le texte comme
    dans un attribut."""
    hostile = '"><script>alert(1)</script>'
    escaped = "&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"
    source = '<a href="{{ .Tx.Data.lien }}">{{ .Tx.Data.nom }}</a>'
    assert render(source, {"lien": hostile, "nom": hostile}, escape=True) == (
        f'<a href="{escaped}">{escaped}</a>'
    )
    # Le sujet est du texte, pas du HTML : la valeur y reste telle quelle.
    assert render("Bonjour {{ .Tx.Data.nom }}", {"nom": "Léa & Tom"}, escape=False) == (
        "Bonjour Léa & Tom"
    )
    # Et les modèles eux-mêmes ne portent aucun script.
    assert all("<script" not in preview(t).html.lower() for t in all_templates())


@pytest.mark.parametrize(
    "source",
    [
        "{{ range .Tx.Data.lignes }}x{{ end }}",  # boucle
        "{{ .Subscriber.Email }}",  # autre chose qu'une variable d'Ossie
        "{{ .Tx.Data.nom | upper }}",  # fonction
        "{{ .Tx.Data.inconnue }}",  # variable sans valeur d'exemple
        "{{ if .Tx.Data.oidc }}jamais fermé",
        "{{ else }}",
        "{{ end }}",
    ],
)
def test_l_apercu_refuse_ce_qu_il_ne_sait_pas_rendre(source: str) -> None:
    with pytest.raises(PreviewError):
        render(source, SAMPLE_DATA, escape=True)


async def test_les_modeles_se_lisent_avec_le_droit_de_lecture_des_reglages(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, "lecteur@ossie.test", "motdepasse-solide-1")
    await login(client, "lecteur@ossie.test", "motdepasse-solide-1")
    # Sans le droit de lire les réglages : ni la liste ni un modèle.
    assert (await client.get("/api/mail/templates")).status_code == 403
    assert (await client.get(CONFIRMATION)).status_code == 403
    pool = app.state.pool
    async with pool.acquire() as conn:
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('lecteur', '{settings:read}') "
            "RETURNING id"
        )
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'lecteur@ossie.test'", reader
        )
    # Le droit de lecture suffit, comme pour le réglage ; il ne permet pas de synchroniser.
    assert (await client.get("/api/mail/server")).status_code == 200
    assert (await client.get("/api/mail/templates")).status_code == 200
    assert (await client.get(CONFIRMATION)).status_code == 200
    assert (await client.post("/api/mail/templates/sync")).status_code == 403


async def test_un_modele_inconnu_est_introuvable(admin_client: AsyncClient) -> None:
    for path in ("inconnu/fr", "test/de", "service/py"):
        missing = await admin_client.get(f"/api/mail/templates/{path}")
        assert missing.status_code == 404, path
        assert missing.json()["error"] == "not_found", path
    # Un nom n'est jamais un chemin : seuls les messages et les langues connus sont lus.
    assert find_template("../service", "py") is None
    assert (await admin_client.get("/api/mail/templates/..%2Fservice/py")).status_code == 404
