"""Domaine des contrats d'une source : présélectionné à l'exposition d'un contrat collecté
(Gael, 19/12/2026 : « Dans les Sources ajoute un paramètre dans la configuration pour
associer un domaine. s'il est renseigné dans l'exposition tu le remplis par défaut »).

Exemples inventés : une boutique en ligne (`boutique`, une source Git qui a collecté
`api/paniers.yaml`) dont les contrats vont dans le domaine `ventes`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.explorer import clear_caches
from ossie_studio.sources.manifest import ManifestError, dump_manifest, parse_manifest
from ossie_studio.sources.source_owner import source_contract_domain
from tests.mcp_helpers import call_tool
from tests.raw_helpers import raw_copies, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

AGENT = "agent-domaine"
_PATH = "api/paniers.yaml"
_CARTS = "openapi: 3.0.3\ninfo:\n  title: Paniers\n  version: 1.0.0\npaths: {}\n"
_GIT = """version: 2
slug: boutique
label: Boutique
type: git
connection: github
parameters: {repository: o/r, branch: main, parsers: [markdown]}
"""
_WITH_DOMAIN = _GIT + "contract_domain: ventes\n"
GIT_SOURCE: dict[str, Any] = {
    "slug": "librairie",
    "label": "Librairie",
    "type": "git",
    "connection": "github",
    "parameters": {"repository": "o/r", "branch": "main", "parsers": ["markdown"]},
}


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


def test_manifeste_porte_le_domaine_et_l_omet_sans_lui() -> None:
    manifest = parse_manifest(_WITH_DOMAIN)
    assert manifest.contract_domain == "ventes"
    assert yaml.safe_load(dump_manifest(manifest))["contract_domain"] == "ventes"
    assert "contract_domain" not in yaml.safe_load(dump_manifest(parse_manifest(_GIT)))
    # Un slug seulement : un libellé ou une liste est refusé, nommé.
    for bad in ("Ventes en ligne", "[1]"):
        with pytest.raises(ManifestError) as refused:
            parse_manifest(_GIT + f"contract_domain: {bad}\n")
        assert refused.value.fields == ["contract_domain_invalid"]


def test_domaine_lu_pour_l_exposition(tmp_path: Path) -> None:
    (tmp_path / "sources/boutique").mkdir(parents=True)
    (tmp_path / "sources/boutique/manifest.yaml").write_text(_WITH_DOMAIN)
    assert source_contract_domain(tmp_path, "boutique") == "ventes"
    for source in ("absente", "../x", ""):
        assert source_contract_domain(tmp_path, source) == ""


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, {"sources/boutique/manifest.yaml": _WITH_DOMAIN})
    await store_source_raw(
        app,
        api_space.space_id,
        "boutique",
        raw_copies({_PATH: ("openapi", _CARTS)}, versions={_PATH: "1.0.0"}),
    )
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('domaine', $1, true) "
            "RETURNING id",
            ["expose_contract", "declare_source", "update_source"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def test_declarer_modifier_retirer_le_domaine(space: ApiSpace) -> None:
    declared = await space.client.post(
        f"{space.base}/sources", json={**GIT_SOURCE, "contract_domain": "catalogue"}
    )
    assert declared.status_code == 201, declared.text
    assert declared.json()["contract_domain"] == "catalogue"
    url = f"{space.base}/sources/librairie"
    update = {k: GIT_SOURCE[k] for k in ("label", "connection", "parameters")}
    # Absent du corps : gardé.
    kept = await space.client.put(url, json=update)
    assert kept.json()["contract_domain"] == "catalogue"
    removed = await space.client.put(url, json={**update, "contract_domain": ""})
    assert removed.status_code == 200, removed.text
    assert removed.json()["contract_domain"] is None
    refused = await space.client.put(url, json={**update, "contract_domain": "Pas un slug"})
    assert refused.status_code == 400, refused.text


async def test_la_fenetre_d_exposition_recoit_le_domaine(space: ApiSpace) -> None:
    response = await space.client.get(
        f"{space.base}/contrats/exposer/proposition", params={"source": "boutique", "path": _PATH}
    )
    assert response.status_code == 200, response.text
    assert response.json()["source_domain"] == "ventes"


async def _tool(app: FastAPI, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
    result = await call_tool(app, AGENT, name, args)
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def test_agent_expose_dans_le_domaine_de_la_source(app: FastAPI, space: ApiSpace) -> None:
    args = {"space": space.space_id, "source": "boutique", "path": _PATH, "version": "v1"}
    error, created = await _tool(
        app, "expose_contract", {**args, "contrat": "PANIERS", "name": "Paniers"}
    )
    assert not error, created
    assert created["contract"]["domain"] == "ventes"


async def test_agent_ecrit_le_domaine_d_une_source(app: FastAPI, space: ApiSpace) -> None:
    base = {"space": space.space_id}
    error, declared = await _tool(
        app, "declare_source", {**base, **GIT_SOURCE, "contract_domain": "catalogue"}
    )
    assert not error, declared
    assert declared["source"]["contract_domain"] == "catalogue"
    update = {**base, "source": "librairie", "label": "Librairie", "connection": "github"}
    update["parameters"] = GIT_SOURCE["parameters"]
    error, kept = await _tool(app, "update_source", update)
    assert not error and kept["source"]["contract_domain"] == "catalogue"
    error, removed = await _tool(app, "update_source", {**update, "contract_domain": ""})
    assert not error and removed["source"]["contract_domain"] is None
