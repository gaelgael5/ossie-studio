"""Primitives de lecture de la surface MCP, sur un vrai dépôt git de test :
vue publiée (clé d'API) et vue brouillon (agent connecté pour une personne),
marque `unpublished`, erreurs nommées des espaces, droits par espace."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.collect_core import checksum
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from tests.mcp_helpers import call_tool
from tests.raw_helpers import collect_raw
from tests.space_connection_helpers import insert_space
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    draft_write,
    forge_edit,
    make_api_space,
)

KEY = "test-key"
AGENT = "test-agent"

CUSTOMER = {
    "title": "Customer",
    "type": "object",
    "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
}
CUSTOMER_ASSET = {
    "title": "Customer",
    "type": "object",
    "x-businessName": "Client",
    "x-description": "Une personne ou une société qui achète.",
    "properties": {"id": {"type": "integer", "x-businessName": "Identifiant"}},
}


def _manifest(slug: str, triage: list[dict[str, Any]] | None = None) -> str:
    return dump_manifest(
        SourceManifest(
            slug=slug,
            label=slug.capitalize(),
            type="git",
            connection="gh",
            parameters={"repository": "o/r", "branch": "main", "parsers": ["csharp"]},
            triage=triage or [],
        )
    )


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Espace avec, côté publié, la source « ventes » : un schéma brut retenu
    comme asset enrichi, un autre non retenu, une règle de tri. Raw en base seulement
    (aucun fichier sous raw/ dans le dépôt). Deux appelants branchés : une clé
    (Lecture) et un agent agissant pour l'administrateur."""
    api_space = await make_api_space(client, app, tmp_path)
    raw = {
        "sources/ventes/raw/customer.schema.yaml": json.dumps(CUSTOMER),
        "sources/ventes/raw/order.schema.yaml": json.dumps({"title": "Order", "properties": {}}),
    }
    forge_edit(
        api_space,
        {
            "sources/ventes/manifest.yaml": _manifest(
                "ventes", [{"target": "object-name", "pattern": "*Dto", "kind": "glob"}]
            ),
            "sources/ventes/assets/customer.schema.yaml": json.dumps(CUSTOMER_ASSET),
        },
    )
    await collect_raw(app, api_space, raw)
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


def _ids(space: ApiSpace, **extra: Any) -> dict[str, Any]:
    return {"space": space.space_id, **extra}


async def _slug(app: FastAPI, space: ApiSpace, slug: str) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE git_spaces SET slug = $1 WHERE id = $2", slug, uuid.UUID(space.space_id)
        )


