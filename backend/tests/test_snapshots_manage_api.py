"""Gestion des clichés d'un document, par l'API (ticket 9ad67d49) : la liste (aperçu, dates,
« jamais »), recadrer sous le même GUID, supprimer (le lien rend 404, le pointeur part par le
brouillon), lecture seule sans le droit d'exposer, pointeur sans entrée d'index."""

# Les fixtures importées d'un autre module sont reprises en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_read
from tests.test_cartographie_models import space  # noqa: F401 (fixture)
from tests.test_contrats_api import _as
from tests.test_snapshots_api import (  # noqa: F401 (fixture)
    FRAME,
    POINTERS,
    SLUG,
    _draft_pointers,
    _list,
    _take,
    _url,
    _volume_files,
    _volume_read,
    _volume_remove,
    anonymous,
)
from tests.test_snapshots_sync_api import (
    GRAPHIC_PATH,
    MOVED,
    _draft_text,
    _exposed,
    _publish,
    _reasons,
    _resync,
    _sync,
)
from tests.test_snapshots_units import png, svg

WIDER = {"cx": 180.0, "cy": 90.0, "zoom": 1.0, "width": 300, "height": 150}


async def _reframe(
    client: AsyncClient,
    space: ApiSpace,
    snapshot_id: str,
    *,
    frame: dict[str, Any] | None = None,
    image: bytes | None = None,
    fingerprint: str | None = None,
    view: str = "VUE-COOPERATION",
    fmt: str = "png",
) -> Any:
    size = frame or WIDER
    if fingerprint is None:
        fingerprint = (await _list(client, space))["fingerprint"]
    if image is None:
        width, height = size["width"] * 2, size["height"] * 2
        image = png(width, height, fill=5) if fmt == "png" else svg("<circle/>", width, height)
    return await client.put(
        f"{_url(space)}/{snapshot_id}",
        data={"cadre": json.dumps(size), "empreinte": fingerprint or "", "vue": view},
        files={"image": (f"cliche.{fmt}", image, f"image/{fmt}")},
    )


async def _delete(client: AsyncClient, space: ApiSpace, snapshot_id: str) -> Any:
    return await client.delete(
        f"{_url(space)}/{snapshot_id}", params={"genre": "modeles", "cle": SLUG}
    )


async def _audit(app: FastAPI) -> list[tuple[str, str]]:
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT action, object_id::text AS id, detail::text AS detail FROM audit_log"
            " WHERE object_type = 'diagram_snapshot' ORDER BY at, id"
        )
    return [(r["action"], r["id"] + r["detail"]) for r in rows]


# --- Liste ---------------------------------------------------------------------------------


async def test_liste_jamais_charge_puis_dernier_chargement(
    space: ApiSpace, anonymous: AsyncClient
) -> None:
    created = (await _take(space.client, space)).json()
    item = (await _list(space.client, space))["items"][0]
    assert (item["id"], item["format"], item["last_loaded_at"]) == (created["id"], "png", None)
    assert item["created_at"] == created["created_at"]
    # L'aperçu de la liste, avec un compte, ne compte pas comme un chargement du site tiers.
    preview = await space.client.get(f"{_url(space)}/{created['id']}/image")
    assert preview.status_code == 200 and preview.content[:4] == b"\x89PNG"
    assert (await _list(space.client, space))["items"][0]["last_loaded_at"] is None
    await anonymous.get(created["path"])
    assert (await _list(space.client, space))["items"][0]["last_loaded_at"] is not None


# --- Recadrer ------------------------------------------------------------------------------


