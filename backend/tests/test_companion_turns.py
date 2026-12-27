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

from ossie_studio import app as app_module
from ossie_studio import errors as app_errors
from ossie_studio.api import companions as companions_api
from ossie_studio.companions import errors
from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT
from ossie_studio.companions.confirmations import Confirmations
from ossie_studio.companions.conversation import ReplyRecorder
from ossie_studio.companions.copilot import CopilotSession
from ossie_studio.companions.runtime import CompanionEvent, SessionSpec
from ossie_studio.companions.service import db_accept
from ossie_studio.companions.sessions import CompanionSessions, _Live
from ossie_studio.companions.turns import RECENT_TURNS, TurnJob, TurnJobs
from ossie_studio.crypto import SecretValue
from ossie_studio.db import PoolBusyError
from ossie_studio.mcp_surface.core import Implementation
from ossie_studio.mcp_surface.primitives import IMPLEMENTATIONS
from tests.conftest import bootstrap_admin, db_fetch
from tests.test_companion_choice import CHOICE, MODEL
from tests.test_companion_choice import _admin as choice_admin
from tests.test_companion_choice import _connection as choice_connection
from tests.test_companion_confirmations import WRITE, _decide, _writer_profile
from tests.test_companion_confirmations import _ready as writer_ready
from tests.test_companions import FakeRuntime, FakeSession, _accept, _browser, _events, _ready

BASE = f"/api/companions/{GITHUB_COPILOT}"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


class GatedSession(FakeSession):
    """Un moteur dont le tour reste ouvert : un premier fragment, puis il attend qu'on le
    laisse finir (`gate`). Porte fermée, il n'émet plus rien, même une fois fermé — comme
    le moteur réel, qui ne distribue plus d'événement après sa déconnexion.

    Il note les messages reçus et combien de tours tournent à la fois (`runtime.prompts`,
    `runtime.most`). Porte ouverte, « panne… » rend l'erreur du moteur, « plante… » le fait
    échouer, « trop long… » lève l'expiration d'un délai, comme un moteur dont la lecture
    HTTP ou un appel d'outil dépasse sa durée limite."""

    def __init__(self, app: FastAPI, spec: SessionSpec, runtime: GatedRuntime) -> None:
        super().__init__(app, spec)
        self.runtime = runtime
        self.gate = runtime.gate

    async def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        runtime = self.runtime
        runtime.prompts.append(prompt)
        runtime.active += 1
        runtime.most = max(runtime.most, runtime.active)
        try:
            yield CompanionEvent(type="delta", text="je regarde… ")
            await self.gate.wait()
            if prompt.startswith("call "):
                # Un appel d'outil par la vraie surface MCP, une fois la porte ouverte.
                async for event in self._call(prompt, "c1"):
                    yield event
            elif prompt.startswith("panne"):
                yield CompanionEvent(type="error", code=errors.COMPANION_PROVIDER_UNAVAILABLE)
            elif prompt.startswith("plante"):
                raise RuntimeError("moteur planté")
            elif prompt.startswith("trop long"):
                raise TimeoutError
            else:
                yield CompanionEvent(type="delta", text=prompt)
            yield CompanionEvent(type="done")
        finally:
            runtime.active -= 1


class GatedRuntime(FakeRuntime):
    def __init__(self, app: FastAPI) -> None:
        super().__init__(app)
        self.gate = asyncio.Event()
        # Ouverture de session ralentie (vérification du jeton, MCP supplémentaires,
        # démarrage du moteur) : `opening` dit qu'elle a commencé, `may_open` la laisse finir.
        self.opening = asyncio.Event()
        self.may_open = asyncio.Event()
        self.may_open.set()
        # Les messages reçus par le moteur, dans l'ordre ; tours en cours, et leur maximum.
        self.prompts: list[str] = []
        self.active = 0
        self.most = 0

    async def open(self, spec: SessionSpec) -> GatedSession:  # type: ignore[override]
        self.opening.set()
        await self.may_open.wait()
        session = GatedSession(self.app, spec, self)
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
    sessions._live[(user, GITHUB_COPILOT, None)] = live
    return sdk, live


def _job(client_turn_id: str, text: str = "bonjour") -> TurnJob:
    return TurnJob(turn_id=uuid.uuid4(), text=text, attachments=[], client_turn_id=client_turn_id)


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
        _job("c1"),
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
    # Le message n'a jamais atteint le moteur : il ne sera pas rejoué (ticket b44dd67c).
    assert [e.undelivered for e in got] == [True, False]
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
        _job("c1"),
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


async def _unsent(http: AsyncClient) -> list[bool]:
    """Pour chaque message stocké : jamais envoyé au moteur (donc jamais rejoué) ?"""
    stored = (await http.get(f"{BASE}/conversation")).json()["messages"]
    return [m["unsent"] for m in stored]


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


async def test_start_ne_remplace_jamais_un_tour_encore_en_cours() -> None:
    jobs, key, gate = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT), asyncio.Event()
    first = jobs.start(key, _job("c-1", "un"), _held_open(gate), _no_finish)
    assert first.task is not None
    await _has_events(first, 1)
    with pytest.raises(errors.CompanionError) as refused:
        jobs.start(key, _job("c-2", "deux"), _held_open(gate), _no_finish)
    assert refused.value.code == errors.COMPANION_BUSY
    # `/turn` désigne toujours le tour qui tourne.
    assert jobs.get(key) is first
    gate.set()
    await asyncio.wait_for(first.task, 2)
    second = jobs.start(key, _job("c-2", "deux"), _held_open(gate), _no_finish)
    assert jobs.get(key) is second and second.task is not None
    await asyncio.wait_for(second.task, 2)


