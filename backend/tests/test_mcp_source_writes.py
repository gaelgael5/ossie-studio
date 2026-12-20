"""Sources par l'agent (epic « Primitives MCP d'écriture », ticket 3) : déclarer,
modifier, supprimer, collecter — mêmes contrôles que l'écran (le dépôt de contrats est
dans l'espace Contrats, `tests/test_mcp_contrats.py`),
dans le brouillon de la personne ; jamais pour une clé d'API."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from tests.fake_forge import GOOD_TOKEN
from tests.mcp_helpers import call_tool, mcp_client, tool_names
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

AGENT = "agent-sources"
KEY = "cle-sources"
WRITES = [
    "declare_source",
    "update_source",
    "delete_source",
    "collect_source",
    "deposit_contract",
    "remove_contract",
]

CONTRACT = """
openapi: 3.0.3
info:
  title: API boutique
  version: 1.0.0
paths:
  /commandes:
    post:
      requestBody:
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/Commande'
      responses:
        '200':
          description: ok
components:
  schemas:
    Commande:
      type: object
      properties:
        note:
          type: string
        ligne:
          $ref: '#/components/schemas/Ligne'
    Ligne:
      type: object
"""

GIT_SOURCE = {
    "slug": "api",
    "label": "API",
    "type": "git",
    "connection": "github",
    "parameters": {"repository": "o/r", "branch": "main", "parsers": ["markdown"]},
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Espace vide (connexion GitHub « github » vers la fausse forge). Un agent
    connecté pour l'administrateur et une clé, avec un profil « Sources »
    (toutes les lectures + les écritures des sources)."""
    api_space = await make_api_space(client, app, tmp_path)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('Sources', $1, true) "
            "RETURNING id",
            WRITES,
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    callers = {
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
        ),
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=profile, issuer_id=admin_id),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


def _branch(space: ApiSpace, **extra: Any) -> dict[str, Any]:
    return {"space": space.space_id, **extra}


async def _ok(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, name, args)
    assert not result.is_error, result.content[0].text
    data: dict[str, Any] = result.structured_content
    return data


async def _refusal(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, name, args)
    assert result.is_error
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


def _contracts(space: ApiSpace) -> dict[str, Any]:
    return _branch(space, view="draft", document_type="contrat", identity={"source": "boutique"})


async def _sources(app: FastAPI, space: ApiSpace, view: str = "draft") -> dict[str, Any]:
    args = _branch(space, view=view, document_type="source")
    listed = await _ok(app, AGENT, "list_documents", args)
    return {s["identity"]["source"]: s for s in listed["documents"]}


# --- Déclarer, modifier, supprimer ----------------------------------------------------


async def test_declarer_modifier_supprimer_une_source_git(app: FastAPI, space: ApiSpace) -> None:
    declared = await _ok(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    assert declared["source"]["slug"] == "api" and declared["source"]["type"] == "git"
    assert declared["changed_paths"] == ["sources/api/manifest.yaml"]
    draft = await _sources(app, space)
    assert draft["api"]["unpublished_changes"] == 1
    assert "api" not in await _sources(app, space, view="")

    updated = await _ok(
        app,
        AGENT,
        "update_source",
        _branch(
            space,
            source="api",
            label="API commandes",
            connection="github",
            parameters={**GIT_SOURCE["parameters"], "branch": "develop"},
        ),
    )
    assert updated["source"]["label"] == "API commandes"
    assert (await _sources(app, space))["api"]["parameters"]["branch"] == "develop"

    # Un index de collecte existe pour la source : il part avec elle, comme à l'écran.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO scan_files (space_id, source_slug, path, crc, statut) "
            "VALUES ($1, 'api', 'README.md', 'x', 'ok')",
            uuid.UUID(space.space_id),
        )
    deleted = await _ok(app, AGENT, "delete_source", _branch(space, source="api"))
    assert deleted["changed_paths"] == ["sources/api/manifest.yaml"]
    assert "api" not in await _sources(app, space)
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM scan_files WHERE source_slug = 'api'") == 0
    again = await _refusal(app, AGENT, "delete_source", _branch(space, source="api"))
    assert again["error"] == "source_not_found"


