"""Remarques sur les objets publiés (epic « Remarques », ticket 1) : poser, lire,
répondre ; droit, visibilité, destinataires. Les critères d'acceptation sont cités."""

from __future__ import annotations

import subprocess
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.authz.paths import read_capabilities
from ossie_studio.models import User
from ossie_studio.profiles.service import (
    load_capabilities,
    load_capabilities_of_active_users,
)
from ossie_studio.remarks.policy import (
    RemarkParties,
    default_recipient_emails,
    may_resolve,
    may_take_part,
)
from ossie_studio.spaces.workdir import PathAuthors
from tests.conftest import ADMIN_EMAIL, create_plain_user, login
from tests.space_fixture import ApiSpace, forge_read, git, make_api_space

PASSWORD = "motdepasse-solide"
REMARKS = ["spaces:read", "cartographie:read", "remarks:use"]
OBJ = "cartographie/objets/livre/liv-1.yaml"
OTHER = "cartographie/objets/livre/liv-2.yaml"


def _commit(space: ApiSpace, edits: dict[str, str], email: str) -> None:
    """Un commit sur la forge, signé par `email` (comme une publication par l'application)."""
    clone = space.tmp / f"forge-{uuid.uuid4().hex[:6]}"
    git(
        space.tmp,
        "clone",
        "-q",
        "-b",
        "work/principale",
        space.url.removeprefix("file://"),
        str(clone),
    )
    for rel, text in edits.items():
        (clone / rel).parent.mkdir(parents=True, exist_ok=True)
        (clone / rel).write_text(text)
    subprocess.run(
        ["git", "-c", f"user.email={email}", "-c", "user.name=Quelqu'un", "add", "-A"],
        cwd=clone,
        check=True,
    )
    subprocess.run(
        [
            "git",
            "-c",
            f"user.email={email}",
            "-c",
            "user.name=Quelqu'un",
            "commit",
            "-q",
            "-m",
            "x",
        ],
        cwd=clone,
        check=True,
    )
    git(clone, "push", "-q", "origin", "work/principale")


async def _person(app: FastAPI, email: str, caps: list[str]) -> uuid.UUID:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"p-{uuid.uuid4().hex[:8]}",
            caps,
        )
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $2, display_name = $3 WHERE email = $1 RETURNING id",
            email,
            profile,
            email.split("@")[0].capitalize(),
        )
    assert isinstance(user_id, uuid.UUID)
    return user_id


@asynccontextmanager
async def _as(app: FastAPI, email: str) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client, email, PASSWORD)
        yield client


