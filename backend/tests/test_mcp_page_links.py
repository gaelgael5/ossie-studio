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

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.document_types import DOCUMENT_TYPES
from ossie_studio.mcp_surface.page_links import ROUTES, document_path, page_document
from tests.mcp_helpers import call_tool
from tests.space_connection_helpers import insert_space
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_companions import FakeRuntime, _accept, _events, _ready

MESSAGES = f"/api/companions/{GITHUB_COPILOT}/messages"
KEY = "test-key"
AGENT = "test-agent"

# Types sans page de l'application qui les montre : refus nommé document_page_unknown.
# Un fichier du code d'une source (`fichier_source`) n'est montré par aucune page : la page
# de la source ne l'affiche pas, un lien vers elle tromperait (ticket bd6228f5).
WITHOUT_PAGE = {"carto_graphique", "carto_regles", "fichier_source"}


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
    assert document_path("schema_raw", {"source": "shop backend", "name": "x"}) == (
        "/curation?source=shop+backend"
    )
    assert document_path("carto_graphique", {"slug": "x"}) is None
    assert document_path("fichier_source", {"source": "shop backend", "path": "a.py"}) is None
    # La page d'un contrat montre le contrat (pas une de ses versions) ; une liste, rien.
    assert page_document("/contrats/CTR-SHOP-TO-STOCK") == {
        "document_type": "contrat",
        "identity": {"key": "CTR-SHOP-TO-STOCK"},
    }
    assert page_document("/cartographie/objets/application/APP%20CAISSE%2F1?x=1") == {
        "document_type": "carto_objet",
        "identity": {"type": "application", "key": "APP CAISSE/1"},
    }
    assert page_document("/contrats/domaines/shop-backend") is None
    assert page_document("/governance/tags") is None
    assert page_document("/sources") is None


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        await conn.execute(
            "UPDATE git_spaces SET slug = 'carto-acme' WHERE id = $1",
            uuid.UUID(api_space.space_id),
        )
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=lecture, issuer_id=admin_id),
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
        {"space": "carto-acme", "document_type": "theme", "identity": {"slug": "perimetre"}},
    )
    assert found["path"] == "/themes/perimetre?espace=carto-acme"
    assert found["url"] == "https://carto.example.org/themes/perimetre?espace=carto-acme"
    incomplete = await _refusal(
        app,
        AGENT,
        "get_document_url",
        {"space": "carto-acme", "document_type": "carto_objet", "identity": {"key": "APP-A"}},
    )
    assert (incomplete["error"], incomplete["missing"]) == ("identity_incomplete", ["type"])
    unknown = await _refusal(
        app,
        AGENT,
        "get_document_url",
        {"space": "carto-acme", "document_type": "carto_regles", "identity": {"slug": "x"}},
    )
    assert unknown["error"] == "document_page_unknown"
    # Ticket bd6228f5 : aucune page ne montre un fichier du code d'une source.
    source_file = await _refusal(
        app,
        AGENT,
        "get_document_url",
        {
            "space": "carto-acme",
            "document_type": "fichier_source",
            "identity": {"source": "shop-backend", "path": "src/orders/service.py"},
        },
    )
    assert source_file["error"] == "document_page_unknown"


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
            "/contrats/CTR-SHOP-TO-STOCK",
            uuid.UUID(space.space_id),
            {"type": "contrat", "key": "CTR-SHOP-TO-STOCK"},
        )
    page = (await _ok(app, AGENT, "get_current_page", {}))["page"]
    assert page["path"] == "/contrats/CTR-SHOP-TO-STOCK"
    assert page["url"] == ("https://carto.example.org/contrats/CTR-SHOP-TO-STOCK?espace=carto-acme")
    assert page["space"]["slug"] == "carto-acme"
    assert page["document"] == {
        "document_type": "contrat",
        "identity": {"key": "CTR-SHOP-TO-STOCK"},
    }
    assert page["selected"] == {"type": "contrat", "key": "CTR-SHOP-TO-STOCK"}
    # Une clé d'API n'a personne derrière : pas de page regardée.
    assert (await call_tool(app, KEY, "get_current_page", {})).is_error


async def test_la_page_regardee_ne_revele_pas_un_espace_invisible(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket 66be96c1 : l'espace envoyé par le navigateur n'est pas fiable. Un espace que
    la personne ne voit pas n'est ni mémorisé ni rendu — à l'écriture comme à la lecture
    (accès perdu après coup) ; son message part quand même."""
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    await _accept(app)
    # Paul ne lit qu'un autre espace, par son équipe : `carto-acme` lui est invisible.
    paul = await _ready(app, "paul@example.org", [])
    async with app.state.pool.acquire() as conn:
        paul_id = await conn.fetchval("SELECT id FROM users WHERE email = 'paul@example.org'")
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        other = await insert_space(
            conn,
            name="autre",
            slug="autre",
            like=await conn.fetchval(
                "SELECT connection_id FROM git_spaces WHERE id = $1", uuid.UUID(space.space_id)
            ),
            repo_url="https://github.com/o/a",
        )
        team = await conn.fetchval(
            "INSERT INTO teams (name, slug, origin) VALUES ('t', 't', 'manual') RETURNING id"
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            paul_id,
            team,
        )
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('lecteur', '{spaces:read}') "
            "RETURNING id"
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            other,
            team,
            reader,
        )
    paul_agent = McpCaller(
        kind="oauth", ref="p", agent_profile_id=lecture, user_id=paul_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return paul_agent if token == "paul-agent" else None

    app.state.mcp_resolvers.append(resolver)
    context = {"screen": "/cartographie", "space_id": space.space_id}
    _events(await paul.post(MESSAGES, json={"text": "où suis-je ?", "context": context}))
    page = (await _ok(app, "paul-agent", "get_current_page", {}))["page"]
    assert page["path"] == "/cartographie"
    assert page["space"] is None and page["url"] == "https://carto.example.org/cartographie"
    leaked = json.dumps(page)
    assert "carto-acme" not in leaked and space.space_id not in leaked

    # Visible, il est rendu ; l'accès perdu ensuite, il ne l'est plus (contrôle à la
    # lecture, la page mémorisée porte encore l'espace).
    async def attach(attached: bool) -> None:
        async with app.state.pool.acquire() as conn:
            if attached:
                await conn.execute(
                    "INSERT INTO space_team_profiles (space_id, team_id, profile_id) "
                    "VALUES ($1, $2, $3)",
                    uuid.UUID(space.space_id),
                    team,
                    reader,
                )
            else:
                await conn.execute(
                    "DELETE FROM space_team_profiles WHERE space_id = $1",
                    uuid.UUID(space.space_id),
                )

    await attach(True)
    _events(await paul.post(MESSAGES, json={"text": "et là ?", "context": context}))
    page = (await _ok(app, "paul-agent", "get_current_page", {}))["page"]
    assert page["space"]["slug"] == "carto-acme"
    assert page["url"] == "https://carto.example.org/cartographie?espace=carto-acme"
    await attach(False)
    page = (await _ok(app, "paul-agent", "get_current_page", {}))["page"]
    assert page["space"] is None and page["url"] == "https://carto.example.org/cartographie"
