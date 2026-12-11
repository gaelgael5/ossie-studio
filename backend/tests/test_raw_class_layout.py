"""Explorateur raw : la mise en page du diagramme de classes, gardée dans le dépôt de
l'espace et rejouée sur le diagramme recalculé (ticket docflow d3011223, epic dfd37035).

Décision de Gael du 11 décembre 2026 (ticket 27b4eb50) : « La mise en page est gardée à
part et rejouée sur le diagramme recalculé : les boîtes connues gardent leur place, les
nouvelles se placent seules, les disparues s'effacent. » Puis, sur le rangement : « Les
raw sont les seuls à être en base » — la mise en page est un fichier du dépôt de l'espace,
`sources/<source>/views/<clé de l'objet>.class.yaml`, écrit dans le brouillon de la
personne et vu par les autres après publication, comme les ancres choisies des vues de
module (`test_module_anchors.py`).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources.explorer import clear_caches
from tests.conftest import create_plain_user, login
from tests.raw_helpers import forge_collect, raw_in_repo, store_raw
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    forge_edit,
    forge_read,
    make_api_space,
    set_credential,
)
from tests.test_documentation_copies import _as
from tests.test_raw_explorer import _manifest

RAW = "sources/app/raw"
LAYOUT = "sources/app/views/order.class.yaml"
ORDER = "app/order.schema.yaml"
CUSTOMER = "app/customer.schema.yaml"
ADDRESS = "app/address.schema.yaml"
STATUS = "app/status.schema.yaml"


def _schema(file: str, title: str, refs: dict[str, Any] | None = None) -> str:
    properties: dict[str, Any] = {"name": {"type": "string"}}
    properties.update(refs or {})
    return dump_schema(
        {"$id": file, "title": title, "type": "object", "x-kind": "class", "properties": properties}
    )


def _files(customer_title: str = "Customer", *, address: bool = True) -> dict[str, str | None]:
    """Order → Customer → Address, Order → Status, Order → un type externe (Money).
    Profondeur 1 depuis Order : Order, Customer, Status, Money ; Address seulement à la
    profondeur 2."""
    return {
        "sources/app/manifest.yaml": _manifest("app"),
        f"{RAW}/order.schema.yaml": _schema(
            "order.schema.yaml",
            "Order",
            {
                "customer": {"$ref": "customer.schema.yaml"},
                "status": {"$ref": "status.schema.yaml"},
                "money": {"x-unresolved-type": "Money"},
            },
        ),
        f"{RAW}/customer.schema.yaml": _schema(
            "customer.schema.yaml",
            customer_title,
            {"address": {"$ref": "address.schema.yaml"}} if address else {},
        ),
        f"{RAW}/status.schema.yaml": _schema("status.schema.yaml", "Status"),
        f"{RAW}/address.schema.yaml": (
            _schema("address.schema.yaml", "Address") if address else None
        ),
    }


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    await forge_collect(app, space, _files())
    return space


def _base(sp: ApiSpace, source: str = "app") -> str:
    return f"{sp.base}/raw-explorer/{source}"


async def _put(client: AsyncClient, sp: ApiSpace, positions: Any, **body: Any) -> Any:
    payload = {"file": "order.schema.yaml", "positions": positions, **body}
    return await client.put(f"{_base(sp)}/class-diagram/layout", json=payload)


async def _diagram(client: AsyncClient, sp: ApiSpace, depth: int = 1) -> dict[str, Any]:
    params: dict[str, str | int] = {"file": "order.schema.yaml", "depth": depth}
    r = await client.get(f"{_base(sp)}/class-diagram", params=params)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _placed(body: dict[str, Any]) -> dict[str, Any]:
    """Position de chaque boîte placée, par clé de boîte (`place`)."""
    items = body["extend"]["items"]
    return {
        c["place"]: items[c["id"]]["position"]
        for c in body["classes"]
        if "position" in items.get(c["id"], {})
    }


async def _draft_layout(app: FastAPI, sp: ApiSpace) -> dict[str, Any] | None:
    workdir = await admin_workdir(app, sp)
    text = await workdir.read_file(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, LAYOUT
    )
    if text is None:
        return None
    data: dict[str, Any] = load_schema(text)
    return data


async def _draft_paths(sp: ApiSpace) -> dict[str, str]:
    body = (await sp.client.get(f"{sp.base}/draft")).json()
    return {o["path"]: o["state"] for o in body["objects"]}


async def _publish(sp: ApiSpace, app: FastAPI) -> None:
    await set_credential(app, sp)
    published = await sp.client.post(f"{sp.base}/draft/publish", json={"comment": "vue"})
    assert published.status_code == 200, published.text
    assert await _draft_paths(sp) == {}


HERE = {"x": 10, "y": 20}
THERE = {"x": 300, "y": 40.5}
FAR = {"x": 600, "y": 400}


# --- Critère 3 : enregistrer, rouvrir ; le brouillon seul porte le fichier -------------------


async def test_enregistrer_puis_rouvrir_dans_le_brouillon(app: FastAPI, sp: ApiSpace) -> None:
    before = await raw_in_repo(app, sp, "app")
    r = await _put(sp.client, sp, {ORDER: HERE, CUSTOMER: THERE})
    assert r.status_code == 200, r.text
    assert r.json() == {"positions": {ORDER: HERE, CUSTOMER: THERE}, "ignored": []}
    # Un fichier du dépôt de l'espace, sous `views/`, dans le brouillon de la personne.
    assert await _draft_paths(sp) == {LAYOUT: "created"}
    assert await _draft_layout(app, sp) == {
        "version": 1,
        "positions": {CUSTOMER: THERE, ORDER: HERE},
    }
    assert forge_read(sp, LAYOUT) is None  # rien de publié
    # Rien n'est écrit dans raw (en base).
    assert await raw_in_repo(app, sp, "app") == before
    # Rouvrir : les boîtes connues reprennent leur place, les autres n'en ont pas.
    clear_caches()
    body = await _diagram(sp.client, sp)
    assert _placed(body) == {ORDER: HERE, CUSTOMER: THERE}
    assert {c["place"] for c in body["classes"]} == {ORDER, CUSTOMER, STATUS, "/ext:Money"}
    # Même enregistrement une seconde fois : rien ne change.
    again = await _put(sp.client, sp, {ORDER: HERE, CUSTOMER: THERE})
    assert again.status_code == 200, again.text
    assert await _draft_paths(sp) == {LAYOUT: "created"}


# --- Critère 3 (suite) : vue par les autres après publication ; abandon du brouillon -------


async def test_vue_par_les_autres_apres_publication(app: FastAPI, sp: ApiSpace) -> None:
    assert (await _put(sp.client, sp, {CUSTOMER: THERE})).is_success
    reader = await _as(app, "lectrice@example.org", ["spaces:read", "sources:read"])
    try:
        # Avant publication : la lectrice voit la mise en page générée.
        assert _placed(await _diagram(reader, sp)) == {}
        await _publish(sp, app)
        assert load_schema(forge_read(sp, LAYOUT) or "")["positions"] == {CUSTOMER: THERE}
        clear_caches()
        assert _placed(await _diagram(reader, sp)) == {CUSTOMER: THERE}
    finally:
        await reader.aclose()


async def test_abandonner_le_brouillon_redonne_la_mise_en_page_publiee(
    app: FastAPI, sp: ApiSpace
) -> None:
    assert (await _put(sp.client, sp, {CUSTOMER: THERE})).is_success
    await _publish(sp, app)
    assert (await _put(sp.client, sp, {CUSTOMER: FAR, ORDER: HERE})).is_success
    clear_caches()
    assert _placed(await _diagram(sp.client, sp)) == {CUSTOMER: FAR, ORDER: HERE}
    reverted = await sp.client.post(f"{sp.base}/draft/revert", json={"all": True})
    assert reverted.status_code == 200, reverted.text
    clear_caches()
    assert _placed(await _diagram(sp.client, sp)) == {CUSTOMER: THERE}


# --- Critère 4 : une collecte refait raw ; la mise en page reste et se rejoue ---------------


async def test_rejouee_apres_une_nouvelle_collecte(app: FastAPI, sp: ApiSpace) -> None:
    assert (await _put(sp.client, sp, {CUSTOMER: THERE, ADDRESS: FAR, ORDER: HERE})).is_success
    # Nouvelle collecte : Customer change de titre (même fichier), Address disparaît, un
    # nouvel objet Invoice apparaît.
    files = _files("Client", address=False)
    files[f"{RAW}/invoice.schema.yaml"] = _schema("invoice.schema.yaml", "Invoice")
    files[f"{RAW}/order.schema.yaml"] = _schema(
        "order.schema.yaml",
        "Order",
        {
            "customer": {"$ref": "customer.schema.yaml"},
            "invoice": {"$ref": "invoice.schema.yaml"},
        },
    )
    await store_raw(app, sp.space_id, files)
    clear_caches()
    body = await _diagram(sp.client, sp, depth=2)
    ids = {c["place"]: c["id"] for c in body["classes"]}
    assert ids[CUSTOMER] == "Client"  # nom de boîte tiré du nouveau titre
    # Connues : leur place ; nouvelle : aucune (le composant la place) ; disparue : effacée.
    assert _placed(body) == {CUSTOMER: THERE, ORDER: HERE}
    assert "app/invoice.schema.yaml" in ids and ADDRESS not in ids
    # La collecte n'a pas touché au fichier ; le prochain enregistrement oublie l'objet
    # disparu de raw.
    assert (await _draft_layout(app, sp) or {})["positions"][ADDRESS] == FAR
    r = await _put(sp.client, sp, {CUSTOMER: THERE, ORDER: HERE})
    assert r.status_code == 200, r.text
    assert await _draft_layout(app, sp) == {
        "version": 1,
        "positions": {CUSTOMER: THERE, ORDER: HERE},
    }


# --- Critère 5 : une boîte non dessinée garde sa place --------------------------------------


async def test_enregistrer_a_la_profondeur_1_garde_les_boites_de_la_profondeur_2(
    app: FastAPI, sp: ApiSpace
) -> None:
    body = await _diagram(sp.client, sp, depth=2)
    assert ADDRESS in {c["place"] for c in body["classes"]}
    assert (await _put(sp.client, sp, {ADDRESS: FAR, CUSTOMER: THERE})).is_success
    # À la profondeur 1, Address n'est pas dessinée : enregistrer ne l'efface pas.
    assert ADDRESS not in {c["place"] for c in (await _diagram(sp.client, sp))["classes"]}
    assert (await _put(sp.client, sp, {CUSTOMER: HERE, ORDER: HERE})).is_success
    assert (await _draft_layout(app, sp) or {})["positions"] == {
        ADDRESS: FAR,
        CUSTOMER: HERE,
        ORDER: HERE,
    }
    clear_caches()
    assert _placed(await _diagram(sp.client, sp, depth=2)) == {
        ADDRESS: FAR,
        CUSTOMER: HERE,
        ORDER: HERE,
    }


async def test_type_externe_et_cle_inconnue(app: FastAPI, sp: ApiSpace) -> None:
    """Un type externe garde sa place ; une clé qui ne désigne aucune boîte possible est
    ignorée et rendue dans `ignored`."""
    r = await _put(sp.client, sp, {"/ext:Money": FAR, "app/inconnu.schema.yaml": HERE})
    assert r.status_code == 200, r.text
    assert r.json() == {"positions": {"/ext:Money": FAR}, "ignored": ["app/inconnu.schema.yaml"]}
    clear_caches()
    assert _placed(await _diagram(sp.client, sp)) == {"/ext:Money": FAR}


# --- Critères 7 et 8 : droits et erreurs ----------------------------------------------------


async def test_droits_et_erreurs(app: FastAPI, sp: ApiSpace) -> None:
    await create_plain_user(app, "lecteur@example.org", "mot-de-passe-lecteur")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lecteur@example.org", "mot-de-passe-lecteur")
        assert (await _put(other, sp, {ORDER: HERE})).status_code == 403
    reader = await _as(app, "lectrice@example.org", ["spaces:read", "sources:read"])
    try:
        assert (await _put(reader, sp, {ORDER: HERE})).status_code == 403
    finally:
        await reader.aclose()
    refused = await _put(sp.client, sp, {ORDER: {"x": "a", "y": 2}})
    assert refused.status_code == 400
    assert refused.json()["error"] == "diagram_position_invalid"
    unknown = await _put(sp.client, sp, {ORDER: HERE}, file="inconnu.schema.yaml")
    assert unknown.status_code == 404
    assert unknown.json()["error"] == "raw_explorer_object_not_found"
    assert (await _put(sp.client, sp, {ORDER: HERE}, extra=1)).status_code == 422
    assert await _draft_paths(sp) == {}
    # Aucune mise en page : la mise en page générée, sans erreur.
    assert _placed(await _diagram(sp.client, sp)) == {}


async def test_fichier_illisible_jamais_ecrase(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(sp, {LAYOUT: "positions: [pas, valide"})
    clear_caches()
    # L'affichage n'est pas empêché : mise en page générée.
    assert _placed(await _diagram(sp.client, sp)) == {}
    refused = await _put(sp.client, sp, {ORDER: HERE})
    assert refused.status_code == 409
    assert refused.json()["error"] == "raw_class_layout_unreadable"
    assert await _draft_paths(sp) == {}
    # Une position qui n'est pas `{x, y}` dans le fichier : illisible aussi.
    forge_edit(sp, {LAYOUT: dump_schema({"version": 1, "positions": {ORDER: {"x": 1}}})})
    clear_caches()
    assert _placed(await _diagram(sp.client, sp)) == {}
    assert (await _put(sp.client, sp, {ORDER: HERE})).status_code == 409


async def test_refusee_sur_une_source_non_declaree(app: FastAPI, sp: ApiSpace) -> None:
    """Une source que seule la base connaît se lit ; sa mise en page ne s'écrit pas."""
    await store_raw(
        app,
        sp.space_id,
        {"sources/erp/raw/order.schema.yaml": _schema("order.schema.yaml", "Order")},
    )
    clear_caches()
    params = {"file": "order.schema.yaml"}
    assert (await sp.client.get(f"{_base(sp, 'erp')}/class-diagram", params=params)).is_success
    payload = {"file": "order.schema.yaml", "positions": {"erp/order.schema.yaml": HERE}}
    r = await sp.client.put(f"{_base(sp, 'erp')}/class-diagram/layout", json=payload)
    assert r.status_code == 404 and r.json()["error"] == "raw_explorer_object_not_found"
    assert await _draft_paths(sp) == {}
