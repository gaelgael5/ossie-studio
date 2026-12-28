"""Les sources publiées qui citent une connexion de l'espace (tickets 7d7afcd3 et d6c0e8f2) :
le compteur de la section « Connexions de l'espace » dit vrai, et une connexion citée ne se
supprime pas.

Une source ne cite qu'une connexion de son espace (ticket d6c0e8f2) : le compte et le
refus se font dans l'espace de la connexion.

- le compteur vaut pour les forges comme pour les bases : les sources **publiées** de
  toutes les branches de l'espace, une source publiée sur deux branches comptant une fois ;
- un manifeste illisible, le brouillon d'une personne, ou une source d'un autre espace qui
  cite le même slug ne comptent pas ;
- supprimer une connexion citée répond 409 et nomme les premières sources, si la personne
  lit les sources de l'espace ; sinon elles ne sont que comptées ;
- plus rien ne la cite : elle se supprime comme avant ;
- une connexion personnelle citée par une source publiée de son espace ne se supprime
  pas non plus (ticket 88bc0595).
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
from ossie_studio.models import Connection, DbConnection
from ossie_studio.sources.manifest import dump_manifest, manifest_from_mapping
from tests.conftest import db_fetchval
from tests.fake_forge import GOOD_TOKEN
from tests.space_connection_helpers import add_space_database, add_space_forge, insert_space
from tests.space_fixture import ApiSpace, forge_edit, make_api_space, run_passes
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD
from tests.test_secret_owner import Join, join  # noqa: F401 — fixture partagée

GIT_PARAMS = {"repository": "octocat/r0", "branch": "main", "parsers": ["jsonschema-demo"]}


@dataclass
class Stage:
    app: FastAPI
    space: ApiSpace
    forge: Connection
    base: DbConnection

    @property
    def space_id(self) -> uuid.UUID:
        return uuid.UUID(self.space.space_id)

    def url(self, kind: str = "", connection_id: uuid.UUID | None = None) -> str:
        url = f"/api/spaces/{self.space_id}/connections"
        if kind:
            url = f"{url}/{kind}"
        return f"{url}/{connection_id}" if connection_id else url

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
            await request_pass(conn, ViewKey(self.space_id, branch_id, None), PUBLISH)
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


@pytest.fixture
async def stage(client: AsyncClient, app: FastAPI, tmp_path: Any) -> Stage:
    space = await make_api_space(client, app, tmp_path)
    # Un autre compte que la forge « github » que l'espace de test a déjà.
    forge = await add_space_forge(app, space.space_id, slug="forge-espace", identity="robot")
    base = await add_space_database(
        app,
        space.space_id,
        slug="base-espace",
        engine="postgres",
        params=PG_PARAMS,
        secret=PG_PASSWORD,
    )
    return Stage(app, space, forge, base)


async def _used(http: AsyncClient, stage: Stage) -> dict[str, dict[str, int]]:
    answer = await http.get(stage.url())
    assert answer.status_code == 200, answer.text
    listed = answer.json()
    return {
        kind: {c["slug"]: c["used_by_sources"] for c in listed[kind]}
        for kind in ("forges", "databases")
    }


async def _child(stage: Stage, ref: str) -> dict[str, str]:
    created = await stage.space.client.post(
        f"/api/spaces/{stage.space_id}/branches/child", json={"new_ref": ref}
    )
    assert created.status_code == 201, created.text
    branch: dict[str, str] = created.json()
    return branch


async def _other_space(stage: Stage) -> uuid.UUID:
    """Un second espace, qui a lui aussi sa forge « forge-espace » (et sa connexion de
    dépôt, copie de celle de A, ticket fd8c350e)."""
    async with stage.app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT connection_id, repo_url FROM git_spaces WHERE id = $1", stage.space_id
        )
        other = await insert_space(
            conn, name="autre", like=row["connection_id"], repo_url=row["repo_url"] + "-autre"
        )
    await add_space_forge(stage.app, other, slug="forge-espace", identity="robot")
    return other


async def test_le_compteur_dit_les_sources_publiees_de_toutes_les_branches(stage: Stage) -> None:
    admin = stage.space.client
    assert await _used(admin, stage) == {
        "forges": {"github": 0, "forge-espace": 0},
        "databases": {"base-espace": 0},
    }
    await stage.publish(
        {
            **_source("depot", "git", "forge-espace"),
            **_source("erp", "postgres", "base-espace"),
            **_source("crm", "postgres", "base-espace"),
            # Même slug dans l'autre table : une source Git ne cite pas une base.
            **_source("homonyme", "git", "base-espace"),
            # Illisible : ce n'est pas une source, elle ne se collecte pas.
            "sources/cassee/manifest.yaml": "slug: cassee\nconnection: base-espace\n",
        }
    )
    assert await _used(admin, stage) == {
        "forges": {"github": 0, "forge-espace": 1},
        "databases": {"base-espace": 2},
    }

    # Une seconde branche, tirée de la première : les mêmes sources, comptées une fois ;
    # celle qui n'est publiée que là compte aussi.
    essai = await _child(stage, "work/essai")
    await stage.publish(_source("paie", "postgres", "base-espace"), essai)
    assert await _used(admin, stage) == {
        "forges": {"github": 0, "forge-espace": 1},
        "databases": {"base-espace": 3},
    }


async def test_le_meme_slug_dans_un_autre_espace_est_une_autre_connexion(stage: Stage) -> None:
    """Les sources de l'espace A qui citent « forge-espace » ne comptent pas pour la forge
    « forge-espace » de l'espace B, qui se supprime librement."""
    other = await _other_space(stage)
    await stage.publish(_source("depot", "git", "forge-espace"))
    listed = await stage.space.client.get(f"/api/spaces/{other}/connections")
    assert listed.status_code == 200, listed.text
    forge_b = next(c for c in listed.json()["forges"] if c["slug"] == "forge-espace")
    assert forge_b["used_by_sources"] == 0
    removed = await stage.space.client.delete(
        f"/api/spaces/{other}/connections/forges/{forge_b['id']}"
    )
    assert removed.status_code == 204, removed.text
    # Celle de A, citée, reste.
    refused = await stage.space.client.delete(stage.url("forges", stage.forge.id))
    assert refused.status_code == 409, refused.text


