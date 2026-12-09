"""Les sources publiées qui citent une connexion (ticket 7d7afcd3) : le compteur de
« Forges et connexions » dit vrai, et une connexion citée ne se supprime pas.

- le compteur vaut pour les forges comme pour les bases : les sources **publiées** de
  toutes les branches et de tous les espaces, une source publiée sur deux branches
  comptant une fois ;
- un manifeste illisible, ou le brouillon d'une personne, ne comptent pas ;
- supprimer une connexion citée répond 409 et nomme les premières sources, sauf celles
  des espaces que la personne ne lit pas : elles ne sont que comptées ;
- plus rien ne la cite : elle se supprime comme avant.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.doc_index.queue import PUBLISH, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.sources.manifest import dump_manifest, manifest_from_mapping
from tests.conftest import db_fetchval
from tests.fake_forge import GOOD_TOKEN
from tests.space_fixture import ApiSpace, forge_edit, make_api_space, run_passes
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD
from tests.test_secret_owner import Join, join  # noqa: F401 — fixture partagée

CONNECTIONS = ["connections:read", "connections:write"]
SOURCES = ["spaces:read", "sources:read", "sources:declare"]
BOB = "bob@example.org"
GIT_PARAMS = {"repository": "octocat/r0", "branch": "main", "parsers": ["jsonschema-demo"]}


@dataclass
class Stage:
    app: FastAPI
    space: ApiSpace
    bob: AsyncClient
    bob_gh: str
    pg_bob: str

    async def publish(
        self, files: dict[str, str | None], branch: dict[str, str] | None = None
    ) -> None:
        """Pousse des fichiers sur la branche publiée, puis fait la passe qui met l'index
        des documents d'accord avec elle (le travailleur de fond, coupé dans les tests)."""
        ref = branch["git_ref"] if branch else "work/principale"
        forge_edit(self.space, files, ref=ref)
        await self.index(branch)

    async def index(self, branch: dict[str, str] | None = None) -> None:
        branch_id = uuid.UUID(branch["id"] if branch else self.space.branch_id)
        async with self.app.state.pool.acquire() as conn:
            key = ViewKey(uuid.UUID(self.space.space_id), branch_id, None)
            await request_pass(conn, key, PUBLISH)
        await run_passes(self.app)


def _manifest(slug: str, source_type: str, connection: str) -> str:
    parameters: dict[str, Any] = GIT_PARAMS if source_type == "git" else {"database": "postgres"}
    return dump_manifest(
        manifest_from_mapping(
            {
                "version": 2,
                "slug": slug,
                "label": slug,
                "type": source_type,
                "connection": connection,
                "parameters": parameters,
            }
        )
    )


def _source(slug: str, source_type: str, connection: str) -> dict[str, str | None]:
    return {f"sources/{slug}/manifest.yaml": _manifest(slug, source_type, connection)}


