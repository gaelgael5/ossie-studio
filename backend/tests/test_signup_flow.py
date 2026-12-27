"""Inscription avec confirmation de l'adresse (ticket e932a493) et mot de passe oublié
(ticket cdd479c6), epic « Inscription »."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.signup import service as signup_service
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, db_fetchval, login
from tests.fake_listmonk import FakeListmonk, configure

PASSWORD = "un-mot-de-passe-solide"
_HOUR = timedelta(hours=1)
_FIVE_MINUTES = timedelta(minutes=5)
APP = "https://studio.exemple.fr"


@pytest.fixture
async def ready(client: AsyncClient, app: FastAPI) -> FakeListmonk:
    """Serveur de mail branché, inscriptions acceptées pour exemple.fr, mot de passe
    oublié proposé ; l'administrateur a réglé l'adresse publique https://studio.exemple.fr
    (les liens des mails ne viennent jamais d'un en-tête de la requête)."""
    await bootstrap_admin(client)
    fake = FakeListmonk()
    await configure(client, fake, app)
    public = await client.put("/api/public-url", json={"public_url": APP})
    assert public.status_code == 200, public.text
    profile = await db_fetchval(
        app, "INSERT INTO profiles (name) VALUES ('Lecteur inscrit') RETURNING id::text"
    )
    saved = await client.put(
        "/api/signup/settings",
        json={
            "signup_enabled": True,
            "profile_id": profile,
            "reset_enabled": True,
            "link_minutes": 30,
        },
    )
    assert saved.status_code == 200, saved.text
    # « exemple.fr seulement » : depuis le ticket 572f1c2e, une configuration d'inscription
    # (à profil) remplace la liste « Domaines permis ».
    configured = await client.put(
        "/api/signup/configs",
        json={"configs": [{"domains": ["exemple.fr"], "profile_id": profile}]},
    )
    assert configured.status_code == 200, configured.text
    await client.post("/api/logout")
    return fake


def _token(mail: dict[str, object]) -> str:
    link = str(mail["data"]["lien"])  # type: ignore[index]
    assert link.startswith(APP), link
    return parse_qs(urlsplit(link).query)["jeton"][0]


async def login_admin(client: AsyncClient) -> None:
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)


