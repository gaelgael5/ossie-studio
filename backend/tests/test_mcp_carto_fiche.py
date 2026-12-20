"""Le type de document en lecture seule « carto_fiche » (epic bc81f597 « Producteurs de
contenu », ticket 47a22a91) : la fiche Markdown produite pour un objet de la cartographie et
un gabarit de son type, `cartographie/generated/<type>/<objet>.<gabarit>.gab.md`. Lue et
listée par les primitives communes ; jamais écrite par un agent (elle est produite à la
publication)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.gabarits import fiche_header
from ossie_studio.doc_index.extract import index_file
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface import write_guide
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.page_links import document_path
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

KEY = "fiche-key"
AGENT = "fiche-agent"
WRITER = "fiche-writer"

PORTAIL = "cartographie/generated/application/portail-client.indexation.gab.md"
PORTAIL_TEXT = (
    fiche_header("application", "PORTAIL-CLIENT", "indexation")
    + "# Portail client (Application)\n\nLe portail des clients.\n"
)
PAIEMENT = "cartographie/generated/application/paiement.indexation.gab.md"
PAIEMENT_TEXT = fiche_header("application", "PAIEMENT", "indexation") + "# Paiement (Application)\n"
RESUME = "cartographie/generated/application/paiement.resume.gab.md"
FLUX = "cartographie/generated/flux/f1.indexation.gab.md"

FILES: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\n",
    "cartographie/types/application.extend.yaml": ("gabarits:\n- nom: indexation\n- nom: resume\n"),
    "cartographie/types/flux.extend.yaml": "gabarits:\n- nom: indexation\n",
    "cartographie/objets/application/portail-client.yaml": (
        "cle: PORTAIL-CLIENT\ntype: application\nnom: Portail client\n"
    ),
    "cartographie/objets/application/paiement.yaml": (
        "cle: PAIEMENT\ntype: application\nnom: Paiement\n"
    ),
    "cartographie/objets/flux/f1.yaml": (
        "cle: F1\ntype: flux\nnom: Règlements\nsource: application/PORTAIL-CLIENT\n"
        "cible: application/PAIEMENT\n"
    ),
    PORTAIL: PORTAIL_TEXT,
    PAIEMENT: PAIEMENT_TEXT,
    # Une fiche modifiée à la main, sans en-tête : lue telle quelle.
    RESUME: "Résumé écrit à la main\n",
    FLUX: fiche_header("flux", "F1", "indexation") + "# Règlements (Flux)\n",
}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, FILES)
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        writer = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('w', $1, true) "
            "RETURNING id",
            ["write_documents", "patch_document"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=lecture, issuer_id=admin_id),
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=lecture, user_id=admin_id, client_id="claude"
        ),
        WRITER: McpCaller(kind="oauth", ref="w", agent_profile_id=writer, user_id=admin_id),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _call(
    app: FastAPI, space: ApiSpace, tool: str, token: str = KEY, **args: Any
) -> tuple[bool, dict[str, Any]]:
    result = await call_tool(app, token, tool, {"space": space.space_id, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def test_lister_les_fiches_d_un_type(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : la liste des fiches d'un type, par clé de l'objet puis gabarit."""
    error, data = await _call(
        app,
        space,
        "list_documents",
        document_type="carto_fiche",
        identity={"type": "application"},
    )
    assert not error, data
    listed = [(d["identity"], d["name"], d["path"]) for d in data["documents"]]
    assert listed == [
        (
            {"type": "application", "key": "PAIEMENT", "gabarit": "indexation"},
            "Paiement (Application)",
            PAIEMENT,
        ),
        (
            {"type": "application", "key": "PAIEMENT", "gabarit": "resume"},
            "PAIEMENT",
            RESUME,
        ),
        (
            {"type": "application", "key": "PORTAIL-CLIENT", "gabarit": "indexation"},
            "Portail client (Application)",
            PORTAIL,
        ),
    ]
    assert data["documents"][0]["version"] == git_blob_sha(PAIEMENT_TEXT.encode("utf-8"))
    # Toutes les fiches de l'espace, et celles d'un gabarit.
    error, every = await _call(app, space, "list_documents", document_type="carto_fiche")
    assert not error and every["total"] == 4
    error, by_gabarit = await _call(
        app, space, "list_documents", document_type="carto_fiche", identity={"gabarit": "resume"}
    )
    assert not error and [d["path"] for d in by_gabarit["documents"]] == [RESUME]


