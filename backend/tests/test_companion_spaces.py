"""Une conversation par espace avec chaque compagnon (ticket b8198b6f, Gael 27/12/2026) :
changer d'espace change de conversation, l'agent sait dans lequel il travaille et ne porte
rien de l'un dans l'autre ; une seule réponse à la fois, tous espaces confondus ; l'espace
vient du navigateur, il n'est jamais cru."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT
from ossie_studio.companions.conversation import db_add_message, db_list_messages
from ossie_studio.companions.runtime import (
    CompanionEvent,
    EngineModel,
    SessionSpec,
    ToolRequest,
)
from ossie_studio.companions.sessions import SPACES_ALIVE
from ossie_studio.companions.spaces import resolve_other_space
from ossie_studio.crypto import SecretValue
from ossie_studio.spaces.user_rights import db_grant_creator_rights
from tests.space_connection_helpers import insert_space
from tests.test_companion_turns import (
    GatedRuntime,
    GatedSession,
    OpenStream,
    _ended,
    _received,
    _types,
)
from tests.test_companions import (
    GOOD,
    FakeRuntime,
    _accept,
    _browser,
    _events,
    _link,
    _person,
)

BASE = f"/api/companions/{GITHUB_COPILOT}"
CHOICE = "/api/me/companion-choice"


@dataclass(frozen=True)
class Shop:
    """Une personne avec un compagnon, et les espaces de deux librairies."""

    http: AsyncClient
    user_id: uuid.UUID
    north: str
    south: str


async def _spaces(app: FastAPI, *names: str) -> list[str]:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ('depot', 's', 'github', '\\x00') ON CONFLICT DO NOTHING"
        )
        like = await conn.fetchval(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status) "
            "VALUES ('depot', $1, 'github', $1, 'depot', 'i', 'valid') RETURNING id",
            f"https://{uuid.uuid4().hex[:8]}.example.org",
        )
        return [
            str(
                await insert_space(
                    conn,
                    name=f"Librairie {name}",
                    slug=name,
                    like=like,
                    repo_url=f"https://example.org/acme/{name}",
                )
            )
            for name in names
        ]


async def _shop(app: FastAPI) -> Shop:
    north, south = await _spaces(app, "nord", "sud")
    await _accept(app)
    user_id = await _person(app, "ana@example.org", ["spaces:read"])
    await _link(app, user_id, GOOD)
    return Shop(await _browser(app, "ana@example.org"), user_id, north, south)


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


@pytest.fixture
def gated(app: FastAPI) -> GatedRuntime:
    fake = GatedRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


def _body(text: str, space_id: str | None) -> dict[str, Any]:
    context = {"screen": "/sources", **({"space_id": space_id} if space_id else {})}
    return {"text": text, "context": context, "client_turn_id": text}


async def _say(http: AsyncClient, text: str, space_id: str | None) -> Response:
    return await asyncio.wait_for(http.post(f"{BASE}/messages", json=_body(text, space_id)), 10)


def _stream(app: FastAPI, http: AsyncClient, text: str, space_id: str | None) -> OpenStream:
    return OpenStream(app, http, "POST", f"{BASE}/messages", _body(text, space_id))


def _in(space_id: str | None) -> dict[str, str]:
    return {"space_id": space_id} if space_id else {}


async def _conversation(http: AsyncClient, space_id: str | None) -> list[dict[str, Any]]:
    response = await http.get(f"{BASE}/conversation", params=_in(space_id))
    assert response.status_code == 200, response.text
    messages: list[dict[str, Any]] = response.json()["messages"]
    return messages


async def _asked(http: AsyncClient, space_id: str | None) -> list[str]:
    """Les messages de la personne dans cette conversation."""
    return [m["content"] for m in await _conversation(http, space_id) if m["role"] == "user"]


def _heard(events: list[dict[str, Any]]) -> str:
    """Tout ce que le moteur a reçu : la session simulée le renvoie mot pour mot."""
    return "".join(str(e["text"]) for e in events if e["type"] == "delta")


async def _until_done(http: AsyncClient, client_turn_id: str) -> None:
    async with asyncio.timeout(10):
        while True:
            state = (
                await http.get(f"{BASE}/turn", params={"client_turn_id": client_turn_id})
            ).json()
            if state["state"] == "done":
                return
            await asyncio.sleep(0.02)


# --- Une conversation par espace ------------------------------------------------------


async def test_chaque_espace_a_sa_conversation_et_l_agent_n_en_melange_aucune(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    shop = await _shop(app)
    _events(await _say(shop.http, "range les romans", shop.north))
    assert await _conversation(shop.http, shop.south) == []

    # Tout de suite après, sans redémarrage ni attente : l'autre espace ne sait rien.
    heard = _heard(_events(await _say(shop.http, "que t'ai-je dit ?", shop.south)))
    assert "romans" not in heard and "Earlier messages" not in heard

    assert await _asked(shop.http, shop.north) == ["range les romans"]
    assert await _asked(shop.http, shop.south) == ["que t'ai-je dit ?"]
    # Chaque espace a sa session du moteur ; revenir au premier reprend la sienne.
    assert len(fake_runtime.sessions) == 2
    _events(await _say(shop.http, "et ensuite ?", shop.north))
    assert len(fake_runtime.sessions) == 2 and not fake_runtime.sessions[0].closed


async def test_apres_un_redemarrage_chaque_espace_reprend_la_sienne(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    shop = await _shop(app)
    _events(await _say(shop.http, "range les romans", shop.north))
    _events(await _say(shop.http, "trie les cartes", shop.south))
    await app.state.companion_sessions.close_all()

    heard = _heard(_events(await _say(shop.http, "continue", shop.north)))
    assert "User: range les romans" in heard and "cartes" not in heard


async def test_le_message_nomme_l_espace_et_le_journal_le_garde(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    shop = await _shop(app)
    for space_id, named in (
        (shop.north, 'space nord (name "Librairie nord")'),
        (shop.south, 'space sud (name "Librairie sud")'),
        (None, "no space selected"),
    ):
        heard = _heard(_events(await _say(shop.http, "bonjour", space_id)))
        assert f"[Ossie-studio context: {named}; screen /sources]\n\nbonjour" in heard
        async with app.state.pool.acquire() as conn:
            prompt = await conn.fetchval(
                "SELECT prompt FROM companion_journal WHERE kind = 'user' ORDER BY id DESC LIMIT 1"
            )
        assert named in prompt


async def test_deux_compagnons_dans_le_meme_espace_ne_se_melangent_pas(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    shop = await _shop(app)
    _events(await _say(shop.http, "bonjour", shop.north))
    other = await shop.http.get(f"/api/companions/{CLAUDE}/conversation", params=_in(shop.north))
    assert other.json() == {"messages": [], "other_conversations": True}


async def test_sans_espace_visible_le_volet_reste_utilisable(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _spaces(app, "nord")
    await _accept(app)
    await _link(app, await _person(app, "leo@example.org", []), GOOD)
    leo = await _browser(app, "leo@example.org")
    assert await _conversation(leo, None) == []
    assert "no space selected" in _heard(_events(await _say(leo, "bonjour", None)))
    assert await _asked(leo, None) == ["bonjour"]


async def test_les_sessions_ouvertes_sont_bornees_et_l_espace_quitte_garde_son_fil(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    """Un moteur ouvert occupe de la mémoire : la session la moins récente se ferme, son
    espace reprend son fil, rejoué, à la suivante."""
    shop = await _shop(app)
    more = await _spaces(app, *(f"ville-{n}" for n in range(SPACES_ALIVE - 1)))
    for space_id in (shop.north, shop.south, *more):
        _events(await _say(shop.http, "bonjour", space_id))
    assert [s.closed for s in fake_runtime.sessions] == [True] + [False] * SPACES_ALIVE
    heard = _heard(_events(await _say(shop.http, "me revoilà", shop.north)))
    assert "User: bonjour" in heard


# --- Une seule réponse à la fois, tous espaces confondus -------------------------------


async def test_changer_d_espace_pendant_une_reponse(app: FastAPI, gated: GatedRuntime) -> None:
    """La réponse va au bout dans son espace ; un message envoyé ailleurs attend son tour, et
    chacun est rangé chez lui."""
    shop = await _shop(app)
    async with _stream(app, shop.http, "au nord", shop.north) as north:
        await north.until(_received(1))
        async with _stream(app, shop.http, "au sud", shop.south) as south:
            await south.until(_received(1))
            assert south.payloads[0] == {"type": "queued", "position": 1}
            # Le volet sait où l'agent répond : chaque tour dit son espace.
            state = (await shop.http.get(f"{BASE}/turn")).json()
            assert (state["state"], state["space_id"]) == ("running", shop.north)
            assert [q["space_id"] for q in state["queue"]] == [shop.south]
            assert await _asked(shop.http, shop.north) == ["au nord"]
            assert await _conversation(shop.http, shop.south) == []
            gated.gate.set()
            await _until_done(shop.http, "au sud")
            assert _types(south.payloads)[:2] == ["queued", "started"]
    assert gated.most == 1
    for space_id, text in ((shop.north, "au nord"), (shop.south, "au sud")):
        stored = await _conversation(shop.http, space_id)
        assert [m["role"] for m in stored] == ["user", "assistant"]
        assert stored[0]["content"] == text and stored[1]["content"].endswith(text)


async def test_l_espace_d_un_message_en_attente_est_celui_de_son_envoi(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """La page regardée aussi (`get_current_page`) : celle du tour en cours, même si la
    personne a déjà écrit d'un autre espace."""
    shop = await _shop(app)

    async def page_space() -> uuid.UUID | None:
        async with app.state.pool.acquire() as conn:
            space_id: uuid.UUID | None = await conn.fetchval(
                "SELECT space_id FROM companion_pages WHERE user_id = $1", shop.user_id
            )
            return space_id

    async with _stream(app, shop.http, "un", shop.south) as first:
        await first.until(_received(1))
        async with (
            _stream(app, shop.http, "deux", shop.north) as second,
            _stream(app, shop.http, "trois", shop.south) as third,
        ):
            await second.until(_received(1))
            await third.until(_received(1))
            assert str(await page_space()) == shop.south
            gated.gate.set()
            await _until_done(shop.http, "trois")
    assert await _asked(shop.http, shop.north) == ["deux"]
    assert sorted(await _asked(shop.http, shop.south)) == ["trois", "un"]
    heard = next(p for p in gated.prompts if p.endswith("deux"))
    assert "space nord" in heard