async def _forge_connection(http: AsyncClient, slug: str) -> str:
    secret = await http.post(
        "/api/me/secrets",
        json={"slug": f"{slug}-jeton", "label": "Jeton", "category": "github", "value": GOOD_TOKEN},
    )
    assert secret.status_code == 201, secret.text
    created = await http.post(
        "/api/connections",
        json={"label": slug, "slug": slug, "forge": "github", "url": "https://github.com",
              "secret_slug": f"{slug}-jeton"},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def _pg_connection(http: AsyncClient, slug: str) -> str:
    secret = await http.post(
        "/api/me/secrets",
        json={"slug": slug, "label": "Mot de passe", "category": "postgres", "value": PG_PASSWORD},
    )
    assert secret.status_code == 201, secret.text
    created = await http.post(
        "/api/db-connections",
        json={"label": slug, "slug": slug, "engine": "postgres", "params": PG_PARAMS,
              "secret_slug": slug},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


@pytest.fixture
async def stage(client: AsyncClient, app: FastAPI, tmp_path: Any, join: Join) -> Stage:  # noqa: F811
    space = await make_api_space(client, app, tmp_path)
    bob = await join(BOB, CONNECTIONS + SOURCES)
    return Stage(
        app, space, bob, await _forge_connection(bob, "bob-gh"), await _pg_connection(bob, "pg-bob")
    )


async def _used(http: AsyncClient, url: str) -> dict[str, int]:
    answer = await http.get(url)
    assert answer.status_code == 200, answer.text
    return {c["slug"]: c["used_by_sources"] for c in answer.json()["connections"]}


async def _child(stage: Stage, ref: str) -> dict[str, str]:
    created = await stage.space.client.post(
        f"/api/spaces/{stage.space.space_id}/branches/child", json={"new_ref": ref}
    )
    assert created.status_code == 201, created.text
    branch: dict[str, str] = created.json()
    return branch


async def test_le_compteur_dit_les_sources_publiees_de_toutes_les_branches(stage: Stage) -> None:
    assert await _used(stage.bob, "/api/connections") == {"bob-gh": 0}
    assert await _used(stage.bob, "/api/db-connections") == {"pg-bob": 0}
    await stage.publish(
        {
            **_source("depot", "git", "bob-gh"),
            **_source("erp", "postgres", "pg-bob"),
            **_source("crm", "postgres", "pg-bob"),
            # Même slug dans l'autre table : une source Git ne cite pas une base.
            **_source("homonyme", "git", "pg-bob"),
            # Illisible : ce n'est pas une source, elle ne se collecte pas.
            "sources/cassee/manifest.yaml": "slug: cassee\nconnection: pg-bob\n",
        }
    )
    assert await _used(stage.bob, "/api/connections") == {"bob-gh": 1}
    assert await _used(stage.bob, "/api/db-connections") == {"pg-bob": 2}

    # Une seconde branche, tirée de la première : les mêmes sources, comptées une fois ;
    # celle qui n'est publiée que là compte aussi.
    essai = await _child(stage, "work/essai")
    await stage.publish(_source("paie", "postgres", "pg-bob"), essai)
    assert await _used(stage.bob, "/api/connections") == {"bob-gh": 1}
    assert await _used(stage.bob, "/api/db-connections") == {"pg-bob": 3}


async def test_le_brouillon_d_une_personne_ne_compte_pas_et_ne_bloque_pas(stage: Stage) -> None:
    declared = await stage.bob.post(
        f"{stage.space.base}/sources",
        json={"slug": "essai", "label": "Essai", "type": "git", "connection": "bob-gh",
              "parameters": GIT_PARAMS},
    )  # fmt: skip
    assert declared.status_code == 201, declared.text
    await stage.index()
    assert await _used(stage.bob, "/api/connections") == {"bob-gh": 0}
    assert (await stage.bob.delete(f"/api/connections/{stage.bob_gh}")).status_code == 204


async def test_supprimer_une_connexion_citee_est_refuse_en_nommant_les_sources(
    stage: Stage,
) -> None:
    await stage.publish(
        {
            **_source("depot", "git", "bob-gh"),
            **_source("erp", "postgres", "pg-bob"),
            **_source("crm", "postgres", "pg-bob"),
        }
    )
    essai = await _child(stage, "work/essai")
    await stage.index(essai)

    forge = await stage.bob.delete(f"/api/connections/{stage.bob_gh}")
    assert forge.status_code == 409, forge.text
    assert forge.json() == {
        "error": "connection_used_by_sources",
        "error_args": {"count": 1, "sources": "modele / depot (work/essai, work/principale)"},
    }
    base = await stage.bob.delete(f"/api/db-connections/{stage.pg_bob}")
    assert base.status_code == 409, base.text
    assert base.json() == {
        "error": "connection_used_by_sources",
        "error_args": {
            "count": 2,
            "sources": "modele / crm (work/essai, work/principale), "
            "modele / erp (work/essai, work/principale)",
        },
    }
    # Rien n'a été supprimé, ni la connexion ni son secret.
    assert await db_fetchval(stage.app, "SELECT count(*) FROM connections WHERE slug = 'bob-gh'")
    assert await db_fetchval(stage.app, "SELECT count(*) FROM db_connections") == 1
    assert await db_fetchval(stage.app, "SELECT count(*) FROM secrets WHERE slug = 'pg-bob'") == 1


async def test_le_refus_compte_sans_nommer_les_espaces_que_la_personne_ne_lit_pas(
    stage: Stage,
    join: Join,  # noqa: F811
) -> None:
    """Le propriétaire d'une connexion n'a pas forcément accès aux espaces qui la citent."""
    carl = await join("carl@example.org", CONNECTIONS)
    carl_gh = await _forge_connection(carl, "carl-gh")
    carl_pg = await _pg_connection(carl, "pg-carl")
    await stage.publish(
        {**_source("depot", "git", "carl-gh"), **_source("erp", "postgres", "pg-carl")}
    )
    for url in (f"/api/connections/{carl_gh}", f"/api/db-connections/{carl_pg}"):
        refused = await carl.delete(url)
        assert refused.status_code == 409, refused.text
        assert refused.json() == {
            "error": "connection_used_by_sources",
            "error_args": {"count": 1, "sources": ""},
        }
    # Le compteur, lui, est un nombre : il ne nomme rien.
    assert await _used(carl, "/api/connections") == {"carl-gh": 1}

    # Lecture des sources donnée dans cet espace seulement, par une équipe : nommées.
    async with stage.app.state.pool.acquire() as conn:
        carl_id = await conn.fetchval("SELECT id FROM users WHERE email = 'carl@example.org'")
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('Lecteur', '{sources:read}') "
            "RETURNING id"
        )
        team = await conn.fetchval("INSERT INTO teams (name) VALUES ('Data') RETURNING id")
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id) VALUES ($1, $2)", carl_id, team
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            uuid.UUID(stage.space.space_id),
            team,
            profile,
        )
    named = await carl.delete(f"/api/connections/{carl_gh}")
    assert named.json()["error_args"] == {"count": 1, "sources": "modele / depot (work/principale)"}


async def test_une_connexion_que_plus_rien_ne_cite_se_supprime(stage: Stage) -> None:
    await stage.publish(
        {**_source("depot", "git", "bob-gh"), **_source("erp", "postgres", "pg-bob")}
    )
    assert (await stage.bob.delete(f"/api/connections/{stage.bob_gh}")).status_code == 409
    # Les sources changent de connexion ou quittent la branche publiée.
    await stage.publish({**_source("depot", "git", "github"), "sources/erp/manifest.yaml": None})
    assert (await stage.bob.delete(f"/api/connections/{stage.bob_gh}")).status_code == 204
    assert (await stage.bob.delete(f"/api/db-connections/{stage.pg_bob}")).status_code == 204
    assert await db_fetchval(stage.app, "SELECT count(*) FROM db_connections") == 0
