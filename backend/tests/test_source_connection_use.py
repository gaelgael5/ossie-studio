"""Une source ne cite qu'une connexion de son espace (epic 20eafba0, ticket d6c0e8f2).

Décision de Gael (17 et 18/12/2026) : une source de l'espace A ne cite qu'une connexion de
A — forge, base ou org Salesforce. Il n'y a plus d'exception « ce qui est publié fait foi ».
Depuis l'epic deaa6d1c (ticket 7ed258bb), une connexion de A est aussi la connexion
personnelle qu'une personne a déclarée dans A : son propriétaire la choisit, et elle ne sert
qu'avec l'empreinte des paramètres (`test_source_personal_connection.py`).

- à l'écriture (écran, agent, sauvegarde de brouillon restaurée) : une connexion d'un autre
  espace, ou celle d'une autre personne, est refusée par un code nommé ;
- à chaque usage (collecte, recherches dans le dépôt, surveillance) : la connexion est
  cherchée dans l'espace de la source avant de lire son secret, que le manifeste soit au
  brouillon ou publié, et pour tout le monde, administrateur global compris ;
- une source de A qui cite une connexion de A se collecte par quiconque collecte dans A ;
- une connexion personnelle ne se partage plus ; son propriétaire la teste et explore sa
  base comme avant.
"""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from ossie_studio.api import db_connections as db_connections_api
from ossie_studio.api import sources as sources_api
from ossie_studio.branch_watch.service import TargetError, resolve_target
from ossie_studio.branch_watch.store import KIND_SOURCE, db_save_settings
from ossie_studio.connections import service as connection_service
from ossie_studio.databases.base import DbTable
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.forges.registry import get_strategy
from ossie_studio.mcp_surface import document_reads
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.secretstore import service as secret_service
from ossie_studio.sources import connection_use, source_actions
from ossie_studio.sources.manifest import dump_manifest, manifest_from_mapping
from tests.conftest import db_fetchval
from tests.fake_forge import GOOD_TOKEN
from tests.mcp_helpers import call_tool
from tests.space_connection_helpers import add_space_database, add_space_forge, insert_space
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_collect_service import _make_bare_with
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD
from tests.test_secret_owner import Join, join  # noqa: F401 — fixture partagée

CAPS = [
    "spaces:read",
    "sources:read",
    "sources:declare",
    "sources:collect",
    "connections:read",
    "connections:write",
]
ALICE = "alice@example.org"
BOB = "bob@example.org"
GIT_PARAMS = {
    "repository": "octocat/r0",
    "branch": "main",
    "directories": ["src"],
    "parsers": ["jsonschema-demo"],
}
PG_SOURCE_PARAMS = {"database": "postgres", "schemas": ["public"]}
SEARCHES = ("openapi-search", "diagrams-search")


def _not_in_space(connection: str) -> tuple[int, dict[str, Any]]:
    return 400, {
        "error": "source_connection_not_in_space",
        "error_args": {"connection": connection},
    }


# --- La scène : l'espace A et sa forge, l'espace B et la sienne, Alice et la sienne ---------


class _Forge:
    """La forge vue par la collecte : note chaque dépôt demandé et fait lire un dépôt
    local (celui de la fausse forge n'existe pas). Le reste est la vraie stratégie."""

    def __init__(self, url: str) -> None:
        self._real = get_strategy("github")
        self._url = url
        self.cloned: list[str] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def git_clone_url(self, _base: str, repository: str) -> str:
        self.cloned.append(repository)
        return self._url

    def git_username(self) -> str:
        return "x"


