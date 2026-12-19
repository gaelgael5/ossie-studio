"""Les colonnes de contrats qui référencent une cible (epic 5be349e8, ticket 682eb892) : la
page de la cible les liste. Le calcul d'abord, sur des fichiers seuls (`tmp_path`), puis la
route et ses droits.

L'exemple est inventé : deux contrats d'une librairie (les livres, les commandes) dont des
colonnes visent un auteur de la cartographie, une définition et les datasets d'un domaine."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.column_metadata import (
    ColumnMetadata,
    Metadata,
    dump_metadata,
)
from ossie_studio.contrats.files import create_files_version
from ossie_studio.contrats.format import FORMAT_FILES, Contract, save_contract
from ossie_studio.contrats.metadata_usages import referencing_columns
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as

NOW = "2026-12-19T09:00:00Z"
AUTHOR = Metadata("reference", "objet", "auteur/AUT-01")
TERM = Metadata("reference", "definition", "isbn")


def _contract(root: Path, key: str, name: str, versions: tuple[str, ...] = ("v1",)) -> None:
    contract = Contract(key=key, name=name, format=FORMAT_FILES, domain="librairie")
    assert save_contract(root, contract, create=True) == []
    for version in versions:
        create_files_version(root, key, version, now=NOW)


def _metadata(root: Path, key: str, metadata: ColumnMetadata) -> None:
    rel = f"contrats/librairie.{key.lower()}.metadonnees.yaml"
    (root / rel).write_text(dump_metadata(metadata), encoding="utf-8")


def _rows(root: Path, kind: str, ref: str) -> list[tuple[str, str, str, str, str]]:
    return [
        (c.contract, c.contract_name, c.version, c.file, c.column)
        for c in referencing_columns(root, kind, ref.__eq__)
    ]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _contract(tmp_path, "CTR-LIVRES", "Échanges livres", ("v1", "v2", "v10"))
    _contract(tmp_path, "CTR-COMMANDES", "Commandes clients")
    _contract(tmp_path, "CTR-STOCK", "Stock")  # aucune métadonnée
    books = (
        ColumnMetadata()
        .put("v10", "livres", "Auteur", (AUTHOR,))
        .put("v2", "livres", "Auteur", (AUTHOR, TERM))
        .put("v1", "livres", "Isbn", (TERM,))
    )
    _metadata(tmp_path, "CTR-LIVRES", books)
    orders = ColumnMetadata().put("v1", "lignes", "Auteur demandé", (AUTHOR, AUTHOR))
    _metadata(tmp_path, "CTR-COMMANDES", orders)
    return tmp_path


def test_deux_contrats_deux_lignes_dans_l_ordre(root: Path) -> None:
    # Triées par nom de contrat, puis versions dans l'ordre du contrat (v10 après v2) ; la
    # clé exacte du contrat, que le nom du fichier met en minuscules.
    assert _rows(root, "objet", "auteur/AUT-01") == [
        ("CTR-COMMANDES", "Commandes clients", "v1", "lignes", "Auteur demandé"),
        ("CTR-LIVRES", "Échanges livres", "v2", "livres", "Auteur"),
        ("CTR-LIVRES", "Échanges livres", "v10", "livres", "Auteur"),
    ]
    assert _rows(root, "definition", "isbn") == [
        ("CTR-LIVRES", "Échanges livres", "v1", "livres", "Isbn"),
        ("CTR-LIVRES", "Échanges livres", "v2", "livres", "Auteur"),
    ]


def test_cible_sans_reference_ni_autre_genre(root: Path) -> None:
    assert _rows(root, "objet", "auteur/AUT-02") == []
    # La même désignation sous un autre genre n'est pas la même cible.
    assert _rows(root, "referentiel", "isbn") == []


def test_le_contenu_des_versions_n_est_jamais_lu(root: Path) -> None:
    """Critère de rapidité : seuls les fichiers de métadonnées (et le manifeste des contrats
    trouvés) sont lus. Le contenu des versions, rendu illisible, ne change rien."""
    for content in root.glob("contrats/*.fichiers.yaml"):
        content.write_text("{ illisible", encoding="utf-8")
    assert len(_rows(root, "objet", "auteur/AUT-01")) == 3


def test_fichier_illisible_ou_contrat_retire_passes(root: Path) -> None:
    (root / "contrats/librairie.ctr-commandes.metadonnees.yaml").write_text(
        "colonnes: [illisible\n", encoding="utf-8"
    )
    (root / "contrats/librairie.ctr-livres.contrat.yaml").unlink()
    assert _rows(root, "objet", "auteur/AUT-01") == []


def test_datasets_d_un_domaine_d_un_coup(root: Path) -> None:
    sales = ColumnMetadata().put(
        "v1",
        "lignes",
        "Livre",
        (
            Metadata("reference", "dataset", "ventes/livre"),
            Metadata("reference", "dataset", "ventes-bis/x"),
        ),
    )
    _metadata(root, "CTR-COMMANDES", sales)
    found = referencing_columns(root, "dataset", lambda ref: ref.startswith("ventes/"))
    assert [(c.contract, c.column, c.target) for c in found] == [
        ("CTR-COMMANDES", "Livre", "ventes/livre")
    ]


# --- La route ---------------------------------------------------------------------------------


_COLUMN_FILE = "colonnes:\n- version: v1\n  fichier: {file}\n  colonne: {column}\n  metadonnees:\n"


def _forge_metadata(file: str, column: str, *refs: tuple[str, str]) -> str:
    items = "".join(f"  - type: reference\n    cible: {k}\n    ref: {r}\n" for k, r in refs)
    return _COLUMN_FILE.format(file=file, column=column) + items


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(
        sp,
        {
            "contrats/librairie.ctr-livres.contrat.yaml": (
                "cle: CTR-LIVRES\nnom: Échanges livres\nformat: fichiers\n"
            ),
            "contrats/librairie.ctr-livres.metadonnees.yaml": _forge_metadata(
                "livres", "Auteur", ("objet", "auteur/AUT-01"), ("dataset", "ventes/livre")
            ),
            "contrats/librairie.ctr-commandes.contrat.yaml": (
                "cle: CTR-COMMANDES\nnom: Commandes clients\nformat: fichiers\n"
            ),
            "contrats/librairie.ctr-commandes.metadonnees.yaml": _forge_metadata(
                "lignes", "Auteur demandé", ("objet", "auteur/AUT-01")
            ),
        },
    )
    return sp


async def test_route_deux_colonnes_et_datasets_d_un_domaine(space: ApiSpace) -> None:
    url = f"{space.base}/contrats/-/colonnes-referencantes"
    found = await space.client.get(url, params={"cible": "objet", "ref": "auteur/AUT-01"})
    assert found.status_code == 200, found.text
    assert found.json()["columns"] == [
        {
            "contract": "CTR-COMMANDES",
            "contract_name": "Commandes clients",
            "version": "v1",
            "file": "lignes",
            "column": "Auteur demandé",
            "target": "auteur/AUT-01",
        },
        {
            "contract": "CTR-LIVRES",
            "contract_name": "Échanges livres",
            "version": "v1",
            "file": "livres",
            "column": "Auteur",
            "target": "auteur/AUT-01",
        },
    ]
    datasets = await space.client.get(url, params={"cible": "dataset", "domaine": "ventes"})
    assert [c["target"] for c in datasets.json()["columns"]] == ["ventes/livre"]
    # Sans désignation ni domaine : rien n'est cherché.
    assert (await space.client.get(url, params={"cible": "objet"})).json() == {"columns": []}
    unknown = await space.client.get(url, params={"cible": "autre", "ref": "x"})
    assert unknown.status_code == 422


async def test_route_suit_le_droit_de_lire_les_contrats(app: FastAPI, space: ApiSpace) -> None:
    url = f"{space.base}/contrats/-/colonnes-referencantes"
    params = {"cible": "objet", "ref": "auteur/AUT-01"}
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    try:
        shown = await reader.get(url, params=params)
        assert shown.status_code == 200, shown.text
        assert len(shown.json()["columns"]) == 2
    finally:
        await reader.aclose()
    # Sans `contrats:read`, aucun contrat n'est montré : la route refuse.
    outsider = await _as(app, "eli@example.org", ["spaces:read", "cartographie:read"])
    try:
        assert (await outsider.get(url, params=params)).status_code == 403
    finally:
        await outsider.aclose()
