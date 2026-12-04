"""Un seul index (ticket ae14a99b) : l'Explorateur raw lit l'index des documents ; la
table `raw_explorer_index` a disparu. Raw hors du dépôt de travail (ticket e9016242) :
ses objets viennent de la base, badges par rapport à la collecte précédente."""

from __future__ import annotations

from pathlib import Path

import yaml
from fastapi import FastAPI

import ossie_studio
from tests.raw_helpers import forge_collect, recollect, store_raw
from tests.space_fixture import ApiSpace, draft_write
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


async def test_badges_depuis_la_collecte_precedente(sp: ApiSpace, app: FastAPI) -> None:
    """Critère du ticket e9016242 : un fichier modifié côté source puis recollecté porte
    « modifié », un objet apparu « nouveau », les autres aucune pastille ; écrire dans le
    `raw/` du brouillon ne change plus rien (raw ne se lit plus dans le dépôt)."""
    await forge_collect(app, sp, _git_files())
    await recollect(app, sp.space_id, "app")  # sans changement : plus rien de nouveau
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/search", params={"q": "order"})
    assert [x["badges"] for x in r.json()["results"]] == [[]]
    raw = "sources/app/raw"
    await store_raw(
        app,
        sp.space_id,
        {
            f"{raw}/order.schema.yaml": _schema("Commande"),
            f"{raw}/invoice.schema.yaml": _schema("Invoice"),
        },
    )
    r = await sp.client.get(f"{base}/search", params={"q": "commande"})
    assert [(x["file"], x["badges"]) for x in r.json()["results"]] == [
        ("order.schema.yaml", ["modified"])
    ]
    r = await sp.client.get(f"{base}/search", params={"q": "invoice"})
    assert [x["badges"] for x in r.json()["results"]] == [["new"]]
    r = await sp.client.get(f"{base}/search", params={"changed": "true"})
    assert sorted(x["file"] for x in r.json()["results"]) == [
        "invoice.schema.yaml",
        "order.schema.yaml",
    ]
    # Le brouillon de la personne n'y change rien : même pastilles, même titre.
    await draft_write(app, sp, f"{raw}/status.schema.yaml", yaml.safe_load(_schema("Etat")))
    await draft_write(app, sp, f"{raw}/ghost.schema.yaml", yaml.safe_load(_schema("Ghost")))
    r = await sp.client.get(f"{base}/search", params={"changed": "true"})
    assert sorted(x["file"] for x in r.json()["results"]) == [
        "invoice.schema.yaml",
        "order.schema.yaml",
    ]
    r = await sp.client.get(f"{base}/search", params={"q": "status"})
    assert [(x["title"], x["badges"]) for x in r.json()["results"]] == [("Status", [])]
    assert (await sp.client.get(f"{base}/search", params={"q": "ghost"})).json()["results"] == []


async def test_une_regle_de_tag_du_brouillon_recalcule(sp: ApiSpace, app: FastAPI) -> None:
    """Les tags se recalculent quand la gouvernance change, même si `sources/` ne
    bouge pas : son empreinte entre dans l'état gardé en mémoire."""
    await forge_collect(app, sp, _git_files())
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/search", params={"q": "status"})
    assert r.json()["results"][0]["tags"] == []
    rule = {"name": "Énumérations", "files": ["*.cs"], "when": {"kind": ["enum"]}, "tags": ["x"]}
    await draft_write(app, sp, "governance/tag-rules/enums.yaml", rule)
    r = await sp.client.get(f"{base}/search", params={"q": "status"})
    assert "x" in {t["tag"] for t in r.json()["results"][0]["tags"]}
