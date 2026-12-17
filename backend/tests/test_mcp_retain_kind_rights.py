"""`retain_asset` par l'agent suit la règle de la route de l'écran (ticket 7c2b2a5e) :
retenir un objet pas encore retenu crée l'asset (« créer »), retenir un asset déjà retenu
le modifie (« modifier »)."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import uuid

from fastapi import FastAPI

from ossie_studio.mcp_surface.caller import McpCaller
from tests.space_fixture import ApiSpace
from tests.test_kind_rights_cartographie import _profile, _team_member
from tests.test_mcp_writes import _ids, _ok, _refusal, _wire, space  # noqa: F401 (fixture)

CURATION = ["spaces:read", "curation:read", "curation:write"]


async def _agent_for(app: FastAPI, email: str, kinds: dict[str, list[str]]) -> str:
    """Un agent connecté pour une personne d'équipe, avec le profil agent « Curation » du
    jeu d'essai ; rend son jeton."""
    await _team_member(app, email, await _profile(app, CURATION, kinds))
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        agent_profile = await conn.fetchval("SELECT id FROM agent_profiles WHERE name = 'Curation'")
    assert isinstance(agent_profile, uuid.UUID)
    token = f"agent-{email}"
    _wire(
        app,
        {
            token: McpCaller(
                kind="oauth",
                ref=f"c-{email}",
                agent_profile_id=agent_profile,
                user_id=user_id,
                client_id="claude",
            )
        },
    )
    return token


async def test_critere_4_retenir_un_asset_deja_retenu_demande_modifier(
    app: FastAPI, space: ApiSpace
) -> None:
    token = await _agent_for(app, "ana@example.org", {"asset": ["create"]})
    order = _ids(space, path="order.schema.yaml")
    await _ok(app, token, "retain_asset", order)
    refused = await _refusal(app, token, "retain_asset", {**order, "fields": ["id"]})
    assert refused["error"] == "kind_forbidden", refused
    assert (refused["kind"], refused["action"]) == ("asset", "update")


async def test_modifier_seul_ouvre_la_primitive_mais_pas_la_creation(
    app: FastAPI, space: ApiSpace
) -> None:
    """« modifier » sans « créer » : la primitive est proposée (comme la route, qui entre
    avec l'un ou l'autre), mais retenir un objet pas encore retenu est refusé."""
    token = await _agent_for(app, "bob@example.org", {"asset": ["update"]})
    refused = await _refusal(app, token, "retain_asset", _ids(space, path="order.schema.yaml"))
    assert refused["error"] == "kind_forbidden", refused
    assert (refused["kind"], refused["action"]) == ("asset", "create")
