"""Supprimer un compte avec un successeur (epic 20eafba0, ticket 5f912462).

Décisions de Gael :

- 18/12/2026 : on supprime le compte ; un successeur reprend le travail non publié ; les
  connexions et secrets personnels partent avec la personne ; un espace garde toujours un
  administrateur nommé ;
- 19/12/2026 : seul l'administrateur de l'instance supprime un compte ; une publication en
  attente est reprise par le successeur ; l'historique des publications réglées n'a aucun
  traitement à part (c'est Git qui le garde).

Un conflit (le successeur a déjà, sur la branche, un travail du même genre) n'est jamais
tranché sans l'administrateur : il abandonne explicitement celui de la personne qui part, et
le journal d'audit le garde.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import journal
from ossie_studio.companions.service import db_issue_mcp_token, resolve_companion_token
from ossie_studio.oauth.service import db_issue_tokens, db_upsert_connection, resolve_oauth_token
from tests.conftest import db_fetch, db_fetchval
from tests.fake_forge import GOOD_TOKEN
from tests.space_fixture import ApiSpace, admin_workdir, forge_read, make_api_space
from tests.test_publication_reviews import (
    OBJ,
    OTHER,
    Person,
    _draft,
    _person,
    _publish,
    _queue,
    _write,
)
from tests.test_secret_owner import Join, join  # noqa: F401 — fixture partagée
from tests.test_source_connection_use import (  # noqa: F401 — fixture partagée
    Stage,
    _body,
    _git,
    _personal_forge,
    _personal_pg,
    stage,
)

ANA = "ana@example.org"
BEA = "bea@example.org"
RESOURCE = "http://test/mcp"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
async def ana(app: FastAPI, sp: ApiSpace) -> AsyncIterator[Person]:
    """La personne qui part."""
    async for person in _person(app, sp, ANA):
        yield person


@pytest.fixture
async def bea(app: FastAPI, sp: ApiSpace) -> AsyncIterator[Person]:
    """Celle qui lui succède."""
    async for person in _person(app, sp, BEA):
        yield person


def _url(user_id: uuid.UUID, what: str) -> str:
    return f"/api/users/{user_id}/{what}"


async def _report(admin: AsyncClient, user_id: uuid.UUID, successor: Person | None = None) -> Any:
    params = {"successor_id": str(successor.user_id)} if successor else {}
    answer = await admin.get(_url(user_id, "departure"), params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def _delete(
    admin: AsyncClient,
    user_id: uuid.UUID,
    successor: Person | None = None,
    abandon: list[dict[str, str]] | None = None,
) -> Any:
    body: dict[str, Any] = {"abandon": abandon or []}
    if successor is not None:
        body["successor_id"] = str(successor.user_id)
    return await admin.post(_url(user_id, "deletion"), json=body)


async def _exists(app: FastAPI, user_id: uuid.UUID) -> bool:
    return bool(await db_fetchval(app, "SELECT count(*) FROM users WHERE id = $1", user_id))


async def _audit(app: FastAPI, user_id: uuid.UUID) -> dict[str, Any]:
    rows = await db_fetch(
        app,
        "SELECT detail FROM audit_log WHERE object_type = 'user' AND action = 'deleted' "
        "AND object_id = $1",
        str(user_id),
    )
    assert len(rows) == 1
    detail: dict[str, Any] = rows[0]["detail"]
    return detail


# --- Critère 1 : le successeur reprend le brouillon et le publie ---------------------------


async def test_le_successeur_reprend_le_brouillon_et_le_publie(
    app: FastAPI,
    sp: ApiSpace,
    client: AsyncClient,
    ana: Person,
    bea: Person,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _write(app, sp, ana.user_id, OBJ, {"a": 1})
    report = await _report(client, ana.user_id)
    assert report["successor_required"] is True
    assert [(w["kind"], w["space_name"], w["conflict"]) for w in report["work"]] == [
        ("draft", "modele", False)
    ]
    # Sans successeur, rien ne part.
    refused = await _delete(client, ana.user_id)
    assert refused.status_code == 409
    assert refused.json()["error"] == "account_successor_required"
    assert await _exists(app, ana.user_id)

    closed: list[uuid.UUID] = []

    async def close_user(user_id: uuid.UUID) -> None:
        closed.append(user_id)

    monkeypatch.setattr(app.state.companion_sessions, "close_user", close_user)
    done = await _delete(client, ana.user_id, bea)
    assert done.status_code == 200, done.text
    assert not await _exists(app, ana.user_id)
    # Ses conversations avec un compagnon sont fermées, ses vues sur disque effacées.
    assert closed == [ana.user_id]
    assert not list(app.state.workdir_manager.root.glob(f"*/.*.views/{ana.user_id}"))

    assert await _draft(app, bea.user_id) == {OBJ: {"a": 1}}
    await _publish(app, sp, bea, "Reprise")
    row = (
        await db_fetch(
            app, "SELECT personal_branch FROM publications WHERE user_id = $1", bea.user_id
        )
    )[0]
    assert forge_read(sp, OBJ, ref=row["personal_branch"]) is not None
    detail = await _audit(app, ana.user_id)
    assert detail["successor"] == BEA
    assert len(detail["transferred"]) == 1
    assert detail["transferred"][0].startswith("brouillon · modele / ")
    assert detail["abandoned"] == []


# --- Mise de côté et publication en attente, reprises comme le brouillon --------------------


async def test_mise_de_cote_et_publication_en_attente_reprises(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person, bea: Person
) -> None:
    # Sans le droit de fusion, sa publication attend dans la file ; elle peut alors mettre
    # de côté ce qu'elle a écrit depuis.
    await _write(app, sp, ana.user_id, OBJ, {"a": 1})
    await _publish(app, sp, ana, "Publication d'Ana")
    await _write(app, sp, ana.user_id, OTHER, {"b": 1})
    shelved = await ana.client.post(f"{sp.base}/draft/shelve")
    assert shelved.status_code == 200, shelved.text
    report = await _report(client, ana.user_id, bea)
    # Le brouillon garde ce qui est publié et en attente (la mise de côté a pris le reste) :
    # les trois sont repris ensemble.
    assert sorted(w["kind"] for w in report["work"]) == ["draft", "publication", "shelf"]
    assert not any(w["conflict"] for w in report["work"])

    done = await _delete(client, ana.user_id, bea)
    assert done.status_code == 200, done.text
    shelves = await db_fetchval(app, "SELECT count(*) FROM shelves WHERE user_id = $1", bea.user_id)
    assert shelves == 1
    assert await _draft(app, bea.user_id) == {OBJ: {"a": 1}}
    queue = await _queue(app, sp, bea.client)
    assert [(i["author"], i["comment"]) for i in queue["items"]] == [(BEA, "Publication d'Ana")]


# --- Une relecture en cours de la personne s'arrête ------------------------------------------


async def test_une_relecture_en_cours_s_arrete_et_la_publication_revient_dans_la_file(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person, bea: Person
) -> None:
    await _write(app, sp, bea.user_id, OBJ, {"a": 1})
    await _publish(app, sp, bea, "À relire")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = capabilities || '{spaces:pr_merge}' "
            "WHERE id = (SELECT profile_id FROM users WHERE id = $1)",
            ana.user_id,
        )
    publication = (await _queue(app, sp, ana.client))["items"][0]
    claimed = await ana.client.post(f"{sp.base}/draft/publications/{publication['id']}/review")
    assert claimed.status_code == 200, claimed.text
    report = await _report(client, ana.user_id)
    # Son brouillon de traitement porte le travail de Bea : il n'est pas repris.
    assert report["work"] == [] and report["successor_required"] is False
    assert [r["space_name"] for r in report["reviews"]] == ["modele"]

    done = await _delete(client, ana.user_id)
    assert done.status_code == 200, done.text
    assert await db_fetchval(app, "SELECT count(*) FROM publication_reviews") == 0
    queue = await _queue(app, sp, client)
    assert [(i["author"], i["comment"]) for i in queue["items"]] == [(BEA, "À relire")]
    assert len((await _audit(app, ana.user_id))["reviews_stopped"]) == 1


# --- Critère 3 : un conflit refusé, puis abandonné explicitement -----------------------------


async def test_un_conflit_est_refuse_puis_abandonne_explicitement(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person, bea: Person
) -> None:
    await _write(app, sp, ana.user_id, OBJ, {"a": 1})
    await _write(app, sp, bea.user_id, OTHER, {"b": 2})
    report = await _report(client, ana.user_id, bea)
    assert [(w["kind"], w["conflict"]) for w in report["work"]] == [("draft", True)]

    refused = await _delete(client, ana.user_id, bea)
    assert refused.status_code == 409
    assert refused.json()["error"] == "account_successor_conflict"
    assert refused.json()["error_args"]["count"] == 1
    assert await _exists(app, ana.user_id)

    abandon = [{"kind": "draft", "branch_id": sp.branch_id}]
    done = await _delete(client, ana.user_id, bea, abandon)
    assert done.status_code == 200, done.text
    # Le brouillon de Bea est intact ; celui d'Ana est abandonné, et le journal le dit.
    assert await _draft(app, bea.user_id) == {OTHER: {"b": 2}}
    detail = await _audit(app, ana.user_id)
    assert detail["transferred"] == []
    assert len(detail["abandoned"]) == 1 and detail["abandoned"][0].startswith("brouillon · ")


async def test_un_abandon_qui_ne_correspond_plus_au_bilan_est_refuse(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person, bea: Person
) -> None:
    """Abandonner un travail qui n'est pas en conflit : l'état a changé depuis le bilan,
    rien n'est supprimé."""
    await _write(app, sp, ana.user_id, OBJ, {"a": 1})
    abandon = [{"kind": "draft", "branch_id": sp.branch_id}]
    refused = await _delete(client, ana.user_id, bea, abandon)
    assert refused.status_code == 409
    assert refused.json()["error"] == "account_successor_conflict"
    assert await _exists(app, ana.user_id)
    assert await _draft(app, ana.user_id) == {OBJ: {"a": 1}}


