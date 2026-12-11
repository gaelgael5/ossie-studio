"""Identifiants générés (epic d7de066e, ticket 7734ac1c, critère 8) : les primitives MCP qui
lisent et écrivent un type rendent et acceptent la règle (`x-identifiant`), rangée dans le
fichier d'extension du type."""

from __future__ import annotations

from typing import Any

import yaml
from fastapi import FastAPI

from tests.space_fixture import ApiSpace
from tests.test_cartographie_key_rules import SOURCE_RULE, TYPE_RULE
from tests.test_mcp_document_writes import (  # noqa: F401 — même espace que les écritures
    _call,
    _draft,
    _write,
    space,
)

EXTEND = "cartographie/types/application.extend.yaml"
IDENTITY = {"slug": "application"}
SCHEMA = {
    "title": "Application",
    "x-archimate": "ApplicationComponent",
    "x-trigram": "APP",
    "type": "object",
}


def _entry(content: dict[str, Any], version: str | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "document_type": "carto_type",
        "identity": IDENTITY,
        "content": content,
    }
    if version is not None:
        entry["version"] = version
    return entry


async def _read(app: FastAPI, space: ApiSpace) -> dict[str, Any]:  # noqa: F811
    error, doc = await _call(
        app, "read_document", space, document_type="carto_type", identity=IDENTITY, view="draft"
    )
    assert not error, doc
    return doc


async def _rule(app: FastAPI, space: ApiSpace) -> Any:  # noqa: F811
    text = await _draft(app, space, EXTEND)
    return (yaml.safe_load(text) or {}).get("identifiant") if text else None


async def test_agent_lit_et_ecrit_la_regle(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    rule = {"actif": True, "formule": TYPE_RULE}
    error, body = await _write(app, space, [_entry({**SCHEMA, "x-identifiant": rule})])
    assert not error, body
    assert await _rule(app, space) == rule
    doc = await _read(app, space)
    assert doc["content"]["x-identifiant"] == rule
    # Réécrire le type sans la clé garde la règle.
    without = {k: v for k, v in doc["content"].items() if k != "x-identifiant"}
    error, body = await _write(app, space, [_entry({**without, "title": "Applis"}, doc["version"])])
    assert not error, body
    assert await _rule(app, space) == rule
    # Ne changer que la règle change la version lue : l'ancienne est périmée.
    doc = await _read(app, space)
    assert doc["content"]["title"] == "Applis"
    disabled = {"actif": False, "formule": SOURCE_RULE}
    changed = {**doc["content"], "x-identifiant": disabled}
    error, body = await _write(app, space, [_entry(changed, doc["version"])])
    assert not error, body
    assert await _rule(app, space) == disabled
    after = await _read(app, space)
    assert after["version"] != doc["version"]
    assert after["content"]["x-identifiant"] == disabled
    stale = {**doc["content"], "x-identifiant": rule}
    error, refused = await _write(app, space, [_entry(stale, doc["version"])])
    assert error
    assert refused["errors"][0]["code"] == "write_version_stale"


async def test_formule_ou_forme_refusee_sur_la_cle(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    bad = {**SCHEMA, "x-identifiant": {"actif": True, "formule": "concat(["}}
    error, refused = await _write(app, space, [_entry(bad)])
    assert error
    [problem] = refused["errors"]
    assert (problem["path"], problem["code"]) == (
        "$.documents[0].content.x-identifiant.formule",
        "carto_type_invalid",
    )
    assert "ne s'analyse pas" in problem["message"]
    assert problem["received"] == "concat(["
    shape = {**SCHEMA, "x-identifiant": {"actif": "oui"}}
    error, refused = await _write(app, space, [_entry(shape)])
    assert error
    [problem] = refused["errors"]
    assert (problem["path"], problem["code"]) == (
        "$.documents[0].content.x-identifiant",
        "write_content_invalid",
    )
    assert await _draft(app, space, EXTEND) is None
