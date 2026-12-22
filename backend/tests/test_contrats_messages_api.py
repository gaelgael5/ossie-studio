"""Fiche d'un contrat de messages (MOM, ticket docflow 49e90b62) côté serveur : créer,
écrire canal par canal et message par message dans le brouillon, relire, refus, versions
figées, lecture seule sans `contrats:write`, primitives MCP.

L'exemple est inventé : une boutique en ligne qui publie ses commandes et ses expéditions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from ossie_studio.mcp_surface.caller import McpCaller
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as

KEY = "CTR-BOUTIQUE"
SCHEMA_JSON = '{\n  "type": "object",\n  "properties": {"numero": {"type": "string"}}\n}\n'
SCHEMA_YAML = "type: object\nproperties:\n  numero:\n    type: string\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    created = await sp.client.post(
        f"{sp.base}/contrats",
        json={"key": KEY, "name": "Boutique en ligne", "format": "messages", "domain": "Boutique"},
    )
    assert created.status_code == 201, created.text
    return sp


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats/{KEY}/messages/versions{rest}"


def _ok(response: Response, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def _refused(response: Response, status: int, code: str) -> dict[str, Any]:
    assert (response.status_code, response.json().get("error")) == (status, code), response.text
    body: dict[str, Any] = response.json()
    return body


async def _version(space: ApiSpace, name: str = "v1", technology: str = "kafka") -> dict[str, Any]:
    body = {"name": name, "technology": technology}
    return _ok(await space.client.post(_url(space), json=body), 201)


async def _channel(space: ApiSpace, name: str, topic: str, version: str = "v1") -> Response:
    body = {
        "channel": {
            "name": name,
            "description": "",
            "envelope": {
                "topic": topic,
                "key": "Numéro de la commande",
                "headers": [{"name": "correlation-id", "required": True}],
            },
        }
    }
    return await space.client.put(_url(space, f"/{version}/canaux"), json=body)


async def _message(
    space: ApiSpace, channel: str, name: str, schema: str, version: str = "v1", previous: str = ""
) -> Response:
    body = {
        "channel": channel,
        "message": {
            "name": name,
            "description": "",
            "payload": {"format": "json-schema", "schema": schema},
        },
        "previous": previous,
    }
    return await space.client.put(_url(space, f"/{version}/canaux/messages"), json=body)


async def test_creer_kafka_deux_canaux_et_relire(space: ApiSpace) -> None:
    """Critère 1 : Kafka, deux canaux, un message par canal avec un schéma collé ; tout est
    là après rechargement."""
    written = await _version(space)
    assert written["messages"]["spec"] == {"technology": "kafka", "channels": []}
    _ok(await _channel(space, "commandes.passees", "boutique.commandes"))
    _ok(await _channel(space, "expeditions", "boutique.expeditions"))
    _ok(await _message(space, "commandes.passees", "CommandePassee", SCHEMA_JSON))
    last = _ok(await _message(space, "expeditions", "ExpeditionPartie", SCHEMA_YAML))
    assert last["technology"] == "kafka" and last["format"] == "messages"

    shown = _ok(await space.client.get(_url(space, "/v1")))
    spec = shown["spec"]
    assert [c["name"] for c in spec["channels"]] == ["commandes.passees", "expeditions"]
    first = spec["channels"][0]
    assert first["envelope"]["topic"] == "boutique.commandes"
    assert first["envelope"]["headers"] == [{"name": "correlation-id", "required": True}]
    payload = first["messages"][0]["payload"]
    assert payload["schema"] == SCHEMA_JSON
    assert payload["document"] == {"type": "object", "properties": {"numero": {"type": "string"}}}
    # Collé en JSON ou en YAML, le même schéma se lit au même objet (critère 4).
    assert spec["channels"][1]["messages"][0]["payload"]["document"] == payload["document"]
    assert shown["problems"] == [] and shown["frozen"] is False

    listed = _ok(await space.client.get(f"{space.base}/contrats"))
    card = next(c for c in listed["contracts"] if c["key"] == KEY)
    assert (card["format"], card["technology"], card["versions_written"]) == (
        "messages",
        "kafka",
        1,
    )
    draft = (await space.client.get(f"{space.base}/draft")).json()
    paths = {o["path"] for o in draft["objects"]}
    assert "contrats/boutique.ctr-boutique.v1.messages.yaml" in paths


@pytest.mark.parametrize(
    ("schema", "code"),
    [
        ("type: object\n  properties: [", "contract_messages_schema_unreadable"),
        ("- numero\n- montant\n", "contract_messages_schema_not_object"),
    ],
)
async def test_un_schema_colle_invalide_est_refuse(space: ApiSpace, schema: str, code: str) -> None:
    """Critère 3 : refusé, rien n'est écrit."""
    await _version(space)
    _ok(await _channel(space, "commandes", "boutique.commandes"))
    refused = _refused(await _message(space, "commandes", "CommandePassee", schema), 422, code)
    assert "CommandePassee" in refused["error_args"]["detail"]
    shown = _ok(await space.client.get(_url(space, "/v1")))
    assert shown["spec"]["channels"][0]["messages"] == []


