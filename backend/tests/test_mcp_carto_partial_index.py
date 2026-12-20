"""Recherche par relation dans l'index sans charger toute la cartographie (ticket
35cfae90) : les filtres `source`, `cible` et `voisin_de` de `list_documents` sur
`carto_objet` ne lisent que la partie de la cartographie qu'ils consultent
(`cartographie/indexed.partial`), et rendent exactement ce que rend la cartographie
entière, dans la vue publiée comme dans le brouillon.

Le jeu mêle les cas où une lecture partielle pourrait se tromper : clé seule portée par
deux types, extrémité écrite avec ou sans type, extrémité absente, relation vers une
relation, relation d'un objet vers lui-même, deux fichiers pour le même identifiant (le
premier dans l'ordre des chemins l'emporte), fichier illisible ; et du bruit : des objets
et des relations qui ne touchent pas les objets cherchés.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.authz.kind_rights import KindRights, ProfileGrant, carto_kind
from ossie_studio.doc_index import search
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.mcp_surface import document_type_lists as lists
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.document_type_base import DocumentError, ListQuery
from ossie_studio.mcp_surface.document_types import _carto_objets_listed
from tests.space_fixture import ApiSpace, draft_write, forge_edit, make_api_space
from tests.test_mcp_cartographie import AGENT, KEY, _ok

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "processus": ("Processus", "BusinessProcess"),
    "serveur": ("Serveur", "Node"),
    "flux": ("Flux", "Flow"),
    "association": ("Association", "Association"),
}

OBJECTS = {
    "application": ["A1", "A2", "A3", "A4", "A5", "A6", "DOUBLON"],
    "processus": ["P1", "DOUBLON"],
    "serveur": ["S1"],
}

RELATIONS = {
    # chemin (sans répertoire ni suffixe) : (type, clé, source, cible)
    "f12": ("flux", "F12", "A1", "A2"),
    # Même identifiant `flux/F12`, chemin trié avant `f12.yaml` : c'est lui qui compte.
    "f12-copie": ("flux", "F12", "A6", "A1"),
    "f23": ("flux", "F23", "application/A2", "application/A3"),
    "f31": ("flux", "F31", "A3", "A1"),
    "f14": ("flux", "F14", "A1", "A4"),
    "f45": ("flux", "F45", "A4", "serveur/S1"),
    "x1": ("association", "X1", "flux/F12", "P1"),
    # Clé seule portée par deux types : l'extrémité ne se résout pas.
    "fdbl": ("flux", "FDBL", "DOUBLON", "A1"),
    "fdbl2": ("flux", "FDBL2", "processus/DOUBLON", "A2"),
    "fself": ("flux", "FSELF", "A5", "A5"),
    "fdang": ("flux", "FDANG", "A5", "application/ABSENTE"),
}

NOISE = 120


def _object(type_slug: str, key: str, source: str | None = None, target: str | None = None) -> str:
    text = f"cle: {key}\ntype: {type_slug}\nnom: Nom de {key}\n"
    if source is not None:
        text += f"source: {source}\ncible: {target}\n"
    return text


def _files() -> dict[str, str | None]:
    files: dict[str, str | None] = {
        f"cartographie/types/{slug}.schema.yaml": f"title: {title}\nx-archimate: {arch}\n"
        "type: object\n"
        for slug, (title, arch) in TYPES.items()
    }
    for type_slug, keys in OBJECTS.items():
        for key in keys:
            files[f"cartographie/objets/{type_slug}/{key.lower()}.yaml"] = _object(type_slug, key)
    for stem, (type_slug, key, source, target) in RELATIONS.items():
        files[f"cartographie/objets/{type_slug}/{stem}.yaml"] = _object(
            type_slug, key, source, target
        )
    files["cartographie/objets/flux/fbad.yaml"] = "cle: FBAD\nsource: [A1\n"
    for n in range(NOISE):
        key = f"N{n:04d}"
        files[f"cartographie/objets/application/{key.lower()}.yaml"] = _object("application", key)
        if n:
            files[f"cartographie/objets/flux/fn{n:04d}.yaml"] = _object(
                "flux", f"FN{n:04d}", f"N{n - 1:04d}", f"application/{key}"
            )
    return files


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _files())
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


async def _list(app: FastAPI, space: ApiSpace, token: str = KEY, **args: Any) -> dict[str, Any]:
    return await _ok(app, token, "list_documents", space, document_type="carto_objet", **args)


async def _draft_edits(app: FastAPI, space: ApiSpace) -> None:
    """Le brouillon : une relation nouvelle, une relation déviée, une relation supprimée."""
    flux = "cartographie/objets/flux"
    new = {"cle": "FNEW", "type": "flux", "nom": "Nouveau", "source": "A2", "cible": "A6"}
    moved = {"cle": "F31", "type": "flux", "nom": "Dévié", "source": "A3", "cible": "A6"}
    await draft_write(app, space, f"{flux}/fnew.yaml", new)
    await draft_write(app, space, f"{flux}/f31.yaml", moved)
    await draft_write(app, space, f"{flux}/f14.yaml", None)


async def _views(app: FastAPI, space: ApiSpace) -> dict[str, ViewKey]:
    """Les deux vues de l'index, tenues à jour par un premier appel à la primitive."""
    await _list(app, space, filters={"source": "A1"})
    await _list(app, space, AGENT, filters={"source": "A1"}, view="draft")
    async with app.state.pool.acquire() as conn:
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    space_id, branch_id = uuid.UUID(space.space_id), uuid.UUID(space.branch_id)
    return {
        "publiée": ViewKey(space_id, branch_id),
        "brouillon": ViewKey(space_id, branch_id, admin_id),
    }


