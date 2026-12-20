"""Primitive commune `read_schema` (ticket 06ef8679) : la nature se déduit du
chemin, le schéma effectif par défaut, la capacité du domaine vérifiée sur
l'espace, et les profils agents qui donnaient les anciennes lectures. Désignation
par genre et type, chemin facultatif (ticket 69be2ef9)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.catalog import BY_ID
from ossie_studio.mcp_surface.core import PrimitiveError
from ossie_studio.mcp_surface.schemas import _read_file, classify
from tests.conftest import key_issuer_id
from tests.linked_assets import LEAK_PATH, LINK_FORMS, PLAIN_PATH, has_plain, linked_assets
from tests.mcp_helpers import call_tool, tool_names
from tests.raw_helpers import forge_and_collect
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

KEY = "schema-key"
TYPE_PATH = "cartographie/types/processus-de-vente.schema.yaml"
TYPE_TEXT = (
    "title: Processus de vente\nx-archimate: BusinessProcess\ntype: object\n"
    "properties:\n"
    "  canal:\n    type: string\n    enum: [boutique, internet]\n"
    "  volume_jour:\n    type: integer\n    minimum: 0\n"
    "  frequence:\n    type: string\n"
)
# YAML valide, mais `x-relations` illisible : `parse_type` lève CartographieError.
BROKEN_TYPE_PATH = "cartographie/types/casse.schema.yaml"
MODEL_PATH = "referentiels/pays/modele.schema.yaml"
MODEL_TEXT = (
    "title: Pays\ntype: object\nx-key: [code]\nrequired: [code]\n"
    "properties:\n  code: {type: string}\n  nom: {type: string}\n"
)
RAW_PATH = "sources/ventes/raw/customer.schema.yaml"
ASSET_PATH = "sources/ventes/assets/customer.schema.yaml"
SCHEMA = {"title": "Customer", "type": "object", "properties": {"id": {"type": "integer"}}}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    # Raw en base, pour une source déclarée dans la vue (ticket 69c297b7).
    await forge_and_collect(
        app,
        api_space,
        {
            TYPE_PATH: TYPE_TEXT,
            "cartographie/types/acces.schema.yaml": (
                "title: Accès\nx-archimate: Access\ntype: object\n"
            ),
            BROKEN_TYPE_PATH: (
                "title: Cassé\nx-archimate: BusinessActor\ntype: object\nx-relations: [a]\n"
            ),
            "sources/ventes/manifest.yaml": "label: Ventes\ntype: postgresql\nparameters: {}\n",
            RAW_PATH: json.dumps(SCHEMA),
            ASSET_PATH: json.dumps(SCHEMA),
            MODEL_PATH: MODEL_TEXT,
            "referentiels/pays/valeurs.json": "[]",
        },
    )
    async with app.state.pool.acquire() as conn:
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
        admin_id = await key_issuer_id(conn)

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        if token != KEY:
            return None
        return McpCaller(kind="key", ref="k", agent_profile_id=lecture, issuer_id=admin_id)

    app.state.mcp_resolvers.append(resolver)
    return api_space


def _ids(space: ApiSpace, **extra: Any) -> dict[str, Any]:
    return {"space": space.space_id, **extra}


async def _ok(app: FastAPI, token: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, "read_schema", args)
    assert not result.is_error, result.content[0].text
    data: dict[str, Any] = result.structured_content
    return data


async def _refusal(app: FastAPI, token: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(app, token, "read_schema", args)
    assert result.is_error
    body: dict[str, Any] = json.loads(result.content[0].text)
    return body


async def test_type_de_cartographie_effectif_et_tel_qu_ecrit(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : base ArchiMate (cle, nom, documentation) plus les propriétés
    ajoutées ; resolved=false : seulement le fichier."""
    data = await _ok(app, KEY, _ids(space, path=TYPE_PATH))
    assert data["kind"] == "carto_type" and len(data["version"]) == 40
    schema = data["schema"]
    assert {"cle", "nom", "documentation", "proprietes"} <= set(schema["properties"])
    assert "source" not in schema["properties"]
    added = schema["properties"]["proprietes"]["properties"]
    assert {"canal", "volume_jour", "frequence"} <= set(added)
    assert added["canal"]["enum"] == ["boutique", "internet"]
    assert data["extras"] == {
        "slug": "processus-de-vente",
        "name": "Processus de vente",
        "archimate": "BusinessProcess",
        "layer": "business",
        "nature": "object",
    }
    raw = await _ok(app, KEY, _ids(space, path=TYPE_PATH, resolved=False))
    assert set(raw["schema"]["properties"]) == {"canal", "volume_jour", "frequence"}
    assert raw["extras"] == {} and raw["version"] == data["version"]
    # Une relation : source et cible font partie du document.
    relation = await _ok(app, KEY, _ids(space, path="cartographie/types/acces.schema.yaml"))
    assert {"source", "cible"} <= set(relation["schema"]["required"])
    assert relation["extras"]["nature"] == "relation"


