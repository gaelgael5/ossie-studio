"""Tags gouvernés d'un contrat (epic 7eb448d6, ticket c4377242) : posés depuis le
vocabulaire de la Gouvernance, rangés dans `contrat.yaml`, signalés s'ils quittent le
vocabulaire ; et, en lecture, ceux que les règles posent sur le fichier raw des versions."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.format import Contract, ContractVersion, dump_contract, parse_contract
from ossie_studio.contrats.tags import inherited_tags
from ossie_studio.sources.explorer import ExplorerObject, ObjectTag, SourceEntries
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_MANIFEST = "cle: CTR-A\nnom: A\nformat: openapi\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    built = await make_api_space(client, app, tmp_path)
    forge_edit(
        built,
        {
            "contrats/ventes.ctr-a.contrat.yaml": _MANIFEST,
            "governance/tags/donnees/personnelles.yaml": "id: donnees/personnelles\n",
            "governance/tags/technique/api.yaml": "id: technique/api\n",
        },
    )
    return built


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats/CTR-A{rest}"


async def _in_draft(space: ApiSpace) -> bool:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return "contrats/ventes.ctr-a.contrat.yaml" in {o["path"] for o in draft["objects"]}


async def test_poser_et_retirer_des_tags(space: ApiSpace) -> None:
    detail = (await space.client.get(_url(space))).json()
    assert detail["tags"] == []
    assert detail["tag_vocabulary"] == ["donnees/personnelles", "technique/api"]
    saved = await space.client.put(
        _url(space, "/tags"), json={"tags": ["Donnees/Personnelles", "donnees/personnelles"]}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["tags"] == [{"tag": "donnees/personnelles", "known": True}]
    assert await _in_draft(space)
    listed = (await space.client.get(f"{space.base}/contrats")).json()["contracts"]
    assert listed[0]["tags"] == ["donnees/personnelles"]
    # Retirés : la clé disparaît du manifeste (pas de liste vide).
    cleared = await space.client.put(_url(space, "/tags"), json={"tags": []})
    assert cleared.json()["tags"] == []


@pytest.mark.parametrize(
    ("tag", "code", "detail"),
    [
        ("inconnu/tag", "contract_tag_unknown", "inconnu/tag"),
        ("pas un tag", "contract_tag_invalid", "pas un tag"),
    ],
)
async def test_tag_refuse_avec_la_valeur(space: ApiSpace, tag: str, code: str, detail: str) -> None:
    refused = await space.client.put(_url(space, "/tags"), json={"tags": [tag]})
    assert refused.status_code == 422
    assert refused.json()["error"] == code
    assert refused.json()["error_args"]["detail"] == detail


async def test_tag_sorti_du_vocabulaire_signale_pas_supprime(space: ApiSpace) -> None:
    forge_edit(space, {"contrats/ventes.ctr-a.contrat.yaml": _MANIFEST + "tags:\n- ancien/tag\n"})
    detail = (await space.client.get(_url(space))).json()
    assert detail["tags"] == [{"tag": "ancien/tag", "known": False}]


async def test_tags_herites_sans_version_raw(space: ApiSpace) -> None:
    response = await space.client.get(_url(space, "/tags-herites"))
    assert response.status_code == 200, response.text
    assert response.json() == {"tags": []}


async def test_contrat_introuvable(space: ApiSpace) -> None:
    missing = await space.client.put(f"{space.base}/contrats/CTR-X/tags", json={"tags": []})
    assert missing.status_code == 404


def test_format_tags_aller_retour_et_contrat_d_avant() -> None:
    contract = Contract(key="CTR-A", name="A", format="openapi", tags=("technique/api",))
    text = dump_contract(contract)
    assert yaml.safe_load(text)["tags"] == ["technique/api"]
    assert parse_contract(text) == contract
    assert "tags" not in yaml.safe_load(
        dump_contract(Contract("CTR-A", "A", "openapi", domain="ventes"))
    )
    # Une clé mal formée ne rend pas le contrat illisible.
    assert parse_contract(_MANIFEST + "tags: oui\n").tags == ()


def _obj(origin: str, *tags: str, file: str = "x.schema.yaml") -> ExplorerObject:
    return ExplorerObject(
        file=file,
        title=file,
        kind="class",
        fields=0,
        origin=origin,
        parser="openapi",
        badges=(),
        excluded_by="",
        tags=tuple(ObjectTag(tag=t, rule="r", rule_name="R") for t in tags),
    )


def _entries(slug: str, *objects: ExplorerObject) -> SourceEntries:
    return SourceEntries(
        slug=slug, label=slug, type="", database="", collected=True,
        objects=list(objects), documents=[],
    )  # fmt: skip


def test_tags_herites_des_objets_du_fichier_de_chaque_version() -> None:
    contract = Contract(
        key="CTR-A",
        name="A",
        format="openapi",
        versions=(
            ContractVersion(name="v1", source="depot", path="api/a.yaml"),
            ContractVersion(name="v2", source="depot", path="api/b.yaml"),
            ContractVersion(name="v3", file="versions/v3.yaml"),
        ),
        domain="ventes",
    )
    sources = {
        "depot": _entries(
            "depot",
            _obj("api/a.yaml", "technique/api", "donnees/contact", file="a1.schema.yaml"),
            _obj("api/a.yaml", "technique/api", file="a2.schema.yaml"),
            _obj("api/b.yaml", "technique/api", file="b.schema.yaml"),
            _obj("api/autre.yaml", "hors/contrat", file="c.schema.yaml"),
        )
    }
    assert inherited_tags(contract, sources) == [
        {"tag": "donnees/contact", "versions": ["v1"]},
        {"tag": "technique/api", "versions": ["v1", "v2"]},
    ]
    # Source absente de la vue : rien, sans erreur.
    assert inherited_tags(contract, {}) == []