async def test_regle_de_nommage_des_contrats_par_l_agent(app: FastAPI, space: ApiSpace) -> None:
    """Ticket 02db8d37 : « l'outil d'écriture d'une source accepte la règle »."""
    rule = {"template": "BOUTIQUE {titre}", "remove_words": ["Controller"]}
    declared = await _ok(
        app, AGENT, "declare_source", _branch(space, **GIT_SOURCE, contract_naming=rule)
    )
    assert declared["source"]["contract_naming"] == rule
    update = _branch(
        space, source="api", label="API", connection="github", parameters=GIT_SOURCE["parameters"]
    )
    # Omise : gardée.
    kept = await _ok(app, AGENT, "update_source", update)
    assert kept["source"]["contract_naming"] == rule
    refused = await _refusal(
        app, AGENT, "update_source", {**update, "contract_naming": {"template": "{titre"}}
    )
    assert refused["error"] == "contract_naming_template_invalid"
    assert "{titre" in json.dumps(refused)
    # Gabarit de clé facultatif (ticket 9b83d39f) : accepté, et vérifié comme le gabarit.
    keyed = {**rule, "key_template": "{dossier:1}-{titre}"}
    changed = await _ok(app, AGENT, "update_source", {**update, "contract_naming": keyed})
    assert changed["source"]["contract_naming"] == keyed
    bad_key = {**rule, "key_template": "{cle}"}
    refused_key = await _refusal(
        app, AGENT, "update_source", {**update, "contract_naming": bad_key}
    )
    assert refused_key["error"] == "contract_naming_template_invalid"
    assert "{cle}" in json.dumps(refused_key)


async def test_prereglage_de_nommage_par_l_agent(app: FastAPI, space: ApiSpace) -> None:
    """Ticket 369cfbd2 : « MCP : lecture des préréglages, et choix d'un préréglage par
    l'outil d'écriture d'une source »."""
    created = await space.client.put(
        f"{space.base}/contract-naming-presets/controleurs",
        params={"create": "true"},
        json={"label": "Contrôleurs", "template": "{titre}", "remove_words": ["Controller"]},
    )
    assert created.status_code == 200, created.text
    unknown = await _refusal(
        app,
        AGENT,
        "declare_source",
        _branch(space, **GIT_SOURCE, contract_naming={"preset": "inconnu"}),
    )
    assert unknown["error"] == "contract_naming_preset_unknown"
    declared = await _ok(
        app,
        AGENT,
        "declare_source",
        _branch(space, **GIT_SOURCE, contract_naming={"preset": "controleurs"}),
    )
    assert declared["source"]["contract_naming"] == {"preset": "controleurs"}
    listed = await _ok(app, AGENT, "list_contract_naming_presets", _branch(space, view="draft"))
    assert listed["presets"] == [
        {
            "slug": "controleurs",
            "path": "sources/controleurs.naming.yaml",
            "label": "Contrôleurs",
            "template": "{titre}",
            "remove_words": ["Controller"],
            "errors": [],
            "used_by": ["api"],
        }
    ]


async def _source_traces(app: FastAPI, space: ApiSpace) -> tuple[int, int]:
    """Index de collecte et surveillance de la source `api` : (lignes, flux)."""
    async with app.state.pool.acquire() as conn:
        scans: int = await conn.fetchval(
            "SELECT count(*) FROM scan_files WHERE space_id = $1 AND source_slug = 'api'",
            uuid.UUID(space.space_id),
        )
        watches: int = await conn.fetchval(
            "SELECT count(*) FROM branch_watches WHERE space_id = $1 AND source_slug = 'api'",
            uuid.UUID(space.space_id),
        )
    return scans, watches


