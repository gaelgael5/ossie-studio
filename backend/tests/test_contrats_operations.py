"""Opérations d'un contrat et références des relations Flux (ticket docflow 38b57b11)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ossie_studio.contrats.format import Contract, ContractVersion, dump_contract
from ossie_studio.contrats.operations import (
    ContractIndex,
    ContractRef,
    contract_operations,
    file_operations,
    flow_refs,
)
from ossie_studio.contrats.raw import RawContracts
from tests.raw_helpers import raw_copies, source_manifest
from tests.test_contracts_graphql_wsdl import _SDL, _WSDL11

_V1 = """openapi: 3.0.3
info: {title: Commandes, version: 1.0.0}
paths:
  /commandes:
    get: {responses: {'200': {description: ok}}}
    post: {responses: {'201': {description: ok}}}
"""
_V2 = """openapi: 3.0.3
info: {title: Commandes, version: 2.0.0}
paths:
  /commandes/{id}:
    delete: {responses: {'204': {description: ok}}}
"""


def test_operations_par_format() -> None:
    assert file_operations("openapi", "v1.yaml", _V1.encode()) == {
        "GET /commandes",
        "POST /commandes",
    }
    assert file_operations("graphql", "s.graphql", _SDL.encode()) == {
        "Query.commande",
        "Mutation.passer",
    }
    assert file_operations("wsdl", "c.wsdl", _WSDL11.encode()) == {"passer"}
    assert file_operations("openapi", "x.yaml", b"pas: [un contrat") == set()


def _space(tmp_path: Path) -> tuple[Path, Contract]:
    root = tmp_path / "espace"
    base = root / "contrats"
    base.mkdir(parents=True)
    (base / "ventes.ctr-commandes.v1.version.yaml").write_text(_V1, encoding="utf-8")
    (base / "ventes.ctr-commandes.v2.version.yaml").write_text(_V2, encoding="utf-8")
    contract = Contract(
        "CTR-COMMANDES",
        "Commandes",
        "openapi",
        (
            ContractVersion("v1", file="versions/v1.yaml"),
            ContractVersion("v2", file="versions/v2.yaml"),
        ),
        domain="ventes",
    )
    (base / "ventes.ctr-commandes.contrat.yaml").write_text(dump_contract(contract), "utf-8")
    return root, contract


def test_operations_de_toutes_les_versions(tmp_path: Path) -> None:
    root, contract = _space(tmp_path)
    assert contract_operations(root, None, contract) == [
        "DELETE /commandes/{id}",
        "GET /commandes",
        "POST /commandes",
    ]


def test_references_cassees(tmp_path: Path) -> None:
    root, _contract = _space(tmp_path)
    refs = flow_refs(
        [
            {"contrat": "CTR-COMMANDES", "operation": "POST /commandes"},
            {"contrat": "CTR-COMMANDES"},
            {"contrat": "CTR-COMMANDES", "operation": "PUT /commandes"},
            {"contrat": "CTR-INCONNU"},
            "pas une entrée",
        ]
    )
    assert refs[:2] == [
        ContractRef("CTR-COMMANDES", "POST /commandes"),
        ContractRef("CTR-COMMANDES"),
    ]
    broken = ContractIndex(root, None).broken(refs)
    assert [(b.contract, b.operation, b.code) for b in broken] == [
        ("CTR-COMMANDES", "PUT /commandes", "flow_operation_unknown"),
        ("CTR-INCONNU", "", "flow_contract_unknown"),
    ]
    # Retirer la seule version qui portait POST /commandes : la référence casse.
    (root / "contrats/ventes.ctr-commandes.v1.version.yaml").unlink()
    assert [b.operation for b in ContractIndex(root, None).broken(refs[:1])] == ["POST /commandes"]


def _raw_space(tmp_path: Path) -> Path:
    """Un contrat dont la v2 est marquée depuis raw (la source `depot`, en base)."""
    root, contract = _space(tmp_path)
    marked = Contract(
        contract.key,
        contract.name,
        contract.format,
        (contract.versions[0], ContractVersion("v2", source="depot", path="api/openapi.yaml")),
        domain="ventes",
    )
    (root / "contrats/ventes.ctr-commandes.v2.version.yaml").unlink()
    (root / "contrats/ventes.ctr-commandes.contrat.yaml").write_text(dump_contract(marked), "utf-8")
    for rel, content in source_manifest("depot").items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    return root


def test_operation_d_une_version_marquee_lue_en_base(tmp_path: Path) -> None:
    """Ticket fe9b62bd : l'opération citée par une relation Flux se vérifie sur le
    contenu en base de la version marquée depuis raw ; sans raw connu, elle n'est pas
    vérifiable et n'est donc pas signalée."""
    root = _raw_space(tmp_path)
    refs = [
        ContractRef("CTR-COMMANDES", "DELETE /commandes/{id}"),
        ContractRef("CTR-COMMANDES", "PUT /commandes"),
    ]
    raw = RawContracts.from_files({"depot": raw_copies({"api/openapi.yaml": ("openapi", _V2)})})
    assert [b.operation for b in ContractIndex(root, raw).broken(refs)] == ["PUT /commandes"]
    assert not (root / "sources/depot/raw").exists()
    # Raw inconnu ici : rien n'est signalé (inconnu n'est pas absent).
    assert ContractIndex(root, None).broken(refs) == []
    # Raw connu, objet absent de la base : la version n'apporte rien, l'opération casse.
    empty = RawContracts.from_files({"depot": {}})
    assert [b.operation for b in ContractIndex(root, empty).broken(refs)] == [
        "DELETE /commandes/{id}",
        "PUT /commandes",
    ]


