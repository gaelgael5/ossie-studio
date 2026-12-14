"""Page « Curation » : assets retenus de toutes les sources, et leurs descriptions."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.curation_assets import read_assets
from ossie_studio.sources.explorer import clear_caches
from tests.linked_assets import (
    LEAK_MARK,
    LEAK_NAME,
    LEAK_SOURCE,
    LINK_FORMS,
    PLAIN_NAME,
    PLAIN_SOURCE,
    has_plain,
    linked_assets,
)
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_raw_explorer import _git_files


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _files() -> dict[str, str]:
    files = _git_files()
    files["sources/app/raw/order.schema.yaml"] = dump_schema(
        {
            "$id": "order.schema.yaml",
            "title": "Order",
            "type": "object",
            "x-kind": "class",
            "required": ["customer"],
            "properties": {
                "id": {"type": "string", "format": "uuid"},
                "numero": {"type": "string", "maxLength": 20},
                "customer": {"$ref": "customer.schema.yaml"},
                "lines": {"type": "array", "items": {"type": "string"}},
            },
        }
    )
    return files


async def test_seuls_les_assets_retenus_avec_compteurs_et_proprietes(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    api = f"{sp.base}/curation-assets"
    empty = await sp.client.get(api)
    assert empty.status_code == 200, empty.text
    # Les niveaux de certification proposés (ticket bee7bfb1) : aucun ici.
    assert empty.json() == {"sources": [], "assets": [], "schemes": [], "certifications": []}

    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(
        f"{cur}/retain", json={"path": "order.schema.yaml", "fields": ["id", "numero", "customer"]}
    )
    assert r.status_code == 200, r.text
    r = await sp.client.put(
        f"{cur}/enrich",
        json={
            "path": "order.schema.yaml",
            "fields": {
                "numero": {"business_name": "numeroCommande"},
                "id": {"description": "Identifiant.\n\n```mermaid\ngraph TD; A-->B\n```"},
            },
        },
    )
    assert r.status_code == 200, r.text

    listing = (await sp.client.get(api)).json()
    assert [s["slug"] for s in listing["sources"]] == ["app"]
    assert [a["path"] for a in listing["assets"]] == ["order.schema.yaml"]
    order = listing["assets"][0]
    assert order["title"] == "Order"
    assert order["property_count"] == 3 and order["raw_fields"] == 4
    assert order["undescribed"] == 2 and order["described"] is False
    assert order["origin"] == "src/Domain/Order.cs" and order["orphan"] is False
    assert order["property_names"] == ["customer", "id", "numero", "numeroCommande"]

    detail = await sp.client.get(
        f"{api}/asset", params={"source": "app", "path": "order.schema.yaml"}
    )
    assert detail.status_code == 200, detail.text
    props = {p["name"]: p for p in detail.json()["properties"]}
    assert props["id"]["type"] == "string" and props["id"]["format"] == "uuid"
    assert props["id"]["description"].startswith("Identifiant.")
    assert props["numero"]["business_name"] == "numeroCommande"
    assert props["numero"]["max_length"] == 20
    ref = props["customer"]["ref"]
    assert ref["path"] == "customer.schema.yaml" and ref["title"] == "Customer"
    assert ref["retained"] is False

    # La cible retenue devient un lien vers son asset.
    await sp.client.post(f"{cur}/retain", json={"path": "customer.schema.yaml", "fields": None})
    detail = await sp.client.get(
        f"{api}/asset", params={"source": "app", "path": "order.schema.yaml"}
    )
    props = {p["name"]: p for p in detail.json()["properties"]}
    assert props["customer"]["ref"]["retained"] is True


async def test_enrichir_une_seule_cle_ne_touche_pas_les_autres(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    cur = f"{sp.base}/sources/app/curation"
    await sp.client.post(f"{cur}/retain", json={"path": "order.schema.yaml", "fields": None})
    await sp.client.put(
        f"{cur}/enrich",
        json={"path": "order.schema.yaml", "obj": {"business_name": "Commande", "tags": ["pii"]}},
    )
    await sp.client.put(
        f"{cur}/enrich", json={"path": "order.schema.yaml", "obj": {"description": "Une commande."}}
    )
    detail = await sp.client.get(
        f"{sp.base}/curation-assets/asset", params={"source": "app", "path": "order.schema.yaml"}
    )
    body = detail.json()
    assert body["business_name"] == "Commande"
    assert body["description"] == "Une commande."
    assert body["described"] is True


async def test_asset_absent_et_historique(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    api = f"{sp.base}/curation-assets"
    r = await sp.client.get(f"{api}/asset", params={"source": "app", "path": "order.schema.yaml"})
    assert r.status_code == 404
    assert "asset_not_retained" in r.text
    r = await sp.client.get(f"{api}/asset", params={"source": "../x", "path": "order.schema.yaml"})
    assert r.status_code == 404
    h = await sp.client.get(
        f"{api}/asset/history", params={"source": "app", "path": "order.schema.yaml"}
    )
    assert h.status_code == 200, h.text
    assert h.json() == {"commits": []}


_SCHEME = """id: classification
name: Classification
is_primary: true
multi_value: false
display_order: 0
levels:
  - {id: l1, name: Interne, rank: 1}
  - {id: l2, name: Confidentiel, rank: 2}
  - {id: l3, name: Restreint, rank: 3}