async def test_sans_canal_la_fiche_le_signale(space: ApiSpace) -> None:
    await _version(space)
    shown = _ok(await space.client.get(_url(space, "/v1")))
    assert [(p["code"], p["where"]) for p in shown["problems"]] == [
        ("contract_messages_no_channel", "channels")
    ]
    # Sur la fiche du contrat aussi, comme les problèmes d'un contrat de fichiers.
    detail = _ok(await space.client.get(f"{space.base}/contrats/{KEY}"))
    assert [p["code"] for p in detail["problems"]] == ["contract_messages_no_channel"]


async def test_une_ancienne_version_est_figee(space: ApiSpace) -> None:
    """Critère 5 : écriture sur une ancienne version refusée par le serveur ; la nouvelle
    version part de la précédente."""
    await _version(space)
    _ok(await _channel(space, "commandes", "boutique.commandes"))
    created = _ok(await space.client.post(_url(space), json={"name": "v2"}), 201)
    assert created["messages"]["spec"]["channels"][0]["name"] == "commandes"
    assert _ok(await space.client.get(_url(space, "/v1")))["frozen"] is True
    for response in (
        await _channel(space, "autre", "boutique.autre"),
        await _message(space, "commandes", "M", SCHEMA_JSON),
        await space.client.put(_url(space, "/v1/note"), json={"note": "N"}),
        await space.client.put(_url(space, "/v1/technologie"), json={"technology": "mqtt"}),
        await space.client.delete(_url(space, "/v1/canaux"), params={"channel": "commandes"}),
    ):
        _refused(response, 409, "contract_version_frozen")
    _ok(await _channel(space, "autre", "boutique.autre", version="v2"))


async def test_changer_de_technologie(space: ApiSpace) -> None:
    await _version(space)
    _ok(await _channel(space, "commandes", "boutique.commandes"))
    changed = _ok(
        await space.client.put(_url(space, "/v1/technologie"), json={"technology": "mqtt"})
    )
    envelope = changed["messages"]["spec"]["channels"][0]["envelope"]
    # MQTT garde le sujet, pas la clé Kafka ni les en-têtes.
    assert envelope == {"topic": "boutique.commandes"}
    _refused(
        await space.client.put(_url(space, "/v1/technologie"), json={"technology": "ibm"}),
        422,
        "contract_messages_technology_unknown",
    )


async def test_les_contrats_de_fichiers_ne_passent_pas_par_ces_adresses(space: ApiSpace) -> None:
    created = await space.client.post(
        f"{space.base}/contrats",
        json={
            "key": "CTR-FICHIERS",
            "name": "Fichiers",
            "format": "fichiers",
            "domain": "Boutique",
        },
    )
    assert created.status_code == 201, created.text
    _refused(
        await space.client.post(
            f"{space.base}/contrats/CTR-FICHIERS/messages/versions",
            json={"name": "v1", "technology": "kafka"},
        ),
        422,
        "contract_messages_format_required",
    )
    # Et un contrat de messages ne s'écrit pas par celles des contrats de fichiers.
    _refused(
        await space.client.post(f"{space.base}/contrats/{KEY}/versions", json={"name": "v1"}),
        422,
        "contract_files_format_required",
    )


_MANIFEST = """cle: CTR-PUBLIE
nom: Publié
format: messages
versions:
- version: v1
  contenu: messages/v1.yaml
"""
_CONTENT = """technology: mqtt
channels:
- name: capteurs
  envelope:
    topic: entrepot/+/temperature
    qos: 1
  messages:
  - name: Mesure
    payload:
      format: json-schema
      schema: |
        type: object
"""