# --- Opérations retenues par contenu (ticket cec00d29) ------------------------------


def _count_loads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    from ossie_studio.parsers import openapi

    calls = [0]
    original = openapi.load_document

    def counted(raw: bytes) -> dict[str, Any]:
        calls[0] += 1
        return original(raw)

    monkeypatch.setattr(openapi, "load_document", counted)
    return calls


def _unique(text: str, tag: str) -> str:
    """Le même contrat, d'un contenu propre au test (les opérations sont retenues par
    contenu pour tout le processus)."""
    return text.replace("title: Commandes", f"title: Commandes {tag}")


def test_fiche_relue_sans_reanalyser_les_versions_inchangees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 4 : la seconde lecture ne recharge aucune version ; une version remplacée
    (même nom, autre contenu) est recalculée."""
    root, contract = _space(tmp_path)
    base = root / "contrats"
    (base / "ventes.ctr-commandes.v1.version.yaml").write_text(_unique(_V1, "relue"), "utf-8")
    (base / "ventes.ctr-commandes.v2.version.yaml").write_text(_unique(_V2, "relue"), "utf-8")
    calls = _count_loads(monkeypatch)
    first = contract_operations(root, None, contract)
    assert calls[0] == 2
    assert contract_operations(root, None, contract) == first
    assert calls[0] == 2
    replaced = _unique(_V2, "relue").replace("delete:", "put:")
    (base / "ventes.ctr-commandes.v2.version.yaml").write_text(replaced, "utf-8")
    assert contract_operations(root, None, contract) == [
        "GET /commandes",
        "POST /commandes",
        "PUT /commandes/{id}",
    ]
    assert calls[0] == 3


def test_deux_brouillons_meme_nom_de_version_contenus_distincts(tmp_path: Path) -> None:
    """Critère 4 : retenu par contenu, jamais par nom — chacun voit ses opérations."""
    alice, contract = _space(tmp_path / "alice")
    bob, _ = _space(tmp_path / "bob")
    rel = "contrats/ventes.ctr-commandes.v2.version.yaml"
    (alice / rel).write_text(_unique(_V2, "brouillons"), "utf-8")
    (bob / rel).write_text(_unique(_V2, "brouillons").replace("delete:", "patch:"), "utf-8")
    assert "DELETE /commandes/{id}" in contract_operations(alice, None, contract)
    assert "PATCH /commandes/{id}" in contract_operations(bob, None, contract)
    assert "DELETE /commandes/{id}" not in contract_operations(bob, None, contract)