async def remarks_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace, ses personnes (Ana, Bob, Cyd avec le droit ; Dan sans ; Eve sans la
    cartographie) et deux objets publiés. Repris par `test_mcp_remarks.py`."""
    space = await make_api_space(client, app, tmp_path)
    await _person(app, "ana@example.org", REMARKS)
    await _person(app, "bob@example.org", REMARKS)
    await _person(app, "cyd@example.org", REMARKS)
    # Lit la cartographie, sans le droit « Remarques ».
    await _person(app, "dan@example.org", ["spaces:read", "cartographie:read"])
    # Le droit « Remarques », sans voir la cartographie.
    await _person(app, "eve@example.org", ["spaces:read", "remarks:use"])
    _commit(space, {OBJ: "cle: LIV-1\ntype: livre\nnom: Un livre\n"}, "bob@example.org")
    _commit(space, {OBJ: "cle: LIV-1\ntype: livre\nnom: Un livre relu\n"}, "cyd@example.org")
    _commit(space, {OTHER: "cle: LIV-2\ntype: livre\nnom: Autre\n"}, "inconnu@example.com")
    return space


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await remarks_space(app, client, tmp_path)


def _root(space: ApiSpace) -> str:
    return f"/api/spaces/{space.space_id}/remarks"


async def _create(
    client: AsyncClient, space: ApiSpace, **body: object
) -> tuple[int, dict[str, Any]]:
    payload: dict[str, object] = {
        "branch_id": space.branch_id,
        "path": OBJ,
        "visibility": "public",
        "text": "Le titre est-il le bon ?",
        "recipients": [],
        **body,
    }
    response = await client.post(_root(space), json=payload)
    return response.status_code, response.json()


async def _ids(app: FastAPI, *emails: str) -> list[str]:
    async with app.state.pool.acquire() as conn:
        return [
            str(await conn.fetchval("SELECT id FROM users WHERE email = $1", e)) for e in emails
        ]


async def test_critere_1_publique_visible_de_tout_detenteur(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "ana@example.org") as ana:
        status, created = await _create(ana, space)
        assert status == 201, created
        assert created["visibility"] == "public"
        assert created["path"] == OBJ
        assert [m["body"] for m in created["messages"]] == ["Le titre est-il le bon ?"]
        mine = (await ana.get(_root(space), params={"path": OBJ})).json()["remarks"]
        assert [r["id"] for r in mine] == [created["id"]]
    async with _as(app, "bob@example.org") as bob:
        seen = (await bob.get(_root(space), params={"path": OBJ})).json()["remarks"]
        assert [r["id"] for r in seen] == [created["id"]]
        assert seen[0]["author"]["label"] == "Ana"
        assert seen[0]["text"] == "Le titre est-il le bon ?"
        assert seen[0]["message_count"] == 1


async def test_critere_2_privee_auteur_et_destinataires_seulement(
    app: FastAPI, space: ApiSpace
) -> None:
    (bob_id,) = await _ids(app, "bob@example.org")
    async with _as(app, "ana@example.org") as ana:
        status, created = await _create(ana, space, visibility="private", recipients=[bob_id])
        assert status == 201, created
    remark_url = f"{_root(space)}/{created['id']}"
    async with _as(app, "bob@example.org") as bob:
        assert (await bob.get(remark_url)).status_code == 200
        listed = (await bob.get(_root(space), params={"path": OBJ})).json()["remarks"]
        assert [r["id"] for r in listed] == [created["id"]]
    async with _as(app, "cyd@example.org") as cyd:
        listed = (await cyd.get(_root(space), params={"path": OBJ})).json()["remarks"]
        assert listed == []
        hidden = await cyd.get(remark_url)
        assert (hidden.status_code, hidden.json()["error"]) == (404, "remark_not_found")
        reply = await cyd.post(f"{remark_url}/messages", json={"text": "Je m'invite"})
        assert reply.status_code == 404


async def test_critere_3_destinataires_par_defaut(app: FastAPI, space: ApiSpace) -> None:
    """Créateur (premier commit) puis dernier auteur ; l'auteur de la remarque n'y est pas."""
    async with _as(app, "ana@example.org") as ana:
        target = await ana.get(
            f"{_root(space)}/target", params={"path": OBJ, "branch_id": space.branch_id}
        )
        assert target.status_code == 200, target.text
        body = target.json()
        assert body["published"] is True
        assert [p["email"] for p in body["recipients"]] == ["bob@example.org", "cyd@example.org"]
    async with _as(app, "bob@example.org") as bob:
        target = await bob.get(
            f"{_root(space)}/target", params={"path": OBJ, "branch_id": space.branch_id}
        )
        assert [p["email"] for p in target.json()["recipients"]] == ["cyd@example.org"]


def test_critere_3_meme_personne_une_seule_fois() -> None:
    authors = PathAuthors(True, "Bob@Example.org", "bob@example.org")
    assert default_recipient_emails(authors) == ["bob@example.org"]
    assert default_recipient_emails(PathAuthors(False)) == []


async def test_critere_4_auteur_inconnu_ou_sans_droit_non_propose(
    app: FastAPI, space: ApiSpace
) -> None:
    _commit(space, {OTHER: "cle: LIV-2\ntype: livre\nnom: Autre relu\n"}, "dan@example.org")
    async with _as(app, "ana@example.org") as ana:
        target = await ana.get(
            f"{_root(space)}/target", params={"path": OTHER, "branch_id": space.branch_id}
        )
        assert target.status_code == 200, target.text
        assert target.json() == {"published": True, "recipients": []}


async def test_critere_5_recherche_ne_propose_que_les_detenteurs(
    app: FastAPI, space: ApiSpace
) -> None:
    async with _as(app, "ana@example.org") as ana:
        people = (await ana.get(f"{_root(space)}/people", params={"path": OBJ})).json()["people"]
        emails = {p["email"] for p in people}
        # Pas dan (sans le droit), pas eve (ne voit pas la cartographie), pas ana elle-même ;
        # l'administrateur tient toutes les capacités.
        assert emails == {"bob@example.org", "cyd@example.org", ADMIN_EMAIL}
        filtered = await ana.get(f"{_root(space)}/people", params={"path": OBJ, "q": "BO"})
        assert [p["email"] for p in filtered.json()["people"]] == ["bob@example.org"]
        (dan_id,) = await _ids(app, "dan@example.org")
        status, refused = await _create(ana, space, recipients=[dan_id])
        assert (status, refused["error"]) == (422, "remark_recipient_invalid")


async def test_critere_6_propriete_visee(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "ana@example.org") as ana:
        status, created = await _create(ana, space, property_path="nom")
        assert status == 201, created
        assert created["property_path"] == "nom"


async def test_critere_7_repondre_et_message_vide(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "ana@example.org") as ana:
        _, created = await _create(ana, space)
    url = f"{_root(space)}/{created['id']}/messages"
    async with _as(app, "bob@example.org") as bob:
        empty = await bob.post(url, json={"text": "   \n "})
        assert (empty.status_code, empty.json()["error"]) == (422, "remark_text_empty")
        reply = await bob.post(url, json={"text": "Oui, c'est le bon."})
        assert reply.status_code == 201, reply.text
        message = reply.json()
        assert message["author"]["label"] == "Bob"
        assert message["created_at"]
        assert message["by_agent"] is False
        detail = (await bob.get(f"{_root(space)}/{created['id']}")).json()
        assert [m["body"] for m in detail["messages"]] == [
            "Le titre est-il le bon ?",
            "Oui, c'est le bon.",
        ]
        assert detail["message_count"] == 2
    async with _as(app, "ana@example.org") as ana:
        status, empty_remark = await _create(ana, space, text=" ")
        assert (status, empty_remark["error"]) == (422, "remark_text_empty")


async def test_critere_8_sans_le_droit_tout_est_refuse(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "ana@example.org") as ana:
        _, created = await _create(ana, space)
    for email in ("dan@example.org", "eve@example.org"):
        async with _as(app, email) as other:
            assert (await other.get(_root(space), params={"path": OBJ})).status_code == 403
            status, _ = await _create(other, space)
            assert status == 403
            assert (await other.get(f"{_root(space)}/{created['id']}")).status_code in (403, 404)
            reply = await other.post(f"{_root(space)}/{created['id']}/messages", json={"text": "x"})
            assert reply.status_code in (403, 404)


async def test_critere_9_rien_n_est_ecrit_dans_l_espace(app: FastAPI, space: ApiSpace) -> None:
    head = git(
        space.tmp, "--git-dir", space.url.removeprefix("file://"), "rev-parse", "work/principale"
    )
    before = forge_read(space, OBJ)
    async with _as(app, "ana@example.org") as ana:
        _, created = await _create(ana, space)
        await ana.post(f"{_root(space)}/{created['id']}/messages", json={"text": "Suite"})
    after = git(
        space.tmp, "--git-dir", space.url.removeprefix("file://"), "rev-parse", "work/principale"
    )
    assert after == head
    assert forge_read(space, OBJ) == before


async def test_objet_non_publie_refuse(app: FastAPI, space: ApiSpace) -> None:
    draft_only = "cartographie/objets/livre/liv-9.yaml"
    async with _as(app, "ana@example.org") as ana:
        target = await ana.get(
            f"{_root(space)}/target", params={"path": draft_only, "branch_id": space.branch_id}
        )
        assert target.json() == {"published": False, "recipients": []}
        status, refused = await _create(ana, space, path=draft_only)
        assert (status, refused["error"]) == (409, "remark_object_unpublished")


@pytest.mark.parametrize(
    "path", ["", "/etc/passwd", "a/../b", "-c", "a//b", "a\\b", "a/./b", "a/\x01"]
)
async def test_chemin_refuse(app: FastAPI, space: ApiSpace, path: str) -> None:
    async with _as(app, "ana@example.org") as ana:
        status, refused = await _create(ana, space, path=path)
        assert (status, refused["error"]) == (422, "remark_path_invalid")


async def test_branche_d_un_autre_espace_refusee(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "ana@example.org") as ana:
        status, refused = await _create(ana, space, branch_id=str(uuid.uuid4()))
        assert (status, refused["error"]) == (404, "branch_not_found")


async def test_capacites_en_bloc_comme_une_par_une(app: FastAPI, space: ApiSpace) -> None:
    """`load_capabilities_of_active_users` suit les règles de `load_capabilities`."""
    async with app.state.pool.acquire() as conn:
        bulk = await load_capabilities_of_active_users(conn, uuid.UUID(space.space_id))
        rows = await conn.fetch("SELECT * FROM users WHERE disabled_at IS NULL")
        for row in rows:
            one = await load_capabilities(conn, User.from_row(row), uuid.UUID(space.space_id))
            one -= {"spaces:admin", "spaces:delete"}
            assert bulk.get(row["id"], set()) == one, row["email"]


def test_regles_de_la_politique() -> None:
    assert read_capabilities(OBJ) == ("cartographie:read",)
    assert may_take_part(REMARKS, OBJ)
    assert not may_take_part(["spaces:read", "cartographie:read"], OBJ)
    assert not may_take_part(["spaces:read", "remarks:use"], OBJ)
    # Un fichier qu'aucun écran n'écrit : voir l'espace suffit.
    assert may_take_part(["spaces:read", "remarks:use"], "LISEZMOI.md")
    author, tagged, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    parties = RemarkParties(author, frozenset({tagged}))
    assert may_resolve(parties, author) and may_resolve(parties, tagged)
    assert not may_resolve(parties, other)
