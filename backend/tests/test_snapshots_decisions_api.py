"""Exposer une décision DMN sur un site tiers, par l'API (ticket acbc47fe) : le socle des
modèles appliqué au graphe des décisions (DRD). Les pointeurs vont dans `<clé>.extend.yaml`,
à côté du DMN : la liste des décisions et la publication les ignorent. Les tables de décision
attendent un export d'image de urban-dmn (ticket 884646c9 de son backlog)."""

# La fixture importée d'un autre module est reprise en paramètre de chaque test.
# ruff: noqa: F811

from __future__ import annotations

import json
import re
from pathlib import Path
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


async def _take(
    client: AsyncClient,
    space: ApiSpace,
    key: str = KEY,
    *,
    fmt: str = "png",
    image: bytes | None = None,
) -> Any:
    fingerprint = (await _list(client, space, key))["fingerprint"]
    if image is None:
        image = png(FRAME["width"] * 2, FRAME["height"] * 2)
    media = "image/svg+xml" if fmt == "svg" else "image/png"
    return await client.post(
        _url(space),
        data={
            "genre": GENRE,
            "cle": key,
            "format": fmt,
            "cadre": json.dumps(FRAME),
            "empreinte": fingerprint or "",
        },
        files={"image": (f"cliche.{fmt}", image, media)},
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


# L'export du graphe par le vrai urban-dmn 3.0.1 (Chromium, thème clair et sombre : même
# résultat), après la reprise des styles de l'écran : un nœud posé avec la couleur de son type
# (fond, trait, police dans le DMNDI) et son motif à tirets, deux sources d'autorité d'un type
# au motif pointillé, un nœud d'un type sans style (couleurs par défaut de l'export).
STYLED = Path(__file__).parent / "fixtures" / "dmn" / "urban-dmn-graphe-styles.svg"


def _framed(drawing: str) -> bytes:
    """Le dessin réduit au cadre comme le fait l'écran (`cropSvg`) : taille annoncée au double
    du cadre, zone du cadre en `viewBox`, fond uni en premier."""
    width, height = FRAME["width"] * 2, FRAME["height"] * 2
    left, top = FRAME["cx"] - FRAME["width"] / 2, FRAME["cy"] - FRAME["height"] / 2
    region = f"{left} {top} {FRAME['width']} {FRAME['height']}"
    root = re.search(r"<svg[^>]*>", drawing)
    assert root is not None
    head = re.sub(r'\swidth="[^"]*"', f' width="{width}"', root.group(0), count=1)
    head = re.sub(r'\sheight="[^"]*"', f' height="{height}"', head, count=1)
    head = re.sub(r'\sviewBox="[^"]*"', f' viewBox="{region}"', head, count=1)
    fill = f'<rect x="{left}" y="{top}" width="{FRAME["width"]}" height="{FRAME["height"]}"'
    fill += ' fill="#ffffff"/>'
    return (drawing[: root.start()] + head + fill + drawing[root.end() :]).encode()


async def test_svg_du_graphe_garde_les_styles_par_type(
    app: FastAPI, space: ApiSpace, anonymous: AsyncClient
) -> None:
    """Ticket a4e837bb : le SVG du graphe passe le contrôle du serveur et il est servi tel
    quel, couleurs par type et motifs de trait compris (attributs, pas de feuille extérieure)."""
    await set_credential(app, space)
    forge_edit(space, {DMN: new_decision_xml(KEY, "Décision de test")})
    image = _framed(STYLED.read_text(encoding="utf-8"))
    created = await _take(space.client, space, key="dmn-test", fmt="svg", image=image)
    assert created.status_code == 201, created.text
    shown = await anonymous.get(created.json()["path"])
    assert shown.status_code == 200
    assert shown.headers["content-type"].startswith("image/svg+xml")
    assert shown.content == image
    served = shown.text
    # Le type « rôle » : fond, trait et police réglés, tirets ; le type « principe » : pointillés.
    for painted in (
        'fill="#ffeecc"',
        'stroke="#aa5500"',
        'fill="#552200"',
        'stroke-dasharray="8 4"',
        'stroke-dasharray="2 3"',
    ):
        assert painted in served, painted
    # Le type sans style garde les couleurs par défaut de l'export.
    assert re.search(r'<rect [^>]*fill="#ffffff" fill-opacity="0.9" stroke="#000000"', served)
