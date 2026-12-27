"""Lire un fichier du code d'une source Git par le MCP (epic fc088149, ticket 4a4d7d86) :
le genre en lecture seule `fichier_source`, lu dans le clone de la source sur le volume
des sources, avec ses gardes (liens, `..`, `.git`, exclusions, binaires, taille).

Le dépôt de la source est fabriqué dans le test (une petite boutique en ligne)."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.app_settings.service import DOCUMENT_MAX_BYTES, db_set
from ossie_studio.mcp_surface import source_files
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.source_files import split_lines
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.code_contracts import _http_points, build_contract
from ossie_studio.sources.collect import MAX_ANALYSED_FILE_BYTES
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from tests.mcp_helpers import call_tool
from tests.raw_helpers import store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, git, make_api_space

AGENT = "agent-code"
KEY = "cle-code"
COMPANION = "compagnon-code"
NO_SOURCES = "agent-sans-sources"

SERVICE = (
    "class ServiceCommandes:\n"
    "    def passer(self, panier):\n"
    "        '''Valide le panier puis crée la commande.'''\n"
    "        total = sum(l.prix for l in panier)\n"
    "        return Commande(total)\n"
)


def _manifest(slug: str, source_type: str, **params: Any) -> str:
    if source_type == "git":
        parameters = {"repository": "o/boutique", "branch": "main", "parsers": ["python"], **params}
        connection = "github"
    else:
        parameters = {"database": "boutique", **params}
        connection = "base"
    return dump_manifest(
        SourceManifest(
            slug=slug, label=slug, type=source_type, connection=connection, parameters=parameters
        )
    )


def _clone(app: FastAPI, space: ApiSpace, slug: str) -> Path:
    """Le clone de la source sur le volume, fabriqué comme la collecte le laisserait."""
    clone: Path = app.state.source_downloader.source_path(uuid.UUID(space.space_id), slug)
    clone.mkdir(parents=True)
    git(clone, "init", "-q", "-b", "main")
    files = {
        "src/commandes/service.py": SERVICE,
        "src/commandes/__init__.py": "",
        "src/catalogue/livres.py": "TITRES = []\n",
        "src/generated/client.py": "# généré\n",
        "README.md": "# Boutique\n",
    }
    for rel, text in files.items():
        (clone / rel).parent.mkdir(parents=True, exist_ok=True)
        (clone / rel).write_text(text, encoding="utf-8")
    (clone / "src/logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
    (clone / "src/gros.py").write_text("x = 1\n" * 5000, encoding="utf-8")
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "boutique")
    return clone


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            "sources/boutique/manifest.yaml": _manifest(
                "boutique", "git", exclusions=["generated"]
            ),
            "sources/entrepot/manifest.yaml": _manifest("entrepot", "postgres"),
            "sources/neuve/manifest.yaml": _manifest("neuve", "git"),
        },
    )
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) "
            "VALUES ('Code', $1, true) RETURNING id",
            ["patch_document", "write_documents"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        # Une personne sans le droit de lire les sources : profil sans capacité.
        reader = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ('lecteur@example.com', 'user') RETURNING id"
        )
    callers = {
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
        ),
        COMPANION: McpCaller(
            kind="companion", ref="p", agent_profile_id=profile, user_id=admin_id, client_id="x"
        ),
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=profile, issuer_id=admin_id),
        NO_SOURCES: McpCaller(
            kind="oauth", ref="n", agent_profile_id=profile, user_id=reader, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    _clone(app, api_space, "boutique")
    return api_space


async def _ok(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, name, args)
    assert not result.is_error, result.content[0].text
    data: dict[str, Any] = result.structured_content
    return data


async def _refusal(app: FastAPI, token: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, name, args)
    assert result.is_error
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


def _read(space: ApiSpace, path: str, source: str = "boutique", **extra: Any) -> dict[str, Any]:
    return {
        "space": space.space_id,
        "document_type": "fichier_source",
        "identity": {"source": source, "path": path},
        **extra,
    }


async def test_lit_le_fichier_cite_par_un_contrat_reconstruit(
    app: FastAPI, space: ApiSpace
) -> None:
    data = await _ok(app, AGENT, "read_document", _read(space, "src/commandes/service.py"))
    content = data["content"]
    assert content["text"] == SERVICE
    assert content["line_count"] == 5
    assert (content["line_start"], content["line_end"]) == (1, 5)
    assert content["encoding"] == "utf-8"
    assert len(content["commit"]) == 40
    assert content["commit_date"]
    assert data["identity"] == {"source": "boutique", "path": "src/commandes/service.py"}
    assert data["unpublished"] is False


async def test_plage_de_lignes_numerotee_comme_x_ossie_source(
    app: FastAPI, space: ApiSpace
) -> None:
    data = await _ok(
        app,
        AGENT,
        "read_document",
        _read(space, "src/commandes/service.py", line_start=2, line_end=3),
    )
    content = data["content"]
    # La ligne 2 est la déclaration de la méthode, comme le parseur la numérote.
    assert (
        content["text"]
        == SERVICE.splitlines(keepends=True)[1] + SERVICE.splitlines(keepends=True)[2]
    )
    assert (content["line_start"], content["line_end"], content["line_count"]) == (2, 3, 5)
    # Une fin au-delà du fichier s'arrête à la dernière ligne.
    tail = await _ok(
        app,
        AGENT,
        "read_document",
        _read(space, "src/commandes/service.py", line_start=5, line_end=99),
    )
    assert tail["content"]["line_end"] == 5
    refused = await _refusal(
        app, AGENT, "read_document", _read(space, "src/commandes/service.py", line_start=9)
    )
    assert refused["error"] == "source_file_lines_invalid"


def test_les_lignes_ne_se_coupent_que_sur_le_saut_de_ligne() -> None:
    assert split_lines("a\nb\r\nc\x0cd\n") == ["a\n", "b\r\n", "c\x0cd\n"]
    assert split_lines("a\nb") == ["a\n", "b"]
    assert split_lines("") == []


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("../boutique/README.md", "source_file_path_outside"),
        ("src/../../x", "source_file_path_outside"),
        ("/etc/passwd", "source_file_path_absolute"),
        (".git/config", "source_file_git_dir"),
        ("src/generated/client.py", "source_file_excluded"),
        ("src/logo.png", "source_file_binary"),
        ("src/absent.py", "source_file_not_found"),
        ("src/commandes", "source_file_not_a_file"),
    ],
)
async def test_refus_distincts_sans_chemin_du_serveur(
    app: FastAPI, space: ApiSpace, path: str, code: str
) -> None:
    refused = await _refusal(app, AGENT, "read_document", _read(space, path))
    assert refused["error"] == code
    volume = str(app.state.source_downloader.source_path(uuid.UUID(space.space_id), "x").parent)
    assert volume not in json.dumps(refused)


async def test_un_lien_symbolique_n_est_jamais_suivi(app: FastAPI, space: ApiSpace) -> None:
    clone = app.state.source_downloader.source_path(uuid.UUID(space.space_id), "boutique")
    secret = space.tmp / "secret.txt"
    secret.write_text("jeton\n")
    os.symlink(secret, clone / "src/fuite.py")
    os.symlink(clone / "src/commandes", clone / "src/raccourci")  # même vers l'intérieur
    for path in ("src/fuite.py", "src/raccourci/service.py"):
        refused = await _refusal(app, AGENT, "read_document", _read(space, path))
        assert refused["error"] == "source_file_link"
        assert "jeton" not in json.dumps(refused)
    listed = await _ok(
        app,
        AGENT,
        "list_documents",
        {
            "space": space.space_id,
            "document_type": "fichier_source",
            "identity": {"source": "boutique"},
            "filters": {"directory": "src"},
            "limit": 200,
        },
    )
    paths = {d["path"] for d in listed["documents"]}
    assert "src/fuite.py" not in paths
    assert not any(p.startswith("src/raccourci/") for p in paths)


async def test_sources_inconnue_non_git_ou_pas_descendue(app: FastAPI, space: ApiSpace) -> None:
    cases = {
        "inconnue": "source_not_found",
        "entrepot": "source_not_git",
        "neuve": "source_not_downloaded",
    }
    for source, code in cases.items():
        refused = await _refusal(app, AGENT, "read_document", _read(space, "a.py", source=source))
        assert refused["error"] == code, source


async def test_fichier_trop_gros_sans_plage(app: FastAPI, space: ApiSpace) -> None:
    async with app.state.pool.acquire() as conn:
        await db_set(conn, DOCUMENT_MAX_BYTES, 20_000, None)
    refused = await _refusal(app, AGENT, "read_document", _read(space, "src/gros.py"))
    assert refused["error"] == "source_file_too_large"
    assert refused["line_count"] == 5000
    part = await _ok(
        app, AGENT, "read_document", _read(space, "src/gros.py", line_start=10, line_end=20)
    )
    assert part["content"]["text"] == "x = 1\n" * 11


def test_borne_de_lecture_celle_de_la_collecte() -> None:
    assert source_files.MAX_READ_BYTES == MAX_ANALYSED_FILE_BYTES == 5 * 1024 * 1024


async def test_fichier_au_dela_de_la_borne_refuse_sans_etre_lu(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket B8 : au-delà de la borne des fichiers que la collecte analyse, refus nommé, avec
    ou sans plage, sans que le fichier soit chargé ; à la borne exacte, il se lit. La borne
    est réduite pour le test (`src/gros.py` pèse 30 000 octets)."""
    read: list[str] = []
    original = Path.read_bytes

    def spied(self: Path) -> bytes:
        read.append(self.name)
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", spied)
    monkeypatch.setattr(source_files, "MAX_READ_BYTES", 29_999)
    for extra in ({}, {"line_start": 1, "line_end": 10}):
        refused = await _refusal(app, AGENT, "read_document", _read(space, "src/gros.py", **extra))
        assert refused["error"] == "source_file_over_limit", extra
        assert (refused["size_bytes"], refused["max_bytes"]) == (30_000, 29_999)
        assert "même par plages" in refused["message"]
        assert "/" not in refused["message"].replace("src/gros.py", "")
    assert "gros.py" not in read
    monkeypatch.setattr(source_files, "MAX_READ_BYTES", 30_000)
    part = await _ok(
        app, AGENT, "read_document", _read(space, "src/gros.py", line_start=1, line_end=10)
    )
    assert part["content"]["text"] == "x = 1\n" * 10
    assert part["content"]["size_bytes"] == 30_000