async def test_echec_entre_l_acceptation_et_le_demarrage_le_message_suivant_passe(
    app: FastAPI, fake_runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    real = companions_api.db_add_message
    calls = 0

    async def failing_once(*args: Any, **kwargs: Any) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("base coupée")
        return await real(*args, **kwargs)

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


# --- Un message envoyé pendant un tour attend son tour (ticket b44dd67c) ---------------
#
# Gael, 10/12/2026 : « Faire attendre le second » plutôt que le refuser « occupé ». Les
# tours restent strictement l'un après l'autre ; la file vit côté serveur.


def _types(payloads: list[dict[str, Any]]) -> list[str]:
    return [str(p["type"]) for p in payloads]


QUEUED_THEN_ANSWERED = ["queued", "started", "delta", "delta", "done"]


def _post(app: FastAPI, http: AsyncClient, text: str, client_turn_id: str) -> OpenStream:
    body = {"text": text, "client_turn_id": client_turn_id}
    return OpenStream(app, http, "POST", f"{BASE}/messages", body)


async def _turn_of(http: AsyncClient, client_turn_id: str) -> dict[str, Any]:
    state: dict[str, Any] = (
        await http.get(f"{BASE}/turn", params={"client_turn_id": client_turn_id})
    ).json()
    return state


async def _until_done(http: AsyncClient, client_turn_id: str) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for _ in range(250):
        state = await _turn_of(http, client_turn_id)
        if state["state"] == "done":
            return state
        await asyncio.sleep(0.02)
    raise AssertionError(f"tour {client_turn_id} jamais fini : {state}")


async def _journal_turns(app: FastAPI) -> list[list[tuple[str, str | None]]]:
    """Le journal tour par tour, dans l'ordre d'arrivée des messages : (genre, outil ou
    erreur) pour chaque ligne du tour."""
    rows = await db_fetch(
        app, "SELECT turn_id, kind, tool, error FROM companion_journal ORDER BY id"
    )
    turns: dict[uuid.UUID, list[tuple[str, str | None]]] = {}
    for row in rows:
        turns.setdefault(row["turn_id"], []).append((row["kind"], row["tool"] or row["error"]))
    return list(turns.values())


ANSWERED = [("user", None), ("assistant", None)]


async def test_second_envoi_pendant_l_ouverture_de_la_session_attend_son_tour(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Ticket 6c37b0a7, revu par le ticket b44dd67c : le second envoi arrivé pendant
    l'ouverture de la session n'est plus refusé « occupé » ; il attend, et n'est écrit
    dans le fil qu'une fois son tour venu. `/turn` désigne toujours le tour vivant."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    gated.may_open.clear()
    try:
        async with _post(app, ana, "bonjour", "c-1") as sent:
            await asyncio.wait_for(gated.opening.wait(), 5)
            async with _post(app, ana, "bonjour", "c-2") as again:
                await again.until(_received(1))
                assert again.payloads == [{"type": "queued", "position": 1}]
                assert await _conversation(ana) == []
                gated.may_open.set()
                await sent.until(_received(1))
                state = (await ana.get(f"{BASE}/turn")).json()
                assert (state["state"], state["client_turn_id"]) == ("running", "c-1")
                gated.gate.set()
                await sent.until(_ended)
                await again.until(_ended)
    finally:
        gated.may_open.set()
        gated.gate.set()
    assert _kinds(sent.payloads) == [("delta", None), ("delta", None), ("done", None)]
    assert _types(again.payloads) == QUEUED_THEN_ANSWERED
    # Chaque message une seule fois, chacun suivi de sa propre réponse.
    assert await _conversation(ana) == [
        ("user", "bonjour", None),
        ("assistant", "je regarde… bonjour", None),
        ("user", "bonjour", None),
        ("assistant", "je regarde… bonjour", None),
    ]
    assert await _journal_turns(app) == [ANSWERED, ANSWERED]


async def test_critere_1_message_pendant_un_tour_attend_puis_part_une_fois_le_tour_range(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with _post(app, ana, "bonjour", "a") as first:
            await first.until(_received(1))
            async with _post(app, ana, "tu en es où ?", "b") as second:
                await second.until(_received(1))
                # Accepté, pas refusé : son flux s'ouvre et dit qu'il attend son tour.
                assert (second.status, second.payloads) == (
                    200,
                    [{"type": "queued", "position": 1}],
                )
                # Ni envoyé au compagnon, ni écrit dans le fil tant que son tour n'est pas venu.
                assert gated.prompts == ["bonjour"]
                assert await _conversation(ana) == [("user", "bonjour", None)]
                waiting = await _turn_of(ana, "b")
                assert (waiting["state"], waiting["position"], waiting["text"]) == (
                    "queued",
                    1,
                    "tu en es où ?",
                )
                gated.gate.set()
                await first.until(_ended)
                await second.until(_ended)
    finally:
        gated.gate.set()
    assert _kinds(first.payloads) == [("delta", None), ("delta", None), ("done", None)]
    # Son tour venu : `started`, puis les fragments de son propre tour, numérotés depuis 0.
    assert _types(second.payloads) == QUEUED_THEN_ANSWERED
    assert [p.get("seq") for p in second.payloads] == [None, None, 0, 1, 2]
    assert second.payloads[3]["text"] == "tu en es où ?"
    assert gated.prompts == ["bonjour", "tu en es où ?"]
    # Parti une fois le premier tour fini et rangé : la réponse à A est écrite avant B.
    assert await _conversation(ana) == [
        ("user", "bonjour", None),
        ("assistant", "je regarde… bonjour", None),
        ("user", "tu en es où ?", None),
        ("assistant", "je regarde… tu en es où ?", None),
    ]
    assert (await _turn_of(ana, "b"))["state"] == "done"
    assert await _journal_turns(app) == [ANSWERED, ANSWERED]


async def test_critere_2_trois_messages_envoyes_vite_repondus_dans_l_ordre_un_tour_a_la_fois(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    texts = ["un", "deux", "trois"]
    streams: list[OpenStream] = []
    try:
        async with contextlib.AsyncExitStack() as stack:
            # Chacun part dès que le précédent est accepté, comme les envoie le volet.
            for text in texts:
                stream = await stack.enter_async_context(_post(app, ana, text, text))
                await stream.until(_received(1))
                streams.append(stream)
            assert [s.payloads[0] for s in streams[1:]] == [
                {"type": "queued", "position": 1},
                {"type": "queued", "position": 2},
            ]
            gated.gate.set()
            for stream in streams:
                await stream.until(_ended)
    finally:
        gated.gate.set()
    assert gated.prompts == texts
    # Aucun tour n'a commencé avant la fin du précédent.
    assert gated.most == 1
    for stream, text in zip(streams, texts, strict=True):
        assert [p["text"] for p in stream.payloads if p["type"] == "delta"] == [
            "je regarde… ",
            text,
        ]
    assert [content for _role, content, _error in await _conversation(ana)] == [
        "un",
        "je regarde… un",
        "deux",
        "je regarde… deux",
        "trois",
        "je regarde… trois",
    ]


class CountedSession(FakeSession):
    """Le moteur simulé ordinaire, qui compte les tours qui tournent en même temps."""

    def __init__(self, app: FastAPI, spec: SessionSpec, runtime: CountedRuntime) -> None:
        super().__init__(app, spec)
        self.runtime = runtime

    async def send(self, prompt: str) -> AsyncIterator[CompanionEvent]:
        self.runtime.active += 1
        self.runtime.most = max(self.runtime.most, self.runtime.active)
        try:
            async for event in super().send(prompt):
                yield event
        finally:
            self.runtime.active -= 1


class CountedRuntime(FakeRuntime):
    def __init__(self, app: FastAPI) -> None:
        super().__init__(app)
        self.active = 0
        self.most = 0

    async def open(self, spec: SessionSpec) -> CountedSession:  # type: ignore[override]
        session = CountedSession(self.app, spec, self)
        self.sessions.append(session)
        return session


@pytest.fixture
def counted(app: FastAPI) -> CountedRuntime:
    fake = CountedRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


async def test_trois_envois_au_meme_instant_tous_repondus_un_tour_a_la_fois(
    app: FastAPI, counted: CountedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    texts = ["un", "deux", "trois"]
    answers = await asyncio.wait_for(
        asyncio.gather(
            *(ana.post(f"{BASE}/messages", json={"text": t, "client_turn_id": t}) for t in texts)
        ),
        15,
    )
    replies = [_events(answer) for answer in answers]
    for text, reply in zip(texts, replies, strict=True):
        assert reply[-1]["type"] == "done" and not [e for e in reply if e["type"] == "error"]
        assert [e["text"] for e in reply if e["type"] == "delta"][-1] == text
    # Un seul est parti tout de suite ; les deux autres ont attendu leur tour.
    assert sorted(reply[0]["type"] for reply in replies) == ["delta", "queued", "queued"]
    assert counted.most == 1 and len(counted.sessions) == 1
    stored = await _conversation(ana)
    # Chaque message suivi de sa propre réponse, jamais entremêlés.
    assert [role for role, _content, _error in stored] == ["user", "assistant"] * 3
    for (_, question, _), (_, answer, _) in zip(stored[::2], stored[1::2], strict=True):
        assert answer.endswith(question)


async def test_critere_3_deux_onglets_un_message_chacun_aboutissent_l_un_apres_l_autre(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    tab1 = await _ready(app, "ana@example.org", ["spaces:read"])
    tab2 = await _browser(app, "ana@example.org")
    try:
        async with _post(app, tab1, "depuis le premier onglet", "t1") as one:
            await one.until(_received(1))
            async with _post(app, tab2, "depuis le second onglet", "t2") as two:
                await two.until(_received(1))
                assert two.payloads == [{"type": "queued", "position": 1}]
                gated.gate.set()
                await one.until(_ended)
                await two.until(_ended)
    finally:
        gated.gate.set()
    assert _types(two.payloads) == QUEUED_THEN_ANSWERED
    assert gated.most == 1
    full = [
        ("user", "depuis le premier onglet", None),
        ("assistant", "je regarde… depuis le premier onglet", None),
        ("user", "depuis le second onglet", None),
        ("assistant", "je regarde… depuis le second onglet", None),
    ]
    assert await _conversation(tab1) == full
    assert await _conversation(tab2) == full


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("panne du fournisseur", errors.COMPANION_PROVIDER_UNAVAILABLE),
        ("plante", errors.COMPANION_TURN_FAILED),
    ],
)
async def test_critere_5_tour_de_a_en_echec_b_part_quand_meme_l_erreur_reste_sur_a(
    app: FastAPI, gated: GatedRuntime, text: str, code: str
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with _post(app, ana, text, "a") as first:
            await first.until(_received(1))
            async with _post(app, ana, "et ensuite ?", "b") as second:
                await second.until(_received(1))
                gated.gate.set()
                await first.until(_ended)
                await second.until(_ended)
    finally:
        gated.gate.set()
    assert _kinds(first.payloads) == [("delta", None), ("error", code), ("done", None)]
    assert _types(second.payloads) == QUEUED_THEN_ANSWERED
    assert await _conversation(ana) == [
        ("user", text, None),
        ("assistant", "je regarde… ", code),
        ("user", "et ensuite ?", None),
        ("assistant", "je regarde… et ensuite ?", None),
    ]


async def test_critere_5_lancement_refuse_d_un_message_en_attente_le_suivant_part_quand_meme(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    real = CompanionSessions.stream

    async def refusing(
        self: CompanionSessions,
        user_id: uuid.UUID,
        companion_id: str,
        prompt: str,
        mcp_url: str,
        replay: str = "",
        space_id: uuid.UUID | None = None,
    ) -> AsyncIterator[CompanionEvent]:
        # Le fournisseur ne répond plus au moment où vient le tour du deuxième message.
        if prompt == "sera refusé":
            raise errors.CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE)
        return await real(self, user_id, companion_id, prompt, mcp_url, replay, space_id)

    monkeypatch.setattr(CompanionSessions, "stream", refusing)
    try:
        async with contextlib.AsyncExitStack() as stack:
            first = await stack.enter_async_context(_post(app, ana, "bonjour", "a"))
            await first.until(_received(1))
            second = await stack.enter_async_context(_post(app, ana, "sera refusé", "b"))
            await second.until(_received(1))
            third = await stack.enter_async_context(_post(app, ana, "puis celui-ci", "c"))
            await third.until(_received(1))
            gated.gate.set()
            for stream in (first, second, third):
                await stream.until(_ended)
    finally:
        gated.gate.set()
    # Jamais commencé : pas de `started` ; l'erreur, puis la fin.
    assert second.payloads == [
        {"type": "queued", "position": 1},
        {"type": "error", "code": errors.COMPANION_PROVIDER_UNAVAILABLE, "seq": 0},
        {"type": "done", "seq": 1},
    ]
    assert _types(third.payloads) == QUEUED_THEN_ANSWERED
    # Gael, 11/12/2026 : « je préfère qu'il apparaisse avec l'erreur ». Écrit à sa place
    # dans le fil, comme un message dont le tour échoue : le message, puis une réponse vide
    # qui porte l'erreur ; jamais envoyé au compagnon.
    assert await _conversation(ana) == [
        ("user", "bonjour", None),
        ("assistant", "je regarde… bonjour", None),
        ("user", "sera refusé", None),
        ("assistant", "", errors.COMPANION_PROVIDER_UNAVAILABLE),
        ("user", "puis celui-ci", None),
        ("assistant", "je regarde… puis celui-ci", None),
    ]
    assert "sera refusé" not in gated.prompts
    refused = await _turn_of(ana, "b")
    assert (refused["state"], refused["started"]) == ("done", False)
    assert await _journal_turns(app) == [
        ANSWERED,
        [("user", None), ("assistant", errors.COMPANION_PROVIDER_UNAVAILABLE)],
        ANSWERED,
    ]
    # Second tour de revue de Gael (point 2) : une session neuve reçoit les tours envoyés
    # au moteur, jamais le message dont le lancement a été refusé.
    assert await _unsent(ana) == [False, False, True, True, False, False]
    await app.state.companion_sessions.reset(await _user_id(app, "ana@example.org"), GITHUB_COPILOT)
    _events(await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "encore"}), 5))
    replayed = gated.prompts[-1]
    assert "User: bonjour" in replayed and "User: puis celui-ci" in replayed
    assert "sera refusé" not in replayed and replayed.endswith("encore")


async def test_premier_envoi_refuse_avant_son_tour_le_message_en_attente_part_quand_meme(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    real = CompanionSessions.stream
    opening, refuse_now = asyncio.Event(), asyncio.Event()

    async def slow_refusal(
        self: CompanionSessions,
        user_id: uuid.UUID,
        companion_id: str,
        prompt: str,
        mcp_url: str,
        replay: str = "",
        space_id: uuid.UUID | None = None,
    ) -> AsyncIterator[CompanionEvent]:
        if prompt == "premier":
            opening.set()
            await refuse_now.wait()
            raise errors.CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE)
        return await real(self, user_id, companion_id, prompt, mcp_url, replay, space_id)

    monkeypatch.setattr(CompanionSessions, "stream", slow_refusal)
    gated.gate.set()
    first = asyncio.create_task(
        ana.post(f"{BASE}/messages", json={"text": "premier", "client_turn_id": "a"})
    )
    await asyncio.wait_for(opening.wait(), 5)
    async with _post(app, ana, "second", "b") as second:
        await second.until(_received(1))
        assert second.payloads == [{"type": "queued", "position": 1}]
        refuse_now.set()
        refused = await asyncio.wait_for(first, 5)
        # Le premier refusé avant son tour, en HTTP, avant le flux ; écrit dans la
        # conversation (second tour de revue de Gael, point 3), et la réponse le dit.
        assert refused.status_code == 502
        assert refused.json() == {
            "error": errors.COMPANION_PROVIDER_UNAVAILABLE,
            "error_args": {"stored": True},
        }
        await second.until(_ended)
    assert _types(second.payloads) == QUEUED_THEN_ANSWERED
    # Écrit avant de rendre la réservation : le message en attente ne passe pas devant lui.
    assert await _conversation(ana) == [
        ("user", "premier", None),
        ("assistant", "", errors.COMPANION_PROVIDER_UNAVAILABLE),
        ("user", "second", None),
        ("assistant", "je regarde… second", None),
    ]
    assert await _unsent(ana) == [True, True, False, False]
    # La session neuve du second ne reçoit pas le message refusé (point 2).
    assert gated.prompts == ["second"]


@pytest.mark.parametrize(
    ("text", "code"),
    [
        # Le moteur lève l'expiration de son délai (lecture HTTP, appel d'outil).
        ("trop long", errors.COMPANION_TURN_FAILED),
        # Le moteur dit lui-même que son délai est dépassé (OpenAI : `APITimeoutError`).
        ("panne : délai dépassé", errors.COMPANION_PROVIDER_UNAVAILABLE),
    ],
)
async def test_critere_6_tour_qui_depasse_sa_duree_limite_termine_et_le_suivant_part(
    app: FastAPI, gated: GatedRuntime, text: str, code: str
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with _post(app, ana, text, "a") as first:
            await first.until(_received(1))
            async with _post(app, ana, "la suite", "b") as second:
                await second.until(_received(1))
                gated.gate.set()
                await first.until(_ended)
                await second.until(_ended)
    finally:
        gated.gate.set()
    # Terminé comme aujourd'hui : l'erreur, la fin, la réponse partielle rangée.
    assert _kinds(first.payloads) == [("delta", None), ("error", code), ("done", None)]
    assert _types(second.payloads) == QUEUED_THEN_ANSWERED
    assert await _conversation(ana) == [
        ("user", text, None),
        ("assistant", "je regarde… ", code),
        ("user", "la suite", None),
        ("assistant", "je regarde… la suite", None),
    ]


async def test_critere_6_tour_qui_ne_finit_jamais_nouvelle_conversation_le_termine_et_vide_la_file(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    # La porte reste fermée : le moteur ne finira jamais de lui-même.
    async with _post(app, ana, "bonjour", "a") as first:
        await first.until(_received(1))
        async with _post(app, ana, "en attente", "b") as second:
            await second.until(_received(1))
            cleared = await asyncio.wait_for(ana.delete(f"{BASE}/conversation"), 5)
            assert cleared.status_code == 204
            await first.until(_ended)
            await second.until(_ended)
    # Le message en attente est retiré de la file, et le flux le dit (critère 4 du volet).
    assert second.payloads == [
        {"type": "queued", "position": 1},
        {"type": "error", "code": errors.COMPANION_QUEUE_DROPPED, "seq": 0},
        {"type": "done", "seq": 1},
    ]
    assert _kinds(first.payloads) == [
        ("delta", None),
        ("error", errors.COMPANION_TURN_FAILED),
        ("done", None),
    ]
    # Gael, 11/12/2026 : le message retiré apparaît avec sa raison, dans la conversation
    # vidée — celle que la personne a sous les yeux après la remise à zéro. Le tour
    # interrompu, lui, part avec le vidage, comme avant.
    assert await _conversation(ana) == [
        ("user", "en attente", None),
        ("assistant", "", errors.COMPANION_QUEUE_DROPPED),
    ]
    # Rien ne part après coup : le message retiré n'est jamais envoyé au compagnon.
    gated.gate.set()
    await asyncio.sleep(0.05)
    assert gated.prompts == ["bonjour"] and len(gated.sessions) == 1
    assert await _journal_turns(app) == [
        [("user", None), ("assistant", errors.COMPANION_TURN_FAILED)],
        [("user", None), ("assistant", errors.COMPANION_QUEUE_DROPPED)],
    ]
    # La personne reprend la main.
    again = _events(await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "re"}), 5))
    assert again[-1]["type"] == "done" and not [e for e in again if e["type"] == "error"]
    # Second tour de revue de Gael (point 2) : la session neuve ne reçoit pas le message
    # retiré, jamais envoyé au moteur ; il reste montré dans le fil.
    assert gated.prompts[-1] == "re"
    assert await _unsent(ana) == [True, True, False, False]


async def test_message_retire_ecrit_apres_le_vidage_et_avant_la_fin_de_son_flux(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L'onglet qui a envoyé le message retiré relit la conversation à la fin de son flux :
    le message et sa raison y sont déjà, écrits après le vidage, jamais effacés par lui."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    seen: list[list[tuple[str, str, str | None]]] = []
    real_follow = TurnJob.follow

    async def watching(self: TurnJob, after: int = 0) -> AsyncIterator[dict[str, Any]]:
        async for payload in real_follow(self, after):
            if payload["type"] == "error":
                # Ce que voit l'onglet qui relit la conversation à cet instant.
                seen.append(await _conversation(ana))
            yield payload

    monkeypatch.setattr(TurnJob, "follow", watching)
    async with _post(app, ana, "bonjour", "a") as first:
        await first.until(_received(1))
        async with _post(app, ana, "un", "b") as one, _post(app, ana, "deux", "c") as two:
            await one.until(_received(1))
            await two.until(_received(1))
            cleared = await asyncio.wait_for(ana.delete(f"{BASE}/conversation"), 5)
            assert cleared.status_code == 204
            for stream in (first, one, two):
                await stream.until(_ended)
    dropped = [
        ("user", "un", None),
        ("assistant", "", errors.COMPANION_QUEUE_DROPPED),
        ("user", "deux", None),
        ("assistant", "", errors.COMPANION_QUEUE_DROPPED),
    ]
    assert await _conversation(ana) == dropped
    # À l'erreur de chaque message retiré, la conversation le montre déjà, dans l'ordre.
    assert seen[-2:] == [dropped[:2], dropped]


async def test_nouvelle_conversation_pendant_le_lancement_d_un_message_en_attente_rien_ne_reste(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le message en attente se lance (ouverture de la session) quand la personne vide la
    conversation d'un autre onglet : le vidage attend que ce lancement aboutisse, puis
    termine le tour lancé ; ni son message ni sa réponse ne restent après coup."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    real = CompanionSessions.stream
    launching, may_launch = asyncio.Event(), asyncio.Event()

    async def slow_launch(
        self: CompanionSessions,
        user_id: uuid.UUID,
        companion_id: str,
        prompt: str,
        mcp_url: str,
        replay: str = "",
        space_id: uuid.UUID | None = None,
    ) -> AsyncIterator[CompanionEvent]:
        if prompt == "en lancement":
            launching.set()
            await may_launch.wait()
        return await real(self, user_id, companion_id, prompt, mcp_url, replay, space_id)

    monkeypatch.setattr(CompanionSessions, "stream", slow_launch)
    async with _post(app, ana, "bonjour", "a") as first, _post(app, ana, "en lancement", "b") as b:
        await first.until(_received(1))
        await b.until(_received(1))
        gated.gate.set()
        await first.until(_ended)
        await asyncio.wait_for(launching.wait(), 5)
        cleared = asyncio.create_task(ana.delete(f"{BASE}/conversation"))
        await asyncio.sleep(0.05)
        may_launch.set()
        assert (await asyncio.wait_for(cleared, 10)).status_code == 204
        await b.until(_ended)
    assert await _conversation(ana) == []


async def test_critere_7_journal_chaque_appel_d_outil_sous_son_tour_sans_melange(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with _post(app, ana, "call list_spaces", "a") as first:
            await first.until(_received(1))
            async with _post(app, ana, "call list_spaces", "b") as second:
                await second.until(_received(1))
                # Le premier tour continue, et appelle maintenant son outil ; le second
                # appelle le sien une fois son tour venu.
                gated.gate.set()
                await first.until(_ended)
                await second.until(_ended)
    finally:
        gated.gate.set()
    assert _types(second.payloads)[:2] == ["queued", "started"]
    rows = await db_fetch(app, "SELECT kind FROM companion_journal ORDER BY id")
    # Le second message est rangé au journal dès sa réception, avant l'outil du premier…
    assert [r["kind"] for r in rows][:2] == ["user", "user"]
    # … et chaque appel d'outil sous son propre tour.
    called = [("user", None), ("tool", "list_spaces"), ("assistant", None)]
    assert await _journal_turns(app) == [called, called]


async def test_critere_8_personnes_differentes_aucune_attente_entre_elles(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    bob = await _ready(app, "bob@example.org", ["spaces:read"])
    try:
        async with _post(app, ana, "bonjour", "a") as first:
            await first.until(_received(1))
            async with _post(app, bob, "salut", "b") as other:
                await other.until(_received(1))
                # Bob n'attend pas Ana : son tour commence tout de suite.
                assert other.payloads == [{"type": "delta", "text": "je regarde… ", "seq": 0}]
                assert gated.most == 2
                gated.gate.set()
                await first.until(_ended)
                await other.until(_ended)
    finally:
        gated.gate.set()


async def _never_launched() -> Any:
    raise AssertionError("aucun lancement attendu")


async def _never_failed(_code: str, _shown_in: str) -> None:
    raise AssertionError("aucun échec attendu")


async def test_critere_8_compagnons_differents_aucune_attente_entre_eux() -> None:
    jobs, user = TurnJobs(), uuid.uuid4()
    try:
        assert jobs.admit((user, "compagnon-a"), _job("a"), _never_launched, _never_failed)
        assert jobs.admit((user, "compagnon-b"), _job("b"), _never_launched, _never_failed)
        # Le même compagnon, lui, fait attendre.
        assert not jobs.admit((user, "compagnon-a"), _job("c"), _never_launched, _never_failed)
    finally:
        await jobs.close_all()


async def test_critere_9_au_dela_de_trois_messages_en_attente_refus_clair_ecrit_dans_le_fil(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Second tour de revue de Gael (11/12/2026, point 3) : le refus « file pleine » est
    écrit dans la conversation, comme un message en attente qui échoue (le message, puis une
    réponse vide qui porte l'erreur), et la réponse le dit (`stored`). Jamais envoyé au
    compagnon, il n'est pas rejoué non plus (point 2)."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    texts = ["un", "deux", "trois", "quatre"]
    streams: list[OpenStream] = []
    try:
        async with contextlib.AsyncExitStack() as stack:
            for text in texts:
                stream = await stack.enter_async_context(_post(app, ana, text, text))
                await stream.until(_received(1))
                streams.append(stream)
            assert [s.payloads[0].get("position") for s in streams] == [None, 1, 2, 3]
            refused = await asyncio.wait_for(
                ana.post(f"{BASE}/messages", json={"text": "cinq", "client_turn_id": "cinq"}), 5
            )
            assert refused.status_code == 409
            assert refused.json() == {
                "error": errors.COMPANION_QUEUE_FULL,
                "error_args": {"max": 3, "stored": True},
            }
            assert (await _turn_of(ana, "cinq")) == {"state": "unknown"}
            # Écrit au moment du refus : après le message du tour en cours, avant sa réponse.
            assert await _conversation(ana) == [
                ("user", "un", None),
                ("user", "cinq", None),
                ("assistant", "", errors.COMPANION_QUEUE_FULL),
            ]
            assert await _unsent(ana) == [False, True, True]
            gated.gate.set()
            for stream in streams:
                await stream.until(_ended)
    finally:
        gated.gate.set()
    assert gated.prompts == texts
    # Le refus est rangé au journal, comme les autres refus d'avant le flux.
    assert (await _journal_turns(app))[4] == [
        ("user", None),
        ("assistant", errors.COMPANION_QUEUE_FULL),
    ]


async def test_changement_de_moteur_d_un_autre_onglet_message_retire_montre_chez_le_nouveau(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Changer de moteur vide la conversation de chaque moteur (ticket 6f84fe9f). Le
    message qui attendait son tour chez l'ancien est écrit, avec sa raison, dans la
    conversation du moteur choisi : celle que le volet montre ensuite."""
    admin = await choice_admin(app)
    await _accept(app)
    async with app.state.pool.acquire() as conn:
        await db_accept(conn, CLAUDE, None)
    connection_id = await choice_connection(admin)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with _post(app, ana, "bonjour", "a") as first:
        await first.until(_received(1))
        async with _post(app, ana, "en attente", "b") as second:
            await second.until(_received(1))
            # L'autre onglet choisit Claude pendant le tour.
            chosen = await asyncio.wait_for(
                ana.put(
                    CHOICE,
                    json={"companion_id": CLAUDE, "connection_id": connection_id, "model": MODEL},
                ),
                10,
            )
            assert chosen.status_code == 200, chosen.text
            await first.until(_ended)
            await second.until(_ended)
    assert _kinds(second.payloads)[1:] == [
        ("error", errors.COMPANION_QUEUE_DROPPED),
        ("done", None),
    ]
    assert await _conversation(ana) == []
    shown = (await ana.get(f"/api/companions/{CLAUDE}/conversation")).json()["messages"]
    assert [(m["role"], m["content"], m["error"]) for m in shown] == [
        ("user", "en attente", None),
        ("assistant", "", errors.COMPANION_QUEUE_DROPPED),
    ]
    assert gated.prompts == ["bonjour"]


def test_critere_10_nouveaux_codes_declares_et_file_pleine_rendue_en_409() -> None:
    for code in (errors.COMPANION_QUEUE_FULL, errors.COMPANION_QUEUE_DROPPED):
        assert code in errors.ERROR_CODES
        assert code in app_errors.ERROR_CODES
    assert companions_api._STATUS[errors.COMPANION_QUEUE_FULL] == 409


async def test_file_reglee_dans_le_compagnon_refus_au_dela_de_sa_longueur(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Retours de Gael du 11/12/2026 : la longueur de la file se règle dans le compagnon."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_settings (companion_id, queue_max) VALUES ($1, 1)",
            GITHUB_COPILOT,
        )
    try:
        async with _post(app, ana, "un", "un") as first, _post(app, ana, "deux", "deux") as two:
            await first.until(_received(1))
            await two.until(_received(1))
            assert two.payloads == [{"type": "queued", "position": 1}]
            refused = await asyncio.wait_for(
                ana.post(f"{BASE}/messages", json={"text": "trois", "client_turn_id": "trois"}), 5
            )
            assert refused.status_code == 409
            assert refused.json() == {
                "error": errors.COMPANION_QUEUE_FULL,
                "error_args": {"max": 1, "stored": True},
            }
            gated.gate.set()
            await first.until(_ended)
            await two.until(_ended)
    finally:
        gated.gate.set()
    assert gated.prompts == ["un", "deux"]


# --- Tour sans activité (retours de Gael du 11/12/2026, question 1) ---------------------
#
# « oui » à une limite : pas une durée totale, qui couperait les longs travaux du
# compagnon, mais un délai sans aucune activité (réglé dans le compagnon, 10 minutes par
# défaut). Ces tests réduisent le délai à quelques dixièmes de seconde, avec de vrais
# événements asyncio.

STALLED = errors.COMPANION_TURN_STALLED


def test_code_du_tour_sans_activite_declare() -> None:
    assert STALLED in errors.ERROR_CODES
    assert STALLED in app_errors.ERROR_CODES


async def test_tour_sans_activite_se_termine_se_range_et_le_message_en_attente_part() -> None:
    jobs, key = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT)
    closed: list[str] = []
    stored: list[tuple[str, str | None]] = []
    launched: list[str] = []
    gate = asyncio.Event()
    gate.set()

    async def frozen() -> AsyncIterator[CompanionEvent]:
        # Un premier fragment, puis plus rien, jamais : un moteur figé.
        try:
            yield CompanionEvent(type="delta", text="je regarde… ")
            await asyncio.Event().wait()
        finally:
            closed.append("figé")

    async def finish(recorder: ReplyRecorder) -> None:
        stored.append((recorder.content, recorder.error))

    async def launch() -> tuple[AsyncIterator[CompanionEvent], Any]:
        launched.append("b")
        return _held_open(gate), finish

    try:
        first = _job("a")
        first.idle_seconds = 0.2
        assert jobs.admit(key, first, _never_launched, _never_failed)
        loop = asyncio.get_running_loop()
        began = loop.time()
        jobs.start(key, first, frozen(), finish)
        queued = _job("b")
        assert not jobs.admit(key, queued, launch, _never_failed)
        assert first.task is not None
        await asyncio.wait_for(first.task, 3)
        # Arrêté une fois le délai passé sans activité, pas avant.
        assert 0.18 <= loop.time() - began < 2
        assert _kinds(first.events) == [("delta", None), ("error", STALLED), ("done", None)]
        # Rangé comme tout tour : réponse partielle et son erreur ; le moteur est fermé
        # (verrou de session, confirmations) avant ce rangement.
        assert stored[0] == ("je regarde… ", STALLED)
        assert closed == ["figé"]
        # La file repart : le message en attente prend son tour et va au bout.
        await asyncio.wait_for(queued.settled(), 3)
        assert launched == ["b"]
        assert [(e["type"]) for e in queued.events] == ["delta", "done"]
        assert stored[1] == ("…", None)
    finally:
        await jobs.close_all()


async def test_tour_lent_mais_actif_n_est_jamais_coupe() -> None:
    """Huit fragments espacés chacun de moins que le délai : le tour dure plus de deux
    fois le délai, et va au bout. Ce n'est pas une limite de durée totale."""
    jobs, key = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT)

    async def slow() -> AsyncIterator[CompanionEvent]:
        for index in range(8):
            await asyncio.sleep(0.15)
            yield CompanionEvent(type="delta", text=f"{index} ")
        yield CompanionEvent(type="done")

    job = _job("a")
    job.idle_seconds = 0.5
    jobs.start(key, job, slow(), _no_finish)
    assert job.task is not None
    await asyncio.wait_for(job.task, 5)
    assert _kinds(job.events) == [("delta", None)] * 8 + [("done", None)]


async def test_outil_d_ossie_en_cours_compte_comme_activite_et_le_delai_repart_de_sa_fin() -> None:
    jobs, key = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT)
    answered = asyncio.Event()

    async def waiting_on_tool() -> AsyncIterator[CompanionEvent]:
        yield CompanionEvent(type="tool_start", tool="list_spaces", tool_call_id="c1")
        # Le moteur attend le résultat de l'outil d'Ossie : aucun fragment pendant ce temps.
        await answered.wait()
        yield CompanionEvent(type="tool_end", tool_call_id="c1", success=True)
        # Puis il se fige.
        await asyncio.Event().wait()

    job = _job("a")
    job.idle_seconds = 0.2
    jobs.start(key, job, waiting_on_tool(), _no_finish)
    assert job.task is not None
    loop = asyncio.get_running_loop()
    try:
        with jobs.tool_running(key):
            # Trois fois le délai sans fragment, pendant que l'outil s'exécute : pas d'arrêt.
            await asyncio.sleep(0.6)
            assert not job.done
        ended = loop.time()
        answered.set()
        await asyncio.wait_for(job.task, 3)
        # Le délai repart de la fin de l'outil, pas du début du tour.
        assert loop.time() - ended >= 0.18
        assert _kinds(job.events) == [
            ("tool_start", None),
            ("tool_end", None),
            ("error", STALLED),
            ("done", None),
        ]
    finally:
        await jobs.close_all()


async def test_confirmation_en_attente_suspend_le_delai_qui_repart_en_entier_a_la_reponse() -> None:
    """Second tour de revue (Gael, 11/12/2026) : pendant qu'une écriture attend la
    confirmation de la personne, le tour n'est pas arrêté « sans activité », aussi long
    soit le temps de réponse ; le délai repart en entier à sa réponse."""
    jobs, key = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT)
    answered = asyncio.Event()

    async def asking() -> AsyncIterator[CompanionEvent]:
        yield CompanionEvent(type="tool_start", tool="resolve_merge", tool_call_id="c1")
        yield CompanionEvent(type="confirm", tool="resolve_merge", tool_call_id="c1")
        # Le moteur attend la réponse de la personne : aucun fragment pendant ce temps.
        await answered.wait()
        yield CompanionEvent(type="confirmed", tool_call_id="c1", success=True)
        # Puis il se fige.
        await asyncio.Event().wait()

    job = _job("a")
    job.idle_seconds = 0.2
    jobs.start(key, job, asking(), _no_finish)
    assert job.task is not None
    loop = asyncio.get_running_loop()
    try:
        # Trois fois le délai sans réponse de la personne : pas d'arrêt.
        await asyncio.sleep(0.6)
        assert not job.done
        replied = loop.time()
        answered.set()
        await asyncio.wait_for(job.task, 3)
        # Le délai repart de la réponse, en entier.
        assert loop.time() - replied >= 0.18
        assert _kinds(job.events) == [
            ("tool_start", None),
            ("confirm", None),
            ("confirmed", None),
            ("error", STALLED),
            ("done", None),
        ]
    finally:
        await jobs.close_all()


def _asked(stream: OpenStream) -> bool:
    return any(p["type"] == "confirm" for p in stream.payloads)


async def test_api_confirmation_plus_longue_que_le_delai_le_tour_va_au_bout(
    app: FastAPI, fake_runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Par l'API et les vraies confirmations : une écriture attend « Accepter » trois fois
    plus longtemps que le délai réglé ; le tour n'est pas coupé et va au bout."""
    await _writer_profile(app)
    _user_id, ana = await writer_ready(app, "ana@example.org")
    # 10 « minutes » par défaut, réduites à 1 s.
    monkeypatch.setattr(companions_api, "MINUTE_SECONDS", 0.1)
    async with _post(app, ana, f'call {WRITE} {{"path": "x.yaml"}}', "a") as sent:
        await sent.until(_asked)
        await asyncio.sleep(3.0)
        assert not sent.ended, sent.payloads
        call_id = next(p["tool_call_id"] for p in sent.payloads if p["type"] == "confirm")
        assert await _decide(ana, call_id, True) == 204
        await sent.until(_ended)
    assert _types(sent.payloads) == [
        "tool_start",
        "confirm",
        "confirmed",
        "tool_end",
        "message",
        "done",
    ]
    assert [m[2] for m in await _conversation(ana)] == [None, None]


async def test_delai_d_un_moteur_sans_rapport_reste_une_erreur_du_tour() -> None:
    """Un délai propre au moteur (TimeoutError levée par lui) n'est pas un tour sans
    activité : il reste `companion_turn_failed`, comme avant."""
    jobs, key = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT)

    async def engine_timeout() -> AsyncIterator[CompanionEvent]:
        yield CompanionEvent(type="delta", text="…")
        raise TimeoutError

    job = _job("a")
    job.idle_seconds = 5
    jobs.start(key, job, engine_timeout(), _no_finish)
    assert job.task is not None
    await asyncio.wait_for(job.task, 3)
    assert _kinds(job.events) == [
        ("delta", None),
        ("error", errors.COMPANION_TURN_FAILED),
        ("done", None),
    ]


async def _user_id(app: FastAPI, email: str) -> uuid.UUID:
    rows = await db_fetch(app, "SELECT id FROM users WHERE email = $1", email)
    user_id: uuid.UUID = rows[0]["id"]
    return user_id


async def test_api_tour_fige_termine_au_delai_regle_session_fermee_et_la_file_repart(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    # Réglé dans le compagnon : 3 « minutes », réduites à 0,5 s chacune pour le test (de
    # quoi admettre le second message avant l'arrêt, même sur une machine chargée).
    monkeypatch.setattr(companions_api, "MINUTE_SECONDS", 0.5)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_settings (companion_id, turn_idle_minutes) VALUES ($1, 3)",
            GITHUB_COPILOT,
        )
    key = (await _user_id(app, "ana@example.org"), GITHUB_COPILOT)
    try:
        # La porte du moteur reste fermée : le premier tour ne dira plus rien.
        async with _post(app, ana, "bonjour", "a") as first:
            await first.until(_received(1))
            running = app.state.companion_turn_jobs.find(key, "a")
            assert running.idle_seconds == pytest.approx(1.5)
            async with _post(app, ana, "et ensuite ?", "b") as second:
                await second.until(_received(1))
                assert second.payloads == [{"type": "queued", "position": 1}]
                await first.until(_ended)
                # Le message en attente part, sur une session neuve ; son moteur répond.
                gated.gate.set()
                await second.until(_ended)
    finally:
        gated.gate.set()
    assert _kinds(first.payloads) == [("delta", None), ("error", STALLED), ("done", None)]
    assert _types(second.payloads) == QUEUED_THEN_ANSWERED
    # Le moteur figé n'est pas réutilisé : sa session est fermée, le message suivant en
    # ouvre une autre, qui reçoit le fil stocké (le message figé et sa réponse partielle).
    assert gated.sessions[0].closed and len(gated.sessions) == 2
    assert gated.prompts[1].startswith("[Earlier messages of this conversation:]")
    assert "User: bonjour" in gated.prompts[1]
    assert gated.prompts[1].endswith("et ensuite ?")
    assert gated.most == 1
    # Le moteur de test répète ce qu'il reçoit : ici le fil rejoué puis le message.
    assert await _conversation(ana) == [
        ("user", "bonjour", None),
        ("assistant", "je regarde… ", STALLED),
        ("user", "et ensuite ?", None),
        ("assistant", f"je regarde… {gated.prompts[1]}", None),
    ]
    assert await _journal_turns(app) == [[("user", None), ("assistant", STALLED)], ANSWERED]


async def test_api_outil_d_ossie_plus_long_que_le_delai_le_tour_n_est_pas_coupe(
    app: FastAPI, fake_runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un outil d'Ossie qui s'exécute plus longtemps que le délai, par la vraie surface
    MCP : c'est de l'activité, le tour n'est pas coupé et va au bout."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    # 10 « minutes » par défaut, réduites à 0,8 s.
    monkeypatch.setattr(companions_api, "MINUTE_SECONDS", 0.08)
    original = IMPLEMENTATIONS["list_spaces"]

    async def slow(ctx: Any, args: Any) -> dict[str, Any]:
        await asyncio.sleep(2.5)  # plus de trois fois le délai, sans aucun fragment
        return await original.run(ctx, args)

    monkeypatch.setitem(IMPLEMENTATIONS, "list_spaces", Implementation(original.args_model, slow))
    events = _events(
        await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "call list_spaces"}), 10)
    )
    assert [e["type"] for e in events] == ["tool_start", "tool_end", "message", "done"]
    assert events[1]["success"] is True
    assert [m[0] for m in await _conversation(ana)] == ["user", "assistant"]
    assert (await _conversation(ana))[1][2] is None


# --- Reprise après coupure d'un message en attente (ticket b44dd67c) -------------------


async def test_navigateur_ferme_pendant_l_attente_le_message_part_et_se_suit_par_son_identifiant(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with _post(app, ana, "bonjour", "a") as first:
            await first.until(_received(1))
            async with _post(app, ana, "tu en es où ?", "b") as second:
                await second.until(_received(1))
                await second.cut()
            # Le navigateur parti n'a arrêté que sa lecture : le message attend toujours.
            assert (await _turn_of(ana, "b"))["state"] == "queued"
            overall = (await ana.get(f"{BASE}/turn")).json()
            assert (overall["state"], overall["client_turn_id"]) == ("running", "a")
            assert [
                (q["client_turn_id"], q["state"], q["position"], q["text"])
                for q in overall["queue"]
            ] == [("b", "queued", 1, "tu en es où ?")]
            assert await _turn_of(ana, "inconnu") == {"state": "unknown"}
            unknown = await ana.get(f"{BASE}/turn/events", params={"client_turn_id": "inconnu"})
            assert unknown.status_code == 404
            path = f"{BASE}/turn/events?client_turn_id=b"
            async with OpenStream(app, ana, "GET", path) as followed:
                await followed.until(_received(1))
                assert followed.payloads == [{"type": "queued", "position": 1}]
                gated.gate.set()
                await followed.until(_ended)
            await first.until(_ended)
    finally:
        gated.gate.set()
    assert _types(followed.payloads) == QUEUED_THEN_ANSWERED
    assert [content for _role, content, _error in await _conversation(ana)] == [
        "bonjour",
        "je regarde… bonjour",
        "tu en es où ?",
        "je regarde… tu en es où ?",
    ]


async def test_message_en_attente_parti_et_fini_pendant_la_coupure_reste_reconnu(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    try:
        async with _post(app, ana, "bonjour", "a") as first:
            await first.until(_received(1))
            async with _post(app, ana, "et ça ?", "b") as second:
                await second.until(_received(1))
                await second.cut()
            await first.cut()
    finally:
        gated.gate.set()
    done = await _until_done(ana, "b")
    assert (done["state"], done["started"], done["events"]) == ("done", True, 3)
    # Un tour plus récent est passé : `/turn` le désigne, mais le message en attente reste
    # reconnu par son identifiant — le volet revenu ne le renverra pas.
    _events(
        await asyncio.wait_for(
            ana.post(f"{BASE}/messages", json={"text": "c", "client_turn_id": "c"}), 5
        )
    )
    assert (await ana.get(f"{BASE}/turn")).json()["client_turn_id"] == "c"
    assert (await _turn_of(ana, "b"))["state"] == "done"
    rest = _payloads(
        (await ana.get(f"{BASE}/turn/events", params={"client_turn_id": "b", "after": 1})).text
    )
    assert [(p["type"], p.get("seq")) for p in rest] == [
        ("started", None),
        ("delta", 1),
        ("done", 2),
    ]


async def test_seuls_quelques_tours_finis_recents_restent_reconnus() -> None:
    jobs, key, gate = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT), asyncio.Event()
    gate.set()
    for index in range(RECENT_TURNS + 1):
        job = jobs.start(key, _job(f"c-{index}"), _held_open(gate), _no_finish)
        assert job.task is not None
        await asyncio.wait_for(job.task, 2)
    assert jobs.find(key, "c-0") is None
    assert all(jobs.find(key, f"c-{i}") is not None for i in range(1, RECENT_TURNS + 1))
    # Sans identifiant (navigateur d'avant), rien n'est retrouvé.
    assert jobs.find(key, "") is None


async def test_un_tour_retenu_fait_attendre_le_suivant_qui_part_des_qu_il_est_rendu() -> None:
    jobs, key, gate = TurnJobs(), (uuid.uuid4(), GITHUB_COPILOT), asyncio.Event()
    launched: list[str] = []

    async def launch() -> tuple[AsyncIterator[CompanionEvent], Any]:
        launched.append("b")
        return _held_open(gate), _no_finish

    try:
        assert jobs.admit(key, _job("a"), _never_launched, _never_failed)
        queued = _job("b")
        assert not jobs.admit(key, queued, launch, _never_failed)
        await asyncio.sleep(0.02)
        assert launched == [] and queued.state()["state"] == "queued"
        # Le tour retenu ne démarrera pas (refus de la session) : le suivant part.
        jobs.release(key)
        for _ in range(100):
            if launched:
                break
            await asyncio.sleep(0.01)
        assert launched == ["b"]
        assert jobs.get(key) is queued and queued.state()["state"] == "running"
        gate.set()
        assert queued.task is not None
        await asyncio.wait_for(queued.task, 2)
    finally:
        await jobs.close_all()


# --- Second tour de revue de Gael (11/12/2026) : refus écrits, messages jamais envoyés --
#
# Point 3 : un refus immédiat s'écrit dans la conversation, exactement comme un message en
# attente qui échoue. Point 2 : un message jamais envoyé au moteur (refusé, retiré,
# abandonné) n'est jamais rejoué en tête d'une session neuve ; un tour réellement envoyé,
# même en échec, l'est comme avant.


async def test_premier_message_refuse_alors_que_rien_ne_tourne_ecrit_avec_son_erreur(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    real = CompanionSessions.stream

    async def unavailable_once(
        self: CompanionSessions,
        user_id: uuid.UUID,
        companion_id: str,
        prompt: str,
        mcp_url: str,
        replay: str = "",
        space_id: uuid.UUID | None = None,
    ) -> AsyncIterator[CompanionEvent]:
        # Le moteur ne répond pas à l'ouverture de la session du premier message.
        if prompt == "en panne":
            raise errors.CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE)
        return await real(self, user_id, companion_id, prompt, mcp_url, replay, space_id)

    monkeypatch.setattr(CompanionSessions, "stream", unavailable_once)
    gated.gate.set()
    refused = await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "en panne"}), 5)
    # Toujours un refus HTTP avant le flux, avec son code ; `stored` dit au volet qu'il
    # est dans la conversation (la saisie se vide, aucune alerte).
    assert refused.status_code == 502
    assert refused.json() == {
        "error": errors.COMPANION_PROVIDER_UNAVAILABLE,
        "error_args": {"stored": True},
    }
    assert await _conversation(ana) == [
        ("user", "en panne", None),
        ("assistant", "", errors.COMPANION_PROVIDER_UNAVAILABLE),
    ]
    assert await _unsent(ana) == [True, True]
    assert await _journal_turns(app) == [
        [("user", None), ("assistant", errors.COMPANION_PROVIDER_UNAVAILABLE)]
    ]
    # La personne n'est pas laissée « occupée », et la session neuve ne reçoit pas le
    # message refusé (point 2).
    again = _events(await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "re"}), 5))
    assert again[-1]["type"] == "done" and not [e for e in again if e["type"] == "error"]
    assert gated.prompts == ["re"]


