"""Un tour du compagnon survit à la connexion (Gael, 08/12/2026 : « je travaille souvent
dans le train ») : le navigateur coupé, le tour va au bout et se range ; revenu, il
reprend la lecture au fragment suivant."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI

from ossie_studio.companions.catalog import GITHUB_COPILOT
from tests.test_companions import FakeRuntime, _accept, _ready

BASE = f"/api/companions/{GITHUB_COPILOT}"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


def _payloads(text: str) -> list[dict[str, object]]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


async def test_navigateur_coupe_le_tour_va_au_bout_et_se_rattrape(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    assert (await ana.get(f"{BASE}/turn")).json() == {"state": "idle"}
    # Le navigateur lit le premier fragment puis se coupe.
    async with ana.stream(
        "POST", f"{BASE}/messages", json={"text": "bonjour", "client_turn_id": "c-1"}
    ) as response:
        async for line in response.aiter_lines():
            if line.startswith("data: "):
                first = json.loads(line[6:])
                break
    assert first["seq"] == 0
    state: dict[str, object] = {}
    for _ in range(200):
        state = (await ana.get(f"{BASE}/turn")).json()
        if state["state"] == "done":
            break
        await asyncio.sleep(0.02)
    assert state["state"] == "done" and state["text"] == "bonjour"
    assert state["client_turn_id"] == "c-1"
    # La réponse est rangée, navigateur absent.
    stored = (await ana.get(f"{BASE}/conversation")).json()["messages"]
    assert [m["role"] for m in stored] == ["user", "assistant"]
    assert stored[1]["content"].endswith("bonjour")
    # Revenu, il demande la suite du fragment 1 : les manqués, numérotés, jusqu'à la fin.
    rest = _payloads((await ana.get(f"{BASE}/turn/events", params={"after": 1})).text)
    assert [p["seq"] for p in rest] == list(range(1, int(str(state["events"]))))
    assert rest[-1]["type"] == "done"


async def test_sans_tour_la_reprise_repond_404(app: FastAPI, fake_runtime: FakeRuntime) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    assert (await ana.get(f"{BASE}/turn/events")).status_code == 404
