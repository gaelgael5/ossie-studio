"""« Mes remarques » et l'enveloppe du menu utilisateur (epic « Remarques », ticket 4).
Les critères d'acceptation sont cités."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.remarks.inbox import object_link
from tests.space_fixture import ApiSpace
from tests.test_remarks import OBJ, _as, _create, _ids, _root
from tests.test_remarks import space as space  # fixture partagée

MINE = "/api/me/remarks"
UNREAD = "/api/me/remarks/unread"


async def _unread(client: AsyncClient) -> int:
    response = await client.get(UNREAD)
    assert response.status_code == 200, response.text
    count = response.json()["count"]
    assert isinstance(count, int)
    return count


async def _mine(client: AsyncClient) -> list[dict[str, Any]]:
    response = await client.get(MINE)
    assert response.status_code == 200, response.text
    remarks = response.json()["remarks"]
    assert isinstance(remarks, list)
    return remarks


async def _read(client: AsyncClient, space: ApiSpace, remark_id: str) -> int:
    return (await client.post(f"{_root(space)}/{remark_id}/read")).status_code


async def _tagged_remark(app: FastAPI, space: ApiSpace, *emails: str, **body: object) -> str:
    ids = await _ids(app, *emails)
    async with _as(app, "ana@example.org") as ana:
        status, created = await _create(ana, space, recipients=ids, **body)
        assert status == 201, created
    return str(created["id"])


async def test_critere_1_enveloppe_puis_lue(app: FastAPI, space: ApiSpace) -> None:
    async with _as(app, "bob@example.org") as bob:
        assert await _unread(bob) == 0
    first = await _tagged_remark(app, space, "bob@example.org")
    second = await _tagged_remark(app, space, "bob@example.org", text="Et la date ?")
    async with _as(app, "bob@example.org") as bob:
        assert await _unread(bob) == 2
        listed = await _mine(bob)
        assert [r["id"] for r in listed] == [second, first]
        assert all(r["unread"] for r in listed)
        assert listed[1]["author"]["label"] == "Ana"
        assert listed[1]["state"] == "open"
        assert listed[1]["text"] == "Le titre est-il le bon ?"
        assert listed[1]["space"]["id"] == space.space_id
        assert await _read(bob, space, first) == 204
        assert await _unread(bob) == 1
        assert await _read(bob, space, second) == 204
        assert await _unread(bob) == 0
        assert not any(r["unread"] for r in await _mine(bob))
    # L'auteur n'est pas tagué : rien pour lui.
    async with _as(app, "ana@example.org") as ana:
        assert await _unread(ana) == 0
        assert await _mine(ana) == []
        assert await _read(ana, space, first) == 204


async def test_critere_2_nouvelle_reponse_sauf_pour_son_auteur(
    app: FastAPI, space: ApiSpace
) -> None:
    remark_id = await _tagged_remark(app, space, "bob@example.org", "cyd@example.org")
    url = f"{_root(space)}/{remark_id}/messages"
    for email in ("bob@example.org", "cyd@example.org"):
        async with _as(app, email) as person:
            assert await _read(person, space, remark_id) == 204
            assert await _unread(person) == 0
    async with _as(app, "bob@example.org") as bob:
        assert (await bob.post(url, json={"text": "Oui, il est bon."})).status_code == 201
        assert await _unread(bob) == 0
    async with _as(app, "cyd@example.org") as cyd:
        assert await _unread(cyd) == 1
    async with _as(app, "ana@example.org") as ana:
        assert (await ana.post(url, json={"text": "Merci."})).status_code == 201
    async with _as(app, "bob@example.org") as bob:
        assert await _unread(bob) == 1


async def test_critere_3_resolue_sans_enveloppe(app: FastAPI, space: ApiSpace) -> None:
    remark_id = await _tagged_remark(app, space, "bob@example.org")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE remarks SET resolved_at = now() WHERE id = $1", uuid.UUID(remark_id)
        )
    async with _as(app, "bob@example.org") as bob:
        assert await _unread(bob) == 0
        (listed,) = await _mine(bob)
        assert (listed["state"], listed["unread"]) == ("resolved", False)
        assert listed["resolved_at"] is not None


async def test_critere_4_retire_d_une_privee_ne_la_voit_plus(app: FastAPI, space: ApiSpace) -> None:
    remark_id = await _tagged_remark(app, space, "bob@example.org", visibility="private")
    (bob_id,) = await _ids(app, "bob@example.org")
    async with _as(app, "bob@example.org") as bob:
        assert [r["id"] for r in await _mine(bob)] == [remark_id]
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM remark_recipients WHERE remark_id = $1 AND user_id = $2",
            uuid.UUID(remark_id),
            uuid.UUID(bob_id),
        )
    async with _as(app, "bob@example.org") as bob:
        assert await _mine(bob) == []
        assert await _unread(bob) == 0
        assert await _read(bob, space, remark_id) == 404
    # Une autre personne qui a le droit ne peut ni la marquer ni savoir qu'elle existe.
    async with _as(app, "cyd@example.org") as cyd:
        assert await _read(cyd, space, remark_id) == 404


async def _index_published(app: FastAPI, space: ApiSpace, path: str, documents: list[Any]) -> None:
    """Le fichier dans l'index des documents de la branche publiée (cache dérivé de Git)."""
    async with app.state.pool.acquire() as conn:
        view = await conn.fetchval(
            "INSERT INTO doc_index_view (space_id, branch_id) VALUES ($1, $2) "
            "ON CONFLICT (space_id, branch_id, user_id) DO UPDATE SET head = NULL RETURNING id",
            uuid.UUID(space.space_id),
            uuid.UUID(space.branch_id),
        )
        content = await conn.fetchval(
            "INSERT INTO doc_index_content (space_id, path, blob, indexer_version, documents) "
            "VALUES ($1, $2, $3, 1, $4::jsonb) RETURNING id",
            uuid.UUID(space.space_id),
            path,
            uuid.uuid4().hex,
            json.dumps(documents),
        )
        await conn.execute(
            "INSERT INTO doc_index_file (view_id, path, content_id) VALUES ($1, $2, $3)",
            view,
            path,
            content,
        )