async def _index_and_watch(app: FastAPI, space: ApiSpace) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO scan_files (space_id, source_slug, path, crc, statut) "
            "VALUES ($1, 'api', 'README.md', 'x', 'ok')",
            uuid.UUID(space.space_id),
        )
        await conn.execute(
            "INSERT INTO branch_watches (space_id, kind, source_slug) VALUES ($1, 'source', 'api')",
            uuid.UUID(space.space_id),
        )


async def test_supprimer_une_source_publiee_garde_index_et_surveillance(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 2c4cb4b8 : la suppression n'est qu'un brouillon ; la surveillance, partagée
    par la branche, attend sa publication — comme à l'écran. Le code descendu part tout de
    suite (ticket 1e5b3664), et l'index de collecte avec le raw qu'il décrit : il est par
    espace depuis la décision de Gael (ticket e59f8a26)."""
    removed: list[str] = []

    async def remove(_space_id: uuid.UUID, slug: str) -> None:
        removed.append(slug)

    monkeypatch.setattr(app.state.source_downloader, "remove", remove)
    manifest = SourceManifest(
        slug="api",
        label="API",
        type="git",
        connection="github",
        parameters=dict(GIT_SOURCE["parameters"]),  # type: ignore[arg-type]
    )
    forge_edit(space, {"sources/api/manifest.yaml": dump_manifest(manifest)})
    await _index_and_watch(app, space)
    deleted = await _ok(app, AGENT, "delete_source", _branch(space, source="api"))
    assert deleted["changed_paths"] == ["sources/api/manifest.yaml"]
    assert "api" not in await _sources(app, space)
    assert "api" in await _sources(app, space, view="")
    assert await _source_traces(app, space) == (0, 1)
    assert removed == ["api"]


async def test_supprimer_une_source_jamais_publiee_nettoie_tout_de_suite(
    app: FastAPI, space: ApiSpace
) -> None:
    await _ok(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    await _index_and_watch(app, space)
    await _ok(app, AGENT, "delete_source", _branch(space, source="api"))
    assert await _source_traces(app, space) == (0, 0)
    # Source inconnue ou slug invalide : refus nommé, rien d'autre n'est touché.
    await _index_and_watch(app, space)
    for slug in ("api", "../api"):
        refused = await _refusal(app, AGENT, "delete_source", _branch(space, source=slug))
        assert refused["error"] == "source_not_found"
    assert await _source_traces(app, space) == (1, 1)


async def test_memes_refus_que_l_ecran_sans_ecriture(app: FastAPI, space: ApiSpace) -> None:
    cases = [
        ({"type": "fax"}, {"error": "invalid_request", "fields": ["type_unknown"]}),
        ({"slug": "Pas Un Slug"}, {"error": "invalid_request", "fields": ["slug_invalid"]}),
        # Connexion inconnue : le même refus que l'écran, une connexion hors de l'espace
        # (ticket d6c0e8f2).
        (
            {"connection": "inconnue"},
            {"error": "source_connection_not_in_space", "connection": "inconnue"},
        ),
        (
            {"parameters": {**GIT_SOURCE["parameters"], "branch": "nulle-part"}},
            {"error": "invalid_request", "fields": ["branch_not_found"]},
        ),
        (
            {"parameters": {**GIT_SOURCE["parameters"], "parsers": ["cobol"]}},
            {"error": "parseur_unknown", "id": "cobol"},
        ),
    ]
    for override, expected in cases:
        refused = await _refusal(
            app, AGENT, "declare_source", _branch(space, **{**GIT_SOURCE, **override})
        )
        assert refused == expected, override
    assert await _sources(app, space) == {}

    await _ok(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    taken = await _refusal(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    assert taken == {"error": "source_slug_taken", "slug": "api"}
    unknown = await _refusal(
        app, AGENT, "update_source", _branch(space, source="absente", label="x")
    )
    assert unknown["error"] == "source_not_found"


async def test_declarer_une_source_collectee_ailleurs_avec_d_autres_reglages_refuse(
    app: FastAPI, space: ApiSpace
) -> None:
    """Décision de Gael (ticket e59f8a26) : la même règle que l'écran, par la même
    fonction. Le raw de `api` a été collecté dans l'espace (depuis une autre branche) avec
    d'autres réglages : refus nommé, rien n'est écrit ; mêmes réglages : déclarée."""
    from ossie_studio.sources.raw_store import CollectionInfo, db_store_collection

    declared = await _ok(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    params = declared["source"]["parameters"]  # tels que le service les normalise
    await _ok(app, AGENT, "delete_source", _branch(space, source="api"))
    async with app.state.pool.acquire() as conn:
        await db_store_collection(
            conn,
            uuid.UUID(space.space_id),
            "api",
            before={},
            after={"a.schema.yaml": "title: A\n"},
            info=CollectionInfo(
                branch_slug="work/autre",
                source_type="git",
                source_connection="github",
                source_parameters={**params, "repository": "o/autre"},
            ),
        )
    refused = await _refusal(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    assert refused == {
        "error": "source_collected_with_other_settings",
        "slug": "api",
        "fields": "parameters.repository",
    }
    assert await _sources(app, space) == {}
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE raw_collections SET source_parameters = $2 "
            "WHERE space_id = $1 AND source_slug = 'api'",
            uuid.UUID(space.space_id),
            params,
        )
    again = await _ok(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    assert again["source"]["slug"] == "api"


# --- Collecte -----------------------------------------------------------------------------


async def test_collecte_d_une_source_inconnue(app: FastAPI, space: ApiSpace) -> None:
    refused = await _refusal(app, AGENT, "collect_source", _branch(space, source="absente"))
    assert refused["error"] == "source_not_found"
    idle = await _ok(app, AGENT, "get_collect_status", _branch(space, source="absente"))
    assert idle["state"] == "idle"


# --- Droits, clés, annotations, secrets -----------------------------------------------


async def test_jamais_pour_une_cle_et_bornee_par_les_capacites(
    app: FastAPI, space: ApiSpace
) -> None:
    key_tools = set(await tool_names(app, KEY))
    assert not (set(WRITES) | {"get_collect_status"}) & key_tools
    assert "list_documents" in key_tools  # simple lecture
    assert (await _refusal(app, KEY, "declare_source", _branch(space, **GIT_SOURCE)))[
        "error"
    ] == "primitive_forbidden"

    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ('ana@example.org', 'user') RETURNING id"
        )
        base = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('ana', '{spaces:read,sources:read,sources:declare}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, base)
        profile = await conn.fetchval("SELECT id FROM agent_profiles WHERE name = 'Sources'")
    ana = McpCaller(kind="oauth", ref="a", agent_profile_id=profile, user_id=user_id)

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return ana if token == "ana" else None

    app.state.mcp_resolvers.append(resolver)
    tools = set(await tool_names(app, "ana"))
    # sources:declare oui, sources:collect non.
    assert "declare_source" in tools and "collect_source" not in tools
    refused = await _refusal(app, "ana", "collect_source", _branch(space, source="api"))
    assert refused["error"] == "primitive_forbidden"


async def test_annotations_et_aucun_secret(
    app: FastAPI, space: ApiSpace, capsys: pytest.CaptureFixture[str]
) -> None:
    async with mcp_client(app, AGENT) as client:
        tools = {t.name: t.annotations for t in (await client.list_tools()).tools}
    assert tools["delete_source"].destructive_hint is True
    assert tools["remove_contract"].destructive_hint is True
    assert tools["declare_source"].destructive_hint is False
    assert tools["update_source"].idempotent_hint is True
    assert tools["list_documents"].read_only_hint is True

    capsys.readouterr()
    declared = await _ok(app, AGENT, "declare_source", _branch(space, **GIT_SOURCE))
    out = capsys.readouterr().out
    assert GOOD_TOKEN not in json.dumps(declared) and GOOD_TOKEN not in out