async def test_recadrer_garde_le_guid_et_le_lien(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    created = (await _take(space.client, space)).json()
    other = (await _take(space.client, space, fmt="svg")).json()
    old = await anonymous.get(created["path"])
    new_image = png(WIDER["width"] * 2, WIDER["height"] * 2, fill=5)

    done = await _reframe(space.client, space, created["id"], image=new_image)
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["id"], body["path"], body["format"]) == (created["id"], created["path"], "png")
    assert body["frame"] == WIDER
    assert body["computed_at"] > created["computed_at"]
    assert body["created_at"] == created["created_at"]
    # Le lien existant montre la nouvelle image ; l'autre cliché ne bouge pas.
    shown = await anonymous.get(created["path"])
    assert shown.status_code == 200 and shown.content == new_image
    assert shown.headers["etag"] != old.headers["etag"]
    assert (await anonymous.get(other["path"])).status_code == 200
    entry = json.loads(_volume_read(app, f"index/{created['id']}.json"))
    assert entry["frame"] == WIDER
    assert [f for f in _volume_files(app) if f.startswith(created["id"])] == [
        f"{created['id']}.png"
    ]
    # Le dernier chargement est gardé : c'est le même lien.
    listed = {i["id"]: i for i in (await _list(space.client, space))["items"]}
    assert listed[created["id"]]["last_loaded_at"] is not None
    assert listed[created["id"]]["frame"] == WIDER
    # Le pointeur ne change pas ; au journal, la modification, jamais le GUID.
    assert await _draft_pointers(app, space) == f"cliches:\n- {created['id']}\n- {other['id']}\n"
    audit = await _audit(app)
    assert [a for a, _ in audit] == ["created", "created", "updated"]
    assert all(created["id"] not in text for _, text in audit)


async def test_recadrer_refus(app: FastAPI, space: ApiSpace) -> None:
    created = (await _take(space.client, space)).json()
    before = _volume_read(app, f"index/{created['id']}.json")
    # Le document publié a changé depuis la lecture de l'écran.
    stale = await _reframe(space.client, space, created["id"], fingerprint="a" * 64)
    assert stale.status_code == 409 and stale.json()["error"] == "snapshot_document_changed"
    # L'image n'est pas au double du nouveau cadre, ou pas au format du lien.
    wrong = await _reframe(space.client, space, created["id"], image=png(10, 10))
    assert wrong.status_code == 422 and wrong.json()["error"] == "snapshot_image_invalid"
    other_format = await _reframe(space.client, space, created["id"], fmt="svg")
    assert other_format.status_code == 422
    trapped = await _reframe(
        space.client, space, created["id"], frame=FRAME, image=b"<svg onload='x'/>"
    )
    assert trapped.status_code == 422
    bad_frame = await _reframe(space.client, space, created["id"], frame={**WIDER, "width": 5})
    assert bad_frame.status_code == 422
    unknown = await _reframe(space.client, space, "3f6d2a1e-7b4c-4e8a-9d21-5c0b8e7a6f13")
    assert unknown.status_code == 404
    assert _volume_read(app, f"index/{created['id']}.json") == before


async def test_recadrer_redemande_la_resynchronisation(app: FastAPI, space: ApiSpace) -> None:
    """Une image recalculée pour la publication l'a été avec l'ancien cadre : recadrer la
    retire, la publication redemande le recalcul avec le nouveau (ticket 417b9411)."""
    first, _second = await _exposed(app, space)
    await _draft_text(app, space, GRAPHIC_PATH, MOVED)
    for entry in (await _sync(space.client, space))["items"]:
        assert (await _resync(space.client, space, entry)).status_code == 200
    assert "snapshots_stale" not in await _reasons(app, space, space.client)

    assert (await _reframe(space.client, space, first["id"])).status_code == 200
    states = {i["id"]: i["state"] for i in (await _sync(space.client, space))["items"]}
    assert states[first["id"]] == "stale"
    assert not [f for f in _volume_files(app) if f.startswith(f"pending/{first['id']}")]
    item = next(i for i in (await _sync(space.client, space))["items"] if i["id"] == first["id"])
    assert item["frame"] == WIDER
    assert "snapshots_stale" in await _reasons(app, space, space.client)


# --- Supprimer -----------------------------------------------------------------------------