"""


async def test_classer_un_asset_et_ses_champs(sp: ApiSpace) -> None:
    # Ticket 5e8680d7 : classification déclarée / dérivée, écart, refus, invalides.
    await forge_collect(
        sp.app, sp, {**_files(), "governance/classifications/classification.yaml": _SCHEME}
    )
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(f"{cur}/retain", json={"path": "order.schema.yaml"})
    assert r.status_code == 200, r.text
    r = await sp.client.put(
        f"{cur}/classify",
        json={
            "path": "order.schema.yaml",
            "fields": {
                "numero": {"classification": ["Restreint"]},
                "id": {"classification": ["Interne"]},
            },
        },
    )
    assert r.status_code == 200, r.text
    asset_url = f"{sp.base}/curation-assets/asset"
    params = {"source": "app", "path": "order.schema.yaml"}
    gov = (await sp.client.get(asset_url, params=params)).json()["governance"]
    [obj] = gov["object"]
    assert (obj["values"], obj["declared"], obj["extra"]) == (["Restreint"], False, 1)
    fields = {f["name"]: f["values"] for f in gov["fields"]}
    assert fields["numero"] == {"classification": ["Restreint"]} and fields["lines"] == {}

    # Déclarer moins sensible qu'un champ : la déclaration l'emporte, l'écart est signalé.
    r = await sp.client.put(
        f"{cur}/classify",
        json={"path": "order.schema.yaml", "obj": {"classification": ["Interne"]}},
    )
    assert r.status_code == 200, r.text
    detail = (await sp.client.get(asset_url, params=params)).json()
    [obj] = detail["governance"]["object"]
    assert obj["values"] == ["Interne"] and obj["declared"] is True
    assert obj["gap"] == {"field": "numero", "level": "Restreint"}
    assert [(b["values"], b["declared"]) for b in detail["classification"]] == [(["Interne"], True)]
    listing = (await sp.client.get(f"{sp.base}/curation-assets")).json()
    assert "classification/Restreint" in listing["assets"][0]["class_levels"]
    assert [s["id"] for s in listing["schemes"]] == ["classification"]

    # Niveau inconnu : refusé, rien n'est écrit.
    r = await sp.client.put(
        f"{cur}/classify",
        json={"path": "order.schema.yaml", "obj": {"classification": ["Secret"]}},
    )
    assert r.status_code == 400 and r.json()["error"] == "classification_unknown_level"
    r = await sp.client.put(
        f"{cur}/classify",
        json={"path": "order.schema.yaml", "obj": {"classification": ["Interne", "Restreint"]}},
    )
    assert r.status_code == 400 and r.json()["error"] == "classification_not_single"

    # La source porte le niveau de ses assets.
    sources = (await sp.client.get(f"{sp.base}/sources")).json()["sources"]
    app_source = next(s for s in sources if s["slug"] == "app")
    assert app_source["classification"] == [{"scheme": "classification", "values": ["Interne"]}]

    # Aucune valeur invalide tant que les niveaux existent.
    invalid = await sp.client.get(f"{sp.base}/governance/classifications/invalid-values")
    assert invalid.status_code == 200, invalid.text
    assert invalid.json() == {"values": []}


async def test_description_de_la_source_reprise_sans_etre_recopiee(sp: ApiSpace) -> None:
    # Bug f578d601 : un objet documenté par sa source (commentaire SQL de
    # DIM_CUSTOMER) était présenté comme non décrit une fois retenu.
    files = _files()
    files["sources/app/raw/dim_customer.schema.yaml"] = dump_schema(
        {
            "$id": "dim_customer.schema.yaml",
            "title": "DIM_CUSTOMER",
            "type": "object",
            "x-kind": "view",
            "description": "Clients de la boutique.",
            "properties": {
                "SIGNUPDATE": {
                    "type": "string",
                    "description": "Date when the customer signed up",
                },
                "NICKNAME": {"type": "string"},
            },
        }
    )
    await forge_collect(sp.app, sp, files)
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(
        f"{cur}/retain", json={"path": "dim_customer.schema.yaml", "fields": None}
    )
    assert r.status_code == 200, r.text
    api = f"{sp.base}/curation-assets"
    customer = next(
        a for a in (await sp.client.get(api)).json()["assets"] if a["title"] == "DIM_CUSTOMER"
    )
    assert customer["described"] is True
    assert customer["undescribed"] == 1  # NICKNAME seul
    detail = (
        await sp.client.get(
            f"{api}/asset", params={"source": "app", "path": "dim_customer.schema.yaml"}
        )
    ).json()
    assert detail["description"] == "" and detail["source_description"] == "Clients de la boutique."
    props = {p["name"]: p for p in detail["properties"]}
    assert props["SIGNUPDATE"]["description"] == ""
    assert props["SIGNUPDATE"]["source_description"] == "Date when the customer signed up"
    # Rédiger une description la fait prévaloir, sans effacer celle de la source.
    r = await sp.client.put(
        f"{cur}/enrich",
        json={
            "path": "dim_customer.schema.yaml",
            "fields": {"SIGNUPDATE": {"description": "Inscription."}},
        },
    )
    assert r.status_code == 200, r.text
    detail = (
        await sp.client.get(
            f"{api}/asset", params={"source": "app", "path": "dim_customer.schema.yaml"}
        )
    ).json()
    props = {p["name"]: p for p in detail["properties"]}
    assert props["SIGNUPDATE"]["description"] == "Inscription."
    assert props["SIGNUPDATE"]["source_description"] == "Date when the customer signed up"


@pytest.mark.parametrize("form", LINK_FORMS)
def test_assets_de_la_branche_asset_en_lien_symbolique_absent(tmp_path: Path, form: str) -> None:
    # Ticket e0083d39 : la page Curation (tous les assets) suivait les liens du dépôt.
    tree = linked_assets(tmp_path, form)
    found = read_assets(tree.root)
    assert (LEAK_SOURCE, LEAK_NAME) not in found and LEAK_MARK not in str(found)
    assert ((PLAIN_SOURCE, PLAIN_NAME) in found) == has_plain(form)
    assert tree.intact()
