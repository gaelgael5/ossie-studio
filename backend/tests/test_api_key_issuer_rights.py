"""Ticket M1 (recherche de failles du 17/12/2026) : une clé d'API ne lit jamais plus que la
personne qui l'a émise à l'écran.

Décisions de Gael (20/12/2026) : la clé est bornée par les droits **actuels** de la personne
qui l'a émise, relus à chaque appel ; elle est révoquée quand ce compte est supprimé ; elle
ne marche plus quand ce compte est désactivé (et ne revient pas à sa réactivation).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.api_keys.service import db_create_api_key
from tests.conftest import ADMIN_EMAIL, create_plain_user, db_fetchval
from tests.mcp_helpers import call_tool, raw_mcp_status
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

EMAIL = "ines@example.org"
PAYS = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "required": ["code", "nom"],
    "properties": {"code": {"type": "string"}, "nom": {"type": "string"}},
}
OBJET = {"type": "application", "key": "APP-CAISSE"}


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            "cartographie/objets/application/app-caisse.yaml": (
                "cle: APP-CAISSE\ntype: application\nnom: Caisse\n"
            ),
            "referentiels/pays/modele.schema.yaml": yaml.safe_dump(PAYS),
            "referentiels/pays/valeurs.json": json.dumps([{"code": "FR", "nom": "France"}]),
            "governance/tags/pii/email.yaml": "id: pii/email\ninfo: {owner: dpo}\n",
        },
    )
    return api_space


async def _ines_key(app: FastAPI, capabilities: list[str]) -> tuple[uuid.UUID, str]:
    """Inès, avec ces capacités globales, émet une clé dont le profil agent lit tout. Sans
    `governance:read` ni `referentiels:read`, elle ne lit ni la gouvernance ni les
    référentiels à l'écran."""
    await create_plain_user(app, EMAIL, "motdepasse-solide")
    async with app.state.pool.acquire() as conn:
        profile_id = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('ines', $1) RETURNING id",
            capabilities,
        )
        ines = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", EMAIL, profile_id
        )
        agent = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives) VALUES ('lire', $1) RETURNING id",
            ["list_spaces", "read_document", "list_documents"],
        )
        _key, secret = await db_create_api_key(conn, "Inès", agent, ines)
    return ines, secret


async def _read(app: FastAPI, secret: str, space: ApiSpace, kind: str, identity: Any) -> Any:
    result = await call_tool(
        app,
        secret,
        "read_document",
        {"space": space.space_id, "document_type": kind, "identity": identity},
    )
    if result.is_error:
        return json.loads(result.content[0].text)
    return result.structured_content


async def test_cle_ne_lit_pas_ce_que_son_emetteur_ne_lit_pas(app: FastAPI, space: ApiSpace) -> None:
    """Le scénario du ticket : gouvernance et référentiel refusés, en nommant la capacité ;
    ce qu'Inès lit à l'écran, la clé le lit."""
    _ines, secret = await _ines_key(app, ["spaces:read", "cartographie:read"])

    tag = await _read(app, secret, space, "tag", {"id": "pii/email"})
    assert tag["error"] == "primitive_forbidden" and tag["capability"] == "governance:read"
    value = await _read(
        app, secret, space, "referentiel_valeur", {"referentiel": "pays", "key": "FR"}
    )
    assert value["error"] == "primitive_forbidden"
    assert value["capability"] == "referentiels:read"

    objet = await _read(app, secret, space, "carto_objet", OBJET)
    assert objet["content"]["nom"] == "Caisse"


async def test_droit_perdu_apres_l_emission_perdu_par_la_cle(app: FastAPI, space: ApiSpace) -> None:
    ines, secret = await _ines_key(app, ["spaces:read", "cartographie:read", "governance:read"])
    assert (await _read(app, secret, space, "tag", {"id": "pii/email"}))["content"]

    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = '{spaces:read}' "
            "WHERE id = (SELECT profile_id FROM users WHERE id = $1)",
            ines,
        )

    tag = await _read(app, secret, space, "tag", {"id": "pii/email"})
    assert tag["error"] == "primitive_forbidden"
    objet = await _read(app, secret, space, "carto_objet", OBJET)
    assert objet["error"] == "primitive_forbidden"


async def test_espace_que_l_emetteur_ne_voit_pas_introuvable(app: FastAPI, space: ApiSpace) -> None:
    """Sans `spaces:read` : la clé ne voit aucun espace (elle les voyait tous)."""
    _ines, secret = await _ines_key(app, [])
    listing = await call_tool(app, secret, "list_spaces")
    assert listing.is_error or listing.structured_content.get("spaces") == []


async def test_api_des_referentiels_bornee_par_l_emetteur(app: FastAPI, space: ApiSpace) -> None:
    """La même clé sur l'API REST de lecture des référentiels publiés."""
    _ines, secret = await _ines_key(app, ["spaces:read", "cartographie:read"])
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get(
            f"/api/spaces/{space.space_id}/referentiels",
            headers={"Authorization": f"Bearer {secret}"},
        )
    assert response.status_code == 403


async def test_cle_revoquee_avec_le_compte_de_son_emetteur(
    app: FastAPI, client: AsyncClient, space: ApiSpace
) -> None:
    ines, secret = await _ines_key(app, ["spaces:read", "cartographie:read"])
    assert await raw_mcp_status(app, secret) == 200

    deleted = await client.post(f"/api/users/{ines}/deletion", json={})

    assert deleted.status_code == 200, deleted.text
    assert await raw_mcp_status(app, secret) == 401
    [key] = (await client.get("/api/api-keys")).json()["keys"]
    assert key["state"] == "revoked" and key["revoked_by"] == ADMIN_EMAIL


async def test_cle_d_un_compte_desactive_ne_marche_plus(
    app: FastAPI, client: AsyncClient, space: ApiSpace
) -> None:
    """Décision de Gael : ni maintien ni retour à la réactivation."""
    ines, secret = await _ines_key(app, ["spaces:read", "cartographie:read"])
    assert await raw_mcp_status(app, secret) == 200

    disabled = await client.put(f"/api/users/{ines}/disabled", json={"disabled": True})
    assert disabled.status_code == 200, disabled.text
    assert await raw_mcp_status(app, secret) == 401
    assert await db_fetchval(app, "SELECT count(*) FROM api_keys WHERE revoked_at IS NULL") == 0

    enabled = await client.put(f"/api/users/{ines}/disabled", json={"disabled": False})
    assert enabled.status_code == 200, enabled.text
    assert await raw_mcp_status(app, secret) == 401


async def test_cle_refusee_si_l_emetteur_est_desactive_sans_revocation(
    app: FastAPI, space: ApiSpace
) -> None:
    """Seconde barrière : la reconnaissance de la clé relit l'état du compte."""
    ines, secret = await _ines_key(app, ["spaces:read", "cartographie:read"])
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE users SET disabled_at = now() WHERE id = $1", ines)
    assert await raw_mcp_status(app, secret) == 401
