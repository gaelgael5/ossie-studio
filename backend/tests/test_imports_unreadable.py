"""Ticket D20a : une déclaration d'import illisible n'empêche ni d'ouvrir ni de lister
les autres imports du même dossier ; elle est désignée, jamais ignorée sans un mot."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.imports import files
from ossie_studio.imports.declaration import ImportDeclaration
from ossie_studio.imports.errors import ImportsError
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

FOLDER = "referentiels/pays/imports"
CONFLICT = "<<<<<<< HEAD\nlabel: Autre\n=======\nlabel: Autre 2\n>>>>>>> branche\nformat: csv\n"
BROKEN: dict[str, bytes] = {
    "conflit": CONFLICT.encode(),
    "vide": b"",
    "liste": b"- a\n- b\n",
    "sans_format": b"label: Autre\n",
    "non_utf8": b"label: caf\xe9\nformat: csv\n",
}


def _folder(root: Path, broken: bytes) -> Path:
    (root / FOLDER).mkdir(parents=True)
    files.write_import(
        root, FOLDER, ImportDeclaration("bon", "Bon import", "csv"), "{}", b"a;b\n1;2\n",
        create=True,
    )  # fmt: skip
    (root / FOLDER / "autre.yaml").write_bytes(broken)
    return root


@pytest.mark.parametrize("broken", BROKEN.values(), ids=BROKEN.keys())
def test_ouvrir_un_import_ne_lit_que_sa_declaration(tmp_path: Path, broken: bytes) -> None:
    root = _folder(tmp_path, broken)
    imp = files.read_import(root, FOLDER, "bon")
    assert (imp.slug, imp.template, imp.example) == ("bon", "{}", b"a;b\n1;2\n")


@pytest.mark.parametrize("broken", BROKEN.values(), ids=BROKEN.keys())
def test_la_liste_rend_les_lisibles_et_designe_l_illisible(tmp_path: Path, broken: bytes) -> None:
    root = _folder(tmp_path, broken)
    found, unreadable = files.scan_imports(root, FOLDER)
    assert [i.slug for i in found] == ["bon"]
    assert unreadable == ["autre"]


@pytest.mark.parametrize("broken", BROKEN.values(), ids=BROKEN.keys())
def test_ouvrir_l_import_illisible_refus_nomme(tmp_path: Path, broken: bytes) -> None:
    root = _folder(tmp_path, broken)
    with pytest.raises(ImportsError) as caught:
        files.read_import(root, FOLDER, "autre")
    assert caught.value.code == "import_unreadable"
    assert caught.value.detail["slug"] == "autre"
    # Un traitement qui doit voir tous les imports reçoit le même refus, nommé.
    with pytest.raises(ImportsError) as all_of_them:
        files.read_imports(root, FOLDER)
    assert all_of_them.value.code == "import_unreadable"


def test_import_absent_ou_slug_invalide(tmp_path: Path) -> None:
    root = _folder(tmp_path, CONFLICT.encode())
    for slug in ("absent", "../pays", "bon.provenance"):
        with pytest.raises(ImportsError) as caught:
            files.read_import(root, FOLDER, slug)
        assert caught.value.code == "import_not_found"


def test_enregistrer_un_import_pendant_qu_un_autre_est_illisible(tmp_path: Path) -> None:
    root = _folder(tmp_path, BROKEN["non_utf8"])
    imp = files.read_import(root, FOLDER, "bon")
    files.write_import(
        root, FOLDER, ImportDeclaration("bon", "Bon import renommé", "csv"), imp.template,
        imp.example, create=False,
    )  # fmt: skip
    assert files.read_import(root, FOLDER, "bon").declaration.label == "Bon import renommé"


# --- Par les routes ----------------------------------------------------------------------

MODEL = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}},
}


@pytest.fixture
async def space(app, client, tmp_path: Path) -> ApiSpace:  # type: ignore[no-untyped-def]
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            model_path("pays"): dump_model(MODEL),
            values_path("pays"): dump_values(MODEL, [{"code": "FR"}]),
            f"{FOLDER}/bon.yaml": "label: Bon import\nformat: csv\n",
            f"{FOLDER}/bon.jslt": "{}\n",
            f"{FOLDER}/autre.yaml": CONFLICT,
        },
    )
    return api_space


async def test_routes_liste_ouverture_et_enregistrement(space: ApiSpace) -> None:
    url = f"{space.base}/referentiels/pays/imports"
    listing = await space.client.get(url)
    assert listing.status_code == 200, listing.text
    assert [i["slug"] for i in listing.json()["imports"]] == ["bon"]
    assert listing.json()["unreadable"] == ["autre"]
    opened = await space.client.get(f"{url}/bon")
    assert opened.status_code == 200, opened.text
    renamed = await space.client.patch(f"{url}/bon", json={"label": "Bon import 2"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["label"] == "Bon import 2"
    refused = await space.client.get(f"{url}/autre")
    # Comme avant : la route d'un référentiel dit « referentiel_unreadable » et nomme
    # l'import (`api/referentiels.api_error`).
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "referentiel_unreadable"
    assert refused.json()["error_args"]["slug"] == "autre"
