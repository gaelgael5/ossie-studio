"""Raw resté dans un dépôt d'avant l'epic « Raw hors du dépôt de travail » (ticket
1e5b3664) : l'avis de la page Publier, le geste « Retirer sources/*/raw/ du dépôt » (un
seul enregistrement du brouillon, droit `sources:declare`), et rien de ce raw dans
l'index ni dans la validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.sources.leftover_raw import read_leftover_raw, remove_leftover_raw_fn
from tests.conftest import create_plain_user, login
from tests.space_fixture import (
    ApiSpace,
    forge_edit,
    forge_read,
    make_api_space,
    run_passes,
    set_credential,
)

LEFTOVER = {
    "sources/app/raw/order.schema.yaml": json.dumps({"title": "Order"}),
    "sources/app/raw/docs/index.yaml": "documents: []\n",
    # Un `$ref` cassé : il ne doit produire aucune entrée de validation.
    "sources/old/raw/broken.schema.yaml": json.dumps(
        {"properties": {"x": {"$ref": "Absent.schema.yaml"}}}
    ),
}
KEPT = "notes/lisez-moi.md"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {**LEFTOVER, KEPT: "Rien à voir.\n"})
    return space


async def _revision(sp: ApiSpace) -> int:
    revision: int = (await sp.client.get(f"{sp.base}/draft")).json()["revision"]
    return revision


def test_lecture_et_retrait_dans_une_copie(tmp_path: Path) -> None:
    """La règle pure : compte par source, ignore un `raw/` vide et un lien symbolique,
    retire chaque dossier `raw/` sans toucher au reste."""
    for rel, text in {**LEFTOVER, KEPT: "x\n", "sources/app/assets/a.schema.yaml": "{}"}.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    (tmp_path / "sources" / "vide" / "raw").mkdir(parents=True)
    outside = tmp_path.parent / f"{tmp_path.name}-dehors"
    (outside / "raw").mkdir(parents=True)
    (outside / "raw" / "x.schema.yaml").write_text("{}", encoding="utf-8")
    (tmp_path / "sources" / "lien").symlink_to(outside)

    found = read_leftover_raw(tmp_path)
    assert [(f.source, f.files) for f in found] == [("app", 2), ("old", 1)]
    remove_leftover_raw_fn(tmp_path)
    assert read_leftover_raw(tmp_path) == []
    assert not (tmp_path / "sources" / "app" / "raw").exists()
    assert (tmp_path / "sources" / "app" / "assets" / "a.schema.yaml").is_file()
    assert (tmp_path / KEPT).is_file()
    assert (outside / "raw" / "x.schema.yaml").is_file()  # le lien n'est jamais suivi


async def test_avis_puis_retrait_en_un_seul_enregistrement(app: FastAPI, sp: ApiSpace) -> None:
    r = await sp.client.get(f"{sp.base}/draft/leftover-raw")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "files": 3,
        "sources": [{"source": "app", "files": 2}, {"source": "old", "files": 1}],
    }
    before = await _revision(sp)

    r = await sp.client.delete(f"{sp.base}/draft/leftover-raw")
    assert r.status_code == 200, r.text
    assert r.json() == {"removed": 3, "revision": f"draft:{before + 1}"}
    assert await _revision(sp) == before + 1  # un seul enregistrement du brouillon
    draft = (await sp.client.get(f"{sp.base}/draft")).json()
    assert {o["path"]: o["state"] for o in draft["objects"]} == dict.fromkeys(LEFTOVER, "deleted")
    assert (await sp.client.get(f"{sp.base}/draft/leftover-raw")).json() == {
        "files": 0,
        "sources": [],
    }
    # Le bloc Sources résume le retrait en un nombre de fichiers par source.
    changes = (await sp.client.get(f"{sp.base}/raw-explorer/changes")).json()
    removed = {s["slug"]: s["raw_removed"] for s in changes["sources"]}
    assert removed == {"app": 2, "old": 1}

    # Rejouer : rien à retirer, aucun enregistrement.
    r = await sp.client.delete(f"{sp.base}/draft/leftover-raw")
    assert r.json() == {"removed": 0, "revision": None}
    assert await _revision(sp) == before + 1

    # Publié : le dossier a disparu du dépôt.
    await set_credential(app, sp)
    await sp.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    published = await sp.client.post(
        f"{sp.base}/draft/publish", json={"comment": "Retire raw du dépôt"}
    )
    assert published.status_code == 200, published.text
    assert all(forge_read(sp, rel) is None for rel in LEFTOVER)
    assert forge_read(sp, KEPT) == "Rien à voir.\n"


async def test_aucune_entree_raw_dans_l_index_ni_la_validation(app: FastAPI, sp: ApiSpace) -> None:
    """Le raw resté n'est ni indexé ni validé : pas de ligne sur la page Publier, pas
    d'entrée au journal, même pour un schéma au `$ref` cassé."""
    await sp.client.post(f"{sp.base}/draft/validation/passes")
    await run_passes(app)
    state = await sp.client.get(
        f"{sp.base}/draft/validation/state", params={"filter": "all", "limit": 500}
    )
    assert state.status_code == 200, state.text
    paths = [f["path"] for f in state.json()["files"]]
    assert KEPT in paths
    assert not [p for p in paths if "/raw/" in p]
    log = (await sp.client.get(f"{sp.base}/draft/validation")).json()
    assert not [e for e in log["entries"] if "/raw/" in e["path"]]


async def test_retirer_demande_sources_declare(app: FastAPI, sp: ApiSpace) -> None:
    await create_plain_user(app, "lecteur@example.org", "mot-de-passe-lecteur")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lecteur@example.org", "mot-de-passe-lecteur")
        assert (await other.delete(f"{sp.base}/draft/leftover-raw")).status_code == 403
    assert (await sp.client.get(f"{sp.base}/draft/leftover-raw")).json()["files"] == 3


async def test_branche_inconnue_404(sp: ApiSpace) -> None:
    base = f"/api/spaces/{sp.space_id}/branches/00000000-0000-0000-0000-000000000000"
    assert (await sp.client.get(f"{base}/draft/leftover-raw")).status_code == 404
    assert (await sp.client.delete(f"{base}/draft/leftover-raw")).status_code == 404
