"""Droits par type de la cartographie (ticket e33f145d) : chaque écriture d'objet est
contrôlée contre l'action sur son type, chaque écriture de relation contre l'action sur
son type de relation ; l'API comme le MCP. Les critères d'acceptation sont cités."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

# Le jeu d'essai du MCP (personne « lea », profil cartographie seule) : importé, pas recopié.
from tests.test_mcp_document_writes import LIMITED, OBJ, PRC_ID, REL, REL_ID, _read, _write
from tests.test_mcp_document_writes import space as mcp_space  # noqa: F401

PASSWORD = "motdepasse-solide"
APP = "cartographie-objet:application"
SRV = "cartographie-objet:serveur"
FLUX = "cartographie-relation:flux"
COMPO = "cartographie-relation:composition"
WRITE = ["spaces:read", "cartographie:read", "cartographie:write"]
READ = ["spaces:read", "cartographie:read"]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    types = {
        "application": ("Application", "ApplicationComponent"),
        "serveur": ("Serveur", "Node"),
        "flux": ("Flux", "Flow"),
        "composition": ("Composition", "Composition"),
    }
    files = {
        f"cartographie/types/{slug}.schema.yaml": (
            f"title: {title}\nx-archimate: {arch}\ntype: object\n"
        )
        for slug, (title, arch) in types.items()
    }
    for key in ("APP-A", "APP-B"):
        files[f"cartographie/objets/application/{key.lower()}.yaml"] = (
            f"cle: {key}\ntype: application\nnom: {key}\n"
        )
    files["cartographie/objets/serveur/srv-1.yaml"] = "cle: SRV-1\ntype: serveur\nnom: S1\n"
    forge_edit(space, files)
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/objets{rest}"


async def _profile(app: FastAPI, caps: list[str], kinds: dict[str, list[str]]) -> uuid.UUID:
    async with app.state.pool.acquire() as conn:
        value = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities, kind_rights) "
            "VALUES ($1, $2, $3::jsonb) RETURNING id",
            f"p-{uuid.uuid4().hex[:8]}",
            caps,
            json.dumps(kinds),
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _team_member(app: FastAPI, email: str, *profiles: uuid.UUID) -> None:
    """Une personne sans profil personnel, membre d'une équipe par profil donné."""
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = NULL WHERE email = $1 RETURNING id", email
        )
        for profile in profiles:
            team = await conn.fetchval(
                "INSERT INTO teams (name, slug, origin, profile_id) "
                "VALUES ($1, $1, 'manual', $2) RETURNING id",
                f"t-{uuid.uuid4().hex[:8]}",
                profile,
            )
            await conn.execute(
                "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
                user_id,
                team,
            )


@asynccontextmanager
async def _as(app: FastAPI, email: str) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client, email, PASSWORD)
        yield client


def _relation(type_slug: str, key: str) -> dict[str, Any]:
    return {
        "key": key,
        "type": type_slug,
        "name": key,
        "source": "application/APP-A",
        "target": "application/APP-B",
    }


async def test_critere_2_voir_et_modifier_application(app: FastAPI, space: ApiSpace) -> None:
    """Équipe « voir + modifier » sur Application et rien d'autre (profil lecteur) : la
    personne modifie une Application, ne peut ni en créer ni en supprimer."""
    await _team_member(app, "ana@example.org", await _profile(app, READ, {APP: ["view", "update"]}))
    async with _as(app, "ana@example.org") as ana:
        changed = await ana.put(_url(space, "/application/APP-A"), json={"name": "Renommée"})
        assert changed.status_code == 200, changed.text
        created = await ana.post(
            _url(space), json={"key": "APP-C", "type": "application", "name": "C"}
        )
        assert created.status_code == 403
        assert created.json()["error"] == "kind_forbidden"
        assert created.json()["error_args"] == {"kind": APP, "action": "create"}
        deleted = await ana.delete(_url(space, "/application/APP-B"))
        assert (deleted.status_code, deleted.json()["error"]) == (403, "kind_forbidden")
        # Un type que le profil ne nomme pas suit ses capacités : pas d'écriture.
        other = await ana.put(_url(space, "/serveur/SRV-1"), json={"name": "X"})
        assert (other.status_code, other.json()["error"]) == (403, "forbidden")
        rights = (await ana.get(f"/api/spaces/{space.space_id}/kind-rights")).json()
        assert rights["kinds"] == {APP: ["view", "update"]}
        assert rights["defaults"]["cartographie-objet"] == ["view"]


