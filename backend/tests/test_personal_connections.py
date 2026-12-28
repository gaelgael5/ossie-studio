"""Une connexion personnelle est déclarée dans un espace ; les administrateurs globaux la
gèrent (epic deaa6d1c, ticket 88bc0595).

Décisions de Gael (24/12/2026) : une connexion personnelle a un propriétaire ET l'espace où
il l'a déclarée. Elle est visible de son propriétaire et des administrateurs globaux, de
personne d'autre (pas même d'un administrateur de l'espace). Le slug est unique dans
l'espace, toutes connexions confondues. Les lectures « connexions d'espace » l'ignorent.
Chaque règle vaut pour les forges et pour les bases : les tests passent par les deux.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.connections.space_connections import (
    db_space_connection_by_slug,
    db_space_db_connection_by_slug,
    serves_space,
)
from ossie_studio.crypto import SecretValue
from ossie_studio.models import Connection, DbConnection
from ossie_studio.secretstore.service import resolve_secret_value
from ossie_studio.sources.connection_use import NOT_IN_SPACE, space_database, space_forge
from ossie_studio.sources.source_error import SourceError
from tests.conftest import db_fetchrow, db_fetchval
from tests.space_connection_helpers import add_space_database, add_space_forge, insert_bare_space
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD
from tests.test_secret_owner import Join, _recording_github, admin, join  # noqa: F401

CAPS = ["connections:read", "connections:write"]
FORBIDDEN = {"error": "connection_space_forbidden", "error_args": {}}


@dataclass(frozen=True)
class Kind:
    """Une sorte de connexion : forge ou base, avec ses routes et ses codes."""

    name: str
    base: str
    table: str
    not_found: str
    slug_taken: str
    category: str
    value: str
    space_route: str

    def body(self, label: str, slug: str, secret: str, space_id: object) -> dict[str, Any]:
        if self.name == "forge":
            return {"label": label, "slug": slug, "forge": "github", "url": "https://github.com",
                    "secret_slug": secret, "space_id": str(space_id)}  # fmt: skip
        return {"label": label, "slug": slug, "engine": "postgres", "params": PG_PARAMS,
                "secret_slug": secret, "space_id": str(space_id)}  # fmt: skip

    def space_body(self, label: str, slug: str) -> dict[str, Any]:
        if self.name == "forge":
            return {"label": label, "slug": slug, "forge": "github", "url": "https://github.com",
                    "secret": self.value}  # fmt: skip
        return {"label": label, "slug": slug, "engine": "postgres", "params": PG_PARAMS,
                "secret": self.value}  # fmt: skip

    def replace_body(self) -> dict[str, str]:
        return {"value": self.value} if self.name == "forge" else {"secret": self.value}


FORGE = Kind(
    "forge", "/api/connections", "connections", "connection_not_found",
    "connection_slug_taken", "github", "jeton-forge-neuf-4242", "forges",
)  # fmt: skip
DATABASE = Kind(
    "database", "/api/db-connections", "db_connections", "db_connection_not_found",
    "db_connection_slug_taken", "postgres", PG_PASSWORD, "databases",
)  # fmt: skip
KINDS = pytest.mark.parametrize("kind", [FORGE, DATABASE], ids=["forge", "base"])


@dataclass
class Stage:
    app: FastAPI
    admin: AsyncClient
    join: Join
    a: uuid.UUID
    b: uuid.UUID

    async def grant(self, email: str, space_id: uuid.UUID, right: str = "spaces:admin") -> None:
        async with self.app.state.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO space_user_rights (space_id, user_id, right_key) "
                "SELECT $1, id, $3 FROM users WHERE email = $2",
                space_id,
                email,
                right,
            )

    async def person(self, email: str, *, admin_of: uuid.UUID | None = None) -> AsyncClient:
        http = await self.join(email, CAPS)
        if admin_of is not None:
            await self.grant(email, admin_of)
        return http


@pytest.fixture
async def stage(admin: AsyncClient, app: FastAPI, join: Join) -> Stage:  # noqa: F811
    _recording_github(app)
    async with app.state.pool.acquire() as conn:
        a = await insert_bare_space(conn, "Librairie")
        b = await insert_bare_space(conn, "Boutique")
    return Stage(app, admin, join, a, b)


async def _secret(http: AsyncClient, kind: Kind, slug: str) -> str:
    made = await http.post(
        "/api/me/secrets",
        json={"slug": slug, "label": "Jeton", "category": kind.category, "value": kind.value},
    )
    assert made.status_code == 201, made.text
    return slug


async def _declare(
    http: AsyncClient, kind: Kind, space_id: object, *, slug: str, label: str = ""
) -> Any:
    secret = await _secret(http, kind, f"{slug}-{uuid.uuid4().hex[:6]}")
    return await http.post(kind.base, json=kind.body(label or slug, slug, secret, space_id))


async def _mine(http: AsyncClient, kind: Kind, space_id: object, slug: str) -> str:
    created = await _declare(http, kind, space_id, slug=slug)
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def _listed(http: AsyncClient, kind: Kind) -> dict[str, Any]:
    answer = await http.get(kind.base)
    assert answer.status_code == 200, answer.text
    return {c["slug"]: c for c in answer.json()["connections"]}


def _no_value(shown: Any, kind: Kind) -> None:
    """La valeur du secret n'apparaît nulle part dans la réponse. Le mot de passe de la
    base de test est aussi le nom de son utilisateur : l'identité est écartée."""

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k != "identity"}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node

    assert kind.value not in json.dumps(strip(shown))


