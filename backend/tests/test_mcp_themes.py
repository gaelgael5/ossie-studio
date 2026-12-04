"""Les thèmes dans les primitives MCP communes et à la publication (ticket docflow
12843b76, epic « Thèmes — des répertoires thématiques de raccourcis vers la cartographie et
la documentation »).

Décision de Gael : lecture et écriture, comme pour les autres genres ; un agent écrit dans
le brouillon de la personne, jamais en publication ; retirer une référence ne supprime
jamais l'original. Critères du ticket : supprimer un objet de la cartographie référencé par
un thème fait apparaître la référence cassée à la validation du brouillon ; un agent crée
un thème « Atelier facturation », y rattache des objets existants, et le thème se relit
dans le brouillon par le service des thèmes ; un agent qui retire une référence laisse
l'original intact.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.mcp_surface import theme_documents as mcp
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.document_reads import resolve_document_type
from ossie_studio.mcp_surface.document_type_base import DocumentError
from ossie_studio.spaces.service import db_get_space
from ossie_studio.themes.format import (
    CARTO_OBJECT,
    DOCUMENTATION,
    Reference,
    Theme,
    ThemeError,
    broken_references,
    create_theme,
    dump_manifest,
    local_documents,
    read_theme,
    read_themes,
    save_theme,
)
from tests.conftest import create_plain_user
from tests.mcp_helpers import call_tool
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

AGENT = "agent-themes"
READER = "agent-themes-lecture"
PRIMITIVES = [
    "list_document_types",
    "list_documents",
    "read_document",
    "write_documents",
    "patch_document",
]
STANDARD = {"primitive": "describe_standard", "standard": "theme"}

APP_TYPE = "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
CRM_FILE = "cartographie/objets/application/app-crm.yaml"
CRM_TEXT = "cle: APP-CRM\ntype: application\nnom: CRM\n"
BILLING_FILE = "cartographie/objets/application/app-facturation.yaml"
BILLING_TEXT = "cle: APP-FACTURATION\ntype: application\nnom: Facturation\n"
GUIDE_FILE = "documentation/facturation/guide.md"
GUIDE_TEXT = "# Guide de facturation\n\nLe texte.\n"

CRM = Reference(CARTO_OBJECT, "application/APP-CRM")
BILLING = Reference(CARTO_OBJECT, "application/APP-FACTURATION")
GUIDE = Reference(DOCUMENTATION, "facturation/guide")
BILLING_ID = {"type": "application", "key": "APP-FACTURATION"}

PARCOURS = Theme("parcours-client", "Parcours client", "Ce que traverse un client.", (CRM, GUIDE))
PARCOURS_MANIFEST = "themes/parcours-client/manifest.yaml"
PARCOURS_NOTES = "themes/parcours-client/notes.md"
NOTES_TEXT = "# Notes de l'atelier\n\nÀ compléter.\n"
ATELIER = "atelier-facturation"
ATELIER_MANIFEST = f"themes/{ATELIER}/manifest.yaml"
ATELIER_REPORT = f"themes/{ATELIER}/compte-rendu.md"
REPORT_TEXT = "# Compte rendu\n\nLes décisions de l'atelier.\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace dont la version publiée porte deux applications, un document de la
    Documentation, et un thème « Parcours client » avec un document local."""
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            "cartographie/types/application.schema.yaml": APP_TYPE,
            CRM_FILE: CRM_TEXT,
            BILLING_FILE: BILLING_TEXT,
            GUIDE_FILE: GUIDE_TEXT,
            PARCOURS_MANIFEST: dump_manifest(PARCOURS),
            PARCOURS_NOTES: NOTES_TEXT,
        },
    )
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('themes', $1, true) "
            "RETURNING id",
            PRIMITIVES,
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    # Léa lit les thèmes sans pouvoir les écrire (les droits de l'écran).
    await create_plain_user(app, "lea@example.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        lea_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
        read_only = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('themes-lecture', "
            "'{spaces:read,themes:read}') RETURNING id"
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


async def _list(
    app: FastAPI, space: ApiSpace, document_type: str = "theme", **args: Any
) -> list[dict[str, Any]]:
    error, body = await _call(app, "list_documents", space, document_type=document_type, **args)
    assert not error, body
    documents: list[dict[str, Any]] = body["documents"]
    return documents


async def _read(
    app: FastAPI,
    space: ApiSpace,
    identity: dict[str, str],
    document_type: str = "theme",
    branch: str | None = "draft",
) -> dict[str, Any]:
    """Un document, lu avec le brouillon de la personne (`branch` None : la version
    publiée)."""
    error, body = await _call(
        app,
        "read_document",
        space,
        document_type=document_type,
        identity=identity,
        **({"branch": branch} if branch else {}),
    )
    assert not error, body
    found: dict[str, Any] = body
    return found


def _theme(slug: str, content: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    entry = {"document_type": "theme", "identity": {"slug": slug}, **extra}
    return entry if content is None else {**entry, "content": content}


def _document(
    theme: str, document: str, content: dict[str, Any] | None = None, **extra: Any
) -> dict[str, Any]:
    identity = {"theme": theme, "document": document}
    entry = {"document_type": "theme_document", "identity": identity, **extra}
    return entry if content is None else {**entry, "content": content}


async def _write(app: FastAPI, space: ApiSpace, documents: list[dict[str, Any]]) -> Any:
    return await _call(app, "write_documents", space, message="Thèmes", documents=documents)


async def _patch(
    app: FastAPI, space: ApiSpace, slug: str, version: str, ops: list[dict[str, Any]]
) -> Any:
    return await _call(
        app,
        "patch_document",
        space,
        document_type="theme",
        identity={"slug": slug},
        version=version,
        operations=ops,
    )


async def _in_draft[T](app: FastAPI, space: ApiSpace, read: Callable[[Path], T]) -> T:
    """Lit le brouillon de la personne (l'admin, pour qui l'agent écrit) par une fonction
    de la copie de travail : le service des thèmes, comme le fait l'écran."""
    workdir = await admin_workdir(app, space)
    async with app.state.pool.acquire() as conn:
        git_space = await db_get_space(conn, uuid.UUID(space.space_id))
    assert git_space is not None
    target = CartographieTarget(workdir, git_space, "work/principale", "x", None, "a@a")
    return await target.read(read)


async def _draft_text(app: FastAPI, space: ApiSpace, rel: str, text: str) -> None:
    """Écrit un fichier tel quel dans le brouillon de l'administrateur, sans passer par le
    service des thèmes (un fichier modifié par une autre voie)."""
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


async def _delete_billing(app: FastAPI, space: ApiSpace) -> None:
    """L'application « Facturation » est supprimée de la cartographie, dans le brouillon."""
    error, read = await _call(
        app, "read_document", space, document_type="carto_objet", identity=BILLING_ID
    )
    assert not error, read
    entry = {
        "document_type": "carto_objet",
        "identity": BILLING_ID,
        "delete": True,
        "version": read["version"],
    }
    error, body = await _write(app, space, [entry])
    assert not error and body["documents"][0]["action"] == "deleted", body
    assert await _draft(app, space, BILLING_FILE) is None


ATELIER_CONTENT = {
    "label": "Atelier facturation",
    "description": "Ce qu'on regarde pendant l'atelier.",
    "references": [BILLING.mapping(), CRM.mapping(), GUIDE.mapping()],
}


async def _create_atelier(app: FastAPI, space: ApiSpace) -> dict[str, Any]:
    error, body = await _write(app, space, [_theme(ATELIER, ATELIER_CONTENT)])
    assert not error, body
    written: dict[str, Any] = body
    return written


# --- Lister les thèmes, lire un thème --------------------------------------------------------


async def test_les_types_sont_declares_aux_agents(app: FastAPI, space: ApiSpace) -> None:
    result = await call_tool(app, AGENT, "list_document_types", {})
    assert not result.is_error, result
    kinds = {k["document_type"]: k for k in result.structured_content["document_types"]}
    theme, document = kinds["theme"], kinds["theme_document"]
    assert [f["name"] for f in theme["identity"]] == ["slug"]
    assert [f["name"] for f in document["identity"]] == ["theme", "document"]
    for kind in (theme, document):
        assert (kind["syntax"], kind["standard"], kind["path"], kind["writable"]) == (
            "jsonpath",
            "theme",
            {"rule": "forbidden"},
            True,
        )
        assert (kind["write_capability"], kind["read_capability"]) == (
            "themes:write",
            "themes:read",
        )
    assert [f["name"] for f in theme["list_filters"]] == ["contains"]


async def test_un_agent_liste_les_themes_et_lit_un_theme(app: FastAPI, space: ApiSpace) -> None:
    [listed] = await _list(app, space)
    assert (listed["identity"], listed["name"], listed["path"]) == (
        {"slug": "parcours-client"},
        "Parcours client",
        PARCOURS_MANIFEST,
    )
    assert (listed["description"], listed["reference_count"], listed["documents"]) == (
        "Ce que traverse un client.",
        2,
        ["notes"],
    )
    assert listed["references_by_type"] == {"carto_objet": 1, "documentation": 1}
    assert listed["version"] and "unpublished" not in listed
    # Lire : label, description, références — le type de document de l'élément et son
    # identité ; la version est celle de la liste.
    read = await _read(app, space, {"slug": "parcours-client"}, branch=None)
    assert read["content"] == {
        "label": "Parcours client",
        "description": "Ce que traverse un client.",
        "references": [CRM.mapping(), GUIDE.mapping()],
    }
    assert (read["path"], read["version"]) == (PARCOURS_MANIFEST, listed["version"])
    # L'élément référencé se lit par son type et son identité.
    error, crm = await _call(
        app,
        "read_document",
        space,
        document_type=CRM.type,
        identity={"type": "application", "key": "APP-CRM"},
    )
    assert not error and crm["content"]["nom"] == "CRM", crm
    # Filtre « contains » (les thèmes qui référencent un élément) et recherche.
    assert [d["name"] for d in await _list(app, space, filters={"contains": GUIDE.mapping()})] == [
        "Parcours client"
    ]
    assert await _list(app, space, filters={"contains": BILLING.mapping()}) == []
    assert [d["name"] for d in await _list(app, space, search="app-crm")] == ["Parcours client"]
    assert await _list(app, space, search="introuvable") == []
    error, bad = await _call(
        app, "list_documents", space, document_type="theme", filters={"contains": {"key": "X"}}
    )
    assert error and (bad["error"], bad["path"]) == ("list_filter_invalid", "$.filters.contains")
    # Les documents locaux : listés et lus comme des documents.
    [notes] = await _list(app, space, "theme_document", identity={"theme": "parcours-client"})
    assert (notes["identity"], notes["name"], notes["path"], notes["theme_label"]) == (
        {"theme": "parcours-client", "document": "notes"},
        "Notes de l'atelier",
        PARCOURS_NOTES,
        "Parcours client",
    )
    document = await _read(app, space, notes["identity"], "theme_document")
    assert document["content"] == {"title": "Notes de l'atelier", "markdown": NOTES_TEXT}
    assert (document["path"], document["version"]) == (PARCOURS_NOTES, notes["version"])
    # Introuvable, identité invalide.
    error, unknown = await _call(
        app, "read_document", space, document_type="theme", identity={"slug": "absent"}
    )
    assert error and unknown["error"] == "document_not_found"
    error, bad = await _call(
        app, "read_document", space, document_type="theme", identity={"slug": "Mon Thème"}
    )
    assert error and (bad["error"], bad["path"]) == ("write_identity_invalid", "$.identity.slug")


# --- Critère 2 : créer un thème et y rattacher des objets existants, dans le brouillon ------


async def test_un_agent_cree_le_theme_atelier_facturation_dans_le_brouillon(
    app: FastAPI, space: ApiSpace
) -> None:
    """Un agent crée le thème « Atelier facturation », y rattache des objets existants et
    y crée un document local : les fichiers `themes/<slug>/` sont dans le brouillon de la
    personne et se relisent par le service des thèmes — ce que montre l'écran Thèmes."""
    error, body = await _write(
        app,
        space,
        [
            # Ordre libre : le document local avant son thème.
            _document(ATELIER, "compte-rendu", {"markdown": REPORT_TEXT}),
            _theme(ATELIER, ATELIER_CONTENT),
        ],
    )
    assert not error, body
    assert body["written"] is True and body["revision"].startswith("draft:")
    assert [(d["document_type"], d["action"], d["path"]) for d in body["documents"]] == [
        ("theme_document", "created", ATELIER_REPORT),
        ("theme", "created", ATELIER_MANIFEST),
    ]
    assert body["changed_paths"] == [ATELIER_REPORT, ATELIER_MANIFEST]
    assert body["warnings"] == []
    # Dans le brouillon, relu par le service des thèmes.
    expected = Theme(
        ATELIER, "Atelier facturation", "Ce qu'on regarde pendant l'atelier.", (CRM, BILLING, GUIDE)
    )
    assert await _in_draft(app, space, lambda root: read_theme(root, ATELIER)) == expected
    themes = await _in_draft(app, space, read_themes)
    assert [t.label for t in themes.themes] == ["Atelier facturation", "Parcours client"]
    assert themes.problems == []
    assert await _in_draft(app, space, lambda root: broken_references(root, expected)) == []
    [report] = await _in_draft(app, space, lambda root: local_documents(root, ATELIER))
    assert (report.id, report.title, report.file) == (
        "compte-rendu",
        "Compte rendu",
        ATELIER_REPORT,
    )
    assert await _draft(app, space, ATELIER_MANIFEST) == dump_manifest(expected).encode()
    assert await _draft(app, space, ATELIER_REPORT) == REPORT_TEXT.encode()
    # Jamais en publication : la version publiée n'a pas le thème.
    assert forge_read(space, ATELIER_MANIFEST) is None
    assert forge_read(space, ATELIER_REPORT) is None
    assert [d["name"] for d in await _list(app, space)] == ["Parcours client"]
    draft = {d["identity"]["slug"]: d for d in await _list(app, space, branch="draft")}
    assert list(draft) == [ATELIER, "parcours-client"]
    created = draft[ATELIER]
    assert (created["name"], created["unpublished"]) == ("Atelier facturation", True)
    assert (created["reference_count"], created["documents"]) == (3, ["compte-rendu"])
    assert created["version"] == body["documents"][1]["version"]
    assert "unpublished" not in draft["parcours-client"]
    # Les éléments rattachés n'ont pas été touchés.
    assert await _draft(app, space, BILLING_FILE) == BILLING_TEXT.encode()
    assert await _draft(app, space, GUIDE_FILE) == GUIDE_TEXT.encode()


async def test_un_agent_modifie_et_supprime_un_document_local(
    app: FastAPI, space: ApiSpace
) -> None:
    notes = {"theme": "parcours-client", "document": "notes"}
    read = await _read(app, space, notes, "theme_document")
    error, patched = await _call(
        app,
        "patch_document",
        space,
        document_type="theme_document",
        identity=notes,
        version=read["version"],
        operations=[{"op": "set", "path": "$.markdown", "value": "# Notes finales\n"}],
    )
    assert not error, patched
    read = await _read(app, space, notes, "theme_document")
    assert read["content"] == {"title": "Notes finales", "markdown": "# Notes finales\n"}
    assert forge_read(space, PARCOURS_NOTES) == NOTES_TEXT
    # Remplacer (version donnée ; sans elle, refus), puis supprimer.
    rewritten = {"markdown": "# Notes finales\n\nRelues.\n"}
    error, stale = await _write(app, space, [_document("parcours-client", "notes", rewritten)])
    assert error and stale["errors"][0]["code"] == "write_exists", stale
    entry = _document("parcours-client", "notes", rewritten, version=read["version"])
    error, replaced = await _write(app, space, [entry])
    assert not error and replaced["documents"][0]["action"] == "replaced", replaced
    version = replaced["documents"][0]["version"]
    entry = _document("parcours-client", "notes", delete=True, version=version)
    error, deleted = await _write(app, space, [entry])
    assert not error and deleted["documents"][0]["action"] == "deleted", deleted
    assert await _draft(app, space, PARCOURS_NOTES) is None
    # Le thème reste, sans son document.
    assert await _draft(app, space, PARCOURS_MANIFEST) == dump_manifest(PARCOURS).encode()


# --- Critère 3 : retirer une référence laisse l'original intact ----------------------------


async def test_un_agent_ajoute_et_retire_des_references_l_original_reste_intact(
    app: FastAPI, space: ApiSpace
) -> None:
    read = await _read(app, space, {"slug": "parcours-client"})
    # Ajouter : à la suite de la liste ; le thème la garde triée.
    error, patched = await _patch(
        app,
        space,
        "parcours-client",
        read["version"],
        [{"op": "add", "path": "$.references[2]", "value": BILLING.mapping()}],
    )
    assert not error, patched
    assert patched["changed_paths"] == [PARCOURS_MANIFEST]
    read = await _read(app, space, {"slug": "parcours-client"})
    assert read["content"]["references"] == [CRM.mapping(), BILLING.mapping(), GUIDE.mapping()]
    # Retirer la référence vers le CRM : seul le manifeste du thème change.
    error, patched = await _patch(
        app,
        space,
        "parcours-client",
        read["version"],
        [{"op": "remove", "path": "$.references[0]"}],
    )
    assert not error, patched
    assert patched["changed_paths"] == [PARCOURS_MANIFEST]
    read = await _read(app, space, {"slug": "parcours-client"})
    assert read["content"]["references"] == [BILLING.mapping(), GUIDE.mapping()]
    # L'original est intact : son fichier, octet pour octet, et il se lit toujours.
    assert await _draft(app, space, CRM_FILE) == CRM_TEXT.encode()
    error, crm = await _call(
        app,
        "read_document",
        space,
        document_type="carto_objet",
        identity={"type": "application", "key": "APP-CRM"},
        branch="draft",
    )
    assert not error and crm["content"]["nom"] == "CRM" and crm["unpublished"] is False, crm
    # Remplacer le thème entier sans la référence vers le document : même effet.
    content = {**read["content"], "references": [BILLING.mapping()]}
    error, replaced = await _write(
        app, space, [_theme("parcours-client", content, version=read["version"])]
    )
    assert not error and replaced["changed_paths"] == [PARCOURS_MANIFEST], replaced
    assert await _draft(app, space, GUIDE_FILE) == GUIDE_TEXT.encode()
    theme = await _in_draft(app, space, lambda root: read_theme(root, "parcours-client"))
    assert theme is not None and theme.references == (BILLING,)
    # Rien de publié : la version publiée garde ses deux références.
    assert forge_read(space, PARCOURS_MANIFEST) == dump_manifest(PARCOURS)


async def test_supprimer_un_theme_garde_les_originaux(app: FastAPI, space: ApiSpace) -> None:
    read = await _read(app, space, {"slug": "parcours-client"})
    error, deleted = await _write(
        app, space, [_theme("parcours-client", delete=True, version=read["version"])]
    )
    assert not error and deleted["documents"][0]["action"] == "deleted", deleted
    # Le répertoire du thème part entier : son manifeste et ses documents locaux.
    assert await _draft(app, space, PARCOURS_MANIFEST) is None
    assert await _draft(app, space, PARCOURS_NOTES) is None
    assert await _draft(app, space, CRM_FILE) == CRM_TEXT.encode()
    assert await _draft(app, space, GUIDE_FILE) == GUIDE_TEXT.encode()
    assert await _list(app, space, branch="draft") == []


# --- Refus nommés, droits ------------------------------------------------------------------


async def test_refus_nommes_a_l_ecriture(app: FastAPI, space: ApiSpace) -> None:
    """Mêmes contrôles que le service des thèmes ; rien d'écrit au moindre refus ; `aide`
    vers le standard."""
    unknown = {"type": "carto_objet", "id": "application/APP-ABSENTE"}
    cases: list[tuple[dict[str, Any], str, str]] = [
        (_theme("sans-label", {"description": "x"}), "theme_label_missing", "content.label"),
        (_theme("long", {"label": "x" * 201}), "theme_label_too_long", "content.label"),
        (
            _theme("type", {"label": "T", "references": [{"type": "contrat", "id": "CTR-1"}]}),
            "theme_reference_type_unknown",
            "content.references[0].type",
        ),
        (
            _theme("ident", {"label": "T", "references": [{"type": "sequence", "id": "seq 1"}]}),
            "theme_reference_id_invalid",
            "content.references[0].id",
        ),
        (
            _theme("absent", {"label": "T", "references": [CRM.mapping(), unknown]}),
            "theme_reference_unknown",
            "content.references[1]",
        ),
        (
            _theme("champ", {"label": "T", "titre": "T"}),
            "write_content_invalid",
            "content.titre",
        ),
        (
            _theme("liste", {"label": "T", "references": "application/APP-CRM"}),
            "write_content_invalid",
            "content.references",
        ),
        (
            _theme("entree", {"label": "T", "references": ["application/APP-CRM"]}),
            "write_content_invalid",
            "content.references[0]",
        ),
        (
            _theme("cle", {"label": "T", "references": [{"type": "carto_objet"}]}),
            "write_content_invalid",
            "content.references[0].id",
        ),
        (_theme("Mon Thème", {"label": "T"}), "write_identity_invalid", "identity.slug"),
        (
            _document("absent", "notes", {"markdown": "# X\n"}),
            "theme_not_found",
            "identity.theme",
        ),
        (
            _document("parcours-client", "Mes Notes", {"markdown": "# X\n"}),
            "write_identity_invalid",
            "identity.document",
        ),
        (
            _document("parcours-client", "titre", {"markdown": "# X\n", "title": "Autre"}),
            "write_content_invalid",
            "content.title",
        ),
        (
            _document("parcours-client", "texte", {"markdown": 12}),
            "write_content_invalid",
            "content.markdown",
        ),
    ]
    for entry, code, where in cases:
        error, body = await _write(app, space, [entry])
        assert error and body["error"] == "write_refused", (code, body)
        [refusal] = body["errors"]
        assert (refusal["code"], refusal["path"]) == (code, f"$.documents[0].{where}"), refusal
        if code not in ("write_identity_invalid", "theme_not_found"):
            assert refusal["aide"] == STANDARD, refusal
    assert [d["identity"]["slug"] for d in await _list(app, space, branch="draft")] == [
        "parcours-client"
    ]
    # Le refus d'une référence dit ce qui est attendu.
    error, body = await _write(
        app, space, [_theme("type", {"label": "T", "references": [{"type": "x", "id": "y"}]})]
    )
    assert error and body["errors"][0]["expected"] == [
        "carto_objet",
        "carto_modele",
        "sequence",
        "processus",
        "decision",
        "documentation",
    ]
    # Un slug déjà pris : le thème existe, sans version c'est un refus.
    error, body = await _write(app, space, [_theme("parcours-client", {"label": "Autre"})])
    assert error and body["errors"][0]["code"] == "write_exists", body
    # Un document local déjà là, de même.
    error, body = await _write(
        app, space, [_document("parcours-client", "notes", {"markdown": "# X\n"})]
    )
    assert error and body["errors"][0]["code"] == "write_exists", body


async def test_les_droits_sont_ceux_de_l_ecran(app: FastAPI, space: ApiSpace) -> None:
    """Lire demande « Thèmes : consulter », écrire « Thèmes : modifier » : une personne qui
    ne fait que consulter liste et lit, mais n'écrit pas."""
    error, listed = await _call(app, "list_documents", space, token=READER, document_type="theme")
    assert not error and listed["total"] == 1, listed
    error, read = await _call(
        app,
        "read_document",
        space,
        token=READER,
        document_type="theme",
        identity={"slug": "parcours-client"},
    )
    assert not error and read["content"]["label"] == "Parcours client", read
    for entry in (
        _theme("notes", {"label": "Notes"}),
        _document("parcours-client", "autre", {"markdown": "# X\n"}),
    ):
        error, body = await _call(
            app, "write_documents", space, token=READER, message="Thèmes", documents=[entry]
        )
        assert error, body
        [refusal] = body["errors"]
        assert (refusal["path"], refusal["code"]) == (
            "$.documents[0].document_type",
            "document_type_forbidden",
        )
    # Sans « Thèmes : consulter », la liste elle-même est refusée.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = '{spaces:read}' WHERE name = 'themes-lecture'"
        )
    for document_type in ("theme", "theme_document"):
        error, body = await _call(
            app, "list_documents", space, token=READER, document_type=document_type
        )
        assert error and (body["error"], body["capability"]) == (
            "primitive_forbidden",
            "themes:read",
        )


# --- Critère 1 : la référence cassée à la validation du brouillon --------------------------


async def test_supprimer_un_objet_reference_fait_apparaitre_la_reference_cassee(
    app: FastAPI, space: ApiSpace
) -> None:
    """Supprimer un objet de la cartographie référencé par un thème fait apparaître la
    référence cassée à la validation du brouillon : un avertissement sur le manifeste du
    thème, comme une relation Flux vers un contrat disparu ; la publication n'est pas
    bloquée."""
    await set_credential(app, space)
    await _create_atelier(app, space)
    files = await _validated(app, space)
    manifest = files[ATELIER_MANIFEST]
    assert (manifest["document_type"], manifest["identity"]) == ("theme", {"slug": ATELIER})
    assert all(not f["problems"] for p, f in files.items() if p.startswith("themes/"))
    notes = files[PARCOURS_NOTES]
    assert (notes["document_type"], notes["identity"]) == (
        "theme_document",
        {"theme": "parcours-client", "document": "notes"},
    )
    # L'application « Facturation » est supprimée ailleurs, dans la cartographie.
    await _delete_billing(app, space)
    files = await _validated(app, space)
    manifest = files[ATELIER_MANIFEST]
    assert _problems(manifest) == [("themes", "theme_reference_broken", False)]
    assert manifest["problems"][0]["args"] == {
        "slug": ATELIER,
        "type": "carto_objet",
        "id": "application/APP-FACTURATION",
    }
    assert manifest["status"] != "error"
    # Le thème qui ne la référençait pas n'a rien.
    assert files[PARCOURS_MANIFEST]["problems"] == []
    assert "validation_errors" not in await _reasons(space)
    # Rien n'est retiré d'office : la référence reste, lue cassée par l'agent.
    read = await _read(app, space, {"slug": ATELIER})
    assert read["content"]["references"] == [
        CRM.mapping(),
        {**BILLING.mapping(), "broken": True},
        GUIDE.mapping(),
    ]
    # L'agent retire la référence : le constat disparaît.
    error, patched = await _patch(
        app, space, ATELIER, read["version"], [{"op": "remove", "path": "$.references[1]"}]
    )
    assert not error, patched
    files = await _validated(app, space)
    assert files[ATELIER_MANIFEST]["problems"] == []
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "Thèmes"})
    assert published.status_code == 200, published.text
    assert forge_read(space, ATELIER_MANIFEST) == dump_manifest(
        Theme(ATELIER, "Atelier facturation", "Ce qu'on regarde pendant l'atelier.", (CRM, GUIDE))
    )


