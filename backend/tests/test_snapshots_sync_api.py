"""Resynchroniser les clichés à la publication, par l'API (ticket 417b9411) : un document
modifié bloque la publication tant que ses images exposées ne sont pas recalculées ; l'image
recalculée n'est servie qu'à la fusion, sous le même GUID ; une publication refusée laisse
l'image d'avant ; une correction du relecteur redemande le recalcul ; un document supprimé
emporte ses liens à la fusion."""

# Les fixtures importées d'un autre module sont reprises en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.drafts.workdir import DraftWorkdir
from tests.space_fixture import ApiSpace, forge_read, run_passes, set_credential
from tests.test_cartographie_models import GRAPHIC, space  # noqa: F401 (fixture)
from tests.test_publication_reviews import AUTHOR, Person, _admin_id, _person, _queue
from tests.test_snapshots_api import (  # noqa: F401 (fixture)
    FRAME,
    SLUG,
    _list,
    _take,
    _volume_files,
    anonymous,
)
from tests.test_snapshots_units import png, svg

BASE = "work/principale"
GRAPHIC_PATH = f"cartographie/modeles/{SLUG}.graphique.yaml"
MODEL_PATH = f"cartographie/modeles/{SLUG}.modele.yaml"
MOVED = GRAPHIC.replace("x: 40", "x: 90")
IMAGE = (FRAME["width"] * 2, FRAME["height"] * 2)


@pytest.fixture
async def author(app: FastAPI, space: ApiSpace) -> AsyncIterator[Person]:
    """Une personne qui publie sans droit de fusion : sa publication attend en file."""
    async for person in _person(app, space, AUTHOR, "cartographie:read"):
        yield person


async def _draft_text(
    app: FastAPI, space: ApiSpace, rel: str, text: str | None, user_id: uuid.UUID | None = None
) -> None:
    """Écrit (ou supprime, None) un fichier dans le brouillon d'une personne."""
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        user_id or await _admin_id(app),
        uuid.UUID(space.branch_id),
    )

    def write(root: Path) -> None:
        target = root / rel
        if text is None:
            target.unlink()
        else:
            target.write_text(text)

    await workdir.commit_to_branch(
        uuid.UUID(space.space_id), BASE, space.url, "x", None, "a", "a", "écrit", write
    )


async def _reasons(app: FastAPI, space: ApiSpace, client: AsyncClient) -> list[str]:
    await client.post(f"{space.base}/draft/validation/passes")
    await run_passes(app)
    answer = await client.get(f"{space.base}/draft/readiness")
    assert answer.status_code == 200, answer.text
    reasons: list[str] = answer.json()["reasons"]
    return reasons


async def _publish(app: FastAPI, space: ApiSpace, client: AsyncClient, comment: str) -> Any:
    await client.post(f"{space.base}/draft/validation/passes")
    await run_passes(app)
    return await client.post(f"{space.base}/draft/publish", json={"comment": comment})


async def _sync(client: AsyncClient, space: ApiSpace) -> dict[str, Any]:
    answer = await client.get(f"{space.base}/draft/cliches")
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


async def _resync(
    client: AsyncClient, space: ApiSpace, item: dict[str, Any], image: bytes | None = None
) -> Any:
    fmt = item["format"]
    if image is None:
        image = png(*IMAGE, fill=7) if fmt == "png" else svg("<rect/>", *IMAGE)
    return await client.post(
        f"{space.base}/draft/cliches/{item['id']}/resync",
        data={"empreinte": item["fingerprint"] or ""},
        files={"image": (f"cliche.{fmt}", image, f"image/{fmt}")},
    )


async def _exposed(app: FastAPI, space: ApiSpace) -> list[dict[str, Any]]:
    """Deux clichés (PNG et SVG) pris par l'administrateur, publiés sur la base."""
    await set_credential(app, space)
    taken = [
        (await _take(space.client, space)).json(),
        (await _take(space.client, space, fmt="svg")).json(),
    ]
    published = await _publish(app, space, space.client, "Expose le modèle")
    assert published.status_code == 200, published.text
    assert published.json()["outcome"] == "merged"
    return taken


async def _served(anonymous: AsyncClient, item: dict[str, Any]) -> bytes:
    answer = await anonymous.get(item["path"])
    assert answer.status_code == 200, answer.text
    return answer.content


# --- Critères d'acceptation --------------------------------------------------------------


