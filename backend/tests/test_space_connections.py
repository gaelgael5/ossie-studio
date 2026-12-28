"""Connexions d'espace (epic 20eafba0, ticket bafcd5de).

Décisions de Gael (17 et 18/12/2026) :

- une connexion d'espace appartient à un espace ; seuls l'administrateur global et un
  administrateur de l'espace la créent, la modifient, changent son secret et la suppriment
  (`spaces:admin` suffit, sans `connections:write`) ;
- qui a `sources:declare` sur l'espace la voit et la teste, sans voir son secret ;
- elle ne sert que dans son espace, pour tout le monde, administrateur global compris ;
- son secret lui est propre : créé et supprimé avec elle, jamais choisi ailleurs, jamais
  relu ; l'espace supprimé emporte ses connexions et leurs secrets.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.connections.service import db_get_connection_by_slug
from ossie_studio.connections.space_connections import (
    db_get_space_connection,
    db_space_connection_by_slug,
    serves_space,
)
from ossie_studio.databases.base import DbIdentity
from ossie_studio.databases.salesforce import MODE_CLIENT, MODE_USER
from ossie_studio.databases.snowflake import SnowflakeEngine
from ossie_studio.doc_index.queue import PUBLISH, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.models import Connection
from ossie_studio.sources.manifest import dump_manifest, manifest_from_mapping
from tests.conftest import db_fetch, db_fetchrow, db_fetchval
from tests.dbt_cloud_account import ACCESS_URL as DBT_ACCESS_URL
from tests.dbt_cloud_account import ACCOUNT_ID as DBT_ACCOUNT_ID
from tests.dbt_cloud_account import DISCOVERY_URL as DBT_DISCOVERY_URL
from tests.dbt_cloud_account import TOKEN as DBT_TOKEN
from tests.dbt_cloud_account import FakeDbtAccount
from tests.salesforce_org import CLIENT_ID, CLIENT_SECRET, DOMAIN, ORG_ID, FakeOrg
from tests.space_connection_helpers import add_space_forge, insert_space
from tests.space_fixture import forge_edit, make_api_space, run_passes
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD, _encrypted_key
from tests.test_dbt_cloud_connections import account  # noqa: F401 — fixture partagée
from tests.test_salesforce_connections import org  # noqa: F401 — fixture partagée
from tests.test_secret_owner import Join, admin, join  # noqa: F401 — fixtures partagées

TOKEN = "jeton-de-la-forge-a"
OTHER_TOKEN = "jeton-remplace"
FORGE_HOST = "forge-a.example.org"
FORGE = {
    "label": "Forge A",
    "slug": "forge-a",
    "forge": "gitlab",
    "url": f"https://{FORGE_HOST}",
    "secret": TOKEN,
}
DECLARE = ["spaces:read", "sources:read", "sources:declare"]


def _recording_forge(app: FastAPI) -> list[str]:
    """Une forge qui accepte tout jeton et note l'hôte de chaque appel sortant."""
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"username": "robot", "login": "robot"})

    transport = httpx.MockTransport(handler)
    app.state.http_client_factory = lambda: AsyncClient(transport=transport)
    return hosts


async def _space(app: FastAPI, name: str) -> uuid.UUID:
    """Un espace (rangé directement : seul son identifiant compte ici)."""
    async with app.state.pool.acquire() as conn:
        connection_id = await conn.fetchval("SELECT id FROM connections WHERE slug = 'depot'")
        if connection_id is None:
            await conn.execute(
                "INSERT INTO secrets (slug, label, category, value_encrypted) "
                "VALUES ('depot', 'Dépôt', 'github', '\\x00')"
            )
            connection_id = await conn.fetchval(
                "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
                "last_status) VALUES ('Dépôt', 'depot', 'github', 'https://github.com', "
                "'depot', 'moi', 'valid') RETURNING id"
            )
        value = await insert_space(
            conn, name=name, like=connection_id, repo_url=f"https://github.com/acme/{name}"
        )
    assert isinstance(value, uuid.UUID)
    return value


