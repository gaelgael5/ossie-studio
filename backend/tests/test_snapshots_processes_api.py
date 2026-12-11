"""Exposer un processus BPMN sur un site tiers, par l'API (ticket 59ac0d8d) : le socle des
modèles (cliché, lien, index, resynchronisation, gestion) appliqué aux processus. Les
pointeurs vont dans `<clé>.extend.yaml`, à côté du BPMN : la liste des processus et la
publication les ignorent."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.process import new_process_xml
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    forge_edit,
    forge_read,
    make_api_space,
    set_credential,
)
from tests.test_contrats_api import _as
from tests.test_snapshots_api import (  # noqa: F401 (fixture)
    FRAME,
    _volume_read,
    _volume_state,
    anonymous,
)
from tests.test_snapshots_sync_api import _publish, _reasons, _resync, _sync
from tests.test_snapshots_units import png

GENRE = "processus"
KEY = "PRC-TEST"
BPMN = "cartographie/processus/prc-test.bpmn"
POINTERS = "cartographie/processus/prc-test.extend.yaml"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace sans autre contenu que le processus : la publication n'y bloque que sur
    ce que le test fait."""
    made = await make_api_space(client, app, tmp_path)
    forge_edit(made, {"cartographie/format.yaml": "version: 2\n"})
    return made


def _url(space: ApiSpace) -> str:
    return f"{space.base}/cliches"


def _published(space: ApiSpace) -> None:
    forge_edit(space, {BPMN: new_process_xml(KEY, "Processus de test")})


async def _list(client: AsyncClient, space: ApiSpace, key: str = KEY) -> dict[str, Any]:
    answer = await client.get(_url(space), params={"genre": GENRE, "cle": key})
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


async def _take(client: AsyncClient, space: ApiSpace, key: str = KEY) -> Any:
    fingerprint = (await _list(client, space, key))["fingerprint"]
    return await client.post(
        _url(space),
        data={
            "genre": GENRE,
            "cle": key,
            "format": "png",
            "cadre": json.dumps(FRAME),
            "empreinte": fingerprint or "",
        },
        files={"image": ("cliche.png", png(FRAME["width"] * 2, FRAME["height"] * 2), "image/png")},
    )


async def _draft_pointers(app: FastAPI, space: ApiSpace) -> str | None:
    """Le fichier des pointeurs du processus dans le brouillon de l'administrateur."""
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> str | None:
        path = root / POINTERS
        return path.read_text() if path.is_file() else None

    found: str | None = await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )
    return found


async def _save(space: ApiSpace, content: str) -> None:
    saved = await space.client.put(
        f"{space.base}/cartographie/processus/{KEY}", json={"content": content}
    )
    assert saved.status_code == 200, saved.text


