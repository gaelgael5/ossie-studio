"""Exposer un contrat reconstruit depuis le code (ticket docflow a3007ecb).

Gael, 15/12/2026 : « les rendre exposables » ; la version exposée « suit, et bloque si
disparu ». Le contrat reconstruit est désigné par son nom de fichier dans raw
(`<clé de la classe>.code.openapi.yaml`), sans index de copies. Exemples inventés :
une boutique en ligne et son contrôleur `OrdersController`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.format import (
    Contract,
    expose_version,
    exposures,
    raw_contract_format,
    read_contract,
    suggest_exposed_name,
)
from ossie_studio.contrats.raw import RawContracts, raw_scope
from ossie_studio.contrats.rules import ContractSourceRule
from ossie_studio.sources.explorer import clear_caches
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_CODE = "orders-controller.code.openapi.yaml"
_BUILT = (
    "openapi: 3.1.0\ninfo:\n  title: OrdersController\n  version: ''\n"
    "paths:\n  /orders:\n    get:\n      operationId: listOrders\n"
)
_REBUILT = (
    "openapi: 3.1.0\ninfo:\n  title: OrdersController\n  version: ''\n"
    "paths:\n  /orders/{id}:\n    get:\n      operationId: getOrder\n"
)
_FOUND = "openapi: 3.0.3\ninfo:\n  title: API Catalogue\n  version: 1.2.0\npaths: {}\n"


def _raw_files(code: str | None = _BUILT) -> dict[str, str]:
    """Le raw de la source `boutique` : un contrat trouvé et un contrat reconstruit."""
    files = raw_copies({"api/catalog.yaml": ("openapi", _FOUND)}, versions={})
    if code is not None:
        files[_CODE] = code
    return files


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "espace"
    for rel, content in source_manifest("boutique").items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    return root


def test_contrat_reconstruit_expose_comme_version(tmp_path: Path) -> None:
    root = _root(tmp_path)
    raw = RawContracts.from_files({"boutique": _raw_files()})
    assert raw_contract_format(root, raw, "boutique", _CODE) == "openapi"
    contract = Contract("CTR-COMMANDES", "Commandes", "openapi", domain="ventes")
    # Rien de déclaré par le code : la version suivante, comme un contrat trouvé sans version.
    assert suggest_exposed_name(root, raw, contract, "boutique", _CODE) == "v1"
    expose_version(root, raw, contract, "v1", "boutique", _CODE)
    written = read_contract(root, "CTR-COMMANDES")
    assert written is not None
    assert (written.versions[0].source, written.versions[0].path) == ("boutique", _CODE)
    assert [(e.path, e.kind) for e in exposures(root, "boutique")] == [(_CODE, "version")]


def test_contrat_reconstruit_lit_ses_operations(tmp_path: Path) -> None:
    raw = RawContracts.from_files({"boutique": _raw_files()})
    assert raw.operations("boutique", _CODE) is not None


def test_contrat_reconstruit_disparu_bloque_la_publication(tmp_path: Path) -> None:
    root = _root(tmp_path)
    raw = RawContracts.from_files({"boutique": _raw_files()})
    contract = Contract("CTR-COMMANDES", "Commandes", "openapi", domain="ventes")
    expose_version(root, raw, contract, "v1", "boutique", _CODE)
    with raw_scope(raw):
        assert ContractSourceRule().check(root) == []
    with raw_scope(RawContracts.from_files({"boutique": _raw_files(code=None)})):
        [finding] = ContractSourceRule().check(root)
    assert (finding.level, finding.message_code) == ("error", "contract_version_raw_missing")
    assert finding.args == {
        "contract": "CTR-COMMANDES",
        "version": "v1",
        "source": "boutique",
        "path": _CODE,
    }
    # Raw hors de portée : inconnu, jamais « disparu ».
    assert ContractSourceRule().check(root) == []


def test_contrat_trouve_disparu_reste_non_bloquant(tmp_path: Path) -> None:
    """Les contrats trouvés gardent leur comportement : copie disparue, aucun constat."""
    root = _root(tmp_path)
    raw = RawContracts.from_files({"boutique": _raw_files()})
    contract = Contract("CTR-CATALOGUE", "Catalogue", "openapi", domain="ventes")
    expose_version(root, raw, contract, "v1", "boutique", "api/catalog.yaml")
    with raw_scope(RawContracts()):
        assert ContractSourceRule().check(root) == []


# --- API ---------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, dict(source_manifest("boutique")))
    await store_source_raw(app, space.space_id, "boutique", _raw_files())
    return space


async def _blocking(space: ApiSpace) -> list[tuple[str, dict[str, object]]]:
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    return [
        (e["message_code"], e["args"])
        for e in log["entries"]
        if e["rule"] == "contract_sources" and e["blocking"]
    ]


async def test_exposer_suivre_puis_disparaitre(app: FastAPI, space: ApiSpace) -> None:
    base = f"{space.base}/contrats"
    exposed = await space.client.post(
        f"{base}/exposer",
        json={
            "key": "CTR-COMMANDES",
            "name": "Commandes",
            "create": True,
            "domain": "ventes",
            "version": "v1",
            "source": "boutique",
            "path": _CODE,
        },
    )
    assert exposed.status_code == 201, exposed.text
    [version] = exposed.json()["versions"]
    assert (version["origin"], version["available"]) == ("raw", True)
    shown = (await space.client.get(f"{base}/CTR-COMMANDES/versions/v1")).json()
    assert shown["text"] == _BUILT
    assert await _blocking(space) == []

    # Une collecte qui réécrit le contrat reconstruit : la version le suit.
    await store_source_raw(app, space.space_id, "boutique", _raw_files(code=_REBUILT))
    shown = (await space.client.get(f"{base}/CTR-COMMANDES/versions/v1")).json()
    assert shown["text"] == _REBUILT

    # La classe a quitté le code : la publication est bloquée.
    await store_source_raw(app, space.space_id, "boutique", _raw_files(code=None))
    [(code, args)] = await _blocking(space)
    assert code == "contract_version_raw_missing"
    assert (args["contract"], args["version"], args["path"]) == ("CTR-COMMANDES", "v1", _CODE)

    # Une collecte qui le reconstruit lève l'erreur.
    await store_source_raw(app, space.space_id, "boutique", _raw_files())
    assert await _blocking(space) == []
