"""Primitives MCP : schémas complémentaires et versions par URL (ticket docflow 61508122).

Un agent ajoute un schéma (manifeste, type `contrat`) et une version (type
`contrat_schema_version`), puis les relit ; il déclare une version par URL et demande sa
lecture directe (`deposit_contract_from_url`) — une URL protégée est refusée, rien n'est
écrit. Le réseau est remplacé par une doublure."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.url_contract import UrlContract
from ossie_studio.contrats.url_fetch import UrlFetchError
from ossie_studio.mcp_surface import contrat_writes, write_guide
from ossie_studio.mcp_surface.caller import McpCaller
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, draft_write, make_api_space
from tests.test_mcp_document_writes import _draft

AGENT = "agent-schemas"
PRIMITIVES = ["list_documents", "read_document", "write_documents", "deposit_contract_from_url"]
URL = "https://api.exemple.test/v3/api-docs"
_SCHEMA = '{"type": "object", "properties": {"id": {"type": "string"}}}\n'
_OPENAPI = (
    '{"openapi": "3.0.3", "info": {"title": "C", "version": "1.0.0"}, '
    '"paths": {"/c": {"get": {"responses": {"200": {"description": "ok"}}}}}}'
)


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('sch', $1, true) "
            "RETURNING id",
            PRIMITIVES,
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    # Le contrat CTR-COMMANDES et sa v1 (GET /commandes), l'exemple du standard.
    [(_nature, text)] = write_guide.examples("contrat")
    error, body = await _call(
        app, "write_documents", api_space, message="m", documents=yaml.safe_load(text)
    )
    assert not error, body
    return api_space


async def _call(app: FastAPI, tool: str, space: ApiSpace, **args: Any) -> tuple[bool, Any]:
    ids = {"space": space.space_id}
    result = await call_tool(app, AGENT, tool, {**ids, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def _read(app: FastAPI, space: ApiSpace, doc_type: str, identity: dict[str, str]) -> Any:
    error, read = await _call(
        app, "read_document", space, document_type=doc_type, identity=identity, view="draft"
    )
    assert not error, read
    return read


async def _manifest_with(app: FastAPI, space: ApiSpace, schemas: list[dict[str, Any]]) -> Any:
    current = await _read(app, space, "contrat", {"key": "CTR-COMMANDES"})
    content = {**current["content"], "schemas": schemas}
    doc = {"document_type": "contrat", "identity": {"key": "CTR-COMMANDES"}, "content": content}
    return await _call(
        app,
        "write_documents",
        space,
        message="m",
        documents=[{**doc, "version": current["version"]}],
    )


_DECLARED = {"cle": "commande-creee", "nom": "Commande créée", "operation": "GET /commandes",
             "format": "json-schema"}  # fmt: skip


async def test_ajouter_un_schema_et_une_version_puis_les_relire(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 1 : rangé comme à l'écran (`schemas/<clé>/<version>.json`), relu à l'identique."""
    error, body = await _manifest_with(app, space, [_DECLARED])
    assert not error, body
    identity = {"key": "CTR-COMMANDES", "schema": "commande-creee", "version": "1.0"}
    doc = {"document_type": "contrat_schema_version", "identity": identity, "content": _SCHEMA}
    error, body = await _call(app, "write_documents", space, message="m", documents=[doc])
    assert not error, body
    path = "contrats/ventes.ctr-commandes.commande-creee.1.0.schema.json"
    assert (await _draft(app, space, path)) == _SCHEMA.encode()
    assert (await _read(app, space, "contrat_schema_version", identity))["content"] == _SCHEMA
    manifest = (await _read(app, space, "contrat", {"key": "CTR-COMMANDES"}))["content"]
    assert manifest["schemas"] == [
        {
            **_DECLARED,
            "versions": [{"version": "1.0", "fichier": "schemas/commande-creee/1.0.json"}],
        }
    ]
    error, listed = await _call(
        app, "list_documents", space, document_type="contrat_schema_version", view="draft"
    )
    assert not error and [i["identity"] for i in listed["documents"]] == [identity]