async def test_supprimer_le_lien_rend_404(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    created = (await _take(space.client, space)).json()
    kept = (await _take(space.client, space, fmt="svg")).json()
    await anonymous.get(created["path"])

    deleted = await _delete(space.client, space, created["id"])
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["id"] == created["id"]
    assert (await anonymous.get(created["path"])).status_code == 404
    assert [i["id"] for i in (await _list(space.client, space))["items"]] == [kept["id"]]
    assert not [f for f in _volume_files(app) if created["id"] in f]
    assert await _draft_pointers(app, space) == f"cliches:\n- {kept['id']}\n"
    assert (await anonymous.get(kept["path"])).status_code == 200
    # Une seconde fois : il n'existe plus.
    assert (await _delete(space.client, space, created["id"])).status_code == 404
    audit = await _audit(app)
    assert [a for a, _ in audit] == ["created", "created", "deleted"]
    assert all(created["id"] not in text for _, text in audit)


async def test_supprimer_un_cliche_publie_passe_par_le_brouillon(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    first, second = await _exposed(app, space)
    assert (await _delete(space.client, space, first["id"])).status_code == 200
    assert (await anonymous.get(first["path"])).status_code == 404
    # Le pointeur part dans le brouillon ; la base le garde jusqu'à la publication, qui ne
    # demande aucun recalcul (seul le fichier d'extension change).
    assert first["id"] in (forge_read(space, POINTERS) or "")
    assert await _draft_pointers(app, space) == f"cliches:\n- {second['id']}\n"
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    published = await _publish(app, space, space.client, "Retire un cliché")
    assert published.status_code == 200, published.text
    assert first["id"] not in (forge_read(space, POINTERS) or "")
    assert [i["id"] for i in (await _list(space.client, space))["items"]] == [second["id"]]


async def test_sans_le_droit_d_exposer_lecture_seule(app: FastAPI, space: ApiSpace) -> None:
    created = (await _take(space.client, space)).json()
    reader = await _as(app, "lecteur@example.org", ["spaces:read", "cartographie:read"])
    try:
        data = await _list(reader, space)
        assert data["can_expose"] is False
        assert [(i["id"], i["path"]) for i in data["items"]] == [(created["id"], created["path"])]
        preview = await reader.get(f"{_url(space)}/{created['id']}/image")
        assert preview.status_code == 200
        assert (await _reframe(reader, space, created["id"])).status_code == 403
        assert (await _delete(reader, space, created["id"])).status_code == 403
    finally:
        await reader.aclose()
    assert f"index/{created['id']}.json" in _volume_files(app)


async def test_supprimer_sans_lire_refuse(app: FastAPI, space: ApiSpace) -> None:
    created = (await _take(space.client, space)).json()
    other = await _as(app, "autre@example.org", ["spaces:read", "diagrammes:expose"])
    try:
        assert (await _delete(other, space, created["id"])).status_code == 403
        refused = await _reframe(other, space, created["id"], fingerprint="a" * 64)
        assert refused.status_code == 403
    finally:
        await other.aclose()


async def test_anonyme_ni_recadrage_ni_suppression(space: ApiSpace, anonymous: AsyncClient) -> None:
    created = (await _take(space.client, space)).json()
    assert (await _delete(anonymous, space, created["id"])).status_code == 401
    refused = await _reframe(anonymous, space, created["id"], fingerprint="a" * 64)
    assert refused.status_code == 401


# --- Pointeur sans entrée d'index ----------------------------------------------------------


async def test_pointeur_sans_entree_a_recalculer(app: FastAPI, space: ApiSpace) -> None:
    created = (await _take(space.client, space)).json()
    _volume_remove(app, f"index/{created['id']}.json")
    items = (await _list(space.client, space))["items"]
    assert items == [{"id": created["id"], "state": "lost", "pointed": True}]
    # Rien à recadrer : les paramètres sont perdus.
    assert (await _reframe(space.client, space, created["id"])).status_code == 404
    # La suppression retire le pointeur (et l'image restée sur le volume).
    deleted = await _delete(space.client, space, created["id"])
    assert deleted.status_code == 200, deleted.text
    assert (await _list(space.client, space))["items"] == []
    assert await _draft_pointers(app, space) is None
    assert not [f for f in _volume_files(app) if created["id"] in f]
    # Un GUID ni indexé ni pointé : rien à supprimer.
    missing = await _delete(space.client, space, "3f6d2a1e-7b4c-4e8a-9d21-5c0b8e7a6f13")
    assert missing.status_code == 404
