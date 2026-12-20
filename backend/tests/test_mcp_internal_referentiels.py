"""Ticket a1a25b99 : la surface MCP applique la garde des référentiels à usage interne
(`x-interne: true`). Un agent ne voit pas un référentiel interne (absent des listes,
introuvable en lecture) et ne peut ni l'écrire ni en rendre un interne ; les référentiels
ordinaires sont inchangés."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

KEY = "internal-refs-key"
AGENT = "internal-refs-agent"


def _model(title: str, internal: bool = False) -> dict[str, Any]:
    model: dict[str, Any] = {
        "title": title,
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {"code": {"type": "string"}, "nom": {"type": "string"}},
    }
    if internal:
        model["x-interne"] = True
    return model


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            "referentiels/pays/modele.schema.yaml": yaml.safe_dump(_model("Pays")),
            "referentiels/pays/valeurs.json": json.dumps([{"code": "FR", "nom": "France"}]),
            "referentiels/icones/modele.schema.yaml": yaml.safe_dump(_model("Icônes", True)),
            "referentiels/icones/valeurs.json": json.dumps([{"code": "star", "nom": "Étoile"}]),
        },
    )
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('ir', $1, true) "
            "RETURNING id",
            ["list_documents", "read_document", "read_schema", "write_documents", "patch_document"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    callers = {
        KEY: McpCaller(kind="key", ref="k", agent_profile_id=profile, issuer_id=admin_id),
        AGENT: McpCaller(
            kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
        ),
    }

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return callers.get(token)

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _call(
    app: FastAPI, tool: str, space: ApiSpace, token: str = AGENT, **args: Any
) -> tuple[bool, dict[str, Any]]:
    ids = {"space": space.space_id}
    result = await call_tool(app, token, tool, {**ids, **args})
    body = result.structured_content if not result.is_error else json.loads(result.content[0].text)
    return result.is_error, body


@pytest.mark.parametrize("token", [KEY, AGENT])
async def test_absent_des_listes(app: FastAPI, space: ApiSpace, token: str) -> None:
    error, models = await _call(
        app, "list_documents", space, token, document_type="referentiel_modele"
    )
    assert not error, models
    assert [d["identity"]["referentiel"] for d in models["documents"]] == ["pays"]
    error, values = await _call(
        app, "list_documents", space, token, document_type="referentiel_valeur"
    )
    assert not error, values
    assert {d["identity"]["referentiel"] for d in values["documents"]} == {"pays"}


async def test_introuvable_en_lecture(app: FastAPI, space: ApiSpace) -> None:
    for kind, identity in (
        ("referentiel_modele", {"referentiel": "icones"}),
        ("referentiel_valeur", {"referentiel": "icones", "key": "star"}),
    ):
        error, body = await _call(
            app, "read_document", space, document_type=kind, identity=identity
        )
        assert error and "document_not_found" in json.dumps(body), body
    error, pays = await _call(
        app,
        "read_document",
        space,
        document_type="referentiel_modele",
        identity={"referentiel": "pays"},
    )
    assert not error and pays["content"]["title"] == "Pays"


async def test_schema_introuvable(app: FastAPI, space: ApiSpace) -> None:
    error, body = await _call(
        app, "read_schema", space, document_type="referentiel_valeur", referentiel="icones"
    )
    assert error and "schema_not_found" in json.dumps(body), body
    error, pays = await _call(
        app, "read_schema", space, document_type="referentiel_valeur", referentiel="pays"
    )
    assert not error, pays


async def test_ecritures_refusees(app: FastAPI, space: ApiSpace) -> None:
    # Ajouter une valeur à un référentiel interne.
    error, body = await _call(
        app,
        "write_documents",
        space,
        message="ajoute une icône",
        documents=[
            {
                "document_type": "referentiel_valeur",
                "identity": {"referentiel": "icones", "key": "moon"},
                "content": {"code": "moon", "nom": "Lune"},
            }
        ],
    )
    assert error and "referentiel_internal_forbidden" in json.dumps(body), body
    # Rendre interne un référentiel ordinaire, par un patch du modèle.
    error, pays = await _call(
        app,
        "read_document",
        space,
        document_type="referentiel_modele",
        identity={"referentiel": "pays"},
    )
    assert not error
    error, body = await _call(
        app,
        "patch_document",
        space,
        document_type="referentiel_modele",
        identity={"referentiel": "pays"},
        version=pays["version"],
        operations=[{"op": "add", "path": "$.x-interne", "value": True}],
    )
    assert error and "referentiel_internal_forbidden" in json.dumps(body), body
    # Créer un référentiel déjà marqué interne.
    error, body = await _call(
        app,
        "write_documents",
        space,
        message="nouveau référentiel interne",
        documents=[
            {
                "document_type": "referentiel_modele",
                "identity": {"referentiel": "secret"},
                "content": _model("Secret", True),
            }
        ],
    )
    assert error and "referentiel_internal_forbidden" in json.dumps(body), body


async def test_referentiel_ordinaire_inchange(app: FastAPI, space: ApiSpace) -> None:
    error, body = await _call(
        app,
        "write_documents",
        space,
        message="ajoute un pays",
        documents=[
            {
                "document_type": "referentiel_valeur",
                "identity": {"referentiel": "pays", "key": "BE"},
                "content": {"code": "BE", "nom": "Belgique"},
            }
        ],
    )
    assert not error, body


def _code(error: bool, body: dict[str, Any]) -> str:
    assert error, body
    code: str = body["errors"][0]["code"] if "errors" in body else body["error"]
    return code


async def test_identite_non_textuelle_refusee_sans_contourner_la_garde(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket 5dd1972e : la garde ne regardait que les noms textuels et le localisateur
    convertissait tout par `str()` : le nombre 2026 lisait le modèle du référentiel
    interne « 2026 ». Une identité non textuelle est refusée, en lecture comme en
    écriture, jamais une erreur interne ; « 2025 » (ordinaire, en texte) reste lisible."""
    forge_edit(
        space,
        {
            "referentiels/2026/modele.schema.yaml": yaml.safe_dump(_model("Millésime", True)),
            "referentiels/2026/valeurs.json": json.dumps([{"code": "A", "nom": "secret"}]),
            "referentiels/2025/modele.schema.yaml": yaml.safe_dump(_model("Année")),
            "referentiels/2025/valeurs.json": json.dumps([{"code": "A", "nom": "Année"}]),
        },
    )
    error, body = await _call(
        app,
        "read_document",
        space,
        document_type="referentiel_modele",
        identity={"referentiel": 2026},
    )
    assert _code(error, body) == "write_identity_invalid"
    assert "Millésime" not in json.dumps(body, ensure_ascii=False)
    for bad in (2026, True, ["pays"], {"a": 1}):
        model, value = {"referentiel": bad}, {"referentiel": bad, "key": "A"}
        reads = [("referentiel_modele", model), ("referentiel_valeur", value)]
        for kind, identity in reads:
            error, body = await _call(
                app, "read_document", space, document_type=kind, identity=identity
            )
            assert _code(error, body) == "write_identity_invalid", (kind, bad, body)
            error, body = await _call(
                app,
                "patch_document",
                space,
                document_type=kind,
                identity=identity,
                version="x",
                operations=[{"op": "add", "path": "$.nom", "value": "x"}],
            )
            assert _code(error, body) == "write_identity_invalid", (kind, bad, body)
        error, body = await _call(
            app,
            "write_documents",
            space,
            message="x",
            documents=[
                {"document_type": "referentiel_modele", "identity": model, "content": _model("X")},
                {
                    "document_type": "referentiel_valeur",
                    "identity": value,
                    "content": {"code": "A", "nom": "x"},
                },
            ],
        )
        assert error and {e["code"] for e in body["errors"]} == {"write_identity_invalid"}, body
    error, body = await _call(
        app,
        "read_document",
        space,
        document_type="referentiel_modele",
        identity={"referentiel": "2025"},
    )
    assert not error and body["content"]["title"] == "Année"