async def test_contenu_inchange_ne_bloque_pas(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critères 1 et 5 : seuls les pointeurs changent (fichier d'extension) ; la publication
    n'est pas bloquée et les images ne bougent pas."""
    await set_credential(app, space)
    first = (await _take(space.client, space)).json()
    second = (await _take(space.client, space, fmt="svg")).json()
    before = [await _served(anonymous, first), await _served(anonymous, second)]
    assert (await _sync(space.client, space))["items"] == []
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    published = await _publish(app, space, space.client, "Expose le modèle")
    assert published.status_code == 200, published.text
    assert [await _served(anonymous, first), await _served(anonymous, second)] == before
    assert forge_read(space, f"cartographie/modeles/{SLUG}.extend.yaml") is not None


async def test_document_modifie_bloque_puis_l_image_suit_a_la_fusion(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critères 2 et 3 : deux clichés signalés, la publication bloquée ; recalculés, elle
    reprend ; après la fusion, le même lien sert la nouvelle image, même cadrage."""
    first, second = await _exposed(app, space)
    old = [await _served(anonymous, first), await _served(anonymous, second)]
    await _draft_text(app, space, GRAPHIC_PATH, MOVED)

    sync = await _sync(space.client, space)
    assert [(i["id"], i["state"]) for i in sync["items"]] == [
        (first["id"], "stale"),
        (second["id"], "stale"),
    ]
    assert sync["stale"] == 2
    item = sync["items"][0]
    assert (item["document"], item["view"], item["format"], item["frame"]) == (
        MODEL_PATH,
        "VUE-COOPERATION",
        "png",
        first["frame"],
    )
    assert item["path"] == first["path"]
    assert "snapshots_stale" in await _reasons(app, space, space.client)
    refused = await _publish(app, space, space.client, "Déplace un nœud")
    assert refused.status_code == 409
    assert "snapshots_stale" in refused.json()["error_args"]["reasons"]

    new_png, new_svg = png(*IMAGE, fill=7), svg("<rect/>", *IMAGE)
    for entry, image in zip(sync["items"], (new_png, new_svg), strict=True):
        done = await _resync(space.client, space, entry, image)
        assert done.status_code == 200, done.text
        assert done.json() == {
            "id": entry["id"],
            "state": "synced",
            "fingerprint": item["fingerprint"],
        }
    assert [i["state"] for i in (await _sync(space.client, space))["items"]] == ["synced"] * 2
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    # Avant la fusion : le site tiers voit toujours l'ancienne image ; l'aperçu, la nouvelle.
    assert [await _served(anonymous, first), await _served(anonymous, second)] == old
    preview = await space.client.get(
        f"{space.base}/cliches/{first['id']}/image", params={"empreinte": item["fingerprint"]}
    )
    assert preview.status_code == 200 and preview.content == new_png
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert (await anonymous.get(f"{space.base}/cliches/{first['id']}/image")).status_code == 401

    published = await _publish(app, space, space.client, "Déplace un nœud")
    assert published.status_code == 200, published.text
    assert [await _served(anonymous, first), await _served(anonymous, second)] == [
        new_png,
        new_svg,
    ]
    listed = {i["id"]: i for i in (await _list(space.client, space))["items"]}
    assert set(listed) == {first["id"], second["id"]}
    assert listed[first["id"]]["frame"] == first["frame"]
    assert listed[first["id"]]["computed_at"] > first["computed_at"]
    assert (await _list(space.client, space))["fingerprint"] == item["fingerprint"]
    assert not [f for f in _volume_files(app) if f.startswith("pending/")]
    assert (await _sync(space.client, space))["items"] == []


async def test_recalcul_refuse(app: FastAPI, space: ApiSpace) -> None:
    first, _second = await _exposed(app, space)
    await _draft_text(app, space, GRAPHIC_PATH, MOVED)
    item = (await _sync(space.client, space))["items"][0]
    # Le brouillon a changé depuis la lecture : l'image ne correspond plus au contenu.
    stale = await _resync(space.client, space, {**item, "fingerprint": "a" * 64})
    assert stale.status_code == 409 and stale.json()["error"] == "snapshot_document_changed"
    bad = await _resync(space.client, space, {**item, "fingerprint": "../x"})
    assert bad.status_code == 422
    wrong_size = await _resync(space.client, space, item, png(10, 10))
    assert wrong_size.status_code == 422 and wrong_size.json()["error"] == "snapshot_image_invalid"
    unknown = await _resync(space.client, space, {**item, "id": str(uuid.uuid4())})
    assert unknown.status_code == 404
    assert (await _sync(space.client, space))["items"][0]["state"] == "stale"
    assert first["id"] == item["id"]


async def test_publication_refusee_l_image_reste(
    app: FastAPI, space: ApiSpace, client: AsyncClient, author: Person, anonymous: AsyncClient
) -> None:
    """Critère 4 : recalculée par l'auteur, refusée par le relecteur : le lien sert toujours
    l'image d'avant."""
    first, _second = await _exposed(app, space)
    old = await _served(anonymous, first)
    await _draft_text(app, space, GRAPHIC_PATH, MOVED, author.user_id)
    for entry in (await _sync(author.client, space))["items"]:
        assert (await _resync(author.client, space, entry)).status_code == 200
    published = await _publish(app, space, author.client, "Déplace un nœud")
    assert published.status_code == 200, published.text
    assert published.json()["outcome"] == "ready"
    assert await _served(anonymous, first) == old

    pub_id = published.json()["publication"]["id"]
    assert (
        await client.post(f"{space.base}/draft/publications/{pub_id}/review")
    ).status_code == 200
    refused = await client.post(
        f"{space.base}/draft/publications/review/refuse", json={"comment": ""}
    )
    assert refused.status_code == 200, refused.text
    assert await _served(anonymous, first) == old
    # Ticket b4fdd01b (Gael, 10 décembre : « une PR abandonnée supprime les images au moment
    # où on abandonne ») : revenu au brouillon de l'auteur, le contenu est à recalculer.
    assert [i["state"] for i in (await _sync(author.client, space))["items"]] == ["stale"] * 2


async def test_correction_du_relecteur_redemande_le_recalcul(
    app: FastAPI, space: ApiSpace, client: AsyncClient, author: Person, anonymous: AsyncClient
) -> None:
    first, second = await _exposed(app, space)
    await _draft_text(app, space, GRAPHIC_PATH, MOVED, author.user_id)
    for entry in (await _sync(author.client, space))["items"]:
        assert (await _resync(author.client, space, entry)).status_code == 200
    published = await _publish(app, space, author.client, "Déplace un nœud")
    pub_id = published.json()["publication"]["id"]
    assert (
        await client.post(f"{space.base}/draft/publications/{pub_id}/review")
    ).status_code == 200
    assert (await _queue(app, space, client))["review"]["golden"]["ok"] is True

    # Le relecteur déplace encore le nœud dans sa vue (base + branche).
    await _draft_text(app, space, GRAPHIC_PATH, GRAPHIC.replace("x: 40", "x: 140"))
    golden = (await _queue(app, space, client))["review"]["golden"]
    assert "snapshots_stale" in golden["reasons"]
    refused = await client.post(f"{space.base}/draft/publications/review/accept")
    assert refused.status_code == 409
    assert "snapshots_stale" in refused.json()["error_args"]["reasons"]

    reviewed = [png(*IMAGE, fill=9), svg('<rect width="3"/>', *IMAGE)]
    for entry, image in zip((await _sync(client, space))["items"], reviewed, strict=True):
        assert (await _resync(client, space, entry, image)).status_code == 200
    assert (await _queue(app, space, client))["review"]["golden"]["ok"] is True
    accepted = await client.post(f"{space.base}/draft/publications/review/accept")
    assert accepted.status_code == 200, accepted.text
    assert [await _served(anonymous, first), await _served(anonymous, second)] == reviewed


async def test_document_supprime_ses_liens_disparaissent_a_la_fusion(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Critère 6 : la publication liste les deux liens ; après la fusion, 404 et plus rien
    sur le volume."""
    first, second = await _exposed(app, space)
    deleted = await space.client.delete(f"{space.base}/cartographie/modeles/{SLUG}")
    assert deleted.status_code == 200, deleted.text
    sync = await _sync(space.client, space)
    assert [(i["id"], i["state"], i["path"]) for i in sync["items"]] == [
        (first["id"], "removed", first["path"]),
        (second["id"], "removed", second["path"]),
    ]
    assert sync["stale"] == 0
    assert "snapshots_stale" not in await _reasons(app, space, space.client)
    # Avant la fusion, les liens marchent encore.
    await _served(anonymous, first)
    published = await _publish(app, space, space.client, "Retire le modèle")
    assert published.status_code == 200, published.text
    for item in (first, second):
        assert (await anonymous.get(item["path"])).status_code == 404
    assert not [f for f in _volume_files(app) if first["id"] in f or second["id"] in f]


async def test_sans_droit_de_publier_pas_de_recalcul(
    app: FastAPI, space: ApiSpace, client: AsyncClient
) -> None:
    await _exposed(app, space)
    await _draft_text(app, space, GRAPHIC_PATH, MOVED)
    item = (await _sync(client, space))["items"][0]
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('lecture', $1) RETURNING id",
            ["spaces:read", "cartographie:read"],
        )
        await conn.execute("UPDATE users SET profile_id = $1 WHERE is_bootstrap", profile)
    refused = await _resync(client, space, item)
    assert refused.status_code == 403
    assert json.loads(refused.text)["error"] == "forbidden"