async def _visitor(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# --- Inscription ---------------------------------------------------------------------------


async def test_inscription_confirmee_cree_le_compte_avec_le_profil_et_ouvre_la_session(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    response = await client.post(
        "/api/auth/signup",
        json={"email": "Marie@exemple.fr", "display_name": "Marie", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    assert (
        await db_fetchval(app, "SELECT count(*) FROM users WHERE lower(email) = 'marie@exemple.fr'")
        == 0
    )
    mail = ready.last_to("Marie@exemple.fr")
    assert mail["template"] == "ossie-confirmation-inscription-fr"
    assert mail["data"]["minutes"] == 30
    token = _token(mail)
    # Le jeton n'est jamais rangé en clair.
    assert (
        await db_fetchval(app, "SELECT count(*) FROM account_tokens WHERE token_hash = $1", token)
        == 0
    )
    confirmed = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    session = (await client.get("/api/session")).json()
    # Rangée en minuscules à la création (décision de Gael, ticket 75931cee).
    assert session["user"]["email"] == "marie@exemple.fr"
    profile = await db_fetchval(
        app,
        "SELECT p.name FROM users u JOIN profiles p ON p.id = u.profile_id WHERE u.email = $1",
        "marie@exemple.fr",
    )
    assert profile == "Lecteur inscrit"
    # Le lien ne sert qu'une fois.
    again = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert again.json()["error"] == "signup_token_invalid"
    # Le mot de passe choisi à l'inscription ouvre une session.
    await client.post("/api/logout")
    login = await client.post(
        "/api/login", json={"email": "Marie@exemple.fr", "password": PASSWORD}
    )
    assert login.status_code == 200


async def test_nom_trop_long_refus_nomme_sans_message_ni_saisie(client: AsyncClient) -> None:
    """Ticket c8d91e9d : le nom dépasse 120 caractères (pas de limite à l'écran) ; le
    refus nomme le champ au format de l'application, sans renvoyer la saisie."""
    response = await client.post(
        "/api/auth/signup",
        json={"email": "long@exemple.fr", "display_name": "x" * 121, "password": PASSWORD},
    )
    assert response.status_code == 422
    assert response.json() == {
        "error": "invalid_request",
        "error_args": {"problems": [{"field": "display_name", "type": "string_too_long"}]},
    }
    assert PASSWORD not in response.text


async def test_domaine_non_permis_refuse_sans_liste(
    client: AsyncClient, ready: FakeListmonk
) -> None:
    refused = await client.post(
        "/api/auth/signup",
        json={"email": "x@ailleurs.org", "display_name": "X", "password": PASSWORD},
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "signup_domain_refused"
    assert "exemple.fr" not in refused.text
    assert not [m for m in ready.sent if "x@ailleurs.org" in m["subscriber_emails"]]


async def test_adresse_deja_prise_meme_reponse_mail_compte_existant(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) "
        "VALUES ('oidc@exemple.fr', NULL, 'user') RETURNING id",
    )
    local = await client.post(
        "/api/auth/signup",
        json={"email": "oidc@exemple.fr", "display_name": "O", "password": PASSWORD},
    )
    assert local.status_code == 200 and local.json() == {"ok": True}
    mail = ready.last_to("oidc@exemple.fr")
    assert mail["template"] == "ossie-compte-existant-fr"
    assert mail["data"]["oidc"] is True
    assert mail["data"]["lien_connexion"] == f"{APP}/login"
    assert (
        await db_fetchval(app, "SELECT count(*) FROM users WHERE lower(email) = 'oidc@exemple.fr'")
        == 1
    )
    assert await db_fetchval(app, "SELECT count(*) FROM account_tokens") == 0


async def test_lien_expire_refuse(client: AsyncClient, app: FastAPI, ready: FakeListmonk) -> None:
    await client.post(
        "/api/auth/signup",
        json={"email": "tard@exemple.fr", "display_name": "T", "password": PASSWORD},
    )
    token = _token(ready.last_to("tard@exemple.fr"))
    await db_fetchval(
        app, "UPDATE account_tokens SET expires_at = now() - interval '1 minute' RETURNING 1"
    )
    expired = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert expired.json()["error"] == "signup_token_invalid"


async def test_limitation_des_demandes(client: AsyncClient, ready: FakeListmonk) -> None:
    body = {"email": "vite@exemple.fr", "display_name": "V", "password": PASSWORD}
    for _ in range(3):
        assert (await client.post("/api/auth/signup", json=body)).status_code == 200
    limited = await client.post("/api/auth/signup", json=body)
    assert (limited.status_code, limited.json()["error"]) == (429, "signup_rate_limited")
    assert len([m for m in ready.sent if "vite@exemple.fr" in m["subscriber_emails"]]) == 3


async def test_serveur_de_mail_en_panne_message_et_rien_de_confirme(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    ready.down = True
    failed = await client.post(
        "/api/auth/signup",
        json={"email": "panne@exemple.fr", "display_name": "P", "password": PASSWORD},
    )
    assert (failed.status_code, failed.json()["error"]) == (502, "signup_mail_failed")
    assert (
        await db_fetchval(app, "SELECT count(*) FROM users WHERE email = 'panne@exemple.fr'") == 0
    )


async def test_inscription_desactivee(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    await db_fetchval(app, "UPDATE signup_settings SET signup_enabled = false RETURNING 1")
    assert (await client.get("/api/auth/signup-options")).json()["inscription"] is False
    refused = await client.post(
        "/api/auth/signup",
        json={"email": "a@exemple.fr", "display_name": "A", "password": PASSWORD},
    )
    assert refused.json()["error"] == "signup_disabled"


async def test_champs_invalides(client: AsyncClient, ready: FakeListmonk) -> None:
    refused = await client.post(
        "/api/auth/signup",
        json={"email": "pas-une-adresse", "display_name": " ", "password": "court"},
    )
    fields = set(refused.json()["error_args"]["fields"])
    assert fields == {"email_invalid", "password_too_short", "display_name_required"}


# --- Mot de passe oublié -------------------------------------------------------------------


async def _local_account(client: AsyncClient, ready: FakeListmonk, email: str) -> None:
    await client.post(
        "/api/auth/signup", json={"email": email, "display_name": "Léa", "password": PASSWORD}
    )
    await client.post("/api/auth/signup/confirm", json={"token": _token(ready.last_to(email))})


async def test_reinitialiser_change_le_mot_de_passe_et_ferme_les_sessions(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    await _local_account(client, ready, "lea@exemple.fr")
    # Une autre session ouverte du même compte.
    other = await _visitor(app)
    assert (
        await other.post("/api/login", json={"email": "lea@exemple.fr", "password": PASSWORD})
    ).status_code == 200
    assert (await other.get("/api/session")).json()["user"]["email"] == "lea@exemple.fr"
    asked = await client.post("/api/auth/password/forgot", json={"email": "lea@exemple.fr"})
    assert asked.json() == {"ok": True}
    mail = ready.last_to("lea@exemple.fr")
    assert mail["template"] == "ossie-reinitialisation-mot-de-passe-fr"
    token = _token(mail)
    assert (await client.post("/api/auth/password/check", json={"token": token})).json() == {
        "valid": True
    }
    weak = await client.post("/api/auth/password/reset", json={"token": token, "password": "court"})
    assert "password_too_short" in weak.json()["error_args"]["fields"]
    done = await client.post(
        "/api/auth/password/reset", json={"token": token, "password": "nouveau-mot-de-passe"}
    )
    assert done.status_code == 200, done.text
    # L'autre session est fermée ; l'ancien mot de passe ne marche plus, le nouveau oui.
    assert (await other.get("/api/session")).json().get("user") is None
    assert (
        await other.post("/api/login", json={"email": "lea@exemple.fr", "password": PASSWORD})
    ).status_code == 401
    relog = await other.post(
        "/api/login", json={"email": "lea@exemple.fr", "password": "nouveau-mot-de-passe"}
    )
    assert relog.status_code == 200
    assert (await other.get("/api/session")).json()["user"]["email"] == "lea@exemple.fr"
    # Le lien ne sert qu'une fois.
    reused = await client.post(
        "/api/auth/password/reset", json={"token": token, "password": "encore-un-autre-mdp"}
    )
    assert reused.json()["error"] == "signup_token_invalid"
    await other.aclose()


async def test_deux_demandes_seul_le_dernier_lien_marche(
    client: AsyncClient, ready: FakeListmonk
) -> None:
    await _local_account(client, ready, "deux@exemple.fr")
    await client.post("/api/auth/password/forgot", json={"email": "deux@exemple.fr"})
    first = _token(ready.last_to("deux@exemple.fr"))
    await client.post("/api/auth/password/forgot", json={"email": "deux@exemple.fr"})
    second = _token(ready.last_to("deux@exemple.fr"))
    assert (await client.post("/api/auth/password/check", json={"token": first})).json()[
        "valid"
    ] is False
    assert (await client.post("/api/auth/password/check", json={"token": second})).json()[
        "valid"
    ] is True


async def test_adresse_inconnue_meme_reponse_aucun_mail(
    client: AsyncClient, ready: FakeListmonk
) -> None:
    before = len(ready.sent)
    asked = await client.post("/api/auth/password/forgot", json={"email": "personne@exemple.fr"})
    assert asked.status_code == 200 and asked.json() == {"ok": True}
    assert len(ready.sent) == before


async def test_compte_oidc_mail_fournisseur_d_identite(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) "
        "VALUES ('sso@exemple.fr', NULL, 'user') RETURNING id",
    )
    asked = await client.post("/api/auth/password/forgot", json={"email": "sso@exemple.fr"})
    assert asked.json() == {"ok": True}
    mail = ready.last_to("sso@exemple.fr")
    assert mail["template"] == "ossie-connexion-fournisseur-identite-fr"
    assert "lien" not in mail["data"]
    assert await db_fetchval(app, "SELECT count(*) FROM account_tokens WHERE kind = 'reset'") == 0


async def test_panne_du_serveur_message_neutre(
    client: AsyncClient, ready: FakeListmonk, capsys: pytest.CaptureFixture[str]
) -> None:
    await _local_account(client, ready, "neutre@exemple.fr")
    ready.down = True
    capsys.readouterr()
    asked = await client.post("/api/auth/password/forgot", json={"email": "neutre@exemple.fr"})
    assert asked.status_code == 200 and asked.json() == {"ok": True}
    # L'échec de l'envoi, fait après la réponse, est journalisé.
    events = [
        json.loads(line)["event"]
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("{")
    ]
    assert "reset_mail_failed" in events, events


class _Responded:
    """Enveloppe l'application et note le moment où la réponse est partie en entier."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app
        self.done = False

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def watched(message: Any) -> None:
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                self.done = True

        self.done = False
        await self._app(scope, receive, watched)


async def test_mot_de_passe_oublie_meme_travail_lent_et_mail_apres_la_reponse(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 32058ae0 : la durée de la réponse ne dit pas si l'adresse a un compte. Comme
    pour la connexion (ticket B5), le test compte les calculs argon2 au lieu de mesurer une
    durée : un seul dans chaque cas, et aucun appel au serveur de mail avant la réponse."""
    from ossie_studio import security
    from ossie_studio.mail import service as mail_service
    from tests.test_login import _CountingHasher

    await _local_account(client, ready, "locale@exemple.fr")
    await _local_account(client, ready, "limite@exemple.fr")
    await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) "
        "VALUES ('sso@exemple.fr', NULL, 'user') RETURNING id",
    )
    await client.post("/api/logout")
    responded = _Responded(app)
    visitor = AsyncClient(transport=ASGITransport(app=responded), base_url="http://test")
    # Trois demandes pour la même adresse : la quatrième dépasse la limite.
    for _ in range(3):
        await visitor.post("/api/auth/password/forgot", json={"email": "limite@exemple.fr"})

    counting = _CountingHasher(security._hasher)
    monkeypatch.setattr(security, "_hasher", counting)
    real_send = mail_service.send
    sends: list[tuple[str, bool]] = []

    async def recorded(*args: Any, **kwargs: Any) -> None:
        sends.append((str(args[3]), responded.done))
        await real_send(*args, **kwargs)

    monkeypatch.setattr(mail_service, "send", recorded)
    costs: dict[str, int] = {}
    for email in ("inconnu@exemple.fr", "locale@exemple.fr", "sso@exemple.fr", "limite@exemple.fr"):
        before = counting.verifications
        asked = await visitor.post("/api/auth/password/forgot", json={"email": email})
        assert asked.status_code == 200 and asked.json() == {"ok": True}
        costs[email] = counting.verifications - before
    await visitor.aclose()

    assert costs == {
        "inconnu@exemple.fr": 1,
        "locale@exemple.fr": 1,
        "sso@exemple.fr": 1,
        "limite@exemple.fr": 1,
    }
    # Un mail pour chaque compte connu, envoyé une fois la réponse partie ; aucun pour
    # l'adresse inconnue ni pour la demande au-delà de la limite.
    assert sends == [("locale@exemple.fr", True), ("sso@exemple.fr", True)]
    assert (
        ready.last_to("locale@exemple.fr")["template"] == "ossie-reinitialisation-mot-de-passe-fr"
    )
    assert ready.last_to("sso@exemple.fr")["template"] == "ossie-connexion-fournisseur-identite-fr"


async def test_mot_de_passe_oublie_desactive(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    await db_fetchval(app, "UPDATE signup_settings SET reset_enabled = false RETURNING 1")
    refused = await client.post("/api/auth/password/forgot", json={"email": "a@exemple.fr"})
    assert refused.json()["error"] == "signup_disabled"


async def test_adresse_publique_de_la_page_prioritaire_et_sans_redemarrage(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    """Ticket 8d42cd94 : l'adresse réglée sur la page sert aussitôt aux liens des mails et
    à l'URL de retour OIDC ; vidée, la configuration (PUBLIC_BASE_URL) reprend. Réglée sur
    la page Paramètres depuis le 03/12/2026 (route `/api/public-url`)."""
    from ossie_studio.signup import public_url

    await login_admin(client)
    bad = await client.put("/api/public-url", json={"public_url": "https://x.fr/chemin"})
    assert bad.status_code == 400
    assert "signup_public_url_invalid" in bad.json()["error_args"]["fields"]
    saved = await client.put("/api/public-url", json={"public_url": "https://ossie.exemple.org/"})
    assert saved.json()["public_url"] == "https://ossie.exemple.org"
    assert saved.json()["public_url_source"] == "page"
    assert app.state.settings.public_base_url == "https://ossie.exemple.org"
    assert (await client.get("/api/public-url")).json()["public_url"] == (
        "https://ossie.exemple.org"
    )
    # La page Inscriptions la montre en lecture, et son enregistrement n'y touche plus.
    current = (await client.get("/api/signup/settings")).json()
    assert current["public_url_effective"] == "https://ossie.exemple.org"
    fields = ("signup_enabled", "profile_id", "reset_enabled", "link_minutes")
    body = {k: current[k] for k in fields}
    kept = await client.put("/api/signup/settings", json=body)
    assert kept.json()["public_url"] == "https://ossie.exemple.org"
    stale = await client.put("/api/signup/settings", json={**body, "public_url": ""})
    assert stale.status_code == 422  # le champ n'existe plus sur cette route
    await client.post("/api/logout")
    await client.post(
        "/api/auth/signup",
        json={"email": "url@exemple.fr", "display_name": "U", "password": PASSWORD},
    )
    link = str(ready.last_to("url@exemple.fr")["data"]["lien"])
    assert link.startswith("https://ossie.exemple.org/inscription/confirmer?jeton=")
    # Vidée : la configuration reprend ; ici vide, plus aucune adresse, et plus rien n'est
    # proposé (jamais d'adresse relevée dans un en-tête de la requête).
    await login_admin(client)
    cleared = await client.put("/api/public-url", json={"public_url": ""})
    assert cleared.json()["public_url_source"] == "none"
    assert cleared.json()["public_url_effective"] == ""
    assert app.state.settings.public_base_url == public_url.configured(app) == ""
    assert (await client.get("/api/auth/signup-options")).json() == {
        "inscription": False,
        "mot_de_passe_oublie": False,
    }


# --- Une adresse désigne le même compte quelle que soit la casse (ticket 75931cee) ---------


async def _requested(client: AsyncClient, fake: FakeListmonk, email: str) -> str:
    asked = await client.post(
        "/api/auth/signup", json={"email": email, "display_name": "N", "password": PASSWORD}
    )
    assert asked.status_code == 200, asked.text
    return _token(fake.last_to(email))


async def test_compte_inscrit_avec_des_majuscules_se_connecte_dans_une_autre_casse(
    client: AsyncClient, ready: FakeListmonk
) -> None:
    token = await _requested(client, ready, "Jean.Dupont@exemple.fr")
    confirmed = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    for typed in ("jean.dupont@exemple.fr", "JEAN.DUPONT@EXEMPLE.FR", "Jean.Dupont@exemple.fr"):
        await client.post("/api/logout")
        opened = await client.post("/api/login", json={"email": typed, "password": PASSWORD})
        assert opened.status_code == 200, typed
        # Rangée en minuscules à la création (décision de Gael, ticket 75931cee).
        assert opened.json()["user"]["email"] == "jean.dupont@exemple.fr"


async def test_inscription_range_l_adresse_en_minuscules(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    # Décision de Gael, ticket 75931cee : « tu corriges les adresses email en lowercase avant
    # de les mettre dans la base ». Le lien part à l'adresse saisie ; le compte la range en
    # minuscules, et c'est elle qui signera ses publications.
    token = await _requested(client, ready, "Marie.Curie@exemple.fr")
    confirmed = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert confirmed.status_code == 200, confirmed.text
    stored = await db_fetchval(
        app, "SELECT array_agg(email) FROM users WHERE lower(email) = 'marie.curie@exemple.fr'"
    )
    assert stored == ["marie.curie@exemple.fr"]


async def test_confirmation_refusee_par_la_base_quand_l_adresse_est_prise_a_la_casse_pres(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = await _requested(client, ready, "Marie@exemple.fr")
    # Le compte « marie@exemple.fr » naît entre la lecture et l'écriture : la lecture ne
    # le voit pas, c'est l'index unique insensible à la casse qui refuse le second compte.
    await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) "
        "VALUES ('marie@exemple.fr', NULL, 'user') RETURNING id",
    )

    async def blind(_conn: object, _email: str) -> None:
        return None

    monkeypatch.setattr(signup_service, "_existing", blind)
    confirmed = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert confirmed.status_code == 400, confirmed.text
    assert confirmed.json()["error"] == "signup_token_invalid"
    taken = await db_fetchval(
        app, "SELECT count(*) FROM users WHERE lower(email) = 'marie@exemple.fr'"
    )
    assert taken == 1


async def _token_row(app: FastAPI, name: str, expires: timedelta, used: timedelta | None) -> None:
    """Une ligne d'`account_tokens` ; `expires`, `used` : décalages depuis maintenant."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO account_tokens (kind, token_hash, email, password_hash, expires_at, "
            "used_at) VALUES ('signup', $1, $2, 'empreinte', now() + $3, "
            "now() + $4)",
            f"h-{name}",
            f"{name}@exemple.fr",
            expires,
            used,
        )


async def test_menage_supprime_les_liens_utilises_ou_expires(
    client: AsyncClient, app: FastAPI, ready: FakeListmonk
) -> None:
    """Ticket 2cfe1aa6 : le ménage périodique supprime les liens qui ne peuvent plus
    servir (utilisés ou expirés) passé un délai de grâce ; un lien valable reste. Avant,
    rien ne supprimait ces lignes (adresse, nom, empreinte du mot de passe)."""
    from ossie_studio.app import _purge_once

    await _token_row(app, "utilise", _HOUR, -2 * _HOUR)
    await _token_row(app, "expire", -2 * _HOUR, None)
    await _token_row(app, "valable", _HOUR, None)
    await _token_row(app, "utilise-recent", _HOUR, -_FIVE_MINUTES)
    await _token_row(app, "expire-recent", -_FIVE_MINUTES, None)
    token = await _requested(client, ready, "tard@exemple.fr")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE account_tokens SET expires_at = now() - interval '2 hours' "
            "WHERE email = 'tard@exemple.fr'"
        )
    await _purge_once(app)
    async with app.state.pool.acquire() as conn:
        left = {r["email"] for r in await conn.fetch("SELECT email FROM account_tokens")}
    assert left == {
        "valable@exemple.fr",
        "utilise-recent@exemple.fr",
        "expire-recent@exemple.fr",
    }
    # Présenté après la suppression : le même refus qu'un lien expiré (critère 3).
    late = await client.post("/api/auth/signup/confirm", json={"token": token})
    assert (late.status_code, late.json()["error"]) == (400, "signup_token_invalid")


async def test_menage_des_liens_en_echec_les_autres_continuent(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 2cfe1aa6, critère 5 : un échec de cette purge ne lève pas et n'empêche pas
    les ménages suivants."""
    from ossie_studio import app as app_module

    called: list[int] = []
    later: list[int] = []

    async def broken(_conn: object) -> int:
        called.append(1)
        raise OSError("base injoignable")

    async def companion_tokens(_conn: object) -> int:
        later.append(1)
        return 0

    monkeypatch.setattr(app_module, "db_purge_account_tokens", broken, raising=False)
    monkeypatch.setattr(app_module, "db_purge_companion_tokens", companion_tokens)
    await app_module._purge_once(app)
    assert called == [1] and later == [1]