QUERIES: list[tuple[dict[str, Any], dict[str, Any]]] = [
    # (filtres, identité partielle)
    ({"source": "A1"}, {}),
    ({"source": "application/A1"}, {}),
    ({"cible": "A1"}, {}),
    ({"cible": "application/A2"}, {}),
    ({"source": "A1", "cible": "A2"}, {}),
    ({"source": "A3", "cible": "A6"}, {}),
    ({"source": "DOUBLON"}, {}),
    ({"source": "processus/DOUBLON"}, {}),
    ({"cible": "application/ABSENTE"}, {}),
    ({"source": "A5"}, {}),
    ({"cible": "A5"}, {}),
    ({"source": "INCONNU"}, {}),
    ({"source": "flux/F12"}, {}),
    ({"source": "A6"}, {}),
    ({"cible": "serveur/S1", "nature": "relation"}, {}),
    ({"cible": "A1", "archimate": "Flow"}, {}),
    ({"voisin_de": "application/A1"}, {}),
    ({"voisin_de": "A1", "profondeur": "2"}, {}),
    ({"voisin_de": "application/A1", "profondeur": "3"}, {}),
    ({"voisin_de": "application/A2", "profondeur": "3"}, {"type": "flux"}),
    ({"voisin_de": "application/A1", "profondeur": "2", "voisin_type": "application"}, {}),
    ({"voisin_de": "A5", "profondeur": "2"}, {}),
    ({"voisin_de": "flux/F12", "profondeur": "2"}, {}),
    ({"voisin_de": "serveur/S1", "profondeur": "3"}, {}),
    ({"voisin_de": "application/ISOLE"}, {}),
    ({"voisin_de": "application/N0050", "profondeur": "3"}, {}),
]

REFUSED: list[dict[str, Any]] = [
    {"voisin_de": "DOUBLON"},
    {"voisin_de": "A1", "source": "A2"},
]


def _outcome(snap: Snapshot, query: ListQuery) -> tuple[Any, ...]:
    try:
        items = lists.carto_objects_indexed(snap, query)
    except DocumentError as exc:
        return ("refus", exc.code, exc.field, exc.message)
    return list(items), getattr(items, "facts", None)


async def _both(
    conn: asyncpg.Connection, key: ViewKey, query: ListQuery
) -> tuple[Snapshot, Snapshot]:
    whole = await search.snapshot(conn, key, ("carto_type", "carto_objet"))
    part = await lists.carto_objects_snapshot(conn, key, query)
    assert part is not None
    return whole, part


