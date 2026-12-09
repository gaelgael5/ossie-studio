"""Primitives MCP : lire et écrire un contrat de fichiers (ticket docflow 5a6c232e).

Une spécification inventée (deux parties, deux fichiers dont un de vingt colonnes, une
colonne qui commande avec quinze valeurs et leurs règles, une liste, un catalogue de clés)
est créée **uniquement par MCP**, puis relue à l'identique. Les contrôles et les codes sont
ceux de l'écran ; rejouer une écriture ne change rien ; une version figée n'est pas écrite.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from tests.conftest import create_plain_user
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_mcp_document_writes import _draft

AGENT = "agent-fichiers"
READER = "agent-fichiers-lecture"
PRIMITIVES = [
    "list_documents",
    "read_document",
    "write_documents",
    "create_files_contract_version",
    "write_files_contract",
    "remove_files_contract_items",
    "set_files_contract_version_note",
]
KEY = "CTR-TEST"
CONTENT_PATH = "contrats/tests.ctr-test.1.0.fichiers.yaml"

# --- La spécification inventée, sous la forme que la lecture rend ---------------------------

_TYPES = [f"TYPE_{n:02d}" for n in range(1, 16)]
_PARTIES = [{"cle": "partie-a", "nom": "Partie A"}, {"cle": "partie-b", "nom": "Partie B"}]
_LISTS = [
    {
        "cle": "type-ligne",
        "nom": "Type de ligne",
        "valeurs": [{"valeur": v, "description": f"Ligne {v}"} for v in _TYPES],
    },
    {"cle": "codes", "nom": "Codes", "valeurs": [{"valeur": c} for c in ("C1", "C2", "C3")]},
]
_SHAPE = {
    "type": "separateur",
    "separateur": ",",
    "encodage": "utf-8",
    "bom": True,
    "entete": True,
    "guillemet": '"',
    "echappement": '"',
}
_FILE_A = {
    "cle": "fichier-a",
    "nom": "FICHIER_A",
    "emetteurs": ["partie-a"],
    "forme": {
        "type": "separateur",
        "separateur": ";",
        "encodage": "utf-8",
        "bom": False,
        "entete": False,
    },
    "colonnes": [
        {"nom": "Identifiant", "type": "entier", "obligation": "obligatoire"},
        {"nom": "Libelle", "type": "texte", "longueur": 40, "obligation": "facultative"},
        {"nom": "Jour", "type": "date", "format": "AAAA-MM-JJ", "obligation": "facultative"},
    ],
}
_ATTRIBUTES = {
    "nom": "Attributs",
    "type": "texte",
    "obligation": "facultative",
    "plusieurs": {
        "separateur": "|",
        "paire": "=",
        "cles": [
            {"cle": "CLE_A", "type": "texte", "liste": "codes"},
            {"cle": "CLE_B", "type": "decimal"},
            {"cle": "CLE_C", "type": "texte", "format": "[A-Z]{2}[0-9]{4}"},
        ],
    },
}
_COLUMNS_B = [
    {
        "nom": "TypeLigne",
        "type": "texte",
        "longueur": 20,
        "obligation": "obligatoire",
        "liste": "type-ligne",
    },
    {"nom": "Code", "type": "texte", "obligation": "facultative", "liste": "codes"},
    _ATTRIBUTES,
    *(
        {
            "nom": f"Champ{n:02d}",
            "type": "texte",
            "description": f"Champ {n}",
            "obligation": "facultative",
        }
        for n in range(4, 21)
    ),
]


def _rule(rank: int, value: str) -> dict[str, Any]:
    rule: dict[str, Any] = {"valeur": value, "emetteur": "partie-a" if rank % 2 else "partie-b"}
    rule["colonnes"] = [
        {"colonne": "Code", "obligation": "obligatoire", "valeurs": ["C1", "C2"]},
        {"colonne": "Attributs", "cles": ["CLE_A"]},
        {"colonne": f"Champ{4 + rank:02d}", "obligation": "vide", "note": "Pas pour ce type"},
    ]
    return rule


_FILE_B = {
    "cle": "fichier-b",
    "nom": "FICHIER_B",
    "emetteurs": ["partie-a", "partie-b"],
    "modele_nom": "FICHIER_B_<AAAAMMJJ>_<NNN>.csv",
    "forme": _SHAPE,
    "colonnes": _COLUMNS_B,
    "commande": "TypeLigne",
    "regles": [_rule(rank, value) for rank, value in enumerate(_TYPES)],
}
SPEC = {"parties": _PARTIES, "listes": _LISTS, "fichiers": [_FILE_A, _FILE_B]}


# --- Banc --------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('fic', $1, true) "
            "RETURNING id",
            PRIMITIVES,
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    # Léa consulte les Contrats sans pouvoir les écrire (les droits de l'écran).
    await create_plain_user(app, "lea@example.org", "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        lea_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
        read_only = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('contrats-lecture', "
            "'{spaces:read,contrats:read}') RETURNING id"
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
    manifest = {"domaine": "Tests", "cle": KEY, "nom": "Contrat de test", "format": "fichiers"}
    doc = {"document_type": "contrat", "identity": {"key": KEY}, "content": manifest}
    error, body = await _call(app, "write_documents", api_space, message="m", documents=[doc])
    assert not error, body
    error, body = await _call(app, "create_files_contract_version", api_space, **_V1)
    assert not error, body
    return api_space


_V1 = {"contrat": KEY, "version": "1.0"}


async def _call(
    app: FastAPI, tool: str, space: ApiSpace, token: str = AGENT, **args: Any
) -> tuple[bool, Any]:
    result = await call_tool(app, token, tool, {"space": space.space_id, **args})
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def _read(app: FastAPI, space: ApiSpace, doc_type: str, identity: dict[str, str]) -> Any:
    error, read = await _call(
        app, "read_document", space, document_type=doc_type, identity=identity, view="draft"
    )
    assert not error, read
    return read


async def _content(app: FastAPI, space: ApiSpace, version: str = "1.0") -> Any:
    read = await _read(app, space, "contrat_version", {"key": KEY, "version": version})
    return read["content"]


async def _write_spec(app: FastAPI, space: ApiSpace, **spec: Any) -> tuple[bool, Any]:
    return await _call(app, "write_files_contract", space, **_V1, **spec)


# --- Critère 1 : écrit par MCP, relu à l'identique -----------------------------------------


async def test_ecrire_une_specification_en_un_appel_puis_la_relire(
    app: FastAPI, space: ApiSpace
) -> None:
    error, body = await _write_spec(app, space, **SPEC)
    assert not error, body
    assert body["written"] == {
        "parties": ["partie-a", "partie-b"],
        "listes": ["type-ligne", "codes"],
        "fichiers": ["fichier-a", "fichier-b"],
    }
    assert body["problems"] == [] and body["changed_paths"]
    assert await _content(app, space) == SPEC

    error, body = await _call(
        app, "set_files_contract_version_note", space, **_V1, note="Première version."
    )
    assert not error, body
    manifest = (await _read(app, space, "contrat", {"key": KEY}))["content"]
    [version] = manifest["versions"]
    assert version["version"] == "1.0" and version["note"] == "Première version."
    assert version["mis_a_jour_le"]


async def test_un_fichier_ajoute_garde_les_autres(app: FastAPI, space: ApiSpace) -> None:
    """Ce qui n'est pas cité est gardé : rien n'est remplacé d'un bloc."""
    await _write_spec(app, space, **SPEC)
    changed = {**_FILE_A, "nom": "FICHIER_A2"}
    error, body = await _write_spec(app, space, fichiers=[changed])
    assert not error, body
    content = await _content(app, space)
    assert content["fichiers"] == [changed, _FILE_B]
    assert content["parties"] == _PARTIES and content["listes"] == _LISTS