async def test_critere_3_creer_flux_seulement(app: FastAPI, space: ApiSpace) -> None:
    """Droit « créer » sur Flux seulement : créer un Flux passe, une Composition non."""
    await _team_member(
        app, "bob@example.org", await _profile(app, READ, {FLUX: ["create"], COMPO: []})
    )
    async with _as(app, "bob@example.org") as bob:
        flux = await bob.post(_url(space), json=_relation("flux", "FLX-1"))
        assert flux.status_code == 201, flux.text
        compo = await bob.post(_url(space), json=_relation("composition", "CMP-1"))
        assert (compo.status_code, compo.json()["error"]) == (403, "kind_forbidden")
        assert compo.json()["error_args"]["kind"] == COMPO
        # Modifier le Flux créé n'est pas permis (seulement « créer »).
        edit = await bob.put(_url(space, "/flux/FLX-1"), json={"name": "Autre"})
        assert edit.status_code == 403


async def test_critere_4_union_de_deux_equipes(app: FastAPI, space: ApiSpace) -> None:
    """L'une donne « supprimer » sur Serveur, l'autre non : la suppression passe."""
    sans = await _profile(app, WRITE, {SRV: ["view", "update"]})
    avec = await _profile(app, READ, {SRV: ["view", "delete"]})
    await _team_member(app, "cleo@example.org", sans, avec)
    async with _as(app, "cleo@example.org") as cleo:
        deleted = await cleo.delete(_url(space, "/serveur/SRV-1"))
        assert deleted.status_code == 200, deleted.text
        # Le profil « write » sans réglage sur Application lui donne tout sur ce type.
        created = await cleo.post(
            _url(space), json={"key": "APP-C", "type": "application", "name": "C"}
        )
        assert created.status_code == 201, created.text


async def test_critere_1_sans_reglage_comme_avant(app: FastAPI, space: ApiSpace) -> None:
    await _team_member(app, "dan@example.org", await _profile(app, READ, {}))
    async with _as(app, "dan@example.org") as dan:
        refused = await dan.post(
            _url(space), json={"key": "APP-C", "type": "application", "name": "C"}
        )
        assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
        bulk = await dan.post(_url(space, "/suppression"), json={"refs": ["serveur/SRV-1"]})
        assert (bulk.status_code, bulk.json()["error"]) == (403, "forbidden")


async def test_critere_5_reglage_orphelin_ignore(app: FastAPI, space: ApiSpace) -> None:
    """Un type disparu de l'espace : son réglage est ignoré, sans erreur."""
    gone = "cartographie-objet:type-disparu"
    await _team_member(app, "eve@example.org", await _profile(app, WRITE, {gone: []}))
    async with _as(app, "eve@example.org") as eve:
        created = await eve.post(
            _url(space), json={"key": "APP-C", "type": "application", "name": "C"}
        )
        assert created.status_code == 201, created.text


async def test_suppression_en_masse_garde_les_types_interdits(
    app: FastAPI, space: ApiSpace
) -> None:
    await _team_member(app, "fay@example.org", await _profile(app, WRITE, {SRV: ["view"]}))
    async with _as(app, "fay@example.org") as fay:
        bulk = await fay.post(
            _url(space, "/suppression"), json={"refs": ["serveur/SRV-1", "application/APP-B"]}
        )
        assert bulk.status_code == 200, bulk.text
        body = bulk.json()
        assert body["deleted"] == ["application/APP-B"]
        assert body["kept"] == [{"ref": "serveur/SRV-1", "reason": "forbidden", "by": []}]