async def _count(app: FastAPI, kind: Kind) -> int:
    return int(await db_fetchval(app, f"SELECT count(*) FROM {kind.table}") or 0)  # noqa: S608


# --- Critères 1 et 2 : déclarée dans un espace où l'on a les droits ----------------------


@KINDS
async def test_une_connexion_personnelle_porte_son_proprietaire_et_son_espace(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _mine(ana, kind, stage.a, "perso")
    row = await db_fetchrow(
        stage.app,
        f"SELECT u.email, c.space_id FROM {kind.table} c "  # noqa: S608
        "JOIN users u ON u.id = c.owner_id WHERE c.id = $1",
        uuid.UUID(connection_id),
    )
    assert row is not None
    assert (row["email"], row["space_id"]) == ("ana@example.org", stage.a)
    shown = (await _listed(ana, kind))["perso"]
    assert (shown["owner"], shown["space_id"], shown["space_name"]) == (
        "me", str(stage.a), "Librairie"
    )  # fmt: skip
    assert shown["needs_space"] is False


@KINDS
async def test_declarer_sources_dans_l_espace_suffit(stage: Stage, kind: Kind) -> None:
    """`sources:declare` sur l'espace ouvre la déclaration, comme `spaces:admin`."""
    bob = await stage.join("bob@example.org", [*CAPS, "sources:declare"])
    assert (await _declare(bob, kind, stage.b, slug="bob")).status_code == 201


@KINDS
async def test_espace_sans_droits_inconnu_ou_absent_refuse_pareil_sans_rien_ecrire(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    before = await _count(stage.app, kind)
    for space in (stage.b, uuid.uuid4(), "", "pas-un-espace"):
        refused = await _declare(ana, kind, space, slug="perso")
        assert (refused.status_code, refused.json()) == (403, FORBIDDEN), space
    assert await _count(stage.app, kind) == before


# --- Critère 3 et premier critère d'acceptation : invisible pour les autres --------------


async def _attempts(http: AsyncClient, kind: Kind, connection_id: str) -> list[Any]:
    url = f"{kind.base}/{connection_id}"
    calls = [
        http.post(f"{url}/test"),
        http.delete(url),
        http.post(f"{url}/secret", json=kind.replace_body()),
        http.post(f"{url}/space", json={"space_id": str(uuid.uuid4())}),
        http.get(f"{url}/spaces"),
    ]
    if kind is FORGE:
        calls += [
            http.put(url, json={"label": "X", "url": "https://github.com", "secret_slug": "x"}),
            http.get(f"{url}/repositories"),
            http.get(f"{url}/branches", params={"repo": "acme/catalogue"}),
        ]
    else:
        calls.append(http.get(f"{url}/schemas"))
    return [await call for call in calls]


@KINDS
async def test_un_administrateur_de_l_espace_ne_voit_pas_la_connexion_d_un_autre(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    bob = await stage.person("bob@example.org", admin_of=stage.a)
    connection_id = await _mine(ana, kind, stage.a, "perso")

    assert "perso" not in await _listed(bob, kind)
    unknown = [(r.status_code, r.json()) for r in await _attempts(bob, kind, str(uuid.uuid4()))]
    seen = [(r.status_code, r.json()) for r in await _attempts(bob, kind, connection_id)]
    # Exactement comme une connexion inconnue : même statut, même corps.
    assert seen == unknown
    assert {status for status, _ in seen} == {404}
    assert await db_fetchval(
        stage.app, f"SELECT count(*) FROM {kind.table} WHERE id = $1", uuid.UUID(connection_id)  # noqa: S608
    ) == 1  # fmt: skip


# --- Critère 4 et deuxième critère d'acceptation : l'administrateur global la gère ------


@KINDS
async def test_l_administrateur_global_voit_teste_et_remplace_le_jeton_sans_le_voir(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _mine(ana, kind, stage.a, "perso")
    before = await db_fetchrow(
        stage.app, f"SELECT secret_slug FROM {kind.table} WHERE id = $1",  # noqa: S608
        uuid.UUID(connection_id),
    )  # fmt: skip
    assert before is not None

    shown = (await _listed(stage.admin, kind))["perso"]
    assert (shown["owner"], shown["owner_label"], shown["space_name"]) == (
        "person", "ana@example.org", "Librairie"
    )  # fmt: skip
    assert shown["owner_id"] is not None
    url = f"{kind.base}/{connection_id}"
    assert (await stage.admin.post(f"{url}/test")).status_code == 200

    replaced = await stage.admin.post(f"{url}/secret", json=kind.replace_body())
    assert replaced.status_code == 200, replaced.text
    _no_value(replaced.json(), kind)
    after = await db_fetchrow(
        stage.app,
        f"SELECT c.secret_slug, u.email FROM {kind.table} c "  # noqa: S608
        "JOIN secrets s ON s.slug = c.secret_slug JOIN users u ON u.id = s.owner_id "
        "WHERE c.id = $1",
        uuid.UUID(connection_id),
    )
    assert after is not None
    # Un nouveau secret, à Ana : l'ancien, qu'elle peut citer ailleurs, ne change pas.
    assert after["secret_slug"] != before["secret_slug"]
    assert after["email"] == "ana@example.org"
    async with stage.app.state.pool.acquire() as conn:
        value = await resolve_secret_value(conn, stage.app.state.crypto, after["secret_slug"])
    assert value.reveal() == kind.value
    # Aucune route ne rend la valeur : ni la liste, ni la réponse du test.
    _no_value((await stage.admin.get(kind.base)).json(), kind)
    _no_value((await ana.get(kind.base)).json(), kind)

    assert (await stage.admin.delete(url)).status_code == 204
    assert await db_fetchval(
        stage.app, f"SELECT count(*) FROM {kind.table} WHERE id = $1",  # noqa: S608
        uuid.UUID(connection_id),
    ) == 0  # fmt: skip


@KINDS
async def test_le_proprietaire_remplace_son_jeton(stage: Stage, kind: Kind) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _mine(ana, kind, stage.a, "perso")
    replaced = await ana.post(f"{kind.base}/{connection_id}/secret", json=kind.replace_body())
    assert replaced.status_code == 200, replaced.text
    _no_value(replaced.json(), kind)


@KINDS
async def test_l_administrateur_global_ne_se_sert_pas_du_jeton_d_un_autre(
    stage: Stage, kind: Kind
) -> None:
    """Gérer n'est pas se servir : il n'explore pas ce que lit la connexion d'Ana, et ne la
    copie pas dans un espace qu'il crée."""
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _mine(ana, kind, stage.a, "perso")
    url = f"{kind.base}/{connection_id}"
    explore = (
        await stage.admin.get(f"{url}/repositories")
        if kind is FORGE
        else await stage.admin.get(f"{url}/schemas")
    )
    assert (explore.status_code, explore.json()["error"]) == (404, kind.not_found)
    if kind is FORGE:
        created = await stage.admin.post(
            "/api/spaces",
            json={"name": "Copie", "connection_id": connection_id,
                  "repo_url": "https://github.com/acme/copie.git"},
        )  # fmt: skip
        assert created.status_code == 400, created.text
        assert created.json()["error_args"]["fields"] == ["connection_required"], created.text


async def test_l_administrateur_global_ne_choisit_pas_un_autre_secret_pour_ana(
    stage: Stage,
) -> None:
    """La modification par l'administrateur garde le secret en place : il ne range pas un
    secret de l'application dans la connexion d'Ana."""
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _mine(ana, FORGE, stage.a, "perso")
    made = await stage.admin.post(
        "/api/secrets",
        json={"slug": "gh-appli", "label": "Appli", "category": "github", "value": "x"},
    )
    assert made.status_code == 201, made.text
    url = f"{FORGE.base}/{connection_id}"
    refused = await stage.admin.put(
        url, json={"label": "Renommée", "url": "https://github.com", "secret_slug": "gh-appli"}
    )
    assert (refused.status_code, refused.json()["error"]) == (400, "connection_secret_invalid")
    current = await db_fetchval(
        stage.app, "SELECT secret_slug FROM connections WHERE id = $1", uuid.UUID(connection_id)
    )
    renamed = await stage.admin.put(
        url, json={"label": "Renommée", "url": "https://github.com", "secret_slug": current}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["label"] == "Renommée"


# --- Critère 5 : un slug unique dans l'espace, toutes connexions confondues --------------


@KINDS
async def test_slug_d_une_connexion_d_espace_refuse_pour_une_connexion_personnelle(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    if kind is FORGE:
        await add_space_forge(stage.app, stage.a, slug="commun")
    else:
        await add_space_database(
            stage.app, stage.a, slug="commun", engine="postgres", params=PG_PARAMS,
            secret=PG_PASSWORD,
        )  # fmt: skip
    before = await _count(stage.app, kind)
    refused = await _declare(ana, kind, stage.a, slug="commun")
    assert (refused.status_code, refused.json()["error"]) == (409, kind.slug_taken)
    assert await _count(stage.app, kind) == before
    # Dans un autre espace, le slug est libre.
    await stage.grant("ana@example.org", stage.b)
    assert (await _declare(ana, kind, stage.b, slug="commun")).status_code == 201


@KINDS
async def test_slug_d_une_connexion_personnelle_refuse_pour_une_connexion_d_espace(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    await _mine(ana, kind, stage.a, "perso")
    refused = await stage.admin.post(
        f"/api/spaces/{stage.a}/connections/{kind.space_route}",
        json=kind.space_body("Commune", "perso"),
    )
    assert (refused.status_code, refused.json()["error"]) == (409, kind.slug_taken)


@KINDS
async def test_deux_creations_simultanees_du_meme_slug_une_seule_passe(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    bob = await stage.person("bob@example.org", admin_of=stage.a)
    first = await _secret(ana, kind, "ana-jeton")
    second = await _secret(bob, kind, "bob-jeton")
    answers = await asyncio.gather(
        ana.post(kind.base, json=kind.body("Ana", "meme", first, stage.a)),
        bob.post(kind.base, json=kind.body("Bob", "meme", second, stage.a)),
    )
    assert sorted(a.status_code for a in answers) == [201, 409]
    refused = next(a for a in answers if a.status_code == 409)
    assert refused.json()["error"] == kind.slug_taken
    assert await db_fetchval(
        stage.app, f"SELECT count(*) FROM {kind.table} WHERE slug = 'meme'"  # noqa: S608
    ) == 1  # fmt: skip


async def test_l_index_unique_tient_le_slug_dans_l_espace(stage: Stage) -> None:
    """La base fait foi : même sans passer par l'API, deux connexions de l'espace (l'une
    d'espace, l'autre personnelle) ne prennent pas le même slug."""
    forge = await add_space_forge(stage.app, stage.a, slug="commun")
    async with stage.app.state.pool.acquire() as conn:
        owner = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
                "last_status, owner_id, space_id) VALUES ('x', 'commun', 'github', "
                "'https://github.com', $1, 'autre', 'valid', $2, $3)",
                forge.secret_slug,
                owner,
                stage.a,
            )


# --- Critère 6 : les lectures « connexions d'espace » ignorent les connexions perso ------


@KINDS
async def test_la_liste_des_connexions_de_l_espace_ne_contient_jamais_une_connexion_personnelle(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.join("ana@example.org", [*CAPS, "sources:declare"])
    await stage.grant("ana@example.org", stage.a)
    await _mine(ana, kind, stage.a, "perso")
    for http in (ana, stage.admin):
        listed = await http.get(f"/api/spaces/{stage.a}/connections")
        assert listed.status_code == 200, listed.text
        slugs = {c["slug"] for group in ("forges", "databases") for c in listed.json()[group]}
        assert "perso" not in slugs


@KINDS
async def test_une_connexion_personnelle_ne_sert_pas_comme_connexion_d_espace(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = uuid.UUID(await _mine(ana, kind, stage.a, "perso"))
    async with stage.app.state.pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT * FROM {kind.table} WHERE id = $1",  # noqa: S608
            connection_id,
        )
        found = Connection.from_row(row) if kind is FORGE else DbConnection.from_row(row)
        assert found.space_id == stage.a
        assert serves_space(found, stage.a) is False
        if kind is FORGE:
            assert await db_space_connection_by_slug(conn, stage.a, "perso") is None
            with pytest.raises(SourceError) as refused:
                await space_forge(conn, stage.a, "perso")
        else:
            assert await db_space_db_connection_by_slug(conn, stage.a, "perso") is None
            with pytest.raises(SourceError) as refused:
                await space_database(conn, stage.a, "perso", "postgres")
        assert refused.value.code == NOT_IN_SPACE
    # Ni sa fiche, ni son test, ni sa suppression par les routes de l'espace.
    route = f"/api/spaces/{stage.a}/connections/{kind.space_route}/{connection_id}"
    for answer in (
        await stage.admin.post(f"{route}/test"),
        await stage.admin.delete(route),
    ):
        assert (answer.status_code, answer.json()["error"]) == (404, kind.not_found)


async def test_la_connexion_de_depot_d_un_espace_n_est_jamais_une_connexion_personnelle(
    stage: Stage,
) -> None:
    """La base le garantit (migration 0156, après 0143) : même portant l'espace, une
    connexion personnelle n'est pas acceptée comme connexion de dépôt."""
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = uuid.UUID(await _mine(ana, FORGE, stage.a, "perso"))
    async with stage.app.state.pool.acquire() as conn:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await conn.execute(
                    "UPDATE git_spaces SET connection_id = $1 WHERE id = $2",
                    connection_id,
                    stage.a,
                )


# --- Critère 7 : une connexion d'avant, sans espace, se rattache une fois ----------------


async def _legacy(stage: Stage, kind: Kind, email: str, slug: str) -> uuid.UUID:
    """Une connexion personnelle d'avant le ticket : sans espace."""
    async with stage.app.state.pool.acquire() as conn:
        owner = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        secret = f"{slug}-ancien"
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted, owner_id) "
            "VALUES ($1, 'Ancien', $2, $3, $4)",
            secret,
            kind.category,
            stage.app.state.crypto.encrypt(SecretValue(kind.value)),
            owner,
        )
        if kind is FORGE:
            value: uuid.UUID = await conn.fetchval(
                "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
                "last_status, owner_id) VALUES ($1, $1, 'github', 'https://github.com', $2, "
                "'ana', 'valid', $3) RETURNING id",
                slug,
                secret,
                owner,
            )
        else:
            value = await conn.fetchval(
                "INSERT INTO db_connections (label, slug, engine, target, params, secret_slug, "
                "identity, server_version, last_status, owner_id) VALUES ($1, $1, 'postgres', "
                "'127.0.0.1', $2, $3, 'ossie', '', 'valid', $4) RETURNING id",
                slug,
                PG_PARAMS,
                secret,
                owner,
            )
    return value


@KINDS
async def test_une_connexion_sans_espace_est_a_rattacher_une_fois(stage: Stage, kind: Kind) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _legacy(stage, kind, "ana@example.org", "ancienne")
    shown = (await _listed(ana, kind))["ancienne"]
    assert (shown["needs_space"], shown["space_id"]) == (True, None)
    url = f"{kind.base}/{connection_id}"

    # Les espaces proposés : ceux où Ana a les droits de déclarer.
    offered = await ana.get(f"{url}/spaces")
    assert offered.status_code == 200, offered.text
    assert offered.json()["spaces"] == [{"id": str(stage.a), "name": "Librairie"}]
    refused = await ana.post(f"{url}/space", json={"space_id": str(stage.b)})
    assert (refused.status_code, refused.json()) == (403, FORBIDDEN)

    attached = await ana.post(f"{url}/space", json={"space_id": str(stage.a)})
    assert attached.status_code == 200, attached.text
    assert attached.json()["space_id"] == str(stage.a)
    assert (await _listed(ana, kind))["ancienne"]["needs_space"] is False
    # Une fois : l'espace choisi ne change plus.
    again = await ana.post(f"{url}/space", json={"space_id": str(stage.a)})
    assert (again.status_code, again.json()["error"]) == (409, "connection_space_already_set")
    assert (await ana.get(f"{url}/spaces")).json()["spaces"] == []


@KINDS
async def test_l_administrateur_global_rattache_parmi_les_espaces_du_proprietaire(
    stage: Stage, kind: Kind
) -> None:
    await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _legacy(stage, kind, "ana@example.org", "ancienne")
    url = f"{kind.base}/{connection_id}"
    # L'administrateur a tous les droits sur B, Ana n'en a aucun : B n'est pas proposé.
    offered = await stage.admin.get(f"{url}/spaces")
    assert offered.json()["spaces"] == [{"id": str(stage.a), "name": "Librairie"}]
    refused = await stage.admin.post(f"{url}/space", json={"space_id": str(stage.b)})
    assert (refused.status_code, refused.json()) == (403, FORBIDDEN)
    attached = await stage.admin.post(f"{url}/space", json={"space_id": str(stage.a)})
    assert attached.status_code == 200, attached.text


@KINDS
async def test_rattacher_sur_un_slug_pris_dans_l_espace_est_refuse(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    connection_id = await _legacy(stage, kind, "ana@example.org", "ancienne")
    if kind is FORGE:
        await add_space_forge(stage.app, stage.a, slug="ancienne")
    else:
        await add_space_database(
            stage.app, stage.a, slug="ancienne", engine="postgres", params=PG_PARAMS,
            secret=PG_PASSWORD,
        )  # fmt: skip
    refused = await ana.post(f"{kind.base}/{connection_id}/space", json={"space_id": str(stage.a)})
    assert (refused.status_code, refused.json()["error"]) == (409, kind.slug_taken)
    space = await db_fetchval(
        stage.app, f"SELECT space_id FROM {kind.table} WHERE id = $1", connection_id  # noqa: S608
    )  # fmt: skip
    assert space is None


# --- Retirer les droits ne supprime pas la connexion -------------------------------------


@KINDS
async def test_retirer_ses_droits_sur_l_espace_ne_supprime_pas_sa_connexion(
    stage: Stage, kind: Kind
) -> None:
    ana = await stage.person("ana@example.org", admin_of=stage.a)
    await stage.grant("gael@example.org", stage.a)  # un autre administrateur de l'espace
    await _mine(ana, kind, stage.a, "perso")
    async with stage.app.state.pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM space_user_rights WHERE user_id = "
            "(SELECT id FROM users WHERE email = 'ana@example.org')"
        )
    assert "perso" in await _listed(ana, kind)


# --- Critère 4 : une connexion citée par une source ne se supprime pas -------------------
# (éprouvé avec des sources publiées dans `test_connection_usage.py`)
