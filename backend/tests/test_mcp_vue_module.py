"""Le type de document en lecture seule « vue_module » (epic « Primitives MCP — lectures
communes », ticket 34bfd05b) : la personnalisation d'affichage d'un module
(`<clé du module>.view.yaml`), lue telle que l'Explorateur la dessine ; jamais écrite
par un agent (l'écran choisit les ancres, les liens viennent du module collecté).

Depuis la bascule (ticket 1e5b3664), les ancres choisies vivent dans le dépôt, sous
`sources/<source>/views/` ; les liens se calculent depuis le module en base. Un
`.view.yaml` resté sous `raw/` (dépôt ou base) n'est pas lu."""

# L'espace de test de la cartographie applicative (fixture `space`) est repris tel quel :
# ses paramètres portent le nom de la fixture importée.
# ruff: noqa: F811

from __future__ import annotations

import json
from typing import Any

import asyncpg
from fastapi import FastAPI

from ossie_studio.doc_index.extract import index_file
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface import write_guide
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.parsers.application import DEFAULT_LINK, module_key, view_file
from ossie_studio.parsers.conventions import dump_schema, schema_file
from tests.mcp_helpers import call_tool
from tests.raw_helpers import collect_raw
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_mcp_application import AGENT, KEY, PROJECTS, RAW, space  # noqa: F401

VIEWS = "sources/boutique/views"

API = module_key(PROJECTS["Api"])
INFRA = module_key(PROJECTS["Infra"])
WORKER = module_key(PROJECTS["Worker"])
DOMAIN_ID = schema_file(module_key(PROJECTS["Domain"]))
APPLICATION_ID = schema_file(module_key(PROJECTS["Application"]))
BOTTOM = {"side": "bottom", "at": 0.25}


API_VIEW = dump_schema({"links": {APPLICATION_ID: {"from": BOTTOM, "to": "auto"}}})


async def _views(app: FastAPI, space: ApiSpace) -> None:
    """Api : une ancre choisie vers Application, pas d'entrée vers Domain ; Worker : un
    fichier d'avant la bascule, tout en `auto` ; Infra : pas de fichier. Travail humain,
    dans le dépôt de l'espace sous `views/` (ticket 1e5b3664)."""
    del app
    forge_edit(
        space,
        {
            f"{VIEWS}/{view_file(API)}": API_VIEW,
            f"{VIEWS}/{view_file(WORKER)}": dump_schema({"links": {DOMAIN_ID: DEFAULT_LINK}}),
        },
    )


def _ids(space: ApiSpace) -> dict[str, Any]:
    return {"space_id": space.space_id, "branch_id": space.branch_id}


