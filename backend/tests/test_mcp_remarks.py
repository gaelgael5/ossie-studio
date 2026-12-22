"""Remarques, ticket 6 : un agent lit les remarques et y répond pour le compte de la
personne (primitives `list_remarks`, `read_remark`, `reply_remark`). Les critères
d'acceptation du ticket sont cités."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.catalog import BY_ID, CATALOG
from tests.mcp_helpers import call_tool, tool_names
from tests.space_fixture import ApiSpace
from tests.test_mcp_surface import _space as _other_space
from ossie_studio.remarks.service import db_purge_resolved_remarks
from tests.test_remarks import OBJ, OTHER, _as, _create, _ids, _person, _root, remarks_space
from tests.test_remarks_inbox import UNREAD

REMARK_PRIMITIVES = ["list_remarks", "read_remark", "reply_remark"]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await remarks_space(app, client, tmp_path)


async def _profile(app: FastAPI, primitives: list[str]) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives) VALUES ($1, $2) RETURNING id",
            f"agent-{uuid.uuid4().hex[:8]}",
            primitives,
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _agent(
    app: FastAPI,
    email: str,
    *,
    kind: str = "oauth",
    client_id: str | None = "agent-acme",
    primitives: list[str] | None = None,
) -> str:
    """Un jeton d'agent agissant pour `email` (ou une clé d'API qu'il a émise)."""
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
    profile = await _profile(app, primitives or REMARK_PRIMITIVES)
    if kind == "key":
        caller = McpCaller(kind="key", ref="key-1", agent_profile_id=profile, issuer_id=user_id)
    else:
        caller = McpCaller(
            kind=kind,  # type: ignore[arg-type]
            ref=f"conn-{email}",
            agent_profile_id=profile,
            user_id=user_id,
            client_id=client_id,
        )
    token = f"jeton-{uuid.uuid4().hex}"

    async def resolver(_conn: asyncpg.Connection, given: str, _res: str) -> McpCaller | None:
        return caller if given == token else None

    app.state.mcp_resolvers.append(resolver)
    return token


def _body(result: Any) -> dict[str, Any]:
    payload = json.loads(result.content[0].text)
    assert isinstance(payload, dict)
    return payload


