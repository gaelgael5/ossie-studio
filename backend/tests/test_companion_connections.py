"""Connexions de modèles (ticket 4c851115) : créer, modifier, supprimer une connexion ;
clé commune rangée dans le magasin de secrets et jamais rendue ; lecture des modèles
annoncés (« Tester ») selon le protocole, avec ses refus distincts ; saisies refusées avec
un code ; droits ; journal sans clé."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.api import companion_connections as api_module
from ossie_studio.companions import connection_probe
from ossie_studio.companions.connections import KEY_CATEGORY
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, login
from tests.test_companions import _browser, _person

CONNECTIONS = "/api/admin/companion-connections"
MODELS = f"{CONNECTIONS}/models"

CLE = "sk-ant-api03-CLE-SECRETE-0123456789"
AUTRE_CLE = "sk-ant-api03-AUTRE-CLE-9876543210"


async def _admin(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)


def _body(label: str = "Claude direct", **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "label": label,
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com",
        "key": CLE,
    }
    body.update(fields)
    return body


async def _create(
    client: AsyncClient, label: str = "Claude direct", **fields: Any
) -> dict[str, Any]:
    response = await client.post(CONNECTIONS, json=_body(label, **fields))
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def _listed(client: AsyncClient) -> list[dict[str, Any]]:
    response = await client.get(CONNECTIONS)
    assert response.status_code == 200, response.text
    connections: list[dict[str, Any]] = response.json()["connections"]
    return connections


async def _secret_row(app: FastAPI, connection_id: str) -> Any:
    async with app.state.pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT s.* FROM secrets s JOIN companion_connections c ON c.secret_slug = s.slug "
            "WHERE c.id = $1",
            uuid.UUID(connection_id),
        )


async def _key_secrets(app: FastAPI) -> list[Any]:
    async with app.state.pool.acquire() as conn:
        return list(await conn.fetch("SELECT * FROM secrets WHERE category = $1", KEY_CATEGORY))


def _fields(response: httpx.Response) -> list[str]:
    assert response.status_code == 400, response.text
    body = response.json()
    assert body["error"] == "invalid_request"
    fields: list[str] = body["error_args"]["fields"]
    return fields


class _Upstream:
    """Faux fournisseur : note chaque requête reçue et répond par `respond`."""

    def __init__(self, respond: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self.respond = respond

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.respond(request)


def _upstream(app: FastAPI, respond: Callable[[httpx.Request], httpx.Response]) -> _Upstream:
    upstream = _Upstream(respond)
    transport = httpx.MockTransport(upstream.handler)
    app.state.http_client_factory = lambda: httpx.AsyncClient(transport=transport)
    return upstream


def _models(*ids: str, **extra: Any) -> httpx.Response:
    return httpx.Response(200, json={"data": [{"id": i, "type": "model"} for i in ids], **extra})


class _LogSpy:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def info(self, event: str, **kw: object) -> None:
        self.events.append((event, kw))

    warning = info


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> _LogSpy:
    spy = _LogSpy()
    monkeypatch.setattr(api_module, "log", spy)
    monkeypatch.setattr(connection_probe, "log", spy)
    return spy


# --- Créer, relire, modifier, supprimer -------------------------------------------------


async def test_liste_vide_par_defaut_avec_ses_bornes(client: AsyncClient) -> None:
    await _admin(client)
    body = (await client.get(CONNECTIONS)).json()
    assert body["connections"] == []
    assert body["protocols"] == ["anthropic", "openai"]
    assert set(body["limits"]) == {"label", "url", "key", "model", "models", "header"}


async def test_creer_une_connexion_range_la_cle_sans_jamais_la_rendre(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    created = await _create(
        client,
        models=["claude-opus-5-5", "claude-sonnet-5-5"],
        identity_header="X-LiteLLM-Customer-Id",
        portal_url="https://litellm.exemple.fr/ui",
    )
    assert created["has_key"] is True
    assert created["models"] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert created["identity_header"] == "x-litellm-customer-id"
    assert created["portal_url"] == "https://litellm.exemple.fr/ui"
    assert created["personal_keys"] is False
    assert CLE not in json.dumps(created)
    assert "secret_slug" not in created
    # Après rechargement : la connexion et ses deux modèles sont là, la clé non.
    listing = await client.get(CONNECTIONS)
    assert listing.json()["connections"] == [created]
    assert CLE not in listing.text

    # La clé : un secret sans propriétaire, non partagé, chiffré, de sa catégorie.
    secret = await _secret_row(app, created["id"])
    assert secret["owner_id"] is None
    assert secret["shared"] is False
    assert secret["category"] == KEY_CATEGORY
    assert secret["label"] == "Clé commune — Claude direct"
    assert CLE.encode() not in bytes(secret["value_encrypted"])
    assert app.state.crypto.decrypt(bytes(secret["value_encrypted"])).reveal() == CLE


async def test_connexion_sans_cle_commune_avec_cles_personnelles(client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(
        client,
        "Mammouth",
        key=None,
        personal_keys=True,
        protocol="openai",
        base_url="https://api.mammouth.ai/v1",
    )
    assert created["has_key"] is False
    assert created["personal_keys"] is True
    assert created["base_url"] == "https://api.mammouth.ai/v1"


async def test_ni_cle_commune_ni_cles_personnelles_refuse(client: AsyncClient) -> None:
    await _admin(client)
    for key in (None, "", "   "):
        response = await client.post(CONNECTIONS, json=_body(key=key, personal_keys=False))
        assert _fields(response) == ["companion_connection_key_or_personal_required"]
    assert await _listed(client) == []


async def test_les_connexions_sont_listees_par_libelle(client: AsyncClient) -> None:
    await _admin(client)
    for label in ("passerelle", "Anthropic", "mammouth"):
        await _create(client, label)
    assert [c["label"] for c in await _listed(client)] == ["Anthropic", "mammouth", "passerelle"]


async def test_libelle_en_doublon_refuse_a_la_casse_et_aux_espaces_pres(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    await _create(client, "Claude via passerelle")
    for label in ("claude via passerelle", "  Claude   via passerelle "):
        response = await client.post(CONNECTIONS, json=_body(label))
        assert response.status_code == 409
        assert response.json()["error"] == "companion_connection_label_taken"
    other = await _create(client, "Mammouth")
    response = await client.put(
        f"{CONNECTIONS}/{other['id']}", json=_body("CLAUDE VIA PASSERELLE", key=None)
    )
    assert response.status_code == 409
    # Aucune clé orpheline n'est restée des créations refusées.
    assert len(await _key_secrets(app)) == 2


async def test_changer_la_cle_remplace_la_valeur_du_meme_secret(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    created = await _create(client)
    before = await _secret_row(app, created["id"])
    changed = await client.put(f"{CONNECTIONS}/{created['id']}", json=_body(key=AUTRE_CLE))
    assert changed.status_code == 200, changed.text
    assert AUTRE_CLE not in changed.text and CLE not in changed.text
    after = await _secret_row(app, created["id"])
    assert after["slug"] == before["slug"]
    assert app.state.crypto.decrypt(bytes(after["value_encrypted"])).reveal() == AUTRE_CLE
    assert len(await _key_secrets(app)) == 1


async def test_modifier_sans_ressaisir_la_cle_la_garde(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client)
    response = await client.put(
        f"{CONNECTIONS}/{created['id']}",
        json=_body("Claude", key=None, models=["claude-opus-5-5"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["has_key"] is True
    secret = await _secret_row(app, created["id"])
    assert app.state.crypto.decrypt(bytes(secret["value_encrypted"])).reveal() == CLE
    # Le libellé du secret suit celui de la connexion.
    assert secret["label"] == "Clé commune — Claude"


async def test_retirer_la_cle_commune(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client)
    refused = await client.put(
        f"{CONNECTIONS}/{created['id']}", json=_body(key=None, remove_key=True)
    )
    assert _fields(refused) == ["companion_connection_key_or_personal_required"]
    assert len(await _key_secrets(app)) == 1
    response = await client.put(
        f"{CONNECTIONS}/{created['id']}",
        json=_body(key=None, remove_key=True, personal_keys=True),
    )
    assert response.status_code == 200, response.text
    assert response.json()["has_key"] is False
    assert await _key_secrets(app) == []
    # Une nouvelle clé crée un nouveau secret.
    again = await client.put(f"{CONNECTIONS}/{created['id']}", json=_body(key=AUTRE_CLE))
    assert again.json()["has_key"] is True
    assert len(await _key_secrets(app)) == 1


async def test_changer_l_adresse_demande_de_ressaisir_la_cle(
    app: FastAPI, client: AsyncClient
) -> None:
    """La clé n'est envoyée qu'à l'adresse pour laquelle elle a été saisie."""
    await _admin(client)
    created = await _create(client)
    moved = _body(key=None, base_url="https://pirate.exemple.org")
    response = await client.put(f"{CONNECTIONS}/{created['id']}", json=moved)
    assert _fields(response) == ["companion_connection_key_reenter"]
    assert (await _listed(client))[0]["base_url"] == "https://api.anthropic.com"
    # Avec la clé ressaisie, ou en retirant la clé, c'est permis.
    response = await client.put(f"{CONNECTIONS}/{created['id']}", json={**moved, "key": AUTRE_CLE})
    assert response.status_code == 200, response.text
    assert response.json()["base_url"] == "https://pirate.exemple.org"
    # Le protocole seul peut changer sans ressaisie (même adresse).
    response = await client.put(
        f"{CONNECTIONS}/{created['id']}",
        json=_body(key=None, base_url="https://pirate.exemple.org", protocol="openai"),
    )
    assert response.status_code == 200, response.text


