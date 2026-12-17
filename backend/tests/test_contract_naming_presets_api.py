"""Préréglages de nommage des contrats (ticket docflow 369cfbd2) : rangés dans l'espace,
référencés par les sources (le modifier change le nommage de toutes les sources qui
l'utilisent), refus de supprimer un préréglage utilisé, préréglage absent signalé.

Exemples inventés : une boutique en ligne (`boutique`) et une librairie (`librairie`),
chacune avec des contrats reconstruits depuis le code ; un préréglage « Contrôleurs ».
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api.branches import space_credentials
from ossie_studio.sources.code_contracts import code_contract_file, file_contract_key
from ossie_studio.sources.contract_catalog import db_contract_catalog
from ossie_studio.sources.contract_naming import NamingRule
from ossie_studio.sources.explorer import clear_caches
from tests.raw_helpers import store_source_raw
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space

_BUILT = "openapi: 3.1.0\ninfo:\n  title: built\n  version: ''\npaths: {}\n"
_ORDERS = code_contract_file(file_contract_key("src/Shop/orders.py"))
_CARTS = code_contract_file(file_contract_key("src/Shop/carts.py"))
_BOOKS = code_contract_file(file_contract_key("src/Books/books.py"))
_PARAMETERS = {"repository": "o/r", "branch": "main", "parsers": ["markdown"]}
_PRESET = {"label": "Contrôleurs", "template": "{titre}", "remove_words": ["py"]}


def _manifest(slug: str, naming: str = "") -> str:
    return (
        f"version: 2\nslug: {slug}\nlabel: {slug.title()}\ntype: git\nconnection: github\n"
        "parameters: {repository: o/r, branch: main, parsers: [markdown]}\n"
        + (f"contract_naming: {naming}\n" if naming else "")
    )


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "sources/boutique/manifest.yaml": _manifest("boutique"),
            "sources/librairie/manifest.yaml": _manifest("librairie"),
        },
    )
    await store_source_raw(app, space.space_id, "boutique", {_ORDERS: _BUILT, _CARTS: _BUILT})
    await store_source_raw(app, space.space_id, "librairie", {_BOOKS: _BUILT})
    return space


def _presets_url(space: ApiSpace, slug: str = "") -> str:
    return f"{space.base}/contract-naming-presets" + (f"/{slug}" if slug else "")


async def _set_naming(space: ApiSpace, source: str, naming: dict[str, Any]) -> Any:
    return await space.client.put(
        f"{space.base}/sources/{source}",
        json={
            "label": source.title(),
            "connection": "github",
            "parameters": _PARAMETERS,
            "contract_naming": naming,
        },
    )


async def _preview(space: ApiSpace, source: str, naming: dict[str, Any]) -> dict[str, Any]:
    response = await space.client.post(
        f"{space.base}/sources/{source}/contract-naming/preview",
        json={"label": "", "contract_naming": naming},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _used_by(space: ApiSpace) -> dict[str, list[str]]:
    listed = (await space.client.get(_presets_url(space))).json()["presets"]
    return {p["slug"]: p["used_by"] for p in listed}


async def _catalog(app: FastAPI, space: ApiSpace) -> dict[str, tuple[NamingRule | None, bool]]:
    """La règle que l'exposition lit pour chaque source (`CatalogContract`)."""
    workdir = await admin_workdir(app, space)
    async with app.state.pool.acquire() as conn:
        git_space, username, token = await space_credentials(
            conn, app.state.crypto, uuid.UUID(space.space_id)
        )
        found = await db_contract_catalog(
            conn, workdir, git_space, "work/principale", username, token
        )
    return {c.source: (c.naming_rule, c.naming_preset_missing) for c in found}


