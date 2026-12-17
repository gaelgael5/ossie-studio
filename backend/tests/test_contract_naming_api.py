"""Onglet « Nommage des contrats » d'une source (ticket docflow 02db8d37) : la règle se
déclare et se modifie avec la source (écran et agent), l'aperçu calcule nom et clé des
contrats déjà collectés et signale les clés en double.

Exemples inventés : une boutique en ligne (`boutique`, deux contrats reconstruits depuis
le code) et une librairie (`librairie`, un contrat OpenAPI trouvé).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.sources.code_contracts import code_contract_file, file_contract_key
from ossie_studio.sources.explorer import clear_caches
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_FOUND = "openapi: 3.0.3\ninfo:\n  title: API Catalogue\n  version: 1.2.0\npaths: {}\n"
_BUILT = "openapi: 3.1.0\ninfo:\n  title: built\n  version: ''\npaths: {}\n"
_ORDERS = code_contract_file(file_contract_key("src/Shop/orders.py"))
_CARTS = code_contract_file(file_contract_key("src/Shop/carts.py"))

GIT_SOURCE: dict[str, Any] = {
    "slug": "catalogue",
    "label": "Catalogue",
    "type": "git",
    "connection": "github",
    "parameters": {"repository": "o/r", "branch": "main", "parsers": ["markdown"]},
}


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, {**source_manifest("librairie"), **source_manifest("boutique")})
    await store_source_raw(
        app,
        space.space_id,
        "librairie",
        raw_copies({"api/catalog.yaml": ("openapi", _FOUND)}, versions={}),
    )
    await store_source_raw(app, space.space_id, "boutique", {_ORDERS: _BUILT, _CARTS: _BUILT})
    return space


async def _preview(space: ApiSpace, slug: str, rule: dict[str, Any], label: str = "") -> Any:
    return await space.client.post(
        f"{space.base}/sources/{slug}/contract-naming/preview",
        json={"label": label, "contract_naming": rule},
    )


async def test_apercu_nom_et_cle_par_la_regle(space: ApiSpace) -> None:
    rule = {"template": "{source} {dossier:1} {titre}", "remove_words": ["py"]}
    response = await _preview(space, "boutique", rule, label="Boutique")
    assert response.status_code == 200, response.text
    body = response.json()
    rows = [
        (r["path"], r["name"], r["key"], r["by_rule"], r["duplicate"]) for r in body["contracts"]
    ]
    # Seuls les contrats de la source demandée ; « .py » est un mot retiré du titre.
    assert rows == [
        (_CARTS, "BOUTIQUE SHOP CARTS", "BOUTIQUE-SHOP-CARTS", True, False),
        (_ORDERS, "BOUTIQUE SHOP ORDERS", "BOUTIQUE-SHOP-ORDERS", True, False),
    ]
    assert body["duplicates"] == 0


async def test_apercu_signale_les_cles_en_double(space: ApiSpace) -> None:
    body = (await _preview(space, "boutique", {"template": "{dossier:1}"})).json()
    assert [r["key"] for r in body["contracts"]] == ["SHOP", "SHOP"]
    assert all(r["duplicate"] for r in body["contracts"])
    assert body["duplicates"] == 1


async def test_apercu_sans_regle_proposition_d_avant(space: ApiSpace) -> None:
    body = (await _preview(space, "librairie", {"template": ""})).json()
    [row] = body["contracts"]
    assert row["by_rule"] is False
    # Seul contrat de son dossier, sa copie n'a pas de radical : le titre (ici, à défaut,
    # le nom du fichier) et la clé qui le suit, comme l'exposition le propose aujourd'hui.
    assert (row["name"], row["key"]) == ("catalog.yaml", "CTR-CATALOG-YAML")


async def test_apercu_mots_seuls_retires_de_la_proposition_d_avant(space: ApiSpace) -> None:
    # Ticket d24ccd99 : gabarit du nom vide, mots donnés ; la clé est tirée de ce nom.
    rule = {"template": "", "remove_words": ["src", "py"]}
    body = (await _preview(space, "boutique", rule)).json()
    assert [(r["name"], r["key"], r["by_rule"]) for r in body["contracts"]] == [
        ("CTR FILE SHOP CARTS", "CTR-FILE-SHOP-CARTS", True),
        ("CTR FILE SHOP ORDERS", "CTR-FILE-SHOP-ORDERS", True),
    ]


async def test_regle_de_mots_seuls_enregistree(space: ApiSpace) -> None:
    declared = await space.client.post(
        f"{space.base}/sources",
        json={**GIT_SOURCE, "contract_naming": {"template": "", "remove_words": ["Controller"]}},
    )
    assert declared.status_code == 201, declared.text
    assert declared.json()["contract_naming"] == {"remove_words": ["Controller"]}


async def test_apercu_refuse_une_variable_inconnue(space: ApiSpace) -> None:
    response = await _preview(space, "boutique", {"template": "X {inconnu}"})
    assert response.status_code == 400
    assert response.json() == {
        "error": "contract_naming_template_invalid",
        "error_args": {"variable": "{inconnu}"},
    }


async def test_apercu_gabarit_de_cle(space: ApiSpace) -> None:
    """Ticket 9b83d39f : la colonne clé suit le gabarit de clé, le nom ne change pas ; les
    doublons de clé restent signalés ; une variable inconnue du gabarit de clé est refusée."""
    rule = {"template": "{source} {titre}", "remove_words": ["py"], "key_template": "{dossier:1}"}
    body = (await _preview(space, "boutique", rule, label="Boutique")).json()
    rows = [(r["name"], r["key"], r["duplicate"]) for r in body["contracts"]]
    assert rows == [("BOUTIQUE CARTS", "SHOP", True), ("BOUTIQUE ORDERS", "SHOP", True)]
    assert body["duplicates"] == 1
    refused = await _preview(space, "boutique", {"template": "{titre}", "key_template": "{cle}"})
    assert refused.status_code == 400
    assert refused.json()["error_args"] == {"variable": "{cle}"}


async def test_apercu_source_pas_encore_collectee(space: ApiSpace) -> None:
    for slug in ("neuve", "Slug Invalide"):
        body = (await _preview(space, slug, {"template": "{titre}"})).json()
        assert body == {"contracts": [], "duplicates": 0, "preset_missing": False}


async def test_regle_declaree_gardee_puis_retiree(space: ApiSpace) -> None:
    rule = {"template": "LIB {titre}", "remove_words": ["Controller"]}
    refused = await space.client.post(
        f"{space.base}/sources", json={**GIT_SOURCE, "contract_naming": {"template": "{titr}"}}
    )
    assert refused.status_code == 400
    assert refused.json()["error_args"] == {"variable": "{titr}"}

    declared = await space.client.post(
        f"{space.base}/sources", json={**GIT_SOURCE, "contract_naming": rule}
    )
    assert declared.status_code == 201, declared.text
    assert declared.json()["contract_naming"] == rule
    refused_key = await space.client.put(
        f"{space.base}/sources/catalogue",
        json={
            **{k: GIT_SOURCE[k] for k in ("label", "connection", "parameters")},
            "contract_naming": {**rule, "key_template": "{inconnu}"},
        },
    )
    assert refused_key.status_code == 400
    assert refused_key.json()["error_args"] == {"variable": "{inconnu}"}

    url = f"{space.base}/sources/catalogue"
    update = {k: GIT_SOURCE[k] for k in ("label", "connection", "parameters")}
    # Sans la règle dans le corps : elle est gardée (un appel qui l'ignore ne l'efface pas).
    kept = await space.client.put(url, json=update)
    assert kept.status_code == 200, kept.text
    assert kept.json()["contract_naming"] == rule
    # Un gabarit vide retire la règle.
    removed = await space.client.put(url, json={**update, "contract_naming": {"template": ""}})
    assert removed.status_code == 200, removed.text
    assert removed.json()["contract_naming"] is None
    listed = (await space.client.get(f"{space.base}/sources")).json()["sources"]
    assert [s.get("contract_naming") for s in listed if s["slug"] == "catalogue"] == [None]
