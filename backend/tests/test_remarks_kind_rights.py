"""Une remarque suit les droits de lecture de l'objet qu'elle vise, droits par type
compris (décision 2 de Gael, 21/12/2026) : un type masqué à quelqu'un, il ne voit ni ne
reçoit les remarques de ses objets ; un référentiel interne, de même.

Le test d'attaque : Bob a le droit « Remarques », mais le type de l'objet lui est masqué.
Il ne lit pas la remarque publique (404 comme une remarque inconnue), ne peut pas être
tagué, et ne la voit ni dans « Mes remarques » ni par MCP."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_kind_rights_cartographie import _profile, _team_member
from tests.test_mcp_remarks import _agent, _body, _ok, _slug
from tests.test_remarks import REMARKS, _as, _create, _ids, _person, _root
from tests.test_remarks_follow import _compare_base

SRV = "cartographie/objets/serveur/srv-1.yaml"
APP = "cartographie/objets/application/app-a.yaml"
LINK = "cartographie/objets/flux/flx-as.yaml"
INTERNAL = "referentiels/icones/valeurs.json"
SERVER_KIND = "cartographie-objet:serveur"

# Une librairie en ligne : une application, un serveur, un flux de l'une vers l'autre, et
# un référentiel réservé à l'application.
FILES: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/types/serveur.schema.yaml": "title: Serveur\nx-archimate: Node\ntype: object\n",
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
    APP: "cle: APP-A\ntype: application\nnom: Catalogue\n",
    SRV: "cle: SRV-1\ntype: serveur\nnom: Stock des livres\n",
    LINK: (
        "cle: FLX-AS\ntype: flux\nnom: Lecture du stock\n"
        "source: application/APP-A\ncible: serveur/SRV-1\n"
    ),
    "referentiels/icones/modele.schema.yaml": (
        "title: Icônes\ntype: object\nx-interne: true\nx-key: [code]\n"
        "required: [code]\nproperties: {code: {type: string}}\n"
    ),
    INTERNAL: json.dumps([{"code": "star"}]),
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, FILES)
    await _person(app, "ana@example.org", [*REMARKS, "referentiels:read"])
    # Bob : le droit « Remarques » par son équipe ; le type Serveur lui sera masqué.
    await _team_member(
        app, "bob@example.org", await _profile(app, [*REMARKS, "referentiels:read"], {})
    )
    # L'index publié de l'espace (un cache de Git), tel que l'écran le tient à jour.
    found = await api_space.client.get(f"{api_space.base}/recherche", params={"q": "stock"})
    assert found.status_code == 200, found.text
    return api_space


async def _mask_server(app: FastAPI) -> None:
    """Le profil de l'équipe de Bob masque désormais le type Serveur."""
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles p SET kind_rights = $2::jsonb FROM teams t, user_teams ut, users u "
            "WHERE t.profile_id = p.id AND ut.team_id = t.id AND u.id = ut.user_id "
            "AND u.email = $1",
            "bob@example.org",
            json.dumps({SERVER_KIND: []}),
        )


async def test_type_masque_bob_ne_voit_ni_ne_recoit(app: FastAPI, space: ApiSpace) -> None:
    (bob_id,) = await _ids(app, "bob@example.org")
    async with _as(app, "ana@example.org") as ana:
        status, public = await _create(ana, space, path=SRV, recipients=[bob_id])
        assert status == 201, public
        status, on_app = await _create(ana, space, path=APP, recipients=[bob_id])
        assert status == 201, on_app
    async with _as(app, "bob@example.org") as bob:
        listed = (await bob.get("/api/me/remarks")).json()["remarks"]
        assert sorted(r["id"] for r in listed) == sorted([public["id"], on_app["id"]])

    await _mask_server(app)
    remark_url = f"{_root(space)}/{public['id']}"
    async with _as(app, "bob@example.org") as bob:
        hidden = await bob.get(remark_url)
        assert (hidden.status_code, hidden.json()["error"]) == (404, "remark_not_found")
        unknown = await bob.get(f"{_root(space)}/{uuid.uuid4()}")
        assert unknown.status_code == 404
        assert (await bob.post(f"{remark_url}/messages", json={"text": "Lu"})).status_code == 404
        assert (await bob.post(f"{remark_url}/read")).status_code == 404
        assert (await bob.get(_root(space), params={"path": SRV})).status_code == 403
        # « Mes remarques » et l'enveloppe : seule la remarque sur l'application reste.
        mine = (await bob.get("/api/me/remarks")).json()["remarks"]
        assert [r["id"] for r in mine] == [on_app["id"]]
        assert (await bob.get("/api/me/remarks/unread")).json()["count"] == 1
        # Les autres objets restent ouverts : la remarque sur l'application se lit.
        assert (await bob.get(f"{_root(space)}/{on_app['id']}")).status_code == 200
    async with _as(app, "ana@example.org") as ana:
        # Bob n'est plus proposé ni taguable sur le serveur, il l'est sur l'application.
        people = (await ana.get(f"{_root(space)}/people", params={"path": SRV})).json()
        assert "bob@example.org" not in [p["email"] for p in people["people"]]
        people = (await ana.get(f"{_root(space)}/people", params={"path": APP})).json()
        assert "bob@example.org" in [p["email"] for p in people["people"]]
        status, refused = await _create(ana, space, path=SRV, recipients=[bob_id])
        assert (status, refused["error"]) == (422, "remark_recipient_invalid")
        # Une relation se voit dès qu'une de ses extrémités est visible (règle de l'écran).
        status, _ = await _create(ana, space, path=LINK, recipients=[bob_id])
        assert status == 201

    token = await _agent(app, "bob@example.org")
    slug = await _slug(app, space)
    listed = _ok(await call_tool(app, token, "list_remarks", {"space": slug, "state": "all"}))
    assert public["id"] not in [r["id"] for r in listed["remarks"]]
    assert on_app["id"] in [r["id"] for r in listed["remarks"]]
    read = await call_tool(app, token, "read_remark", {"remark": public["id"]})
    assert read.is_error
    assert _body(read)["error"] == "remark_not_found"
    reply = await call_tool(app, token, "reply_remark", {"remark": public["id"], "text": "Vu"})
    assert reply.is_error
    assert _body(reply)["error"] == "remark_not_found"