async def test_prereglage_partage_modifie_detache_puis_supprime(
    app: FastAPI, space: ApiSpace
) -> None:
    url = _presets_url(space, "controleurs")
    created = await space.client.put(url, params={"create": "true"}, json=_PRESET)
    assert created.status_code == 200, created.text
    assert created.json() == {
        "slug": "controleurs",
        "path": "sources/controleurs.naming.yaml",
        **_PRESET,
        "errors": [],
        "used_by": [],
    }
    again = await space.client.put(url, params={"create": "true"}, json=_PRESET)
    assert again.status_code == 409
    assert again.json()["error"] == "contract_naming_preset_taken"

    # Les deux sources le référencent : le manifeste ne garde que la référence.
    for source in ("boutique", "librairie"):
        saved = await _set_naming(space, source, {"preset": "controleurs"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["contract_naming"] == {"preset": "controleurs"}
    assert await _used_by(space) == {"controleurs": ["boutique", "librairie"]}

    body = await _preview(space, "boutique", {"preset": "controleurs"})
    assert [(r["name"], r["by_rule"]) for r in body["contracts"]] == [
        ("CARTS", True),
        ("ORDERS", True),
    ]
    assert body["preset_missing"] is False
    rule = NamingRule("{titre}", ("py",))
    assert await _catalog(app, space) == {
        "boutique": (rule, False),
        "librairie": (rule, False),
    }

    # Le modifier change le nommage des deux sources ; la réponse dit qui l'utilise.
    changed = {**_PRESET, "remove_words": ["py", "Carts", "Books"]}
    modified = await space.client.put(url, json=changed)
    assert modified.status_code == 200, modified.text
    assert modified.json()["used_by"] == ["boutique", "librairie"]
    body = await _preview(space, "boutique", {"preset": "controleurs"})
    # Plus rien pour `carts` : la proposition actuelle (repli), `orders` reste nommé.
    assert [(r["name"], r["by_rule"]) for r in body["contracts"]][1] == ("ORDERS", True)
    assert body["contracts"][0]["by_rule"] is False
    new_rule = NamingRule("{titre}", ("py", "Carts", "Books"))
    assert await _catalog(app, space) == {
        "boutique": (new_rule, False),
        "librairie": (new_rule, False),
    }

    # Utilisé : la suppression est refusée, avec la liste des sources.
    refused = await space.client.delete(url)
    assert refused.status_code == 409
    assert refused.json() == {
        "error": "contract_naming_preset_in_use",
        "error_args": {"preset": "controleurs", "sources": "boutique, librairie", "count": 2},
    }

    # Détacher : les valeurs restent, en règle propre ; le préréglage ne la concerne plus.
    own = {"template": "{titre}", "remove_words": ["py", "Carts", "Books"]}
    detached = await _set_naming(space, "librairie", own)
    assert detached.json()["contract_naming"] == own
    assert await _used_by(space) == {"controleurs": ["boutique"]}
    assert (await _catalog(app, space))["librairie"] == (new_rule, False)

    # « Aucun » pour la dernière : la suppression passe.
    assert (await _set_naming(space, "boutique", {"template": ""})).json()[
        "contract_naming"
    ] is None
    deleted = await space.client.delete(url)
    assert deleted.status_code == 204, deleted.text
    assert await _used_by(space) == {}
    missing = await space.client.delete(url)
    assert missing.status_code == 404
    assert missing.json()["error"] == "contract_naming_preset_not_found"


async def test_reference_inconnue_refusee_absent_signale(app: FastAPI, space: ApiSpace) -> None:
    refused = await _set_naming(space, "boutique", {"preset": "inconnu"})
    assert refused.status_code == 400
    assert refused.json() == {
        "error": "contract_naming_preset_unknown",
        "error_args": {"preset": "inconnu"},
    }
    both = await _set_naming(space, "boutique", {"preset": "inconnu", "template": "{titre}"})
    assert both.status_code == 400
    assert both.json()["error_args"]["fields"] == ["contract_naming_preset_exclusive"]

    # Préréglage supprimé à la main : la référence reste, l'absence est signalée.
    forge_edit(
        space,
        {"sources/boutique/manifest.yaml": _manifest("boutique", "{preset: disparu}")},
    )
    listed = (await space.client.get(f"{space.base}/sources")).json()["sources"]
    assert {s["slug"]: s["naming_preset_missing"] for s in listed} == {
        "boutique": True,
        "librairie": False,
    }
    body = await _preview(space, "boutique", {"preset": "disparu"})
    assert body["preset_missing"] is True
    assert not any(r["by_rule"] for r in body["contracts"])
    assert (await _catalog(app, space))["boutique"] == (None, True)
    # Modifier la source sans toucher à son nommage reste possible.
    kept = await space.client.put(
        f"{space.base}/sources/boutique",
        json={"label": "Boutique en ligne", "connection": "github", "parameters": _PARAMETERS},
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["contract_naming"] == {"preset": "disparu"}


async def test_prereglage_avec_gabarit_de_cle(space: ApiSpace) -> None:
    """Ticket 9b83d39f : le gabarit de clé d'un préréglage s'applique aux sources qui le
    référencent ; une variable inconnue y est refusée en la nommant."""
    url = _presets_url(space, "par-dossier")
    keyed = {**_PRESET, "key_template": "{dossier:2}-{titre}"}
    created = await space.client.put(url, params={"create": "true"}, json=keyed)
    assert created.status_code == 200, created.text
    assert created.json()["key_template"] == "{dossier:2}-{titre}"
    assert (await _set_naming(space, "boutique", {"preset": "par-dossier"})).status_code == 200
    body = await _preview(space, "boutique", {"preset": "par-dossier"})
    assert [(r["name"], r["key"]) for r in body["contracts"]] == [
        ("CARTS", "SRC-CARTS"),
        ("ORDERS", "SRC-ORDERS"),
    ]
    refused = await space.client.put(url, json={**_PRESET, "key_template": "{inconnu}"})
    assert refused.status_code == 400
    assert refused.json()["error_args"] == {"variable": "{inconnu}"}


async def test_prereglage_avec_seulement_des_mots(space: ApiSpace) -> None:
    """Ticket d24ccd99 : un préréglage sans gabarit du nom s'enregistre et s'applique aux
    sources qui le référencent (la proposition d'avant, sans ses mots)."""
    url = _presets_url(space, "sans-bruit")
    words_only = {"label": "Sans bruit", "remove_words": ["src", "py"]}
    created = await space.client.put(url, params={"create": "true"}, json=words_only)
    assert created.status_code == 200, created.text
    assert created.json()["template"] == ""
    assert created.json()["remove_words"] == ["src", "py"]
    assert (await _set_naming(space, "boutique", {"preset": "sans-bruit"})).status_code == 200
    body = await _preview(space, "boutique", {"preset": "sans-bruit"})
    assert [(r["name"], r["key"], r["by_rule"]) for r in body["contracts"]] == [
        ("CTR FILE SHOP CARTS", "CTR-FILE-SHOP-CARTS", True),
        ("CTR FILE SHOP ORDERS", "CTR-FILE-SHOP-ORDERS", True),
    ]
    assert await _used_by(space) == {"sans-bruit": ["boutique"]}


async def test_prereglage_invalide(space: ApiSpace) -> None:
    unknown = await space.client.put(
        _presets_url(space, "x"), params={"create": "true"}, json={"template": "{inconnu}"}
    )
    assert unknown.status_code == 400
    assert unknown.json()["error_args"] == {"variable": "{inconnu}"}
    empty = await space.client.put(
        _presets_url(space, "x"), params={"create": "true"}, json={"label": "X"}
    )
    assert empty.status_code == 400
    assert empty.json() == {
        "error": "contract_naming_preset_invalid",
        "error_args": {"fields": ["contract_naming_rule_empty"]},
    }
    bad_slug = await space.client.put(
        _presets_url(space, "Pas_Un_Slug"), params={"create": "true"}, json=_PRESET
    )
    assert bad_slug.status_code == 400
    # Modifier un préréglage qui n'existe pas : refus, rien n'est créé en silence.
    absent = await space.client.put(_presets_url(space, "absent"), json=_PRESET)
    assert absent.status_code == 404
    assert await _used_by(space) == {}