async def test_refus_venus_du_message_ou_d_un_droit_rien_n_est_ecrit(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Limite confirmée par Gael : un refus causé par le message lui-même (vide, trop long)
    ou par un droit manquant (403) garde le comportement actuel. Rien n'est écrit, la
    réponse ne dit pas `stored`, et le volet rend le texte à la saisie."""
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    # Compagnon pas (encore) accepté sur l'application : droit manquant.
    forbidden = await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "bonjour"}), 5)
    assert forbidden.status_code == 403
    assert forbidden.json() == {"error": errors.COMPANION_NOT_ACCEPTED, "error_args": {}}
    await _accept(app)
    for text, field in (
        ("", "companion_message_empty"),
        ("x" * (companions_api.MAX_PROMPT_CHARS + 1), "companion_message_too_long"),
    ):
        response = await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": text}), 5)
        assert response.status_code == 400, field
        assert "stored" not in response.json()["error_args"]
    # Compagnon inconnu : aucune conversation où l'écrire.
    unknown = await asyncio.wait_for(
        ana.post("/api/companions/inconnu/messages", json={"text": "bonjour"}), 5
    )
    assert unknown.status_code == 404
    assert "stored" not in unknown.json()["error_args"]
    assert await _conversation(ana) == []
    assert gated.prompts == []


async def test_message_abandonne_avant_le_moteur_montre_jamais_rejoue(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La session est fermée entre l'acceptation du tour et son premier pas (ticket
    1c640278) : le message, écrit au début de son tour, n'a jamais atteint le moteur. Il
    reste montré avec son erreur, mais la session neuve suivante ne le reçoit pas."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    real = CompanionSessions.stream

    async def closed_before_first_step(
        self: CompanionSessions,
        user_id: uuid.UUID,
        companion_id: str,
        prompt: str,
        mcp_url: str,
        replay: str = "",
        space_id: uuid.UUID | None = None,
    ) -> AsyncIterator[CompanionEvent]:
        events = await real(self, user_id, companion_id, prompt, mcp_url, replay, space_id)
        if prompt == "perdu":
            await self.reset(user_id, companion_id)
        return events

    monkeypatch.setattr(CompanionSessions, "stream", closed_before_first_step)
    gated.gate.set()
    lost = _events(await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "perdu"}), 5))
    assert [(e["type"], e.get("code")) for e in lost] == [
        ("error", errors.COMPANION_TURN_FAILED),
        ("done", None),
    ]
    assert await _conversation(ana) == [
        ("user", "perdu", None),
        ("assistant", "", errors.COMPANION_TURN_FAILED),
    ]
    assert await _unsent(ana) == [True, True]
    _events(await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "suite"}), 5))
    assert gated.prompts == ["suite"]
    assert len(gated.sessions) == 2 and gated.sessions[0].closed


# --- Troisième tour de revue de Gael (11/12/2026) : une réponse suit toujours sa question -
#
# Un refus « file pleine » survenu pendant un tour s'affiche après la réponse de ce tour,
# dans le fil enregistré (rechargement, autres onglets), et non plus entre la question et
# sa réponse. Il reste jamais envoyé, donc jamais rejoué au moteur.

QUEUE_FULL = errors.COMPANION_QUEUE_FULL


async def _companion_settings(app: FastAPI, queue_max: int, turn_idle_minutes: int = 10) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_settings (companion_id, queue_max, turn_idle_minutes) "
            "VALUES ($1, $2, $3)",
            GITHUB_COPILOT,
            queue_max,
            turn_idle_minutes,
        )


async def _refused_stored(http: AsyncClient, text: str) -> None:
    refused = await asyncio.wait_for(
        http.post(f"{BASE}/messages", json={"text": text, "client_turn_id": text}), 5
    )
    assert refused.status_code == 409, refused.text
    assert refused.json() == {"error": QUEUE_FULL, "error_args": {"max": 1, "stored": True}}


async def test_refus_pendant_un_tour_ranges_apres_sa_reponse_dans_leur_ordre(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    await _companion_settings(app, queue_max=1)
    try:
        async with contextlib.AsyncExitStack() as stack:
            first = await stack.enter_async_context(_post(app, ana, "un", "un"))
            await first.until(_received(1))
            second = await stack.enter_async_context(_post(app, ana, "deux", "deux"))
            await second.until(_received(1))
            # Deux refus pendant le tour de « un » : rangés dès maintenant (rechargement,
            # autres onglets)…
            await _refused_stored(ana, "trois")
            await _refused_stored(ana, "quatre")
            assert [m[1] for m in await _conversation(ana)] == ["un", "trois", "", "quatre", ""]
            gated.gate.set()
            await first.until(_ended)
            await second.until(_ended)
    finally:
        gated.gate.set()
    # … mais montrés après la réponse de ce tour, dans leur ordre ; le message en attente
    # vient ensuite, à son tour.
    assert await _conversation(ana) == [
        ("user", "un", None),
        ("assistant", "je regarde… un", None),
        ("user", "trois", None),
        ("assistant", "", QUEUE_FULL),
        ("user", "quatre", None),
        ("assistant", "", QUEUE_FULL),
        ("user", "deux", None),
        ("assistant", "je regarde… deux", None),
    ]
    assert await _unsent(ana) == [False, False, True, True, True, True, False, False]
    assert gated.prompts == ["un", "deux"]


@pytest.mark.parametrize("ending", ["échec", "sans activité"])
async def test_refus_pendant_un_tour_en_echec_ou_sans_activite_apres_sa_reponse(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    stalled = ending == "sans activité"
    if stalled:
        # 3 « minutes » sans activité, réduites à 0,5 s chacune.
        monkeypatch.setattr(companions_api, "MINUTE_SECONDS", 0.5)
        await _companion_settings(app, queue_max=1, turn_idle_minutes=3)
    else:
        await _companion_settings(app, queue_max=1)
    text, code = ("bonjour", STALLED) if stalled else ("plante", errors.COMPANION_TURN_FAILED)
    try:
        async with contextlib.AsyncExitStack() as stack:
            first = await stack.enter_async_context(_post(app, ana, text, "a"))
            await first.until(_received(1))
            second = await stack.enter_async_context(_post(app, ana, "et ensuite ?", "b"))
            await second.until(_received(1))
            await _refused_stored(ana, "refusé")
            if stalled:
                # La porte reste fermée : le tour finit sans activité, puis la suite part.
                await first.until(_ended)
            gated.gate.set()
            await first.until(_ended)
            await second.until(_ended)
    finally:
        gated.gate.set()
    assert _kinds(first.payloads) == [("delta", None), ("error", code), ("done", None)]
    stored = await _conversation(ana)
    assert stored[:4] == [
        ("user", text, None),
        ("assistant", "je regarde… ", code),
        ("user", "refusé", None),
        ("assistant", "", QUEUE_FULL),
    ]
    assert [m[:2] for m in stored[4:]] == [("user", "et ensuite ?"), ("assistant", stored[5][1])]
    assert stored[5][1].startswith("je regarde… ") and stored[5][2] is None
    # Jamais rejoué : une session neuve (après le tour figé) ne reçoit que le tour envoyé.
    assert "refusé" not in "".join(gated.prompts)


async def test_refus_pendant_l_ouverture_du_tour_range_apres_sa_reponse(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Le tour en cours s'ouvre encore (session lente) : sa question n'est pas encore
    rangée. Le refus attend qu'elle le soit, pour venir après sa réponse."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    await _companion_settings(app, queue_max=1)
    gated.may_open.clear()
    try:
        async with contextlib.AsyncExitStack() as stack:
            first = await stack.enter_async_context(_post(app, ana, "un", "un"))
            await asyncio.wait_for(gated.opening.wait(), 5)
            second = await stack.enter_async_context(_post(app, ana, "deux", "deux"))
            await second.until(_received(1))
            refusal = asyncio.create_task(_refused_stored(ana, "trois"))
            await asyncio.sleep(0.2)
            assert not refusal.done()
            gated.may_open.set()
            await asyncio.wait_for(refusal, 5)
            gated.gate.set()
            await first.until(_ended)
            await second.until(_ended)
    finally:
        gated.may_open.set()
        gated.gate.set()
    assert await _conversation(ana) == [
        ("user", "un", None),
        ("assistant", "je regarde… un", None),
        ("user", "trois", None),
        ("assistant", "", QUEUE_FULL),
        ("user", "deux", None),
        ("assistant", "je regarde… deux", None),
    ]


async def test_remise_a_zero_pendant_le_tour_ses_refus_reparaissent_apres_le_vidage(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Même règle que les messages retirés de la file (Gael, 11/12/2026, point 3) : les
    refus rangés pendant le tour remis à zéro reparaissent après le vidage, avec leur
    raison et dans leur ordre, puis les messages retirés. Ceux d'un tour d'avant partent
    avec le vidage. Tous restent jamais envoyés."""
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    await _companion_settings(app, queue_max=1)
    async with contextlib.AsyncExitStack() as stack:
        before = await stack.enter_async_context(_post(app, ana, "zéro", "zéro"))
        await before.until(_received(1))
        waiting = await stack.enter_async_context(_post(app, ana, "zéro bis", "zéro bis"))
        await waiting.until(_received(1))
        await _refused_stored(ana, "ancien refus")
        gated.gate.set()
        await before.until(_ended)
        await waiting.until(_ended)
    gated.gate.clear()
    async with contextlib.AsyncExitStack() as stack:
        first = await stack.enter_async_context(_post(app, ana, "un", "un"))
        await first.until(_received(1))
        second = await stack.enter_async_context(_post(app, ana, "deux", "deux"))
        await second.until(_received(1))
        await _refused_stored(ana, "trois")
        await _refused_stored(ana, "quatre")
        cleared = await asyncio.wait_for(ana.delete(f"{BASE}/conversation"), 5)
        assert cleared.status_code == 204
        await first.until(_ended)
        await second.until(_ended)
    assert await _conversation(ana) == [
        ("user", "trois", None),
        ("assistant", "", QUEUE_FULL),
        ("user", "quatre", None),
        ("assistant", "", QUEUE_FULL),
        ("user", "deux", None),
        ("assistant", "", errors.COMPANION_QUEUE_DROPPED),
    ]
    assert await _unsent(ana) == [True] * 6
    gated.gate.set()
    _events(await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "re"}), 5))
    assert gated.prompts == ["zéro", "zéro bis", "un", "re"]


