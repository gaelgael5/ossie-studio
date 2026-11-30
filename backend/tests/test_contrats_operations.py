"""Opérations d'un contrat et références des relations Flux (ticket docflow 38b57b11)."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.contrats.format import Contract, ContractVersion, dump_contract
from ossie_studio.contrats.operations import (
    ContractIndex,
    ContractRef,
    contract_operations,
    file_operations,
    flow_refs,
)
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
    base = root / "contrats/ctr-commandes"
    (base / "versions").mkdir(parents=True)
    (base / "versions/v1.yaml").write_text(_V1, encoding="utf-8")
    (base / "versions/v2.yaml").write_text(_V2, encoding="utf-8")
    contract = Contract(
        "CTR-COMMANDES",
        "Commandes",
        "openapi",
        (
            ContractVersion("v1", file="versions/v1.yaml"),
            ContractVersion("v2", file="versions/v2.yaml"),
        ),
    )
    (base / "contrat.yaml").write_text(dump_contract(contract), encoding="utf-8")
    return root, contract


def test_operations_de_toutes_les_versions(tmp_path: Path) -> None:
    root, contract = _space(tmp_path)
    assert contract_operations(root, contract) == [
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
    broken = ContractIndex(root).broken(refs)
    assert [(b.contract, b.operation, b.code) for b in broken] == [
        ("CTR-COMMANDES", "PUT /commandes", "flow_operation_unknown"),
        ("CTR-INCONNU", "", "flow_contract_unknown"),
    ]
    # Retirer la seule version qui portait POST /commandes : la référence casse.
    (root / "contrats/ctr-commandes/versions/v1.yaml").unlink()
    assert [b.operation for b in ContractIndex(root).broken(refs[:1])] == ["POST /commandes"]
