"""Identifiants générés (epic d7de066e, ticket bf0709ed, critère 10) : un agent MCP qui crée
un objet d'un type à règle active sans clé obtient la clé calculée, par le même chemin
d'écriture que l'écran."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI

from ossie_studio.cartographie.key_counters import db_counter_values
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_mcp_document_writes import (  # noqa: F401 — même espace que les écritures
    _draft,
    _write,
    space,
)

ROLE_SCHEMA = "cartographie/types/role.schema.yaml"
ROLE_EXTEND = "cartographie/types/role.extend.yaml"
ROLE_RULE = (
    'upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("rol"), 5, "0")])))'
)


def _activate(space: ApiSpace, formula: str = ROLE_RULE) -> None:  # noqa: F811
    forge_edit(
        space,
        {
            ROLE_SCHEMA: "title: Rôle\nx-archimate: BusinessRole\nx-trigram: ROL\ntype: object\n",
            ROLE_EXTEND: f"identifiant:\n  actif: true\n  formule: '{formula}'\n",
        },
    )


def _new(type_slug: str, name: str, **identity: Any) -> dict[str, Any]:
    return {
        "document_type": "carto_objet",
        "identity": {"type": type_slug, **identity},
        "content": {"type": type_slug, "nom": name},
    }


async def _counters(app: FastAPI, space: ApiSpace) -> dict[str, int]:  # noqa: F811
    async with app.state.pool.acquire() as conn:
        return await db_counter_values(conn, uuid.UUID(space.space_id))


async def test_un_agent_cree_des_objets_sans_cle(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    """Critère 10 : sans clé dans l'identité, la clé est calculée par la règle du type ; la
    réponse rend l'identité complète, le fichier et sa version. Deux créations sans clé dans
    le même lot ne sont pas en double : deux clés."""
    _activate(space)
    error, body = await _write(
        app, space, [_new("role", "Préparatrice"), _new("role", "Conseiller")]
    )
    assert not error, body
    first, second = body["documents"]
    assert first["identity"] == {"type": "role", "key": "ROL-00001"}
    assert first["path"] == "cartographie/objets/role/rol-00001.yaml"
    assert (first["action"], bool(first["version"])) == ("created", True)
    assert second["identity"] == {"type": "role", "key": "ROL-00002"}
    written = await _draft(app, space, first["path"])
    assert written is not None and b"cle: ROL-00001" in written and b"Pr" in written
    assert await _counters(app, space) == {"rol": 2}


async def test_les_refus_d_une_creation_sans_cle(app: FastAPI, space: ApiSpace) -> None:  # noqa: F811
    """Sans clé : seulement pour créer, seulement pour un type à règle active, sans `cle` dans
    le contenu ; une formule qui ne s'évalue pas est refusée à `content.cle` avec la raison
    du ticket 1. Rien n'est écrit."""
    _activate(space)
    no_rule = _new("document-metier", "Sans règle")
    with_cle = _new("role", "Clé dans le contenu")
    with_cle["content"]["cle"] = "ROL-X"
    deleting = {"document_type": "carto_objet", "identity": {"type": "role"}, "delete": True}
    for entry, code, path in (
        (no_rule, "write_identity_invalid", "$.documents[0].identity.key"),
        (with_cle, "write_identity_mismatch", "$.documents[0].content.cle"),
        (deleting, "write_identity_invalid", "$.documents[0].identity"),
    ):
        error, body = await _write(app, space, [entry])
        assert error, body
        [refusal] = body["errors"]
        assert (refusal["code"], refusal["path"]) == (code, path), refusal
    _activate(space, 'upper(concat([get(type(), "absente"), "-", sequence("rol")]))')
    error, body = await _write(app, space, [_new("role", "Préparatrice")])
    assert error, body
    [refusal] = body["errors"]
    assert (refusal["code"], refusal["path"]) == (
        "carto_key_rule_failed",
        "$.documents[0].content.cle",
    )
    assert refusal["problem"] == "key_rule_property_missing"
    assert "propriété absente ou vide : absente" in refusal["message"]
    assert await _draft(app, space, "cartographie/objets/role/rol-00001.yaml") is None
    assert await _counters(app, space) == {}