async def test_le_brouillon_d_une_personne_ne_compte_pas_et_ne_bloque_pas(stage: Stage) -> None:
    admin = stage.space.client
    declared = await admin.post(
        f"{stage.space.base}/sources",
        json={"slug": "essai", "label": "Essai", "type": "git", "connection": "forge-espace",
              "parameters": GIT_PARAMS},
    )  # fmt: skip
    assert declared.status_code == 201, declared.text
    await stage.index()
    assert (await _used(admin, stage))["forges"]["forge-espace"] == 0
    removed = await admin.delete(stage.url("forges", stage.forge.id))
    assert removed.status_code == 204, removed.text


async def test_supprimer_une_connexion_citee_est_refuse_en_nommant_les_sources(
    stage: Stage,
) -> None:
    await stage.publish(
        {
            **_source("depot", "git", "forge-espace"),
            **_source("erp", "postgres", "base-espace"),
            **_source("crm", "postgres", "base-espace"),
        }
    )
    essai = await _child(stage, "work/essai")
    await stage.index(essai)

    admin = stage.space.client
    forge = await admin.delete(stage.url("forges", stage.forge.id))
    assert forge.status_code == 409, forge.text
    assert forge.json() == {
        "error": "connection_used_by_sources",
        "error_args": {"count": 1, "sources": "modele / depot (work/essai, work/principale)"},
    }
    base = await admin.delete(stage.url("databases", stage.base.id))
    assert base.status_code == 409, base.text
    assert base.json() == {
        "error": "connection_used_by_sources",
        "error_args": {
            "count": 2,
            "sources": "modele / crm (work/essai, work/principale), "
            "modele / erp (work/essai, work/principale)",
        },
    }
    # Rien n'a été supprimé, ni les connexions ni leurs secrets.
    assert await db_fetchval(
        stage.app, "SELECT count(*) FROM connections WHERE slug = 'forge-espace'"
    )
    assert await db_fetchval(stage.app, "SELECT count(*) FROM db_connections") == 1
    assert await db_fetchval(
        stage.app, "SELECT count(*) FROM secrets WHERE slug = $1", stage.base.secret_slug
    )


