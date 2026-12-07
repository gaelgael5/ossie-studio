"""Propriétaire d'un contrat : un objet de la cartographie (epic 7eb448d6, ticket
1ec36a9e) — rangé dans `contrat.yaml` sous « type/CLÉ », refusé s'il est mal formé ou
inexistant à l'enregistrement, gardé (pas effacé) si l'objet disparaît ensuite."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.space import Cartographie
from ossie_studio.contrats.format import Contract, ContractError, dump_contract, parse_contract
from ossie_studio.contrats.owner import resolve_owner
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_MANIFEST = "cle: CTR-A\nnom: A\nformat: openapi\n"
_APP = "cartographie/objets/application/app-01.yaml"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    built = await make_api_space(client, app, tmp_path)
    forge_edit(
        built,
        {
            "contrats/ventes.ctr-a.contrat.yaml": _MANIFEST,
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            _APP: "cle: APP-01\ntype: application\nnom: Portail client\n",
        },
    )
    return built


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats/CTR-A{rest}"


async def test_choisir_puis_retirer_le_proprietaire(space: ApiSpace) -> None:
    assert (await space.client.get(_url(space))).json()["owner"] is None
    saved = await space.client.put(
        _url(space, "/proprietaire"), json={"owner": "application/APP-01"}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["owner"] == "application/APP-01"
    listed = (await space.client.get(f"{space.base}/contrats")).json()["contracts"]
    assert listed[0]["owner"] == "application/APP-01"
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert "contrats/ventes.ctr-a.contrat.yaml" in {o["path"] for o in draft["objects"]}
    cleared = await space.client.put(_url(space, "/proprietaire"), json={"owner": None})
    assert cleared.json()["owner"] is None


@pytest.mark.parametrize(
    ("owner", "code"),
    [
        ("application/APP-99", "contract_owner_unknown"),
        ("APP-01", "contract_owner_invalid"),
        ("application/app-01", "contract_owner_invalid"),
        ("../x/APP-01", "contract_owner_invalid"),
    ],
)
async def test_proprietaire_refuse_avec_la_valeur(space: ApiSpace, owner: str, code: str) -> None:
    refused = await space.client.put(_url(space, "/proprietaire"), json={"owner": owner})
    assert refused.status_code == 422
    assert refused.json()["error"] == code
    assert refused.json()["error_args"]["detail"] == owner


async def test_objet_disparu_garde_dans_le_contrat(space: ApiSpace) -> None:
    forge_edit(
        space,
        {"contrats/ventes.ctr-a.contrat.yaml": _MANIFEST + "proprietaire: application/APP-77\n"},
    )
    detail = (await space.client.get(_url(space))).json()
    assert detail["owner"] == "application/APP-77"


def test_format_aller_retour_et_contrat_sans_proprietaire() -> None:
    contract = Contract(key="CTR-A", name="A", format="openapi", owner="application/APP-01")
    text = dump_contract(contract)
    assert yaml.safe_load(text)["proprietaire"] == "application/APP-01"
    assert parse_contract(text) == contract
    assert "proprietaire" not in yaml.safe_load(
        dump_contract(Contract("CTR-A", "A", "openapi", domain="ventes"))
    )
    assert parse_contract(_MANIFEST + "proprietaire: [1]\n").owner == ""


def test_resolve_owner_vide_retire() -> None:
    assert resolve_owner(Cartographie(types={}, objects={}), "  ") == ""
    with pytest.raises(ContractError) as unknown:
        resolve_owner(Cartographie(types={}, objects={}), "application/APP-01")
    assert unknown.value.code == "contract_owner_unknown"