def _ok(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content[0].text
    return _body(result)


def _refused(result: Any) -> dict[str, Any]:
    assert result.is_error, result.content[0].text
    return _body(result)


async def _slug(app: FastAPI, space: ApiSpace) -> str:
    async with app.state.pool.acquire() as conn:
        slug = await conn.fetchval(
            "SELECT slug FROM git_spaces WHERE id = $1", uuid.UUID(space.space_id)
        )
    assert isinstance(slug, str)
    return slug


async def _remarks(app: FastAPI, space: ApiSpace) -> dict[str, str]:
    """Ana pose une remarque publique sur OBJ, une privée pour Bob sur OBJ, une publique
    sur OTHER ; Bob en pose une privée pour personne."""
    (bob_id,) = await _ids(app, "bob@example.org")
    async with _as(app, "ana@example.org") as ana:
        _s, public = await _create(ana, space, text="Le titre est-il le bon ?")
        _s, private = await _create(
            ana, space, visibility="private", recipients=[bob_id], text="Entre nous"
        )
        _s, other = await _create(ana, space, path=OTHER, text="Et celui-ci ?")
    async with _as(app, "bob@example.org") as bob:
        _s, bobs = await _create(bob, space, visibility="private", text="Note pour moi")
    return {
        "public": public["id"],
        "private": private["id"],
        "other": other["id"],
        "bob": bobs["id"],
    }


# --- Catalogue ----------------------------------------------------------------------


def test_critere_3_aucune_primitive_ne_cree_resout_tague_ni_supprime() -> None:
    remark_ids = {p.id for p in CATALOG if p.domain == "remarks"}
    assert remark_ids == set(REMARK_PRIMITIVES)
    assert BY_ID["list_remarks"].access == BY_ID["read_remark"].access == "read"
    assert BY_ID["reply_remark"].access == "write"
    assert BY_ID["reply_remark"].person_only
    assert not BY_ID["reply_remark"].destructive
    # Le nom `remark`, jamais `review` (la revue de la Curation).
    assert all("review" not in pid for pid in remark_ids)


def test_critere_6_descriptions_en_anglais_et_distinctes_de_get_review() -> None:
    for pid in REMARK_PRIMITIVES:
        text = BY_ID[pid].description
        assert text.isascii(), pid
        assert "remark" in text.lower(), pid
    assert "get_review" in BY_ID["list_remarks"].description


async def test_standard_des_agents_decrit_les_trois_primitives(app: FastAPI) -> None:
    from ossie_studio.mcp_surface.write_guide import standards

    text = standards()["remarks"]["markdown"]
    for name in (*REMARK_PRIMITIVES, "get_review", "apply_review"):
        assert f"`{name}`" in text, name


# --- Lire -----------------------------------------------------------------------------


async def test_critere_1_l_agent_ne_voit_que_ce_que_voit_la_personne(
    app: FastAPI, space: ApiSpace
) -> None:
    ids = await _remarks(app, space)
    slug = await _slug(app, space)
    cyd = await _agent(app, "cyd@example.org")
    listed = _ok(await call_tool(app, cyd, "list_remarks", {"space": slug}))
    assert {r["id"] for r in listed["remarks"]} == {ids["public"], ids["other"]}
    assert all(r["space"] == slug for r in listed["remarks"])
    # Lire par son identifiant une remarque privée d'autrui : refusé, sans rien révéler.
    hidden = _refused(await call_tool(app, cyd, "read_remark", {"remark": ids["private"]}))
    assert hidden["error"] == "remark_not_found"
    unknown = _refused(await call_tool(app, cyd, "read_remark", {"remark": str(uuid.uuid4())}))
    assert unknown["error"] == "remark_not_found"
    # Bob, destinataire de la privée, la voit ; sa note privée aussi.
    bob = await _agent(app, "bob@example.org")
    listed = _ok(await call_tool(app, bob, "list_remarks", {}))
    assert {r["id"] for r in listed["remarks"]} == set(ids.values())
    read = _ok(await call_tool(app, bob, "read_remark", {"remark": ids["private"]}))
    assert [m["body"] for m in read["messages"]] == ["Entre nous"]
    assert read["space"] == slug


async def test_filtres_chemin_tagge_et_etat(app: FastAPI, space: ApiSpace) -> None:
    ids = await _remarks(app, space)
    bob = await _agent(app, "bob@example.org")
    on_obj = _ok(await call_tool(app, bob, "list_remarks", {"path": OBJ}))
    assert {r["id"] for r in on_obj["remarks"]} == {ids["public"], ids["private"], ids["bob"]}
    tagged = _ok(await call_tool(app, bob, "list_remarks", {"tagged": True}))
    assert [r["id"] for r in tagged["remarks"]] == [ids["private"]]
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE remarks SET resolved_at = now() WHERE id = $1", uuid.UUID(ids["other"])
        )
    opened = _ok(await call_tool(app, bob, "list_remarks", {}))
    assert ids["other"] not in {r["id"] for r in opened["remarks"]}
    resolved = _ok(await call_tool(app, bob, "list_remarks", {"state": "resolved"}))
    assert [r["id"] for r in resolved["remarks"]] == [ids["other"]]
    every = _ok(await call_tool(app, bob, "list_remarks", {"state": "all", "limit": 2}))
    assert len(every["remarks"]) == 2 and every["truncated"] is True
    # Ticket 5 : une remarque orpheline n'est plus « ouverte », elle se filtre à part.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE remarks SET orphaned_at = now() WHERE id = $1", uuid.UUID(ids["bob"])
        )
    orphans = _ok(await call_tool(app, bob, "list_remarks", {"state": "orphan"}))
    assert [(r["id"], r["state"]) for r in orphans["remarks"]] == [(ids["bob"], "orphan")]
    assert orphans["remarks"][0]["orphaned_at"] is not None
    still_open = _ok(await call_tool(app, bob, "list_remarks", {}))
    assert ids["bob"] not in {r["id"] for r in still_open["remarks"]}
    assert {r["state"] for r in still_open["remarks"]} == {"open"}
    wrong = _refused(await call_tool(app, bob, "list_remarks", {"state": "orpheline"}))
    assert wrong["error"] == "remark_state_unknown"
    assert wrong["aide"] == {"primitive": "describe_standard", "standard": "remarks"}
    bad_path = _refused(await call_tool(app, bob, "list_remarks", {"path": "../x.yaml"}))
    assert bad_path["error"] == "remark_path_invalid"


