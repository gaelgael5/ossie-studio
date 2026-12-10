"""Un tour du compagnon survit à la connexion (Gael, 08/12/2026 : « je travaille souvent
dans le train ») : le navigateur coupé, le tour va au bout et se range ; revenu, il
reprend la lecture au fragment suivant."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from types import TracebackType
from typing import Any

import pytest
from copilot.session_events import AssistantMessageDeltaData
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api import companions as companions_api
from ossie_studio.companions import errors
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.confirmations import Confirmations
from ossie_studio.companions.conversation import ReplyRecorder
from ossie_studio.companions.copilot import CopilotSession
from ossie_studio.companions.runtime import CompanionEvent, SessionSpec
from ossie_studio.companions.sessions import CompanionSessions, _Live
from ossie_studio.companions.turns import TurnJob, TurnJobs
from ossie_studio.crypto import SecretValue
from tests.conftest import bootstrap_admin, db_fetch
from tests.test_companions import FakeRuntime, FakeSession, _accept, _events, _ready

BASE = f"/api/companions/{GITHUB_COPILOT}"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


class GatedSession(FakeSession):
    """Un moteur dont le tour reste ouvert : un premier fragment, puis il attend qu'on le
    laisse finir (`gate`). Porte fermée, il n'émet plus rien, même une fois fermé — comme
    le moteur réel, qui ne distribue plus d'événement après sa déconnexion."""

    def __init__(self, app: FastAPI, spec: SessionSpec, gate: asyncio.Event) -> None:
        super().__init__(app, spec)
        self.gate = gate

    async def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        yield CompanionEvent(type="delta", text="je regarde… ")
        await self.gate.wait()
        if prompt.startswith("call "):
            # Un appel d'outil par la vraie surface MCP, une fois la porte ouverte.
            async for event in self._call(prompt, "c1"):
                yield event
        else:
            yield CompanionEvent(type="delta", text=prompt)
        yield CompanionEvent(type="done")


class GatedRuntime(FakeRuntime):
    def __init__(self, app: FastAPI) -> None:
        super().__init__(app)
        self.gate = asyncio.Event()
        # Ouverture de session ralentie (vérification du jeton, MCP supplémentaires,
        # démarrage du moteur) : `opening` dit qu'elle a commencé, `may_open` la laisse finir.
        self.opening = asyncio.Event()
        self.may_open = asyncio.Event()
        self.may_open.set()

    async def open(self, spec: SessionSpec) -> GatedSession:  # type: ignore[override]
        self.opening.set()
        await self.may_open.wait()
        session = GatedSession(self.app, spec, self.gate)
        self.sessions.append(session)
        return session


@pytest.fixture
def gated(app: FastAPI) -> GatedRuntime:
    fake = GatedRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


class OpenStream:
    """Un navigateur qui lit un flux SSE au fil de l'eau, et peut le couper.

    Le transport ASGI de httpx ne rend une réponse qu'une fois son flux terminé (vérifié
    le 8 décembre 2026, httpx 0.28.1) : avec lui, un test ne voit jamais un flux « ouvert »
    et ne peut pas simuler une coupure. Ici l'application est appelée directement (ASGI),
    avec le cookie de session du client donné."""

    def __init__(
        self,
        app: FastAPI,
        client: AsyncClient,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> None:
        self._app = app
        self._client = client
        self._method = method
        self._path = path
        self._body = body
        self.status: int | None = None
        self.payloads: list[dict[str, Any]] = []
        self._buffer = ""
        self._gone = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    @property
    def ended(self) -> bool:
        return self._task is not None and self._task.done()

    async def _run(self) -> None:
        raw = json.dumps(self._body).encode() if self._body is not None else b""
        path, _, query = self._path.partition("?")
        cookie = "; ".join(f"{name}={value}" for name, value in self._client.cookies.items())
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": self._method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "root_path": "",
            "headers": [
                (b"host", b"test"),
                (b"cookie", cookie.encode()),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(raw)).encode()),
            ],
            "client": ("127.0.0.1", 1),
            "server": ("test", 80),
        }
        request_sent = False

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": raw, "more_body": False}
            await self._gone.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                self.status = message["status"]
            elif message["type"] == "http.response.body":
                self._buffer += message.get("body", b"").decode()
                *complete, self._buffer = self._buffer.split("\n\n")
                self.payloads += [json.loads(c[6:]) for c in complete if c.startswith("data: ")]

        await self._app(scope, receive, send)

    async def until(self, reached: Callable[[OpenStream], bool], seconds: float = 5.0) -> None:
        """Attend, sans dépasser `seconds` : un flux qui se fige fait échouer le test au
        lieu de retenir le banc."""
        async with asyncio.timeout(seconds):
            while not reached(self):
                assert not self.ended, f"flux terminé (statut {self.status}) : {self.payloads}"
                await asyncio.sleep(0.01)

    async def cut(self) -> None:
        """Le navigateur s'en va : la lecture s'arrête, comme une connexion coupée."""
        assert self._task is not None
        self._gone.set()
        await asyncio.wait_for(self._task, 5)

    async def __aenter__(self) -> OpenStream:
        self._task = asyncio.create_task(self._run())
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        assert self._task is not None
        self._gone.set()
        if exc is not None:
            self._task.cancel()
        await asyncio.wait({self._task}, timeout=5)