@dataclass
class Stage:
    app: FastAPI
    space: ApiSpace
    other_space: uuid.UUID
    admin: AsyncClient
    bob: AsyncClient
    alice: AsyncClient
    forge: _Forge
    # Slug de chaque connexion (ou secret de base) dont la valeur a été lue pour une source.
    secrets_read: list[str] = field(default_factory=list)

    @property
    def sources(self) -> str:
        return f"{self.space.base}/sources"

    @property
    def everyone(self) -> list[AsyncClient]:
        """Alice, Bob, et l'administrateur global : la garde ne fait d'exception pour
        personne."""
        return [self.alice, self.bob, self.admin]

    def publish(self, slug: str, manifest: str) -> None:
        """Le manifeste est sur la branche publiée, par un commit poussé hors d'Ossie."""
        forge_edit(self.space, {f"sources/{slug}/manifest.yaml": manifest})

    async def draft(self, email: str, files: dict[str, str]) -> None:
        """Écrit des fichiers dans le brouillon d'une personne sans passer par un écran."""
        user_id = await db_fetchval(self.app, "SELECT id FROM users WHERE email = $1", email)
        assert isinstance(user_id, uuid.UUID)
        state = self.app.state
        workdir = DraftWorkdir(
            state.workdir_manager,
            state.draft_views,
            state.pool,
            user_id,
            uuid.UUID(self.space.branch_id),
        )

        def write(root: Path) -> None:
            for rel, text in files.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")

        await workdir.commit_to_branch(
            uuid.UUID(self.space.space_id),
            "work/principale",
            self.space.url,
            "x",
            None,
            "a",
            "a",
            "écrit",
            write,
        )

    async def listed(self, http: AsyncClient) -> dict[str, Any]:
        answer = await http.get(self.sources)
        assert answer.status_code == 200, answer.text
        return {s["slug"]: s for s in answer.json()["sources"]}


