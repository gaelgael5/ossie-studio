"""La curation de l'agent lit raw en base (epic « Raw hors du dépôt de travail », reste
des tickets 8e38a05e et 69c297b7) : revue, détail d'un asset et liste des assets, comme
l'écran Curation, sans aucun fichier sous `sources/<source>/raw/` dans le dépôt.

Le raw est posé en base comme par une collecte (`tests/raw_helpers.py`, sans recopie
sur la forge) ; la forge ne porte que le manifeste et les assets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from tests.mcp_helpers import call_tool
from tests.raw_helpers import collect_raw, forge_collect
from tests.space_fixture import ApiSpace, forge_read, make_api_space

AGENT = "agent-curation-base"
RAW = "sources/ventes/raw"
ASSETS = "sources/ventes/assets"

CUSTOMER = {
    "title": "Customer",
    "type": "object",
    "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
}
LEGACY = {"title": "Legacy", "type": "object", "properties": {"id": {"type": "integer"}}}
PRODUCT = {
    "title": "Product",
    "type": "object",
    "properties": {"id": {"type": "integer"}, "label": {"type": "string"}},
}
STOCK = {"title": "Stock", "type": "object", "properties": {"qty": {"type": "integer"}}}


def _asset(raw: dict[str, Any], name: str, **extra: Any) -> str:
    return json.dumps({**raw, "x-origin": f"raw/{name}", **extra})


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Source « ventes » : raw en base seulement (customer, legacy, product, stock) ;
    sur la forge, le manifeste et trois assets (customer et legacy entiers, product
    partiel). Un agent connecté pour l'administrateur, qui peut revoir et retenir."""
    api_space = await make_api_space(client, app, tmp_path)
    manifest = SourceManifest(
        slug="ventes",
        label="Ventes",
        type="git",
        connection="gh",
        parameters={"repository": "o/r", "branch": "main", "parsers": ["csharp"]},
    )
    product_asset = {**PRODUCT, "properties": {"id": {"type": "integer"}}}
    await forge_collect(
        app,
        api_space,
        {
            "sources/ventes/manifest.yaml": dump_manifest(manifest),
            f"{RAW}/customer.schema.yaml": json.dumps(CUSTOMER),
            f"{RAW}/legacy.schema.yaml": json.dumps(LEGACY),
            f"{RAW}/product.schema.yaml": json.dumps(PRODUCT),
            f"{RAW}/stock.schema.yaml": json.dumps(STOCK),
            f"{ASSETS}/customer.schema.yaml": _asset(
                CUSTOMER, "customer.schema.yaml", **{"x-businessName": "Client"}
            ),
            f"{ASSETS}/legacy.schema.yaml": _asset(LEGACY, "legacy.schema.yaml"),
            f"{ASSETS}/product.schema.yaml": _asset(product_asset, "product.schema.yaml"),
        },
    )
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) "
            "VALUES ('Curation en base', $1, true) RETURNING id",
            ["apply_review", "retain_asset"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return api_space


def _ids(space: ApiSpace, **extra: Any) -> dict[str, Any]:
    return {"space_id": space.space_id, "branch_id": space.branch_id, **extra}


async def _ok(app: FastAPI, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, AGENT, name, args)
    assert not result.is_error, result.content[0].text
    data: dict[str, Any] = result.structured_content
    return data


async def _refusal(app: FastAPI, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, AGENT, name, args)
    assert result.is_error
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


async def _no_raw_in_repo(space: ApiSpace) -> None:
    """Ni la forge ni le brouillon de la personne n'ont de fichier sous raw/."""
    for name in ("customer", "legacy", "product", "stock", "order"):
        assert forge_read(space, f"{RAW}/{name}.schema.yaml") is None
    draft = (await space.client.get(f"{space.base}/draft")).json()["objects"]
    assert not any("/raw/" in o["path"] for o in draft)


async def _schema(app: FastAPI, space: ApiSpace, name: str, **extra: Any) -> dict[str, Any]:
    return await _ok(app, "read_schema", _ids(space, path=f"{ASSETS}/{name}", **extra))


# --- Revue : celle de l'écran Curation -------------------------------------------------------


async def _second_collection(app: FastAPI, space: ApiSpace) -> None:
    """Une collecte, après celle de la fixture : `name` change de type, `email` apparaît,
    legacy disparaît, order apparaît ; product et stock ne bougent pas."""
    customer = {
        **CUSTOMER,
        "properties": {
            "id": {"type": "integer"},
            "name": {"type": "integer"},
            "email": {"type": "string"},
        },
    }
    await collect_raw(
        app,
        space,
        {
            f"{RAW}/customer.schema.yaml": json.dumps(customer),
            f"{RAW}/legacy.schema.yaml": None,
            f"{RAW}/order.schema.yaml": json.dumps({"title": "Order"}),
        },
    )


async def test_get_review_et_apply_review_portent_sur_la_revue_de_l_ecran(
    app: FastAPI, space: ApiSpace
) -> None:
    """L'agent lit, valide et applique la revue que l'écran montre
    (`/curation/review`) : la dernière collecte comparée à celle d'avant, en base. Les
    assets écrits reprennent le raw de la dernière collecte ; l'écran voit ensuite la
    même revue, vide."""
    await _second_collection(app, space)
    review_url = f"{space.base}/sources/ventes/curation/review"
    screen = (await space.client.get(review_url)).json()
    draft = await _ok(app, "get_review", _ids(space, source="ventes", branch="draft"))
    published = await _ok(app, "get_review", _ids(space, source="ventes"))
    assert draft["head_sha"] == screen["head_sha"] == published["head_sha"]
    assert draft["objects"] == screen["objects"] == published["objects"]
    by_path = {o["path"]: o for o in draft["objects"]}
    assert {p: o["status"] for p, o in by_path.items()} == {
        "customer.schema.yaml": "retained-touched",
        "legacy.schema.yaml": "object-disappeared",
        "order.schema.yaml": "new",
    }
    changes = {f["name"]: f["change"] for f in by_path["customer.schema.yaml"]["fields"]}
    assert changes == {"name": "changed", "email": "appeared"}

    applied = await _ok(
        app,
        "apply_review",
        _ids(
            space,
            source="ventes",
            head_sha=draft["head_sha"],
            apply_fields=[{"path": "customer.schema.yaml", "name": "name"}],
            take_fields=[{"path": "customer.schema.yaml", "name": "email"}],
            remove_objects=["legacy.schema.yaml"],
            retain_objects=["order.schema.yaml"],
        ),
    )
    assert applied["changed"] is True
    assert set(applied["changed_paths"]) == {
        f"{ASSETS}/customer.schema.yaml",
        f"{ASSETS}/legacy.schema.yaml",
        f"{ASSETS}/order.schema.yaml",
    }
    assert applied["review"]["objects"] == []
    after = (await space.client.get(review_url)).json()
    assert after == {"head_sha": applied["review"]["head_sha"], "objects": []}

    customer = await _schema(app, space, "customer.schema.yaml", branch="draft")
    fields = {f["name"]: f for f in customer["extras"]["fields"]}
    assert fields["name"]["type"] == "integer" and fields["email"]["retained"] is True
    assert customer["extras"]["object"]["business_name"] == "Client"  # enrichissement gardé
    order = await _schema(app, space, "order.schema.yaml", branch="draft")
    assert order["extras"]["orphan"] is False and order["unpublished"] is True
    await _no_raw_in_repo(space)


async def test_decision_validee_contre_la_revue_en_base(app: FastAPI, space: ApiSpace) -> None:
    """Une décision qui ne vise pas la revue en base est refusée, sans écriture ; la
    même revue que l'écran reste à décider."""
    await _second_collection(app, space)
    review = await _ok(app, "get_review", _ids(space, source="ventes", branch="draft"))
    refused = await _refusal(
        app,
        "apply_review",
        _ids(
            space,
            source="ventes",
            head_sha=review["head_sha"],
            # product n'a pas changé à la dernière collecte ; stock n'est pas nouveau.
            apply_fields=[{"path": "product.schema.yaml", "name": "label"}],
            retain_objects=["stock.schema.yaml"],
        ),
    )
    assert refused["error"] == "review_decision_invalid"
    assert refused["decisions"] == [
        "apply_fields:product.schema.yaml#label",
        "retain_objects:stock.schema.yaml",
    ]
    screen = (await space.client.get(f"{space.base}/sources/ventes/curation/review")).json()
    assert screen["objects"] == review["objects"]


async def test_revue_d_une_source_que_la_vue_ne_declare_pas(app: FastAPI, space: ApiSpace) -> None:
    """Raw est par espace, mais la vue ne voit que le raw des sources qu'elle déclare :
    une source collectée ailleurs n'a pas de revue ici."""
    await collect_raw(app, space, {"sources/ailleurs/raw/x.schema.yaml": json.dumps(STOCK)})
    refused = await _refusal(app, "get_review", _ids(space, source="ailleurs"))
    assert refused["error"] == "source_not_found"


# --- Détail d'un asset et liste des assets ---------------------------------------------------


async def test_asset_lu_avec_son_objet_raw_en_base(app: FastAPI, space: ApiSpace) -> None:
    """`read_schema` d'un asset (ce que rendait `read_asset`) : les champs de l'objet raw
    viennent de la base, retenus ou non ; retenir un objet présent seulement en base
    rend l'asset avec ses champs."""
    product = await _schema(app, space, "product.schema.yaml")
    assert product["extras"]["orphan"] is False
    assert {f["name"]: (f["retained"], f["type"]) for f in product["extras"]["fields"]} == {
        "id": (True, "integer"),
        "label": (False, "string"),
    }
    retained = await _ok(
        app, "retain_asset", _ids(space, source="ventes", path="stock.schema.yaml")
    )
    asset = retained["asset"]
    assert asset["orphan"] is False and asset["unpublished"] is True
    assert [(f["name"], f["retained"], f["type"]) for f in asset["fields"]] == [
        ("qty", True, "integer")
    ]
    await _no_raw_in_repo(space)


async def test_asset_orphelin_quand_son_objet_quitte_la_base(app: FastAPI, space: ApiSpace) -> None:
    """Orphelin = objet absent du raw de la source en base, comme à l'écran : la liste
    des assets et le détail le disent, l'écran Curation aussi ; rétention (partielle,
    entière) d'après le raw en base."""
    assets = _ids(space, document_type="schema_asset", identity={"source": "ventes"})
    before = await _ok(app, "list_documents", assets)
    assert {d["identity"]["name"]: (d["retained"], d["orphan"]) for d in before["documents"]} == {
        "customer.schema.yaml": ("full", False),
        "legacy.schema.yaml": ("full", False),
        "product.schema.yaml": ("partial", False),
    }

    await collect_raw(app, space, {f"{RAW}/product.schema.yaml": None})
    listed = await _ok(app, "list_documents", assets)
    by_name = {d["identity"]["name"]: d for d in listed["documents"]}
    assert (
        by_name["product.schema.yaml"]["retained"],
        by_name["product.schema.yaml"]["orphan"],
    ) == (
        "full",
        True,
    )
    product = await _schema(app, space, "product.schema.yaml")
    assert product["extras"]["orphan"] is True
    assert [(f["name"], f["retained"]) for f in product["extras"]["fields"]] == [("id", True)]

    screen = (
        await space.client.get(
            f"{space.base}/sources/ventes/curation", params={"show_excluded": True}
        )
    ).json()["objects"]
    on_screen = {o["path"]: (o["retained"], o["orphan"]) for o in screen if o["retained"] != "none"}
    assert on_screen == {name: (d["retained"], d["orphan"]) for name, d in by_name.items()}
    await _no_raw_in_repo(space)