async def test_liste_par_repertoire_paginee(app: FastAPI, space: ApiSpace) -> None:
    args = {
        "space": space.space_id,
        "document_type": "fichier_source",
        "identity": {"source": "boutique"},
        "filters": {"directory": "src/commandes"},
    }
    listed = await _ok(app, AGENT, "list_documents", {**args, "limit": 1})
    assert listed["total"] == 2
    assert listed["has_more"] is True
    assert listed["documents"][0]["identity"] == {
        "source": "boutique",
        "path": "src/commandes/__init__.py",
    }
    assert len(listed["commit"]) == 40
    # Les fichiers exclus par le manifeste n'apparaissent pas.
    whole = await _ok(
        app, AGENT, "list_documents", {**args, "filters": {"directory": "src"}, "limit": 200}
    )
    assert "src/generated/client.py" not in {d["path"] for d in whole["documents"]}
    refused = await _refusal(app, AGENT, "list_documents", {**args, "filters": {}})
    assert refused["error"] == "source_file_directory_required"


async def test_ecriture_refusee_en_nommant_la_collecte(app: FastAPI, space: ApiSpace) -> None:
    refused = await _refusal(
        app,
        AGENT,
        "write_documents",
        {
            "space": space.space_id,
            "message": "essai",
            "documents": [
                {
                    "document_type": "fichier_source",
                    "identity": {"source": "boutique", "path": "src/x.py"},
                    "content": {"text": "x"},
                }
            ],
        },
    )
    assert "collect_source" in json.dumps(refused)


