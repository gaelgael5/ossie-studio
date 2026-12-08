"""Journal des échanges avec le compagnon (Gael, 08/12/2026) : tout est tracé — message,
contexte, appels d'outils (arguments, résultat, durée), réponse — indépendamment de la
conversation affichée ; lu par les administrateurs seulement ; purgé au-delà de la durée
réglée."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.app_settings.service import COMPANION_JOURNAL_DAYS, db_set
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.journal import RESULT_MAX_CHARS, clipped
from tests.conftest import bootstrap_admin
from tests.test_companions import FakeRuntime, _accept, _events, _ready

MESSAGES = f"/api/companions/{GITHUB_COPILOT}/messages"
JOURNAL = "/api/companion-journal"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def test_un_tour_complet_est_trace_et_survit_a_nouvelle_conversation(
    app: FastAPI, client: AsyncClient, fake_runtime: FakeRuntime
) -> None:
    await bootstrap_admin(client)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    context = {"screen": "/sources", "space_id": None}
    _events(await ana.post(MESSAGES, json={"text": "bonjour", "context": context}))
    # Un appel d'outil passe par la vraie surface MCP : arguments et résultat rangés.
    _events(await ana.post(MESSAGES, json={"text": "call list_spaces {}"}))
    await ana.delete(f"/api/companions/{GITHUB_COPILOT}/conversation")

    listed = (await client.get(JOURNAL)).json()
    assert listed["total"] == 2
    latest, first = listed["turns"]
    assert (first["email"], first["message"], first["tool_calls"]) == (
        "ana@example.org",
        "bonjour",
        0,
    )
    assert (latest["message"], latest["tool_calls"], latest["errors"]) == (
        "call list_spaces {}",
        1,
        0,
    )
    turn = (await client.get(f"{JOURNAL}/{first['turn_id']}")).json()
    kinds = [e["kind"] for e in turn["events"]]
    assert kinds == ["user", "assistant"]
    asked, answered = turn["events"]
    assert asked["context"]["screen"] == "/sources"
    assert asked["prompt"].startswith("[Ossie-studio context: screen /sources]")
    assert answered["content"].endswith("bonjour") and answered["duration_ms"] >= 0
    turn = (await client.get(f"{JOURNAL}/{latest['turn_id']}")).json()
    assert [e["kind"] for e in turn["events"]] == ["user", "tool", "assistant"]
    tool = turn["events"][1]
    assert (tool["tool"], tool["arguments"], tool["outcome"]) == ("list_spaces", {}, "ok")
    assert '"spaces"' in tool["result"] and tool["duration_ms"] >= 0
    # Recherche dans tout le tour (ici : le résultat de l'outil), et export complet.
    found = (await client.get(JOURNAL, params={"text": "spaces"})).json()
    assert [t["turn_id"] for t in found["turns"]] == [latest["turn_id"]]
    exported = (await client.get(f"{JOURNAL}/export", params={"email": "ana"})).json()
    assert len(exported["turns"]) == 2 and exported["turns"][0]["events"][1]["kind"] == "tool"


async def test_journal_reserve_aux_administrateurs(
    app: FastAPI, client: AsyncClient, fake_runtime: FakeRuntime
) -> None:
    await bootstrap_admin(client)
    await _accept(app)
    # Même avec tous les droits du compagnon, une personne non administratrice ne lit
    # pas le journal (pas même le sien).
    ana = await _ready(app, "ana@example.org", ["spaces:read", "companions:read"])
    assert (await ana.get(JOURNAL)).status_code == 403
    session = (await ana.get("/api/session")).json()
    assert session["is_admin"] is False
    assert (await client.get("/api/session")).json()["is_admin"] is True


async def test_purge_au_dela_de_la_duree_reglee_et_mention_du_volet(
    app: FastAPI, client: AsyncClient, fake_runtime: FakeRuntime
) -> None:
    await bootstrap_admin(client)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await ana.post(MESSAGES, json={"text": "ancien"}))
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE companion_journal SET created_at = now() - interval '40 days'")
        await db_set(conn, COMPANION_JOURNAL_DAYS, 30, None)
    available = (await ana.get("/api/companions")).json()
    assert available[0]["journal_days"] == 30
    # Le tour suivant purge ce qui a passé la durée.
    _events(await ana.post(MESSAGES, json={"text": "récent"}))
    turns = (await client.get(JOURNAL)).json()["turns"]
    assert [t["message"] for t in turns] == ["récent"]


def test_un_resultat_trop_long_est_coupe_et_marque() -> None:
    text = "x" * (RESULT_MAX_CHARS + 10)
    kept = clipped(text)
    assert kept.startswith("x" * RESULT_MAX_CHARS)
    assert kept.endswith(f"[coupé : {RESULT_MAX_CHARS + 10} caractères au total]")
    assert clipped("court") == "court"