async def test_une_relecture_du_successeur_tient_la_branche(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person, bea: Person
) -> None:
    """Le brouillon de traitement d'une relecture est vidé à sa fin : un brouillon repris
    sur cette branche s'y perdrait. C'est un conflit."""
    await _write(app, sp, ana.user_id, OBJ, {"a": 1})
    async with app.state.pool.acquire() as conn:
        publication = await conn.fetchval(
            "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, "
            "target_ref, outcome, status) VALUES ($1, $2, $3, 'ossie/x', 'work/principale', "
            "'ready', 'pending') RETURNING id",
            uuid.UUID(sp.space_id),
            uuid.UUID(sp.branch_id),
            await conn.fetchval("SELECT id FROM users WHERE is_bootstrap"),
        )
        await conn.execute(
            "INSERT INTO publication_reviews (publication_id, reviewer_id) VALUES ($1, $2)",
            publication,
            bea.user_id,
        )
    report = await _report(client, ana.user_id, bea)
    assert [(w["kind"], w["conflict"]) for w in report["work"]] == [("draft", True)]


# --- Critère 4 : le dernier administrateur d'un espace ---------------------------------------


async def test_le_dernier_administrateur_d_un_espace_ne_part_pas(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person, bea: Person
) -> None:
    grant = (
        "INSERT INTO space_user_rights (space_id, user_id, right_key) "
        "VALUES ($1, $2, 'spaces:admin')"
    )
    async with app.state.pool.acquire() as conn:
        await conn.execute(grant, uuid.UUID(sp.space_id), ana.user_id)
    report = await _report(client, ana.user_id)
    assert [s["name"] for s in report["last_admin_spaces"]] == ["modele"]
    refused = await _delete(client, ana.user_id)
    assert refused.status_code == 409
    assert refused.json()["error"] == "account_last_space_admin"
    assert refused.json()["error_args"]["spaces"] == "modele"
    assert await _exists(app, ana.user_id)

    async with app.state.pool.acquire() as conn:
        await conn.execute(grant, uuid.UUID(sp.space_id), bea.user_id)
    assert (await _report(client, ana.user_id))["last_admin_spaces"] == []
    done = await _delete(client, ana.user_id)
    assert done.status_code == 200, done.text