async def test_un_fichier_sans_colonne_est_seulement_signale(app: FastAPI, space: ApiSpace) -> None:
    error, body = await _write_spec(app, space, fichiers=[{"cle": "vide", "nom": "VIDE"}])
    assert not error, body
    [problem] = body["problems"]
    assert problem["code"] == "contract_files_file_no_column" and problem["message"]
    # La forme par défaut est celle d'un fichier ajouté à l'écran.
    [written] = (await _content(app, space))["fichiers"]
    assert (written["forme"]["separateur"], written["forme"]["encodage"]) == (";", "utf-8")


# --- Critère 2 : rejouer ne change rien ----------------------------------------------------


async def test_rejouer_la_meme_ecriture_ne_change_rien(app: FastAPI, space: ApiSpace) -> None:
    await _write_spec(app, space, **SPEC)
    await _call(app, "set_files_contract_version_note", space, **_V1, note="Note.")
    before = await _draft(app, space, CONTENT_PATH)
    manifest = await _draft(app, space, "contrats/tests.ctr-test.contrat.yaml")
    assert before is not None and manifest is not None

    error, body = await _write_spec(app, space, **SPEC)
    assert not error and body["changed_paths"] == [], body
    error, body = await _call(app, "set_files_contract_version_note", space, **_V1, note="Note.")
    assert not error and body["changed_paths"] == [], body
    assert await _draft(app, space, CONTENT_PATH) == before
    assert await _draft(app, space, "contrats/tests.ctr-test.contrat.yaml") == manifest


# --- Critère 3 : refus de l'écran, rien n'est écrit -----------------------------------------