async def test_listes_de_l_agent_masquent_identifiant_et_jeton_sans_reecrire_git(
    app: FastAPI, space: ApiSpace
) -> None:
    """Décision de Gael (ticket 3ca21178) : les listes `contrat_version` et
    `contrat_schema_version` rendent l'URL sans identifiant ni valeur de paramètre qui
    ressemble à un jeton, comme l'écran ; le manifeste (Git) n'est pas réécrit."""
    error, body = await _manifest_with(app, space, [_DECLARED])
    assert not error, body
    identity = {"key": "CTR-COMMANDES", "schema": "commande-creee", "version": "1.0"}
    doc = {"document_type": "contrat_schema_version", "identity": identity, "content": _SCHEMA}
    error, body = await _call(app, "write_documents", space, message="m", documents=[doc])
    assert not error, body
    # URL écrite à la main dans le manifeste (le dépôt refuse l'identifiant).
    path = "contrats/ventes.ctr-commandes.contrat.yaml"
    raw = await _draft(app, space, path)
    assert raw is not None
    manifest = yaml.safe_load(raw)
    secret_url = "https://jean:mdp@portail.exemple.test/openapi.yaml?v=2&access_token=t0k3n"
    manifest["versions"][0]["url"] = secret_url
    manifest["schemas"][0]["versions"][0]["url"] = secret_url
    await draft_write(app, space, path, manifest)
    shown = "https://***@portail.exemple.test/openapi.yaml?v=2&access_token=***"
    for doc_type in ("contrat_version", "contrat_schema_version"):
        error, listed = await _call(app, "list_documents", space, document_type=doc_type,
                                    view="draft")  # fmt: skip
        assert not error, listed
        urls = [i["url"] for i in listed["documents"] if "url" in i]
        assert urls == [shown], (doc_type, urls)
    kept = await _draft(app, space, path)
    assert kept is not None and secret_url in kept.decode("utf-8")


async def test_schema_sur_une_operation_absente_refuse(app: FastAPI, space: ApiSpace) -> None:
    error, body = await _manifest_with(app, space, [{**_DECLARED, "operation": "POST /ailleurs"}])
    assert error and "contract_schema_operation_unknown" in json.dumps(body)


async def test_json_schema_invalide_refuse(app: FastAPI, space: ApiSpace) -> None:
    await _manifest_with(app, space, [_DECLARED])
    identity = {"key": "CTR-COMMANDES", "schema": "commande-creee", "version": "1.0"}
    doc = {
        "document_type": "contrat_schema_version",
        "identity": identity,
        "content": '{"type": 3}',
    }
    error, body = await _call(app, "write_documents", space, message="m", documents=[doc])
    assert error and "contract_schema_content_invalid" in json.dumps(body)


async def test_version_par_url_protegee_refusee_rien_n_est_ecrit(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 2 : l'erreur dit que le contrat est protégé."""

    async def protected(url: str, max_bytes: int) -> UrlContract:
        raise UrlFetchError("contract_url_protected", url)

    monkeypatch.setattr(contrat_writes, "read_contract_url", protected)
    error, body = await _call(
        app, "deposit_contract_from_url", space, contrat="CTR-COMMANDES", version="v2", url=URL
    )
    assert error and body["error"] == "contract_url_protected", body
    assert (await _draft(app, space, "contrats/ventes.ctr-commandes.v2.version.json")) is None


async def test_version_par_url_lue_directement(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def public(url: str, max_bytes: int) -> UrlContract:
        return UrlContract(url, "contrat.json", _OPENAPI.encode())

    monkeypatch.setattr(contrat_writes, "read_contract_url", public)
    error, body = await _call(
        app, "deposit_contract_from_url", space, contrat="CTR-COMMANDES", version="v2", url=URL
    )
    assert not error, body
    # Le JSON lu à l'URL est rangé en YAML (08/12/2026), même document.
    stored = await _draft(app, space, "contrats/ventes.ctr-commandes.v2.version.yaml")
    assert stored is not None and yaml.safe_load(stored) == json.loads(_OPENAPI)
    manifest = (await _read(app, space, "contrat", {"key": "CTR-COMMANDES"}))["content"]
    [_v1, v2] = manifest["versions"]
    assert (v2["url"], v2["fichier"]) == (URL, "versions/v2.yaml") and v2["recupere_le"]
    error, listed = await _call(
        app, "list_documents", space, document_type="contrat_version", view="draft"
    )
    by_name = {i["identity"]["version"]: i for i in listed["documents"]}
    assert by_name["v2"]["url"] == URL
