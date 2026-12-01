"""Résumé du brouillon, signal « a changé côté publié » objet par objet, et
lecture de la vue publiée (?view=published), sauvegarde du brouillon en archive."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import ApiSpace, forge_edit, make_api_space

# Un objet que l'écran écrit sans réseau : un contrat de l'espace Contrats (la source
# `openapi` qui servait ici a quitté les Sources, ticket e3ea0336).
MANIFEST = "contrats/ctr-x/contrat.yaml"


def _manifest(key: str, name: str) -> str:
    return f"cle: {key}\nnom: {name}\nformat: openapi\n"


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _declare(sp: ApiSpace, key: str = "CTR-X") -> None:
    body = {"key": key, "name": key, "format": "openapi"}
    response = await sp.client.post(f"{sp.base}/contrats", json=body)
    assert response.status_code == 201, response.text


async def _draft(sp: ApiSpace) -> dict[str, object]:
    response = await sp.client.get(f"{sp.base}/draft")
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


async def test_sans_brouillon_rien(sp: ApiSpace) -> None:
    assert await _draft(sp) == {
        "count": 0,
        "revision": 0,
        "changed_upstream_count": 0,
        "objects": [],
    }


async def test_brouillon_liste_ses_objets(sp: ApiSpace) -> None:
    await _declare(sp)
    draft = await _draft(sp)
    assert draft["objects"] == [{"path": MANIFEST, "state": "created", "changed_upstream": False}]
    assert draft["changed_upstream_count"] == 0


async def test_objet_publie_hors_brouillon_ne_signale_rien(sp: ApiSpace) -> None:
    await _declare(sp)
    forge_edit(sp, {"contrats/ailleurs.txt": "x"})
    assert (await _draft(sp))["changed_upstream_count"] == 0


async def test_meme_objet_publie_par_un_autre_signale(sp: ApiSpace) -> None:
    await _declare(sp)
    forge_edit(sp, {MANIFEST: _manifest("CTR-X", "AUTRE")})
    draft = await _draft(sp)
    assert draft["changed_upstream_count"] == 1
    assert draft["objects"][0]["changed_upstream"] is True  # type: ignore[index]


async def test_suppression_cote_publie_signalee(sp: ApiSpace) -> None:
    forge_edit(sp, {"contrats/ctr-y/contrat.yaml": _manifest("CTR-Y", "Y")})
    put = await sp.client.patch(f"{sp.base}/contrats/CTR-Y", json={"name": "Y modifié"})
    assert put.status_code == 200, put.text
    forge_edit(sp, {"contrats/ctr-y/contrat.yaml": None})
    draft = await _draft(sp)
    assert draft["objects"][0]["state"] == "modified"  # type: ignore[index]
    assert draft["objects"][0]["changed_upstream"] is True  # type: ignore[index]


async def test_vue_publiee_ignore_le_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    merged = (await sp.client.get(f"{sp.base}/contrats")).json()["contracts"]
    published = (await sp.client.get(f"{sp.base}/contrats", params={"view": "published"})).json()[
        "contracts"
    ]
    assert [c["key"] for c in merged] == ["CTR-X"]
    assert published == []


# --- Sauvegarde du brouillon en archive --------------------------------------------------


def _archive(response_content: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(response_content)) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("brouillon.json"))
        files = {n: archive.read(n) for n in names if n != "brouillon.json"}
    return manifest, files


async def test_archive_sans_brouillon_refusee(sp: ApiSpace) -> None:
    response = await sp.client.get(f"{sp.base}/draft/archive")
    assert response.status_code == 404
    assert response.json()["error"] == "draft_empty"


async def test_archive_contient_le_brouillon_et_rien_d_autre(sp: ApiSpace) -> None:
    forge_edit(sp, {"contrats/publie.txt": "déjà publié"})
    await _declare(sp)
    response = await sp.client.get(f"{sp.base}/draft/archive")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="brouillon-')
    assert disposition.endswith('.zip"')
    manifest, files = _archive(response.content)
    # Seul l'objet du brouillon, sous fichiers/ ; rien de la branche publiée.
    assert list(files) == [f"fichiers/{MANIFEST}"]
    assert b"cle: CTR-X" in files[f"fichiers/{MANIFEST}"]
    assert manifest["format"] == 1
    assert manifest["files_dir"] == "fichiers"
    assert manifest["branch"]["id"] == sp.branch_id
    assert manifest["space"]["id"] == sp.space_id
    assert manifest["objects"] == [{"path": MANIFEST, "state": "created", "base_blob": None}]


async def test_archive_suppression_et_modification(sp: ApiSpace) -> None:
    forge_edit(
        sp,
        {
            "contrats/ctr-y/contrat.yaml": _manifest("CTR-Y", "Y"),
            "contrats/ctr-z/contrat.yaml": _manifest("CTR-Z", "Z"),
        },
    )
    put = await sp.client.patch(f"{sp.base}/contrats/CTR-Y", json={"name": "Y modifié"})
    assert put.status_code == 200, put.text
    deleted = await sp.client.delete(f"{sp.base}/contrats/CTR-Z")
    assert deleted.status_code == 204, deleted.text
    manifest, files = _archive((await sp.client.get(f"{sp.base}/draft/archive")).content)
    states = {o["path"]: o["state"] for o in manifest["objects"]}
    assert states["contrats/ctr-y/contrat.yaml"] == "modified"
    assert states["contrats/ctr-z/contrat.yaml"] == "deleted"
    # Un objet supprimé n'a pas de fichier : il n'est que dans le manifeste.
    assert "fichiers/contrats/ctr-z/contrat.yaml" not in files
    assert b"Y modifi" in files["fichiers/contrats/ctr-y/contrat.yaml"]
    modified = next(o for o in manifest["objects"] if o["state"] == "modified")
    assert modified["base_blob"]


async def test_archive_ne_touche_pas_le_brouillon(sp: ApiSpace) -> None:
    await _declare(sp)
    before = await _draft(sp)
    response = await sp.client.get(f"{sp.base}/draft/archive")
    assert response.status_code == 200, response.text
    assert await _draft(sp) == before
