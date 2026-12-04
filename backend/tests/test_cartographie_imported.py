"""Marque « importé » des objets de la cartographie (epic 34d2d753, ticket 3a6ab906) :
déduite de la provenance des imports, sans réécrire les objets."""

from __future__ import annotations

from typing import Any

from ossie_studio.cartographie.imported import created_keys, provenance_files
from tests.space_fixture import ApiSpace, forge_read
from tests.test_cartographie_imports import (  # noqa: F401 — même espace que les imports
    APP_TEMPLATE,
    _apps,
    _declare,
    _import,
    _object,
    space,
)


async def _listed(target: ApiSpace) -> dict[str, Any]:
    objects = (await target.client.get(f"{target.base}/cartographie/objets")).json()["objects"]
    return {o["ref"]: o for o in objects}


async def test_objets_crees_par_un_import_marques(space: ApiSpace) -> None:  # noqa: F811
    before = forge_read(space, "cartographie/objets/application/app-old.yaml")
    await _declare(space, "application", APP_TEMPLATE)
    # L'import crée APP-01 et APP-02 et met à jour APP-OLD, qui existait.
    content = _apps(2) + b"APP-OLD;Ancienne;basse\n"
    assert (await _import(space, "application", content)).status_code == 200
    listed = await _listed(space)
    fichier = [{"slug": "fichier", "label": "Fichier", "type": "application"}]
    assert listed["application/APP-01"]["imported_by"] == fichier
    assert listed["application/APP-02"]["imported_by"] == fichier
    assert listed["application/APP-OLD"]["imported_by"] == []
    assert listed["processus/PRC-X"]["imported_by"] == []
    detail = await _object(space, "application/APP-01") or {}
    assert detail["imported_by"] == fichier
    assert (await _object(space, "application/APP-OLD") or {})["imported_by"] == []
    # L'objet existant n'a pas été réécrit pour porter une marque (le forge ne voit que
    # le publié : le brouillon porte la mise à jour du nom, pas une marque).
    assert forge_read(space, "cartographie/objets/application/app-old.yaml") == before


def test_provenance_lue_sans_erreur() -> None:
    paths = [
        "cartographie/imports/application/fichier.provenance.yaml",
        "cartographie/imports/application/fichier.yaml",
        "cartographie/imports/x/y/z.provenance.yaml",
        "autre/fichier.provenance.yaml",
    ]
    assert provenance_files(paths) == [
        ("cartographie/imports/application/fichier.provenance.yaml", "application", "fichier")
    ]
    assert created_keys("created:\n- APP-01\n- [A, B]\n") == ["APP-01"]
    assert created_keys("pas: [une liste") == []
    assert created_keys(None) == []
