"""La liste des liens d'objets de cartographie (`list_documents`, type `carto_liens`).

Ticket 7f7d3740 : la liste répondait une erreur serveur, avec ou sans filtre. Le type n'avait
aucun lister (ni fichiers ni index) : `list_documents` tombait sur son `assert`, que le
serveur MCP rendait « Internal server error ».

Jeu : une boutique en ligne. Le site envoie un flux au paiement et un au stock ; le stock en
envoie un au paiement, sans aucun lien. Les liens du premier flux sont publiés, ceux du
second posés dans le brouillon ; deux fichiers de liens sont invalides (YAML cassé, objet
absent).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.document_types import DOCUMENT_TYPES
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space
from tests.test_mcp_cartographie import AGENT, KEY, _ok

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "flux": ("Flux", "Flow"),
}

OBJECTS = {
    "APP-SITE": "Site de vente",
    "APP-PAIEMENT": "Paiement",
    "APP-STOCK": "Stock",
}

RELATIONS = {
    "FLX-COMMANDE": ("APP-SITE", "APP-PAIEMENT", "Paie la commande"),
    "FLX-RESERVATION": ("APP-SITE", "APP-STOCK", "Réserve les articles"),
    "FLX-REAPPRO": ("APP-STOCK", "APP-PAIEMENT", "Paie le réassort"),
}

LINKS_DIR = "cartographie/liens/flux"


def _carto() -> dict[str, str | None]:
    files: dict[str, str | None] = {
        f"cartographie/types/{slug}.schema.yaml": (
            f"title: {title}\nx-archimate: {arch}\ntype: object\n"
        )
        for slug, (title, arch) in TYPES.items()
    }
    for key, name in OBJECTS.items():
        files[f"cartographie/objets/application/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: application\nnom: {name}\n"
        )
    for key, (source, target, name) in RELATIONS.items():
        files[f"cartographie/objets/flux/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: flux\nsource: {source}\ncible: {target}\nnom: {name}\n"
        )
    return files


async def _space(app: FastAPI, client: AsyncClient, tmp_path: Path, links: bool) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    files = _carto()
    if links:
        files[f"{LINKS_DIR}/flx-commande.yaml"] = (
            "version: 1\ncontrats:\n- contrat: CTR-PAIEMENT\n  operation: POST /paiements\n"
            "documentation:\n- document: architecture/paiement\n"
        )
        # Deux fichiers invalides : l'un illisible, l'autre sans objet.
        files[f"{LINKS_DIR}/flx-reappro.yaml"] = "version: 1\ncontrats: [ouvert\n"
        files[f"{LINKS_DIR}/flx-absent.yaml"] = "version: 1\ncontrats:\n- contrat: CTR-X\n"
    forge_edit(api_space, files)
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=lecture),
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=lecture, user_id=admin_id, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await _space(app, client, tmp_path, links=True)


async def _links(app: FastAPI, space: ApiSpace, token: str = KEY, **args: Any) -> dict[str, Any]:
    return await _ok(app, token, "list_documents", space, document_type="carto_liens", **args)


def _keys(listing: dict[str, Any]) -> list[str]:
    return [d["identity"]["key"] for d in listing["documents"]]


async def _draft_reservation(app: FastAPI, space: ApiSpace) -> None:
    await draft_write(
        app,
        space,
        f"{LINKS_DIR}/flx-reservation.yaml",
        {"version": 1, "contrats": [{"contrat": "CTR-STOCK"}]},
    )


# --- Ticket 7f7d3740 ------------------------------------------------------------------------


def test_tout_type_de_document_a_une_liste() -> None:
    # La cause du bug : un type sans lister tombe sur l'`assert` de `list_documents`.
    missing = [
        d.name
        for d in DOCUMENT_TYPES
        if d.lister is None and d.index_lister is None and not d.reads_source_code
    ]
    assert missing == []


async def test_espace_sans_lien_liste_vide(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    empty = await _space(app, client, tmp_path, links=False)
    found = await _links(app, empty)
    assert (found["total"], found["documents"]) == (0, [])
    assert "warnings" not in found


async def test_les_trois_appels_du_constat_repondent(app: FastAPI, space: ApiSpace) -> None:
    await _draft_reservation(app, space)
    # Sans filtre en vue `draft`, avec l'identité {type: flux}, avec une limite.
    draft = await _links(app, space, AGENT, view="draft")
    by_type = await _links(app, space, AGENT, view="draft", identity={"type": "flux"})
    limited = await _links(app, space, AGENT, view="draft", limit=50)
    for found in (draft, by_type, limited):
        assert _keys(found) == ["FLX-COMMANDE", "FLX-RESERVATION"]


async def test_publie_et_brouillon(app: FastAPI, space: ApiSpace) -> None:
    await _draft_reservation(app, space)
    published = await _links(app, space)
    assert _keys(published) == ["FLX-COMMANDE"]
    [commande] = published["documents"]
    assert commande["identity"] == {"type": "flux", "key": "FLX-COMMANDE"}
    assert commande["name"] == "Paie la commande"
    assert commande["path"] == f"{LINKS_DIR}/flx-commande.yaml"
    assert commande["version"]
    assert "unpublished" not in commande
    # Le contenu des sections : pas besoin de relire chaque document.
    assert commande["contrats"] == [{"contrat": "CTR-PAIEMENT", "operation": "POST /paiements"}]
    assert commande["datasets"] == []
    assert commande["documentation"] == [{"document": "architecture/paiement"}]

    draft = await _links(app, space, AGENT, view="draft")
    reservation = draft["documents"][1]
    assert reservation["identity"] == {"type": "flux", "key": "FLX-RESERVATION"}
    assert reservation["unpublished"] is True


async def test_un_fichier_invalide_ne_fait_pas_tomber_la_liste(
    app: FastAPI, space: ApiSpace
) -> None:
    found = await _links(app, space)
    assert _keys(found) == ["FLX-COMMANDE"]
    warnings = {(w["path"], w["code"]) for w in found["warnings"]}
    assert warnings == {
        (f"{LINKS_DIR}/flx-reappro.yaml", "object_links_unreadable"),
        (f"{LINKS_DIR}/flx-absent.yaml", "object_links_orphan"),
    }
    # Chaque avertissement dit ce qui ne va pas.
    assert all(w["message"] for w in found["warnings"])
