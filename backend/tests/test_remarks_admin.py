"""L'administration des remarques d'un espace, dans « Réglages » (epic « Remarques »,
ticket 5 ; décisions de Gael du 22/12/2026) : réservée à qui administre l'espace
(`spaces:admin`), elle montre tout, remarques privées et orphelines comprises, et permet
de résoudre une remarque."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace
from tests.test_remarks import _as, _create, _ids, _person, remarks_space


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await remarks_space(app, client, tmp_path)
    # Fay administre l'espace, sans le droit « Remarques » ; Gus le voit seulement.
    fay = await _person(app, "fay@example.org", ["spaces:read"])
    await _person(app, "gus@example.org", ["spaces:read", "cartographie:read"])
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) "
            "VALUES ($1, $2, 'spaces:admin')",
            uuid.UUID(sp.space_id),
            fay,
        )
    return sp


def _admin(space: ApiSpace) -> str:
    return f"/api/spaces/{space.space_id}/remarks-admin"


async def test_admin_voit_tout_et_resout(app: FastAPI, space: ApiSpace) -> None:
    (cyd,) = await _ids(app, "cyd@example.org")
    async with _as(app, "ana@example.org") as ana:
        status, public = await _create(ana, space)
        assert status == 201, public
        status, private = await _create(
            ana, space, visibility="private", text="Entre nous", recipients=[cyd]
        )
        assert status == 201, private
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE remarks SET orphaned_at = now() WHERE id = $1", uuid.UUID(public["id"])
        )

    async with _as(app, "fay@example.org") as fay:
        listed = (await fay.get(_admin(space))).json()
        assert sorted(r["id"] for r in listed["remarks"]) == sorted([public["id"], private["id"]])
        assert listed["truncated"] is False
        orphans = (await fay.get(_admin(space), params={"state": "orphan"})).json()["remarks"]
        assert [r["id"] for r in orphans] == [public["id"]]
        # Le texte d'une remarque privée se lit aussi.
        detail = (await fay.get(f"{_admin(space)}/{private['id']}")).json()
        assert detail["text"] == "Entre nous"
        assert [m["body"] for m in detail["messages"]] == ["Entre nous"]

        resolved = await fay.post(f"{_admin(space)}/{public['id']}/resolve")
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["state"] == "resolved"
        assert body["resolved_by"]["label"] == "Fay"
        assert [m["kind"] for m in body["messages"]] == ["message", "resolved"]
        # Une seconde fois : sans effet.
        again = (await fay.post(f"{_admin(space)}/{public['id']}/resolve")).json()
        assert [m["kind"] for m in again["messages"]] == ["message", "resolved"]

        unknown = await fay.get(f"{_admin(space)}/{uuid.uuid4()}")
        assert (unknown.status_code, unknown.json()["error"]) == (404, "remark_not_found")
        refused = await fay.get(_admin(space), params={"state": "autre"})
        assert refused.status_code == 422


async def test_sans_administrer_l_espace_refuse(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "ana@example.org") as ana:
        status, created = await _create(ana, space)
        assert status == 201, created
    for email in ("ana@example.org", "gus@example.org"):
        async with _as(app, email) as client:
            assert (await client.get(_admin(space))).status_code == 403
            assert (await client.get(f"{_admin(space)}/{created['id']}")).status_code == 403
            resolve = await client.post(f"{_admin(space)}/{created['id']}/resolve")
            assert resolve.status_code == 403