# --- Critère 5 : plus rien n'agit au nom de la personne --------------------------------------


async def test_session_jeton_oauth_et_jeton_de_compagnon_refuses_apres(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person
) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO oauth_clients (client_id, client_name, metadata) "
            "VALUES ('agent-x', 'Agent', '{}'::jsonb)"
        )
        agent_profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) "
            "VALUES ('agent-ana', '{}', true) RETURNING id"
        )
        connection = await db_upsert_connection(conn, ana.user_id, "agent-x", agent_profile)
        oauth = await db_issue_tokens(conn, connection, [], RESOURCE)
        await conn.execute(
            "INSERT INTO companion_acceptances (companion_id) VALUES ('compagnon-x')"
        )
        await conn.execute(
            "INSERT INTO companion_links (user_id, companion_id) VALUES ($1, 'compagnon-x')",
            ana.user_id,
        )
        companion = await db_issue_mcp_token(conn, ana.user_id, "compagnon-x", RESOURCE)
        assert await resolve_oauth_token(conn, oauth.access_token, RESOURCE) is not None
        assert await resolve_companion_token(conn, companion.reveal(), RESOURCE) is not None
    assert (await ana.client.get("/api/me/secrets")).status_code == 200

    done = await _delete(client, ana.user_id)
    assert done.status_code == 200, done.text
    assert (await ana.client.get("/api/me/secrets")).status_code == 401
    async with app.state.pool.acquire() as conn:
        assert await resolve_oauth_token(conn, oauth.access_token, RESOURCE) is None
        assert await resolve_companion_token(conn, companion.reveal(), RESOURCE) is None