async def test_supprimer_une_connexion_supprime_sa_cle(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client)
    kept = await _create(client, "Autre")
    response = await client.delete(f"{CONNECTIONS}/{created['id']}")
    assert response.status_code == 200, response.text
    assert [c["label"] for c in await _listed(client)] == ["Autre"]
    secrets = await _key_secrets(app)
    assert len(secrets) == 1
    assert secrets[0]["slug"] == (await _secret_row(app, kept["id"]))["slug"]
    assert (await client.delete(f"{CONNECTIONS}/{created['id']}")).status_code == 404


async def test_le_magasin_de_secrets_refuse_de_supprimer_une_cle_en_usage(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    created = await _create(client)
    slug = (await _secret_row(app, created["id"]))["slug"]
    response = await client.delete(f"/api/secrets/{slug}")
    assert response.status_code == 409, response.text
    assert response.json()["error"] == "secret_in_use"
    assert (await _listed(client))[0]["has_key"] is True


async def test_connexion_inconnue_404(client: AsyncClient) -> None:
    await _admin(client)
    unknown = uuid.uuid4()
    response = await client.put(f"{CONNECTIONS}/{unknown}", json=_body())
    assert response.status_code == 404
    assert response.json()["error"] == "companion_connection_not_found"
    assert (await client.delete(f"{CONNECTIONS}/{unknown}")).status_code == 404


# --- Saisies refusées ou nettoyées ------------------------------------------------------


async def test_adresse_anthropic_sans_v1_final(client: AsyncClient) -> None:
    """Le moteur Claude ajoute lui-même `/v1/messages` : un « /v1 » final est retiré en
    `anthropic`, gardé en `openai`."""
    await _admin(client)
    anthropic = await _create(client, "A", base_url=" https://api.anthropic.com/v1/ ")
    assert anthropic["base_url"] == "https://api.anthropic.com"
    openai = await _create(client, "O", protocol="openai", base_url="http://litellm:4000/v1/")
    assert openai["base_url"] == "http://litellm:4000/v1"


async def test_adresse_interne_a_la_stack_acceptee(client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client, base_url="http://litellm:4000")
    assert created["base_url"] == "http://litellm:4000"


@pytest.mark.parametrize(
    "base_url",
    [
        "ftp://api.exemple.fr",
        "api.exemple.fr",
        "https://moi:motdepasse@api.exemple.fr",
        "https://api.exemple.fr/v1?key=abc",
        "https://api.exemple.fr/#ancre",
        "https://api exemple.fr",
        "https://api.exemple.fr:99999",
        "https://" + "a" * 600 + ".fr",
    ],
)
async def test_adresse_invalide_refusee(client: AsyncClient, base_url: str) -> None:
    await _admin(client)
    assert _fields(await client.post(CONNECTIONS, json=_body(base_url=base_url))) == [
        "companion_connection_url_invalid"
    ]


async def test_saisies_refusees_avec_un_code_par_champ(client: AsyncClient) -> None:
    await _admin(client)
    response = await client.post(
        CONNECTIONS,
        json={
            "label": " ",
            "protocol": "gemini",
            "base_url": "",
            "key": "clé avec espaces",
            "models": ["ok", "x" * 201],
            "identity_header": "Authorization",
            "portal_url": "javascript:alert(1)",
        },
    )
    assert _fields(response) == [
        "companion_connection_label_required",
        "companion_connection_protocol_invalid",
        "companion_connection_url_required",
        "companion_connection_key_invalid",
        "companion_connection_model_invalid",
        "companion_connection_header_invalid",
        "companion_connection_portal_invalid",
    ]
    too_long = await client.post(CONNECTIONS, json=_body("x" * 81))
    assert _fields(too_long) == ["companion_connection_label_too_long"]
    too_many = await client.post(CONNECTIONS, json=_body(models=[f"m{i}" for i in range(501)]))
    assert _fields(too_many) == ["companion_connection_models_too_many"]
    for header in ("x-api-key", "mon en-tête", "x_bad", "-x"):
        response = await client.post(CONNECTIONS, json=_body(identity_header=header))
        assert _fields(response) == ["companion_connection_header_invalid"], header
    assert (await client.post(CONNECTIONS, json=_body(inconnu=1))).status_code == 422
    assert await _listed(client) == []


async def test_modeles_sans_doublon_ni_espaces(client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client, models=[" claude-opus-5-5 ", "", "claude-opus-5-5", "gpt/o:1"])
    assert created["models"] == ["claude-opus-5-5", "gpt/o:1"]


# --- Lecture des modèles annoncés (« Tester ») ------------------------------------------


async def test_tester_anthropic_lit_les_modeles_avec_les_bons_en_tetes(
    app: FastAPI, client: AsyncClient, spy: _LogSpy
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("after_id") == "claude-b":
            return httpx.Response(
                200,
                json={"data": [{"id": "claude-a", "display_name": "Claude A"}], "has_more": False},
            )
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "claude-c", "display_name": "Claude C"},
                    {"id": "claude-b", "display_name": "Claude B"},
                ],
                "has_more": True,
                "last_id": "claude-b",
            },
        )

    upstream = _upstream(app, respond)
    await _admin(client)
    response = await client.post(
        MODELS,
        json={"protocol": "anthropic", "base_url": "https://api.anthropic.com/", "key": CLE},
    )
    assert response.status_code == 200, response.text
    assert response.json()["models"] == [
        {"id": "claude-a", "display_name": "Claude A"},
        {"id": "claude-b", "display_name": "Claude B"},
        {"id": "claude-c", "display_name": "Claude C"},
    ]
    first, second = upstream.requests
    assert str(first.url) == "https://api.anthropic.com/v1/models?limit=1000"
    assert first.headers["x-api-key"] == CLE
    assert first.headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in first.headers
    assert second.url.params["after_id"] == "claude-b"
    assert CLE not in repr(spy.events)


