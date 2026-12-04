"""L'espace Documentation dans les primitives MCP communes et à la publication (ticket
docflow e00feca5, epic « Documentation » 7609b4d5).

Décision de Gael : les trois natures sont exposées ; une copie de raw reste en lecture
seule, pour un agent comme pour un humain ; un agent écrit dans le brouillon de la
personne, jamais en publication. Critères du ticket : un agent liste l'arborescence, lit
un document, crée un document local et un lien externe dans le brouillon ; modifier une
copie de raw est refusé ; publier un brouillon qui contient un lien externe sans URL
valide est refusé par la validation.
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

from ossie_studio.documentation.format import Origin, dump_annex, dump_directory, dump_link
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.collect_core import checksum
from tests.conftest import create_plain_user
from tests.mcp_helpers import call_tool
from tests.raw_helpers import store_source_raw
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    forge_edit,
    forge_read,
    make_api_space,
    run_passes,
    set_credential,
)
from tests.test_mcp_document_writes import _draft

AGENT = "agent-documentation"
READER = "agent-documentation-lecture"
PRIMITIVES = [
    "list_document_types",
    "list_documents",
    "read_document",
    "write_documents",
    "patch_document",
]
STANDARD = {"primitive": "describe_standard", "standard": "documentation"}

MANIFEST = (
    "version: 2\nslug: crm\nlabel: CRM\ntype: postgres\nconnection: pg\n"
    "parameters: {database: crm}\n"
)
GUIDE = "# Guide d'architecture\n\nLe texte.\n"
README = "# Lisez-moi\n\nVersion 1.\n"
ORIGIN = Origin("crm", "README.md", checksum(README.encode()))
GUIDE_MD = "documentation/architecture/guide.md"
COPY_MD = "documentation/lisez-moi.md"
COPY_ANNEX = "documentation/lisez-moi.extend.yaml"
SITE = "documentation/site.link.yaml"
RULES_MD = "documentation/architecture/principes/regles.md"
PORTAL = "documentation/architecture/portail.link.yaml"
BROKEN = "documentation/architecture/casse.link.yaml"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace dont la version publiée porte les trois natures : un document local dans
    un répertoire nommé, la copie d'un Markdown de raw (source `crm`), un lien externe."""
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            "sources/crm/manifest.yaml": MANIFEST,
            "documentation/architecture/repertoire.yaml": dump_directory("Architecture"),
            GUIDE_MD: GUIDE,
            COPY_MD: README,
            COPY_ANNEX: dump_annex(ORIGIN),
            SITE: dump_link("Le site", "https://site.example.org"),
        },
    )
    await store_source_raw(app, api_space.space_id, "crm", {"docs/README.md": README})
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('doc', $1, true) "
            "RETURNING id",
            PRIMITIVES,
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    # Léa lit la Documentation sans pouvoir l'écrire (les droits de l'écran).
    await create_plain_user(app, "lea@example.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        lea_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
        read_only = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('doc-lecture', "
            "'{spaces:read,documentation:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", lea_id, read_only)
    callers = {
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
        ),
        READER: McpCaller(
            kind="oauth", ref="l", agent_profile_id=profile, user_id=lea_id, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _call(
    app: FastAPI, tool: str, space: ApiSpace, token: str = AGENT, **args: Any
) -> tuple[bool, Any]:
    ids = {"space_id": space.space_id, "branch_id": space.branch_id}
    result = await call_tool(app, token, tool, {**ids, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def _list(app: FastAPI, space: ApiSpace, **args: Any) -> list[dict[str, Any]]:
    error, body = await _call(app, "list_documents", space, document_type="documentation", **args)
    assert not error, body
    documents: list[dict[str, Any]] = body["documents"]
    return documents


async def _read(
    app: FastAPI, space: ApiSpace, path: str, branch: str | None = "draft"
) -> dict[str, Any]:
    """Un document, lu avec le brouillon de la personne (`branch` None : la version
    publiée)."""
    error, body = await _call(
        app,
        "read_document",
        space,
        document_type="documentation",
        identity={"path": path},
        **({"branch": branch} if branch else {}),
    )
    assert not error, body
    found: dict[str, Any] = body
    return found


def _doc(path: str, content: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    entry = {"document_type": "documentation", "identity": {"path": path}, **extra}
    return entry if content is None else {**entry, "content": content}


async def _write(app: FastAPI, space: ApiSpace, documents: list[dict[str, Any]]) -> Any:
    return await _call(app, "write_documents", space, message="Documentation", documents=documents)


async def _patch(
    app: FastAPI, space: ApiSpace, path: str, version: str, ops: list[dict[str, Any]]
) -> Any:
    return await _call(
        app,
        "patch_document",
        space,
        document_type="documentation",
        identity={"path": path},
        version=version,
        operations=ops,
    )


async def _draft_text(app: FastAPI, space: ApiSpace, rel: str, text: str) -> None:
    """Écrit un fichier tel quel dans le brouillon de l'administrateur, sans passer par le
    service de l'espace Documentation (un fichier modifié par une autre voie)."""
    workdir = await admin_workdir(app, space)

    def write(root: Path) -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    await workdir.commit_to_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, "a", "a", "écrit", write
    )


async def _validated(app: FastAPI, space: ApiSpace) -> dict[str, dict[str, Any]]:
    """L'état de validation du brouillon après une passe : fichier → son entrée."""
    answer = await space.client.post(f"{space.base}/draft/validation/passes")
    assert answer.status_code == 200, answer.text
    await run_passes(app)
    state = await space.client.get(
        f"{space.base}/draft/validation/state", params={"filter": "all", "limit": 500}
    )
    assert state.status_code == 200, state.text
    return {f["path"]: f for f in state.json()["files"]}


async def _reasons(space: ApiSpace) -> list[str]:
    response = await space.client.get(f"{space.base}/draft/readiness")
    assert response.status_code == 200, response.text
    reasons: list[str] = response.json()["reasons"]
    return reasons


def _problems(entry: dict[str, Any]) -> list[tuple[str, str, bool]]:
    return [(p["rule"], p["message_code"], p["blocking"]) for p in entry["problems"]]


# --- Critère 1 : lister l'arborescence, lire, créer dans le brouillon ----------------------


async def test_le_type_est_declare_aux_agents(app: FastAPI, space: ApiSpace) -> None:
    result = await call_tool(app, AGENT, "list_document_types", {})
    assert not result.is_error, result
    kinds = {k["document_type"]: k for k in result.structured_content["document_types"]}
    doc = kinds["documentation"]
    assert [f["name"] for f in doc["identity"]] == ["path"]
    assert (doc["syntax"], doc["standard"], doc["path"]) == (
        "jsonpath",
        "documentation",
        {"rule": "forbidden"},
    )
    assert [f["name"] for f in doc["list_filters"]] == ["nature", "directory"]
    assert (doc["frozen_fields"], doc["writable"]) == (["$.nature"], True)
    assert (doc["write_capability"], doc["read_capability"]) == (
        "documentation:write",
        "documentation:read",
    )


async def test_un_agent_liste_l_arborescence_et_lit_un_document(
    app: FastAPI, space: ApiSpace
) -> None:
    listed = await _list(app, space)
    assert [d["identity"]["path"] for d in listed] == ["architecture/guide", "lisez-moi", "site"]
    guide, copy, site = listed
    assert (guide["name"], guide["path"], guide["nature"], guide["readonly"]) == (
        "Guide d'architecture",
        GUIDE_MD,
        "local",
        False,
    )
    # Le répertoire et le nom affiché de chaque répertoire qui y mène : l'arborescence.
    assert (guide["directory"], guide["directory_titles"]) == ("architecture", ["Architecture"])
    assert (copy["nature"], copy["readonly"], copy["directory"]) == ("raw_copy", True, "")
    assert copy["origin"] == {"source": "crm", "chemin": "README.md"}
    assert (site["nature"], site["name"], site["url"]) == (
        "link",
        "Le site",
        "https://site.example.org",
    )
    assert all(d["version"] and "unpublished" not in d for d in listed)
    # Lire : le contenu dit la nature ; la version est celle de la liste.
    read = await _read(app, space, "architecture/guide", branch=None)
    assert read["content"] == {
        "nature": "local",
        "title": "Guide d'architecture",
        "markdown": GUIDE,
    }
    assert (read["path"], read["version"]) == (GUIDE_MD, guide["version"])
    link = await _read(app, space, "site")
    assert link["content"] == {
        "nature": "link",
        "title": "Le site",
        "url": "https://site.example.org",
    }
    assert link["version"] == site["version"]
    # Filtres et recherche.
    assert [d["identity"]["path"] for d in await _list(app, space, filters={"nature": "link"})] == [
        "site"
    ]
    in_dir = await _list(app, space, filters={"directory": "architecture"})
    assert [d["identity"]["path"] for d in in_dir] == ["architecture/guide"]
    assert [d["identity"]["path"] for d in await _list(app, space, search="lisez")] == ["lisez-moi"]
    error, unknown = await _call(
        app, "read_document", space, document_type="documentation", identity={"path": "absent"}
    )
    assert error and unknown["error"] == "document_not_found"
    error, bad = await _call(
        app, "read_document", space, document_type="documentation", identity={"path": "Guide.md"}
    )
    assert error and (bad["error"], bad["path"]) == ("write_identity_invalid", "$.identity.path")


async def test_un_agent_cree_un_document_local_et_un_lien_dans_le_brouillon(
    app: FastAPI, space: ApiSpace
) -> None:
    rules = "# Règles\n\nNos règles d'architecture.\n"
    error, body = await _write(
        app,
        space,
        [
            _doc("architecture/principes/regles", {"nature": "local", "markdown": rules}),
            _doc(
                "architecture/portail",
                {"nature": "link", "title": "Portail", "url": "https://portail.example.org"},
            ),
        ],
    )
    assert not error, body
    assert body["written"] is True and body["revision"].startswith("draft:")
    written = {d["identity"]["path"]: d for d in body["documents"]}
    assert (written["architecture/principes/regles"]["action"],) == ("created",)
    assert written["architecture/principes/regles"]["path"] == RULES_MD
    assert written["architecture/portail"]["path"] == PORTAL
    assert body["changed_paths"] == [PORTAL, RULES_MD]
    # Rangés comme à l'écran, dans le brouillon de la personne ; rien de publié.
    assert await _draft(app, space, RULES_MD) == rules.encode()
    assert (
        await _draft(app, space, PORTAL)
        == dump_link("Portail", "https://portail.example.org").encode()
    )
    assert forge_read(space, RULES_MD) is None and forge_read(space, PORTAL) is None
    assert [d["identity"]["path"] for d in await _list(app, space)] == [
        "architecture/guide",
        "lisez-moi",
        "site",
    ]
    draft = {d["identity"]["path"]: d for d in await _list(app, space, branch="draft")}
    assert list(draft) == [
        "architecture/guide",
        "architecture/portail",
        "architecture/principes/regles",
        "lisez-moi",
        "site",
    ]
    created = draft["architecture/principes/regles"]
    assert (created["name"], created["unpublished"]) == ("Règles", True)
    assert created["directory_titles"] == ["Architecture", "principes"]
    assert created["version"] == written["architecture/principes/regles"]["version"]
    assert "unpublished" not in draft["architecture/guide"]
    # Modifier : le Markdown d'un document local, l'adresse d'un lien (JSONPath).
    error, patched = await _patch(
        app,
        space,
        "architecture/principes/regles",
        created["version"],
        [{"op": "set", "path": "$.markdown", "value": "# Règles d'or\n\nNos règles.\n"}],
    )
    assert not error, patched
    read = await _read(app, space, "architecture/principes/regles")
    assert read["content"]["title"] == "Règles d'or"
    error, patched = await _patch(
        app,
        space,
        "architecture/portail",
        draft["architecture/portail"]["version"],
        [{"op": "set", "path": "$.url", "value": "https://portail.example.org/accueil"}],
    )
    assert not error, patched
    assert (await _read(app, space, "architecture/portail"))["content"]["url"].endswith("/accueil")
    # Remplacer (version donnée ; sans elle, refus), puis supprimer.
    rewritten = {"nature": "local", "markdown": "# Règles d'or\n\nRéécrites.\n"}
    error, stale = await _write(app, space, [_doc("architecture/principes/regles", rewritten)])
    assert error and stale["errors"][0]["code"] == "write_exists", stale
    error, replaced = await _write(
        app, space, [_doc("architecture/principes/regles", rewritten, version=read["version"])]
    )
    assert not error and replaced["documents"][0]["action"] == "replaced", replaced
    version = replaced["documents"][0]["version"]
    assert await _draft(app, space, RULES_MD) == rewritten["markdown"].encode()
    error, deleted = await _write(
        app, space, [_doc("architecture/principes/regles", delete=True, version=version)]
    )
    assert not error and deleted["documents"][0]["action"] == "deleted", deleted
    assert await _draft(app, space, RULES_MD) is None


async def test_refus_nommes_a_l_ecriture(app: FastAPI, space: ApiSpace) -> None:
    """Mêmes contrôles que l'écran ; rien d'écrit au moindre refus ; `aide` vers le
    standard."""
    cases: list[tuple[dict[str, Any], str, str]] = [
        (
            _doc("mauvais-lien", {"nature": "link", "title": "X", "url": "pas-une-url"}),
            "documentation_link_url_invalid",
            "$.documents[0].content.url",
        ),
        (
            _doc("sans-titre", {"nature": "link", "title": " ", "url": "https://x.example"}),
            "documentation_link_title_missing",
            "$.documents[0].content.title",
        ),
        (
            _doc("sans-nature", {"markdown": "# X\n"}),
            "write_content_invalid",
            "$.documents[0].content.nature",
        ),
        (
            _doc("copie", {"nature": "raw_copy", "markdown": "# X\n"}),
            "write_content_invalid",
            "$.documents[0].content.nature",
        ),
        (
            _doc("local", {"nature": "local", "markdown": "# X\n", "url": "https://x.example"}),
            "write_content_invalid",
            "$.documents[0].content.url",
        ),
        (
            _doc("titre", {"nature": "local", "markdown": "# X\n", "title": "Autre titre"}),
            "write_content_invalid",
            "$.documents[0].content.title",
        ),
        (
            _doc("Mauvais/Chemin.md", {"nature": "local", "markdown": "# X\n"}),
            "write_identity_invalid",
            "$.documents[0].identity.path",
        ),
    ]
    for entry, code, where in cases:
        error, body = await _write(app, space, [entry])
        assert error and body["error"] == "write_refused", (code, body)
        [refusal] = body["errors"]
        assert (refusal["code"], refusal["path"]) == (code, where), refusal
        if code != "write_identity_invalid":
            assert refusal["aide"] == STANDARD, refusal
    # La nature d'un document ne change pas.
    site = await _read(app, space, "site")
    error, body = await _write(
        app,
        space,
        [_doc("site", {"nature": "local", "markdown": "# Site\n"}, version=site["version"])],
    )
    assert error and body["errors"][0]["code"] == "documentation_nature_mismatch", body
    error, body = await _patch(
        app, space, "site", site["version"], [{"op": "set", "path": "$.nature", "value": "local"}]
    )
    assert error and body["errors"][0]["code"] == "write_field_frozen", body
    assert [d["identity"]["path"] for d in await _list(app, space, branch="draft")] == [
        "architecture/guide",
        "lisez-moi",
        "site",
    ]


async def test_les_droits_sont_ceux_de_l_ecran(app: FastAPI, space: ApiSpace) -> None:
    """Lire demande « Documentation : consulter », écrire « Documentation : modifier » : une
    personne qui ne fait que consulter liste et lit, mais n'écrit pas."""
    error, listed = await _call(
        app, "list_documents", space, token=READER, document_type="documentation"
    )
    assert not error and listed["total"] == 3, listed
    error, read = await _call(
        app,
        "read_document",
        space,
        token=READER,
        document_type="documentation",
        identity={"path": "site"},
    )
    assert not error and read["content"]["nature"] == "link", read
    error, body = await _call(
        app,
        "write_documents",
        space,
        token=READER,
        message="Documentation",
        documents=[_doc("notes", {"nature": "local", "markdown": "# Notes\n"})],
    )
    assert error, body
    [refusal] = body["errors"]
    assert (refusal["path"], refusal["code"]) == (
        "$.documents[0].document_type",
        "document_type_forbidden",
    )
    # Sans « Documentation : consulter », la liste elle-même est refusée.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = '{spaces:read}' WHERE name = 'doc-lecture'"
        )
    error, body = await _call(
        app, "list_documents", space, token=READER, document_type="documentation"
    )
    assert error and (body["error"], body["capability"]) == (
        "primitive_forbidden",
        "documentation:read",
    )


# --- Critère 2 : une copie de raw est en lecture seule -------------------------------------


async def test_une_copie_de_raw_se_lit_avec_sa_liaison(app: FastAPI, space: ApiSpace) -> None:
    read = await _read(app, space, "lisez-moi")
    assert read["content"] == {
        "nature": "raw_copy",
        "title": "Lisez-moi",
        "markdown": README,
        "origin": {"source": "crm", "chemin": "README.md", "empreinte": ORIGIN.checksum},
        "original": "current",
    }
    assert read["path"] == COPY_MD
    # L'état de l'original se lit en base, dans la portée raw des primitives.
    await store_source_raw(app, space.space_id, "crm", {"docs/README.md": "# Lisez-moi\n\nV2.\n"})
    assert (await _read(app, space, "lisez-moi"))["content"]["original"] == "changed"
    await store_source_raw(app, space.space_id, "crm", {})
    assert (await _read(app, space, "lisez-moi"))["content"]["original"] == "missing"


async def test_modifier_une_copie_de_raw_est_refuse(app: FastAPI, space: ApiSpace) -> None:
    read = await _read(app, space, "lisez-moi")
    version = read["version"]
    changed = {**read["content"], "markdown": "# Lisez-moi\n\nRéécrit par un agent.\n"}
    attempts = [
        _doc("lisez-moi", changed, version=version),
        _doc("lisez-moi", {"nature": "local", "markdown": "# Autre\n"}, version=version),
        _doc(
            "lisez-moi",
            {"nature": "link", "title": "L", "url": "https://x.example"},
            version=version,
        ),
    ]
    for entry in attempts:
        error, body = await _write(app, space, [entry])
        assert error and body["error"] == "write_refused", body
        [refusal] = body["errors"]
        assert (refusal["code"], refusal["path"]) == (
            "documentation_readonly",
            "$.documents[0].content",
        )
        assert "lecture seule" in refusal["message"] and refusal["aide"] == STANDARD
    error, body = await _patch(
        app, space, "lisez-moi", version, [{"op": "set", "path": "$.markdown", "value": "# X\n"}]
    )
    assert error and body["errors"][0]["code"] == "documentation_readonly", body
    # Rien n'a changé dans le brouillon.
    assert await _draft(app, space, COPY_MD) == README.encode()
    assert await _draft(app, space, COPY_ANNEX) == dump_annex(ORIGIN).encode()
    assert (await _read(app, space, "lisez-moi"))["version"] == version
    assert (await space.client.get(f"{space.base}/draft")).json()["count"] == 0


async def test_une_copie_de_raw_se_supprime(app: FastAPI, space: ApiSpace) -> None:
    """Comme à l'écran : supprimer une copie retire ses deux fichiers ; raw n'est pas
    touché."""
    read = await _read(app, space, "lisez-moi")
    error, body = await _write(
        app, space, [_doc("lisez-moi", delete=True, version=read["version"])]
    )
    assert not error and body["documents"][0]["action"] == "deleted", body
    assert await _draft(app, space, COPY_MD) is None
    assert await _draft(app, space, COPY_ANNEX) is None


# --- Critère 3 : la validation avant publication --------------------------------------------


async def test_un_lien_sans_url_valide_bloque_la_publication(app: FastAPI, space: ApiSpace) -> None:
    await set_credential(app, space)
    error, body = await _write(
        app, space, [_doc("architecture/notes", {"nature": "local", "markdown": "# Notes\n"})]
    )
    assert not error, body
    files = await _validated(app, space)
    assert files["documentation/architecture/notes.md"]["document_type"] == "documentation"
    assert files["documentation/architecture/notes.md"]["identity"] == {
        "path": "architecture/notes"
    }
    assert all(not f["problems"] for p, f in files.items() if p.startswith("documentation/"))
    assert "validation_errors" not in await _reasons(space)
    # Un lien externe sans URL valide arrive dans le brouillon par une autre voie.
    await _draft_text(app, space, BROKEN, "titre: Cassé\nurl: pas-une-url\n")
    files = await _validated(app, space)
    broken = files[BROKEN]
    assert (broken["document_type"], broken["identity"]) == (
        "documentation",
        {"path": "architecture/casse"},
    )
    assert broken["status"] == "error"
    assert _problems(broken) == [("documentation", "documentation_link_url_invalid", True)]
    assert "validation_errors" in await _reasons(space)
    refused = await space.client.post(f"{space.base}/draft/publish", json={"comment": "Docs"})
    assert refused.status_code == 409, refused.text
    assert "validation_errors" in refused.json()["error_args"]["reasons"]
    assert forge_read(space, BROKEN) is None
    # L'agent corrige l'adresse : la publication passe.
    read = await _read(app, space, "architecture/casse")
    assert read["content"] == {"nature": "link", "title": "Cassé", "url": "pas-une-url"}
    error, patched = await _patch(
        app,
        space,
        "architecture/casse",
        read["version"],
        [{"op": "set", "path": "$.url", "value": "https://casse.example.org"}],
    )
    assert not error, patched
    files = await _validated(app, space)
    assert (files[BROKEN]["status"], files[BROKEN]["problems"]) == ("valid", [])
    assert "validation_errors" not in await _reasons(space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "Docs"})
    assert published.status_code == 200, published.text
    assert forge_read(space, BROKEN) == dump_link("Cassé", "https://casse.example.org")


async def test_l_original_disparu_est_signale_sans_bloquer(app: FastAPI, space: ApiSpace) -> None:
    """Comme une relation Flux vers un contrat disparu : un avertissement sur l'annexe de
    la copie, où la liaison est écrite ; la publication n'est pas bloquée."""
    files = await _validated(app, space)
    assert files[COPY_ANNEX]["document_type"] == "documentation"
    assert files[COPY_ANNEX]["identity"] == {"path": "lisez-moi"}
    assert (files[COPY_ANNEX]["problems"], files[COPY_MD]["problems"]) == ([], [])
    # La collecte ne trouve plus le Markdown : l'original a disparu de raw.
    await store_source_raw(app, space.space_id, "crm", {})
    files = await _validated(app, space)
    assert _problems(files[COPY_ANNEX]) == [
        ("documentation", "documentation_original_missing", False)
    ]
    assert files[COPY_ANNEX]["problems"][0]["args"] == {
        "id": "lisez-moi",
        "source": "crm",
        "path": "README.md",
    }
    assert files[COPY_MD]["problems"] == []
    assert "validation_errors" not in await _reasons(space)
