"""Filtrer la liste des contrats par propriétaire (ticket 67f86d80).

Règle de Gael (18/12/2026) : le côté serveur d'une API est le propriétaire du contrat. Le
filtre `proprietaire` prend la référence « type/CLÉ » de l'objet, comme `source` / `cible`
des objets de la cartographie ; `sans_proprietaire` rend les contrats qui n'en ont pas.

Jeu : une boutique en ligne. Le site et le paiement sont des applications ; deux contrats
appartiennent au site (l'un OpenAPI, l'autre GraphQL), un au paiement, un n'a pas de
propriétaire. Un cinquième reçoit le site pour propriétaire dans le brouillon seulement.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space
from tests.test_mcp_cartographie import AGENT, KEY, _ok, _refused

_APP_TYPE = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\nx-source-owner: true\n"
)


def _manifest(key: str, fmt: str = "openapi", owner: str | None = None) -> str:
    text = f"cle: {key}\nnom: API {key}\nformat: {fmt}\n"
    return text + (f"proprietaire: {owner}\n" if owner else "")


def _path(key: str) -> str:
    return f"contrats/ventes.{key.lower()}.contrat.yaml"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            "cartographie/types/application.schema.yaml": _APP_TYPE,
            "cartographie/objets/application/app-site.yaml": (
                "cle: APP-SITE\ntype: application\nnom: Site de vente\n"
            ),
            "cartographie/objets/application/app-paiement.yaml": (
                "cle: APP-PAIEMENT\ntype: application\nnom: Paiement\n"
            ),
            _path("CTR-PANIER"): _manifest("CTR-PANIER", owner="application/APP-SITE"),
            _path("CTR-CATALOGUE"): _manifest(
                "CTR-CATALOGUE", "graphql", owner="application/APP-SITE"
            ),
            _path("CTR-PAIEMENT"): _manifest("CTR-PAIEMENT", owner="application/APP-PAIEMENT"),
            _path("CTR-AVIS"): _manifest("CTR-AVIS"),
            _path("CTR-LIVRAISON"): _manifest("CTR-LIVRAISON"),
        },
    )
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=lecture, issuer_id=admin_id),
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=lecture, user_id=admin_id, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _contracts(
    app: FastAPI, space: ApiSpace, token: str = KEY, **args: Any
) -> dict[str, Any]:
    return await _ok(app, token, "list_documents", space, document_type="contrat", **args)


def _keys(listing: dict[str, Any]) -> list[str]:
    return [d["identity"]["key"] for d in listing["documents"]]


async def test_filtre_declare_dans_list_document_types(app: FastAPI, space: ApiSpace) -> None:
    kinds = (await call_tool(app, KEY, "list_document_types", {})).structured_content[
        "document_types"
    ]
    contrat = next(k for k in kinds if k["document_type"] == "contrat")
    filters = {f["name"]: f for f in contrat["list_filters"]}
    assert {"format", "proprietaire", "sans_proprietaire"} <= set(filters)
    assert "type/KEY" in filters["proprietaire"]["description"]
    assert filters["sans_proprietaire"]["choices"] == ["true"]


async def test_proprietaire_publie_et_brouillon(app: FastAPI, space: ApiSpace) -> None:
    site = {"proprietaire": "application/APP-SITE"}
    published = await _contracts(app, space, filters=site)
    assert _keys(published) == ["CTR-CATALOGUE", "CTR-PANIER"]
    # Chaque contrat rendu montre son propriétaire.
    assert {d["proprietaire"] for d in published["documents"]} == {"application/APP-SITE"}

    # Un propriétaire posé dans le brouillon compte en vue `draft`, pas en vue publiée.
    await draft_write(
        app,
        space,
        _path("CTR-LIVRAISON"),
        {"cle": "CTR-LIVRAISON", "nom": "API", "format": "openapi",
         "proprietaire": "application/APP-SITE"},
    )  # fmt: skip
    draft = await _contracts(app, space, AGENT, view="draft", filters=site)
    assert _keys(draft) == ["CTR-CATALOGUE", "CTR-LIVRAISON", "CTR-PANIER"]
    assert _keys(await _contracts(app, space, filters=site)) == ["CTR-CATALOGUE", "CTR-PANIER"]


async def test_se_combine_avec_format(app: FastAPI, space: ApiSpace) -> None:
    found = await _contracts(
        app, space, filters={"proprietaire": "application/APP-SITE", "format": "graphql"}
    )
    assert _keys(found) == ["CTR-CATALOGUE"]


async def test_objet_inexistant_liste_vide_et_forme_refusee(app: FastAPI, space: ApiSpace) -> None:
    absent = await _contracts(app, space, filters={"proprietaire": "application/APP-ABSENTE"})
    assert (absent["total"], absent["documents"]) == (0, [])
    refused = await _refused(
        app,
        KEY,
        "list_documents",
        space,
        document_type="contrat",
        filters={"proprietaire": "APP-SITE"},
    )
    assert refused["error"] == "list_filter_invalid"
    assert refused["expected"] == "type/KEY"
    assert "type/CLÉ" in refused["message"]


async def test_casse_comme_source_et_cible(app: FastAPI, space: ApiSpace) -> None:
    # `source` / `cible` comparent la référence telle quelle : une clé en minuscules ne
    # désigne aucun objet, la liste est vide (pas d'erreur).
    lower = "application/app-site"
    objects = await _ok(
        app, KEY, "list_documents", space, document_type="carto_objet", filters={"source": lower}
    )
    assert objects["documents"] == []
    found = await _contracts(app, space, filters={"proprietaire": lower})
    assert found["documents"] == []


async def test_sans_proprietaire(app: FastAPI, space: ApiSpace) -> None:
    found = await _contracts(app, space, filters={"sans_proprietaire": "true"})
    assert _keys(found) == ["CTR-AVIS", "CTR-LIVRAISON"]
    assert all(d["proprietaire"] is None for d in found["documents"])
    refused = await _refused(
        app,
        KEY,
        "list_documents",
        space,
        document_type="contrat",
        filters={"sans_proprietaire": "true", "proprietaire": "application/APP-SITE"},
    )
    assert refused["error"] == "list_filter_invalid"