async def _user_id(app: FastAPI, email: str) -> uuid.UUID:
    value = await db_fetchval(app, "SELECT id FROM users WHERE email = $1", email)
    assert isinstance(value, uuid.UUID)
    return value


async def _space_admin(app: FastAPI, join: Join, email: str, space_id: uuid.UUID) -> AsyncClient:  # noqa: F811
    """Une personne qui lit les espaces et administre `space_id`, sans aucune capacité sur
    les connexions."""
    http = await join(email, ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (space_id, user_id, right_key) "
            "VALUES ($1, $2, 'spaces:admin')",
            space_id,
            await _user_id(app, email),
        )
    return http


async def _declarer(app: FastAPI, join: Join, email: str, space_id: uuid.UUID) -> AsyncClient:  # noqa: F811
    """Une personne sans capacité, qui déclare des sources dans `space_id` par une équipe
    rattachée à cet espace."""
    http = await join(email)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"Déclarer {email}",
            DECLARE,
        )
        team = await conn.fetchval(
            "INSERT INTO teams (name) VALUES ($1) RETURNING id", f"Équipe {email}"
        )
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id) VALUES ($1, $2)",
            await _user_id(app, email),
            team,
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3)",
            space_id,
            team,
            profile,
        )
    return http


def _url(space_id: uuid.UUID, kind: str = "forges", connection_id: str = "") -> str:
    base = f"/api/spaces/{space_id}/connections/{kind}"
    return f"{base}/{connection_id}" if connection_id else base


async def _create(http: AsyncClient, space_id: uuid.UUID, **over: str) -> dict[str, Any]:
    created = await http.post(_url(space_id), json={**FORGE, **over})
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


async def _secret_row(app: FastAPI, table: str, connection_id: str) -> Any:
    return await db_fetchrow(
        app,
        f"SELECT s.* FROM secrets s JOIN {table} c ON c.secret_slug = s.slug "  # noqa: S608
        "WHERE c.id = $1",
        uuid.UUID(connection_id),
    )


async def _listed(http: AsyncClient, space_id: uuid.UUID) -> dict[str, Any]:
    answer = await http.get(f"/api/spaces/{space_id}/connections")
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


# --- Critère 1 : l'administrateur de l'espace crée, dans son espace seulement ------------


async def test_l_administrateur_de_l_espace_cree_dans_son_espace_seulement(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
    join: Join,  # noqa: F811
) -> None:
    hosts = _recording_forge(app)
    space_a, space_b = await _space(app, "alpha"), await _space(app, "beta")
    gil = await _space_admin(app, join, "gil@example.org", space_a)
    # Les forges et les moteurs proposés, sans la capacité globale `connections:read`.
    kinds = await gil.get(f"/api/spaces/{space_a}/connections/kinds")
    assert kinds.status_code == 200, kinds.text
    assert "gitlab" in [k["forge"] for k in kinds.json()["forges"]]
    assert "postgres" in [k["engine"] for k in kinds.json()["engines"]]
    # La connexion utilisateur Salesforce n'est pas proposée dans un espace.
    salesforce = next(k for k in kinds.json()["engines"] if k["engine"] == "salesforce")
    mode = next(f for f in salesforce["fields"] if f["name"] == "mode")
    assert mode["options"] == [MODE_CLIENT]
    assert (await gil.get(f"/api/spaces/{space_b}/connections/kinds")).status_code == 403

    created = await gil.post(_url(space_a), json=FORGE)
    assert created.status_code == 201, created.text
    assert TOKEN not in created.text and "secret" not in created.json()
    assert hosts == [FORGE_HOST]
    # Le secret est celui de la connexion : rangé par le serveur, à l'espace, à personne.
    secret = await _secret_row(app, "connections", created.json()["id"])
    assert (secret["space_id"], secret["owner_id"]) == (space_a, None)
    assert app.state.crypto.decrypt(bytes(secret["value_encrypted"])).reveal() == TOKEN
    audit = await db_fetchrow(app, "SELECT * FROM audit_log WHERE object_type = 'space_connection'")
    assert audit is not None
    assert (audit["action"], audit["object_label"]) == ("created", "Forge A")
    assert audit["detail"]["space"] == "alpha"

    refused = await gil.post(_url(space_b), json={**FORGE, "slug": "forge-b"})
    assert refused.status_code == 403, refused.text
    assert hosts == [FORGE_HOST]
    # Un même slug dans deux espaces : chacun a le sien. Pris dans l'espace : refusé.
    assert (await admin.post(_url(space_b), json=FORGE)).status_code == 201
    taken = await gil.post(_url(space_a), json=FORGE)
    assert (taken.status_code, taken.json()["error"]) == (409, "connection_slug_taken")