# Décision de Gael (19/12/2026) : « Garder le journal ». Les échanges de la personne avec un
# compagnon restent au journal du compagnon, comme ce qu'elle a fait reste au journal d'audit.


async def test_le_journal_du_compagnon_garde_les_echanges_de_la_personne_partie(
    app: FastAPI, sp: ApiSpace, client: AsyncClient, ana: Person
) -> None:
    async with app.state.pool.acquire() as conn:
        turn = await journal.start_turn(
            conn,
            user_id=ana.user_id,
            companion_id="compagnon-x",
            text="résume le catalogue",
            context=None,
            attachments=[],
            prompt="résume le catalogue",
            keep_days=90,
        )
        journal.follow_turn(app.state, ana.user_id, "compagnon-x", turn)
        await journal.record_tool(
            conn,
            app.state,
            user_id=ana.user_id,
            companion_id="compagnon-x",
            tool="list_spaces",
            arguments={},
            result="[]",
            outcome="ok",
            duration_ms=12,
        )
        journal.unfollow_turn(app.state, ana.user_id, "compagnon-x", turn)
        await journal.end_turn(
            conn,
            journal.TurnEnd(turn, ana.user_id, "compagnon-x", "Aucun livre.", [], None, 40),
        )

    done = await _delete(client, ana.user_id)
    assert done.status_code == 200, done.text
    assert not await _exists(app, ana.user_id)

    assert (
        await db_fetchval(app, "SELECT count(*) FROM companion_journal WHERE turn_id = $1", turn)
        == 3
    )
    # Le tour se lit toujours, avec l'adresse figée au journal et la marque du départ ;
    # il se retrouve par cette adresse.
    listed = await client.get("/api/companion-journal", params={"email": "ana@"})
    assert listed.status_code == 200, listed.text
    [summary] = listed.json()["turns"]
    assert (summary["turn_id"], summary["email"], summary["account_deleted"]) == (
        str(turn),
        ANA,
        True,
    )
    assert (summary["message"], summary["tool_calls"], summary["answered"]) == (
        "résume le catalogue",
        1,
        True,
    )
    detail = (await client.get(f"/api/companion-journal/{turn}")).json()
    assert (detail["email"], detail["account_deleted"]) == (ANA, True)
    assert [event["kind"] for event in detail["events"]] == ["user", "tool", "assistant"]


# --- Critères 2, 6 et 7 : connexions et secrets personnels, sources, journal ---------------


async def test_connexions_et_secrets_personnels_partent_les_sources_restent(
    stage: Stage,  # noqa: F811
) -> None:
    app = stage.app
    alice_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'alice@example.org'")
    await _personal_pg(stage.alice, "alice-pg", stage.space.space_id)
    stage.publish("depot", _git("depot", "forge-a"))
    collected = await stage.alice.post(f"{stage.sources}/depot/collect", params={"force": True})
    assert collected.status_code == 200, collected.text
    journal = await db_fetchval(app, "SELECT count(*) FROM audit_log WHERE actor_id = $1", alice_id)
    assert journal > 0

    report = await _report(stage.admin, alice_id)
    assert sorted(c["kind"] for c in report["connections"]) == ["database", "forge"]
    assert {s["slug"] for s in report["secrets"]} == {"alice-gh-jeton", "alice-pg"}
    assert report["successor_required"] is False

    done = await _delete(stage.admin, alice_id)
    assert done.status_code == 200, done.text
    # Ses connexions et ses secrets sont partis : aucune ne passe « à l'application ».
    for table in ("connections", "db_connections"):
        gone = await db_fetchval(
            app,
            f"SELECT count(*) FROM {table} WHERE slug LIKE 'alice-%'",  # noqa: S608
        )
        assert gone == 0, table
    secrets = await db_fetchval(
        app, "SELECT count(*) FROM secrets WHERE slug IN ('alice-gh-jeton', 'alice-pg')"
    )
    assert secrets == 0
    # La source de l'espace et sa connexion restent : une autre personne la collecte.
    collected = await stage.bob.post(f"{stage.sources}/depot/collect", params={"force": True})
    assert collected.status_code == 200, collected.text
    # Le journal garde ce que la personne a fait.
    kept = await db_fetchval(app, "SELECT count(*) FROM audit_log WHERE actor_id = $1", alice_id)
    assert kept == journal
    detail = await _audit(app, alice_id)
    assert detail["connections_removed"] == 2
    assert detail["personal_vault_entries_removed"] == 2


