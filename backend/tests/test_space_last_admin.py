"""Un espace ne perd jamais son dernier administrateur nommé (ticket 3e06da82, epic
« Connexions d'espace » 20eafba0).

Gael, 18/12/2026 : « Pour les admins on doit pouvoir associer plusieurs admin. on peut en
retirer. mais à la fin on ne pas supprimer le dernier ni lui retirer ses droits si c est le
dernier. »

L'administrateur global ne compte pas : il gère tous les espaces de toute façon, et la
règle garde à chaque espace une personne nommée pour gérer ses connexions."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.spaces.user_rights import (
    LastSpaceAdminError,
    db_ensure_not_last_space_admin,
    db_revoke_space_right,
)
from tests.conftest import bootstrap_admin, create_plain_user, db_fetch, db_fetchval, login

PASSWORD = "motdepasse-solide"
ADMIN = "spaces:admin"


async def _person(app: FastAPI, email: str, caps: list[str] | None = None) -> uuid.UUID:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        profile_id = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"Profil {email}",
            caps or ["spaces:read"],
        )
        value = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile_id
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _space(app: FastAPI, name: str) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        connection_id = await conn.fetchval("SELECT id FROM connections LIMIT 1")
        if connection_id is None:
            await conn.execute(
                "INSERT INTO secrets (slug, label, category, value_encrypted) "
                "VALUES ('gh-dernier-admin', 'x', 'github', '\\x00')"
            )
            connection_id = await conn.fetchval(
                "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
                "last_status) VALUES ('GH', 'gh', 'github', 'https://github.com', "
                "'gh-dernier-admin', 'moi', 'valid') RETURNING id"
            )
        value = await conn.fetchval(
            "INSERT INTO git_spaces (name, connection_id, repo_url, last_probe_status) "
            "VALUES ($1, $2, $3, 'valid') RETURNING id",
            name,
            connection_id,
            f"https://github.com/o/{name}",
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _grant(app: FastAPI, space_id: uuid.UUID, user_id: uuid.UUID, right: str) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) VALUES ($1, $2, $3)",
            space_id,
            user_id,
            right,
        )


async def _admins(app: FastAPI, space_id: uuid.UUID) -> set[uuid.UUID]:
    rows = await db_fetch(
        app,
        "SELECT user_id FROM space_user_rights WHERE space_id = $1 AND right_key = $2",
        space_id,
        ADMIN,
    )
    return {row["user_id"] for row in rows}


async def _deleted_rights(app: FastAPI) -> int:
    return int(
        await db_fetchval(
            app,
            "SELECT count(*) FROM audit_log WHERE object_type = 'space_right' "
            "AND action = 'deleted'",
        )
    )


@asynccontextmanager
async def _as(app: FastAPI, email: str) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client, email, PASSWORD)
        yield client


async def test_le_dernier_administrateur_ne_se_retire_pas(app: FastAPI) -> None:
    """Deux administrateurs : l'un retire l'autre, puis ne peut pas se retirer lui-même.
    La tentative refusée n'écrit rien au journal d'audit."""
    ana = await _person(app, "ana@example.org")
    bob = await _person(app, "bob@example.org")
    e1 = await _space(app, "e1")
    await _grant(app, e1, ana, ADMIN)
    await _grant(app, e1, bob, ADMIN)
    async with _as(app, "ana@example.org") as client:
        removed = await client.delete(f"/api/spaces/{e1}/rights/{bob}/{ADMIN}")
        alone = await client.delete(f"/api/spaces/{e1}/rights/{ana}/{ADMIN}")
    assert removed.status_code == 204, removed.text
    assert alone.status_code == 409, alone.text
    assert alone.json()["error"] == "space_last_admin"
    assert await _admins(app, e1) == {ana}
    assert await _deleted_rights(app) == 1


async def test_l_administrateur_global_ne_retire_pas_le_dernier_administrateur(
    client: AsyncClient, app: FastAPI
) -> None:
    """L'administrateur global ne compte pas comme administrateur nommé de l'espace : il
    ne peut pas retirer le seul qui reste."""
    await bootstrap_admin(client)
    cleo = await _person(app, "cleo@example.org")
    e1 = await _space(app, "e1")
    await _grant(app, e1, cleo, ADMIN)
    refused = await client.delete(f"/api/spaces/{e1}/rights/{cleo}/{ADMIN}")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "space_last_admin"
    assert await _admins(app, e1) == {cleo}
    assert await _deleted_rights(app) == 0


async def test_le_dernier_droit_de_supprimer_se_retire(client: AsyncClient, app: FastAPI) -> None:
    """La règle ne vise que `spaces:admin` : retirer `spaces:delete` à la dernière personne
    qui le tient reste permis."""
    await bootstrap_admin(client)
    dan = await _person(app, "dan@example.org")
    e1 = await _space(app, "e1")
    await _grant(app, e1, dan, ADMIN)
    await _grant(app, e1, dan, "spaces:delete")
    removed = await client.delete(f"/api/spaces/{e1}/rights/{dan}/spaces:delete")
    assert removed.status_code == 204, removed.text
    assert await _admins(app, e1) == {dan}


async def test_l_administrateur_d_un_autre_espace_ne_compte_pas(
    client: AsyncClient, app: FastAPI
) -> None:
    """Le compte se fait espace par espace : un administrateur de e2 ne sauve pas e1."""
    await bootstrap_admin(client)
    eve = await _person(app, "eve@example.org")
    fay = await _person(app, "fay@example.org")
    e1, e2 = await _space(app, "e1"), await _space(app, "e2")
    await _grant(app, e1, eve, ADMIN)
    await _grant(app, e2, fay, ADMIN)
    await _grant(app, e2, eve, ADMIN)
    refused = await client.delete(f"/api/spaces/{e1}/rights/{eve}/{ADMIN}")
    allowed = await client.delete(f"/api/spaces/{e2}/rights/{eve}/{ADMIN}")
    assert refused.status_code == 409, refused.text
    assert allowed.status_code == 204, allowed.text
    assert await _admins(app, e1) == {eve}
    assert await _admins(app, e2) == {fay}


async def test_deux_retraits_simultanes_laissent_un_administrateur(app: FastAPI) -> None:
    """Deux administrateurs se retirent l'un l'autre au même moment. Sans verrou, chaque
    transaction voit encore l'autre administrateur et les deux retraits passent : l'espace
    reste vide. Avec le verrou, la seconde attend la première, relit l'état et refuse."""
    gil = await _person(app, "gil@example.org")
    hal = await _person(app, "hal@example.org")
    e1 = await _space(app, "e1")
    await _grant(app, e1, gil, ADMIN)
    await _grant(app, e1, hal, ADMIN)
    pool = app.state.pool
    async with pool.acquire() as first, pool.acquire() as second:
        pending = first.transaction()
        await pending.start()
        try:
            assert await db_revoke_space_right(first, e1, gil, ADMIN)

            async def revoke_hal() -> bool:
                async with second.transaction():
                    return await db_revoke_space_right(second, e1, hal, ADMIN)

            task = asyncio.create_task(revoke_hal())
            await asyncio.sleep(0.3)
        finally:
            await pending.commit()
        outcome = (await asyncio.gather(task, return_exceptions=True))[0]
    assert await _admins(app, e1) == {hal}
    assert isinstance(outcome, LastSpaceAdminError), outcome
    assert outcome.space_ids == [e1]


async def test_la_regle_sert_aussi_a_la_suppression_d_un_compte(app: FastAPI) -> None:
    """Sans liste d'espaces, la garde regarde tous les espaces que la personne administre
    et nomme ceux où elle est seule : la suppression d'un compte (ticket 5f912462) la
    reprendra telle quelle. Une personne qui n'administre rien passe."""
    ivy = await _person(app, "ivy@example.org")
    jon = await _person(app, "jon@example.org")
    kim = await _person(app, "kim@example.org")
    e1, e2, e3 = await _space(app, "e1"), await _space(app, "e2"), await _space(app, "e3")
    await _grant(app, e1, ivy, ADMIN)
    await _grant(app, e2, ivy, ADMIN)
    await _grant(app, e2, jon, ADMIN)
    await _grant(app, e3, ivy, ADMIN)
    async with app.state.pool.acquire() as conn, conn.transaction():
        with pytest.raises(LastSpaceAdminError) as refused:
            await db_ensure_not_last_space_admin(conn, ivy)
        await db_ensure_not_last_space_admin(conn, jon)
        await db_ensure_not_last_space_admin(conn, kim)
    assert refused.value.space_ids == sorted([e1, e3])
