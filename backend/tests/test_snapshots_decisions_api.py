"""Exposer une décision DMN sur un site tiers, par l'API (ticket acbc47fe) : le socle des
modèles appliqué au graphe des décisions (DRD). Les pointeurs vont dans `<clé>.extend.yaml`,
à côté du DMN : la liste des décisions et la publication les ignorent. Les tables de décision
attendent un export d'image de urban-dmn (ticket 884646c9 de son backlog)."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.decision import new_decision_xml
from tests.space_fixture import ApiSpace, forge_edit, forge_read, set_credential
from tests.test_cartographie_decisions_api import space  # noqa: F401 (fixture)
from tests.test_snapshots_api import FRAME, _volume_read, anonymous  # noqa: F401 (fixture)
from tests.test_snapshots_sync_api import _publish, _reasons, _resync, _sync
from tests.test_snapshots_units import png

GENRE = "decisions"
KEY = "DMN-TEST"
DMN = "cartographie/decisions/dmn-test.dmn"
POINTERS = "cartographie/decisions/dmn-test.extend.yaml"


def _url(space: ApiSpace) -> str:
    return f"{space.base}/cliches"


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


async def test_cliche_du_graphe_puis_recalcul_a_la_publication(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    await set_credential(app, space)
    forge_edit(space, {DMN: new_decision_xml(KEY, "Décision de test")})
    created = await _take(space.client, space, key="dmn-test")
    assert created.status_code == 201, created.text
    first = created.json()
    assert first["view"] is None
    entry = json.loads(_volume_read(app, f"index/{first['id']}.json"))
    assert (entry["genre"], entry["key"], entry["document"]) == (GENRE, KEY, DMN)
    # Le fichier des pointeurs n'est pas une décision : la liste n'en montre qu'une.
    listed = (await space.client.get(f"{space.base}/cartographie/decisions")).json()
    assert [d["key"] for d in listed["decisions"]] == [KEY]
    published = await _publish(app, space, space.client, "Expose la décision")
    assert published.status_code == 200, published.text
    assert first["id"] in (forge_read(space, POINTERS) or "")
    old = (await anonymous.get(first["path"])).content

    saved = await space.client.put(
        f"{space.base}/cartographie/decisions/{KEY}",
        json={"content": new_decision_xml(KEY, "Décision renommée")},
    )
    assert saved.status_code == 200, saved.text
    sync = await _sync(space.client, space)
    assert [(i["id"], i["state"], i["genre"]) for i in sync["items"]] == [
        (first["id"], "stale", GENRE)
    ]
    assert "snapshots_stale" in await _reasons(app, space, space.client)
    new = png(FRAME["width"] * 2, FRAME["height"] * 2, fill=5)
    assert (await _resync(space.client, space, sync["items"][0], new)).status_code == 200
    assert (await anonymous.get(first["path"])).content == old
    done = await _publish(app, space, space.client, "Renomme la décision")
    assert done.status_code == 200, done.text
    assert (await anonymous.get(first["path"])).content == new

    deleted = await space.client.delete(
        f"{_url(space)}/{first['id']}", params={"genre": GENRE, "cle": KEY}
    )
    assert deleted.status_code == 200, deleted.text
    assert (await anonymous.get(first["path"])).status_code == 404
