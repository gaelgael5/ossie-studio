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
from tests.test_definitions import _as

_MANIFEST = "cle: CTR-A\nnom: A\nformat: openapi\n"
_APP = "cartographie/objets/application/app-01.yaml"
# Depuis le ticket de0043eb, seul un objet d'un type « associable aux sources » est propriétaire.
_APP_TYPE = "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
_SOURCE_OWNER = "x-source-owner: true\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    built = await make_api_space(client, app, tmp_path)
    forge_edit(
        built,
        {
            "contrats/ventes.ctr-a.contrat.yaml": _MANIFEST,
            "cartographie/types/application.schema.yaml": _APP_TYPE + _SOURCE_OWNER,
            _APP: "cle: APP-01\ntype: application\nnom: Portail client\n",
            # Un objet d'un type non associable : refusé comme propriétaire.
            "cartographie/types/donnee.schema.yaml": (
                "title: Donnée\nx-archimate: DataObject\ntype: object\n"
            ),
            "cartographie/objets/donnee/liv-01.yaml": "cle: LIV-01\ntype: donnee\nnom: Livre\n",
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
        ("donnee/LIV-01", "contract_owner_type_not_allowed"),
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


async def test_proprietaire_d_un_type_decoche_garde_et_non_rechoisi(space: ApiSpace) -> None:
    """Ticket de0043eb, critère 3 : un propriétaire posé quand son type était associable reste
    dans `contrat.yaml` une fois la case décochée (la page le signale) ; le choisir de nouveau
    est refusé, comme un type qui ne l'a jamais été."""
    saved = await space.client.put(
        _url(space, "/proprietaire"), json={"owner": "application/APP-01"}
    )
    assert saved.status_code == 200, saved.text
    forge_edit(space, {"cartographie/types/application.schema.yaml": _APP_TYPE})
    assert (await space.client.get(_url(space))).json()["owner"] == "application/APP-01"
    again = await space.client.put(
        _url(space, "/proprietaire"), json={"owner": "application/APP-01"}
    )
    assert (again.status_code, again.json()["error"]) == (422, "contract_owner_type_not_allowed")


def test_resolve_owner_vide_retire() -> None:
    assert resolve_owner(Cartographie(types={}, objects={}), "  ") == ""
    with pytest.raises(ContractError) as unknown:
        resolve_owner(Cartographie(types={}, objects={}), "application/APP-01")
    assert unknown.value.code == "contract_owner_unknown"


# --- On ne choisit que ce qu'on peut lire (ticket 518727da) ---------------------------------


async def test_sans_lire_la_cartographie_le_proprietaire_ne_se_choisit_pas(
    app: FastAPI, space: ApiSpace
) -> None:
    """Le refus est le même que l'objet existe ou non. Renvoyer le propriétaire déjà en
    place n'est pas un choix ; le retirer reste permis."""
    writer = await _as(app, "ana@example.org", ["spaces:read", "contrats:read", "contrats:write"])
    try:
        for owner in ("application/APP-01", "application/APP-99", "APP-01"):
            refused = await writer.put(_url(space, "/proprietaire"), json={"owner": owner})
            assert (refused.status_code, refused.json()) == (
                403,
                {"error": "forbidden", "error_args": {}},
            ), owner
        assert (await writer.get(f"{space.base}/draft")).json()["count"] == 0

        # Un propriétaire publié, dont l'objet a disparu depuis.
        forge_edit(
            space,
            {
                "contrats/ventes.ctr-a.contrat.yaml": (
                    _MANIFEST + "proprietaire: application/APP-77\n"
                )
            },
        )
        same = await writer.put(_url(space, "/proprietaire"), json={"owner": "application/APP-77"})
        assert same.status_code == 200, same.text
        assert same.json()["owner"] == "application/APP-77"
        changed = await writer.put(
            _url(space, "/proprietaire"), json={"owner": "application/APP-01"}
        )
        assert (changed.status_code, changed.json()["error"]) == (403, "forbidden")
        cleared = await writer.put(_url(space, "/proprietaire"), json={"owner": None})
        assert cleared.status_code == 200 and cleared.json()["owner"] is None
    finally:
        await writer.aclose()
    # Qui lit la cartographie garde les réponses d'avant, y compris pour l'objet disparu.
    unknown = await space.client.put(
        _url(space, "/proprietaire"), json={"owner": "application/APP-77"}
    )
    assert (unknown.status_code, unknown.json()["error"]) == (422, "contract_owner_unknown")


# --- contrats d'un propriétaire : onglet « Références » de la fiche (Gael, 15/12/2026) ------


async def test_contrats_d_un_proprietaire_tries_par_nom(space: ApiSpace, app: FastAPI) -> None:
    """Seuls les contrats dont l'objet est le propriétaire, triés par nom ; un objet sans
    contrat en rend aucun ; il faut `contrats:read`."""
    forge_edit(
        space,
        {
            "contrats/ventes.ctr-a.contrat.yaml": _MANIFEST + "proprietaire: application/APP-01\n",
            "contrats/catalogue.ctr-b.contrat.yaml": (
                "cle: CTR-B\nnom: Fiches des auteurs\nformat: graphql\n"
                "proprietaire: application/APP-01\n"
            ),
            "contrats/catalogue.ctr-c.contrat.yaml": (
                "cle: CTR-C\nnom: Autre\nformat: wsdl\nproprietaire: application/APP-02\n"
            ),
            "contrats/catalogue.yaml": "libelle: Catalogue des livres\n",
        },
    )
    url = f"{space.base}/contrats/proprietaire"
    owned = await space.client.get(url, params={"ref": "application/APP-01"})
    assert owned.status_code == 200, owned.text
    assert owned.json()["contracts"] == [
        {
            "key": "CTR-A",
            "name": "A",
            "format": "openapi",
            "domain": "ventes",
            "domain_label": "ventes",
        },
        {
            "key": "CTR-B",
            "name": "Fiches des auteurs",
            "format": "graphql",
            "domain": "catalogue",
            "domain_label": "Catalogue des livres",
        },
    ]
    for ref in ("application/APP-99", "APP-01", ""):
        none = await space.client.get(url, params={"ref": ref})
        assert none.json()["contracts"] == [], ref
    assert (await space.client.get(url)).status_code == 422
    outsider = await _as(app, "bob@example.org", ["spaces:read", "cartographie:read"])
    try:
        refused = await outsider.get(url, params={"ref": "application/APP-01"})
        assert refused.status_code == 403
    finally:
        await outsider.aclose()
