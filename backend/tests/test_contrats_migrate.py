"""Ticket 8557af9d : un contrat qui pointe vers une source absente bloque la
publication ; « Migrer dans l'espace Contrats » le détache de la source."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.format import ContractError, read_contract
from ossie_studio.contrats.migrate import migrate_document, migrate_version, version_content
from ossie_studio.contrats.rules import ContractSourceRule
from ossie_studio.sources.explorer import clear_caches
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_expose import _OPENAPI, _raw_files

MANIFEST = (
    "cle: CTR-A\nnom: A\nformat: openapi\nversions:\n"
    "- version: v2\n  source: depot\n  chemin: api/v2/openapi.yaml\n"
    "documents:\n- cle: readme\n  sujet: README\n  source: depot\n  chemin: docs/README.md\n"
)


def _files() -> dict[str, str]:
    files = _raw_files("depot", {"api/v2/openapi.yaml": ("openapi", _OPENAPI)})
    files["sources/depot/raw/docs/docs/README.md"] = "# Dépôt\n"
    files["contrats/ctr-a/contrat.yaml"] = MANIFEST
    return files


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "espace"
    for rel, content in _files().items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    return root


def _codes(root: Path) -> list[tuple[str, str, str]]:
    return [(f.level, f.message_code, f.path) for f in ContractSourceRule().check(root)]


def test_source_presente_aucun_constat(tmp_path: Path) -> None:
    assert _codes(_root(tmp_path)) == []


def test_source_absente_erreur_par_version_et_document(tmp_path: Path) -> None:
    root = _root(tmp_path)
    shutil.rmtree(root / "sources/depot")
    findings = ContractSourceRule().check(root)
    assert [(f.level, f.message_code) for f in findings] == [
        ("error", "contract_version_source_missing"),
        ("error", "contract_document_source_missing"),
    ]
    assert findings[0].path == "contrats/ctr-a/contrat.yaml"
    assert findings[0].args == {"contract": "CTR-A", "version": "v2", "source": "depot"}


def test_raw_disparu_source_presente_pas_bloquant(tmp_path: Path) -> None:
    root = _root(tmp_path)
    shutil.rmtree(root / "sources/depot/raw")
    assert _codes(root) == []


def test_migrer_puis_supprimer_la_source(tmp_path: Path) -> None:
    root = _root(tmp_path)
    migrate_version(root, "CTR-A", "v2")
    migrate_document(root, "CTR-A", "readme")
    contract = read_contract(root, "CTR-A")
    assert contract is not None
    [version] = contract.versions
    assert (version.file, version.source) == ("versions/v2.yaml", "")
    assert (root / "contrats/ctr-a/versions/v2.yaml").read_text(encoding="utf-8") == _OPENAPI
    assert (root / "contrats/ctr-a/documents/readme.md").read_text(encoding="utf-8") == "# Dépôt\n"
    assert contract.documents[0].written
    shutil.rmtree(root / "sources/depot")
    assert _codes(root) == []


def test_migrer_avec_le_contenu_publie(tmp_path: Path) -> None:
    published = _root(tmp_path / "publie")
    root = _root(tmp_path)
    contract = read_contract(root, "CTR-A")
    assert contract is not None
    fallback = version_content(published, contract, contract.versions[0])
    shutil.rmtree(root / "sources/depot")
    migrate_version(root, "CTR-A", "v2", fallback)
    assert (root / "contrats/ctr-a/versions/v2.yaml").read_text(encoding="utf-8") == _OPENAPI


def test_refus_deja_deposee_ou_contenu_introuvable(tmp_path: Path) -> None:
    root = _root(tmp_path)
    migrate_version(root, "CTR-A", "v2")
    with pytest.raises(ContractError) as twice:
        migrate_version(root, "CTR-A", "v2")
    assert twice.value.code == "contract_migrate_not_raw"
    shutil.rmtree(root / "sources/depot")
    with pytest.raises(ContractError) as gone:
        migrate_document(root, "CTR-A", "readme")
    assert gone.value.code == "contract_migrate_content_missing"


# --- API ---------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, _files())
    return space


async def _contract_errors(space: ApiSpace) -> list[str]:
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    return [
        e["message_code"]
        for e in log["entries"]
        if e["rule"] == "contract_sources" and e["blocking"]
    ]


async def test_source_supprimee_bloque_puis_migree_depuis_la_tete_publiee(space: ApiSpace) -> None:
    assert (await space.client.delete(f"{space.base}/sources/depot")).status_code == 204
    assert sorted(await _contract_errors(space)) == [
        "contract_document_source_missing",
        "contract_version_source_missing",
    ]
    # La source n'est plus dans la vue : le contenu vient de la tête publiée.
    migrated = await space.client.post(f"{space.base}/contrats/CTR-A/versions/v2/migrate")
    assert migrated.status_code == 200, migrated.text
    assert migrated.json()["versions"][0]["origin"] == "deposited"
    doc = await space.client.post(f"{space.base}/contrats/CTR-A/documents/readme/migrate")
    assert doc.status_code == 200, doc.text
    assert await _contract_errors(space) == []
    read = (await space.client.get(f"{space.base}/contrats/CTR-A/documents/readme")).json()
    assert (read["text"], read["origin"]) == ("# Dépôt\n", "written")


async def test_migrer_avant_de_supprimer(space: ApiSpace) -> None:
    migrated = await space.client.post(f"{space.base}/contrats/CTR-A/versions/v2/migrate")
    assert migrated.status_code == 200, migrated.text
    again = await space.client.post(f"{space.base}/contrats/CTR-A/versions/v2/migrate")
    assert (again.status_code, again.json()["error"]) == (422, "contract_migrate_not_raw")
