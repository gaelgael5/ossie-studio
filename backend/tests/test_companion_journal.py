"""Journal des échanges avec le compagnon (Gael, 08/12/2026) : tout est tracé — message,
contexte, appels d'outils (arguments, résultat, durée), réponse — indépendamment de la
conversation affichée ; lu par les administrateurs seulement ; purgé au-delà de la durée
réglée."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.app_settings.service import COMPANION_JOURNAL_DAYS, db_set
from ossie_studio.companions import journal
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
    assert first["account_deleted"] is False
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
    assert asked["prompt"].startswith("[Ossie-studio context: no space selected; screen /sources]")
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


# --- Rattachement des appels d'outils au bon tour (ticket 88e928a7) --------------------


class _Conn:
    """Connexion simulée : garde les lignes insérées dans le journal."""

    def __init__(self) -> None:
        self.rows: list[tuple[Any, ...]] = []

    async def execute(self, sql: str, *args: Any) -> str:
        if sql.startswith("INSERT"):
            self.rows.append(args)
        return "DELETE 0"


async def _tool(conn: _Conn, state: Any, user: uuid.UUID) -> uuid.UUID:
    """Un appel d'outil arrivé par la surface MCP : le tour sous lequel il est rangé."""
    await journal.record_tool(
        conn,  # type: ignore[arg-type]
        state,
        user_id=user,
        companion_id=GITHUB_COPILOT,
        tool="write_documents",
        arguments={},
        result="{}",
        outcome="ok",
        duration_ms=5,
    )
    turn: uuid.UUID = conn.rows[-1][0]
    return turn


async def test_appel_d_outil_range_sous_son_tour_jamais_sous_un_envoi_refuse() -> None:
    state, conn, user = SimpleNamespace(), _Conn(), uuid.uuid4()
    common: dict[str, Any] = {
        "user_id": user,
        "companion_id": GITHUB_COPILOT,
        "context": None,
        "attachments": [],
        "keep_days": 90,
    }
    first = await journal.start_turn(conn, text="fais", prompt="p1", **common)  # type: ignore[arg-type]
    journal.follow_turn(state, user, GITHUB_COPILOT, first)
    # Second envoi refusé (« compagnon occupé ») : rangé, jamais suivi.
    await journal.start_turn(conn, text="où ?", prompt="p2", **common)  # type: ignore[arg-type]
    assert await _tool(conn, state, user) == first
    # Le tour fini, un appel hors tour reçoit son propre tour, jamais l'ancien.
    journal.unfollow_turn(state, user, GITHUB_COPILOT, first)
    assert journal.current_turn(state, user, GITHUB_COPILOT) is None
    late, later = await _tool(conn, state, user), await _tool(conn, state, user)
    assert first not in (late, later) and late != later


def test_la_fin_d_un_tour_ancien_ne_retire_pas_un_tour_plus_recent() -> None:
    state, user = SimpleNamespace(), uuid.uuid4()
    older, newer = uuid.uuid4(), uuid.uuid4()
    journal.follow_turn(state, user, GITHUB_COPILOT, older)
    journal.follow_turn(state, user, GITHUB_COPILOT, newer)
    journal.unfollow_turn(state, user, GITHUB_COPILOT, older)
    assert journal.current_turn(state, user, GITHUB_COPILOT) == newer


async def test_apres_un_tour_range_plus_aucun_tour_suivi(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await ana.post(MESSAGES, json={"text": "bonjour"}))
    async with app.state.pool.acquire() as conn:
        user = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
    assert journal.current_turn(app.state, user, GITHUB_COPILOT) is None


async def test_filtres_texte_et_adresse_litteraux_sans_jokers(app: FastAPI) -> None:
    """Ticket f1d77c93 : `_` et `%` saisis dans les filtres du journal (adresse, texte) sont
    cherchés tels quels, dans la liste comme dans l'export ; la casse reste ignorée."""
    await _ready(app, "ana@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        user = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        common = {"user_id": user, "companion_id": GITHUB_COPILOT, "context": None}
        for text in ("lance read_document", "lance read-document", "remise de 50% ici"):
            await journal.start_turn(
                conn, text=text, prompt="p", attachments=[], keep_days=30, **common
            )

        async def messages(f: journal.TurnFilter) -> list[str]:
            turns, total = await journal.list_turns(conn, f, limit=50, offset=0)
            exported = await journal.export_turns(conn, f, 50)
            assert total == len(turns) and len({e["turn_id"] for e in exported}) == total
            return sorted(t["message"] for t in turns)

        assert await messages(journal.TurnFilter(text="READ_document")) == ["lance read_document"]
        assert await messages(journal.TurnFilter(text="50%")) == ["remise de 50% ici"]
        assert await messages(journal.TurnFilter(text="%")) == ["remise de 50% ici"]
        assert await messages(journal.TurnFilter(email="_")) == []
        assert len(await messages(journal.TurnFilter(email="ANA@"))) == 3