async def test_cliche_d_un_processus_et_ses_pointeurs(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    _published(space)
    listed = await _list(space.client, space)
    assert (listed["published"], listed["can_expose"], listed["items"]) == (True, True, [])
    created = await _take(space.client, space, key="prc-test")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["view"] is None
    entry = json.loads(_volume_read(app, f"index/{body['id']}.json"))
    assert (entry["genre"], entry["key"], entry["document"]) == (GENRE, KEY, BPMN)
    shown = await anonymous.get(body["path"])
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/png"
    # Le fichier des pointeurs n'est pas un processus : la liste n'en montre qu'un.
    processes = (await space.client.get(f"{space.base}/cartographie/processus")).json()
    assert [p["key"] for p in processes["processes"]] == [KEY]
    # Un enregistrement de l'éditeur ne touche pas aux pointeurs (fichier à part).
    await _save(space, new_process_xml(KEY, "Processus de test"))
    assert [i["state"] for i in (await _list(space.client, space))["items"]] == ["ok"]


async def test_processus_modifie_demande_le_recalcul(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    await set_credential(app, space)
    _published(space)
    first = (await _take(space.client, space)).json()
    published = await _publish(app, space, space.client, "Expose le processus")
    assert published.status_code == 200, published.text
    assert first["id"] in (forge_read(space, POINTERS) or "")
    old = (await anonymous.get(first["path"])).content

    await _save(space, new_process_xml(KEY, "Processus renommé"))
    sync = await _sync(space.client, space)
    assert [(i["id"], i["state"], i["genre"], i["key"]) for i in sync["items"]] == [
        (first["id"], "stale", GENRE, KEY)
    ]
    assert "snapshots_stale" in await _reasons(app, space, space.client)
    new = png(FRAME["width"] * 2, FRAME["height"] * 2, fill=3)
    assert (await _resync(space.client, space, sync["items"][0], new)).status_code == 200
    assert (await anonymous.get(first["path"])).content == old
    done = await _publish(app, space, space.client, "Renomme le processus")
    assert done.status_code == 200, done.text
    assert (await anonymous.get(first["path"])).content == new


async def test_supprimer_le_cliche_puis_le_processus(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    await set_credential(app, space)
    _published(space)
    first = (await _take(space.client, space)).json()
    second = (await _take(space.client, space)).json()
    deleted = await space.client.delete(
        f"{_url(space)}/{first['id']}", params={"genre": GENRE, "cle": KEY}
    )
    assert deleted.status_code == 200, deleted.text
    assert (await anonymous.get(first["path"])).status_code == 404
    assert [i["id"] for i in (await _list(space.client, space))["items"]] == [second["id"]]
    # Le processus supprimé emporte son dernier lien à la fusion.
    removed = await space.client.delete(f"{space.base}/cartographie/processus/{KEY}")
    assert removed.status_code == 200, removed.text
    sync = await _sync(space.client, space)
    assert [(i["id"], i["state"]) for i in sync["items"]] == [(second["id"], "removed")]
    done = await _publish(app, space, space.client, "Retire le processus")
    assert done.status_code == 200, done.text
    assert (await anonymous.get(second["path"])).status_code == 404


async def test_exposer_un_processus_demande_de_modifier_la_cartographie(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Ticket 61baa446 : les pointeurs d'un processus vont dans `cartographie/processus/`,
    qu'écrit `cartographie:write`. Sans cette capacité, la liste reste lisible mais la
    prise, le recadrage et la suppression sont refusés (403) sans rien écrire ; avec elle,
    comme avant."""
    _published(space)
    taken = (await _take(space.client, space)).json()
    before = _volume_state(app)
    pointers = await _draft_pointers(app, space)
    reader = await _as(
        app, "lecteur@example.org", ["spaces:read", "cartographie:read", "diagrammes:expose"]
    )
    writer = await _as(
        app,
        "cartographe@example.org",
        ["spaces:read", "cartographie:read", "cartographie:write", "diagrammes:expose"],
    )
    try:
        listed = await _list(reader, space)
        assert listed["can_expose"] is False
        assert [i["id"] for i in listed["items"]] == [taken["id"]]
        refused = await _take(reader, space)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"] == "forbidden"
        image = png(FRAME["width"] * 2, FRAME["height"] * 2, fill=5)
        reframed = await reader.put(
            f"{_url(space)}/{taken['id']}",
            data={"cadre": json.dumps(FRAME), "empreinte": listed["fingerprint"]},
            files={"image": ("cliche.png", image, "image/png")},
        )
        assert reframed.status_code == 403, reframed.text
        deleted = await reader.delete(
            f"{_url(space)}/{taken['id']}", params={"genre": GENRE, "cle": KEY}
        )
        assert deleted.status_code == 403, deleted.text
        assert _volume_state(app) == before
        assert await _draft_pointers(app, space) == pointers
        assert (await anonymous.get(taken["path"])).status_code == 200

        mine = await _list(writer, space)
        assert mine["can_expose"] is True
        created = await _take(writer, space)
        assert created.status_code == 201, created.text
    finally:
        await reader.aclose()
        await writer.aclose()