class CallingRuntime(GatedRuntime):
    """Le moteur retenu, dont les sessions lisent la demande « call … » derrière la ligne de
    contexte que le serveur place en tête de chaque message."""

    async def open(self, spec: SessionSpec) -> GatedSession:
        session = await super().open(spec)
        real = session.send
        session.send = lambda prompt: real(prompt[prompt.rfind("call ") :])  # type: ignore[method-assign]
        return session


async def test_chaque_appel_d_outil_reste_rattache_a_son_tour(app: FastAPI) -> None:
    runtime = app.state.companion_runtimes[GITHUB_COPILOT] = CallingRuntime(app)
    shop = await _shop(app)
    async with _stream(app, shop.http, "call list_spaces", shop.north) as north:
        await north.until(_received(1))
        async with _stream(app, shop.http, "call get_current_page", shop.south) as south:
            await south.until(_received(1))
            runtime.gate.set()
            await _until_done(shop.http, "call get_current_page")
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT u.context, t.tool FROM companion_journal u JOIN companion_journal t "
            "USING (turn_id) WHERE u.kind = 'user' AND t.kind = 'tool' ORDER BY t.id"
        )
    assert [(shop.north in str(row["context"]), row["tool"]) for row in rows] == [
        (True, "list_spaces"),
        (False, "get_current_page"),
    ]
    # `get_current_page` dit l'espace du tour, pas celui du tour d'avant.
    assert '"sud"' in str(await _conversation(shop.http, shop.south))


