"""Remarques : résoudre, rouvrir, purger après un délai réglable (epic « Remarques »,
ticket 3). Les critères d'acceptation sont cités. Le décor (espace, Ana, Bob, Cyd…) est
celui du ticket 1 (`test_remarks.py`)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio import app as app_module
from ossie_studio.app_settings.service import REMARKS_RESOLVED_DAYS, db_set
from ossie_studio.remarks.service import db_purge_resolved_remarks
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_remarks import OBJ, REMARKS, _as, _commit, _create, _ids, _person, _root


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace et un objet publié ; Ana, Bob et Cyd ont le droit « Remarques »."""
    space = await make_api_space(client, app, tmp_path)
    for email in ("ana@example.org", "bob@example.org", "cyd@example.org"):
        await _person(app, email, REMARKS)
    _commit(space, {OBJ: "cle: LIV-1\ntype: livre\nnom: Un livre\n"}, "bob@example.org")
    return space


async def _remark(client: AsyncClient, space: ApiSpace, **body: object) -> str:
    status, created = await _create(client, space, **body)
    assert status == 201, created
    return str(created["id"])


async def _age(app: FastAPI, remark_id: str, days: float) -> None:
    """Fait comme si la remarque avait été résolue il y a `days` jours."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE remarks SET resolved_at = now() - make_interval(secs => $2) WHERE id = $1",
            uuid.UUID(remark_id),
            days * 86400,
        )


async def _exists(app: FastAPI, remark_id: str) -> bool:
    async with app.state.pool.acquire() as conn:
        found = await conn.fetchval("SELECT 1 FROM remarks WHERE id = $1", uuid.UUID(remark_id))
    return found is not None


async def _resolve(client: AsyncClient, space: ApiSpace, remark_id: str) -> dict[str, Any]:
    response = await client.post(f"{_root(space)}/{remark_id}/resolve")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_critere_1_auteur_et_destinataire_resolvent_un_autre_non(
    app: FastAPI, space: ApiSpace
) -> None:
    (bob_id,) = await _ids(app, "bob@example.org")
    async with _as(app, "ana@example.org") as ana:
        remark_id = await _remark(ana, space, recipients=[bob_id])
        detail = (await ana.get(f"{_root(space)}/{remark_id}")).json()
        assert detail["can_resolve"] is True
        resolved = await _resolve(ana, space, remark_id)
        assert resolved["resolved_at"] is not None
        assert resolved["resolved_by"]["label"] == "Ana"
    async with _as(app, "bob@example.org") as bob:
        reopened = await bob.post(f"{_root(space)}/{remark_id}/reopen")
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["resolved_at"] is None
        assert reopened.json()["resolved_by"] is None
        assert (await _resolve(bob, space, remark_id))["resolved_by"]["label"] == "Bob"
    # Cyd voit la remarque publique, y répond, mais ne la résout ni ne la rouvre.
    async with _as(app, "cyd@example.org") as cyd:
        detail = (await cyd.get(f"{_root(space)}/{remark_id}")).json()
        assert detail["can_resolve"] is False
        for action in ("reopen", "resolve"):
            refused = await cyd.post(f"{_root(space)}/{remark_id}/{action}")
            assert (refused.status_code, refused.json()["error"]) == (
                403,
                "remark_resolve_forbidden",
            )
    async with _as(app, "ana@example.org") as ana:
        assert (await ana.get(f"{_root(space)}/{remark_id}")).json()["resolved_at"] is not None


async def test_remarque_privee_invisible_404_pas_403(app: FastAPI, space: ApiSpace) -> None:
    """Résoudre une remarque qu'on ne voit pas ne révèle pas qu'elle existe."""
    async with _as(app, "ana@example.org") as ana:
        remark_id = await _remark(ana, space, visibility="private")
    async with _as(app, "cyd@example.org") as cyd:
        refused = await cyd.post(f"{_root(space)}/{remark_id}/resolve")
        assert (refused.status_code, refused.json()["error"]) == (404, "remark_not_found")


async def test_critere_2_resoudre_puis_rouvrir_deux_messages_systeme(
    app: FastAPI, space: ApiSpace
) -> None:
    async with _as(app, "ana@example.org") as ana:
        remark_id = await _remark(ana, space)
        await _resolve(ana, space, remark_id)
        reopened = (await ana.post(f"{_root(space)}/{remark_id}/reopen")).json()
        kinds = [(m["kind"], m["author"]["label"], m["body"]) for m in reopened["messages"]]
        assert kinds == [
            ("message", "Ana", "Le titre est-il le bon ?"),
            ("resolved", "Ana", ""),
            ("reopened", "Ana", ""),
        ]
        # Les messages système ne sont ni des réponses ni le texte de la remarque.
        listed = (await ana.get(_root(space), params={"path": OBJ})).json()["remarks"]
        assert listed[0]["message_count"] == 1
        assert listed[0]["text"] == "Le titre est-il le bon ?"


async def test_double_resolution_sans_second_message(app: FastAPI, space: ApiSpace) -> None:
    """Deux clics ou deux onglets : la remarque reste résolue, une seule trace."""
    async with _as(app, "ana@example.org") as ana:
        remark_id = await _remark(ana, space)
        await _resolve(ana, space, remark_id)
        again = await _resolve(ana, space, remark_id)
        assert [m["kind"] for m in again["messages"]] == ["message", "resolved"]
        reopen_open = await ana.post(f"{_root(space)}/{remark_id}/reopen")
        reopen_twice = await ana.post(f"{_root(space)}/{remark_id}/reopen")
        assert reopen_open.status_code == reopen_twice.status_code == 200
        assert [m["kind"] for m in reopen_twice.json()["messages"]] == [
            "message",
            "resolved",
            "reopened",
        ]


async def test_critere_3_la_liste_dit_qui_est_resolue(app: FastAPI, space: ApiSpace) -> None:
    """Le badge (ticket 2) et « Mes remarques » (ticket 4) comptent sur `resolved_at`."""
    async with _as(app, "ana@example.org") as ana:
        open_id = await _remark(ana, space, text="Ouverte")
        done_id = await _remark(ana, space, text="Close")
        await _resolve(ana, space, done_id)
        listed = (await ana.get(_root(space), params={"path": OBJ})).json()["remarks"]
        state = {r["id"]: r["resolved_at"] is not None for r in listed}
        assert state == {open_id: False, done_id: True}


async def test_critere_4_purge_selon_le_delai(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "ana@example.org") as ana:
        old = await _remark(ana, space, text="Ancienne")
        recent = await _remark(ana, space, text="Récente")
        never = await _remark(ana, space, text="Ouverte")
        await ana.post(f"{_root(space)}/{old}/messages", json={"text": "Une réponse"})
        await _resolve(ana, space, old)
        await _resolve(ana, space, recent)
    await _age(app, old, 31)
    await _age(app, recent, 29)
    async with app.state.pool.acquire() as conn:
        # Une remarque ouverte, même très ancienne, n'est jamais purgée.
        await conn.execute(
            "UPDATE remarks SET created_at = now() - interval '10 years', "
            "last_activity_at = now() - interval '10 years' WHERE id = $1",
            uuid.UUID(never),
        )
        assert await db_purge_resolved_remarks(conn, 30) == 1
        left = await conn.fetchval(
            "SELECT count(*) FROM remark_messages WHERE remark_id = $1", uuid.UUID(old)
        )
        assert left == 0
    assert not await _exists(app, old)
    assert await _exists(app, recent)
    assert await _exists(app, never)


async def test_rouverte_puis_reresolue_repart_de_la_derniere_resolution(
    app: FastAPI, space: ApiSpace
) -> None:
    async with _as(app, "ana@example.org") as ana:
        remark_id = await _remark(ana, space)
        await _resolve(ana, space, remark_id)
        await _age(app, remark_id, 40)
        await ana.post(f"{_root(space)}/{remark_id}/reopen")
        await _resolve(ana, space, remark_id)
    async with app.state.pool.acquire() as conn:
        assert await db_purge_resolved_remarks(conn, 30) == 0
    assert await _exists(app, remark_id)


async def test_critere_5_et_6_delai_de_la_page_relu_a_chaque_purge(
    app: FastAPI, space: ApiSpace
) -> None:
    """Le ménage périodique de l'application lit le délai de la page « Paramètres » ; un
    nouveau délai vaut pour les remarques déjà résolues ; relancer ne fait rien de plus."""
    async with _as(app, "ana@example.org") as ana:
        remark_id = await _remark(ana, space)
        await _resolve(ana, space, remark_id)
    await _age(app, remark_id, 10)
    await app_module._purge_once(app)
    assert await _exists(app, remark_id)  # 30 jours par défaut
    async with app.state.pool.acquire() as conn:
        await db_set(conn, REMARKS_RESOLVED_DAYS, 7, None)
    await app_module._purge_once(app)
    assert not await _exists(app, remark_id)
    # Critère 6 : une nouvelle passe, et une remarque déjà purgée, ne sont pas des erreurs.
    await app_module._purge_once(app)
    async with app.state.pool.acquire() as conn:
        assert await db_purge_resolved_remarks(conn, 7) == 0
    async with _as(app, "ana@example.org") as ana:
        gone = await ana.post(f"{_root(space)}/{remark_id}/reopen")
        assert (gone.status_code, gone.json()["error"]) == (404, "remark_not_found")


async def test_reglage_sur_la_page_parametres(space: ApiSpace) -> None:
    """Le délai est un paramètre de la page « Paramètres » (administration) : 30 jours par
    défaut, d'un jour à dix ans."""
    listed = (await space.client.get("/api/settings")).json()["settings"]
    found = next(s for s in listed if s["key"] == REMARKS_RESOLVED_DAYS)
    assert (found["value"], found["minimum"], found["maximum"], found["unit"]) == (
        30,
        1,
        3650,
        "days",
    )
    assert (
        await space.client.put(f"/api/settings/{REMARKS_RESOLVED_DAYS}", json={"value": 0})
    ).status_code == 400
    put = await space.client.put(f"/api/settings/{REMARKS_RESOLVED_DAYS}", json={"value": 7})
    assert (put.status_code, put.json()["value"], put.json()["source"]) == (200, 7, "page")