async def test_une_reference_cassee_ne_bloque_pas_la_publication(
    app: FastAPI, space: ApiSpace
) -> None:
    await set_credential(app, space)
    await _create_atelier(app, space)
    await _delete_billing(app, space)
    files = await _validated(app, space)
    assert _problems(files[ATELIER_MANIFEST]) == [("themes", "theme_reference_broken", False)]
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "Thèmes"})
    assert published.status_code == 200, published.text
    assert forge_read(space, BILLING_FILE) is None
    published_manifest = forge_read(space, ATELIER_MANIFEST)
    assert published_manifest is not None and "application/APP-FACTURATION" in published_manifest


async def test_une_reference_cassee_se_garde_a_l_ecriture(app: FastAPI, space: ApiSpace) -> None:
    """Le contenu relu, avec sa référence cassée, se réécrit tel quel : `broken` est calculé
    à la lecture, jamais écrit ; l'écriture prévient qu'une référence cassée reste."""
    await _create_atelier(app, space)
    await _delete_billing(app, space)
    read = await _read(app, space, {"slug": ATELIER})
    content = {**read["content"], "label": "Atelier facturation 2027"}
    error, body = await _write(app, space, [_theme(ATELIER, content, version=read["version"])])
    assert not error and body["documents"][0]["action"] == "replaced", body
    [warning] = body["warnings"]
    assert "application/APP-FACTURATION" in warning["message"]
    manifest = await _draft(app, space, ATELIER_MANIFEST)
    assert manifest is not None and b"broken" not in manifest
    theme = await _in_draft(app, space, lambda root: read_theme(root, ATELIER))
    assert theme is not None and theme.label == "Atelier facturation 2027"
    assert theme.references == (CRM, BILLING, GUIDE)
    # Une fois retirée, elle ne se rajoute pas : l'élément n'existe plus.
    read = await _read(app, space, {"slug": ATELIER})
    kept = [r for r in read["content"]["references"] if not r.get("broken")]
    error, body = await _write(
        app,
        space,
        [_theme(ATELIER, {**read["content"], "references": kept}, version=read["version"])],
    )
    assert not error and body["warnings"] == [], body
    read = await _read(app, space, {"slug": ATELIER})
    again = {**read["content"], "references": [*kept, BILLING.mapping()]}
    error, body = await _write(app, space, [_theme(ATELIER, again, version=read["version"])])
    assert error and body["errors"][0]["code"] == "theme_reference_unknown", body
    assert body["errors"][0]["path"] == "$.documents[0].content.references[2]"