async def test_tags_suivent_le_droit_modifier(app: FastAPI, space: ApiSpace) -> None:
    await _team_member(app, "gil@example.org", await _profile(app, WRITE, {APP: ["view"]}))
    async with _as(app, "gil@example.org") as gil:
        tags = await gil.put(_url(space, "/application/APP-A/tags"), json={"tags": []})
        assert (tags.status_code, tags.json()["error"]) == (403, "kind_forbidden")


# --- MCP : mêmes contrôles que l'API ----------------------------------------------------


async def _set_lea(app: FastAPI, caps: list[str], kinds: dict[str, list[str]]) -> None:
    """Léa n'écrit plus par son profil personnel ; ses droits viennent d'une équipe (le
    réglage par type ne vaut que dans un profil d'équipe, Gael 06/12/2026)."""
    profile = await _profile(app, caps, kinds)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = '{spaces:read}' WHERE name = 'carto-seule'"
        )
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'lea@example.org'")
        team = await conn.fetchval(
            "INSERT INTO teams (name, slug, origin, profile_id) "
            "VALUES ('lea-team', 'lea-team', 'manual', $1) RETURNING id",
            profile,
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual')",
            user_id,
            team,
        )


async def test_mcp_suppression_refusee_par_type_de_relation(
    app: FastAPI,
    mcp_space: ApiSpace,  # noqa: F811
) -> None:
    await _set_lea(app, WRITE, {"cartographie-relation:acces": ["create"]})
    version = (await _read(app, mcp_space, REL) or {})["version"]
    delete_rel = {
        "document_type": "carto_objet",
        "identity": REL_ID,
        "version": version,
        "delete": True,
    }
    error, body = await _write(app, mcp_space, [delete_rel], token=LIMITED)
    assert error
    [problem] = body["errors"]
    assert (problem["code"], problem["kind"], problem["action"]) == (
        "kind_forbidden",
        "cartographie-relation:acces",
        "delete",
    )


async def test_mcp_reglage_etend_un_profil_lecteur(
    app: FastAPI,
    mcp_space: ApiSpace,  # noqa: F811
) -> None:
    """Sans `cartographie:write`, un réglage « modifier » sur un type permet de l'écrire
    par le MCP, et seulement lui."""
    await _set_lea(app, READ, {"cartographie-objet:processus-de-vente": ["update"]})
    prc = {"cle": "PRC-PRISE-COMMANDE", "type": "processus-de-vente", "nom": "Prise"}
    version = (await _read(app, mcp_space, "cartographie/objets/processus-de-vente/"
                           "prc-prise-commande.yaml") or {})["version"]  # fmt: skip
    doc = {"document_type": "carto_objet", "identity": PRC_ID, "version": version, "content": prc}
    error, body = await _write(app, mcp_space, [doc], token=LIMITED)
    assert not error, body
    obj_version = (await _read(app, mcp_space, OBJ) or {})["version"]
    other = {
        "document_type": "carto_objet",
        "identity": {"type": "document-metier", "key": "OBJ-COMMANDE"},
        "version": obj_version,
        "content": {"cle": "OBJ-COMMANDE", "type": "document-metier", "nom": "Autre"},
    }
    error, body = await _write(app, mcp_space, [other], token=LIMITED)
    assert error and body["errors"][0]["code"] == "kind_forbidden"


async def test_reglage_du_profil_personnel_ignore(app: FastAPI, space: ApiSpace) -> None:
    """Gael (06/12/2026) : les droits par type ne vivent que dans les profils d'équipe. Le
    même réglage, en profil personnel, ne restreint ni n'étend rien."""
    personal = await _profile(app, WRITE, {APP: []})
    await create_plain_user(app, "hal@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'hal@example.org'", personal
        )
    async with _as(app, "hal@example.org") as hal:
        changed = await hal.put(_url(space, "/application/APP-A"), json={"name": "Renommée"})
        assert changed.status_code == 200, changed.text
        rights = (await hal.get(f"/api/spaces/{space.space_id}/kind-rights")).json()
        assert rights["kinds"] == {}
