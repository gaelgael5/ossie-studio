"""« Source en attente » (ticket docflow 15183a72, décision de Gael du 11/12/2026).

Bob déclare la source `crm` dans son brouillon et la collecte : son raw est en base pour
l'espace, sa vue la déclare, celle de l'administrateur non. L'administrateur, dans son
brouillon, copie un document de `crm` vers la Documentation, lit un de ses contrats (une
version marquée depuis raw) et crée une curation : tout est permis, sans fausse alerte
(ni « original disparu », ni `contract_version_source_missing`, ni assets orphelins). Sa
publication attend celle de la source, avec un message qui la nomme. Le brouillon de Bob
supprimé sans publier (source abandonnée), les règles d'avant reprennent.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.parsers.conventions import dump_schema
from tests.conftest import create_plain_user
from tests.mcp_helpers import call_tool
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, make_api_space

_OPENAPI = "openapi: 3.0.3\ninfo:\n  title: API Clients\n  version: 1.0.0\npaths: {}\n"
_GUIDE = "# Guide du CRM\n\nVersion 1.\n"
_MANIFEST = "sources/crm/manifest.yaml"
# Les constats que la source en attente ne doit pas produire, et qui reviennent une fois
# la source abandonnée.
_FALSE_ALARMS = {
    "asset_source_missing",
    "documentation_original_missing",
    "contract_version_source_missing",
}
_PENDING = "source_pending_publication"


def _raw_files() -> dict[str, str]:
    files = raw_copies(
        {"api/openapi.yaml": ("openapi", _OPENAPI)}, versions={"api/openapi.yaml": "1.0.0"}
    )
    files["docs/guides/crm.md"] = _GUIDE
    files["client.schema.yaml"] = dump_schema(
        {
            "$id": "client.schema.yaml",
            "title": "Client",
            "type": "object",
            "x-kind": "class",
            "properties": {"nom": {"type": "string"}},
        }
    )
    return files


async def _bob_declares(app: FastAPI, space: ApiSpace) -> uuid.UUID:
    """Bob déclare `crm` dans son brouillon (même branche) ; rend son identifiant."""
    await create_plain_user(app, "bob@example.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        bob = await conn.fetchval("SELECT id FROM users WHERE email = 'bob@example.org'")
    workdir = DraftWorkdir(
        app.state.workdir_manager,
        app.state.draft_views,
        app.state.pool,
        bob,
        uuid.UUID(space.branch_id),
    )
    (manifest,) = source_manifest("crm").values()

    def write(root: Path) -> None:
        target = root / _MANIFEST
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(manifest, encoding="utf-8")

    await workdir.commit_to_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, "b", "b", "crm", write
    )
    return bob


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    await store_source_raw(app, space.space_id, "crm", _raw_files())
    return space


async def _codes(space: ApiSpace) -> dict[str, set[str]]:
    """Le journal de validation de l'administrateur : chemin → codes."""
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    out: dict[str, set[str]] = {}
    for entry in log["entries"]:
        out.setdefault(entry["path"], set()).add(entry["message_code"])
    return out


async def _crm(space: ApiSpace) -> dict[str, Any]:
    sources = (await space.client.get(f"{space.base}/raw-explorer")).json()["sources"]
    (crm,) = [s for s in sources if s["slug"] == "crm"]
    return crm


async def _orphans(space: ApiSpace) -> list[str]:
    listed = (await space.client.get(f"{space.base}/sources/orphan-assets")).json()
    return [o["source"] for o in listed["sources"]]


async def test_source_en_attente_permise_dans_le_brouillon_publication_attend_puis_abandon(
    app: FastAPI, space: ApiSpace
) -> None:
    bob = await _bob_declares(app, space)
    crm = await _crm(space)
    assert (crm["declared"], crm["pending"]) == (False, True)

    # Créer une curation (retenir un objet).
    curation = f"{space.base}/sources/crm/curation"
    retained = await space.client.post(f"{curation}/retain", json={"path": "client.schema.yaml"})
    assert retained.status_code == 200, retained.text
    # Copier un document de raw vers la Documentation : l'original est là, à jour.
    body = {"source": "crm", "path": "guides/crm.md", "directory": "", "slug": "crm"}
    copied = await space.client.post(f"{space.base}/documentation/copies", json=body)
    assert copied.status_code == 201, copied.text
    assert copied.json()["origin"]["state"] == "current"
    # Lire un contrat : une version marquée depuis le raw de la source.
    exposed = await space.client.post(
        f"{space.base}/contrats/exposer",
        json={
            "key": "CTR-CLIENTS",
            "name": "API Clients",
            "create": True,
            "domain": "ventes",
            "version": "v1",
            "source": "crm",
            "path": "api/openapi.yaml",
        },
    )
    assert exposed.status_code == 201, exposed.text
    [version] = exposed.json()["versions"]
    assert (version["origin"], version["available"]) == ("raw", True)
    shown = await space.client.get(f"{space.base}/contrats/CTR-CLIENTS/versions/v1")
    assert shown.json()["text"] == _OPENAPI

    # Sans fausse alerte : un avertissement qui nomme la source, sur chaque fichier.
    codes = await _codes(space)
    found = set().union(*codes.values())
    assert not found & _FALSE_ALARMS, codes
    assert {p for p, c in codes.items() if _PENDING in c} == {
        "sources/crm/assets/client.schema.yaml",
        "documentation/crm.extend.yaml",
        "contrats/ventes.ctr-clients.contrat.yaml",
    }
    assert await _orphans(space) == []
    gone = await space.client.delete(f"{space.base}/sources/orphan-assets/crm")
    assert (gone.status_code, gone.json()["error"]) == (404, "source_not_found")

    # La publication attend celle de la source, et la nomme.
    ready = (await space.client.get(f"{space.base}/draft/readiness")).json()
    assert _PENDING in ready["reasons"] and ready["pending_sources"] == ["crm"]
    assert "validation_errors" not in ready["reasons"]
    refused = await space.client.post(f"{space.base}/draft/publish", json={"comment": "c"})
    assert refused.status_code == 409, refused.text
    assert _PENDING in refused.json()["error_args"]["reasons"]
    assert refused.json()["error_args"]["pending_sources"] == ["crm"]

    # Bob supprime son brouillon sans publier : la source est abandonnée, les règles
    # d'avant reprennent.
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM drafts WHERE user_id = $1", bob)
    codes = await _codes(space)
    assert "asset_source_missing" in codes["sources/crm/assets/client.schema.yaml"]
    assert "documentation_original_missing" in codes["documentation/crm.extend.yaml"]
    assert "contract_version_source_missing" in codes["contrats/ventes.ctr-clients.contrat.yaml"]
    assert _PENDING not in set().union(*codes.values())
    ready = (await space.client.get(f"{space.base}/draft/readiness")).json()
    assert _PENDING not in ready["reasons"] and ready["pending_sources"] == []
    assert "validation_errors" in ready["reasons"]
    assert await _orphans(space) == ["crm"]
    crm = await _crm(space)
    assert (crm["declared"], crm["pending"]) == (False, False)
    refused = await space.client.post(
        f"{curation}/retain-many", json={"paths": ["client.schema.yaml"]}
    )
    assert (refused.status_code, refused.json()["error"]) == (404, "source_not_found")