async def _personal_forge(http: AsyncClient, slug: str, space_id: object) -> str:
    """Un secret personnel puis une connexion GitHub personnelle, déclarée dans l'espace
    `space_id` (ticket 88bc0595) ; rend son id."""
    secret = await http.post(
        "/api/me/secrets",
        json={"slug": f"{slug}-jeton", "label": "Jeton", "category": "github", "value": GOOD_TOKEN},
    )
    assert secret.status_code == 201, secret.text
    created = await http.post(
        "/api/connections",
        json={"label": slug, "slug": slug, "forge": "github", "url": "https://github.com",
              "secret_slug": f"{slug}-jeton", "space_id": str(space_id)},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def _personal_pg(http: AsyncClient, slug: str, space_id: object) -> str:
    secret = await http.post(
        "/api/me/secrets",
        json={"slug": slug, "label": "Mot de passe", "category": "postgres", "value": PG_PASSWORD},
    )
    assert secret.status_code == 201, secret.text
    created = await http.post(
        "/api/db-connections",
        json={"label": slug, "slug": slug, "engine": "postgres", "params": PG_PARAMS,
              "secret_slug": slug, "space_id": str(space_id)},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def _other_space(app: FastAPI) -> uuid.UUID:
    """L'espace B (rangé directement : seul son identifiant compte ici)."""
    async with app.state.pool.acquire() as conn:
        value = await insert_space(
            conn,
            name="espace-b",
            like=await conn.fetchval("SELECT connection_id FROM git_spaces LIMIT 1"),
            repo_url="https://github.com/acme/b",
        )
    assert isinstance(value, uuid.UUID)
    return value


@pytest.fixture
async def stage(
    client: AsyncClient,
    app: FastAPI,
    tmp_path: Path,
    join: Join,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Stage:
    space = await make_api_space(client, app, tmp_path)
    other = await _other_space(app)
    # Un autre compte que la forge « github » que chaque espace a déjà (la connexion de son
    # dépôt, ticket fd8c350e) : une forge ne se déclare qu'une fois par compte dans un espace.
    await add_space_forge(app, space.space_id, slug="forge-a", label="Forge A", identity="robot")
    await add_space_forge(app, other, slug="forge-b", label="Forge B", identity="robot")
    bob = await join(BOB, CAPS)
    alice = await join(ALICE, CAPS)
    await _personal_forge(alice, "alice-gh", space.space_id)
    url, _work = _make_bare_with(
        tmp_path,
        "depot-local",
        {
            "src/a.schema.json": '{"$id": "a.schema.json", "type": "object"}',
            "src/b.schema.json": '{"$id": "b.schema.json", "type": "object"}',
        },
    )
    forge = _Forge(url)
    out = Stage(app, space, other, client, bob, alice, forge)

    def spied(real: Callable[..., Awaitable[Any]], slug_of: Callable[[Any], str]) -> Any:
        async def spy(conn: Any, crypto: Any, target: Any, **kwargs: Any) -> Any:
            out.secrets_read.append(slug_of(target))
            return await real(conn, crypto, target, **kwargs)

        return spy

    token = spied(connection_service.resolve_connection_token, lambda connection: connection.slug)
    for module in (source_actions, sources_api):
        monkeypatch.setattr(module, "get_strategy", lambda _forge: forge)
        monkeypatch.setattr(module, "resolve_connection_token", token)
    monkeypatch.setattr(
        source_actions,
        "resolve_secret_value",
        spied(secret_service.resolve_secret_value, lambda slug: f"secret:{slug}"),
    )
    return out


def _git(slug: str, connection: str, *, label: str = "Dépôt", **params: object) -> str:
    return dump_manifest(
        manifest_from_mapping(
            {
                "version": 2,
                "slug": slug,
                "label": label,
                "type": "git",
                "connection": connection,
                "parameters": {**GIT_PARAMS, **params},
            }
        )
    )


def _pg(slug: str, connection: str, engine: str = "postgres") -> str:
    return dump_manifest(
        manifest_from_mapping(
            {
                "version": 2,
                "slug": slug,
                "label": "Base",
                "type": engine,
                "connection": connection,
                "parameters": PG_SOURCE_PARAMS,
            }
        )
    )


def _body(connection: str, *, label: str = "Dépôt", **params: object) -> dict[str, object]:
    return {"label": label, "connection": connection, "parameters": {**GIT_PARAMS, **params}}


def _answer(response: Response) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = response.json()
    return response.status_code, body


# --- Critères 1 et 5 : une connexion de l'espace ------------------------------------------


async def test_declarer_avec_une_connexion_de_l_espace_puis_collecter(stage: Stage) -> None:
    declared = await stage.alice.post(
        stage.sources, json={"slug": "depot", "type": "git", **_body("forge-a")}
    )
    assert declared.status_code == 201, declared.text
    assert declared.json()["connection"]["slug"] == "forge-a"
    collected = await stage.alice.post(f"{stage.sources}/depot/collect")
    assert collected.status_code == 200, collected.text
    assert collected.json()["added"] == 2
    assert stage.forge.cloned == ["octocat/r0"]
    # Seul le jeton de la forge de l'espace a été lu (sonde de branche, puis collecte).
    assert stage.secrets_read and set(stage.secrets_read) == {"forge-a"}
    # Les recherches dans le dépôt et la surveillance passent aussi.
    for search in SEARCHES:
        assert (await stage.alice.post(f"{stage.sources}/depot/{search}")).status_code == 200
    watched = await stage.alice.put(
        f"{stage.sources}/depot/watch", json={"enabled": False, "interval_minutes": 60}
    )
    assert watched.status_code == 200, watched.text


async def test_une_source_publiee_de_l_espace_se_collecte_par_qui_collecte_dans_l_espace(
    stage: Stage,
) -> None:
    stage.publish("depot", _git("depot", "forge-a"))
    for person in (stage.bob, stage.alice):
        collected = await person.post(f"{stage.sources}/depot/collect", params={"force": True})
        assert collected.status_code == 200, collected.text
    assert stage.forge.cloned == ["octocat/r0", "octocat/r0"]
    listed = (await stage.listed(stage.bob))["depot"]["connection"]
    assert (listed["slug"], listed["kind"], listed["label"]) == ("forge-a", "forge", "Forge A")


# --- Critère 2 : sa connexion personnelle, ou celle d'un autre espace, à l'écriture --------


async def test_la_connexion_d_un_autre_espace_ou_d_une_autre_personne_est_refusee_a_l_ecriture(
    stage: Stage,
) -> None:
    for connection in ("forge-b", "inconnue"):
        declared = await stage.alice.post(
            stage.sources, json={"slug": "depot", "type": "git", **_body(connection)}
        )
        assert _answer(declared) == _not_in_space(connection)
    # La connexion personnelle d'Alice n'est pas une connexion de l'espace pour Bob.
    bob = await stage.bob.post(
        stage.sources, json={"slug": "depot", "type": "git", **_body("alice-gh")}
    )
    assert _answer(bob) == _not_in_space("alice-gh")
    # Une source de l'espace ne passe pas non plus à une autre connexion en modification.
    stage.publish("depot", _git("depot", "forge-a"))
    for person, connection in ((stage.alice, "forge-b"), (stage.bob, "alice-gh")):
        moved = await person.put(f"{stage.sources}/depot", json=_body(connection))
        assert _answer(moved) == _not_in_space(connection)
    # Refusé avant la sonde de branche : aucun jeton n'a été lu.
    assert stage.secrets_read == []


async def test_base_d_une_autre_personne_refusee_base_de_l_espace_acceptee(stage: Stage) -> None:
    await _personal_pg(stage.alice, "pg-alice", stage.space.space_id)
    await add_space_database(
        stage.app, stage.space.space_id, slug="pg-a", engine="postgres", params=PG_PARAMS,
        secret=PG_PASSWORD,
    )  # fmt: skip
    body = {"slug": "erp", "type": "postgres", "label": "ERP", "parameters": PG_SOURCE_PARAMS}
    refused = await stage.bob.post(stage.sources, json={**body, "connection": "pg-alice"})
    assert _answer(refused) == _not_in_space("pg-alice")
    # Une forge de l'espace n'est pas une base : même refus.
    wrong = await stage.alice.post(stage.sources, json={**body, "connection": "forge-a"})
    assert _answer(wrong) == _not_in_space("forge-a")
    accepted = await stage.alice.post(stage.sources, json={**body, "connection": "pg-a"})
    assert accepted.status_code == 201, accepted.text
    assert stage.secrets_read == []


# --- Critère 3 : restaurer une sauvegarde de brouillon ------------------------------------


def _archive(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        objects = [{"path": path, "state": "created", "base_blob": None} for path in files]
        archive.writestr(
            "brouillon.json", json.dumps({"format": 1, "files_dir": "fichiers", "objects": objects})
        )
        for path, text in files.items():
            archive.writestr(f"fichiers/{path}", text)
    return out.getvalue()


async def _restore(stage: Stage, http: AsyncClient, files: dict[str, str]) -> Response:
    upload = {"file": ("sauvegarde.zip", _archive(files), "application/zip")}
    return await http.post(f"{stage.space.base}/draft/archive", files=upload)


async def _draft_count(stage: Stage, http: AsyncClient) -> int:
    return int((await http.get(f"{stage.space.base}/draft")).json()["count"])


async def test_restaurer_un_manifeste_qui_cite_une_connexion_hors_de_l_espace_est_refuse(
    stage: Stage,
) -> None:
    for connection in ("forge-b", "pas-encore"):
        path = "sources/vol/manifest.yaml"
        # Le document qui l'accompagne, lui, est permis : l'archive est refusée en entier.
        files = {"sources/vol/documents/lisez-moi.md": "x", path: _git("vol", connection)}
        for person in (stage.alice, stage.admin):
            refused = await _restore(stage, person, files)
            assert _answer(refused) == (
                400,
                {"error": "draft_restore_connection", "error_args": {"path": path, "count": 1}},
            ), connection
    assert await _draft_count(stage, stage.alice) == 0  # rien n'a été restauré
    restored = await _restore(
        stage, stage.alice, {"sources/mienne/manifest.yaml": _git("mienne", "forge-a")}
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["restored"] == ["sources/mienne/manifest.yaml"]


# --- Critère 4 : à l'usage, pour tout le monde, publié ou non -----------------------------


def _print_mismatch(connection: str) -> tuple[int, dict[str, Any]]:
    return 409, {
        "error": "source_connection_print_mismatch",
        "error_args": {"connection": connection, "owner": ALICE},
    }


async def test_publie_avec_une_connexion_hors_de_l_espace_rien_n_est_lu(stage: Stage) -> None:
    stage.publish("vol", _git("vol", "forge-b", repository="acme/prive"))
    # Poussée hors d'Ossie, la source qui cite la connexion personnelle d'Alice n'a pas
    # d'empreinte : refusée de même, avant de lire le jeton (ticket 7ed258bb).
    stage.publish("perso", _git("perso", "alice-gh", repository="alice/prive"))
    for slug, connection, refusal in (
        ("vol", "forge-b", _not_in_space("forge-b")),
        ("perso", "alice-gh", _print_mismatch("alice-gh")),
    ):
        for person in stage.everyone:
            collected = await person.post(f"{stage.sources}/{slug}/collect")
            assert _answer(collected) == refusal, slug
            for search in SEARCHES:
                searched = await person.post(f"{stage.sources}/{slug}/{search}")
                assert _answer(searched) == refusal, (slug, search)
            # La surveillance ne suit qu'une connexion d'espace.
            watched = await person.put(
                f"{stage.sources}/{slug}/watch", json={"enabled": True, "interval_minutes": 60}
            )
            assert _answer(watched) == _not_in_space(connection), slug
    # La liste le dit : la connexion n'est pas une connexion de l'espace.
    listed = (await stage.listed(stage.admin))["vol"]["connection"]
    assert listed == {"slug": "forge-b", "kind": "missing"}
    # Ni secret lu, ni dépôt demandé à la forge, ni flux enregistré pour le travailleur.
    assert stage.secrets_read == []
    assert stage.forge.cloned == []
    assert await db_fetchval(stage.app, "SELECT count(*) FROM branch_watches") == 0


async def test_un_brouillon_avec_une_connexion_hors_de_l_espace_ne_lit_rien(
    stage: Stage,
) -> None:
    stage.publish("depot", _git("depot", "forge-a"))
    await stage.draft(
        ALICE,
        {
            "sources/depot/manifest.yaml": _git("depot", "forge-b"),
            "sources/base/manifest.yaml": _pg("base", "pg-ailleurs"),
            "sources/perso/manifest.yaml": _git("perso", "alice-gh"),
        },
    )
    perso = await stage.alice.post(f"{stage.sources}/perso/collect")
    assert _answer(perso) == _print_mismatch("alice-gh")
    assert _answer(await stage.alice.post(f"{stage.sources}/depot/collect")) == _not_in_space(
        "forge-b"
    )
    assert _answer(await stage.alice.post(f"{stage.sources}/base/collect")) == _not_in_space(
        "pg-ailleurs"
    )
    assert stage.secrets_read == []
    assert stage.forge.cloned == []


async def _watch(stage: Stage, connection_slug: str) -> Any:
    async with stage.app.state.pool.acquire() as conn:
        return await db_save_settings(
            conn,
            space_id=uuid.UUID(stage.space.space_id),
            kind=KIND_SOURCE,
            source_slug="depot",
            label="Dépôt",
            enabled=True,
            interval_minutes=60,
            connection_slug=connection_slug,
            repository="octocat/r0",
            branch="main",
            next_check_at=None,
        )


async def test_la_surveillance_ne_suit_qu_une_forge_de_l_espace(stage: Stage) -> None:
    """Un flux enregistré avant la règle (ou par une autre voie) avec une connexion qui
    n'est pas de l'espace : le travailleur ne lit pas son jeton."""
    for outside in ("forge-b", "alice-gh"):
        watch = await _watch(stage, outside)
        async with stage.app.state.pool.acquire() as conn:
            with pytest.raises(TargetError) as refused:
                await resolve_target(conn, watch)
        assert refused.value.code == "watch_connection_not_in_space"
    watch = await _watch(stage, "forge-a")
    async with stage.app.state.pool.acquire() as conn:
        target = await resolve_target(conn, watch)
        secret = await conn.fetchval(
            "SELECT secret_slug FROM connections WHERE slug = 'forge-a' AND space_id = $1",
            uuid.UUID(stage.space.space_id),
        )
    assert target.secret_slug == secret


# --- Le formulaire d'une source : ce que lit une connexion de l'espace --------------------


async def test_le_formulaire_lit_les_depots_et_les_schemas_des_connexions_de_l_espace(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    connections = f"/api/spaces/{stage.space.space_id}/connections"
    listed = (await stage.alice.get(connections)).json()
    forge_a = next(f["id"] for f in listed["forges"] if f["slug"] == "forge-a")
    repos = await stage.alice.get(f"{connections}/forges/{forge_a}/repositories")
    assert repos.status_code == 200, repos.text
    branches = await stage.alice.get(
        f"{connections}/forges/{forge_a}/branches", params={"repo": "octocat/r0"}
    )
    assert branches.status_code == 200, branches.text
    assert "main" in branches.json()["branches"]
    # La forge de B, demandée par le chemin de A : inconnue.
    forge_b = await db_fetchval(stage.app, "SELECT id FROM connections WHERE slug = 'forge-b'")
    assert (
        await stage.alice.get(f"{connections}/forges/{forge_b}/repositories")
    ).status_code == 404

    async def structure(*_args: Any) -> list[DbTable]:
        return [DbTable("ventes", "commandes"), DbTable("pg_catalog", "x")]

    monkeypatch.setattr(db_connections_api, "saved_structure", structure)
    pg_a = await add_space_database(
        stage.app, stage.space.space_id, slug="pg-a", engine="postgres", params=PG_PARAMS,
        secret=PG_PASSWORD,
    )  # fmt: skip
    schemas = await stage.alice.get(
        f"{connections}/databases/{pg_a.id}/schemas", params={"database": "postgres"}
    )
    assert schemas.status_code == 200, schemas.text
    assert schemas.json() == {"schemas": [{"name": "ventes", "tables": 1}]}


# --- Critères 6 et 7 : plus de partage ; le propriétaire garde la main --------------------


async def test_une_connexion_personnelle_ne_se_partage_plus(stage: Stage) -> None:
    alice_gh = await db_fetchval(stage.app, "SELECT id FROM connections WHERE slug = 'alice-gh'")
    pg = await _personal_pg(stage.alice, "pg-alice", stage.space.space_id)
    for route in (f"/api/connections/{alice_gh}/shared", f"/api/db-connections/{pg}/shared"):
        assert (await stage.alice.put(route, json={"shared": True})).status_code == 404
    forges = (await stage.alice.get("/api/connections")).json()["connections"]
    mine = next(c for c in forges if c["slug"] == "alice-gh")
    assert "shared" not in mine and "used_by_sources" not in mine
    assert mine["owner"] == "me"
    bases = (await stage.alice.get("/api/db-connections")).json()["connections"]
    assert all("shared" not in c and "used_by_sources" not in c for c in bases)
    # Bob ne voit pas la connexion d'Alice : rien ne la lui ouvre.
    seen = (await stage.bob.get("/api/connections")).json()["connections"]
    assert all(c["slug"] != "alice-gh" for c in seen)
    columns = await db_fetchval(
        stage.app,
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name IN ('connections', 'db_connections') AND column_name = 'shared'",
    )
    assert columns == 0


async def test_le_proprietaire_teste_sa_connexion_et_explore_sa_base(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice_gh = await db_fetchval(stage.app, "SELECT id FROM connections WHERE slug = 'alice-gh'")
    tested = await stage.alice.post(f"/api/connections/{alice_gh}/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["last_status"] == "valid"

    async def structure(*_args: Any) -> list[DbTable]:
        return [DbTable("public", "clients")]

    monkeypatch.setattr(db_connections_api, "saved_structure", structure)
    pg = await _personal_pg(stage.alice, "pg-alice", stage.space.space_id)
    schemas = await stage.alice.get(
        f"/api/db-connections/{pg}/schemas", params={"database": "postgres"}
    )
    assert schemas.status_code == 200, schemas.text
    assert schemas.json() == {"schemas": [{"name": "public", "tables": 1}]}
    # Une autre personne n'y a pas accès.
    assert (await stage.bob.get(f"/api/db-connections/{pg}/schemas")).status_code == 404


# --- L'agent suit la même règle -------------------------------------------------------------


async def _agent(stage: Stage, email: str) -> str:
    """Un agent connecté pour la personne, avec les écritures des sources ; rend son jeton."""
    async with stage.app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('Sources', $1, true) "
            "RETURNING id",
            ["declare_source", "update_source", "collect_source"],
        )
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
    caller = McpCaller(kind="oauth", ref="a", agent_profile_id=profile, user_id=user_id)

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == "agent-alice" else None

    stage.app.state.mcp_resolvers.append(resolver)
    return "agent-alice"


async def _tool(stage: Stage, token: str, name: str, **args: Any) -> tuple[bool, dict[str, Any]]:
    result = await call_tool(stage.app, token, name, {"space": stage.space.space_id, **args})
    if result.is_error:
        refused: dict[str, Any] = json.loads(result.content[0].text)
        return False, refused
    done: dict[str, Any] = result.structured_content
    return True, done


async def test_l_agent_ne_cite_qu_une_connexion_de_l_espace(stage: Stage) -> None:
    token = await _agent(stage, ALICE)
    declared = await _tool(
        stage, token, "declare_source", slug="vol", type="git", **_body("forge-b")
    )
    assert declared == (False, {"error": "source_connection_not_in_space", "connection": "forge-b"})
    stage.publish("depot", _git("depot", "forge-a"))
    moved = await _tool(stage, token, "update_source", source="depot", **_body("forge-b"))
    assert moved == (False, {"error": "source_connection_not_in_space", "connection": "forge-b"})
    assert stage.secrets_read == []

    ok, kept = await _tool(
        stage, token, "update_source", source="depot", **_body("forge-a", label="Renommé")
    )
    assert ok and kept["source"]["label"] == "Renommé", kept

    await stage.draft(ALICE, {"sources/vol/manifest.yaml": _git("vol", "forge-b")})
    collected = await _tool(stage, token, "collect_source", source="vol")
    assert collected == (
        False,
        {"error": "source_connection_not_in_space", "connection": "forge-b"},
    )
    assert stage.forge.cloned == []


# --- La liste de l'agent le dit comme l'écran (ticket 1744d1c0) ----------------------------

NOT_IN_SPACE = "source_connection_not_in_space"
PRINT_MISMATCH = "source_connection_print_mismatch"


async def _agent_sources(stage: Stage, token: str, **args: Any) -> dict[str, Any]:
    ok, listed = await _tool(stage, token, "list_documents", document_type="source", **args)
    assert ok, listed
    return {d["identity"]["source"]: d for d in listed["documents"]}


def _files_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """`list_documents` passe par la liste des fichiers du type « source », pas par l'index."""
    real = document_reads.resolve_document_type

    def files_only(name: str) -> Any:
        found = real(name)
        return replace(found, index_lister=None) if found.name == "source" else found

    monkeypatch.setattr(document_reads, "resolve_document_type", files_only)


async def _published_sources(stage: Stage) -> dict[str, str | None]:
    """Les sources publiées de la scène, et le problème de connexion attendu pour chacune."""
    await add_space_database(
        stage.app,
        stage.space.space_id,
        slug="pg-espace",
        engine="postgres",
        params=PG_PARAMS,
        secret=PG_PASSWORD,
    )
    expected = {
        "depot": ("forge-a", None),  # forge de l'espace
        "base": ("pg-espace", None),  # base de l'espace, même moteur
        "vol": ("forge-b", NOT_IN_SPACE),  # forge d'un autre espace
        # Connexion personnelle de l'espace, sans empreinte (poussée hors d'Ossie).
        "perso": ("alice-gh", PRINT_MISMATCH),
        "inconnue": ("nulle-part", NOT_IN_SPACE),  # aucune connexion de ce nom
        "moteur": ("pg-espace", NOT_IN_SPACE),  # base de l'espace, autre moteur
    }
    for slug, (connection, _problem) in expected.items():
        if slug in ("base", "moteur"):
            engine = "postgres" if slug == "base" else "sqlserver"
            stage.publish(slug, _pg(slug, connection, engine))
        else:
            stage.publish(slug, _git(slug, connection))
    stage.publish("casse", "slug: casse\nlabel: [\n")
    return {slug: problem for slug, (_connection, problem) in expected.items()}


async def test_la_liste_de_l_agent_signale_une_connexion_hors_de_l_espace_comme_l_ecran(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critères 1, 2, 3 et 6 : même champ, même valeur que l'écran, par l'index comme par
    les fichiers ; `ok` reste vrai et `connection` reste le slug cité ; une source
    illisible n'a pas de champ ; la collecte reste refusée."""
    expected = await _published_sources(stage)
    token = await _agent(stage, ALICE)
    screen = await stage.listed(stage.alice)
    by_index = await _agent_sources(stage, token)
    _files_only(monkeypatch)
    by_files = await _agent_sources(stage, token)
    for listed in (by_index, by_files):
        assert {s: d["connection_problem"] for s, d in listed.items() if d["ok"]} == expected
        assert all(isinstance(d["connection"], str) for d in listed.values() if d["ok"])
        assert listed["perso"]["connection"] == "alice-gh"
        assert listed["casse"]["ok"] is False and "connection_problem" not in listed["casse"]
    assert {s: d["connection_problem"] for s, d in screen.items() if d["ok"]} == expected
    for slug, problem in expected.items():
        missing = screen[slug]["connection"]["kind"] == "missing"
        assert missing == (problem == NOT_IN_SPACE), slug
    assert screen["perso"]["connection"]["personal"] is True
    # Signalée, pas réparée : la collecte reste refusée, sans rien lire.
    assert await _tool(stage, token, "collect_source", source="vol") == (
        False,
        {"error": NOT_IN_SPACE, "connection": "forge-b"},
    )
    assert stage.secrets_read == [] and stage.forge.cloned == []
    kinds = (await call_tool(stage.app, token, "list_document_types", {})).structured_content
    source = next(k for k in kinds["document_types"] if k["document_type"] == "source")
    assert "connection_problem" in source["description"]


async def test_la_liste_lit_les_connexions_une_fois_sans_requete_par_source(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 4 : une lecture des connexions de l'espace par liste, quel que soit le
    nombre de sources ; aucune recherche d'une connexion par son slug."""
    expected = await _published_sources(stage)
    token = await _agent(stage, ALICE)
    reads: list[str] = []

    def counted(name: str) -> Any:
        real = getattr(connection_use, name)

        async def spy(conn: asyncpg.Connection, space_id: uuid.UUID) -> Any:
            reads.append(name)
            return await real(conn, space_id)

        return spy

    async def per_source(*_args: Any) -> Any:
        raise AssertionError("une requête par source")

    for name in (
        "db_space_connection_by_slug",
        "db_space_db_connection_by_slug",
        "db_personal_forge_in_space",
        "db_personal_db_in_space",
    ):
        monkeypatch.setattr(connection_use, name, per_source)
    both = [
        "db_list_space_connections",
        "db_list_space_db_connections",
        "db_list_personal_forges_in_space",
        "db_list_personal_dbs_in_space",
    ]
    for name in both:
        monkeypatch.setattr(connection_use, name, counted(name))
    listed = await _agent_sources(stage, token)
    assert reads == both
    assert {s: d["connection_problem"] for s, d in listed.items() if d["ok"]} == expected
    reads.clear()
    screen = await stage.listed(stage.alice)
    assert reads == both
    assert {s: d["connection_problem"] for s, d in screen.items() if d["ok"]} == expected


async def test_le_brouillon_est_signale_de_meme(stage: Stage) -> None:
    """Critère 5 : une source du brouillon de la personne (nouvelle ou modifiée) est
    signalée de même dans sa vue « draft » ; la vue publiée n'en dit rien."""
    stage.publish("depot", _git("depot", "forge-a"))
    await stage.draft(
        ALICE,
        {
            "sources/depot/manifest.yaml": _git("depot", "alice-gh"),
            "sources/nouvelle/manifest.yaml": _git("nouvelle", "forge-b"),
            "sources/propre/manifest.yaml": _git("propre", "forge-a"),
        },
    )
    token = await _agent(stage, ALICE)
    draft = await _agent_sources(stage, token, view="draft")
    assert {s: d["connection_problem"] for s, d in draft.items()} == {
        "depot": PRINT_MISMATCH,
        "nouvelle": NOT_IN_SPACE,
        "propre": None,
    }
    assert draft["nouvelle"]["unpublished"] is True
    published = await _agent_sources(stage, token)
    assert {s: d["connection_problem"] for s, d in published.items()} == {"depot": None}