async def test_domaine_du_fichier_non_lu_rien_n_est_montre(app: FastAPI, space: ApiSpace) -> None:
    """Eve tient le droit « Remarques » sans lire la cartographie : ni liste ni lecture."""
    ids = await _remarks(app, space)
    eve = await _agent(app, "eve@example.org")
    assert _ok(await call_tool(app, eve, "list_remarks", {}))["remarks"] == []
    hidden = _refused(await call_tool(app, eve, "read_remark", {"remark": ids["public"]}))
    assert hidden["error"] == "remark_not_found"


async def test_critere_5_droit_manquant_nomme(app: FastAPI, space: ApiSpace) -> None:
    ids = await _remarks(app, space)
    slug = await _slug(app, space)
    # Dan lit la cartographie sans le droit « Remarques » : les primitives ne lui sont pas
    # proposées, et leur appel est refusé.
    dan = await _agent(app, "dan@example.org")
    assert set(await tool_names(app, dan)) & set(REMARK_PRIMITIVES) == set()
    refused = _refused(await call_tool(app, dan, "read_remark", {"remark": ids["public"]}))
    assert refused["error"] == "primitive_forbidden"
    # Fay tient le droit « Remarques » sur un autre espace seulement (une équipe qui y
    # est rattachée) : sur celui-ci, le refus le nomme.
    await _person(app, "fay@example.org", ["spaces:read", "cartographie:read"])
    elsewhere = await _other_space(app, "ailleurs")
    async with app.state.pool.acquire() as conn:
        team = await conn.fetchval("INSERT INTO teams (name) VALUES ('Relecture') RETURNING id")
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id) "
            "SELECT id, $1 FROM users WHERE email = 'fay@example.org'",
            team,
        )
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('relecture', $1) RETURNING id",
            ["spaces:read", "cartographie:read", "remarks:use"],
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            elsewhere,
            team,
            profile,
        )
    fay = await _agent(app, "fay@example.org")
    assert set(REMARK_PRIMITIVES) <= set(await tool_names(app, fay))
    read = _refused(await call_tool(app, fay, "read_remark", {"remark": ids["public"]}))
    assert (read["error"], read["space"]) == ("remarks_forbidden", slug)
    listed = _refused(await call_tool(app, fay, "list_remarks", {"space": slug}))
    assert (listed["error"], listed["space"]) == ("remarks_forbidden", slug)
    assert _ok(await call_tool(app, fay, "list_remarks", {}))["remarks"] == []


# --- Répondre -------------------------------------------------------------------------


async def test_critere_2_reponse_d_agent_marquee_pour_le_compte_de_la_personne(
    app: FastAPI, space: ApiSpace
) -> None:
    ids = await _remarks(app, space)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO oauth_clients (client_id, client_name, metadata) VALUES ($1, $2, '{}')",
            "client-globex",
            "Agent Globex",
        )
    bob = await _agent(app, "bob@example.org", client_id="client-globex")
    reply = _ok(
        await call_tool(app, bob, "reply_remark", {"remark": ids["public"], "text": " Corrigé "})
    )
    message = reply["message"]
    assert message["body"] == "Corrigé"
    assert message["by_agent"] is True
    assert message["agent_label"] == "Agent Globex"
    assert message["author"]["label"] == "Bob"
    # L'écran le lit tel quel, distinct d'un message humain.
    async with _as(app, "ana@example.org") as ana:
        await ana.post(f"{_root(space)}/{ids['public']}/messages", json={"text": "Merci"})
        shown = (await ana.get(f"{_root(space)}/{ids['public']}")).json()["messages"]
    assert [(m["body"], m["by_agent"], m["agent_label"]) for m in shown] == [
        ("Le titre est-il le bon ?", False, None),
        ("Corrigé", True, "Agent Globex"),
        ("Merci", False, None),
    ]
    # Un compagnon : son nom au catalogue.
    companion = await _agent(app, "bob@example.org", kind="companion", client_id="claude")
    said = _ok(
        await call_tool(app, companion, "reply_remark", {"remark": ids["public"], "text": "Vu"})
    )
    assert said["message"]["agent_label"] == "Claude"


async def test_repondre_refus_nommes(app: FastAPI, space: ApiSpace) -> None:
    ids = await _remarks(app, space)
    cyd = await _agent(app, "cyd@example.org")
    hidden = _refused(
        await call_tool(app, cyd, "reply_remark", {"remark": ids["private"], "text": "Moi aussi"})
    )
    assert hidden["error"] == "remark_not_found"
    empty = _refused(
        await call_tool(app, cyd, "reply_remark", {"remark": ids["public"], "text": "  "})
    )
    assert empty["error"] == "remark_text_empty"
    async with app.state.pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT count(*) FROM remark_messages WHERE remark_id = ANY($1::uuid[])",
            [uuid.UUID(ids["private"]), uuid.UUID(ids["public"])],
        )
    assert count == 2