async def test_le_refus_compte_sans_nommer_si_la_personne_ne_lit_pas_les_sources(
    stage: Stage,
    join: Join,  # noqa: F811
) -> None:
    """Un administrateur de l'espace ne lit pas forcément ses sources."""
    carl = await join("carl@example.org", ["spaces:read"])
    async with stage.app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) "
            "SELECT $1, id, 'spaces:admin' FROM users WHERE email = 'carl@example.org'",
            stage.space_id,
        )
    await stage.publish(
        {**_source("depot", "git", "forge-espace"), **_source("erp", "postgres", "base-espace")}
    )
    for kind, connection_id in (("forges", stage.forge.id), ("databases", stage.base.id)):
        refused = await carl.delete(stage.url(kind, connection_id))
        assert refused.status_code == 409, refused.text
        assert refused.json() == {
            "error": "connection_used_by_sources",
            "error_args": {"count": 1, "sources": ""},
        }
    # Le compteur, lui, est un nombre : il ne nomme rien.
    assert (await _used(carl, stage))["forges"]["forge-espace"] == 1


async def test_une_connexion_que_plus_rien_ne_cite_se_supprime(stage: Stage) -> None:
    admin = stage.space.client
    await stage.publish(
        {**_source("depot", "git", "forge-espace"), **_source("erp", "postgres", "base-espace")}
    )
    assert (await admin.delete(stage.url("forges", stage.forge.id))).status_code == 409
    # Les sources changent de connexion ou quittent la branche publiée.
    await stage.publish({**_source("depot", "git", "github"), "sources/erp/manifest.yaml": None})
    assert (await admin.delete(stage.url("forges", stage.forge.id))).status_code == 204
    assert (await admin.delete(stage.url("databases", stage.base.id))).status_code == 204
    assert await db_fetchval(stage.app, "SELECT count(*) FROM db_connections") == 0


async def test_une_connexion_personnelle_citee_par_une_source_publiee_ne_se_supprime_pas(
    stage: Stage,
    join: Join,  # noqa: F811
) -> None:
    """Ticket 88bc0595 : la règle 7d7afcd3 vaut pour une connexion personnelle, déclarée
    dans l'espace. Une source publiée de cet espace qui cite son slug la retient ; elle
    reste sans compteur dans la liste des connexions de l'espace, qui l'ignore."""
    bob = await join("bob@example.org", ["connections:read", "connections:write"])
    async with stage.app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) "
            "SELECT $1, id, 'spaces:admin' FROM users WHERE email = 'bob@example.org'",
            stage.space_id,
        )
    for slug, value, category in (("bob-jeton", GOOD_TOKEN, "github"),
                                  ("bob-pg", PG_PASSWORD, "postgres")):  # fmt: skip
        secret = await bob.post(
            "/api/me/secrets",
            json={"slug": slug, "label": "Jeton", "category": category, "value": value},
        )
        assert secret.status_code == 201, secret.text
    forge = await bob.post(
        "/api/connections",
        json={"label": "Bob", "slug": "bob-gh", "forge": "github", "url": "https://github.com",
              "secret_slug": "bob-jeton", "space_id": str(stage.space_id)},
    )  # fmt: skip
    assert forge.status_code == 201, forge.text
    base = await bob.post(
        "/api/db-connections",
        json={"label": "Base de Bob", "slug": "bob-base", "engine": "postgres",
              "params": PG_PARAMS, "secret_slug": "bob-pg", "space_id": str(stage.space_id)},
    )  # fmt: skip
    assert base.status_code == 201, base.text
    await stage.publish(
        {**_source("depot", "git", "bob-gh"), **_source("erp", "postgres", "bob-base")}
    )

    used = await _used(stage.space.client, stage)
    assert "bob-gh" not in used["forges"] and "bob-base" not in used["databases"]
    forge_url = f"/api/connections/{forge.json()['id']}"
    base_url = f"/api/db-connections/{base.json()['id']}"
    for url in (forge_url, base_url):
        refused = await bob.delete(url)
        assert (refused.status_code, refused.json()["error"]) == (
            409, "connection_used_by_sources"
        ), url  # fmt: skip
    # Les sources changent de connexion : elles se suppriment.
    await stage.publish({**_source("depot", "git", "github"), "sources/erp/manifest.yaml": None})
    assert (await bob.delete(forge_url)).status_code == 204
    assert (await bob.delete(base_url)).status_code == 204