# --- Critères 2 et 3 : voir et tester, sans gérer ; rien d'un autre espace ---------------


async def test_qui_declare_dans_l_espace_voit_et_teste_sans_gerer(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
    join: Join,  # noqa: F811
) -> None:
    hosts = _recording_forge(app)
    space_a, space_b = await _space(app, "alpha"), await _space(app, "beta")
    created = await _create(admin, space_a)
    dan = await _declarer(app, join, "dan@example.org", space_a)
    eve = await _declarer(app, join, "eve@example.org", space_b)

    seen = await _listed(dan, space_a)
    assert seen["can_manage"] is False
    # La connexion du dépôt de l'espace en fait partie (ticket fd8c350e).
    assert [(c["slug"], c["url"], c["forge"], c["is_repo"]) for c in seen["forges"]] == [
        ("depot", "https://github.com", "github", True),
        ("forge-a", f"https://{FORGE_HOST}", "gitlab", False),
    ]
    assert all("secret_slug" not in c for c in seen["forges"])
    url = _url(space_a, connection_id=created["id"])
    tested = await dan.post(f"{url}/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["last_status"] == "valid"
    for attempt in (
        dan.put(url, json={"label": "Autre", "url": FORGE["url"]}),
        dan.put(url, json={"label": "Forge A", "url": FORGE["url"], "secret": OTHER_TOKEN}),
        dan.delete(url),
        dan.post(_url(space_a), json={**FORGE, "slug": "forge-dan"}),
        dan.get(f"/api/spaces/{space_a}/connections/kinds"),
    ):
        refused = await attempt
        assert refused.status_code == 403, refused.text
    for answer in (seen, tested.json()):
        assert TOKEN not in str(answer)

    # Qui déclare dans B seulement ne voit ni ne teste la connexion de A.
    assert (await eve.get(f"/api/spaces/{space_a}/connections")).status_code == 403
    assert (await eve.post(f"{url}/test")).status_code == 403
    b_forges = (await _listed(eve, space_b))["forges"]
    assert [c["slug"] for c in b_forges] == ["depot"]  # la connexion du dépôt de B
    assert created["id"] not in str(b_forges)
    unknown = await eve.post(f"{_url(space_b, connection_id=created['id'])}/test")
    assert (unknown.status_code, unknown.json()["error"]) == (404, "connection_not_found")
    assert hosts.count(FORGE_HOST) == 2  # la création, puis le test de Dan


# --- Critère 4 : la garde, et l'étanchéité pour l'administrateur global ------------------


async def test_la_garde_ne_sert_la_connexion_que_dans_son_espace(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
) -> None:
    _recording_forge(app)
    space_a, space_b = await _space(app, "alpha"), await _space(app, "beta")
    created = await _create(admin, space_a)
    connection_id = uuid.UUID(created["id"])
    async with app.state.pool.acquire() as conn:
        found = await db_get_space_connection(conn, space_a, connection_id)
        assert found is not None
        assert serves_space(found, space_a) is True
        assert serves_space(found, space_b) is False
        assert await db_get_space_connection(conn, space_b, connection_id) is None
        assert await db_space_connection_by_slug(conn, space_b, "forge-a") is None
        assert await db_space_connection_by_slug(conn, space_a, "forge-a") is not None
        # Hors des routes d'espace, elle n'existe pas : aucune source ne la trouve.
        assert await db_get_connection_by_slug(conn, "forge-a") is None
        personal = await db_get_connection_by_slug(conn, "depot")
        assert isinstance(personal, Connection) and serves_space(personal, space_a) is False

    # L'administrateur global ne l'ouvre pas à un autre espace, ni par les pages globales.
    assert "forge-a" not in (await admin.get("/api/connections")).text
    for attempt in (
        admin.post(f"/api/connections/{connection_id}/test"),
        admin.delete(f"/api/connections/{connection_id}"),
        admin.post(f"{_url(space_b, connection_id=str(connection_id))}/test"),
        admin.delete(_url(space_b, connection_id=str(connection_id))),
    ):
        refused = await attempt
        assert refused.status_code == 404, refused.text

    # Son secret n'est pas dans le coffre : ni listé, ni choisi, ni modifié, ni supprimé.
    slug = (await _secret_row(app, "connections", str(connection_id)))["slug"]
    assert slug not in (await admin.get("/api/secrets")).text
    assert slug not in (await admin.get("/api/me/secrets/choices?category=gitlab")).text
    for attempt in (
        admin.put(f"/api/secrets/{slug}/value", json={"value": "x"}),
        admin.delete(f"/api/secrets/{slug}"),
    ):
        assert (await attempt).status_code == 404
    chosen = await admin.post(
        "/api/connections",
        json={"label": "Vol", "forge": "gitlab", "url": "https://autre.example.net",
              "secret_slug": slug, "space_id": str(space_b)},
    )  # fmt: skip
    assert (chosen.status_code, chosen.json()["error"]) == (400, "connection_secret_invalid")
    row = await db_fetchrow(app, "SELECT owner_id, space_id FROM secrets WHERE slug = $1", slug)
    assert row is not None
    assert (row["owner_id"], row["space_id"]) == (None, space_a)


# --- Critère 5 : le test n'appelle que l'adresse ; changer d'adresse exige le secret -----


async def test_le_test_n_appelle_que_l_adresse_de_la_connexion(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
    join: Join,  # noqa: F811
) -> None:
    hosts = _recording_forge(app)
    space_a = await _space(app, "alpha")
    gil = await _space_admin(app, join, "gil@example.org", space_a)
    created = await _create(gil, space_a)
    url = _url(space_a, connection_id=created["id"])
    hosts.clear()
    assert (await gil.post(f"{url}/test")).status_code == 200
    assert hosts == [FORGE_HOST]

    # Vers une autre adresse, le secret en place ne part pas : il faut le saisir.
    moved = await gil.put(url, json={"label": "Forge A", "url": "https://ailleurs.example.net"})
    assert moved.status_code == 400, moved.text
    assert moved.json()["error_args"]["fields"] == ["secret_required_new_address"]
    assert hosts == [FORGE_HOST]
    renamed = await gil.put(url, json={"label": "Forge renommée", "url": FORGE["url"]})
    assert renamed.status_code == 200, renamed.text
    assert hosts == [FORGE_HOST, FORGE_HOST]

    replaced = await gil.put(
        url,
        json={"label": "Forge ailleurs", "url": "https://ailleurs.example.net",
              "secret": OTHER_TOKEN},
    )  # fmt: skip
    assert replaced.status_code == 200, replaced.text
    assert hosts[-1] == "ailleurs.example.net"
    secret = await _secret_row(app, "connections", created["id"])
    assert app.state.crypto.decrypt(bytes(secret["value_encrypted"])).reveal() == OTHER_TOKEN
    changes = await db_fetch(
        app,
        "SELECT detail FROM audit_log WHERE object_type = 'space_connection' "
        "AND action = 'updated' ORDER BY at",
    )
    assert [c["detail"]["access_renewed"] for c in changes] == [False, True]


# --- Critère 6 : connexion citée par une source publiée de l'espace ---------------------


def _source(slug: str, source_type: str, connection: str) -> dict[str, str | None]:
    parameters: dict[str, Any] = (
        {"repository": "octocat/r0", "branch": "main", "parsers": ["jsonschema-demo"]}
        if source_type == "git"
        else {"database": "postgres"}
    )
    manifest = manifest_from_mapping(
        {"version": 2, "slug": slug, "label": slug, "type": source_type,
         "connection": connection, "parameters": parameters}
    )  # fmt: skip
    return {f"sources/{slug}/manifest.yaml": dump_manifest(manifest)}


async def test_une_connexion_citee_par_une_source_publiee_ne_se_supprime_pas(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    space = await make_api_space(client, app, tmp_path)
    space_id = uuid.UUID(space.space_id)
    # La connexion du dépôt de l'espace ne se supprime pas tant qu'elle sert le dépôt
    # (ticket fd8c350e) ; les sources citent une autre forge de l'espace.
    (repo,) = (await _listed(client, space_id))["forges"]
    assert repo["is_repo"] is True
    in_use = await client.delete(_url(space_id, "forges", repo["id"]))
    assert in_use.status_code == 409, in_use.text
    assert in_use.json() == {
        "error": "connection_in_use",
        "error_args": {"count": 1, "spaces": "modele"},
    }
    forge = await add_space_forge(app, space_id, slug="forge-sources", identity="robot")
    base = await client.post(
        _url(space_id, "databases"),
        json={"label": "Base", "slug": "base-espace", "engine": "postgres",
              "params": PG_PARAMS, "secret": PG_PASSWORD},
    )  # fmt: skip
    assert base.status_code == 201, base.text

    async def publish(files: dict[str, str | None]) -> None:
        forge_edit(space, files, ref="work/principale")
        async with app.state.pool.acquire() as conn:
            key = ViewKey(space_id, uuid.UUID(space.branch_id), None)
            await request_pass(conn, key, PUBLISH)
        await run_passes(app)

    await publish(
        {**_source("depot", "git", forge.slug), **_source("erp", "postgres", "base-espace")}
    )
    listed = await _listed(client, space_id)
    assert {c["slug"]: c["used_by_sources"] for c in listed["forges"] + listed["databases"]} == {
        repo["slug"]: 0,
        "forge-sources": 1,
        "base-espace": 1,
    }
    for kind, connection_id, source in (
        ("forges", str(forge.id), "depot"),
        ("databases", base.json()["id"], "erp"),
    ):
        refused = await client.delete(_url(space_id, kind, connection_id))
        assert refused.status_code == 409, refused.text
        assert refused.json() == {
            "error": "connection_used_by_sources",
            "error_args": {"count": 1, "sources": f"modele / {source} (work/principale)"},
        }
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id = $1", space_id) == 3

    await publish({"sources/depot/manifest.yaml": None, "sources/erp/manifest.yaml": None})
    for kind, connection_id in (("forges", str(forge.id)), ("databases", base.json()["id"])):
        removed = await client.delete(_url(space_id, kind, connection_id))
        assert removed.status_code == 204, removed.text
    # Reste le secret de la connexion du dépôt.
    assert await db_fetchval(app, "SELECT count(*) FROM secrets WHERE space_id = $1", space_id) == 1
    actions = await db_fetch(
        app,
        "SELECT object_type FROM audit_log WHERE action = 'deleted' "
        "AND object_type LIKE 'space_%connection' ORDER BY object_type",
    )
    assert [a["object_type"] for a in actions] == ["space_connection", "space_db_connection"]


# --- Critère 7 : l'espace supprimé emporte ses connexions et leurs secrets ---------------


async def test_supprimer_l_espace_emporte_ses_connexions_et_leurs_secrets(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
) -> None:
    _recording_forge(app)
    space_a, space_b = await _space(app, "alpha"), await _space(app, "beta")
    await _create(admin, space_a)
    await _create(admin, space_b)
    base = await admin.post(
        _url(space_a, "databases"),
        json={"label": "Base", "slug": "base-a", "engine": "postgres", "params": PG_PARAMS,
              "secret": PG_PASSWORD},
    )  # fmt: skip
    assert base.status_code == 201, base.text

    assert (await admin.delete(f"/api/spaces/{space_a}")).status_code == 204
    for table in ("connections", "db_connections", "secrets"):
        left = await db_fetchval(
            app,
            f"SELECT count(*) FROM {table} WHERE space_id IS NOT NULL",  # noqa: S608
        )
        # Restent celles de B : la connexion de son dépôt et sa forge, et leurs secrets.
        assert left == (2 if table != "db_connections" else 0), table
    assert await db_fetchval(app, "SELECT count(*) FROM connections WHERE space_id = $1", space_b)
    audit = await db_fetchrow(
        app, "SELECT detail FROM audit_log WHERE object_type = 'space' AND action = 'deleted'"
    )
    assert audit is not None
    assert audit["detail"]["connections"] == 3  # le dépôt, la forge et la base de A


# --- Critère 8 : bases et orgs Salesforce ------------------------------------------------


async def test_connexion_de_base_de_l_espace(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
    join: Join,  # noqa: F811
) -> None:
    space_a, space_b = await _space(app, "alpha"), await _space(app, "beta")
    gil = await _space_admin(app, join, "gil@example.org", space_a)
    dan = await _declarer(app, join, "dan@example.org", space_a)
    eve = await _declarer(app, join, "eve@example.org", space_b)
    body = {"label": "Base A", "slug": "base-a", "engine": "postgres", "params": PG_PARAMS,
            "secret": PG_PASSWORD}  # fmt: skip
    created = await gil.post(_url(space_a, "databases"), json=body)
    assert created.status_code == 201, created.text
    assert "secret" not in created.json()
    assert (await gil.post(_url(space_b, "databases"), json=body)).status_code == 403
    secret = await _secret_row(app, "db_connections", created.json()["id"])
    assert (secret["space_id"], secret["owner_id"], secret["category"]) == (
        space_a,
        None,
        "postgres",
    )

    seen = (await _listed(dan, space_a))["databases"]
    assert [(c["slug"], c["engine"], c["params"]) for c in seen] == [("base-a", "postgres", {})]
    url = _url(space_a, "databases", created.json()["id"])
    tested = await dan.post(f"{url}/test")
    assert (tested.status_code, tested.json()["last_status"]) == (200, "valid")
    for attempt in (dan.put(url, json={"label": "X", "params": PG_PARAMS}), dan.delete(url)):
        assert (await attempt).status_code == 403
    assert (await eve.post(f"{url}/test")).status_code == 403
    assert (await _listed(eve, space_b))["databases"] == []
    assert "base-a" not in (await admin.get("/api/db-connections")).text

    # Le gestionnaire relit les paramètres en clair ; une autre cible exige le secret.
    managed = (await _listed(gil, space_a))["databases"][0]
    assert managed["params"]["host"] == PG_PARAMS["host"]
    moved = await gil.put(url, json={"label": "Base A", "params": {**PG_PARAMS, "port": "5433"}})
    assert moved.json()["error_args"]["fields"] == ["secret_required_new_address"]
    renamed = await gil.put(url, json={"label": "Base renommée", "params": PG_PARAMS})
    assert (renamed.status_code, renamed.json()["label"]) == (200, "Base renommée")

    assert (await gil.delete(url)).status_code == 204
    left = await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = $1", secret["slug"])
    assert left == 0


async def test_connexion_salesforce_de_l_espace(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
    join: Join,  # noqa: F811
    org: FakeOrg,  # noqa: F811
) -> None:
    space_a = await _space(app, "alpha")
    dan = await _declarer(app, join, "dan@example.org", space_a)
    params = {"domain": DOMAIN, "client_id": CLIENT_ID, "mode": MODE_CLIENT}
    body = {"label": "Org", "slug": "org-a", "engine": "salesforce", "params": params,
            "secret": CLIENT_SECRET}  # fmt: skip
    created = await admin.post(_url(space_a, "databases"), json=body)
    assert created.status_code == 201, created.text
    assert created.json()["details"]["org_id"] == ORG_ID
    assert CLIENT_SECRET not in created.text
    assert {r.url.host for r in org.requests} == {org.host}

    # La connexion utilisateur porte l'accès d'une personne : pas une connexion d'espace.
    user_mode = await admin.post(
        _url(space_a, "databases"),
        json={**body, "slug": "org-user", "params": {**params, "mode": MODE_USER}},
    )
    assert user_mode.status_code == 400, user_mode.text
    assert user_mode.json()["error_args"]["fields"] == ["sf_user_mode_not_in_space"]

    url = _url(space_a, "databases", created.json()["id"])
    org.requests.clear()
    tested = await dan.post(f"{url}/test")
    assert (tested.status_code, tested.json()["last_status"]) == (200, "valid")
    assert {r.url.host for r in org.requests} == {org.host}
    assert (await dan.delete(url)).status_code == 403
    secret = await _secret_row(app, "db_connections", created.json()["id"])
    assert (await admin.delete(url)).status_code == 204
    left = await db_fetchval(app, "SELECT count(*) FROM secrets WHERE slug = $1", secret["slug"])
    assert left == 0


async def test_connexion_dbt_cloud_de_l_espace(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
    join: Join,  # noqa: F811
    account: FakeDbtAccount,  # noqa: F811
) -> None:
    """Ticket 6bddc167 : un compte dbt Cloud est une connexion de base de l'espace, son
    jeton saisi une fois, et changer l'une de ses deux adresses exige de le saisir de
    nouveau."""
    space_a = await _space(app, "alpha")
    dan = await _declarer(app, join, "dan@example.org", space_a)
    params = {
        "account_id": DBT_ACCOUNT_ID,
        "access_url": DBT_ACCESS_URL,
        "discovery_url": DBT_DISCOVERY_URL,
    }
    body = {"label": "dbt", "slug": "dbt-a", "engine": "dbt-cloud", "params": params,
            "secret": DBT_TOKEN}  # fmt: skip
    created = await admin.post(_url(space_a, "databases"), json=body)
    assert created.status_code == 201, created.text
    assert created.json()["details"]["account_id"] == DBT_ACCOUNT_ID
    assert DBT_TOKEN not in created.text
    secret = await _secret_row(app, "db_connections", created.json()["id"])
    assert secret["category"] == "dbt-cloud"

    url = _url(space_a, "databases", created.json()["id"])
    tested = await dan.post(f"{url}/test")
    assert (tested.status_code, tested.json()["last_status"]) == (200, "valid")
    elsewhere = {**params, "discovery_url": "https://autre.metadata.us1.dbt.com/graphql"}
    moved = await admin.put(url, json={"label": "dbt", "params": elsewhere})
    assert moved.json()["error_args"]["fields"] == ["secret_required_new_address"]
    assert (await admin.delete(url)).status_code == 204


# --- Snowflake : le fichier de clé privée, ouvert au serveur ------------------------------


async def test_base_snowflake_de_l_espace_par_fichier_de_cle(
    app: FastAPI,
    admin: AsyncClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[str] = []

    async def verify(self: SnowflakeEngine, params: dict[str, str], secret: str) -> DbIdentity:
        received.append(secret)
        return DbIdentity(username="ROBOT", server_version="9.0")

    monkeypatch.setattr(SnowflakeEngine, "verify", verify)
    space = await _space(app, "alpha")
    body = {
        "label": "Entrepôt",
        "slug": "entrepot",
        "engine": "snowflake",
        "params": {"account": "acme-test", "username": "robot"},
        "key_file": _encrypted_key(b"phrase-secrete"),
        "passphrase": "phrase-secrete",
    }
    created = await admin.post(_url(space, "databases"), json=body)
    assert created.status_code == 201, created.text
    # C'est la clé ouverte qui est vérifiée puis rangée ; la phrase de passe, nulle part.
    secret = await _secret_row(app, "db_connections", created.json()["id"])
    opened = app.state.crypto.decrypt(bytes(secret["value_encrypted"])).reveal()
    assert received == [opened]
    assert "BEGIN PRIVATE KEY" in opened and "ENCRYPTED" not in opened
    assert "phrase-secrete" not in opened and "phrase-secrete" not in created.text

    wrong = await admin.post(
        _url(space, "databases"), json={**body, "slug": "autre", "passphrase": "la-mauvaise"}
    )
    assert (wrong.status_code, wrong.json()["error"]) == (400, "db_key_rejected")
    assert len(received) == 1
