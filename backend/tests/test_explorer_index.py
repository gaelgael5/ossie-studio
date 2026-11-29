"""Un seul index (ticket ae14a99b) : l'Explorateur raw lit l'index des documents ; la
table `raw_explorer_index` a disparu."""

from __future__ import annotations

from pathlib import Path

import yaml
from fastapi import FastAPI

import ossie_studio
from tests.space_fixture import ApiSpace, draft_write, forge_edit
from tests.test_raw_explorer import _git_files, _schema, sp

__all__ = ["sp"]


async def test_la_table_de_l_explorateur_n_existe_plus(app: FastAPI) -> None:
    """Critère 2 : la table n'existe plus (migration de retrait)."""
    async with app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT to_regclass('raw_explorer_index')") is None


def test_aucun_code_ne_lit_l_ancienne_table() -> None:
    """Critère 2 : plus aucun code ne la lit ni ne l'écrit (hors migrations)."""
    root = Path(ossie_studio.__file__).parent
    hits = [
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if "raw_explorer_index" in p.read_text(encoding="utf-8")
    ]
    assert hits == []


async def test_brouillon_visible_aussitot_avec_ses_badges(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 3 : un schéma raw modifié dans le brouillon apparaît modifié dans
    l'Explorateur dès l'enregistrement ; un schéma ajouté apparaît « nouveau »."""
    forge_edit(sp, _git_files())
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/search", params={"q": "order"})
    assert [x["badges"] for x in r.json()["results"]] == [[]]
    raw = "sources/app/raw"
    await draft_write(app, sp, f"{raw}/order.schema.yaml", yaml.safe_load(_schema("Commande")))
    await draft_write(app, sp, f"{raw}/invoice.schema.yaml", yaml.safe_load(_schema("Invoice")))
    r = await sp.client.get(f"{base}/search", params={"q": "commande"})
    assert [(x["file"], x["badges"]) for x in r.json()["results"]] == [
        ("order.schema.yaml", ["modified"])
    ]
    r = await sp.client.get(f"{base}/search", params={"q": "invoice"})
    assert [x["badges"] for x in r.json()["results"]] == [["new"]]


async def test_une_regle_de_tag_du_brouillon_recalcule(sp: ApiSpace, app: FastAPI) -> None:
    """Les tags se recalculent quand la gouvernance change, même si `sources/` ne
    bouge pas : son empreinte entre dans l'état gardé en mémoire."""
    forge_edit(sp, _git_files())
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/search", params={"q": "status"})
    assert r.json()["results"][0]["tags"] == []
    rule = {"name": "Énumérations", "files": ["*.cs"], "when": {"kind": ["enum"]}, "tags": ["x"]}
    await draft_write(app, sp, "governance/tag-rules/enums.yaml", rule)
    r = await sp.client.get(f"{base}/search", params={"q": "status"})
    assert "x" in {t["tag"] for t in r.json()["results"][0]["tags"]}
