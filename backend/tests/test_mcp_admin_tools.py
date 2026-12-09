"""Primitives du 08/12/2026 : journaux du serveur et journal du compagnon (administrateurs
seulement), instantané d'un modèle, et refus qui proposent le nom exact."""

from __future__ import annotations

import json
import uuid
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI

from ossie_studio import logsink
from ossie_studio.companions import journal
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.suggest import suggestions
from tests.conftest import create_plain_user
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace
from tests.test_cartographie_models import space  # noqa: F401 — un espace avec un modèle

ADMIN = "admin-agent"
PLAIN = "plain-agent"


def test_suggestions_du_nom_exact() -> None:
    assert suggestions("modele", ["carto_modele", "referentiel_modele", "processus"]) == [
        "carto_modele",
        "referentiel_modele",
    ]
    assert suggestions("target", ["source", "cible", "nature"]) == ["cible"]
    assert suggestions("carto_model", ["carto_modele", "carto_objet"])[0] == "carto_modele"
    assert suggestions("zzz", ["a", "b"]) == []


@pytest.fixture
async def callers(app: FastAPI, space: ApiSpace) -> ApiSpace:  # noqa: F811
    await create_plain_user(app, "lambda@example.org", "mot-de-passe-solide")
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        plain_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lambda@example.org'")
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('tout lire', $1) RETURNING id",
            ["spaces:read", "settings:read", "cartographie:read"],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE id = $2", profile, plain_id)
    known = {
        ADMIN: McpCaller(
            kind="oauth", ref="a", agent_profile_id=lecture, user_id=admin_id, client_id="c"
        ),
        PLAIN: McpCaller(
            kind="oauth", ref="p", agent_profile_id=lecture, user_id=plain_id, client_id="c"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return known.get(token)

    app.state.mcp_resolvers.append(resolver)
    return space


async def _call(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
    result = await call_tool(app, token, name, args)
    body = result.structured_content
    if body is None:
        body = json.loads(result.content[0].text)
    return bool(result.is_error), body


async def test_journaux_du_serveur_copies_et_requetes(app: FastAPI, callers: ApiSpace) -> None:
    logsink.STATE.enabled = True
    try:
        logsink.tap(None, "info", {"event": "mcp_call", "level": "info", "primitive": "x1"})
        logsink.tap(None, "warning", {"event": "autre", "level": "warning", "detail": "rien"})
        assert await logsink.flush(app.state.pool) == 2
    finally:
        logsink.STATE.enabled = False
    error, found = await _call(app, ADMIN, "query_logs", {"event": "mcp_call"})
    assert not error, found
    assert [e["data"].get("primitive") for e in found["entries"]] == ["x1"]
    error, warned = await _call(app, ADMIN, "query_logs", {"levels": ["WARNING"]})
    assert [e["event"] for e in warned["entries"]] == ["autre"]
    # Partitionnée par jour : la partition du jour existe ; une vieille est supprimée.
    async with app.state.pool.acquire() as conn:
        from datetime import date

        await logsink.ensure_partition(conn, date(2020, 1, 1))
        dropped = await logsink.prune(conn, keep_days=14)
    assert dropped == ["app_logs_p20200101"]
    # Réservé aux administrateurs.
    error, refused = await _call(app, PLAIN, "query_logs", {})
    assert error and refused["error"] == "admin_required"


async def test_journal_du_compagnon_lisible_par_l_agent_d_un_administrateur(
    app: FastAPI, callers: ApiSpace
) -> None:
    async with app.state.pool.acquire() as conn:
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        turn = await journal.start_turn(
            conn,
            user_id=admin_id,
            companion_id="github-copilot",
            text="regarde le contrat",
            context=None,
            attachments=[],
            prompt="regarde le contrat",
            keep_days=90,
        )
        # Le tour accepté devient le tour en cours (ticket 6c37b0a7) : l'appel s'y rattache.
        journal.follow_turn(app.state, admin_id, "github-copilot", turn)
        await journal.record_tool(
            conn,
            app.state,
            user_id=admin_id,
            companion_id="github-copilot",
            tool="list_documents",
            arguments={"document_type": "modele"},
            result='{"error": "document_type_unknown"}',
            outcome="document_type_unknown",
            duration_ms=3.0,
        )
    error, listed = await _call(app, ADMIN, "list_companion_turns", {"errors_only": True})
    assert not error and [t["turn_id"] for t in listed["turns"]] == [str(turn)]
    error, read = await _call(app, ADMIN, "read_companion_turn", {"turn_id": str(turn)})
    assert [e["kind"] for e in read["events"]] == ["user", "tool"]
    assert read["events"][1]["arguments"] == {"document_type": "modele"}
    error, missing = await _call(app, ADMIN, "read_companion_turn", {"turn_id": str(uuid.uuid4())})
    assert error and missing["error"] == "turn_not_found"
    error, refused = await _call(app, PLAIN, "list_companion_turns", {})
    assert error and refused["error"] == "admin_required"


async def test_instantane_d_un_modele(app: FastAPI, callers: ApiSpace) -> None:
    space_id = callers.space_id
    error, snap = await _call(
        app, PLAIN, "snapshot_model", {"space": space_id, "slug": "boutique-applicatif"}
    )
    assert not error, snap
    assert (snap["view_id"], snap["nodes"], snap["connections"]) == ("VUE-COOPERATION", 2, 1)
    assert "Boutique en ligne" in snap["text"]
    error, puml = await _call(
        app,
        PLAIN,
        "snapshot_model",
        {"space": space_id, "slug": "boutique-applicatif", "format": "plantuml"},
    )
    assert not error and "@startuml" in puml["text"]
    error, bad = await _call(
        app,
        PLAIN,
        "snapshot_model",
        {"space": space_id, "slug": "boutique-applicatif", "format": "png"},
    )
    assert error and bad["error"] == "export_format_unknown"


async def test_les_refus_proposent_le_nom_exact(app: FastAPI, callers: ApiSpace) -> None:
    space_id = callers.space_id
    error, body = await _call(
        app, PLAIN, "list_documents", {"space": space_id, "document_type": "modele"}
    )
    assert error and body["error"] == "document_type_unknown"
    assert "carto_modele" in json.dumps(body)
    error, body = await _call(
        app,
        PLAIN,
        "list_documents",
        {"space": space_id, "document_type": "carto_objet", "filters": {"target": "X"}},
    )
    assert error and body["error"] == "list_filter_unknown"
    assert body["suggestions"] == ["cible"]