async def test_un_manifeste_casse_par_une_autre_voie(app: FastAPI, space: ApiSpace) -> None:
    """Un manifeste sans label bloque la publication ; un agent le corrige. Un manifeste
    qui n'est pas un objet ne se lit pas par les primitives : le refus le dit."""
    await set_credential(app, space)
    await _draft_text(app, space, "themes/sans-label/manifest.yaml", "description: Sans label.\n")
    await _draft_text(app, space, "themes/casse/manifest.yaml", "- liste\n")
    files = await _validated(app, space)
    assert _problems(files["themes/sans-label/manifest.yaml"]) == [
        ("themes", "theme_label_missing", True)
    ]
    assert _problems(files["themes/casse/manifest.yaml"]) == [("themes", "theme_unreadable", True)]
    assert "validation_errors" in await _reasons(space)
    read = await _read(app, space, {"slug": "sans-label"})
    assert read["content"] == {
        "label": "sans-label",
        "description": "Sans label.",
        "references": [],
    }
    error, patched = await _patch(
        app,
        space,
        "sans-label",
        read["version"],
        [{"op": "set", "path": "$.label", "value": "Avec un label"}],
    )
    assert not error, patched
    files = await _validated(app, space)
    assert files["themes/sans-label/manifest.yaml"]["problems"] == []
    error, body = await _call(
        app,
        "read_document",
        space,
        document_type="theme",
        identity={"slug": "casse"},
        branch="draft",
    )
    assert error and body["error"] == "theme_unreadable", body
    # Illisible, il n'est pas dans la liste des thèmes.
    listed = await _list(app, space, branch="draft")
    assert [d["identity"]["slug"] for d in listed] == ["sans-label", "parcours-client"]