async def test_lecture_seule_sans_contrats_write(app: FastAPI, space: ApiSpace) -> None:
    """Critère : sans `contrats:write` rien ne s'écrit ; la lecture reste possible."""
    forge_edit(
        space,
        {
            "contrats/boutique.ctr-publie.contrat.yaml": _MANIFEST,
            "contrats/boutique.ctr-publie.v1.messages.yaml": _CONTENT,
        },
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    base = f"{space.base}/contrats/CTR-PUBLIE/messages/versions"
    try:
        shown = _ok(await reader.get(f"{base}/v1"))
        assert shown["spec"]["channels"][0]["envelope"] == {
            "topic": "entrepot/+/temperature",
            "qos": 1,
        }
        assert shown["problems"] == []
        for response in (
            await reader.post(base, json={"name": "v2"}),
            await reader.put(f"{base}/v1/note", json={"note": "N"}),
            await reader.put(f"{base}/v1/technologie", json={"technology": "kafka"}),
            await reader.put(f"{base}/v1/canaux", json={"channel": {"name": "x"}}),
            await reader.delete(f"{base}/v1/canaux", params={"channel": "capteurs"}),
            await reader.put(
                f"{base}/v1/canaux/messages", json={"channel": "capteurs", "message": {"name": "M"}}
            ),
            await reader.delete(
                f"{base}/v1/canaux/messages", params={"channel": "capteurs", "message": "Mesure"}
            ),
        ):
            assert response.status_code == 403, response.text
    finally:
        await reader.aclose()


async def test_ni_pdf_ni_lien_public(space: ApiSpace) -> None:
    """Ticket bd6228f5 : un contrat de messages n'a pas de PDF, voulu ainsi (`WITHOUT_PDF`,
    reporté par le ticket 49e90b62) ; la fiche ne propose pas la diffusion, et une demande
    directe est refusée en le nommant."""
    forge_edit(
        space,
        {
            "contrats/boutique.ctr-publie.contrat.yaml": _MANIFEST,
            "contrats/boutique.ctr-publie.v1.messages.yaml": _CONTENT,
        },
    )
    base = f"{space.base}/contrats/CTR-PUBLIE"
    assert _ok(await space.client.get(base))["shareable"] is False
    _refused(await space.client.get(f"{base}/versions/v1/pdf"), 422, "contract_pdf_unsupported")
    _refused(await space.client.post(f"{base}/diffusion"), 422, "contract_share_unsupported")


# --- Primitives MCP ---------------------------------------------------------------------------

AGENT = "agent-messages"


@pytest.fixture
async def mcp_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace où un agent écrit les contrats de messages (même harnais que les contrats
    de fichiers, `test_mcp_contrats_files`)."""
    api_space = await make_api_space(client, app, tmp_path)
    primitives = [
        "read_document",
        "write_documents",
        "create_messages_contract_version",
        "write_messages_contract",
        "remove_messages_contract_channels",
    ]
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('mom', $1, true) "
            "RETURNING id",
            primitives,
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="m", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    manifest = {"domaine": "Boutique", "cle": KEY, "nom": "Boutique", "format": "messages"}
    doc = {"document_type": "contrat", "identity": {"key": KEY}, "content": manifest}
    error, body = await _call(app, "write_documents", api_space, message="m", documents=[doc])
    assert not error, body
    return api_space


async def _call(app: FastAPI, tool: str, space: ApiSpace, **args: Any) -> tuple[bool, Any]:
    result = await call_tool(app, AGENT, tool, {"space": space.space_id, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def test_primitives_mcp(app: FastAPI, mcp_space: ApiSpace) -> None:
    """Critère MCP : les outils qui écrivent les contrats de fichiers ont leurs pendants
    pour ce format ; même contrôle des schémas, relecture par read_document."""
    space = mcp_space
    error, body = await _call(
        app,
        "create_messages_contract_version",
        space,
        contrat=KEY,
        version="v1",
        technology="rabbitmq",
    )
    assert not error, body
    channel = {
        "name": "commandes",
        "envelope": {
            "exchange": "boutique",
            "exchange_type": "topic",
            "routing_key": "commande.*",
            "queue": "logistique",
        },
        "messages": [{"name": "CommandePassee", "payload": {"schema": SCHEMA_YAML}}],
    }
    error, body = await _call(
        app,
        "write_messages_contract",
        space,
        contrat=KEY,
        version="v1",
        channels=[channel],
        note="Première version",
    )
    assert not error, body
    assert body["written"] == ["commandes"] and body["problems"] == []
    # Rejouer le même appel ne change rien.
    error, again = await _call(
        app,
        "write_messages_contract",
        space,
        contrat=KEY,
        version="v1",
        channels=[channel],
        note="Première version",
    )
    assert not error and again["problems"] == [], again
    bad = {**channel, "messages": [{"name": "M", "payload": {"schema": "[1, 2]"}}]}
    error, body = await _call(
        app, "write_messages_contract", space, contrat=KEY, version="v1", channels=[bad]
    )
    assert error and body["error"] == "contract_messages_schema_not_object", body
    assert body["message"]
    error, read = await _call(
        app,
        "read_document",
        space,
        document_type="contrat_version",
        identity={"key": KEY, "version": "v1"},
        view="draft",
    )
    assert not error, read
    content = read["content"]
    assert content["technology"] == "rabbitmq"
    assert content["channels"][0]["envelope"]["exchange_type"] == "topic"
    assert content["channels"][0]["messages"][0]["payload"]["schema"] == SCHEMA_YAML
    error, body = await _call(
        app,
        "remove_messages_contract_channels",
        space,
        contrat=KEY,
        version="v1",
        channels=["commandes"],
    )
    assert not error, body
    assert [p["code"] for p in body["problems"]] == ["contract_messages_no_channel"]