async def test_en_attente_seulement_pour_les_autres_sur_la_meme_branche(
    app: FastAPI, space: ApiSpace
) -> None:
    """Le brouillon de Bob n'est pas « en attente » pour Bob ; une autre branche n'a rien
    en attente ; un brouillon qui supprime lui-même le manifeste ne l'attend pas."""
    from ossie_studio.sources.pending import db_pending_sources

    bob = await _bob_declares(app, space)
    space_id, branch_id = uuid.UUID(space.space_id), uuid.UUID(space.branch_id)
    async with app.state.pool.acquire() as conn:
        admin = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        assert await db_pending_sources(conn, space_id, branch_id, admin) == {"crm"}
        assert await db_pending_sources(conn, space_id, branch_id, bob) == frozenset()
        assert await db_pending_sources(conn, space_id, uuid.uuid4(), admin) == frozenset()
        assert await db_pending_sources(conn, space_id, branch_id, None) == frozenset()
        draft = await conn.fetchval(
            "INSERT INTO drafts (user_id, space_id, branch_id, base_commit) "
            "VALUES ($1, $2, $3, 'x') RETURNING id",
            admin,
            space_id,
            branch_id,
        )
        await conn.execute(
            "INSERT INTO draft_objects (draft_id, path, base_blob, content) "
            "VALUES ($1, $2, 'b', NULL)",
            draft,
            _MANIFEST,
        )
        assert await db_pending_sources(conn, space_id, branch_id, admin) == frozenset()


_AGENT = "agent-en-attente"


async def _agent_reads(app: FastAPI, space: ApiSpace) -> None:
    """Un agent qui agit pour l'administrateur et lit les documents de l'espace."""
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) "
            "VALUES ('attente', $1, true) RETURNING id",
            ["list_document_types", "list_documents", "read_document"],
        )
        admin = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="a", agent_profile_id=profile, user_id=admin, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == _AGENT else None

    app.state.mcp_resolvers.append(resolver)


async def _read(app: FastAPI, space: ApiSpace, **args: Any) -> tuple[bool, Any]:
    result = await call_tool(app, _AGENT, "read_document", {"space": space.space_id, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def test_l_agent_lit_une_source_en_attente_comme_l_ecran(
    app: FastAPI, space: ApiSpace
) -> None:
    """Décision de Gael (`de668dcc`, ticket 15183a72) : côté agent, les lectures de
    contrats tirés du raw et l'état d'origine des copies de Documentation tiennent une
    source en attente pour présente, comme l'écran ; la source abandonnée, « original
    disparu » et la version sans contenu reviennent."""
    bob = await _bob_declares(app, space)
    await _agent_reads(app, space)
    body = {"source": "crm", "path": "guides/crm.md", "directory": "", "slug": "crm"}
    copied = await space.client.post(f"{space.base}/documentation/copies", json=body)
    assert copied.status_code == 201, copied.text
    exposed = await space.client.post(
        f"{space.base}/contrats/exposer",
        json={
            "key": "CTR-CLIENTS",
            "name": "API Clients",
            "create": True,
            "domain": "ventes",
            "version": "v1",
            "source": "crm",
            "path": "api/openapi.yaml",
        },
    )
    assert exposed.status_code == 201, exposed.text
    copy = {"document_type": "documentation", "identity": {"path": "crm"}, "view": "draft"}
    version = {
        "document_type": "contrat_version",
        "identity": {"key": "CTR-CLIENTS", "version": "v1"},
        "view": "draft",
    }

    error, read = await _read(app, space, **copy)
    assert not error, read
    assert read["content"]["original"] == "current"
    error, read = await _read(app, space, **version)
    assert not error and read["content"] == _OPENAPI, read

    # Abandon : le brouillon de Bob est supprimé sans publier.
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM drafts WHERE user_id = $1", bob)
    error, read = await _read(app, space, **copy)
    assert not error, read
    assert read["content"]["original"] == "missing"
    error, read = await _read(app, space, **version)
    assert error or read["content"] != _OPENAPI, read
