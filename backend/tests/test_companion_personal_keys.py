"""Clé personnelle par connexion de modèles (ticket cbcd24b2) : la personne enregistre,
remplace, supprime et éprouve sa clé sur les connexions qui le permettent ; la clé est un
secret dont elle est propriétaire, jamais rendu, absent des listes de secrets ; retrait
de la permission, changement d'adresse et suppression de la connexion ; isolation entre
personnes ; fonction lue à l'ouverture d'une session (`resolve_personal_key`)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api import companion_personal_keys as api_module
from ossie_studio.companions import connection_probe, personal_keys
from ossie_studio.companions.connections import (
    PERSONAL_KEY_CATEGORY,
    resolve_connection_key,
    resolve_usable_connections,
)
from ossie_studio.companions.personal_keys import (
    db_connections_with_personal_key,
    resolve_personal_key,
)
from tests.conftest import db_fetch, db_fetchval
from tests.test_companion_connections import (
    CONNECTIONS,
    _admin,
    _create,
    _models,
    _upstream,
)
from tests.test_companions import _browser, _person

KEYS = "/api/me/companion-keys"

CLE_ALICE = "sk-mammouth-ALICE-0123456789abcdef"
AUTRE_CLE_ALICE = "sk-mammouth-ALICE-REMPLACEE-fedcba98"
CLE_BOB = "sk-mammouth-BOB-5555555555555555"
CLE_COMMUNE = "sk-ant-api03-COMMUNE-0123456789"

MAMMOUTH = {
    "key": None,
    "personal_keys": True,
    "protocol": "openai",
    "base_url": "https://api.mammouth.ai/v1",
    "models": ["gemini-2.5-pro"],
}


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
    monkeypatch.setattr(personal_keys, "log", spy)
    monkeypatch.setattr(connection_probe, "log", spy)
    return spy


async def _mammouth(client: AsyncClient, label: str = "Mammouth", **fields: Any) -> dict[str, Any]:
    await _admin(client)
    return await _create(client, label, **{**MAMMOUTH, **fields})


async def _people(app: FastAPI) -> tuple[AsyncClient, uuid.UUID, AsyncClient, uuid.UUID]:
    alice_id = await _person(app, "alice@exemple.fr", [])
    bob_id = await _person(app, "bob@exemple.fr", [])
    alice = await _browser(app, "alice@exemple.fr")
    return alice, alice_id, await _browser(app, "bob@exemple.fr"), bob_id


async def _lines(http: AsyncClient) -> list[dict[str, Any]]:
    response = await http.get(KEYS)
    assert response.status_code == 200, response.text
    lines: list[dict[str, Any]] = response.json()["connections"]
    return lines


async def _put(http: AsyncClient, connection_id: str, key: str) -> httpx.Response:
    return await http.put(f"{KEYS}/{connection_id}", json={"key": key})


async def _save(http: AsyncClient, connection_id: str, key: str) -> httpx.Response:
    response = await _put(http, connection_id, key)
    assert response.status_code == 200, response.text
    return response


async def _resolve(app: FastAPI, user_id: uuid.UUID, connection_id: str) -> str | None:
    async with app.state.pool.acquire() as conn:
        value = await resolve_personal_key(
            conn, app.state.crypto, user_id, uuid.UUID(connection_id)
        )
    return value.reveal() if value is not None else None


async def _personal_secrets(app: FastAPI) -> list[Any]:
    return await db_fetch(
        app, "SELECT * FROM secrets WHERE category = $1 ORDER BY slug", PERSONAL_KEY_CATEGORY
    )


async def _set_personal_keys(admin: AsyncClient, created: dict[str, Any], allowed: bool) -> None:
    body = {
        "label": created["label"],
        "protocol": created["protocol"],
        "base_url": created["base_url"],
        "personal_keys": allowed,
        "models": created["models"],
    }
    if not allowed:
        body["key"] = CLE_COMMUNE
    response = await admin.put(f"{CONNECTIONS}/{created['id']}", json=body)
    assert response.status_code == 200, response.text


# --- La section : quelles connexions -----------------------------------------------------


async def test_section_ne_montre_que_les_connexions_qui_permettent_les_cles_personnelles(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    await _create(client, "Claude direct", key=CLE_COMMUNE, personal_keys=False)
    alice, *_ = await _people(app)
    lines = await _lines(alice)
    assert [line["connection_id"] for line in lines] == [mammouth["id"]]
    line = lines[0]
    assert line["label"] == "Mammouth"
    assert line["base_url"] == "https://api.mammouth.ai/v1"
    assert line["has_key"] is False
    assert line["state"] == "none"


async def test_section_exige_une_session(client: AsyncClient) -> None:
    assert (await client.get(KEYS)).status_code == 401


# --- Enregistrer, remplacer, supprimer ---------------------------------------------------


async def test_enregistrer_sa_cle_la_range_sans_jamais_la_rendre(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    alice, alice_id, *_ = await _people(app)
    saved = await _save(alice, mammouth["id"], CLE_ALICE)
    assert saved.status_code == 200, saved.text
    assert CLE_ALICE not in saved.text
    # Après rechargement : une clé est enregistrée, sa valeur et son slug ne sont pas là.
    reloaded = await alice.get(KEYS)
    assert CLE_ALICE not in reloaded.text
    assert "slug" not in reloaded.text
    line = reloaded.json()["connections"][0]
    assert line["has_key"] is True
    assert line["state"] == "active"
    assert line["saved_at"]
    # Un secret de la personne, non partagé, chiffré, de sa catégorie.
    [secret] = await _personal_secrets(app)
    assert secret["owner_id"] == alice_id
    assert secret["shared"] is not True
    assert secret["label"] == "Clé personnelle — Mammouth"
    assert CLE_ALICE.encode() not in bytes(secret["value_encrypted"])
    assert app.state.crypto.decrypt(bytes(secret["value_encrypted"])).reveal() == CLE_ALICE


async def test_remplacer_puis_supprimer_sa_cle(app: FastAPI, client: AsyncClient) -> None:
    mammouth = await _mammouth(client)
    alice, alice_id, *_ = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    [before] = await _personal_secrets(app)
    replaced = await _save(alice, mammouth["id"], AUTRE_CLE_ALICE)
    assert replaced.status_code == 200, replaced.text
    [after] = await _personal_secrets(app)
    assert after["slug"] == before["slug"]
    assert await _resolve(app, alice_id, mammouth["id"]) == AUTRE_CLE_ALICE

    deleted = await alice.delete(f"{KEYS}/{mammouth['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["connections"][0]["has_key"] is False
    assert await _personal_secrets(app) == []
    assert await db_fetchval(app, "SELECT count(*) FROM companion_personal_keys") == 0
    assert await _resolve(app, alice_id, mammouth["id"]) is None
    again = await alice.delete(f"{KEYS}/{mammouth['id']}")
    assert again.status_code == 404
    assert again.json()["error"] == "companion_personal_key_not_found"


async def test_saisies_refusees(app: FastAPI, client: AsyncClient) -> None:
    mammouth = await _mammouth(client)
    claude = await _create(client, "Claude direct", key=CLE_COMMUNE, personal_keys=False)
    alice, *_ = await _people(app)
    for blank in ("", "   "):
        response = await _put(alice, mammouth["id"], blank)
        assert response.status_code == 400
        assert response.json()["error"] == "companion_personal_key_required"
    invalid = await _put(alice, mammouth["id"], "clé avec espaces")
    assert invalid.status_code == 400
    assert invalid.json()["error_args"]["fields"] == ["companion_connection_key_invalid"]
    refused = await _put(alice, claude["id"], CLE_ALICE)
    assert refused.status_code == 403
    assert refused.json()["error"] == "companion_personal_keys_not_allowed"
    unknown = await _put(alice, str(uuid.uuid4()), CLE_ALICE)
    assert unknown.status_code == 404
    assert unknown.json()["error"] == "companion_connection_not_found"
    assert await _personal_secrets(app) == []


# --- « Tester » -----------------------------------------------------------------------


async def test_tester_avec_la_cle_enregistree_liste_les_modeles_de_sa_cle(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    alice, *_ = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    upstream = _upstream(app, lambda _r: _models("gemini-2.5-pro", "gpt-5", "claude-opus-5-5"))
    response = await alice.post(f"{KEYS}/{mammouth['id']}/models", json={})
    assert response.status_code == 200, response.text
    # Décision 4 : les modèles de sa clé, pas seulement les modèles autorisés de la
    # connexion (qui ne valent que pour la clé commune).
    assert [m["id"] for m in response.json()["models"]] == [
        "claude-opus-5-5",
        "gemini-2.5-pro",
        "gpt-5",
    ]
    [request] = upstream.requests
    assert str(request.url) == "https://api.mammouth.ai/v1/models"
    assert request.headers["authorization"] == f"Bearer {CLE_ALICE}"
    assert CLE_ALICE not in response.text


async def test_tester_une_cle_saisie_avant_de_l_enregistrer(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client, protocol="anthropic", base_url="https://api.anthropic.com")
    alice, *_ = await _people(app)
    upstream = _upstream(app, lambda _r: _models("claude-opus-5-5"))
    response = await alice.post(f"{KEYS}/{mammouth['id']}/models", json={"key": CLE_ALICE})
    assert response.status_code == 200, response.text
    [request] = upstream.requests
    assert request.url.path == "/v1/models"
    assert request.headers["x-api-key"] == CLE_ALICE
    # Éprouver n'enregistre rien.
    assert await _personal_secrets(app) == []


async def test_tester_cle_refusee_par_le_fournisseur(
    app: FastAPI, client: AsyncClient, spy: _LogSpy
) -> None:
    mammouth = await _mammouth(client)
    alice, *_ = await _people(app)
    _upstream(app, lambda _r: httpx.Response(401, json={"error": f"bad key {CLE_ALICE}"}))
    response = await alice.post(f"{KEYS}/{mammouth['id']}/models", json={"key": CLE_ALICE})
    assert response.status_code == 502
    assert response.json()["error"] == "companion_connection_key_refused"
    assert response.json()["error_args"]["status"] == 401
    assert CLE_ALICE not in response.text
    assert CLE_ALICE not in json.dumps(spy.events, default=str)


async def test_tester_fournisseur_injoignable(app: FastAPI, client: AsyncClient) -> None:
    mammouth = await _mammouth(client)
    alice, *_ = await _people(app)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    _upstream(app, down)
    response = await alice.post(f"{KEYS}/{mammouth['id']}/models", json={"key": CLE_ALICE})
    assert response.status_code == 502
    assert response.json()["error"] == "companion_personal_key_test_failed"


async def test_tester_sans_cle_ni_cle_enregistree(app: FastAPI, client: AsyncClient) -> None:
    mammouth = await _mammouth(client)
    alice, *_ = await _people(app)
    upstream = _upstream(app, lambda _r: _models("gpt-5"))
    response = await alice.post(f"{KEYS}/{mammouth['id']}/models", json={})
    assert response.status_code == 404
    assert response.json()["error"] == "companion_personal_key_not_found"
    assert upstream.requests == []


async def test_tester_refuse_sur_une_connexion_sans_cles_personnelles(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    claude = await _create(client, "Claude direct", key=CLE_COMMUNE, personal_keys=False)
    alice, *_ = await _people(app)
    upstream = _upstream(app, lambda _r: _models("claude-opus-5-5"))
    response = await alice.post(f"{KEYS}/{claude['id']}/models", json={"key": CLE_ALICE})
    assert response.status_code == 403
    assert response.json()["error"] == "companion_personal_keys_not_allowed"
    # Et jamais la clé commune : la personne ne s'en sert pas pour « Tester ».
    response = await alice.post(f"{KEYS}/{claude['id']}/models", json={})
    assert response.status_code == 403
    assert upstream.requests == []


# --- Permission retirée, adresse changée, connexion supprimée ---------------------------


async def test_permission_retiree_la_cle_ne_sert_plus_puis_ressert(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    alice, alice_id, *_ = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    await _set_personal_keys(client, mammouth, False)

    [line] = await _lines(alice)
    assert line["has_key"] is True
    assert line["state"] == "withdrawn"
    assert await _resolve(app, alice_id, mammouth["id"]) is None
    refused = await _put(alice, mammouth["id"], AUTRE_CLE_ALICE)
    assert refused.status_code == 403
    tested = await alice.post(f"{KEYS}/{mammouth['id']}/models", json={})
    assert tested.status_code == 403
    # Elle reste enregistrée.
    assert len(await _personal_secrets(app)) == 1

    await _set_personal_keys(client, mammouth, True)
    [line] = await _lines(alice)
    assert line["state"] == "active"
    assert await _resolve(app, alice_id, mammouth["id"]) == CLE_ALICE


async def test_permission_retiree_la_personne_peut_supprimer_sa_cle(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    alice, *_ = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    await _set_personal_keys(client, mammouth, False)
    deleted = await alice.delete(f"{KEYS}/{mammouth['id']}")
    assert deleted.status_code == 200, deleted.text
    # Sans permission ni clé : la connexion quitte la section.
    assert deleted.json()["connections"] == []
    assert await _personal_secrets(app) == []


async def test_adresse_changee_la_cle_ne_part_plus_tant_qu_elle_n_est_pas_ressaisie(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    alice, alice_id, *_ = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    moved = await client.put(
        f"{CONNECTIONS}/{mammouth['id']}",
        json={**MAMMOUTH, "label": "Mammouth", "base_url": "https://ailleurs.exemple.fr/v1"},
    )
    assert moved.status_code == 200, moved.text

    [line] = await _lines(alice)
    assert line["state"] == "address_changed"
    assert await _resolve(app, alice_id, mammouth["id"]) is None
    upstream = _upstream(app, lambda _r: _models("gpt-5"))
    tested = await alice.post(f"{KEYS}/{mammouth['id']}/models", json={})
    assert tested.status_code == 404
    assert upstream.requests == []

    await _save(alice, mammouth["id"], CLE_ALICE)
    [line] = await _lines(alice)
    assert line["state"] == "active"
    assert await _resolve(app, alice_id, mammouth["id"]) == CLE_ALICE


async def test_connexion_supprimee_emporte_les_cles_personnelles_qui_la_visaient(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    autre = await _create(
        client, "Passerelle", **{**MAMMOUTH, "base_url": "http://litellm:4000/v1"}
    )
    alice, _, bob, bob_id = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    await _save(bob, mammouth["id"], CLE_BOB)
    await _save(bob, autre["id"], CLE_BOB)
    assert len(await _personal_secrets(app)) == 3

    deleted = await client.delete(f"{CONNECTIONS}/{mammouth['id']}")
    assert deleted.status_code == 200, deleted.text
    [left] = await _personal_secrets(app)
    assert left["owner_id"] == bob_id
    assert await db_fetchval(app, "SELECT count(*) FROM companion_personal_keys") == 1
    assert await _resolve(app, bob_id, autre["id"]) == CLE_BOB


# --- Isolation entre personnes -----------------------------------------------------------


async def test_une_personne_ne_lit_ni_n_utilise_la_cle_d_une_autre(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    alice, alice_id, bob, bob_id = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)

    [line] = await _lines(bob)
    assert line["has_key"] is False
    assert await _resolve(app, bob_id, mammouth["id"]) is None
    upstream = _upstream(app, lambda _r: _models("gpt-5"))
    tested = await bob.post(f"{KEYS}/{mammouth['id']}/models", json={})
    assert tested.status_code == 404
    assert upstream.requests == []
    removed = await bob.delete(f"{KEYS}/{mammouth['id']}")
    assert removed.status_code == 404
    assert await _resolve(app, alice_id, mammouth["id"]) == CLE_ALICE

    # Bob enregistre la sienne : chacun garde la sienne.
    await _save(bob, mammouth["id"], CLE_BOB)
    assert await _resolve(app, alice_id, mammouth["id"]) == CLE_ALICE
    assert await _resolve(app, bob_id, mammouth["id"]) == CLE_BOB


async def test_la_cle_n_apparait_dans_aucune_liste_de_secrets(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    alice, *_ = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    mine = await alice.get("/api/me/secrets")
    assert mine.status_code == 200, mine.text
    assert mine.json()["secrets"] == []
    for usage in ("person", "application"):
        choices = await alice.get("/api/me/secrets/choices", params={"usage": usage})
        assert choices.status_code == 200, choices.text
        assert choices.json()["secrets"] == []
    # L'administrateur des secrets ne la voit pas non plus dans sa liste.
    admin_list = await client.get("/api/secrets")
    assert all(s["category"] != PERSONAL_KEY_CATEGORY for s in admin_list.json()["secrets"])


# --- Journal et audit ---------------------------------------------------------------------


async def test_aucune_cle_dans_le_journal_ni_dans_l_audit(
    app: FastAPI, client: AsyncClient, spy: _LogSpy
) -> None:
    mammouth = await _mammouth(client)
    alice, *_ = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    await _save(alice, mammouth["id"], AUTRE_CLE_ALICE)
    _upstream(app, lambda _r: _models("gpt-5"))
    await alice.post(f"{KEYS}/{mammouth['id']}/models", json={})
    await alice.delete(f"{KEYS}/{mammouth['id']}")
    events = json.dumps(spy.events, default=str)
    assert "companion_personal_key_saved" in events
    assert "companion_personal_key_deleted" in events
    rows = await db_fetch(
        app, "SELECT action, object_type, detail::text AS detail FROM audit_log ORDER BY id"
    )
    personal = [r for r in rows if r["object_type"] == "secret" and "personal" in r["detail"]]
    assert [r["action"] for r in personal][-3:] == ["created", "updated", "deleted"]
    for key in (CLE_ALICE, AUTRE_CLE_ALICE):
        assert key not in events
        assert all(key not in r["detail"] for r in rows)


# --- Fonction lue à l'ouverture d'une session ------------------------------------------


async def test_resolve_personal_key_rend_none_sans_connexion_ni_cle(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    _, alice_id, *_ = await _people(app)
    assert await _resolve(app, alice_id, mammouth["id"]) is None
    assert await _resolve(app, alice_id, str(uuid.uuid4())) is None


async def test_connexions_avec_cle_personnelle_utilisable(
    app: FastAPI, client: AsyncClient
) -> None:
    mammouth = await _mammouth(client)
    autre = await _create(
        client, "Passerelle", **{**MAMMOUTH, "base_url": "http://litellm:4000/v1"}
    )
    alice, alice_id, _, bob_id = await _people(app)
    await _save(alice, mammouth["id"], CLE_ALICE)
    await _save(alice, autre["id"], CLE_ALICE)
    await _set_personal_keys(client, autre, False)
    async with app.state.pool.acquire() as conn:
        assert await db_connections_with_personal_key(conn, alice_id) == frozenset(
            {uuid.UUID(mammouth["id"])}
        )
        assert await db_connections_with_personal_key(conn, bob_id) == frozenset()


# --- Branchement dans le choix de clé du moteur (intégration avec le ticket 9ab86ed6) ----


async def test_moteur_la_cle_personnelle_prime_et_ouvre_une_connexion_sans_cle_commune(
    app: FastAPI, client: AsyncClient
) -> None:
    """Critère du volet : avec les deux clés, la clé personnelle part ; une connexion sans
    clé commune devient utilisable par qui a mis la sienne ; retirer la permission rend la
    main à la clé commune et retire l'autre connexion des choix."""
    await _admin(client)
    anthropic = {"protocol": "anthropic", "personal_keys": True, "models": []}
    commune = await _create(
        client, "Claude direct", **{**anthropic, "key": CLE_COMMUNE,
                                    "base_url": "https://api.anthropic.com"},
    )  # fmt: skip
    perso = await _create(
        client, "Passerelle perso", **{**anthropic, "key": None,
                                       "base_url": "http://litellm:4000"},
    )  # fmt: skip
    alice, alice_id, _, bob_id = await _people(app)
    await _save(alice, commune["id"], CLE_ALICE)
    await _save(alice, perso["id"], CLE_ALICE)

    async def usable(user_id: uuid.UUID) -> dict[str, tuple[bool, str]]:
        async with app.state.pool.acquire() as conn:
            found = await resolve_usable_connections(conn, app.state.crypto, user_id, "anthropic")
            out = {}
            for item in found:
                key = await resolve_connection_key(conn, app.state.crypto, user_id, item.connection)
                assert key is not None
                out[str(item.connection.id)] = (item.personal, key.value.reveal())
            return out

    assert await usable(alice_id) == {
        commune["id"]: (True, CLE_ALICE),
        perso["id"]: (True, CLE_ALICE),
    }
    # Bob n'a rien enregistré : la clé commune, et pas la connexion sans clé commune.
    assert await usable(bob_id) == {commune["id"]: (False, CLE_COMMUNE)}

    await _set_personal_keys(client, commune, False)
    assert (await usable(alice_id))[commune["id"]] == (False, CLE_COMMUNE)