async def test_changement_de_moteur_pendant_le_tour_ses_refus_montres_chez_le_nouveau(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Changer de moteur pendant le tour : ses refus reparaissent, avec leur raison, dans
    la conversation du moteur choisi, avant le message retiré de la file."""
    admin = await choice_admin(app)
    await _accept(app)
    async with app.state.pool.acquire() as conn:
        await db_accept(conn, CLAUDE, None)
    connection_id = await choice_connection(admin)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    await _companion_settings(app, queue_max=1)
    async with contextlib.AsyncExitStack() as stack:
        first = await stack.enter_async_context(_post(app, ana, "bonjour", "a"))
        await first.until(_received(1))
        second = await stack.enter_async_context(_post(app, ana, "en attente", "b"))
        await second.until(_received(1))
        await _refused_stored(ana, "refusé")
        # L'autre onglet choisit Claude pendant le tour.
        chosen = await asyncio.wait_for(
            ana.put(
                CHOICE,
                json={"companion_id": CLAUDE, "connection_id": connection_id, "model": MODEL},
            ),
            10,
        )
        assert chosen.status_code == 200, chosen.text
        await first.until(_ended)
        await second.until(_ended)
    assert await _conversation(ana) == []
    shown = (await ana.get(f"/api/companions/{CLAUDE}/conversation")).json()["messages"]
    assert [(m["role"], m["content"], m["error"], m["unsent"]) for m in shown] == [
        ("user", "refusé", None, True),
        ("assistant", "", QUEUE_FULL, True),
        ("user", "en attente", None, True),
        ("assistant", "", errors.COMPANION_QUEUE_DROPPED, True),
    ]
    assert gated.prompts == ["bonjour"]


# --- Pool épuisé au rangement d'un tour (ticket bcdd77c6, cas 4) ----------------------
#
# Un tour refusé ou interrompu a toujours sa ligne « réponse » au journal : pool épuisé au
# moment de l'écrire, elle est gardée et rangée au passage suivant (message suivant,
# maintenance), au lieu de laisser au journal un tour sans réponse.


async def _take_free(pool: Any) -> list[Any]:
    """Prend toutes les connexions libres du pool, et règle une attente courte : la prise
    suivante est refusée (`database_busy`) sans faire durer le test."""
    pool.acquire_timeout = 0.2
    held = []
    with contextlib.suppress(PoolBusyError):
        while True:
            held.append(await pool.acquire(timeout=0.2))
    return held


@pytest.mark.parametrize(
    ("text", "closed_with"),
    [
        # La session est refusée, et le refus ne peut s'écrire ni dans le fil ni au journal.
        ("en panne", errors.COMPANION_PROVIDER_UNAVAILABLE),
        # La session s'ouvre, et le message ne peut pas s'écrire dans le fil.
        ("ouverte", app_errors.DATABASE_BUSY),
    ],
)
async def test_pool_epuise_avant_le_tour_il_est_clos_au_journal_au_message_suivant(
    app: FastAPI,
    gated: GatedRuntime,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    closed_with: str,
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    pool = app.state.pool
    real = CompanionSessions.stream
    held: list[Any] = []

    async def then_busy(
        self: CompanionSessions,
        user_id: uuid.UUID,
        companion_id: str,
        prompt: str,
        mcp_url: str,
        replay: str = "",
        space_id: uuid.UUID | None = None,
    ) -> AsyncIterator[CompanionEvent]:
        if prompt == "re":
            return await real(self, user_id, companion_id, prompt, mcp_url, replay, space_id)
        events = None
        if prompt != "en panne":
            events = await real(self, user_id, companion_id, prompt, mcp_url, replay, space_id)
        # Toutes les connexions sont prises juste après l'ouverture de la session.
        held.extend(await _take_free(pool))
        if events is None:
            raise errors.CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE)
        return events

    monkeypatch.setattr(CompanionSessions, "stream", then_busy)
    gated.gate.set()
    try:
        refused = await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": text}), 10)
    finally:
        for conn in held:
            await pool.release(conn)
    # Le refus dit la cause : rien n'est écrit dans le fil, la saisie rend le texte.
    assert refused.status_code == 503
    assert refused.json() == {"error": app_errors.DATABASE_BUSY, "error_args": {}}
    assert await _conversation(ana) == []
    # La ligne « réponse » attend de pouvoir s'écrire ; le message suivant la range d'abord.
    again = _events(await asyncio.wait_for(ana.post(f"{BASE}/messages", json={"text": "re"}), 5))
    assert again[-1]["type"] == "done" and not [e for e in again if e["type"] == "error"]
    assert await _journal_turns(app) == [[("user", None), ("assistant", closed_with)], ANSWERED]


async def test_pool_epuise_a_la_fin_du_tour_la_maintenance_range_sa_reponse_au_journal(
    app: FastAPI, gated: GatedRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    pool = app.state.pool
    held: list[Any] = []
    try:
        async with OpenStream(app, ana, "POST", f"{BASE}/messages", {"text": "bonjour"}) as sent:
            await sent.until(_received(1))
            # Le tour finit alors que toutes les connexions sont prises : rien à ranger.
            held = await _take_free(pool)
            gated.gate.set()
            await sent.until(_ended)
    finally:
        gated.gate.set()
        for conn in held:
            await pool.release(conn)
    assert sent.payloads[-1]["type"] == "done"
    assert await _journal_turns(app) == [[("user", None)]]
    # Le passage suivant de la maintenance range la ligne « réponse » gardée, une fois.
    await app_module._purge_once(app)
    await app_module._purge_once(app)
    rows = await db_fetch(app, "SELECT kind, content, error FROM companion_journal ORDER BY id")
    assert [(r["kind"], r["content"], r["error"]) for r in rows] == [
        ("user", "bonjour", None),
        ("assistant", "je regarde… bonjour", None),
    ]