async def test_chemins_inconnus_ou_absents(app: FastAPI, space: ApiSpace) -> None:
    unknown = await _refusal(app, KEY, _ids(space, path="cartographie/objets/a/b.yaml"))
    assert unknown == {
        "error": "schema_path_unknown",
        "path": "cartographie/objets/a/b.yaml",
        "aide": {"primitive": "list_document_types"},
    }
    missing = await _refusal(app, KEY, _ids(space, path="cartographie/types/absent.schema.yaml"))
    assert missing["error"] == "schema_not_found"


async def test_type_de_cartographie_illisible_refus_nomme(app: FastAPI, space: ApiSpace) -> None:
    """Ticket e55b1c64, constat 2 : un type que `parse_type` ne sait pas lire rend un refus
    nommé à l'agent, pas une erreur brute ; tel qu'écrit, il reste lisible. Décision de Gael
    (ticket 29c0e047, constat 4) : le code précis `carto_type_unreadable`, avec le motif."""
    refused = await _refusal(app, KEY, _ids(space, path=BROKEN_TYPE_PATH))
    assert refused["error"] == "carto_type_unreadable" and refused["path"] == BROKEN_TYPE_PATH
    assert refused["detail"]
    by_kind = await _refusal(app, KEY, _ids(space, document_type="carto_objet", type="casse"))
    assert by_kind["error"] == "carto_type_unreadable" and by_kind["path"] == BROKEN_TYPE_PATH
    raw = await _ok(app, KEY, _ids(space, path=BROKEN_TYPE_PATH, resolved=False))
    assert raw["schema"]["x-relations"] == ["a"]


async def test_par_genre_le_meme_schema_que_par_chemin(app: FastAPI, space: ApiSpace) -> None:
    """Ticket 69be2ef9, critère 1 : genre + type rend exactement ce que rend le chemin,
    pour chaque genre dont le contenu dépend d'un type."""
    for designation, path in (
        ({"document_type": "carto_objet", "type": "processus-de-vente"}, TYPE_PATH),
        ({"document_type": "referentiel_valeur", "referentiel": "pays"}, MODEL_PATH),
    ):
        for resolved in (True, False):
            by_kind = await _ok(app, KEY, _ids(space, **designation, resolved=resolved))
            by_path = await _ok(app, KEY, _ids(space, path=path, resolved=resolved))
            assert by_kind == by_path and by_kind["path"] == path


async def test_par_genre_les_refus(app: FastAPI, space: ApiSpace) -> None:
    """Un genre sans type renvoie à son standard ; ce qui le type manque, est en trop
    ou est mal formé ; un chemin avec un genre suit la règle du genre (interdit)."""
    untyped = await _refusal(app, KEY, _ids(space, document_type="processus"))
    assert untyped["error"] == "schema_document_type_untyped"
    assert untyped["aide"] == {"primitive": "describe_standard", "standard": "bpmn"}
    cases = [
        ({"document_type": "carto_objet"}, "$.type"),
        ({"document_type": "carto_objet", "type": "role", "referentiel": "pays"}, "$.referentiel"),
        ({"document_type": "carto_objet", "type": "Pas Un Slug"}, "$.type"),
        ({"type": "role"}, "$.type"),
        ({}, "$.document_type"),
    ]
    for designation, where in cases:
        refused = await _refusal(app, KEY, _ids(space, **designation))
        assert (refused["error"], refused["path"]) == ("schema_designation_invalid", where)
        assert refused["aide"] == {"primitive": "list_document_types"}
    with_path = await _refusal(
        app,
        KEY,
        _ids(space, document_type="carto_objet", type="processus-de-vente", path=TYPE_PATH),
    )
    assert with_path["error"] == "write_path_forbidden" and with_path["expected"] == TYPE_PATH
    unknown = await _refusal(app, KEY, _ids(space, document_type="inconnu"))
    assert unknown["error"] == "document_type_unknown"
    absent = await _refusal(app, KEY, _ids(space, document_type="carto_objet", type="absent"))
    assert absent["error"] == "schema_not_found"


EVOL_MODEL_TEXT = (
    MODEL_TEXT.replace("required: [code]", "required: [code, continent]")
    + "  continent: {type: string}\n"
)


async def _child_branch(space: ApiSpace, ref: str, edits: dict[str, str | None]) -> None:
    """Une branche fille tirée de la base, avancée sur la forge (autre contributeur)."""
    created = await space.client.post(
        f"/api/spaces/{space.space_id}/branches/child", json={"new_ref": ref}
    )
    assert created.status_code == 201, created.text
    forge_edit(space, edits, ref=ref)