async def test_avec_un_successeur_les_connexions_personnelles_le_suivent(
    stage: Stage,  # noqa: F811
) -> None:
    """Epic deaa6d1c, décision 8 (24/12/2026) : le successeur reprend les connexions
    personnelles, forges et bases, dans leur espace, avec les secrets qu'elles citent ; il
    peut ensuite remplacer leur jeton. Les autres secrets personnels partent."""
    app = stage.app
    alice_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'alice@example.org'")
    bob_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'bob@example.org'")
    await _personal_pg(stage.alice, "alice-pg", stage.space.space_id)
    other = await stage.alice.post(
        "/api/me/secrets",
        json={"slug": "alice-autre", "label": "Autre", "category": "mcp_token", "value": "x"},
    )
    assert other.status_code == 201, other.text

    report = await _report(stage.admin, alice_id, Person(stage.bob, bob_id, "bob@example.org"))
    assert report["connections_follow"] is True
    assert sorted(c["kind"] for c in report["connections"]) == ["database", "forge"]
    # Les secrets que citent ses connexions les suivent : seul l'autre part.
    assert {s["slug"] for s in report["secrets"]} == {"alice-autre"}

    done = await _delete(stage.admin, alice_id, Person(stage.bob, bob_id, "bob@example.org"))
    assert done.status_code == 200, done.text
    for table in ("connections", "db_connections"):
        rows = await db_fetch(
            app,
            f"SELECT c.owner_id, c.space_id, s.owner_id AS secret_owner FROM {table} c "  # noqa: S608
            "JOIN secrets s ON s.slug = c.secret_slug WHERE c.slug LIKE 'alice-%'",
        )
        assert [(r["owner_id"], r["space_id"], r["secret_owner"]) for r in rows] == [
            (bob_id, uuid.UUID(stage.space.space_id), bob_id)
        ], table
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = 'alice-autre'") == 0
    mine = {c["slug"]: c for c in (await stage.bob.get("/api/connections")).json()["connections"]}
    assert mine["alice-gh"]["owner"] == "me"
    replaced = await stage.bob.post(
        f"/api/connections/{mine['alice-gh']['id']}/secret", json={"value": GOOD_TOKEN}
    )
    assert replaced.status_code == 200, replaced.text
    detail = await _audit(app, alice_id)
    assert (detail["connections_transferred"], detail["connections_removed"]) == (2, 0)
    assert detail["personal_vault_entries_removed"] == 1


async def _publish_personal_source(scene: Stage) -> None:
    """Alice déclare une source avec sa connexion personnelle « alice-gh » ; elle est
    publiée, et la version publiée de la branche est lue par l'index."""
    declared = await scene.alice.post(
        scene.sources, json={"slug": "depot", "type": "git", **_body("alice-gh")}
    )
    assert declared.status_code == 201, declared.text
    scene.publish("depot", _git("depot", "alice-gh"))
    workdir = await admin_workdir(scene.app, scene.space)
    await workdir.compare_index(
        uuid.UUID(scene.space.space_id), "work/principale", scene.space.url, "x", None
    )


