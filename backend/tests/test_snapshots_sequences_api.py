"""Exposer un diagramme de séquence sur un site tiers, par l'API (ticket f67dbc4b) : le socle
des modèles (cliché, lien, index, resynchronisation, gestion) appliqué aux séquences. Les
pointeurs vont dans l'annexe de la séquence ; l'éditeur ne les écrase jamais."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, set_credential
from tests.test_cartographie_sequences_api import space  # noqa: F401 (fixture)
from tests.test_snapshots_api import (  # noqa: F401 (fixture)
    FRAME,
    _draft_pointers,
    _volume_read,
    anonymous,
)
from tests.test_snapshots_sync_api import _publish, _reasons, _resync, _sync
from tests.test_snapshots_units import png

KEY = "SEQ-TEST"
MMD = "cartographie/sequences/seq-test.mmd"
ANNEX = "cartographie/sequences/seq-test.extend.yaml"
MERMAID = "sequenceDiagram\n  participant C as Client\n  participant A as API\n  C->>A: Créer\n"
ANNEX_TEXT = "version: 1\nnom: Séquence de test\nitems: {}\n"


def _url(space: ApiSpace) -> str:
    return f"{space.base}/cliches"


def _published(space: ApiSpace) -> None:
    forge_edit(space, {MMD: MERMAID, ANNEX: ANNEX_TEXT})


async def _list(client: AsyncClient, space: ApiSpace, key: str = KEY) -> dict[str, Any]:
    answer = await client.get(_url(space), params={"genre": "sequences", "cle": key})
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


async def _take(client: AsyncClient, space: ApiSpace, key: str = KEY, fmt: str = "png") -> Any:
    fingerprint = (await _list(client, space, key))["fingerprint"]
    width, height = FRAME["width"] * 2, FRAME["height"] * 2
    return await client.post(
        _url(space),
        data={
            "genre": "sequences",
            "cle": key,
            "format": fmt,
            "cadre": json.dumps(FRAME),
            "empreinte": fingerprint or "",
        },
        files={"image": (f"cliche.{fmt}", png(width, height), f"image/{fmt}")},
    )


async def _annex(app: FastAPI, space: ApiSpace) -> str:
    """L'annexe de la séquence dans le brouillon de l'administrateur."""
    workdir = await admin_workdir(app, space)
    text: str = await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None,
        lambda root: (root / ANNEX).read_text(),
    )  # fmt: skip
    return text


async def _save(space: ApiSpace, mermaid: str, extend: dict[str, Any]) -> None:
    saved = await space.client.put(
        f"{space.base}/cartographie/sequences/{KEY}", json={"mermaid": mermaid, "extend": extend}
    )
    assert saved.status_code == 200, saved.text


async def test_cliche_d_une_sequence_sous_sa_cle_canonique(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    _published(space)
    listed = await _list(space.client, space)
    assert (listed["published"], listed["can_expose"], listed["items"]) == (True, True, [])
    # L'écran peut nommer la séquence par son fichier (minuscules) : même document.
    created = await _take(space.client, space, key="seq-test")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["view"] is None
    assert [i["id"] for i in (await _list(space.client, space))["items"]] == [body["id"]]
    entry = json.loads(_volume_read(app, f"index/{body['id']}.json"))
    assert (entry["genre"], entry["key"], entry["document"]) == ("sequences", KEY, MMD)
    shown = await anonymous.get(body["path"])
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/png"
    # Le pointeur va dans l'annexe, à côté de ce qu'Ossie y range.
    annex = await _annex(app, space)
    assert "nom: Séquence de test" in annex and f"- {body['id']}" in annex


async def test_le_pointeur_survit_a_l_enregistrement_de_l_editeur(
    app: FastAPI, space: ApiSpace
) -> None:
    _published(space)
    guid = (await _take(space.client, space)).json()["id"]
    # L'éditeur rend l'annexe sans les pointeurs (il ne les connaît pas) : ils restent.
    await _save(space, MERMAID, {"version": 1, "items": {}})
    assert f"- {guid}" in await _annex(app, space)
    # Un appel direct qui les viderait ne les touche pas : seuls les clichés les écrivent.
    await _save(space, MERMAID, {"version": 1, "items": {}, "cliches": []})
    annex = await _annex(app, space)
    assert f"- {guid}" in annex and "nom: Séquence de test" in annex
    assert [i["state"] for i in (await _list(space.client, space))["items"]] == ["ok"]


async def test_sequence_modifiee_demande_le_recalcul(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    await set_credential(app, space)
    _published(space)
    first = (await _take(space.client, space)).json()
    published = await _publish(app, space, space.client, "Expose la séquence")
    assert published.status_code == 200, published.text
    old = (await anonymous.get(first["path"])).content

    # Renommer la séquence ne change pas son dessin : rien à recalculer.
    await _save(space, MERMAID, {"version": 1, "items": {}, "nom": "Autre nom"})
    assert (await _sync(space.client, space))["items"] == []
    # Un message de plus : l'image est à recalculer, la publication attend.
    await _save(space, MERMAID + "  A-->>C: Commande créée\n", {"version": 1, "items": {}})
    sync = await _sync(space.client, space)
    assert [(i["id"], i["state"], i["genre"], i["key"]) for i in sync["items"]] == [
        (first["id"], "stale", "sequences", KEY)
    ]
    assert "snapshots_stale" in await _reasons(app, space, space.client)
    new = png(FRAME["width"] * 2, FRAME["height"] * 2, fill=3)
    assert (await _resync(space.client, space, sync["items"][0], new)).status_code == 200
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    assert (await anonymous.get(first["path"])).content == old
    done = await _publish(app, space, space.client, "Ajoute la réponse")
    assert done.status_code == 200, done.text
    assert (await anonymous.get(first["path"])).content == new


async def test_supprimer_le_cliche_d_une_sequence(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    _published(space)
    body = (await _take(space.client, space)).json()
    deleted = await space.client.delete(
        f"{_url(space)}/{body['id']}", params={"genre": "sequences", "cle": KEY}
    )
    assert deleted.status_code == 200, deleted.text
    assert (await anonymous.get(body["path"])).status_code == 404
    annex = await _annex(app, space)
    assert body["id"] not in annex and "nom: Séquence de test" in annex
    assert await _draft_pointers(app, space) is None  # rien du côté des modèles
