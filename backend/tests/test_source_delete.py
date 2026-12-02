"""Supprimer une source supprime aussi ses assets, dans le brouillon (ticket docflow
74367161, qui remplace ce21a9e8 : garder les assets laissait des orphelins sous une
source qui n'existe plus). Des orphelins laissés avant ce ticket restent lisibles
et la source se redéclare au même slug."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.sources.explorer import clear_caches
from ossie_studio.sources.manifest import parse_manifest
from ossie_studio.sources.service import (
    SourceExistsError,
    _remove_source_fn,
    _write_manifest_fn,
    read_sources_tree,
)
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_curation_assets import _files
from tests.test_raw_explorer import _manifest


def _source(root: Path, with_asset: bool) -> Path:
    src = root / "sources" / "app"
    (src / "raw").mkdir(parents=True)
    (src / "manifest.yaml").write_text(_manifest("app"), encoding="utf-8")
    (src / "raw" / "order.schema.yaml").write_text("{}", encoding="utf-8")
    if with_asset:
        (src / "assets").mkdir()
        (src / "assets" / "order.schema.yaml").write_text("{}", encoding="utf-8")
        (src / "assets" / "order.extend.yaml").write_text("description: x\n", encoding="utf-8")
    return src


def test_suppression_retire_aussi_les_assets(tmp_path: Path) -> None:
    src = _source(tmp_path, with_asset=True)
    _remove_source_fn("app")(tmp_path)
    assert not src.exists()
    assert read_sources_tree(tmp_path) == []


def test_suppression_sans_asset_retire_tout(tmp_path: Path) -> None:
    src = _source(tmp_path, with_asset=False)
    _remove_source_fn("app")(tmp_path)
    assert not src.exists()


def test_orphelins_anciens_ignores_et_redeclaration_acceptee(tmp_path: Path) -> None:
    """Assets orphelins laissés par une suppression d'avant le ticket 74367161."""
    src = _source(tmp_path, with_asset=True)
    (src / "manifest.yaml").unlink()
    shutil.rmtree(src / "raw")
    assert read_sources_tree(tmp_path) == []
    manifest = parse_manifest(_manifest("app"))
    _write_manifest_fn(manifest, must_be_new=True)(tmp_path)
    assert (src / "manifest.yaml").is_file() and (src / "assets" / "order.schema.yaml").is_file()
    with pytest.raises(SourceExistsError):
        _write_manifest_fn(manifest, must_be_new=True)(tmp_path)


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_suppression_par_le_brouillon_retire_les_assets(sp: ApiSpace) -> None:
    forge_edit(sp, _files())
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(f"{cur}/retain", json={"path": "order.schema.yaml", "fields": None})
    assert r.status_code == 200, r.text
    r = await sp.client.put(
        f"{cur}/enrich", json={"path": "order.schema.yaml", "obj": {"description": "Commande."}}
    )
    assert r.status_code == 200, r.text
    before = (await sp.client.get(f"{sp.base}/curation-assets")).json()["assets"]
    assert [(a["path"], a["orphan"]) for a in before] == [("order.schema.yaml", False)]

    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    assert (await sp.client.get(f"{sp.base}/sources")).json()["sources"] == []
    assert (await sp.client.get(f"{sp.base}/curation-assets")).json()["assets"] == []
    # Brouillon : le manifeste et le raw publiés portent une marque de suppression ;
    # l'asset créé dans le brouillon puis supprimé n'y laisse rien.
    draft = (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    states = {o["path"]: o["state"] for o in draft if o["path"].startswith("sources/app/")}
    assert states.get("sources/app/manifest.yaml") == "deleted"
    assert states and all(state == "deleted" for state in states.values())
    assert not any("/assets/" in path for path in states)


async def test_assets_publies_marques_supprimes_dans_le_brouillon(sp: ApiSpace) -> None:
    files = _files()
    files["sources/app/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    files["sources/app/assets/order.extend.yaml"] = "description: Commande.\n"
    forge_edit(sp, files)
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    draft = (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    states = {o["path"]: o["state"] for o in draft}
    assert states["sources/app/assets/order.schema.yaml"] == "deleted"
    assert states["sources/app/assets/order.extend.yaml"] == "deleted"
    assert states["sources/app/manifest.yaml"] == "deleted"
    assert (await sp.client.get(f"{sp.base}/curation-assets")).json()["assets"] == []


# --- Assets orphelins d'une source supprimée (ticket 014d0d80) ------------------------------


def _orphans() -> dict[str, str]:
    files = _files()
    files["sources/old/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    files["sources/old/assets/order.extend.yaml"] = "description: Commande.\n"
    return files


async def test_orphelins_listes_puis_supprimes_dans_le_brouillon(sp: ApiSpace) -> None:
    forge_edit(sp, _orphans())
    r = await sp.client.get(f"{sp.base}/sources/orphan-assets")
    assert r.status_code == 200, r.text
    assert r.json()["sources"] == [
        {
            "source": "old",
            "files": [
                "sources/old/assets/order.extend.yaml",
                "sources/old/assets/order.schema.yaml",
            ],
        }
    ]

    r = await sp.client.delete(f"{sp.base}/sources/orphan-assets/old")
    assert r.status_code == 204, r.text
    assert (await sp.client.get(f"{sp.base}/sources/orphan-assets")).json()["sources"] == []
    states = {
        o["path"]: o["state"] for o in (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    }
    assert states == {
        "sources/old/assets/order.extend.yaml": "deleted",
        "sources/old/assets/order.schema.yaml": "deleted",
    }
    # Rejouer : plus rien à supprimer.
    r = await sp.client.delete(f"{sp.base}/sources/orphan-assets/old")
    assert r.status_code == 404


async def test_une_source_vivante_nest_jamais_supprimee_par_ce_geste(sp: ApiSpace) -> None:
    files = _files()
    files["sources/app/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    forge_edit(sp, files)
    assert (await sp.client.get(f"{sp.base}/sources/orphan-assets")).json()["sources"] == []
    r = await sp.client.delete(f"{sp.base}/sources/orphan-assets/app")
    assert r.status_code == 404
    assert (await sp.client.get(f"{sp.base}/draft")).json()["objects"] == []


def test_validation_distingue_la_source_supprimee(tmp_path: Path) -> None:
    from ossie_studio.drafts.validation import OrphanAssetRule

    src = _source(tmp_path, with_asset=True)
    (src / "raw" / "order.schema.yaml").unlink()
    assert [f.message_code for f in OrphanAssetRule().check(tmp_path)] == ["asset_orphan"]
    (src / "manifest.yaml").unlink()
    found = OrphanAssetRule().check(tmp_path)
    assert [(f.message_code, f.args) for f in found] == [
        ("asset_source_missing", {"source": "app"})
    ]