async def test_une_connexion_citee_par_une_source_publiee_exige_un_successeur(
    stage: Stage,  # noqa: F811
) -> None:
    """Sans successeur, la connexion partirait et la source publiée ne se collecterait
    plus (son slug, libéré, pourrait même désigner une autre connexion) : le bilan exige un
    successeur, et la suppression sans lui est refusée."""
    app = stage.app
    alice_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'alice@example.org'")
    await _publish_personal_source(stage)

    report = await _report(stage.admin, alice_id)
    assert report["successor_required"] is True
    assert report["connections"] == [{"kind": "forge", "label": "alice-gh", "sources": 1}]
    refused = await _delete(stage.admin, alice_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "account_successor_required"
    assert await db_fetchval(app, "SELECT count(*) FROM connections WHERE slug = 'alice-gh'") == 1


async def test_la_source_d_une_connexion_reprise_se_collecte_encore(
    stage: Stage,  # noqa: F811
) -> None:
    """L'empreinte de la source ne dépend pas du propriétaire de la connexion : reprise par
    le successeur, la connexion sert encore la source, sans nouvel enregistrement."""
    app = stage.app
    alice_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'alice@example.org'")
    bob_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'bob@example.org'")
    await _publish_personal_source(stage)
    done = await _delete(stage.admin, alice_id, Person(stage.bob, bob_id, "bob@example.org"))
    assert done.status_code == 200, done.text
    collected = await stage.bob.post(f"{stage.sources}/depot/collect", params={"force": True})
    assert collected.status_code == 200, collected.text


async def test_un_successeur_qui_a_deja_la_meme_connexion_bloque_la_suppression(
    stage: Stage,  # noqa: F811
) -> None:
    app = stage.app
    alice_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'alice@example.org'")
    bob_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'bob@example.org'")
    # Bob a déjà, dans le même espace, une connexion vers le même compte.
    await _personal_forge(stage.bob, "bob-gh", stage.space.space_id)
    done = await _delete(stage.admin, alice_id, Person(stage.bob, bob_id, "bob@example.org"))
    assert (done.status_code, done.json()["error"]) == (
        409, "account_successor_connection_conflict"
    )  # fmt: skip
    assert await _exists(app, alice_id)
    owner = await db_fetchval(app, "SELECT owner_id FROM connections WHERE slug = 'alice-gh'")
    assert owner == alice_id


async def test_un_secret_personnel_cite_par_un_reglage_bloque_la_suppression(
    app: FastAPI,
    client: AsyncClient,
    join: Join,  # noqa: F811
) -> None:
    from tests.conftest import bootstrap_admin

    await bootstrap_admin(client)
    ana_client = await join(ANA)
    created = await ana_client.post(
        "/api/me/secrets",
        json={"slug": "ana-oidc", "label": "Secret", "category": "mcp_token", "value": "x" * 12},
    )
    assert created.status_code == 201, created.text
    ana_id = await db_fetchval(app, "SELECT id FROM users WHERE email = $1", ANA)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO oidc_connectors (label, issuer, client_id, client_secret_slug) "
            "VALUES ('Annuaire', 'https://id.example.org', 'ossie', 'ana-oidc')"
        )
    refused = await _delete(client, ana_id)
    assert refused.status_code == 409
    assert refused.json()["error"] == "account_secret_in_use"
    assert await _exists(app, ana_id)


# --- Droits et refus -------------------------------------------------------------------------


async def test_reserve_a_l_administrateur_de_l_instance(
    app: FastAPI,
    client: AsyncClient,
    join: Join,  # noqa: F811
) -> None:
    from tests.conftest import bootstrap_admin

    await bootstrap_admin(client)
    # `users:write` ne suffit pas (décision de Gael, 19/12/2026).
    gestionnaire = await join("gestion@example.org", ["users:read", "users:write"])
    await join(ANA)
    ana_id = await db_fetchval(app, "SELECT id FROM users WHERE email = $1", ANA)
    admin_id = await db_fetchval(app, "SELECT id FROM users WHERE is_bootstrap")
    assert (await gestionnaire.get(_url(ana_id, "departure"))).status_code == 403
    assert (await gestionnaire.post(_url(ana_id, "deletion"), json={})).status_code == 403
    assert await _exists(app, ana_id)

    self_delete = await client.post(_url(admin_id, "deletion"), json={})
    assert self_delete.status_code == 409 and self_delete.json()["error"] == "account_delete_self"
    unknown = await client.get(_url(uuid.uuid4(), "departure"))
    assert unknown.status_code == 404 and unknown.json()["error"] == "user_not_found"
    for successor in (str(ana_id), str(uuid.uuid4()), "pas-un-identifiant"):
        invalid = await client.get(_url(ana_id, "departure"), params={"successor_id": successor})
        assert invalid.status_code == 400, successor
        assert invalid.json()["error"] == "account_successor_invalid"