async def _read(app: FastAPI, space: ApiSpace, module: str) -> tuple[bool, dict[str, Any]]:
    result = await call_tool(
        app,
        KEY,
        "read_document",
        {
            **_ids(space),
            "document_type": "vue_module",
            "identity": {"source": "boutique", "module": module},
        },
    )
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def test_lire_les_ancres_choisies_et_auto_pour_les_autres(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 1 : les ancres enregistrées, et `auto` pour un lien sans entrée."""
    await _views(app, space)
    error, data = await _read(app, space, API)
    assert not error, data
    assert data["path"] == f"{VIEWS}/{view_file(API)}"
    assert data["version"] == git_blob_sha(API_VIEW.encode("utf-8"))
    assert data["identity"] == {"source": "boutique", "module": API}
    # Les liens du module vers les modules de la source (le projet externe n'en a pas).
    assert data["content"] == {
        "links": {
            APPLICATION_ID: {"from": BOTTOM, "to": "auto"},
            DOMAIN_ID: DEFAULT_LINK,
        }
    }
    # Le nom du schéma du module vaut sa clé.
    error, by_schema = await _read(app, space, schema_file(API))
    assert not error and by_schema["content"] == data["content"]


async def test_un_module_sans_vue_rend_tout_en_auto(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2 : pas de `.view.yaml`, pas d'erreur."""
    error, data = await _read(app, space, INFRA)
    assert not error, data
    assert data["content"] == {"links": {DOMAIN_ID: DEFAULT_LINK}}
    assert data["path"] == f"{VIEWS}/{view_file(INFRA)}" and data["version"] == ""
    # Un module inconnu, une clé qui n'est pas celle d'un module.
    error, body = await _read(app, space, "module-inconnu")
    assert error and body["error"] == "document_not_found"
    error, body = await _read(app, space, "commande")
    assert error and body["error"] == "write_identity_invalid"


async def test_une_vue_illisible_est_signalee(app: FastAPI, space: ApiSpace) -> None:
    forge_edit(space, {f"{VIEWS}/{view_file(API)}": "links: [ouvert\n"})
    error, body = await _read(app, space, API)
    assert error and body["error"] == "view_invalid"
    assert body["aide"] == {"primitive": "describe_standard", "standard": "vue-module"}


async def test_lister_les_modules_aux_ancres_choisies(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : seuls les modules qui ont au moins une ancre choisie."""
    await _views(app, space)
    result = await call_tool(
        app,
        KEY,
        "list_documents",
        {**_ids(space), "document_type": "vue_module", "identity": {"source": "boutique"}},
    )
    assert not result.is_error, result.content[0].text
    [api] = result.structured_content["documents"]
    assert api["identity"] == {"source": "boutique", "module": API}
    assert api["title"] == "Boutique.Api"
    assert (api["anchors"], api["links"]) == (1, [APPLICATION_ID])
    assert api["path"] == f"{VIEWS}/{view_file(API)}"
    assert api["version"] == git_blob_sha(API_VIEW.encode("utf-8"))


async def test_une_vue_restee_sous_raw_est_ignoree(app: FastAPI, space: ApiSpace) -> None:
    """Ticket 1e5b3664 (remplace « la personne l'emporte sur la base », ticket 69c297b7) :
    un `.view.yaml` sous `raw/`, en base (collecte d'avant la bascule) ou dans le dépôt,
    n'est lu ni par la lecture ni par la liste."""
    await _views(app, space)
    moved = dump_schema({"links": {DOMAIN_ID: {"from": "auto", "to": BOTTOM}}})
    await collect_raw(app, space, {f"{RAW}/{view_file(INFRA)}": moved})
    forge_edit(space, {f"{RAW}/{view_file(WORKER)}": moved})
    for module in (INFRA, WORKER):
        error, data = await _read(app, space, module)
        assert not error, data
        assert data["content"] == {"links": {DOMAIN_ID: DEFAULT_LINK}}
        assert data["path"] == f"{VIEWS}/{view_file(module)}"
    result = await call_tool(
        app,
        KEY,
        "list_documents",
        {**_ids(space), "document_type": "vue_module", "identity": {"source": "boutique"}},
    )
    listed = {d["identity"]["module"]: d for d in result.structured_content["documents"]}
    assert set(listed) == {API}


async def test_une_vue_ne_s_ecrit_pas(app: FastAPI, space: ApiSpace) -> None:
    """Critère 4 : write_documents et patch_document refusés ; le message nomme
    l'Explorateur et collect_source."""
    await _views(app, space)
    async with app.state.pool.acquire() as conn:
        writer = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('w', $1, true) "
            "RETURNING id",
            ["write_documents", "patch_document"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(kind="oauth", ref="w", agent_profile_id=writer, user_id=admin_id)

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == "writer" else None

    app.state.mcp_resolvers.append(resolver)
    identity = {"source": "boutique", "module": API}
    document = {"document_type": "vue_module", "identity": identity, "content": {"links": {}}}
    result = await call_tool(
        app, "writer", "write_documents", {**_ids(space), "message": "x", "documents": [document]}
    )
    [refusal] = json.loads(result.content[0].text)["errors"]
    assert refusal["code"] == "document_type_read_only"
    assert "Explorateur" in refusal["message"] and "collect_source" in refusal["message"]
    assert refusal["aide"] == {"primitive": "describe_standard", "standard": "vue-module"}
    _error, read = await _read(app, space, API)
    result = await call_tool(
        app,
        "writer",
        "patch_document",
        {
            **_ids(space),
            "message": "x",
            "document_type": "vue_module",
            "identity": identity,
            "version": read["version"],
            "operations": [{"op": "set", "path": f"$.links['{DOMAIN_ID}'].to", "value": "auto"}],
        },
    )
    assert result.is_error
    [refusal] = json.loads(result.content[0].text)["errors"]
    assert refusal["code"] == "document_type_read_only"
    assert "Explorateur" in refusal["message"] and "collect_source" in refusal["message"]


async def test_list_document_types_la_montre_lisible_et_non_ecrivable(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 5."""
    kinds = await call_tool(app, AGENT, "list_document_types", {})
    listed = {k["document_type"]: k for k in kinds.structured_content["document_types"]}
    view = listed["vue_module"]
    assert view["writable"] is False and view["write_capability"] is None
    assert view["read_capability"] == "sources:read"
    assert view["produced_by"] == ["collect_source"]
    assert [f["name"] for f in view["identity"]] == ["source", "module"]
    standard = write_guide.standards()["vue-module"]
    assert standard["title"] and "Explorer" in standard["markdown"]


def test_l_index_reconnait_une_vue_de_module() -> None:
    found = index_file("sources/boutique/views/module-boutique-api.view.yaml", b"links: {}\n")
    [document] = found.documents
    assert (document.document_type, document.identity) == (
        "vue_module",
        {"source": "boutique", "module": "module-boutique-api"},
    )
    # Sous raw/ : plus une vue de module (ticket 1e5b3664).
    old = index_file("sources/boutique/raw/module-boutique-api.view.yaml", b"links: {}\n")
    assert "vue_module" not in {d.document_type for d in old.documents}