async def test_nouvelle_conversation_ne_touche_pas_aux_autres_espaces(
    app: FastAPI, gated: GatedRuntime
) -> None:
    shop = await _shop(app)
    gated.gate.set()
    _events(await _say(shop.http, "avant", shop.north))
    gated.gate.clear()
    async with _stream(app, shop.http, "en cours", shop.south) as running:
        await running.until(_received(1))
        async with (
            _stream(app, shop.http, "retiré", shop.north) as dropped,
            _stream(app, shop.http, "attend encore", shop.south) as waiting,
        ):
            await dropped.until(_received(1))
            await waiting.until(_received(1))
            cleared = await asyncio.wait_for(
                shop.http.delete(f"{BASE}/conversation", params=_in(shop.north)), 5
            )
            assert cleared.status_code == 204
            await dropped.until(_ended_with(errors.COMPANION_QUEUE_DROPPED))
            # La réponse du sud court toujours, et son message suivant garde sa place.
            state = (await shop.http.get(f"{BASE}/turn")).json()
            assert (state["state"], state["text"]) == ("running", "en cours")
            assert [q["text"] for q in state["queue"]] == ["attend encore"]
            gated.gate.set()
            await _until_done(shop.http, "attend encore")
    assert [(m["content"], m["error"]) for m in await _conversation(shop.http, shop.north)] == [
        ("retiré", None),
        ("", errors.COMPANION_QUEUE_DROPPED),
    ]
    south = await _conversation(shop.http, shop.south)
    assert [m["content"] for m in south if m["role"] == "user"] == ["en cours", "attend encore"]
    assert [m["error"] for m in south] == [None] * 4


