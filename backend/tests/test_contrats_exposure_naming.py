"""Exposer un contrat : nom et clé calculés par la règle de la source, contrat existant
reconnu par la clé (ticket docflow 1ffc4aab, epic 88e9bd66).

Exemples inventés : une boutique en ligne (`boutique`, règle `{titre}` sans `Controller` ni
`yaml`, deux fichiers `PaniersController.yaml` ; le titre d'un contrat trouvé est ici le nom
de son fichier) et une librairie sans règle.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.contract_naming import NamingRule, effective_rule
from ossie_studio.sources.explorer import clear_caches
from ossie_studio.sources.manifest import parse_manifest
from tests.mcp_helpers import call_tool
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

AGENT = "agent-exposition"
_CARTS = "openapi: 3.0.3\ninfo:\n  title: PaniersController\n  version: 1.0.0\npaths: {}\n"
_FIRST, _SECOND = "api/PaniersController.yaml", "api/v2/PaniersController.yaml"
_SHOP_MANIFEST = """version: 2
slug: boutique
label: Boutique
type: git
connection: github
parameters: {repository: o/r, branch: main, parsers: [markdown]}
contract_naming: {template: '{titre}', remove_words: [Controller, yaml]}
"""


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {"sources/boutique/manifest.yaml": _SHOP_MANIFEST, **source_manifest("librairie")},
    )
    files = {_FIRST: ("openapi", _CARTS), _SECOND: ("openapi", _CARTS)}
    for source in ("boutique", "librairie"):
        await store_source_raw(
            app,
            api_space.space_id,
            source,
            raw_copies(files, versions={_FIRST: "1.0.0", _SECOND: "1.0.0"}),
        )
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('expo', $1, true) "
            "RETURNING id",
            ["expose_contract"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _proposal(space: ApiSpace, source: str, path: str) -> Any:
    response = await space.client.get(
        f"{space.base}/contrats/exposer/proposition", params={"source": source, "path": path}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _expose(app: FastAPI, space: ApiSpace, **args: Any) -> tuple[bool, Any]:
    result = await call_tool(app, AGENT, "expose_contract", {"space": space.space_id, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


def test_regle_effective_lue_dans_le_manifeste() -> None:
    assert effective_rule(None) is None
    rule = NamingRule("{titre}", ("Controller", "yaml"))
    assert effective_rule(parse_manifest(_SHOP_MANIFEST)) == rule
    without = _SHOP_MANIFEST.split("contract_naming:")[0]
    assert effective_rule(parse_manifest(without)) is None


async def test_ecran_nom_et_cle_de_la_regle_puis_contrat_reconnu_par_la_cle(
    space: ApiSpace,
) -> None:
    assert await _proposal(space, "boutique", _FIRST) == {
        "name": "PANIERS",
        "key": "PANIERS",
        "by_rule": True,
        "existing": None,
        "source_owner": "",
        "source_domain": "",
    }
    # Le contrat est créé sous la clé de la règle, avec un nom retouché à la main.
    created = await space.client.post(
        f"{space.base}/contrats/exposer",
        json={
            "key": "PANIERS", "name": "Paniers de la boutique", "create": True,
            "version": "v1", "source": "boutique", "path": _FIRST, "domain": "ventes",
        },
    )  # fmt: skip
    assert created.status_code == 201, created.text
    # Un autre fichier qui calcule la même clé reconnaît ce contrat, malgré le nom retouché.
    assert (await _proposal(space, "boutique", _SECOND))["existing"] == {
        "key": "PANIERS",
        "name": "Paniers de la boutique",
        "domain": "ventes",
    }


async def test_ecran_source_sans_regle(space: ApiSpace) -> None:
    body = await _proposal(space, "librairie", _FIRST)
    assert (body["by_rule"], body["existing"]) == (False, None)
    # Contrat absent du catalogue : rien à proposer, la fenêtre garde sa proposition.
    assert await _proposal(space, "boutique", "api/absent.yaml") == {
        "name": "", "key": "", "by_rule": False, "existing": None, "source_owner": "",
        "source_domain": "",
    }  # fmt: skip


async def test_mcp_expose_sans_nom_ni_cle_puis_reconnait_par_la_cle(
    app: FastAPI, space: ApiSpace
) -> None:
    error, first = await _expose(app, space, source="boutique", path=_FIRST, domain="ventes")
    assert not error, first
    assert first["contract"] == {
        "key": "PANIERS", "name": "PANIERS", "domain": "ventes", "created": True,
        "recognized_by": "", "by_rule": True, "version": "1.0.0", "view": "",
        "owner": None, "owner_from_source": False,
    }  # fmt: skip
    # Le second fichier tombe dans le même contrat ; sa version déclarée est prise, la
    # suivante est proposée.
    error, second = await _expose(app, space, source="boutique", path=_SECOND)
    assert not error, second
    assert (second["contract"]["key"], second["contract"]["created"]) == ("PANIERS", False)
    assert second["contract"]["recognized_by"] == "key"
    assert second["contract"]["version"] == "1.1.0"
    # Un fichier déjà exposé reste refusé.
    error, again = await _expose(app, space, source="boutique", path=_FIRST, domain="ventes")
    assert error and again["error"] == "contract_version_already_exposed"


async def test_mcp_creation_sans_domaine_refusee(app: FastAPI, space: ApiSpace) -> None:
    error, body = await _expose(app, space, source="boutique", path=_FIRST)
    assert error and body["error"] == "contract_domain_invalid"
