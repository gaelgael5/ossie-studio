"""Ticket 8557af9d : un contrat qui pointe vers une source absente bloque la
publication ; « Migrer dans l'espace Contrats » le détache de la source. Le contenu
migré est celui de l'objet en base (ticket fe9b62bd) : aucun fichier raw dans la vue,
plus de tête publiée où le chercher."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.format import ContractError, read_contract
from ossie_studio.contrats.migrate import migrate_document, migrate_version
from ossie_studio.contrats.raw import RawContracts, raw_scope
from ossie_studio.contrats.rules import ContractSourceRule
from ossie_studio.sources.explorer import clear_caches
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, forge_read, make_api_space
from tests.test_contrats_expose import _OPENAPI

MANIFEST = (
    "cle: CTR-A\nnom: A\nformat: openapi\nversions:\n"
    "- version: v2\n  source: depot\n  chemin: api/v2/openapi.yaml\n"
    "documents:\n- cle: readme\n  sujet: README\n  source: depot\n  chemin: docs/README.md\n"
)


def _files() -> dict[str, str]:
    """La vue : le manifeste de la source et le contrat (raw est en base)."""
    return {**source_manifest("depot"), "contrats/ventes.ctr-a.contrat.yaml": MANIFEST}


def _raw_files() -> dict[str, str]:
    """Le raw de la source `depot` en base (chemins relatifs à raw/)."""
    files = raw_copies({"api/v2/openapi.yaml": ("openapi", _OPENAPI)})
    files["docs/docs/README.md"] = "# Dépôt\n"
    return files


def _raw() -> RawContracts:
    return RawContracts.from_files({"depot": _raw_files()})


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
    assert findings[0].path == "contrats/ventes.ctr-a.contrat.yaml"
    assert findings[0].args == {"contract": "CTR-A", "version": "v2", "source": "depot"}


_WRITTEN = (
    "domaine: Ventes\ncle: CTR-B\nnom: B\nformat: fichiers\nversions:\n"
    "- version: v1\n  contenu: fichiers/v1.yaml\n"
)


def test_version_ecrite_sans_source_aucun_constat(tmp_path: Path) -> None:
    """Bug 52d18d33 : une version écrite dans Ossie n'a pas de source ; elle n'est jamais
    « une source qui n'existe plus ». La version marquée depuis raw du contrat voisin,
    dont la source manque, bloque toujours ; en attente de publication, elle avertit."""
    root = _root(tmp_path)
    (root / "contrats/ventes.ctr-b.contrat.yaml").write_text(_WRITTEN, encoding="utf-8")
    assert _codes(root) == []
    shutil.rmtree(root / "sources/depot")
    assert [(f.args.get("contract"), f.message_code) for f in ContractSourceRule().check(root)] == [
        ("CTR-A", "contract_version_source_missing"),
        ("CTR-A", "contract_document_source_missing"),
    ]
    with raw_scope(RawContracts(pending=frozenset({"depot"}))):
        assert {(f.level, f.message_code) for f in ContractSourceRule().check(root)} == {
            ("warning", "source_pending_publication")
        }


def test_raw_disparu_source_presente_pas_bloquant(tmp_path: Path) -> None:
    """Objet absent de la base, source présente : la règle ne bloque pas (l'espace
    Contrats le signale seul)."""
    root = _root(tmp_path)
    with raw_scope(RawContracts()):
        assert _codes(root) == []


def test_migrer_puis_supprimer_la_source(tmp_path: Path) -> None:
    root = _root(tmp_path)
    raw = _raw()
    migrate_version(root, raw, "CTR-A", "v2")
    migrate_document(root, raw, "CTR-A", "readme")
    contract = read_contract(root, "CTR-A")
    assert contract is not None
    [version] = contract.versions
    assert (version.file, version.source) == ("versions/v2.yaml", "")
    assert (root / "contrats/ventes.ctr-a.v2.version.yaml").read_text(encoding="utf-8") == _OPENAPI
    assert (root / "contrats/ventes.ctr-a.readme.document.md").read_text(
        encoding="utf-8"
    ) == "# Dépôt\n"
    assert contract.documents[0].written
    shutil.rmtree(root / "sources/depot")
    assert _codes(root) == []


def test_source_retiree_de_la_vue_migree_depuis_la_base(tmp_path: Path) -> None:
    """Remplace « migrer avec le contenu publié » : raw n'est plus versionné, la source
    supprimée de la vue (pas encore publiée) garde son objet en base, d'où vient le
    contenu migré."""
    root = _root(tmp_path)
    shutil.rmtree(root / "sources/depot")
    raw = _raw()
    migrate_version(root, raw, "CTR-A", "v2")
    migrate_document(root, raw, "CTR-A", "readme")
    assert (root / "contrats/ventes.ctr-a.v2.version.yaml").read_text(encoding="utf-8") == _OPENAPI
    assert (root / "contrats/ventes.ctr-a.readme.document.md").read_text(
        encoding="utf-8"
    ) == "# Dépôt\n"
    assert _codes(root) == []


def test_refus_deja_deposee_ou_contenu_introuvable(tmp_path: Path) -> None:
    root = _root(tmp_path)
    migrate_version(root, _raw(), "CTR-A", "v2")
    with pytest.raises(ContractError) as twice:
        migrate_version(root, _raw(), "CTR-A", "v2")
    assert twice.value.code == "contract_migrate_not_raw"
    # L'objet n'est pas (ou plus) en base : rien à copier.
    with pytest.raises(ContractError) as gone:
        migrate_document(root, RawContracts(), "CTR-A", "readme")
    assert gone.value.code == "contract_migrate_content_missing"
    assert read_contract(root, "CTR-A").documents[0].source == "depot"  # type: ignore[union-attr]


# --- API ---------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, _files())
    await store_source_raw(app, space.space_id, "depot", _raw_files())
    return space


async def _contract_errors(space: ApiSpace) -> list[str]:
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    return [
        e["message_code"]
        for e in log["entries"]
        if e["rule"] == "contract_sources" and e["blocking"]
    ]


async def test_source_supprimee_bloque_migration_faite_avant(space: ApiSpace) -> None:
    """Ticket 1e5b3664 : supprimer la source retire son raw de la base tout de suite ;
    migrer après la suppression n'a plus rien à copier. La fenêtre de suppression migre
    donc d'abord (case cochée par défaut), depuis l'objet en base."""
    # Migré avant la suppression : le contenu vient de l'objet en base.
    migrated = await space.client.post(f"{space.base}/contrats/CTR-A/versions/v2/migrate")
    assert migrated.status_code == 200, migrated.text
    assert migrated.json()["versions"][0]["origin"] == "deposited"
    doc = await space.client.post(f"{space.base}/contrats/CTR-A/documents/readme/migrate")
    assert doc.status_code == 200, doc.text
    assert (await space.client.delete(f"{space.base}/sources/depot")).status_code == 204
    assert await _contract_errors(space) == []
    read = (await space.client.get(f"{space.base}/contrats/CTR-A/documents/readme")).json()
    assert (read["text"], read["origin"]) == ("# Dépôt\n", "written")
    assert forge_read(space, "contrats/ventes.ctr-a.v2.version.yaml") is None  # brouillon seul
    shown = (await space.client.get(f"{space.base}/contrats/CTR-A/versions/v2")).json()
    assert shown["text"] == _OPENAPI


async def test_source_supprimee_sans_migration_bloque(space: ApiSpace) -> None:
    """La source supprimée sans migration : la publication est bloquée, et la migration
    refusée faute de contenu (son raw a quitté la base avec elle, ticket 1e5b3664)."""
    assert (await space.client.delete(f"{space.base}/sources/depot")).status_code == 204
    assert sorted(await _contract_errors(space)) == [
        "contract_document_source_missing",
        "contract_version_source_missing",
    ]
    refused = await space.client.post(f"{space.base}/contrats/CTR-A/versions/v2/migrate")
    assert (refused.status_code, refused.json()["error"]) == (
        422,
        "contract_migrate_content_missing",
    )


async def test_migrer_avant_de_supprimer(space: ApiSpace) -> None:
    migrated = await space.client.post(f"{space.base}/contrats/CTR-A/versions/v2/migrate")
    assert migrated.status_code == 200, migrated.text
    again = await space.client.post(f"{space.base}/contrats/CTR-A/versions/v2/migrate")
    assert (again.status_code, again.json()["error"]) == (422, "contract_migrate_not_raw")


async def test_contenu_absent_de_la_base_refuse(app: FastAPI, space: ApiSpace) -> None:
    """Une recollecte n'a plus trouvé le markdown : la migration n'a rien à copier."""
    await store_source_raw(app, space.space_id, "depot", raw_copies({}))
    refused = await space.client.post(f"{space.base}/contrats/CTR-A/documents/readme/migrate")
    assert (refused.status_code, refused.json()["error"]) == (
        422,
        "contract_migrate_content_missing",
    )