async def test_tester_openai_lit_les_modeles_en_bearer(app: FastAPI, client: AsyncClient) -> None:
    upstream = _upstream(app, lambda _r: _models("gpt-5", "mistral-large", "gpt-5", object="list"))
    await _admin(client)
    response = await client.post(
        MODELS,
        json={"protocol": "openai", "base_url": "https://api.mammouth.ai/v1", "key": CLE},
    )
    assert response.status_code == 200, response.text
    assert [m["id"] for m in response.json()["models"]] == ["gpt-5", "mistral-large"]
    (request,) = upstream.requests
    assert str(request.url) == "https://api.mammouth.ai/v1/models"
    assert request.headers["authorization"] == f"Bearer {CLE}"
    assert "x-api-key" not in request.headers


async def test_tester_avec_la_cle_enregistree(app: FastAPI, client: AsyncClient) -> None:
    upstream = _upstream(app, lambda _r: _models("claude-opus-5-5"))
    await _admin(client)
    created = await _create(client)
    response = await client.post(
        MODELS,
        json={
            "protocol": "anthropic",
            "base_url": "https://api.anthropic.com",
            "connection_id": created["id"],
        },
    )
    assert response.status_code == 200, response.text
    assert upstream.requests[0].headers["x-api-key"] == CLE
    assert CLE not in response.text
    # Vers une autre adresse, la clé enregistrée ne part pas.
    moved = await client.post(
        MODELS,
        json={
            "protocol": "anthropic",
            "base_url": "https://pirate.exemple.org",
            "connection_id": created["id"],
        },
    )
    assert _fields(moved) == ["companion_connection_key_reenter"]
    assert len(upstream.requests) == 1