async def test_referentiel_interne_reserve(app: FastAPI, space: ApiSpace) -> None:
    """Un référentiel interne ne se lit qu'avec `referentiels:internal_read` : ses
    remarques non plus."""
    await _person(app, "cyd@example.org", [*REMARKS, "referentiels:read"])
    await _person(
        app, "dan@example.org", [*REMARKS, "referentiels:read", "referentiels:internal_read"]
    )
    async with _as(app, "dan@example.org") as dan:
        status, created = await _create(dan, space, path=INTERNAL)
        assert status == 201, created
        people = (await dan.get(f"{_root(space)}/people", params={"path": INTERNAL})).json()
        assert "cyd@example.org" not in [p["email"] for p in people["people"]]
    async with _as(app, "cyd@example.org") as cyd:
        hidden = await cyd.get(f"{_root(space)}/{created['id']}")
        assert (hidden.status_code, hidden.json()["error"]) == (404, "remark_not_found")


async def test_orpheline_suit_le_type_enregistre(app: FastAPI, space: ApiSpace) -> None:
    """L'objet disparaît du contenu publié (push direct) : sa remarque, orpheline, reste
    visible à qui pouvait voir son type, enregistré avec elle (décision de Gael,
    22/12/2026). Une relation garde les types de ses extrémités."""
    (bob_id,) = await _ids(app, "bob@example.org")
    async with _as(app, "ana@example.org") as ana:
        status, on_server = await _create(ana, space, path=SRV, recipients=[bob_id])
        assert status == 201, on_server
        status, on_link = await _create(ana, space, path=LINK, recipients=[bob_id])
        assert status == 201, on_link
    async with app.state.pool.acquire() as conn:
        kinds = dict(await conn.fetch("SELECT id::text, object_kinds FROM remarks"))
    assert kinds[on_server["id"]] == [SERVER_KIND]
    assert kinds[on_link["id"]] == ["cartographie-objet:application", SERVER_KIND]

    forge_edit(space, {SRV: None, LINK: None})
    await _compare_base(app, space)
    async with app.state.pool.acquire() as conn:
        orphans = await conn.fetchval("SELECT count(*) FROM remarks WHERE orphaned_at IS NOT NULL")
    assert orphans == 2

    await _mask_server(app)
    async with _as(app, "bob@example.org") as bob:
        hidden = await bob.get(f"{_root(space)}/{on_server['id']}")
        assert (hidden.status_code, hidden.json()["error"]) == (404, "remark_not_found")
        # L'application reste visible à Bob : la relation aussi.
        link = await bob.get(f"{_root(space)}/{on_link['id']}")
        assert link.status_code == 200, link.text
        assert link.json()["state"] == "orphan"
        mine = (await bob.get("/api/me/remarks")).json()["remarks"]
        assert [r["id"] for r in mine] == [on_link["id"]]
    async with _as(app, "ana@example.org") as ana:
        # Sans réglage par type, rien ne change : Ana lit ses deux remarques.
        assert (await ana.get(f"{_root(space)}/{on_server['id']}")).status_code == 200

    # Aucun type enregistré : refus par défaut pour qui a un type réglé.
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE remarks SET object_kinds = NULL")
    async with _as(app, "bob@example.org") as bob:
        assert (await bob.get(f"{_root(space)}/{on_link['id']}")).status_code == 404
