"""Composants d'édition embarqués : une montée de version est reprise au rechargement
(bug 6b5aa6d4, à la suite de 926b3dc1).

Les composants des paquets PyPI (urban-archimate, urban-bpmn, urban-dmn, urban-sequence,
urban-class, urban-json-editor) sont servis par l'application à une adresse fixe, sans version
dans le chemin (`/api/archimate/urban-archimate.js`). Le frontend y ajoute le repère de sa
construction (`?v=…`, `assetBuild.ts`) ; ce repère ne change pas quand seul le backend monte
un paquet, et les fichiers qu'un composant charge lui-même (`urban-dmn.css`,
`jslt-paths.js`…) ne le portent pas. Ce qui garantit la reprise : `Cache-Control: no-cache`
sur tout ce que servent ces montages (revalidation à chaque chargement) et un `etag` qui
change avec le fichier (200 avec la nouvelle version, 304 seulement si rien n'a changé).
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType

import pytest
import urban_archimate
import urban_bpmn
import urban_class
import urban_dmn
import urban_json_editor
import urban_sequence
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles

from ossie_studio.api.cartographie import (
    ARCHIMATE_EDITOR_PATH,
    BPMN_EDITOR_PATH,
    DMN_EDITOR_PATH,
    SEQUENCE_EDITOR_PATH,
)
from ossie_studio.api.jslt_editor import JSLT_EDITOR_PATH
from ossie_studio.app import create_app
from ossie_studio.config import Settings
from ossie_studio.diagram_text import CLASS_EDITOR_PATH

# Préfixe, paquet, fichiers chargés par la page (module, feuille de style).
EDITORS: dict[str, tuple[str, ModuleType, tuple[str, ...]]] = {
    "urban-archimate": (ARCHIMATE_EDITOR_PATH, urban_archimate, ("urban-archimate.js",)),
    "urban-bpmn": (BPMN_EDITOR_PATH, urban_bpmn, ("urban-bpmn.js",)),
    "urban-dmn": (DMN_EDITOR_PATH, urban_dmn, ("urban-dmn.js", "urban-dmn.css")),
    "urban-sequence": (
        SEQUENCE_EDITOR_PATH,
        urban_sequence,
        ("urban-sequence.js", "urban-sequence.css"),
    ),
    "urban-class": (CLASS_EDITOR_PATH, urban_class, ("urban-class.js", "urban-class.css")),
    "urban-json-editor": (
        JSLT_EDITOR_PATH,
        urban_json_editor,
        ("jslt-editor.js", "jslt-paths.js", "jslt-signature.js", "jslt-editor.css"),
    ),
}


def _static_mounts(app: FastAPI) -> dict[str, Path]:
    return {
        route.path: Path(str(route.app.directory))
        for route in app.routes
        if isinstance(route, Mount) and isinstance(route.app, StaticFiles)
    }


async def test_tout_fichier_d_un_composant_embarque_est_revalide(
    app: FastAPI, client: AsyncClient
) -> None:
    # Tous les montages statiques de l'application, donc tout composant ajouté plus tard :
    # aucun n'échappe à la revalidation, y compris les fichiers que le composant charge
    # lui-même à côté de son module (sans le repère `?v=` du frontend).
    mounts = _static_mounts(app)
    assert {prefix for prefix, _, _ in EDITORS.values()} <= set(mounts)
    for prefix, directory in mounts.items():
        files = sorted(p for p in directory.rglob("*") if p.is_file())
        assert files, prefix
        for file in files:
            url = f"{prefix}/{file.relative_to(directory).as_posix()}"
            response = await client.get(url, params={"v": "construction"})
            assert response.status_code == 200, url
            assert response.headers["cache-control"] == "no-cache", url
            assert response.headers.get("etag"), url
    for _name, (prefix, _module, served) in EDITORS.items():
        for name in served:
            assert (mounts[prefix] / name).is_file(), f"{prefix}/{name}"


@pytest.fixture
def packages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """Chaque paquet servi depuis un dossier qu'on peut « monter de version » sur place."""
    directories: dict[str, Path] = {}
    for name, (_prefix, module, served) in EDITORS.items():
        directory = tmp_path / "paquets" / name
        directory.mkdir(parents=True)
        for file in served:
            (directory / file).write_text(f"/* {name} 1.0.0 : {file} */\n", encoding="utf-8")
        directories[name] = directory
        if module is urban_json_editor:
            monkeypatch.setattr(module, "assets_dir", lambda d=directory: d)
        else:
            monkeypatch.setattr(module, "STATIC_DIR", directory)
    return directories


@pytest.fixture
async def upgraded_client(
    settings: Settings, packages: dict[str, Path]
) -> AsyncIterator[AsyncClient]:
    application = create_app(settings)
    mounts = _static_mounts(application)
    assert {name: mounts[prefix] for name, (prefix, _, _) in EDITORS.items()} == packages
    async with LifespanManager(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            yield http_client


async def test_une_montee_de_version_est_reprise_au_rechargement(
    upgraded_client: AsyncClient, packages: dict[str, Path]
) -> None:
    for name, (prefix, _module, served) in EDITORS.items():
        for file in served:
            # Même adresse avant et après : le frontend n'a pas été reconstruit.
            url = f"{prefix}/{file}?v=meme-construction"
            first = await upgraded_client.get(url)
            assert first.status_code == 200 and "1.0.0" in first.text, url
            assert first.headers["cache-control"] == "no-cache", url
            kept = {
                "if-none-match": first.headers["etag"],
                "if-modified-since": first.headers["last-modified"],
            }
            # Rien n'a changé : le navigateur garde sa copie (304, pas de fichier).
            unchanged = await upgraded_client.get(url, headers=kept)
            assert unchanged.status_code == 304, url
            # Le paquet monte de version sur place (même taille, date plus récente).
            path = packages[name] / file
            path.write_text(f"/* {name} 1.0.1 : {file} */\n", encoding="utf-8")
            stat = path.stat()
            os.utime(path, (stat.st_atime, stat.st_mtime + 60))
            # Le rechargement suivant revalide sa copie : c'est la nouvelle version qui revient.
            reloaded = await upgraded_client.get(url, headers=kept)
            assert reloaded.status_code == 200, url
            assert "1.0.1" in reloaded.text, url
            assert reloaded.headers["etag"] != first.headers["etag"], url
            assert reloaded.headers["cache-control"] == "no-cache", url