def _ended_with(code: str) -> Any:
    return lambda stream: any(p.get("code") == code for p in stream.payloads)


async def test_nouvelle_conversation_interrompt_la_reponse_de_son_espace(
    app: FastAPI, gated: GatedRuntime
) -> None:
    shop = await _shop(app)
    async with _stream(app, shop.http, "au nord", shop.north) as running:
        await running.until(_received(1))
        cleared = await asyncio.wait_for(
            shop.http.delete(f"{BASE}/conversation", params=_in(shop.north)), 5
        )
        assert cleared.status_code == 204
        await _wait_end(running)
    assert await _conversation(shop.http, shop.north) == []


async def _wait_end(stream: OpenStream) -> None:
    async with asyncio.timeout(5):
        while not _ended(stream):  # noqa: ASYNC110 — un flux ASGI, sans événement de fin
            await asyncio.sleep(0.01)


# --- Changer de moteur ou de modèle -----------------------------------------------------


async def test_changer_de_modele_vide_tous_les_espaces(
    app: FastAPI, gated: GatedRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Décision 2 de Gael : le choix vaut pour la personne. Les messages qui attendaient
    reparaissent avec leur raison, chacun dans son espace."""
    shop = await _shop(app)
    gated.gate.set()
    _events(await _say(shop.http, "un", shop.north))
    _events(await _say(shop.http, "deux", shop.south))
    here = (await shop.http.get(f"{BASE}/conversation", params=_in(shop.north))).json()
    assert here["other_conversations"] is True
    gated.gate.clear()
    async with _stream(app, shop.http, "en cours", shop.north) as running:
        await running.until(_received(1))
        async with _stream(app, shop.http, "attend", shop.south) as waiting:
            await waiting.until(_received(1))
            await _change_engine(app, shop, monkeypatch)
    assert await _conversation(shop.http, shop.north) == []
    assert [(m["content"], m["error"]) for m in await _conversation(shop.http, shop.south)] == [
        ("attend", None),
        ("", errors.COMPANION_QUEUE_DROPPED),
    ]


async def _change_engine(app: FastAPI, shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    """La personne prend un autre modèle dans le volet, par la vraie route."""

    async def models(self: FakeRuntime, token: SecretValue) -> list[EngineModel]:
        return [EngineModel("modele-b", "Modèle B")]

    monkeypatch.setattr(FakeRuntime, "models", models)
    body = {"companion_id": GITHUB_COPILOT, "model": "modele-b"}
    changed = await asyncio.wait_for(shop.http.put(CHOICE, json=body), 10)
    assert changed.status_code == 200, changed.text


async def test_aucune_autre_conversation_rien_a_confirmer(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    shop = await _shop(app)
    empty = {"messages": [], "other_conversations": False}
    for space_id in (shop.north, shop.south):
        response = await shop.http.get(f"{BASE}/conversation", params=_in(space_id))
        assert response.json() == empty


# --- L'espace n'est jamais cru -----------------------------------------------------------


async def _team_access(app: FastAPI, user_id: uuid.UUID, space_id: str) -> uuid.UUID:
    """La personne voit cet espace par une équipe ; rend l'équipe."""
    async with app.state.pool.acquire() as conn:
        team: uuid.UUID = await conn.fetchval(
            "INSERT INTO teams (name, slug, origin) VALUES ('t', 't', 'manual') RETURNING id"
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            user_id,
            team,
        )
        await conn.execute(
            "INSERT INTO profiles (name, capabilities) VALUES ('lecteur', '{spaces:read}')"
        )
    await _attach(app, team, space_id, True)
    return team


async def _attach(app: FastAPI, team: uuid.UUID, space_id: str, attached: bool) -> None:
    async with app.state.pool.acquire() as conn:
        if attached:
            await conn.execute(
                "INSERT INTO space_team_profiles (space_id, team_id, profile_id) "
                "SELECT $1, $2, id FROM profiles WHERE name = 'lecteur'",
                uuid.UUID(space_id),
                team,
            )
        else:
            await conn.execute(
                "DELETE FROM space_team_profiles WHERE space_id = $1", uuid.UUID(space_id)
            )


async def test_espace_inconnu_supprime_ou_cache_le_meme_refus_partout(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    hidden, deleted, seen = await _spaces(app, "cache", "parti", "vu")
    await _accept(app)
    user_id = await _person(app, "leo@example.org", [])
    await _link(app, user_id, GOOD)
    await _team_access(app, user_id, seen)
    leo = await _browser(app, "leo@example.org")
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM git_spaces WHERE id = $1", uuid.UUID(deleted))
    refusals = set()
    for space_id in (hidden, deleted, str(uuid.uuid4())):
        for response in (
            await leo.get(f"{BASE}/conversation", params=_in(space_id)),
            await leo.delete(f"{BASE}/conversation", params=_in(space_id)),
            await _say(leo, "bonjour", space_id),
        ):
            refusals.add((response.status_code, response.text))
    assert len(refusals) == 1
    status, text = refusals.pop()
    assert status == 404 and "space_not_found" in text
    # Rien n'est écrit nulle part, ni au journal ni dans une conversation.
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM companion_messages") == 0
        assert await conn.fetchval("SELECT count(*) FROM companion_journal") == 0
    _events(await _say(leo, "bonjour", seen))


async def test_acces_retire_puis_rendu(app: FastAPI, gated: GatedRuntime) -> None:
    """L'accès retiré pendant une réponse et un message en attente : plus rien ne se lit ni
    ne se continue, API comprise ; rendu, la conversation est là."""
    (seen,) = await _spaces(app, "vu")
    await _accept(app)
    user_id = await _person(app, "leo@example.org", [])
    await _link(app, user_id, GOOD)
    team = await _team_access(app, user_id, seen)
    leo = await _browser(app, "leo@example.org")
    async with _stream(app, leo, "secret de caisse", seen) as running:
        await running.until(_received(1))
        async with _stream(app, leo, "attend", seen) as waiting:
            await waiting.until(_received(1))
            await _attach(app, team, seen, False)

            state = await leo.get(f"{BASE}/turn")
            assert state.json() == {"state": "idle"}
            for params in ({}, {"client_turn_id": "secret de caisse"}):
                events = await leo.get(f"{BASE}/turn/events", params=params)
                assert events.status_code == 404 and "caisse" not in events.text
            named = await leo.get(f"{BASE}/turn", params={"client_turn_id": "secret de caisse"})
            assert named.status_code == 404 and named.json()["error"] == "space_not_found"
            assert (await leo.get(f"{BASE}/conversation", params=_in(seen))).status_code == 404

            gated.gate.set()
            # Son tour venu, le message en attente ne part pas : l'espace est revérifié.
            await _wait_end(waiting)
            assert [p.get("code") for p in waiting.payloads if p["type"] == "error"] == [
                "space_not_found"
            ]
    assert len(gated.prompts) == 1
    await _attach(app, team, seen, True)
    stored = await _conversation(leo, seen)
    assert [m["content"] for m in stored if m["role"] == "user"] == ["secret de caisse", "attend"]


async def _owner(app: FastAPI, space_id: str) -> AsyncClient:
    """Une autre personne, qui a créé l'espace et peut le supprimer."""
    owner = await _person(app, "cheffe@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        await db_grant_creator_rights(conn, uuid.UUID(space_id), owner)
    return await _browser(app, "cheffe@example.org")


async def test_supprimer_un_espace_arrete_sa_reponse_sans_erreur_et_efface_son_fil(
    app: FastAPI, gated: GatedRuntime
) -> None:
    shop = await _shop(app)
    owner = await _owner(app, shop.north)
    gated.gate.set()
    _events(await _say(shop.http, "au sud", shop.south))
    gated.gate.clear()
    async with _stream(app, shop.http, "au nord", shop.north) as running:
        await running.until(_received(1))
        async with _stream(app, shop.http, "attend au nord", shop.north) as waiting:
            await waiting.until(_received(1))
            gone = await asyncio.wait_for(owner.delete(f"/api/spaces/{shop.north}"), 10)
            assert gone.status_code == 204, gone.text
            await _wait_end(running)
            await _wait_end(waiting)
        assert _types(running.payloads)[-2:] == ["error", "done"]
        assert waiting.payloads[-2]["code"] == "space_not_found"
    async with app.state.pool.acquire() as conn:
        spaces = await conn.fetch("SELECT DISTINCT space_id FROM companion_messages")
        assert [str(r["space_id"]) for r in spaces] == [shop.south]
        # Le journal garde les trois messages, chacun avec sa fin.
        kinds = [r["kind"] for r in await conn.fetch("SELECT kind FROM companion_journal")]
        assert kinds.count("user") == 3 and kinds.count("assistant") == 3
    # La file repart : l'autre espace n'est pas bloqué.
    gated.gate.set()
    _events(await _say(shop.http, "toujours là ?", shop.south))


async def test_espace_supprime_pendant_l_ouverture_de_la_session(
    app: FastAPI, gated: GatedRuntime
) -> None:
    """Ni 500, ni session orpheline, ni personne « occupée » ensuite."""
    shop = await _shop(app)
    owner = await _owner(app, shop.north)
    gated.may_open.clear()
    sending = asyncio.create_task(_say(shop.http, "au nord", shop.north))
    await asyncio.wait_for(gated.opening.wait(), 5)
    assert (await owner.delete(f"/api/spaces/{shop.north}")).status_code == 204
    gated.may_open.set()
    refused = await asyncio.wait_for(sending, 5)
    assert refused.status_code == 404 and refused.json()["error"] == "space_not_found"
    assert [s.closed for s in gated.sessions] == [True]
    gated.gate.set()
    _events(await _say(shop.http, "au sud", shop.south))


# --- Écrire dans un autre espace -----------------------------------------------------------


async def test_une_ecriture_dans_un_autre_espace_le_nomme(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    """Décision 4 : permise si la personne la demande, signalée sur la carte. L'espace se
    reconnaît comme le fait l'outil : par slug ou identifiant, sans regarder la casse."""
    shop = await _shop(app)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_profiles (name, slug, primitives) "
            "VALUES ('Écriture', 'ecriture', '{resolve_merge}')"
        )
    await _link(app, shop.user_id, GOOD, profile="ecriture")
    sessions = app.state.companion_sessions
    south = {"slug": "sud", "name": "Librairie sud"}
    for named, expected in (
        ("nord", None),
        (shop.north, None),
        ("SUD", south),
        (shop.south, south),
        ("inconnu", None),
    ):
        events: AsyncIterator[CompanionEvent] = await sessions.stream(
            shop.user_id,
            GITHUB_COPILOT,
            f'call resolve_merge {{"space": "{named}"}}',
            "http://test/mcp",
            "",
            uuid.UUID(shop.north),
        )
        async for event in events:
            if event.type == "confirm":
                assert event.other_space == expected, named
                assert event.payload().get("other_space") == expected
                assert sessions.resolve_confirmation(
                    shop.user_id, GITHUB_COPILOT, str(event.tool_call_id), False
                )


async def test_repondre_a_une_remarque_d_un_autre_espace_le_nomme(app: FastAPI) -> None:
    """La seule écriture sans argument d'espace : la remarque appartient au sien. D'un espace
    que la personne ne voit pas, rien n'est dit — l'outil refusera."""
    shop = await _shop(app)
    leo = await _person(app, "leo@example.org", [])

    async def named(user_id: uuid.UUID, remark: str) -> dict[str, str] | None:
        request = ToolRequest("reply_remark", {"remark": remark, "text": "oui"}, "c1")
        async with app.state.pool.acquire() as conn:
            return await resolve_other_space(conn, user_id, uuid.UUID(shop.north), request)

    async with app.state.pool.acquire() as conn:
        north, south = [
            str(
                await conn.fetchval(
                    "INSERT INTO remarks (space_id, path, visibility, author_label) "
                    "VALUES ($1, 'a.yaml', 'public', 'x') RETURNING id",
                    uuid.UUID(space_id),
                )
            )
            for space_id in (shop.north, shop.south)
        ]
    assert await named(shop.user_id, north) is None
    assert await named(shop.user_id, south) == {"slug": "sud", "name": "Librairie sud"}
    assert await named(leo, south) is None
    for unknown in (str(uuid.uuid4()), "pas un identifiant"):
        assert await named(shop.user_id, unknown) is None


# --- Le stockage -------------------------------------------------------------------------


async def test_le_stockage_refuse_un_espace_disparu_sans_casser_la_transaction(
    app: FastAPI,
) -> None:
    shop = await _shop(app)
    async with app.state.pool.acquire() as conn, conn.transaction():
        with pytest.raises(errors.CompanionError) as refused:
            await db_add_message(conn, shop.user_id, GITHUB_COPILOT, uuid.uuid4(), "user", "perdu")
        assert refused.value.code == errors.SPACE_NOT_FOUND
        await db_add_message(
            conn, shop.user_id, GITHUB_COPILOT, uuid.UUID(shop.north), "user", "rangé"
        )
        stored = await db_list_messages(conn, shop.user_id, GITHUB_COPILOT, uuid.UUID(shop.north))
        assert [m.content for m in stored] == ["rangé"]