async def _refusal_body(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> Any:
    result = await call_tool(app, token, name, args)
    assert result.is_error
    return json.loads(result.content[0].text)


async def _ok(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, name, args)
    assert not result.is_error, result.content[0].text
    data: dict[str, Any] = result.structured_content
    return data


async def _refusal(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> str:
    result = await call_tool(app, token, name, args)
    assert result.is_error
    return str(json.loads(result.content[0].text)["error"])


async def _draft_text(app: FastAPI, space: ApiSpace, rel: str, text: str) -> None:
    workdir = await admin_workdir(app, space)

    def write(root: Path) -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    await workdir.commit_to_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, "a", "a", "écrit", write
    )


# --- Vue publiée et vue brouillon ------------------------------------------------------


async def test_sans_view_l_agent_lit_le_publie_avec_draft_aussi_le_brouillon(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket aa19569b : `view` absent → publiée, même pour un agent connecté
    pour une personne ; `view: draft` → publiée + brouillon, marqué."""
    # Source déclarée dans le brouillon de la personne seulement.
    await _draft_text(app, space, "sources/achats/manifest.yaml", _manifest("achats"))

    published = await _ok(app, KEY, "list_documents", _ids(space, document_type="source"))
    assert published["view"] == "published"
    assert [s["identity"]["source"] for s in published["documents"]] == ["ventes"]

    by_default = await _ok(app, AGENT, "list_documents", _ids(space, document_type="source"))
    assert by_default["view"] == "published"
    assert [s["identity"]["source"] for s in by_default["documents"]] == ["ventes"]

    draft = await _ok(
        app, AGENT, "list_documents", _ids(space, document_type="source", view="draft")
    )
    assert draft["view"] == "draft"
    by_slug = {s["identity"]["source"]: s for s in draft["documents"]}
    assert set(by_slug) == {"ventes", "achats"}
    assert by_slug["achats"]["unpublished_changes"] == 1
    assert by_slug["achats"]["unpublished"] is True
    assert by_slug["ventes"]["unpublished_changes"] == 0
    assert by_slug["ventes"]["connection"] == "gh"

    # Vide ou `published` en toutes lettres : comme absent.
    empty = await _ok(app, AGENT, "list_documents", _ids(space, document_type="source", view=""))
    assert empty["view"] == "published"
    explicit = await _ok(
        app, AGENT, "list_documents", _ids(space, document_type="source", view="published")
    )
    assert explicit["view"] == "published"


async def test_view_inconnue_refusee(app: FastAPI, space: ApiSpace) -> None:
    body = await _refusal_body(
        app, AGENT, "list_documents", _ids(space, document_type="source", view="main")
    )
    assert body["error"] == "view_unsupported"
    assert body["accepted"] == ["published", "draft"]
    # Aussi sur les primitives qui ne lisent que le brouillon.
    assert await _refusal(app, AGENT, "get_my_draft", _ids(space, view="main")) == (
        "view_unsupported"
    )


async def test_cle_ne_peut_pas_demander_le_brouillon(app: FastAPI, space: ApiSpace) -> None:
    assert await _refusal(
        app, KEY, "list_documents", _ids(space, document_type="source", view="draft")
    ) == ("draft_requires_person")
    # Les primitives du brouillon ne sont même pas proposées à une clé.
    assert await _refusal(app, KEY, "get_my_draft", _ids(space)) == "primitive_forbidden"
    assert await _refusal(app, KEY, "get_publish_readiness", _ids(space)) == ("primitive_forbidden")


# --- Schémas bruts ---------------------------------------------------------------------


async def test_schemas_bruts_lus_en_base_sans_marque_du_brouillon(
    app: FastAPI, space: ApiSpace
) -> None:
    """Raw en base, par espace (ticket 69c297b7) : list_documents, read_document et
    read_schema rendent les mêmes objets et le même schéma qu'avant, la même réponse en
    brouillon et en vue publiée ; la version est l'empreinte du contenu, elle change
    avec une recollecte qui le change ; rien n'est lu sous raw/ dans le dépôt."""
    path = "sources/ventes/raw/customer.schema.yaml"
    # Ni le dépôt ni le brouillon ne font plus foi pour raw.
    await draft_write(app, space, path, {"title": "Brouillon"})
    forge_edit(space, {path: json.dumps({"title": "Dépôt"})})

    # Ticket 56f3784a : ce que rendait list_raw_schemas, par list_documents.
    raw = {"document_type": "schema_raw", "identity": {"source": "ventes"}}
    listed = await _ok(app, AGENT, "list_documents", _ids(space, view="draft", **raw))
    assert (
        listed["documents"]
        == (await _ok(app, KEY, "list_documents", _ids(space, **raw)))["documents"]
    )
    by_name = {s["identity"]["name"]: s for s in listed["documents"]}
    assert set(by_name) == {"customer.schema.yaml", "order.schema.yaml"}
    customer_listed = by_name["customer.schema.yaml"]
    assert "unpublished" not in customer_listed
    assert customer_listed["fields"] == 2 and customer_listed["retained"] == "partial"
    assert customer_listed["version"] == checksum(json.dumps(CUSTOMER).encode("utf-8"))
    assert customer_listed["path"] == path

    identity = {"source": "ventes", "name": "customer.schema.yaml"}
    by_kind = _ids(space, document_type="schema_raw", identity=identity)
    assert (await _ok(app, KEY, "read_schema", by_kind))["schema"] == CUSTOMER
    read = await _ok(app, AGENT, "read_document", {**by_kind, "view": "draft"})
    assert (read["content"], read["path"], read["unpublished"]) == (CUSTOMER, path, False)
    assert read["version"] == customer_listed["version"]
    customer = _ids(space, path=path)
    draft = await _ok(app, AGENT, "read_schema", {**customer, "view": "draft"})
    published = await _ok(app, KEY, "read_schema", customer)
    assert draft == {**published, "view": "draft"}
    assert published["schema"] == CUSTOMER and published["unpublished"] is False
    assert published["kind"] == "raw" and published["version"] == customer_listed["version"]
    assert published["extras"] == identity
    # Une identité partielle se complète par la liste.
    partial = _ids(space, document_type="schema_raw", identity={"name": "order.schema.yaml"})
    assert (await _ok(app, KEY, "read_document", partial))["identity"] == {
        "source": "ventes",
        "name": "order.schema.yaml",
    }

    # Une recollecte qui change l'objet change sa version, partout.
    changed = {**CUSTOMER, "properties": {**CUSTOMER["properties"], "email": {"type": "string"}}}
    await collect_raw(app, space, {path: json.dumps(changed)})
    again = await _ok(app, KEY, "read_schema", customer)
    assert "email" in again["schema"]["properties"]
    assert again["version"] != published["version"]
    relisted = await _ok(app, KEY, "list_documents", _ids(space, **raw))
    renamed = {s["identity"]["name"]: s for s in relisted["documents"]}
    assert renamed["customer.schema.yaml"]["version"] == again["version"]
    assert renamed["customer.schema.yaml"]["fields"] == 3
    assert renamed["order.schema.yaml"]["version"] == by_name["order.schema.yaml"]["version"]


async def test_schema_et_source_introuvables_nommes(app: FastAPI, space: ApiSpace) -> None:
    for source in ("inconnue", "../etc"):
        unknown = _ids(space, document_type="schema_raw", identity={"source": source})
        assert await _refusal(app, KEY, "list_documents", unknown) == "write_identity_invalid"
    for name in ("absent.schema.yaml", "a/b.schema.yaml"):
        path = f"sources/ventes/raw/{name}"
        assert await _refusal(app, KEY, "read_schema", _ids(space, path=path)) == (
            "schema_not_found"
        ), path
    for path in ("sources/ventes/raw/../manifest.yaml", "sources/ventes/manifest.yaml", "x.yaml"):
        assert await _refusal(app, KEY, "read_schema", _ids(space, path=path)) == (
            "schema_path_unknown"
        ), path


async def test_le_raw_d_une_source_que_la_vue_ne_declare_pas(app: FastAPI, space: ApiSpace) -> None:
    """Raw est par espace (ticket 69c297b7). Depuis le ticket 490a4b3c, les types raw en
    lecture seule lisent le raw de toute source collectée dans l'espace, comme
    l'Explorateur : celui d'une source déclarée ailleurs (brouillon d'un autre, autre
    branche) est listé et lu. Les écritures restent fermées : types en lecture seule, et
    la curation de l'agent exige la source dans la vue (`writes._source_ready`)."""
    await collect_raw(app, space, {"sources/ailleurs/raw/x.schema.yaml": json.dumps(CUSTOMER)})
    listed = await _ok(app, KEY, "list_documents", _ids(space, document_type="schema_raw"))
    assert {d["identity"]["source"] for d in listed["documents"]} == {"ventes", "ailleurs"}
    identity = {"source": "ailleurs", "name": "x.schema.yaml"}
    read = _ids(space, document_type="schema_raw", identity=identity)
    assert (await _ok(app, KEY, "read_document", read))["content"] == CUSTOMER
    path = _ids(space, path="sources/ailleurs/raw/x.schema.yaml")
    assert (await _ok(app, KEY, "read_schema", path))["schema"] == CUSTOMER
    partial = _ids(space, document_type="schema_raw", identity={"name": "x.schema.yaml"})
    assert (await _ok(app, KEY, "read_document", partial))["content"] == CUSTOMER
    # Un objet que la base n'a pas reste introuvable.
    absent = {"source": "ailleurs", "name": "y.schema.yaml"}
    missing = _ids(space, document_type="schema_raw", identity=absent)
    assert await _refusal(app, KEY, "read_document", missing) == "document_not_found"


# --- Assets ------------------------------------------------------------------------------


async def test_assets_listes_et_lus_avec_leur_enrichissement(app: FastAPI, space: ApiSpace) -> None:
    # Ticket 56f3784a : ce que rendait list_assets, par list_documents.
    listed = await _ok(
        app,
        KEY,
        "list_documents",
        _ids(space, document_type="schema_asset", identity={"source": "ventes"}),
    )
    docs = listed["documents"]
    assert [(a["identity"]["name"], a["retained"], a["orphan"]) for a in docs] == [
        ("customer.schema.yaml", "partial", False)
    ]
    assert docs[0]["path"] == "sources/ventes/assets/customer.schema.yaml"
    by_kind = await _ok(
        app,
        KEY,
        "read_schema",
        _ids(
            space,
            document_type="schema_asset",
            identity={"source": "ventes", "name": "customer.schema.yaml"},
        ),
    )
    assert by_kind["kind"] == "asset" and by_kind["schema"]["x-businessName"] == "Client"

    # Ticket 06ef8679, critère 2 : le schéma de l'asset et, dans `extras`, tout ce
    # que rendait read_asset.
    read = await _ok(
        app, KEY, "read_schema", _ids(space, path="sources/ventes/assets/customer.schema.yaml")
    )
    assert read["kind"] == "asset" and read["schema"]["x-businessName"] == "Client"
    asset = read["extras"]
    assert asset["object"]["business_name"] == "Client"
    assert (asset["source"], asset["path"], asset["orphan"]) == (
        "ventes",
        "customer.schema.yaml",
        False,
    )
    fields = {f["name"]: f for f in asset["fields"]}
    assert fields["id"]["retained"] is True and fields["id"]["business_name"] == "Identifiant"
    assert fields["name"]["retained"] is False and "business_name" not in fields["name"]

    order = _ids(space, path="sources/ventes/assets/order.schema.yaml")
    assert await _refusal(app, KEY, "read_schema", order) == "schema_not_found"


async def test_regles_de_tri_et_revue(app: FastAPI, space: ApiSpace) -> None:
    rules = await _ok(
        app,
        KEY,
        "read_document",
        _ids(space, document_type="regles_tri", identity={"source": "ventes"}),
    )
    assert rules["content"][0]["pattern"] == "*Dto"

    review = await _ok(app, KEY, "get_review", _ids(space, source="ventes"))
    assert {"head_sha", "objects"} <= set(review)
    assert "base_sha" not in review  # plus de point de reprise (aad1d3c6)
    assert isinstance(review["objects"], list)


# --- Brouillon de la personne, versions --------------------------------------------------


async def test_brouillon_et_preparation_de_la_publication(app: FastAPI, space: ApiSpace) -> None:
    empty = await _ok(app, AGENT, "get_my_draft", _ids(space))
    assert empty == {"count": 0, "objects": []}

    await draft_write(app, space, "sources/ventes/assets/order.schema.yaml", {"title": "Order"})
    draft = await _ok(app, AGENT, "get_my_draft", _ids(space))
    assert draft["objects"] == [
        {
            "path": "sources/ventes/assets/order.schema.yaml",
            "state": "created",
            "changed_upstream": False,
        }
    ]

    readiness = await _ok(app, AGENT, "get_publish_readiness", _ids(space))
    assert set(readiness) == {
        "ok",
        "reasons",
        "conflicts",
        "validation",
        # Publication en attente et file (ticket ee6b9813), mise de côté (e1825225).
        "pending_publication",
        "queue",
        "shelf",
        "shelve_allowed",
        "shelvable",
        "recall_blocked",
        # Sources en attente de publication dont le brouillon dépend (ticket 15183a72).
        "pending_sources",
    }
    assert readiness["shelf"] is None and readiness["shelve_allowed"] is False
    # Sans identifiant personnel saisi, la publication n'est pas prête.
    assert readiness["ok"] is False and "credential_missing" in readiness["reasons"]


async def test_versions_d_une_branche(app: FastAPI, space: ApiSpace) -> None:
    versions = await _ok(app, KEY, "list_versions", _ids(space))
    assert versions == {"versions": []}


# --- Gouvernance ------------------------------------------------------------------------------


async def test_gouvernance_lue_avec_le_brouillon(
    app: FastAPI, client: AsyncClient, space: ApiSpace
) -> None:
    created = await client.post(f"{space.base}/governance/tags", json={"id": "gouvernance/pii"})
    assert created.status_code == 201, created.text

    draft = await _ok(app, AGENT, "list_documents", _ids(space, document_type="tag", view="draft"))
    assert [t["identity"]["id"] for t in draft["documents"]] == ["gouvernance/pii"]
    assert draft["documents"][0]["unpublished"] is True
    published = await _ok(app, KEY, "list_documents", _ids(space, document_type="tag"))
    assert published["documents"] == []

    schemes = await _ok(app, KEY, "list_documents", _ids(space, document_type="classification"))
    assert schemes["view"] == "published" and isinstance(schemes["documents"], list)


# --- Règles des espaces : erreurs nommées ------------------------------------------------------


async def test_espace_par_son_slug_et_branche_de_base_par_defaut(
    app: FastAPI, space: ApiSpace
) -> None:
    """L'espace se désigne par son slug ou son identifiant ; sans `branch`, la branche
    de base. Une branche se désigne par son nom (7 décembre 2026)."""
    await _slug(app, space, "modele")
    for designation in ("modele", " MODELE ", space.space_id):
        listed = await _ok(
            app, KEY, "list_documents", {"space": designation, "document_type": "source"}
        )
        assert [s["identity"]["source"] for s in listed["documents"]] == ["ventes"]
    named = await _ok(
        app,
        KEY,
        "list_documents",
        {"space": "modele", "branch": "work/principale", "document_type": "source"},
    )
    assert [s["identity"]["source"] for s in named["documents"]] == ["ventes"]

    spaces = (await _ok(app, KEY, "list_spaces", {}))["spaces"]
    assert [(s["slug"], s["branches"]) for s in spaces] == [
        ("modele", [{"name": "work/principale", "kind": "base"}])
    ]


async def test_espace_introuvable_le_refus_donne_les_espaces(app: FastAPI, space: ApiSpace) -> None:
    await _slug(app, space, "modele")
    body = await _refusal_body(
        app, KEY, "list_documents", {"space": "carto-acme", "document_type": "source"}
    )
    assert body["error"] == "space_not_found"
    assert body["space"] == "carto-acme" and body["spaces"] == ["modele"]
    # Un identifiant qui n'est celui d'aucun espace : pareil.
    assert await _refusal(
        app, KEY, "list_documents", {"space": str(uuid.uuid4()), "document_type": "source"}
    ) == ("space_not_found")


async def test_anciens_noms_refuses_avec_le_nouveau(app: FastAPI, space: ApiSpace) -> None:
    """Décision de Gael (7 décembre 2026) : un ancien nom est refusé avec le nouveau,
    plutôt que d'en garder deux pour la même chose."""
    old = {"space_id": space.space_id, "branch_id": space.branch_id, "document_type": "source"}
    body = await _refusal_body(app, KEY, "list_documents", old)
    assert body["error"] == "parameter_renamed"
    assert (body["parameter"], body["use"]) == ("space_id", "space")
    alone = await _refusal_body(
        app, KEY, "list_documents", _ids(space, branch_id=space.branch_id, document_type="source")
    )
    assert (alone["parameter"], alone["use"]) == ("branch_id", "branch")
    for value in ("draft", "published"):
        version = await _refusal_body(
            app, AGENT, "list_documents", _ids(space, branch=value, document_type="source")
        )
        assert version["error"] == "parameter_renamed"
        assert (version["parameter"], version["value"], version["use"]) == (
            "branch",
            value,
            "view",
        )
    # Aussi sur une primitive sans espace.
    assert await _refusal(app, AGENT, "list_spaces", {"branch": "draft"}) == "parameter_renamed"


async def test_acces_au_depot_perdu_erreur_nommee(app: FastAPI, space: ApiSpace) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE git_spaces SET repo_url = 'file:///nulle-part/repo.git' WHERE id = $1",
            uuid.UUID(space.space_id),
        )
    # Copie locale oubliée : la lecture doit retourner au dépôt.
    shutil.rmtree(app.state.settings.work_volume_path, ignore_errors=True)
    error = await _refusal(app, KEY, "list_documents", _ids(space, document_type="source"))
    assert error == "repo_access_lost"


async def test_arguments_invalides_refuses(app: FastAPI, space: ApiSpace) -> None:
    assert await _refusal(app, KEY, "list_documents", {"space": "", "document_type": "source"}) == (
        "invalid_arguments"
    )
    assert await _refusal(app, KEY, "list_documents", {"document_type": "source"}) == (
        "invalid_arguments"
    )


# --- Droits par espace (agent pour une personne) -------------------------------------------------


async def test_capacite_d_un_autre_espace_ne_vaut_pas_ici(app: FastAPI, space: ApiSpace) -> None:
    """La personne lit les sources grâce à une équipe rattachée à un AUTRE espace :
    l'outil lui est visible, mais refusé sur cet espace-ci."""
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ('ana@example.org', 'user') RETURNING id"
        )
        other = await insert_space(
            conn,
            name="autre",
            slug="autre",
            like=await conn.fetchval(
                "SELECT connection_id FROM git_spaces WHERE id = $1", uuid.UUID(space.space_id)
            ),
            repo_url="file:///x",
        )
        team = await conn.fetchval(
            "INSERT INTO teams (name, slug, origin) VALUES ('t', 't', 'manual') RETURNING id"
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            user_id,
            team,
        )
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur', '{spaces:read,sources:read}') RETURNING id"
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            other,
            team,
            reader,
        )
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
    ana = McpCaller(kind="oauth", ref="a", agent_profile_id=lecture, user_id=user_id, client_id="c")

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return ana if token == "ana" else None

    app.state.mcp_resolvers.append(resolver)
    # Un espace que la personne ne voit pas est introuvable pour elle, et le refus ne
    # cite que les espaces qu'elle voit.
    body = await _refusal_body(app, "ana", "list_documents", _ids(space, document_type="source"))
    assert body["error"] == "space_not_found" and body["spaces"] == ["autre"]

    # L'espace visible, sans le droit de l'outil sur lui (sources:read) : refusé.
    async with app.state.pool.acquire() as conn:
        viewer = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('voit', '{spaces:read}') "
            "RETURNING id"
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            uuid.UUID(space.space_id),
            team,
            viewer,
        )
    graph = _ids(space, source="ventes", path="commande.schema.yaml")
    assert await _refusal(app, "ana", "get_reference_graph", graph) == "primitive_forbidden"


async def test_branche_introuvable_le_refus_donne_les_branches_de_l_espace(
    app: FastAPI, space: ApiSpace
) -> None:
    """Un nom de branche inconnu : le refus liste les branches de l'espace, pour que
    l'agent se corrige (07/12/2026)."""
    body = await _refusal_body(
        app, KEY, "list_documents", _ids(space, document_type="source", branch="main")
    )
    assert body["error"] == "branch_not_found"
    assert body["branch"] == "main"
    assert body["branches"] == [{"name": "work/principale", "kind": "base"}]