def _objects(snap: Snapshot) -> set[str]:
    return {d.path for d in snap.of("carto_objet")}


# --- Concordance stricte -------------------------------------------------------------------


async def test_critere_1_concordance_vue_publiee_et_brouillon(
    app: FastAPI, space: ApiSpace
) -> None:
    await _draft_edits(app, space)
    views = await _views(app, space)
    hidden = KindRights(
        (ProfileGrant(frozenset({"cartographie:read"}), {carto_kind("application", False): ()}),)
    )
    async with app.state.pool.acquire() as conn:
        for name, key in views.items():
            for filters, identity in [*QUERIES, *((f, {}) for f in REFUSED)]:
                query = ListQuery(identity, filters)
                whole, part = await _both(conn, key, query)
                expected = _outcome(whole, query)
                assert _outcome(part, query) == expected, (name, filters, identity)
                if expected[0] == "refus":
                    continue
                items = expected[0]
                # Les droits par type relisent les extrémités : mêmes réponses aussi.
                assert _carto_objets_listed(part, None, items, hidden) == _carto_objets_listed(
                    whole, None, items, hidden
                ), (name, filters)
                assert len(_objects(part)) < len(_objects(whole)) / 4, (name, filters)


async def test_critere_1_le_brouillon_compte(app: FastAPI, space: ApiSpace) -> None:
    await _draft_edits(app, space)
    published = await _list(app, space, filters={"cible": "A6"})
    draft = await _list(app, space, AGENT, filters={"cible": "A6"}, view="draft")
    assert {d["identity"]["key"] for d in published["documents"]} == set()
    assert {d["identity"]["key"] for d in draft["documents"]} == {"FNEW", "F31"}
    gone = await _list(app, space, AGENT, filters={"source": "A1"}, view="draft")
    # F14 supprimée dans le brouillon ; F12 est la copie (A6 → A1), pas une source de A1.
    assert {d["identity"]["key"] for d in gone["documents"]} == set()


async def test_critere_3_une_ecriture_du_brouillon_se_voit_aussitot(
    app: FastAPI, space: ApiSpace
) -> None:
    before = await _list(app, space, AGENT, filters={"voisin_de": "application/A4"}, view="draft")
    assert {d["identity"]["key"] for d in before["documents"]} == {"F14", "F45"}
    added = {"cle": "F64", "type": "flux", "nom": "Ajout", "source": "A6", "cible": "A4"}
    await draft_write(app, space, "cartographie/objets/flux/f64.yaml", added)
    after = await _list(app, space, AGENT, filters={"voisin_de": "application/A4"}, view="draft")
    assert {d["identity"]["key"] for d in after["documents"]} == {"F14", "F45", "F64"}


# --- Ce qui est lu --------------------------------------------------------------------------


async def test_critere_2_seuls_les_objets_consultes_sont_lus(app: FastAPI, space: ApiSpace) -> None:
    key = (await _views(app, space))["publiée"]
    async with app.state.pool.acquire() as conn:
        part = await lists.carto_objects_snapshot(conn, key, ListQuery({}, {"source": "A4"}))
    assert part is not None
    # F45 et l'objet cherché, l'autre extrémité, la relation qui arrive sur A4 (F14) et son
    # autre bout ; aucun objet du bruit.
    assert _objects(part) == {
        "cartographie/objets/application/a4.yaml",
        "cartographie/objets/flux/f45.yaml",
        "cartographie/objets/serveur/s1.yaml",
        "cartographie/objets/flux/f14.yaml",
        "cartographie/objets/application/a1.yaml",
    }
    assert {d.document_type for d in part.docs} == {"carto_type", "carto_objet"}


async def test_sans_filtre_par_relation_la_liste_lit_tout(app: FastAPI, space: ApiSpace) -> None:
    key = (await _views(app, space))["publiée"]
    async with app.state.pool.acquire() as conn:
        for filters in ({}, {"nature": "relation"}, {"archimate": "Flow"}):
            assert await lists.carto_objects_snapshot(conn, key, ListQuery({}, filters)) is None
