"""Pages de l'application pour l'agent (Gael, 08/12/2026) : la page que regarde la personne
(`get_current_page`) et l'adresse de la page d'un document (`get_document_url`)."""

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
from ossie_studio.mcp_surface.document_types import DOCUMENT_TYPES
from ossie_studio.mcp_surface.page_links import ROUTES, document_path, page_document
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, make_api_space

KEY = "test-key"
AGENT = "test-agent"

# Types sans page de l'application qui les montre : refus nommé document_page_unknown.
WITHOUT_PAGE = {"carto_graphique", "carto_regles"}


def test_chaque_type_de_document_a_sa_page_ou_est_nomme_sans() -> None:
    names = {d.name for d in DOCUMENT_TYPES}
    routed = {r.document_type for r in ROUTES}
    # Un type ajouté au registre doit dire où il s'affiche.
    assert names - routed == WITHOUT_PAGE
    assert routed <= names


def test_adresse_et_sens_inverse() -> None:
    assert document_path("carto_objet", {"type": "application", "key": "APP CAISSE/1"}) == (
        "/cartographie/objets/application/APP%20CAISSE%2F1"
    )
    assert document_path("contrat_version", {"key": "CTR-A", "version": "v2"}) == "/contrats/CTR-A"
    assert document_path("schema_raw", {"source": "colis 21", "name": "x"}) == (
        "/curation?source=colis+21"
    )
    assert document_path("carto_graphique", {"slug": "x"}) is None
    # La page d'un contrat montre le contrat (pas une de ses versions) ; une liste, rien.
    assert page_document("/contrats/CTR-ESD-PUDO-TO-COLLECT") == {
        "document_type": "contrat",
        "identity": {"key": "CTR-ESD-PUDO-TO-COLLECT"},
    }
    assert page_document("/cartographie/objets/application/APP%20CAISSE%2F1?x=1") == {
        "document_type": "carto_objet",
        "identity": {"type": "application", "key": "APP CAISSE/1"},
    }
    assert page_document("/contrats/domaines/colis-21") is None
    assert page_document("/governance/tags") is None
    assert page_document("/sources") is None


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        await conn.execute(
            "UPDATE git_spaces SET slug = 'carto-pickup' WHERE id = $1",
            uuid.UUID(api_space.space_id),
        )
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=lecture),
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=lecture, user_id=admin_id, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    app.state.settings.public_base_url = "https://carto.example.org"
    return api_space


async def _ok(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, name, args)
    assert not result.is_error, result.content[0].text
    data: dict[str, Any] = result.structured_content
    return data


async def _refusal(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, name, args)
    assert result.is_error
    body: dict[str, Any] = json.loads(result.content[0].text)
    return body


async def test_adresse_d_un_document_pour_un_lien_a_cliquer(app: FastAPI, space: ApiSpace) -> None:
    found = await _ok(
        app,
        AGENT,
        "get_document_url",
        {"space": "carto-pickup", "document_type": "theme", "identity": {"slug": "perimetre"}},
    )
    assert found["path"] == "/themes/perimetre?espace=carto-pickup"
    assert found["url"] == "https://carto.example.org/themes/perimetre?espace=carto-pickup"
    incomplete = await _refusal(
        app,
        AGENT,
        "get_document_url",
        {"space": "carto-pickup", "document_type": "carto_objet", "identity": {"key": "APP-A"}},
    )
    assert (incomplete["error"], incomplete["missing"]) == ("identity_incomplete", ["type"])
    unknown = await _refusal(
        app,
        AGENT,
        "get_document_url",
        {"space": "carto-pickup", "document_type": "carto_regles", "identity": {"slug": "x"}},
    )
    assert unknown["error"] == "document_page_unknown"


async def test_la_page_regardee_vient_du_dernier_message_au_compagnon(
    app: FastAPI, space: ApiSpace
) -> None:
    empty = await _ok(app, AGENT, "get_current_page", {})
    assert empty["page"] is None
    from ossie_studio.mcp_surface.page_links import db_set_page

    async with app.state.pool.acquire() as conn:
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        await db_set_page(
            conn,
            admin_id,
            "/contrats/CTR-ESD-PUDO-TO-COLLECT",
            uuid.UUID(space.space_id),
            {"type": "contrat", "key": "CTR-ESD-PUDO-TO-COLLECT"},
        )
    page = (await _ok(app, AGENT, "get_current_page", {}))["page"]
    assert page["path"] == "/contrats/CTR-ESD-PUDO-TO-COLLECT"
    assert page["url"] == (
        "https://carto.example.org/contrats/CTR-ESD-PUDO-TO-COLLECT?espace=carto-pickup"
    )
    assert page["space"]["slug"] == "carto-pickup"
    assert page["document"] == {
        "document_type": "contrat",
        "identity": {"key": "CTR-ESD-PUDO-TO-COLLECT"},
    }
    assert page["selected"] == {"type": "contrat", "key": "CTR-ESD-PUDO-TO-COLLECT"}
    # Une clé d'API n'a personne derrière : pas de page regardée.
    assert (await call_tool(app, KEY, "get_current_page", {})).is_error
