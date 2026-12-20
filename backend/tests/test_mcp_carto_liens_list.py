"""La liste des liens d'objets de cartographie (`list_documents`, type `carto_liens`).

Ticket 7f7d3740 : la liste répondait une erreur serveur, avec ou sans filtre. Le type n'avait
aucun lister (ni fichiers ni index) : `list_documents` tombait sur son `assert`, que le
serveur MCP rendait « Internal server error ».

Ticket 2c2e642c : chercher les liens de contrat par la source et la cible du flux, et par
contrat (le chemin inverse).

Jeu : une boutique en ligne. Le site envoie au paiement la commande (liens publiés) et le
remboursement (aucun fichier de liens), et au stock la réservation (liens posés dans le
brouillon). Le stock envoie au paiement un avoir (liens publiés, même contrat que la
commande) et un réassort dont le fichier de liens est illisible. Un autre fichier de liens
n'a pas d'objet.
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
    "FLX-REMBOURSEMENT": ("APP-SITE", "APP-PAIEMENT", "Rembourse"),
    "FLX-AVOIR": ("APP-STOCK", "APP-PAIEMENT", "Émet un avoir"),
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
        files[f"{LINKS_DIR}/flx-avoir.yaml"] = (
            "version: 1\ncontrats:\n- contrat: CTR-PAIEMENT\n  operation: POST /avoirs\n"
            "  schema: avoir\n  version: v2\n"
        )
        # Deux fichiers invalides : l'un illisible, l'autre sans objet.
        files[f"{LINKS_DIR}/flx-reappro.yaml"] = "version: 1\ncontrats: [ouvert\n"
        files[f"{LINKS_DIR}/flx-absent.yaml"] = "version: 1\ncontrats:\n- contrat: CTR-X\n"
    forge_edit(api_space, files)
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
        assert _keys(found) == ["FLX-AVOIR", "FLX-COMMANDE", "FLX-RESERVATION"]


async def test_publie_et_brouillon(app: FastAPI, space: ApiSpace) -> None:
    await _draft_reservation(app, space)
    published = await _links(app, space)
    assert _keys(published) == ["FLX-AVOIR", "FLX-COMMANDE"]
    commande = published["documents"][1]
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
    reservation = draft["documents"][2]
    assert reservation["identity"] == {"type": "flux", "key": "FLX-RESERVATION"}
    assert reservation["unpublished"] is True


async def test_un_fichier_invalide_ne_fait_pas_tomber_la_liste(
    app: FastAPI, space: ApiSpace
) -> None:
    found = await _links(app, space)
    assert _keys(found) == ["FLX-AVOIR", "FLX-COMMANDE"]
    warnings = {(w["path"], w["code"]) for w in found["warnings"]}
    assert warnings == {
        (f"{LINKS_DIR}/flx-reappro.yaml", "object_links_unreadable"),
        (f"{LINKS_DIR}/flx-absent.yaml", "object_links_orphan"),
    }
    # Chaque avertissement dit ce qui ne va pas.
    assert all(w["message"] for w in found["warnings"])


# --- Ticket 2c2e642c ------------------------------------------------------------------------

PAIEMENT = "application/APP-PAIEMENT"


async def test_cible_rend_les_liens_des_flux_entrants(app: FastAPI, space: ApiSpace) -> None:
    found = await _links(app, space, filters={"cible": PAIEMENT})
    # Le remboursement n'a pas de fichier de liens, le réassort un fichier illisible.
    assert _keys(found) == ["FLX-AVOIR", "FLX-COMMANDE"]
    avoir = found["documents"][0]
    assert avoir["source"]["ref"] == "application/APP-STOCK"
    assert avoir["target"]["ref"] == PAIEMENT
    assert avoir["contrats"] == [
        {"contrat": "CTR-PAIEMENT", "operation": "POST /avoirs", "schema": "avoir", "version": "v2"}
    ]


async def test_source_et_cible_en_et(app: FastAPI, space: ApiSpace) -> None:
    both = {"source": "application/APP-SITE", "cible": PAIEMENT}
    assert _keys(await _links(app, space, filters=both)) == ["FLX-COMMANDE"]
    # La clé seule, comme pour `carto_objet`, quand un seul type la porte.
    assert _keys(await _links(app, space, filters={"source": "APP-STOCK"})) == ["FLX-AVOIR"]


async def test_source_ou_cible_inexistante_liste_vide(app: FastAPI, space: ApiSpace) -> None:
    for filters in ({"source": "application/APP-ABSENTE"}, {"cible": "APP-ABSENTE"}):
        found = await _links(app, space, filters=filters)
        assert (found["total"], found["documents"]) == (0, [])


async def test_filtre_contrat_chemin_inverse(app: FastAPI, space: ApiSpace) -> None:
    found = await _links(app, space, filters={"contrat": "CTR-PAIEMENT"})
    assert _keys(found) == ["FLX-AVOIR", "FLX-COMMANDE"]
    assert _keys(await _links(app, space, filters={"contrat": "CTR-ABSENT"})) == []


async def test_lien_du_brouillon_compte_en_vue_draft_seulement(
    app: FastAPI, space: ApiSpace
) -> None:
    await _draft_reservation(app, space)
    published = await _links(app, space, filters={"contrat": "CTR-STOCK"})
    assert _keys(published) == []
    draft = await _links(app, space, AGENT, view="draft", filters={"contrat": "CTR-STOCK"})
    assert _keys(draft) == ["FLX-RESERVATION"]
    site = {"source": "application/APP-SITE"}
    assert _keys(await _links(app, space, filters=site)) == ["FLX-COMMANDE"]
    in_draft = await _links(app, space, AGENT, view="draft", filters=site)
    assert _keys(in_draft) == ["FLX-COMMANDE", "FLX-RESERVATION"]


async def test_forme_resumee_avec_les_flux_sans_lien(app: FastAPI, space: ApiSpace) -> None:
    found = await _links(app, space, filters={"cible": PAIEMENT, "resume": "true"})
    counts = {d["identity"]["key"]: d["counts"]["contrats"] for d in found["documents"]}
    assert counts == {
        "FLX-AVOIR": 1,
        "FLX-COMMANDE": 1,
        "FLX-REAPPRO": 0,
        "FLX-REMBOURSEMENT": 0,
    }
    # Des comptes, pas les listes.
    assert "contrats" not in found["documents"][0]
    assert found["documents"][0]["counts"] == {"contrats": 1, "datasets": 0, "documentation": 0}