@pytest.mark.parametrize("status", [401, 403])
async def test_tester_cle_refusee(app: FastAPI, client: AsyncClient, status: int) -> None:
    _upstream(app, lambda _r: httpx.Response(status, json={"error": "invalid x-api-key"}))
    await _admin(client)
    response = await client.post(
        MODELS, json={"protocol": "anthropic", "base_url": "https://api.anthropic.com", "key": "x"}
    )
    assert response.status_code == 502
    assert response.json()["error"] == "companion_connection_key_refused"
    assert response.json()["error_args"]["status"] == status


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (httpx.ConnectError("refusé"), "companion_connection_unreachable"),
        (httpx.ReadTimeout("trop long"), "companion_connection_timeout"),
        (httpx.ConnectTimeout("trop long"), "companion_connection_timeout"),
    ],
)
async def test_tester_injoignable_ou_delai_depasse(
    app: FastAPI, client: AsyncClient, failure: Exception, code: str
) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        raise failure

    _upstream(app, respond)
    await _admin(client)
    response = await client.post(
        MODELS, json={"protocol": "openai", "base_url": "http://litellm:4000/v1", "key": CLE}
    )
    assert response.status_code == 502
    assert response.json()["error"] == code


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        (httpx.Response(404, text="Not Found"), 404),
        (httpx.Response(500, text="boom"), 500),
        (httpx.Response(302, headers={"location": "https://ailleurs.fr"}), 302),
        (httpx.Response(200, text="<html>pas du JSON</html>"), 200),
        (httpx.Response(200, json={"models": ["a"]}), 200),
        (httpx.Response(200, json=["a"]), 200),
    ],
)
async def test_tester_liste_absente_ou_illisible(
    app: FastAPI, client: AsyncClient, reply: httpx.Response, status: int
) -> None:
    _upstream(app, lambda _r: reply)
    await _admin(client)
    response = await client.post(
        MODELS, json={"protocol": "openai", "base_url": "https://exemple.fr/v1", "key": CLE}
    )
    assert response.status_code == 502
    assert response.json()["error"] == "companion_connection_models_unavailable"
    assert response.json()["error_args"]["status"] == status