# --- Le service et le validateur, sans la base ---------------------------------------------


def _put(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _elements(root: Path) -> None:
    _put(root, CRM_FILE, CRM_TEXT)
    _put(root, BILLING_FILE, BILLING_TEXT)
    _put(root, GUIDE_FILE, GUIDE_TEXT)


def test_save_theme_ecrit_le_theme_entier(tmp_path: Path) -> None:
    """Créer puis remplacer : le label, la description et la liste des références, sans
    doublon et dans l'ordre du format."""
    _elements(tmp_path)
    created = save_theme(
        tmp_path, ATELIER, " Atelier  facturation ", " x ", [GUIDE, CRM, CRM], create=True
    )
    assert created == Theme(ATELIER, "Atelier facturation", "x", (CRM, GUIDE))
    assert read_theme(tmp_path, ATELIER) == created
    replaced = save_theme(tmp_path, ATELIER, "Atelier", "", [BILLING], create=False)
    assert replaced == Theme(ATELIER, "Atelier", "", (BILLING,))
    assert (tmp_path / ATELIER_MANIFEST).read_text(encoding="utf-8") == dump_manifest(replaced)
    # Retirer une référence ne touche que le manifeste.
    assert (tmp_path / CRM_FILE).read_text(encoding="utf-8") == CRM_TEXT
    assert (tmp_path / GUIDE_FILE).read_text(encoding="utf-8") == GUIDE_TEXT


def test_save_theme_cree_sur_un_repertoire_sans_aucun_fichier(tmp_path: Path) -> None:
    """Un thème supprimé dans le brouillon laisse son répertoire, vidé de ses fichiers, dans
    la copie de travail : son slug reste libre pour un agent comme à l'écran (même règle
    que `create_theme`, ticket eae7f3df)."""
    (tmp_path / "themes" / ATELIER / "brouillons").mkdir(parents=True)
    created = save_theme(tmp_path, ATELIER, "Atelier", "", [], create=True)
    assert read_theme(tmp_path, ATELIER) == created
    with pytest.raises(ThemeError) as refused:
        save_theme(tmp_path, ATELIER, "Atelier", "", [], create=True)
    assert refused.value.code == "theme_slug_taken"


def test_save_theme_refuse_sans_rien_ecrire(tmp_path: Path) -> None:
    _elements(tmp_path)
    create_theme(tmp_path, "pris", "Pris")
    absent = Reference(CARTO_OBJECT, "application/APP-ABSENTE")
    cases: list[tuple[str, str, list[Reference], bool, str]] = [
        ("Mon Thème", "T", [], True, "theme_slug_invalid"),
        ("pris", "T", [], True, "theme_slug_taken"),
        ("neuf", " ", [], True, "theme_label_missing"),
        ("neuf", "x" * 201, [], True, "theme_label_too_long"),
        ("neuf", "T", [Reference("contrat", "CTR-1")], True, "theme_reference_type_unknown"),
        ("neuf", "T", [Reference("sequence", "seq 1")], True, "theme_reference_id_invalid"),
        ("neuf", "T", [CRM, absent], True, "theme_reference_unknown"),
        ("absent", "T", [], False, "theme_not_found"),
        ("pris", "T", [CRM, absent], False, "theme_reference_unknown"),
    ]
    for slug, label, references, create, code in cases:
        with pytest.raises(ThemeError) as refused:
            save_theme(tmp_path, slug, label, "", references, create=create)
        assert refused.value.code == code, (slug, code)
    assert [t.slug for t in read_themes(tmp_path).themes] == ["pris"]
    assert read_theme(tmp_path, "pris") == Theme("pris", "Pris")
    assert not (tmp_path / "themes/neuf").exists()


def test_save_theme_garde_une_reference_deja_la_meme_cassee(tmp_path: Path) -> None:
    """Une référence déjà dans le thème est gardée même si son élément a disparu ; elle ne
    s'ajoute pas à un autre thème, ni de nouveau une fois retirée."""
    _elements(tmp_path)
    save_theme(tmp_path, ATELIER, "Atelier", "", [BILLING, CRM], create=True)
    (tmp_path / BILLING_FILE).unlink()
    kept = save_theme(tmp_path, ATELIER, "Atelier 2027", "", [BILLING, CRM, GUIDE], create=False)
    assert kept.references == (CRM, BILLING, GUIDE)
    assert broken_references(tmp_path, kept) == [BILLING]
    removed = save_theme(tmp_path, ATELIER, "Atelier 2027", "", [CRM, GUIDE], create=False)
    assert removed.references == (CRM, GUIDE)
    with pytest.raises(ThemeError) as refused:
        save_theme(tmp_path, ATELIER, "Atelier 2027", "", [BILLING, CRM, GUIDE], create=False)
    assert refused.value.code == "theme_reference_unknown"
    assert read_theme(tmp_path, ATELIER) == removed


def test_le_validateur_lit_un_theme_et_marque_les_references_cassees(tmp_path: Path) -> None:
    _elements(tmp_path)
    kind = resolve_document_type("theme")
    location = kind.locate(tmp_path, {"slug": ATELIER})
    assert (location.path, location.identity) == (ATELIER_MANIFEST, {"slug": ATELIER})
    assert kind.store.read(tmp_path, location) is None
    content = {"label": "Atelier", "references": [BILLING.mapping(), CRM.mapping()]}
    assert kind.store.write(tmp_path, location, content, create=True) == []
    read = kind.store.read(tmp_path, location)
    assert read is not None and read.path == ATELIER_MANIFEST
    # Toujours les trois champs : une modification par chemin vise un nœud qui existe.
    assert read.content == {
        "label": "Atelier",
        "description": "",
        "references": [CRM.mapping(), BILLING.mapping()],
    }
    (tmp_path / BILLING_FILE).unlink()
    read = kind.store.read(tmp_path, location)
    assert read is not None and read.content["references"] == [
        CRM.mapping(),
        {**BILLING.mapping(), "broken": True},
    ]
    # Le contenu relu se réécrit tel quel ; `broken` n'est pas écrit dans le manifeste.
    [warning] = kind.store.write(tmp_path, location, read.content, create=False)
    assert "application/APP-FACTURATION" in warning
    assert "broken" not in (tmp_path / ATELIER_MANIFEST).read_text(encoding="utf-8")
    with pytest.raises(DocumentError) as refused:
        broken = {**BILLING.mapping(), "broken": "oui"}
        kind.store.write(tmp_path, location, {"label": "A", "references": [broken]}, create=False)
    assert (refused.value.code, refused.value.field) == (
        "write_content_invalid",
        "$.references[0].broken",
    )
    # Un manifeste absent ou illisible : un refus nommé, jamais une lecture vide. (Un
    # répertoire sans aucun fichier n'est pas un thème : celui-ci garde un document.)
    for slug, file, text, code in (
        ("sans-manifeste", "note.md", "# Note\n", "theme_manifest_missing"),
        ("casse", "manifest.yaml", "- liste\n", "theme_unreadable"),
    ):
        _put(tmp_path, f"themes/{slug}/{file}", text)
        with pytest.raises(DocumentError) as refused:
            kind.store.read(tmp_path, kind.locate(tmp_path, {"slug": slug}))
        assert refused.value.code == code


def test_le_validateur_des_documents_locaux(tmp_path: Path) -> None:
    kind = resolve_document_type("theme_document")
    identity = {"theme": ATELIER, "document": "notes"}
    location = kind.locate(tmp_path, identity)
    assert (location.path, location.identity) == (f"themes/{ATELIER}/notes.md", identity)
    # Sans thème : rien à lire, et l'écriture nomme le thème manquant.
    assert kind.store.read(tmp_path, location) is None
    with pytest.raises(DocumentError) as refused:
        kind.store.write(tmp_path, location, {"markdown": "# Notes\n"}, create=True)
    assert (refused.value.code, refused.value.field) == ("theme_not_found", "theme")
    create_theme(tmp_path, ATELIER, "Atelier")
    assert kind.store.read(tmp_path, location) is None
    assert kind.store.write(tmp_path, location, {"markdown": "# Notes\n"}, create=True) == []
    read = kind.store.read(tmp_path, location)
    assert read is not None and read.content == {"title": "Notes", "markdown": "# Notes\n"}
    # Le titre relu est accepté ; un autre est refusé plutôt qu'ignoré.
    changed = {"title": "Notes", "markdown": "# Notes finales\n"}
    assert kind.store.write(tmp_path, location, changed, create=False) == []
    with pytest.raises(DocumentError) as refused:
        kind.store.write(tmp_path, location, {"title": "Autre", "markdown": "# N\n"}, create=False)
    assert (refused.value.code, refused.value.field) == ("write_content_invalid", "$.title")
    # Un Markdown qui n'est pas en UTF-8 se lit quand même : il peut être remplacé.
    (tmp_path / f"themes/{ATELIER}/binaire.md").write_bytes(b"\xff\xfe")
    binary = kind.locate(tmp_path, {"theme": ATELIER, "document": "binaire"})
    read = kind.store.read(tmp_path, binary)
    assert read is not None and read.content["title"] == "binaire"
    assert kind.store.write(tmp_path, binary, {"markdown": "# Relu\n"}, create=False) == []
    # Une copie de raw ou un lien, écrits à la main : ces primitives n'y touchent pas.
    _put(tmp_path, f"themes/{ATELIER}/site.link.yaml", "titre: Site\nurl: https://x.example\n")
    link = kind.locate(tmp_path, {"theme": ATELIER, "document": "site"})
    with pytest.raises(DocumentError) as refused:
        kind.store.read(tmp_path, link)
    assert refused.value.code == "theme_document_unsupported"
    with pytest.raises(DocumentError) as refused:
        kind.store.delete(tmp_path, link)
    assert refused.value.code == "theme_document_unsupported"
    kind.store.delete(tmp_path, location)
    assert not (tmp_path / f"themes/{ATELIER}/notes.md").exists()
    assert mcp.STANDARD == "theme" and kind.standard == "theme"