async def test_une_cle_d_api_lit_mais_ne_repond_pas(app: FastAPI, space: ApiSpace) -> None:
    """Une clé n'agit pour personne : bornée par les droits de son émettrice pour lire,
    elle ne peut écrire au nom de quiconque."""
    ids = await _remarks(app, space)
    key = await _agent(app, "ana@example.org", kind="key")
    names = set(await tool_names(app, key))
    assert {"list_remarks", "read_remark"} <= names
    assert "reply_remark" not in names
    listed = _ok(await call_tool(app, key, "list_remarks", {}))
    # Les remarques que voit Ana : pas la note privée de Bob.
    assert ids["bob"] not in {r["id"] for r in listed["remarks"]}
    refused = _refused(
        await call_tool(app, key, "reply_remark", {"remark": ids["public"], "text": "Clé"})
    )
    assert refused["error"] == "primitive_forbidden"


@pytest.mark.parametrize("by_agent", [True, False])
async def test_agent_label_pose_si_et_seulement_si_ecrit_par_un_agent(
    app: FastAPI, space: ApiSpace, by_agent: bool
) -> None:
    ids = await _remarks(app, space)
    async with app.state.pool.acquire() as conn:
        author = await conn.fetchval("SELECT id FROM users WHERE email = 'bob@example.org'")
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO remark_messages "
                "(remark_id, author_id, author_label, by_agent, agent_label, body) "
                "VALUES ($1, $2, 'Bob', $3, $4, 'x')",
                uuid.UUID(ids["public"]),
                author,
                by_agent,
                None if by_agent else "Agent",
            )


async def test_critere_4_reponse_d_agent_non_lue_pour_les_autres_destinataires(
    app: FastAPI, space: ApiSpace
) -> None:
    """La règle du ticket 4 vaut pour un message d'agent : il rend la remarque non lue pour
    les autres destinataires, pas pour la personne pour qui l'agent a écrit."""
    bob_id, cyd_id = await _ids(app, "bob@example.org", "cyd@example.org")
    async with _as(app, "ana@example.org") as ana:
        _s, remark = await _create(ana, space, recipients=[bob_id, cyd_id])
    for email in ("bob@example.org", "cyd@example.org"):
        async with _as(app, email) as person:
            assert (await person.post(f"{_root(space)}/{remark['id']}/read")).status_code == 204
            assert (await person.get(UNREAD)).json()["count"] == 0
    bob = await _agent(app, "bob@example.org")
    _ok(await call_tool(app, bob, "reply_remark", {"remark": remark["id"], "text": "Corrigé"}))
    async with _as(app, "cyd@example.org") as cyd:
        assert (await cyd.get(UNREAD)).json()["count"] == 1
    async with _as(app, "bob@example.org") as person:
        assert (await person.get(UNREAD)).json()["count"] == 0


async def test_critere_5_remarque_purgee_nommee(app: FastAPI, space: ApiSpace) -> None:
    """Une remarque purgée (résolue, puis supprimée après le délai) répond `remark_purged`
    à qui prend part sur son espace ; sa trace ne garde rien de son contenu."""
    ids = await _remarks(app, space)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE remarks SET resolved_at = now() - interval '40 days' WHERE id = $1",
            uuid.UUID(ids["private"]),
        )
        assert await db_purge_resolved_remarks(conn, 30) == 1
        trace = await conn.fetchrow(
            "SELECT * FROM remark_purges WHERE remark_id = $1", uuid.UUID(ids["private"])
        )
    assert trace is not None and set(dict(trace)) == {"remark_id", "space_id", "purged_at"}
    slug = await _slug(app, space)
    bob = await _agent(app, "bob@example.org")
    for primitive, args in (
        ("read_remark", {"remark": ids["private"]}),
        ("reply_remark", {"remark": ids["private"], "text": "Encore là ?"}),
    ):
        purged = _refused(await call_tool(app, bob, primitive, args))
        assert (purged["error"], purged["remark"], purged["space"]) == (
            "remark_purged",
            ids["private"],
            slug,
        )
    # Un identifiant inconnu : introuvable, comme avant.
    unknown = _refused(await call_tool(app, bob, "read_remark", {"remark": str(uuid.uuid4())}))
    assert unknown["error"] == "remark_not_found"