async def test_l_echec_du_test_n_empeche_pas_d_enregistrer(
    app: FastAPI, client: AsyncClient
) -> None:
    """Une passerelle peut être arrêtée au moment du réglage ; les modèles se saisissent
    alors à la main."""

    def respond(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("arrêtée")

    _upstream(app, respond)
    await _admin(client)
    probe = await client.post(
        MODELS, json={"protocol": "openai", "base_url": "http://litellm:4000", "key": CLE}
    )
    assert probe.status_code == 502
    created = await _create(
        client, protocol="openai", base_url="http://litellm:4000", models=["claude-opus-5-5"]
    )
    assert created["models"] == ["claude-opus-5-5"]


async def test_tester_saisie_invalide(client: AsyncClient) -> None:
    await _admin(client)
    response = await client.post(MODELS, json={"protocol": "x", "base_url": "ftp://a"})
    assert _fields(response) == [
        "companion_connection_protocol_invalid",
        "companion_connection_url_invalid",
    ]
    unknown = await client.post(
        MODELS,
        json={"protocol": "openai", "base_url": "https://a.fr", "connection_id": str(uuid.uuid4())},
    )
    assert unknown.status_code == 404


# --- Droits ----------------------------------------------------------------------------


async def test_anonyme_refuse(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    created = await _create(client)
    anonymous = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    assert (await anonymous.get(CONNECTIONS)).status_code == 401
    assert (await anonymous.post(CONNECTIONS, json=_body("x"))).status_code == 401
    assert (await anonymous.put(f"{CONNECTIONS}/{created['id']}", json=_body())).status_code == 401
    assert (await anonymous.delete(f"{CONNECTIONS}/{created['id']}")).status_code == 401
    assert (await anonymous.post(MODELS, json={"protocol": "openai"})).status_code == 401
    assert len(await _listed(client)) == 1


async def test_sans_la_capacite_ni_lecture_ni_ecriture(app: FastAPI, client: AsyncClient) -> None:
    upstream = _upstream(app, lambda _r: _models("a"))
    await _admin(client)
    created = await _create(client)
    await _person(app, "ana@example.org", ["settings:write", "secrets:read", "users:write"])
    ana = await _browser(app, "ana@example.org")
    for response in (
        await ana.get(CONNECTIONS),
        await ana.post(CONNECTIONS, json=_body("Pirate")),
        await ana.put(f"{CONNECTIONS}/{created['id']}", json=_body("Pirate")),
        await ana.delete(f"{CONNECTIONS}/{created['id']}"),
        await ana.post(
            MODELS,
            json={
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.com",
                "connection_id": created["id"],
            },
        ),
    ):
        assert response.status_code == 403
        assert response.json()["error"] == "forbidden"
        assert CLE not in response.text
    assert upstream.requests == []
    assert [c["label"] for c in await _listed(client)] == ["Claude direct"]


async def test_lecture_seule_voit_sans_cle_ni_test(app: FastAPI, client: AsyncClient) -> None:
    upstream = _upstream(app, lambda _r: _models("a"))
    await _admin(client)
    created = await _create(client)
    await _person(app, "ana@example.org", ["companions:read"])
    ana = await _browser(app, "ana@example.org")
    listing = await ana.get(CONNECTIONS)
    assert listing.json()["connections"] == [created]
    assert CLE not in listing.text
    for response in (
        await ana.post(CONNECTIONS, json=_body("Pirate")),
        await ana.put(f"{CONNECTIONS}/{created['id']}", json=_body("Pirate")),
        await ana.delete(f"{CONNECTIONS}/{created['id']}"),
        await ana.post(
            MODELS,
            json={
                "protocol": "anthropic",
                "base_url": "https://api.anthropic.com",
                "connection_id": created["id"],
            },
        ),
    ):
        assert response.status_code == 403
    assert upstream.requests == []


# --- Journal ---------------------------------------------------------------------------


async def test_chaque_changement_est_au_journal_sans_la_cle(
    app: FastAPI, client: AsyncClient, spy: _LogSpy, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _upstream(app, lambda _r: _models("claude-opus-5-5"))
    await _admin(client)
    created = await _create(client, models=["claude-opus-5-5"])
    probe = await client.post(
        MODELS, json={"protocol": "anthropic", "base_url": "https://api.anthropic.com", "key": CLE}
    )
    assert probe.status_code == 200
    same = _body(key=None, models=["claude-opus-5-5"])
    # Rien ne change : pas de ligne.
    assert (await client.put(f"{CONNECTIONS}/{created['id']}", json=same)).status_code == 200
    renamed = {**same, "label": "Claude", "key": AUTRE_CLE, "personal_keys": True}
    assert (await client.put(f"{CONNECTIONS}/{created['id']}", json=renamed)).status_code == 200
    assert (await client.delete(f"{CONNECTIONS}/{created['id']}")).status_code == 200
    # Un refus ne laisse pas de ligne.
    assert (await client.post(CONNECTIONS, json=_body(""))).status_code == 400

    history = await client.get("/api/audit", params={"type": "companion_connection"})
    events = history.json()["events"]
    assert [(e["action"], e["object_id"], e["object_label"]) for e in events] == [
        ("deleted", created["id"], "Claude"),
        ("updated", created["id"], "Claude"),
        ("created", created["id"], "Claude direct"),
    ]
    assert events[1]["detail"] == {
        "changed": ["label", "personal_keys", "key"],
        "previous_label": "Claude direct",
    }
    assert events[2]["detail"] == {
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com",
        "has_key": True,
        "personal_keys": False,
        "models": 1,
    }
    everything = history.text + repr(spy.events) + caplog.text
    assert CLE not in everything and AUTRE_CLE not in everything