async def test_lire_une_fiche(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : la lecture d'une fiche rend son en-tête et son corps."""
    identity = {"type": "application", "key": "PORTAIL-CLIENT", "gabarit": "indexation"}
    error, data = await _call(
        app, space, "read_document", AGENT, document_type="carto_fiche", identity=identity
    )
    assert not error, data
    assert data["path"] == PORTAIL
    assert data["version"] == git_blob_sha(PORTAIL_TEXT.encode("utf-8"))
    assert data["content"] == {
        "type": "application",
        "cle": "PORTAIL-CLIENT",
        "gabarit": "indexation",
        "markdown": "# Portail client (Application)\n\nLe portail des clients.\n",
    }
    # Identité partielle : complétée par l'index quand une seule fiche la porte.
    error, partial = await _call(
        app,
        space,
        "read_document",
        document_type="carto_fiche",
        identity={"key": "PORTAIL-CLIENT"},
    )
    assert not error, partial
    assert partial["path"] == PORTAIL
    # Une fiche modifiée à la main, sans en-tête lisible : le texte entier.
    error, odd = await _call(
        app,
        space,
        "read_document",
        document_type="carto_fiche",
        identity={"type": "application", "key": "PAIEMENT", "gabarit": "resume"},
    )
    assert not error and odd["content"] == {"markdown": "Résumé écrit à la main\n"}


async def test_fiche_introuvable_ou_identite_invalide(app: FastAPI, space: ApiSpace) -> None:
    error, data = await _call(
        app,
        space,
        "read_document",
        document_type="carto_fiche",
        identity={"type": "application", "key": "ANNUAIRE", "gabarit": "indexation"},
    )
    assert error and data["error"] == "document_not_found"
    assert data["expected_path"] == (
        "cartographie/generated/application/annuaire.indexation.gab.md"
    )
    for identity, field in (
        ({"type": "application", "key": "PAIEMENT", "gabarit": "index.v2"}, "gabarit"),
        ({"type": "application", "key": "paiement", "gabarit": "indexation"}, "key"),
        ({"type": "Application", "key": "PAIEMENT", "gabarit": "indexation"}, "type"),
    ):
        error, data = await _call(
            app, space, "read_document", document_type="carto_fiche", identity=identity
        )
        assert error and data["error"] == "write_identity_invalid", data
        assert data["path"].endswith(field), data


async def test_une_fiche_ne_s_ecrit_pas(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : l'écriture est refusée, le message nomme ce qui produit la fiche."""
    identity = {"type": "application", "key": "PAIEMENT", "gabarit": "indexation"}
    document = {
        "document_type": "carto_fiche",
        "identity": identity,
        "content": {"markdown": "# Autre\n"},
    }
    error, data = await _call(
        app, space, "write_documents", WRITER, message="x", documents=[document]
    )
    [refusal] = data["errors"]
    assert refusal["code"] == "document_type_read_only"
    assert "publication" in refusal["message"] and "gabarit" in refusal["message"]
    assert refusal["aide"] == {"primitive": "describe_standard", "standard": "carto-fiche"}
    _error, read = await _call(
        app, space, "read_document", document_type="carto_fiche", identity=identity
    )
    error, data = await _call(
        app,
        space,
        "patch_document",
        WRITER,
        message="x",
        document_type="carto_fiche",
        identity=identity,
        version=read["version"],
        operations=[{"op": "set", "path": "$.markdown", "value": "# Autre\n"}],
    )
    assert error
    [refusal] = data["errors"]
    assert refusal["code"] == "document_type_read_only"
    assert "publication" in refusal["message"]


async def test_list_document_types_la_montre_lisible_et_non_ecrivable(
    app: FastAPI, space: ApiSpace
) -> None:
    result = await call_tool(app, AGENT, "list_document_types", {})
    assert not result.is_error, result.content[0].text
    listed = {k["document_type"]: k for k in result.structured_content["document_types"]}
    fiche = listed["carto_fiche"]
    assert fiche["writable"] is False and fiche["write_capability"] is None
    assert fiche["read_capability"] == "cartographie:read"
    assert fiche["produced_by"] == ["publication"]
    assert [f["name"] for f in fiche["identity"]] == ["type", "key", "gabarit"]
    standard = write_guide.standards()["carto-fiche"]
    assert standard["title"] and ".gab.md" in standard["markdown"]


def test_l_index_reconnait_une_fiche() -> None:
    found = index_file(PORTAIL, PORTAIL_TEXT.encode("utf-8"))
    [document] = found.documents
    assert (document.document_type, document.identity, document.name) == (
        "carto_fiche",
        {"type": "application", "key": "PORTAIL-CLIENT", "gabarit": "indexation"},
        "Portail client (Application)",
    )
    # Sans en-tête : la clé se déduit du nom du fichier de l'objet.
    [odd] = index_file(RESUME, b"texte\n").documents
    assert odd.identity == {"type": "application", "key": "PAIEMENT", "gabarit": "resume"}
    # Ce qui n'est pas une fiche n'en est pas une.
    assert index_file("cartographie/generated/application/x.md", b"# x\n").documents == []


def test_la_page_d_une_fiche_est_celle_de_son_objet() -> None:
    assert document_path(
        "carto_fiche", {"type": "application", "key": "PAIEMENT", "gabarit": "indexation"}
    ) == ("/cartographie/objets/application/PAIEMENT")
