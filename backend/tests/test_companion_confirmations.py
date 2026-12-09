"""Écritures du compagnon confirmées dans le volet (ticket 33ce53bb) : lecture sans
demande, écriture permise seulement après « Accepter », refus rendu au compagnon,
chaque écriture confirmée à part, rien sans profil qui le permet, demande annulée
(jamais acceptée) quand le tour s'arrête, et réponse réservée à la personne."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.copilot import permission_handler
from ossie_studio.companions.runtime import CompanionEvent, ToolRequest
from ossie_studio.mcp_surface.catalog import BY_ID
from tests.test_companions import FakeRuntime, _accept, _browser, _link, _person

MCP_URL = "http://test/mcp"
WRITE = "resolve_merge"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def _writer_profile(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_profiles (name, slug, primitives) VALUES ($1, $2, $3)",
            "Écriture",
            "ecriture",
            ["list_spaces", WRITE, "auto_merge"],
        )


async def _ready(
    app: FastAPI, email: str, profile: str = "ecriture"
) -> tuple[uuid.UUID, AsyncClient]:
    await _accept(app)
    user_id = await _person(app, email, ["spaces:read"])
    await _link(app, user_id, "gho_bon", profile=profile)
    return user_id, await _browser(app, email)


async def _turn(app: FastAPI, user_id: uuid.UUID, prompt: str) -> AsyncIterator[CompanionEvent]:
    return await app.state.companion_sessions.stream(user_id, GITHUB_COPILOT, prompt, MCP_URL)


async def _until(events: AsyncIterator[CompanionEvent], kind: str) -> list[CompanionEvent]:
    seen: list[CompanionEvent] = []
    async for event in events:
        seen.append(event)
        if event.type == kind:
            return seen
    raise AssertionError(f"pas d'événement {kind} : {[e.type for e in seen]}")


async def _decide(http: AsyncClient, call_id: str, accepted: bool) -> int:
    response = await http.post(
        f"/api/companions/{GITHUB_COPILOT}/confirmations/{call_id}", json={"accepted": accepted}
    )
    return response.status_code


def _payload(events: list[CompanionEvent]) -> dict[str, Any]:
    message = [e for e in events if e.type == "message"][-1]
    assert message.text is not None
    result: dict[str, Any] = json.loads(message.text)
    return result


async def test_une_lecture_part_sans_confirmation(app: FastAPI, fake_runtime: FakeRuntime) -> None:
    await _writer_profile(app)
    user_id, _ana = await _ready(app, "ana@example.org")
    events = await _until(await _turn(app, user_id, "call list_spaces"), "done")
    assert not [e for e in events if e.type == "confirm"]
    assert [e.success for e in events if e.type == "tool_end"] == [True]


async def test_ecriture_acceptee_part_apres_accepter(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _writer_profile(app)
    user_id, ana = await _ready(app, "ana@example.org")
    events = await _turn(app, user_id, f'call {WRITE} {{"path": "x.yaml"}}')
    asked = (await _until(events, "confirm"))[-1]
    assert asked.tool == WRITE
    assert asked.arguments == {"path": "x.yaml"}
    assert asked.destructive is BY_ID[WRITE].destructive

    assert await _decide(ana, asked.tool_call_id or "", True) == 204
    rest = await _until(events, "done")
    assert [e.success for e in rest if e.type == "confirmed"] == [True]
    # Passé la confirmation, la primitive a été appelée (ses arguments, incomplets ici,
    # sont refusés par elle : preuve qu'elle a reçu l'appel, que `authz` a laissé passer).
    assert _payload(rest)["error"] == "invalid_arguments"


async def test_ecriture_refusee_rien_n_est_appele_et_le_compagnon_le_sait(
    app: FastAPI, fake_runtime: FakeRuntime, capsys: pytest.CaptureFixture[str]
) -> None:
    await _writer_profile(app)
    user_id, ana = await _ready(app, "ana@example.org")
    events = await _turn(app, user_id, f"call {WRITE}")
    asked = (await _until(events, "confirm"))[-1]
    capsys.readouterr()
    assert await _decide(ana, asked.tool_call_id or "", False) == 204
    rest = await _until(events, "done")
    assert _payload(rest) == {"error": "refused_by_user"}
    assert '"mcp_call"' not in capsys.readouterr().out


async def test_chaque_ecriture_a_sa_confirmation_refuser_l_une_n_annule_pas_l_autre(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _writer_profile(app)
    user_id, ana = await _ready(app, "ana@example.org")
    events = await _turn(app, user_id, f"call {WRITE} && call auto_merge")
    first = (await _until(events, "confirm"))[-1]
    await _decide(ana, first.tool_call_id or "", True)
    middle = await _until(events, "confirm")
    second = middle[-1]
    assert second.tool == "auto_merge" and second.tool_call_id != first.tool_call_id
    await _decide(ana, second.tool_call_id or "", False)
    rest = await _until(events, "done")
    ends = [e.success for e in middle + rest if e.type == "tool_end"]
    # La première a été appelée (refusée par ses propres arguments, pas par la personne),
    # la seconde refusée par la personne.
    assert len(ends) == 2
    assert _payload(rest) == {"error": "refused_by_user"}
    assert _payload(middle)["error"] == "invalid_arguments"


async def test_profil_lecture_seule_aucune_demande_l_ecriture_refusee_par_les_droits(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    user_id, _ana = await _ready(app, "ana@example.org", profile="lecture")
    events = await _until(await _turn(app, user_id, f"call {WRITE}"), "done")
    assert not [e for e in events if e.type == "confirm"]
    assert _payload(events)["error"] == "primitive_forbidden"


async def test_tour_abandonne_la_demande_est_annulee_jamais_acceptee(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _writer_profile(app)
    user_id, ana = await _ready(app, "ana@example.org")
    events = await _turn(app, user_id, f"call {WRITE}")
    asked = (await _until(events, "confirm"))[-1]
    await events.aclose()  # le navigateur s'en va pendant la demande
    assert await _decide(ana, asked.tool_call_id or "", True) == 404
    # La session reste utilisable : le tour suivant repart normalement.
    events = await _until(await _turn(app, user_id, "call list_spaces"), "done")
    assert [e.success for e in events if e.type == "tool_end"] == [True]


async def test_personne_ne_tranche_la_demande_du_compagnon_d_un_autre(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _writer_profile(app)
    user_id, ana = await _ready(app, "ana@example.org")
    _bob_id, bob = await _ready(app, "bob@example.org")
    events = await _turn(app, user_id, f"call {WRITE}")
    asked = (await _until(events, "confirm"))[-1]
    assert await _decide(bob, asked.tool_call_id or "", True) == 404
    assert await _decide(ana, asked.tool_call_id or "", False) == 204
    await _until(events, "done")


async def test_session_fermee_pendant_une_demande_la_demande_est_refusee_et_le_tour_clos(
    app: FastAPI, fake_runtime: FakeRuntime, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ticket 1c640278 : la session fermée pendant qu'une écriture attend sa confirmation
    (« Délier », « Nouvelle conversation » d'un autre onglet, retrait du compagnon)."""
    await _writer_profile(app)
    user_id, ana = await _ready(app, "ana@example.org")
    events = await _turn(app, user_id, f"call {WRITE}")
    asked = (await _until(events, "confirm"))[-1]
    capsys.readouterr()
    await app.state.companion_sessions.reset(user_id, GITHUB_COPILOT)
    rest = await asyncio.wait_for(_until(events, "done"), 5)
    # Le tour se termine en le disant, sans attendre la suite du moteur.
    assert [(e.type, e.code) for e in rest] == [("error", "companion_turn_failed"), ("done", None)]
    # La demande est refusée, jamais acceptée par défaut : aucune écriture n'est partie.
    assert await _decide(ana, asked.tool_call_id or "", True) == 404
    assert '"mcp_call"' not in capsys.readouterr().out


# --- Le pont avec le moteur Copilot ---------------------------------------------------


class _Mcp:
    kind = "mcp"

    def __init__(self, server: str, tool: str) -> None:
        self.server_name = server
        self.tool_name = tool
        self.args = {"path": "a"}
        self.tool_call_id = "t1"


class _Shell:
    kind = "shell"


async def test_permission_copilot_seuls_les_outils_ossie_et_selon_la_decision() -> None:
    asked: list[ToolRequest] = []

    async def confirm(request: ToolRequest) -> bool:
        asked.append(request)
        return request.tool == "list_spaces"

    handler = permission_handler(confirm)
    approve = await handler(_Mcp("ossie", "ossie-list_spaces"), {})
    assert type(approve).__name__ == "PermissionDecisionApproveOnce"
    reject = await handler(_Mcp("ossie", WRITE), {})
    assert type(reject).__name__ == "PermissionDecisionReject"
    assert asked[0] == ToolRequest("list_spaces", {"path": "a"}, "t1")
    for other in (_Mcp("github", "list_issues"), _Shell()):
        assert type(await handler(other, {})).__name__ == "PermissionDecisionReject"
    assert len(asked) == 2