@pytest.mark.parametrize(
    ("change", "code", "detail"),
    [
        (
            {"regles": [{"valeur": "TYPE_01", "colonnes": [{"colonne": "Absente"}]}]},
            "contract_files_rule_column_unknown",
            "1.0 · fichier-b · TYPE_01 · Absente",
        ),
        (
            {
                "regles": [
                    {"valeur": "TYPE_01", "colonnes": [{"colonne": "Code", "valeurs": ["C9"]}]}
                ]
            },
            "contract_files_value_not_allowed",
            "1.0 · fichier-b · TYPE_01 · Code · C9",
        ),
        (
            {"regles": [{"valeur": "TYPE_99"}]},
            "contract_files_rule_value_unknown",
            "1.0 · fichier-b · TYPE_99",
        ),
        (
            {"commande": "Champ04"},
            "contract_files_control_column_no_list",
            "1.0 · fichier-b · Champ04",
        ),
    ],
)
async def test_une_erreur_de_format_est_refusee_avec_ce_qu_il_faut_corriger(
    app: FastAPI, space: ApiSpace, change: dict[str, Any], code: str, detail: str
) -> None:
    await _write_spec(app, space, **SPEC)
    before = await _draft(app, space, CONTENT_PATH)
    error, body = await _write_spec(app, space, fichiers=[{**_FILE_B, **change}])
    assert error and (body["error"], body["detail"]) == (code, detail), body
    assert body["message"] and body["aide"]
    assert await _draft(app, space, CONTENT_PATH) == before


async def test_une_meme_cle_deux_fois_dans_un_appel_est_refusee(
    app: FastAPI, space: ApiSpace
) -> None:
    error, body = await _write_spec(app, space, fichiers=[_FILE_A, _FILE_A])
    assert error and (body["error"], body["detail"]) == (
        "contract_files_duplicate",
        "fichiers · fichier-a",
    )


async def test_une_version_figee_n_est_pas_ecrite(app: FastAPI, space: ApiSpace) -> None:
    await _write_spec(app, space, **SPEC)
    error, body = await _call(
        app, "create_files_contract_version", space, contrat=KEY, version="1.1"
    )
    assert not error and body["versions"] == ["1.0", "1.1"], body
    # La nouvelle version part d'une copie complète de la précédente.
    assert await _content(app, space, "1.1") == SPEC
    before = await _draft(app, space, CONTENT_PATH)
    frozen: list[tuple[str, dict[str, Any]]] = [
        ("write_files_contract", {"parties": [{"cle": "partie-c", "nom": "Partie C"}]}),
        ("remove_files_contract_items", {"fichiers": ["fichier-a"]}),
        ("set_files_contract_version_note", {"note": "Trop tard."}),
    ]
    for tool, extra in frozen:
        error, body = await _call(app, tool, space, **_V1, **extra)
        assert error and (body["error"], body["detail"]) == ("contract_version_frozen", "1.0")
        assert body["message"]
    assert await _draft(app, space, CONTENT_PATH) == before


async def test_retirer_des_elements(app: FastAPI, space: ApiSpace) -> None:
    await _write_spec(app, space, **SPEC)
    # Une liste encore citée n'est pas retirée (la colonne citerait une liste inconnue).
    error, body = await _call(app, "remove_files_contract_items", space, **_V1, listes=["codes"])
    assert error and body["error"] == "contract_files_list_unknown", body
    # Le fichier qui la cite part dans le même appel : elle est libérée.
    error, body = await _call(
        app,
        "remove_files_contract_items",
        space,
        **_V1,
        fichiers=["fichier-b"],
        listes=["codes", "type-ligne"],
        parties=["partie-b"],
    )
    assert not error, body
    content = await _content(app, space)
    assert content == {"parties": [_PARTIES[0]], "listes": [], "fichiers": [_FILE_A]}


async def test_une_version_ne_se_depose_pas_dans_un_contrat_de_fichiers(
    app: FastAPI, space: ApiSpace
) -> None:
    doc = {
        "document_type": "contrat_version",
        "identity": {"key": KEY, "version": "2.0"},
        "content": "parties: []\n",
    }
    error, body = await _call(app, "write_documents", space, message="m", documents=[doc])
    assert error and body["errors"][0]["code"] == "contract_version_not_depositable", body


# --- Critère 4 : les droits de l'écran -----------------------------------------------------


async def test_sans_contrats_write_toute_ecriture_est_refusee(
    app: FastAPI, space: ApiSpace
) -> None:
    writes: list[tuple[str, dict[str, Any]]] = [
        ("create_files_contract_version", {"version": "2.0"}),
        ("write_files_contract", {"parties": _PARTIES}),
        ("remove_files_contract_items", {"parties": ["partie-a"]}),
        ("set_files_contract_version_note", {"version": "1.0", "note": "n"}),
    ]
    for tool, extra in writes:
        args = {"contrat": KEY, "version": "1.0", **extra}
        error, body = await _call(app, tool, space, token=READER, **args)
        assert error and (body["error"], body["primitive"]) == ("primitive_forbidden", tool)
    error, body = await _call(app, "list_documents", space, token=READER, document_type="contrat")
    assert not error, body


# --- Critère 5 : publié par défaut, brouillon sur demande ----------------------------------


async def test_la_lecture_respecte_la_vue(app: FastAPI, space: ApiSpace) -> None:
    await _write_spec(app, space, **SPEC)
    identity = {"key": KEY, "version": "1.0"}
    error, body = await _call(
        app, "read_document", space, document_type="contrat_version", identity=identity
    )
    assert error and body["error"] == "document_not_found", body
    assert (await _content(app, space)) == SPEC