async def test_droit_de_lire_les_sources(app: FastAPI, space: ApiSpace) -> None:
    refused = await _refusal(
        app, NO_SOURCES, "read_document", _read(space, "src/commandes/service.py")
    )
    assert refused["error"] in ("primitive_forbidden", "forbidden")
    # Le compagnon de la personne et la clé d'API lisent par la même primitive.
    for token in (COMPANION, KEY):
        data = await _ok(app, token, "read_document", _read(space, "src/commandes/service.py"))
        assert data["content"]["text"] == SERVICE


async def test_genre_annonce_par_list_document_types(app: FastAPI, space: ApiSpace) -> None:
    data = await _ok(app, AGENT, "list_document_types", {})
    found = next(t for t in data["document_types"] if t["document_type"] == "fichier_source")
    assert [f["name"] for f in found["identity"]] == ["source", "path"]
    names = [f["name"] for f in found["list_filters"]]
    assert names == ["directory", "text", "pattern", "case"]
    assert found["writable"] is False
    assert found["produced_by"] == ["collect_source"]
    assert found["read_capability"] == "sources:read"


async def test_plage_refusee_pour_un_autre_genre(app: FastAPI, space: ApiSpace) -> None:
    refused = await _refusal(
        app,
        AGENT,
        "read_document",
        {
            "space": space.space_id,
            "document_type": "schema_raw",
            "identity": {"source": "boutique", "name": "x.schema.yaml"},
            "line_start": 1,
        },
    )
    assert refused["error"] == "lines_not_supported"