def _received(count: int) -> Callable[[OpenStream], bool]:
    return lambda stream: len(stream.payloads) >= count


def _ended(stream: OpenStream) -> bool:
    return stream.ended


def _in_use(app: FastAPI) -> int:
    """Connexions du pool sorties à cet instant."""
    pool = app.state.pool
    return int(pool.get_size() - pool.get_idle_size())


async def _last_turn(http: AsyncClient) -> dict[str, Any]:
    """L'état rendu par `/turn` une fois le tour fini — ou tel quel après 4 s d'attente."""
    state: dict[str, Any] = {}
    for _ in range(200):
        state = (await http.get(f"{BASE}/turn")).json()
        if state["state"] == "done":
            break
        await asyncio.sleep(0.02)
    return state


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


# --- Les flux ne tiennent pas de connexion du pool (ticket 924b77ee) ------------------


async def test_un_flux_ouvert_ne_tient_aucune_connexion_du_pool(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with OpenStream(app, ana, "POST", f"{BASE}/messages", {"text": "bonjour"}) as sent:
            await sent.until(_received(1))
            assert sent.status == 200
            # Le tour dure : la requête qui diffuse n'a plus rien à lire ni à écrire.
            assert _in_use(app) == 0
            async with OpenStream(app, ana, "GET", f"{BASE}/turn/events") as followed:
                await followed.until(_received(1))
                assert followed.status == 200
                assert _in_use(app) == 0
                gated.gate.set()
                await followed.until(_ended)
            await sent.until(_ended)
    finally:
        gated.gate.set()
    assert sent.payloads[-1]["type"] == "done"
    assert [p["seq"] for p in followed.payloads] == [p["seq"] for p in sent.payloads]


async def test_pool_presque_plein_les_flux_ouverts_ne_figent_ni_les_autres_routes_ni_le_tour(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    pool = app.state.pool
    # Un pool réduit à deux connexions libres : les autres sont tenues par le test.
    held = [await pool.acquire() for _ in range(pool.get_max_size() - 2)]
    try:
        async with OpenStream(app, ana, "POST", f"{BASE}/messages", {"text": "bonjour"}) as sent:
            await sent.until(_received(1))
            async with (
                OpenStream(app, ana, "GET", f"{BASE}/turn/events") as first,
                OpenStream(app, ana, "GET", f"{BASE}/turn/events") as second,
            ):
                await first.until(_received(1))
                await second.until(_received(1))
                # Trois flux ouverts pour deux connexions : une autre route répond quand même.
                listed = await asyncio.wait_for(ana.get("/api/companions"), 5)
                assert listed.status_code == 200
                gated.gate.set()
                for stream in (sent, first, second):
                    await stream.until(_ended)
    finally:
        gated.gate.set()
        for conn in held:
            await pool.release(conn)
    # Le tour est allé à son terme : réponse rangée dans la conversation et au journal.
    stored = (await ana.get(f"{BASE}/conversation")).json()["messages"]
    assert [m["role"] for m in stored] == ["user", "assistant"]
    assert stored[1]["content"] == "je regarde… bonjour"
    journal = await db_fetch(app, "SELECT kind, content FROM companion_journal ORDER BY id")
    assert [(r["kind"], r["content"]) for r in journal] == [
        ("user", "bonjour"),
        ("assistant", "je regarde… bonjour"),
    ]


async def test_navigateur_reellement_coupe_le_tour_continue_et_la_reprise_rend_la_suite(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with OpenStream(
            app, ana, "POST", f"{BASE}/messages", {"text": "bonjour", "client_turn_id": "c-9"}
        ) as sent:
            await sent.until(_received(1))
            await sent.cut()
        # La coupure n'a arrêté que la lecture : le tour tourne toujours.
        state = (await ana.get(f"{BASE}/turn")).json()
        assert (state["state"], state["client_turn_id"]) == ("running", "c-9")
    finally:
        gated.gate.set()
    assert (await _last_turn(ana))["state"] == "done"
    stored = (await ana.get(f"{BASE}/conversation")).json()["messages"]
    assert [m["role"] for m in stored] == ["user", "assistant"]
    rest = _payloads((await ana.get(f"{BASE}/turn/events", params={"after": 1})).text)
    assert [(p["seq"], p["type"]) for p in rest] == [(1, "delta"), (2, "done")]


async def test_ordre_des_ecritures_d_avant_le_flux_journal_page_puis_message(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    body = {"text": "bonjour", "context": {"screen": "/sources", "space_id": None}}
    assert (await ana.post(f"{BASE}/messages", json=body)).status_code == 200
    rows = await db_fetch(
        app,
        "SELECT 'journal' AS what, created_at AS at FROM companion_journal WHERE kind = 'user' "
        "UNION ALL SELECT 'page', updated_at FROM companion_pages "
        "UNION ALL SELECT 'message', created_at FROM companion_messages WHERE role = 'user' "
        "ORDER BY at",
    )
    assert [r["what"] for r in rows] == ["journal", "page", "message"]


# --- Fermer la session pendant un tour termine ce tour (ticket 1c640278) --------------


class FakeSdkSession:
    """La session du SDK Copilot, réduite à son contrat : après `disconnect()`, plus aucun
    événement n'est distribué (`copilot/session.py` : `_mark_disconnected` vide les
    gestionnaires). C'est ce silence qui laissait le tour « en cours » pour toujours."""

    def __init__(self) -> None:
        self.handlers: list[Callable[[Any], None]] = []
        self.destroyed = False

    def on(self, handler: Callable[[Any], None]) -> None:
        self.handlers.append(handler)

    async def send(self, prompt: str) -> None:
        return None

    def emit_delta(self, text: str) -> None:
        if self.destroyed:
            return
        data = AssistantMessageDeltaData.__new__(AssistantMessageDeltaData)
        data.delta_content = text
        event = type("Event", (), {"data": data, "agent_id": None})()
        for handler in self.handlers:
            handler(event)

    async def disconnect(self) -> None:
        self.destroyed = True
        self.handlers.clear()


class _NoDatabase:
    """Un pool sans base, pour les tests sans PostgreSQL : fermer une session n'y fait
    qu'une écriture (la révocation de son jeton MCP), acceptée sans rien faire."""

    @contextlib.asynccontextmanager
    async def acquire(self) -> AsyncIterator[_NoDatabase]:
        yield self

    async def execute(self, *_args: object) -> str:
        return "UPDATE 0"


async def _nothing_allowed() -> set[str]:
    return set()


def _copilot_live(sessions: CompanionSessions, user: uuid.UUID) -> tuple[FakeSdkSession, _Live]:
    """Une session ouverte sur le vrai `CopilotSession`, sans moteur derrière."""
    sdk = FakeSdkSession()
    live = _Live(
        session=CopilotSession(sdk),
        mcp_token=SecretValue("osc_x"),
        confirmations=Confirmations(user, GITHUB_COPILOT, _nothing_allowed),
    )
    sessions._live[(user, GITHUB_COPILOT)] = live
    return sdk, live


def _kinds(payloads: list[dict[str, Any]]) -> list[tuple[Any, Any]]:
    return [(p["type"], p.get("code")) for p in payloads]


async def _has_events(job: TurnJob, count: int) -> None:
    for _ in range(200):
        if len(job.events) >= count:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{len(job.events)} fragment(s), {count} attendu(s)")


async def test_session_copilot_fermee_pendant_un_tour_le_tour_se_termine_et_se_range() -> None:
    user = uuid.uuid4()
    sessions = CompanionSessions(_NoDatabase(), None, {}, AsyncClient)  # type: ignore[arg-type]
    sdk, live = _copilot_live(sessions, user)
    closed: list[ReplyRecorder] = []

    async def finish(recorder: ReplyRecorder) -> None:
        closed.append(recorder)

    job = TurnJobs().start(
        (user, GITHUB_COPILOT),
        uuid.uuid4(),
        "bonjour",
        [],
        "c1",
        sessions._turn(live, user, GITHUB_COPILOT, "bonjour", ""),
        finish,
    )
    assert job.task is not None
    sdk.emit_delta("Je regarde… ")
    await _has_events(job, 1)

    await sessions.reset(user, GITHUB_COPILOT)
    # Le moteur déconnecté ne dira plus rien : sans clôture par le serveur, cette attente
    # ne finit pas (elle est bornée pour que le test échoue au lieu de se figer).
    await asyncio.wait_for(job.task, 2)

    assert _kinds(job.events) == [
        ("delta", None),
        ("error", errors.COMPANION_TURN_FAILED),
        ("done", None),
    ]
    assert job.state()["state"] == "done"
    # Clos une seule fois, avec la réponse partielle et son erreur ; le verrou est rendu.
    assert [(r.content, r.error) for r in closed] == [
        ("Je regarde… ", errors.COMPANION_TURN_FAILED)
    ]
    assert not live.lock.locked()
    followed = [p async for p in job.follow(0)]
    assert [p["seq"] for p in followed] == [0, 1, 2]


async def test_tour_demarre_sur_une_session_deja_fermee_se_termine_par_une_erreur() -> None:
    user = uuid.uuid4()
    sessions = CompanionSessions(_NoDatabase(), None, {}, AsyncClient)  # type: ignore[arg-type]
    _sdk, live = _copilot_live(sessions, user)
    # Le tour est accepté, puis la session est fermée avant qu'il ne commence.
    events = sessions._turn(live, user, GITHUB_COPILOT, "bonjour", "")
    await sessions.reset(user, GITHUB_COPILOT)

    async def collect() -> list[CompanionEvent]:
        return [event async for event in events]

    got = await asyncio.wait_for(collect(), 2)
    assert [(e.type, e.code) for e in got] == [
        ("error", errors.COMPANION_TURN_FAILED),
        ("done", None),
    ]
    assert not live.lock.locked()


async def test_arret_de_l_application_pendant_un_tour_il_se_range_une_fois_sans_erreur() -> None:
    """L'arrêt se comporte comme avant le ticket 1c640278 : les tours sont annulés, puis
    les sessions fermées ; fermer la session n'ajoute pas d'erreur au tour annulé."""
    user = uuid.uuid4()
    sessions = CompanionSessions(_NoDatabase(), None, {}, AsyncClient)  # type: ignore[arg-type]
    sdk, live = _copilot_live(sessions, user)
    closed: list[ReplyRecorder] = []

    async def finish(recorder: ReplyRecorder) -> None:
        closed.append(recorder)

    jobs = TurnJobs()
    job = jobs.start(
        (user, GITHUB_COPILOT),
        uuid.uuid4(),
        "bonjour",
        [],
        "c1",
        sessions._turn(live, user, GITHUB_COPILOT, "bonjour", ""),
        finish,
    )
    assert job.task is not None
    sdk.emit_delta("Je regarde… ")
    await _has_events(job, 1)
    # L'ordre de l'arrêt de l'application (`app.py`, fin de `lifespan`).
    await jobs.close_all()
    await sessions.close_all()
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(job.task, 2)
    assert [(r.content, r.error) for r in closed] == [("Je regarde… ", None)]
    assert _kinds(job.events) == [("delta", None)]
    assert not live.lock.locked()


async def _journal(app: FastAPI) -> list[tuple[str, str | None, bool]]:
    rows = await db_fetch(
        app,
        "SELECT kind, error, duration_ms IS NOT NULL AS timed FROM companion_journal ORDER BY id",
    )
    return [(r["kind"], r["error"], r["timed"]) for r in rows]


async def _closed_turn_is_over(http: AsyncClient, sent: OpenStream) -> None:
    """Critère commun aux trois gestes : erreur puis fin dans le flux, `/turn` à `done`,
    et plus aucun flux ne reste ouvert."""
    await sent.until(_ended)
    assert _kinds(sent.payloads) == [
        ("delta", None),
        ("error", errors.COMPANION_TURN_FAILED),
        ("done", None),
    ]
    assert (await http.get(f"{BASE}/turn")).json()["state"] == "done"
    replay = await asyncio.wait_for(http.get(f"{BASE}/turn/events"), 5)
    assert _kinds(_payloads(replay.text)) == _kinds(sent.payloads)


PARTIAL = [("user", "bonjour", None), ("assistant", "je regarde… ", errors.COMPANION_TURN_FAILED)]
CLOSED_IN_JOURNAL = [("user", None, False), ("assistant", errors.COMPANION_TURN_FAILED, True)]


async def _conversation(http: AsyncClient) -> list[tuple[str, str, str | None]]:
    stored = (await http.get(f"{BASE}/conversation")).json()["messages"]
    return [(m["role"], m["content"], m["error"]) for m in stored]


async def test_delier_pendant_un_tour_termine_le_tour_et_garde_la_reponse_partielle(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    # La porte du moteur reste fermée : une fois sa session fermée, il ne dit plus rien.
    async with OpenStream(app, ana, "POST", f"{BASE}/messages", {"text": "bonjour"}) as sent:
        await sent.until(_received(1))
        unlinked = await asyncio.wait_for(ana.delete(f"/api/me/companions/{GITHUB_COPILOT}"), 5)
        assert unlinked.status_code == 204
        await _closed_turn_is_over(ana, sent)
    assert gated.sessions[0].closed
    assert await _conversation(ana) == PARTIAL
    assert await _journal(app) == CLOSED_IN_JOURNAL


async def test_compagnon_retire_pendant_un_tour_termine_le_tour_et_garde_la_reponse_partielle(
    app: FastAPI, client: AsyncClient, gated: GatedRuntime
) -> None:
    await bootstrap_admin(client)
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with OpenStream(app, ana, "POST", f"{BASE}/messages", {"text": "bonjour"}) as sent:
        await sent.until(_received(1))
        withdrawn = await asyncio.wait_for(
            client.put(
                f"/api/admin/companions/{GITHUB_COPILOT}/acceptance", json={"accepted": False}
            ),
            5,
        )
        assert withdrawn.status_code == 200
        await _closed_turn_is_over(ana, sent)
    assert await _conversation(ana) == PARTIAL
    assert await _journal(app) == CLOSED_IN_JOURNAL


async def test_nouvelle_conversation_d_un_autre_onglet_termine_le_tour_et_reste_vide(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with OpenStream(app, ana, "POST", f"{BASE}/messages", {"text": "bonjour"}) as sent:
        await sent.until(_received(1))
        # L'autre onglet : la même personne, par une autre requête.
        cleared = await asyncio.wait_for(ana.delete(f"{BASE}/conversation"), 5)
        assert cleared.status_code == 204
        # À la réponse, le tour interrompu est déjà clos : il ne rajoutera rien ensuite.
        assert (await ana.get(f"{BASE}/turn")).json()["state"] == "done"
        await _closed_turn_is_over(ana, sent)
    assert await _conversation(ana) == []
    assert await _journal(app) == CLOSED_IN_JOURNAL
    # La personne reprend la main : nouvelle session, nouvelle réponse, une seule clôture.
    gated.gate.set()
    again = _events(
        await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "encore"}), 5)
    )
    assert _kinds(again) == [("delta", None), ("delta", None), ("done", None)]
    assert len(gated.sessions) == 2
    assert [m[0] for m in await _conversation(ana)] == ["user", "assistant"]
    assert (await ana.get(f"{BASE}/turn")).json()["state"] == "done"


# --- Un seul tour à la fois, dès l'acceptation du message (ticket 6c37b0a7) -----------


async def _no_finish(_recorder: ReplyRecorder) -> None:
    return None


def _held_open(gate: asyncio.Event) -> AsyncIterator[CompanionEvent]:
    async def events() -> AsyncIterator[CompanionEvent]:
        yield CompanionEvent(type="delta", text="…")
        await gate.wait()
        yield CompanionEvent(type="done")

    return events()


def _busy(response: Any) -> bool:
    return bool(response.status_code == 409 and response.json()["error"] == errors.COMPANION_BUSY)


async def test_start_ne_remplace_jamais_un_tour_encore_en_cours() -> None:
    jobs, key, gate = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT), asyncio.Event()
    first = jobs.start(key, uuid.uuid4(), "un", [], "c-1", _held_open(gate), _no_finish)
    assert first.task is not None
    await _has_events(first, 1)
    with pytest.raises(errors.CompanionError) as refused:
        jobs.start(key, uuid.uuid4(), "deux", [], "c-2", _held_open(gate), _no_finish)
    assert refused.value.code == errors.COMPANION_BUSY
    # `/turn` désigne toujours le tour qui tourne.
    assert jobs.get(key) is first
    gate.set()
    await asyncio.wait_for(first.task, 2)
    second = jobs.start(key, uuid.uuid4(), "deux", [], "c-2", _held_open(gate), _no_finish)
    assert jobs.get(key) is second and second.task is not None
    await asyncio.wait_for(second.task, 2)


async def test_un_tour_retenu_refuse_le_suivant_tant_qu_il_n_est_ni_rendu_ni_fini() -> None:
    jobs, gate = TurnJobs(), asyncio.Event()
    key, other = (uuid.uuid4(), GITHUB_COPILOT), (uuid.uuid4(), GITHUB_COPILOT)
    jobs.reserve(key)
    with pytest.raises(errors.CompanionError) as refused:
        jobs.reserve(key)
    assert refused.value.code == errors.COMPANION_BUSY
    # Chacun son tour : une autre personne n'est pas retenue.
    jobs.reserve(other)
    # Rendu (le tour accepté n'a pas démarré) : le suivant passe.
    jobs.release(key)
    jobs.reserve(key)
    job = jobs.start(key, uuid.uuid4(), "un", [], "c-1", _held_open(gate), _no_finish)
    assert job.task is not None
    # Démarré : retenu par le tour lui-même, jusqu'à ce qu'il ait fini de se ranger.
    with pytest.raises(errors.CompanionError):
        jobs.reserve(key)
    gate.set()
    await asyncio.wait_for(job.task, 2)
    jobs.reserve(key)


async def test_second_envoi_pendant_l_ouverture_de_la_session_refuse_sans_rien_enregistrer(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    gated.may_open.clear()
    first = {"text": "bonjour", "client_turn_id": "c-1"}
    try:
        async with OpenStream(app, ana, "POST", f"{BASE}/messages", first) as sent:
            await asyncio.wait_for(gated.opening.wait(), 5)
            # La réponse du premier envoi s'est perdue pendant l'ouverture de la session :
            # la personne renvoie son message.
            again = await asyncio.wait_for(
                ana.post(f"{BASE}/messages", json={"text": "bonjour", "client_turn_id": "c-2"}), 5
            )
            assert _busy(again)
            gated.may_open.set()
            await sent.until(_received(1))
            # `/turn` désigne le tour vivant, celui du premier envoi.
            state = (await ana.get(f"{BASE}/turn")).json()
            assert (state["state"], state["client_turn_id"]) == ("running", "c-1")
            gated.gate.set()
            await sent.until(_ended)
    finally:
        gated.may_open.set()
        gated.gate.set()
    assert _kinds(sent.payloads) == [("delta", None), ("delta", None), ("done", None)]
    state = (await ana.get(f"{BASE}/turn")).json()
    assert (state["state"], state["client_turn_id"]) == ("done", "c-1")
    # Le message une seule fois, et aucune fausse réponse « compagnon occupé ».
    assert await _conversation(ana) == [
        ("user", "bonjour", None),
        ("assistant", "je regarde… bonjour", None),
    ]
    # Le refus reste tracé au journal, comme les autres refus d'avant le flux.
    assert await _journal(app) == [
        ("user", None, False),
        ("user", None, False),
        ("assistant", errors.COMPANION_BUSY, True),
        ("assistant", None, True),
    ]


async def test_deux_envois_au_meme_instant_un_seul_tour_demarre_l_autre_est_refuse(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    answers = await asyncio.wait_for(
        asyncio.gather(
            ana.post(f"{BASE}/messages", json={"text": "bonjour", "client_turn_id": "a"}),
            ana.post(f"{BASE}/messages", json={"text": "bonjour", "client_turn_id": "b"}),
        ),
        10,
    )
    assert sorted(a.status_code for a in answers) == [200, 409]
    assert _busy(next(a for a in answers if a.status_code == 409))
    accepted = _events(next(a for a in answers if a.status_code == 200))
    assert accepted[-1]["type"] == "done" and not [e for e in accepted if e["type"] == "error"]
    stored = await _conversation(ana)
    assert [(role, error) for role, _content, error in stored] == [
        ("user", None),
        ("assistant", None),
    ]
    assert len(fake_runtime.sessions) == 1


async def test_echec_entre_l_acceptation_et_le_demarrage_le_message_suivant_passe(
    app: FastAPI, fake_runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    real = companions_api.db_add_message
    calls = 0

    async def failing_once(*args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("base coupée")
        await real(*args, **kwargs)

    monkeypatch.setattr(companions_api, "db_add_message", failing_once)
    with pytest.raises(RuntimeError, match="base coupée"):
        await ana.post(f"{BASE}/messages", json={"text": "perdu"})
    # Le tour accepté n'a jamais démarré : il ne retient pas le suivant.
    assert (await ana.get(f"{BASE}/turn")).json() == {"state": "idle"}
    answered = _events(
        await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "bonjour"}), 5)
    )
    assert answered[-1]["type"] == "done" and not [e for e in answered if e["type"] == "error"]
    # Le message perdu n'a rien laissé dans la conversation.
    stored = await _conversation(ana)
    assert [m[0] for m in stored] == ["user", "assistant"] and stored[0][1] == "bonjour"


async def test_message_pendant_un_tour_refuse_sans_rien_enregistrer_puis_le_suivant_passe(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with OpenStream(app, ana, "POST", f"{BASE}/messages", {"text": "bonjour"}) as sent:
            await sent.until(_received(1))
            refused = await asyncio.wait_for(
                ana.post(f"{BASE}/messages", json={"text": "tu en es où ?"}), 5
            )
            assert _busy(refused)
            assert await _conversation(ana) == [("user", "bonjour", None)]
            gated.gate.set()
            await sent.until(_ended)
    finally:
        gated.gate.set()
    # Le tour fini, la personne peut de nouveau écrire.
    answered = _events(await ana.post(f"{BASE}/messages", json={"text": "encore"}))
    assert answered[-1]["type"] == "done"
    assert [m[0] for m in await _conversation(ana)] == ["user", "assistant", "user", "assistant"]


async def test_journal_les_appels_d_outils_restent_sous_leur_tour_apres_un_envoi_refuse(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with OpenStream(
            app, ana, "POST", f"{BASE}/messages", {"text": "call list_spaces"}
        ) as sent:
            await sent.until(_received(1))
            refused = await asyncio.wait_for(
                ana.post(f"{BASE}/messages", json={"text": "tu en es où ?"}), 5
            )
            assert _busy(refused)
            # Le premier tour continue, et appelle maintenant son outil.
            gated.gate.set()
            await sent.until(_ended)
    finally:
        gated.gate.set()
    rows = await db_fetch(
        app, "SELECT turn_id, kind, content, tool, error FROM companion_journal ORDER BY id"
    )
    turns: dict[uuid.UUID, list[tuple[str, str | None]]] = {}
    for row in rows:
        turns.setdefault(row["turn_id"], []).append((row["kind"], row["tool"] or row["error"]))
    running, refused_turn = (r["turn_id"] for r in rows if r["kind"] == "user")
    assert turns[running] == [("user", None), ("tool", "list_spaces"), ("assistant", None)]
    assert turns[refused_turn] == [("user", None), ("assistant", errors.COMPANION_BUSY)]