async def test_objet_cliquable_vers_sa_fiche(app: FastAPI, space: ApiSpace) -> None:
    remark_id = await _tagged_remark(app, space, "bob@example.org")
    await _index_published(
        app,
        space,
        OBJ,
        [
            {
                "document_type": "carto_objet",
                "identity": {"type": "livre", "key": "LIV-1"},
                "name": "Un livre relu",
            }
        ],
    )
    async with _as(app, "bob@example.org") as bob:
        (listed,) = await _mine(bob)
    assert listed["object"] == {
        "name": "Un livre relu",
        "url": f"/cartographie/objets/livre/LIV-1?espace={space.space_id}&remarque={remark_id}",
    }


async def test_critere_5_objet_introuvable_reste_liste_et_s_ouvre(
    app: FastAPI, space: ApiSpace
) -> None:
    """Objet absent du contenu publié (supprimé, déplacé, pas indexé) : la remarque reste
    listée, sans lien vers une fiche, et s'ouvre."""
    remark_id = await _tagged_remark(app, space, "bob@example.org")
    async with _as(app, "bob@example.org") as bob:
        (listed,) = await _mine(bob)
        assert listed["object"] is None
        opened = await bob.get(f"{_root(space)}/{remark_id}")
        assert opened.status_code == 200
        assert await _read(bob, space, remark_id) == 204


def test_lien_d_un_document_de_la_documentation_et_types_sans_page() -> None:
    space_id, remark_id = uuid.uuid4(), uuid.uuid4()
    link = object_link(
        space_id,
        remark_id,
        {"document_type": "documentation", "identity": {"path": "guides/accueil"}, "name": "A"},
    )
    assert link == {
        "name": "A",
        "url": f"/documentation?doc=guides%2Faccueil&espace={space_id}&remarque={remark_id}",
    }
    assert object_link(space_id, remark_id, {"document_type": "inconnu", "identity": {}}) is None
    assert (
        object_link(space_id, remark_id, {"document_type": "carto_objet", "identity": {}}) is None
    )
    assert object_link(space_id, remark_id, None) is None


async def test_critere_6_sans_le_droit_ni_enveloppe_ni_liste(app: FastAPI, space: ApiSpace) -> None:
    remark_id = await _tagged_remark(app, space, "bob@example.org")
    async with _as(app, "dan@example.org") as dan:
        assert (await dan.get(UNREAD)).status_code == 403
        assert (await dan.get(MINE)).status_code == 403
        assert await _read(dan, space, remark_id) == 403
    # Eve a le droit mais ne voit pas la cartographie : une remarque sur un objet de la
    # cartographie ne lui est ni comptée ni listée, même si elle y figure.
    (eve_id,) = await _ids(app, "eve@example.org")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO remark_recipients (remark_id, user_id) VALUES ($1, $2)",
            uuid.UUID(remark_id),
            uuid.UUID(eve_id),
        )
    async with _as(app, "eve@example.org") as eve:
        assert await _unread(eve) == 0
        assert await _mine(eve) == []