_CODE = "service-commandes.code.openapi.yaml"


async def test_chaine_complete_par_un_agent_exterieur(
    app: FastAPI, client: AsyncClient, space: ApiSpace
) -> None:
    """Lister les contrats, lire un contrat reconstruit, suivre `x-ossie-source`, lire le
    fichier, écrire `$.description` : la description arrive dans le brouillon de la
    personne, rien n'est publié."""
    method = {
        "name": "passer",
        "source": {"file": "src/commandes/service.py", "line": 2},
        "entryPoint": {"kind": "http", "verb": "POST", "route": "commandes"},
    }
    document = build_contract(
        list(_http_points([method])),
        {},
        title="ServiceCommandes",
        module="boutique",
        class_key="service-commandes",
        source_name="boutique",
    )
    await store_source_raw(app, space.space_id, "boutique", {_CODE: dump_schema(document)})
    exposed = await client.post(
        f"{space.base}/contrats/exposer",
        json={
            "key": "CTR-COMMANDES",
            "name": "Commandes",
            "create": True,
            "domain": "ventes",
            "version": "v1",
            "source": "boutique",
            "path": _CODE,
        },
    )
    assert exposed.status_code == 201, exposed.text
    base = {"space": space.space_id, "view": "draft"}

    listed = await _ok(app, AGENT, "list_documents", {**base, "document_type": "contrat"})
    assert "CTR-COMMANDES" in {d["identity"]["key"] for d in listed["documents"]}
    version = await _ok(
        app,
        AGENT,
        "read_document",
        {
            **base,
            "document_type": "contrat_version",
            "identity": {"key": "CTR-COMMANDES", "version": "v1"},
        },
    )
    # Le fichier de la version est rendu tel quel (texte).
    content = version["content"]
    openapi = yaml.safe_load(content) if isinstance(content, str) else content
    assert openapi["info"]["x-ossie-origin"] == "code"
    [operation] = [op for item in openapi["paths"].values() for op in item.values()]
    where = operation["x-ossie-source"]
    code = await _ok(
        app,
        AGENT,
        "read_document",
        {
            **_read(space, where["file"], source=openapi["info"]["x-ossie-source-name"]),
            "line_start": where["line"],
            "line_end": where["line"] + 3,
        },
    )
    assert code["content"]["text"].startswith("    def passer(self, panier):")

    contrat = await _ok(
        app,
        AGENT,
        "read_document",
        {**base, "document_type": "contrat", "identity": {"key": "CTR-COMMANDES"}},
    )
    await _ok(
        app,
        AGENT,
        "patch_document",
        {
            "space": space.space_id,
            "document_type": "contrat",
            "identity": {"key": "CTR-COMMANDES"},
            "version": contrat["version"],
            "operations": [{"op": "add", "path": "$.description", "value": "Passe les commandes."}],
        },
    )
    after = await _ok(
        app,
        AGENT,
        "read_document",
        {**base, "document_type": "contrat", "identity": {"key": "CTR-COMMANDES"}},
    )
    assert after["content"]["description"] == "Passe les commandes."
    assert after["unpublished"] is True
