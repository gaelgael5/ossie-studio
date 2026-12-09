"""Vue « Modifications » (ticket docflow aad1d3c6) : mon brouillon rangé par
source et par nature, avec les assets orphelins de ma vue. Badges « nouveau » /
« modifié » : par rapport à la collecte précédente, raw en base (ticket e9016242),
plus par rapport à la branche publiée."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import load_schema
from ossie_studio.sources.draft_changes import asset_names
from tests.linked_assets import (
    LEAK_SOURCE,
    LINK_FORMS,
    PLAIN_NAME,
    PLAIN_SOURCE,
    has_plain,
    leak_source_dir,
    linked_assets,
)
from tests.raw_helpers import forge_collect, is_raw, recollect, store_raw
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space
from tests.test_raw_explorer import _manifest, _schema


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files = {
        "sources/app/manifest.yaml": _manifest("app"),
        "sources/app/raw/order.schema.yaml": _schema("Order"),
        "sources/app/raw/customer.schema.yaml": _schema("Customer"),
        "sources/app/assets/order.schema.yaml": _schema("Order"),
        # Asset publié dont l'objet raw n'existe plus : orphelin.
        "sources/app/assets/ghost.schema.yaml": _schema("Ghost"),
    }
    await forge_collect(app, space, files)
    # Raw resté dans le dépôt d'avant la bascule (ticket 1e5b3664) : la collecte n'y
    # écrit plus, mais le brouillon peut encore en porter des modifications.
    forge_edit(space, {path: text for path, text in files.items() if is_raw(path)})
    return space


def _by_file(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {i["file"]: i for i in items}


async def _badges(sp: ApiSpace) -> dict[str, list[str]]:
    r = await sp.client.get(f"{sp.base}/raw-explorer/app/folder", params={"path": ""})
    assert r.status_code == 200, r.text
    return {o["file"]: o["badges"] for o in r.json()["objects"]}


async def test_badges_par_rapport_a_la_collecte_precedente(app: FastAPI, sp: ApiSpace) -> None:
    # Première collecte : tout est nouveau ; une seconde sans changement : plus rien.
    badges = await _badges(sp)
    assert "new" in badges["customer.schema.yaml"] and "new" in badges["order.schema.yaml"]
    await recollect(app, sp.space_id, "app")
    badges = await _badges(sp)
    assert not {"new", "modified"} & {*badges["customer.schema.yaml"], *badges["order.schema.yaml"]}
    # Le brouillon n'y change rien : raw ne se lit plus dans le dépôt.
    await draft_write(
        app, sp, "sources/app/raw/order.schema.yaml", load_schema(_schema("Order", fields=3))
    )
    assert not {"new", "modified"} & set((await _badges(sp))["order.schema.yaml"])
    # Une recollecte qui change Order et apporte Invoice.
    await store_raw(
        app,
        sp.space_id,
        {
            "sources/app/raw/order.schema.yaml": _schema("Order", fields=3),
            "sources/app/raw/invoice.schema.yaml": _schema("Invoice"),
        },
    )
    badges = await _badges(sp)
    assert "modified" in badges["order.schema.yaml"]
    assert "new" in badges["invoice.schema.yaml"]
    assert not {"new", "modified"} & set(badges["customer.schema.yaml"])


async def test_vue_modifications_par_source_et_nature(app: FastAPI, sp: ApiSpace) -> None:
    """Ticket 1e5b3664 : le bloc Sources ne montre plus d'objets raw (manifestes, assets
    et autres fichiers) ; une collecte ne touche pas le brouillon ; le retrait d'un raw
    resté dans un dépôt d'avant l'epic se résume en un nombre de fichiers par source."""
    # Une collecte : le raw change en base, le brouillon n'en porte rien.
    await store_raw(
        app,
        sp.space_id,
        {
            "sources/app/raw/order.schema.yaml": _schema("Order", fields=3),
            "sources/app/raw/invoice.schema.yaml": _schema("Invoice"),
            "sources/app/raw/customer.schema.yaml": None,
        },
    )
    # Un dépôt d'avant l'epic garde raw ; sa suppression est écrite au brouillon.
    forge_edit(
        sp,
        {
            "sources/app/raw/order.schema.yaml": _schema("Order"),
            "sources/app/raw/docs/index.yaml": "documents: []\n",
        },
    )
    await draft_write(app, sp, "sources/app/raw/order.schema.yaml", None)
    await draft_write(app, sp, "sources/app/raw/docs/index.yaml", None)
    await draft_write(
        app, sp, "sources/app/assets/invoice.schema.yaml", load_schema(_schema("Invoice"))
    )
    await draft_write(app, sp, "notes/lisez-moi.schema.yaml", {"a": 1})

    r = await sp.client.get(f"{sp.base}/raw-explorer/changes")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 4
    (source,) = body["sources"]
    assert source["slug"] == "app" and source["label"] == "APP"
    assert "raw" not in source and source["raw_removed"] == 2
    assert source["other"] == []
    assert [(a["file"], a["state"]) for a in source["assets"]] == [
        ("invoice.schema.yaml", "created")
    ]
    assert source["assets"][0]["title"] == "Invoice"  # titre lu dans raw en base
    # ghost.schema.yaml : publié, objet absent ; aucune entrée du brouillon nécessaire.
    assert [o["file"] for o in source["orphans"]] == ["ghost.schema.yaml"]
    assert source["assets"][0]["path"] == "sources/app/assets/invoice.schema.yaml"
    assert source["orphans"][0]["path"] is None  # hors du brouillon : pas de fusion
    assert body["other"] == [{"path": "notes/lisez-moi.schema.yaml", "state": "created"}]


async def test_vue_modifications_sans_brouillon(sp: ApiSpace) -> None:
    r = await sp.client.get(f"{sp.base}/raw-explorer/changes")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 0 and body["other"] == []
    (source,) = body["sources"]  # l'orphelin publié reste signalé
    assert source["raw_removed"] == 0 and [o["file"] for o in source["orphans"]] == [
        "ghost.schema.yaml"
    ]


@pytest.mark.parametrize("form", LINK_FORMS)
def test_noms_d_assets_en_lien_symbolique_absents(tmp_path: Path, form: str) -> None:
    # Ticket aa40657e : `asset_names` listait les fichiers d'un `assets/` atteint à travers
    # un lien du dépôt (et un fichier lié), qui devenaient des assets « orphelins ».
    tree = linked_assets(tmp_path, form)
    (leak_source_dir(tree, form) / "manifest.yaml").write_text(
        _manifest(LEAK_SOURCE), encoding="utf-8"
    )
    if has_plain(form):
        (tree.root / "sources" / PLAIN_SOURCE / "manifest.yaml").write_text(
            _manifest(PLAIN_SOURCE), encoding="utf-8"
        )
    expected = {PLAIN_SOURCE: {PLAIN_NAME}} if has_plain(form) else {}
    if form == "fichier":
        expected[LEAK_SOURCE] = {"autre.schema.yaml"}
    assert asset_names(tree.root) == expected
    assert tree.intact()