async def test_referentiel_lu_sur_la_branche_donnee(app: FastAPI, space: ApiSpace) -> None:
    """Décision de Gael, ticket 09be0c67 : le modèle d'un référentiel se lit sur la branche
    donnée, comme `read_document` et l'écran — plus sur la branche de base. Même schéma et
    même version que `read_document` sur cette branche, par type comme par chemin ; un
    référentiel absent de la branche donnée est introuvable, même s'il est sur la base."""
    await _child_branch(space, "work/evol", {MODEL_PATH: EVOL_MODEL_TEXT})
    await _child_branch(
        space, "work/sans-pays", {MODEL_PATH: None, "referentiels/pays/valeurs.json": None}
    )
    on_evol = await _ok(app, KEY, _ids(space, branch="work/evol", path=MODEL_PATH))
    assert "continent" in on_evol["schema"]["properties"]
    assert "continent" in on_evol["schema"]["required"]
    by_kind = await _ok(
        app,
        KEY,
        _ids(space, branch="work/evol", document_type="referentiel_valeur", referentiel="pays"),
    )
    assert by_kind == on_evol
    document = await call_tool(
        app,
        KEY,
        "read_document",
        _ids(
            space,
            branch="work/evol",
            document_type="referentiel_modele",
            identity={"referentiel": "pays"},
        ),
    )
    assert not document.is_error, document.content[0].text
    assert document.structured_content["version"] == on_evol["version"]
    # Sans branche : la base, inchangée (critère 2).
    on_base = await _ok(app, KEY, _ids(space, path=MODEL_PATH))
    assert "continent" not in on_base["schema"]["properties"]
    assert on_base["version"] != on_evol["version"]
    # Absent de la branche donnée, présent sur la base : introuvable (critère 5).
    absent = await _refusal(app, KEY, _ids(space, branch="work/sans-pays", path=MODEL_PATH))
    assert absent["error"] == "schema_not_found"
    # Le brouillon exige une personne, sur une autre branche aussi (critère 3).
    draft = await _refusal(app, KEY, _ids(space, branch="work/evol", path=MODEL_PATH, view="draft"))
    assert draft["error"] == "draft_requires_person"


async def test_capacite_du_domaine_verifiee_sur_l_espace(app: FastAPI, space: ApiSpace) -> None:
    """Critère 5 : un agent pour une personne sans `curation:read` ne lit pas un
    asset ; il lit un schéma brut grâce à `sources:read`."""
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ('lea@example.org', 'user') RETURNING id"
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
            uuid.UUID(space.space_id),
            team,
            reader,
        )
        lecture = await conn.fetchval("SELECT id FROM agent_profiles WHERE slug = 'lecture'")
    lea = McpCaller(kind="oauth", ref="l", agent_profile_id=lecture, user_id=user_id, client_id="c")

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return lea if token == "lea" else None

    app.state.mcp_resolvers.append(resolver)
    raw = await _ok(app, "lea", _ids(space, path=RAW_PATH))
    assert raw["schema"] == SCHEMA and raw["extras"] == {
        "source": "ventes",
        "name": "customer.schema.yaml",
    }
    refused = await _refusal(app, "lea", _ids(space, path=ASSET_PATH))
    assert refused["error"] == "primitive_forbidden"
    assert refused["capability"] == "curation:read"
    # La clé d'API (profil Lecture) lit l'asset.
    assert (await _ok(app, KEY, _ids(space, path=ASSET_PATH)))["kind"] == "asset"


async def test_anciennes_primitives_retirees(app: FastAPI, space: ApiSpace) -> None:
    """Critère 6 : elles n'existent plus ; un profil qui les avait a read_schema."""
    for old in ("read_raw_schema", "read_asset", "read_referentiel_model"):
        assert old not in BY_ID
    assert "read_schema" in await tool_names(app, KEY)
    migration = (
        Path(__file__).parents[1] / "src/ossie_studio/db/migrations/0041_read_schema.sql"
    ).read_text(encoding="utf-8")
    async with app.state.pool.acquire() as conn:
        old = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives) "
            "VALUES ('ancien', '{list_spaces,read_asset,read_raw_schema}') RETURNING id"
        )
        other = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives) VALUES ('autre', '{list_spaces}') "
            "RETURNING id"
        )
        await conn.execute(migration)
        assert await conn.fetchval("SELECT primitives FROM agent_profiles WHERE id = $1", old) == [
            "list_spaces",
            "read_schema",
        ]
        assert await conn.fetchval(
            "SELECT primitives FROM agent_profiles WHERE id = $1", other
        ) == ["list_spaces"]


@pytest.mark.parametrize("resolved", [True, False])
@pytest.mark.parametrize("form", LINK_FORMS)
def test_asset_en_lien_symbolique_introuvable(tmp_path: Path, form: str, resolved: bool) -> None:
    # Ticket e0083d39 : `read_schema` lisait l'asset à travers le lien du dépôt.
    tree = linked_assets(tmp_path, form)
    with pytest.raises(PrimitiveError) as refused:
        _read_file(classify(LEAK_PATH), resolved)(tree.root)
    assert refused.value.code == "schema_not_found"
    if has_plain(form):
        plain = _read_file(classify(PLAIN_PATH), resolved)(tree.root)
        assert plain.schema["title"] == "Commande"
    assert tree.intact()
