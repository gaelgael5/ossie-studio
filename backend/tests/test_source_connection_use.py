"""Connexion d'une autre personne : ce qu'elle lit ne se choisit pas à sa place (ticket
3bd09538, suite des connexions par personne du 08/12/2026).

Bob a une connexion privée ; Alice, qui ne la voit pas, déclare et collecte des sources
dans le même espace :

- une source publiée avec la connexion de Bob reste modifiable et collectable par Alice
  tant que sa cible (dépôt et branche, ou base et schémas) ne bouge pas ;
- Alice ne change pas cette cible : ni par l'écran, ni par l'agent, ni en restaurant une
  sauvegarde de brouillon ;
- un manifeste arrivé autrement dans son brouillon ne se collecte pas, ne se cherche pas,
  ne se surveille pas : le jeton de Bob n'est même pas lu ;
- le propriétaire, et tous si la connexion est partagée, gardent la main.
"""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from ossie_studio.api import sources as sources_api
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.forges.registry import get_strategy
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources import source_actions
from ossie_studio.sources.connection_use import source_target
from ossie_studio.sources.manifest import SourceManifest, dump_manifest, manifest_from_mapping
from tests.conftest import db_fetchval
from tests.fake_forge import GOOD_TOKEN
from tests.mcp_helpers import call_tool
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
PG_SOURCE_PARAMS = {"database": "postgres", "schemas": ["public", "ventes"]}
LOCKED = {"error": "invalid_request", "error_args": {"fields": ["connection_target_locked"]}}


# --- Unité : la cible d'une source ---------------------------------------------------------


def _manifest(source_type: str, connection: str, parameters: dict[str, Any]) -> SourceManifest:
    return manifest_from_mapping(
        {
            "version": 2,
            "slug": "s",
            "label": "S",
            "type": source_type,
            "connection": connection,
            "parameters": parameters,
        }
    )


def test_la_cible_ne_retient_que_ce_que_la_connexion_lit() -> None:
    base = source_target(_manifest("git", "gh", GIT_PARAMS))
    # Répertoires, parseurs, exclusions : ce qu'on garde du dépôt, pas un autre dépôt.
    narrowed = {**GIT_PARAMS, "directories": ["docs"], "parsers": ["markdown"], "exclusions": ["x"]}
    assert source_target(_manifest("git", "gh", narrowed)) == base
    assert source_target(_manifest("git", "gh", {**GIT_PARAMS, "repository": "octocat/r1"})) != base
    assert source_target(_manifest("git", "gh", {**GIT_PARAMS, "branch": "develop"})) != base
    assert source_target(_manifest("git", "autre", GIT_PARAMS)) != base


def test_la_cible_d_une_base_est_sa_base_et_ses_schemas_sans_ordre() -> None:
    base = source_target(_manifest("postgres", "pg", PG_SOURCE_PARAMS))
    same = {"database": "postgres", "schemas": ["ventes", "public"], "exclusions": ["tmp_*"]}
    assert source_target(_manifest("postgres", "pg", same)) == base
    for other in (
        {"database": "autre", "schemas": ["public", "ventes"]},
        {"database": "postgres", "schemas": ["public"]},
        {"database": "postgres", "schemas": ["public", "ventes", "rh"]},
        # Sans schéma nommé, la collecte lit tous les schémas : une cible plus large.
        {"database": "postgres"},
        {"database": "postgres", "schemas": []},
    ):
        assert source_target(_manifest("postgres", "pg", other)) != base, other
    # Aucun schéma nommé et liste vide : la même cible (tous les schémas).
    assert source_target(_manifest("postgres", "pg", {"database": "postgres"})) == source_target(
        _manifest("postgres", "pg", {"database": "postgres", "schemas": []})
    )
    # Même slug dans l'autre table de connexions : une autre connexion.
    assert source_target(_manifest("sqlserver", "pg", PG_SOURCE_PARAMS)) != base


def test_la_cible_d_une_org_salesforce_est_sa_connexion() -> None:
    base = source_target(_manifest("salesforce", "sf", {}))
    assert source_target(_manifest("salesforce", "sf", {"quota_reserve_percent": 50})) == base
    assert source_target(_manifest("salesforce", "sf-2", {})) != base


# --- La scène : un espace, Bob et sa connexion privée, Alice ------------------------------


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
    admin: AsyncClient
    bob: AsyncClient
    alice: AsyncClient
    forge: _Forge
    # Slug de chaque connexion (ou secret de base) dont la valeur a été lue pour une source.
    secrets_read: list[str] = field(default_factory=list)

    @property
    def sources(self) -> str:
        return f"{self.space.base}/sources"

    def publish(self, slug: str, manifest: str) -> None:
        """Le manifeste est sur la branche publiée (déclaré par Bob, puis publié)."""
        forge_edit(self.space, {f"sources/{slug}/manifest.yaml": manifest})

    async def draft(self, email: str, files: dict[str, str]) -> None:
        """Écrit des fichiers dans le brouillon d'une personne sans passer par un écran :
        un manifeste arrivé par une voie que les routes ne contrôlent pas."""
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


async def _forge_connection(http: AsyncClient, slug: str) -> str:
    """Un secret personnel puis une connexion GitHub privée ; rend l'id de la connexion."""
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
async def stage(
    client: AsyncClient,
    app: FastAPI,
    tmp_path: Path,
    join: Join,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Stage:
    space = await make_api_space(client, app, tmp_path)
    bob = await join(BOB, CAPS)
    alice = await join(ALICE, CAPS)
    await _forge_connection(bob, "bob-gh")
    url, _work = _make_bare_with(
        tmp_path,
        "depot-local",
        {
            "src/a.schema.json": '{"$id": "a.schema.json", "type": "object"}',
            "src/b.schema.json": '{"$id": "b.schema.json", "type": "object"}',
        },
    )
    forge = _Forge(url)
    out = Stage(app, space, client, bob, alice, forge)

    def spied(real: Callable[..., Awaitable[Any]], slug_of: Callable[[Any], str]) -> Any:
        async def spy(conn: Any, crypto: Any, target: Any) -> Any:
            out.secrets_read.append(slug_of(target))
            return await real(conn, crypto, target)

        return spy

    token = spied(source_actions.resolve_connection_token, lambda connection: connection.slug)
    for module in (source_actions, sources_api):
        monkeypatch.setattr(module, "get_strategy", lambda _forge: forge)
        monkeypatch.setattr(module, "resolve_connection_token", token)
    monkeypatch.setattr(
        source_actions,
        "resolve_secret_value",
        spied(source_actions.resolve_secret_value, lambda slug: f"secret:{slug}"),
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


def _pg(slug: str, connection: str, **params: object) -> str:
    return dump_manifest(
        manifest_from_mapping(
            {
                "version": 2,
                "slug": slug,
                "label": "Base",
                "type": "postgres",
                "connection": connection,
                "parameters": {**PG_SOURCE_PARAMS, **params},
            }
        )
    )


def _update(connection: str, *, label: str = "Dépôt", **params: object) -> dict[str, object]:
    return {"label": label, "connection": connection, "parameters": {**GIT_PARAMS, **params}}


def _refusal(response: Response) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = response.json()
    return response.status_code, body


# --- Modifier une source qui cite la connexion d'un autre --------------------------------


async def test_changer_la_cible_avec_la_connexion_d_un_autre_est_refuse(stage: Stage) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    for change in ({"repository": "octocat/r1"}, {"branch": "develop"}):
        refused = await stage.alice.put(f"{stage.sources}/depot", json=_update("bob-gh", **change))
        assert _refusal(refused) == (400, LOCKED), change
    # Refusé avant la sonde de branche : le jeton de Bob n'a rien interrogé pour Alice.
    assert stage.secrets_read == []
    kept = (await stage.listed(stage.alice))["depot"]["parameters"]
    assert (kept["repository"], kept["branch"]) == ("octocat/r0", "main")


async def test_modifier_sans_changer_la_cible_reste_permis(stage: Stage) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    body = _update("bob-gh", label="Renommé", directories=["docs"], exclusions=["**/test/**"])
    saved = await stage.alice.put(f"{stage.sources}/depot", json=body)
    assert saved.status_code == 200, saved.text
    mine = (await stage.listed(stage.alice))["depot"]
    assert (mine["label"], mine["parameters"]["directories"]) == ("Renommé", ["docs"])
    assert mine["connection"]["slug"] == "bob-gh"


async def test_le_proprietaire_change_la_cible_et_le_partage_la_donne_a_tous(
    stage: Stage,
) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    moved = await stage.bob.put(f"{stage.sources}/depot", json=_update("bob-gh", branch="develop"))
    assert moved.status_code == 200, moved.text

    bob_gh = await db_fetchval(stage.app, "SELECT id FROM connections WHERE slug = 'bob-gh'")
    shared = await stage.bob.put(f"/api/connections/{bob_gh}/shared", json={"shared": True})
    assert shared.status_code == 200, shared.text
    body = _update("bob-gh", repository="octocat/r1")
    assert (await stage.alice.put(f"{stage.sources}/depot", json=body)).status_code == 200


async def test_connexion_de_l_application_sa_cible_reste_a_l_administrateur(stage: Stage) -> None:
    """Sans propriétaire, une connexion n'est vue que des administrateurs : pour les
    autres, elle se comporte comme la connexion privée de quelqu'un d'autre."""
    stage.publish("depot", _git("depot", "bob-gh"))
    async with stage.app.state.pool.acquire() as conn:
        await conn.execute("UPDATE connections SET owner_id = NULL WHERE slug = 'bob-gh'")
    body = _update("bob-gh", repository="octocat/r1")
    for person in (stage.alice, stage.bob):
        assert _refusal(await person.put(f"{stage.sources}/depot", json=body)) == (400, LOCKED)
    assert (await stage.alice.post(f"{stage.sources}/depot/collect")).status_code == 200
    assert (await stage.admin.put(f"{stage.sources}/depot", json=body)).status_code == 200


async def test_base_d_un_autre_ni_la_base_ni_les_schemas_ne_changent(stage: Stage) -> None:
    await _pg_connection(stage.bob, "pg-bob")
    stage.publish("erp", _pg("erp", "pg-bob"))
    for change in (
        {"database": "autre", "schemas": ["public", "ventes"]},
        {"database": "postgres", "schemas": ["public"]},
        {"database": "postgres", "schemas": ["public", "ventes", "rh"]},
        {"database": "postgres"},
    ):
        body = {"label": "Base", "connection": "pg-bob", "parameters": change}
        assert _refusal(await stage.alice.put(f"{stage.sources}/erp", json=body)) == (400, LOCKED)
    # Libellé, exclusions, ordre des schémas : la connexion lit toujours la même chose.
    same = {"database": "postgres", "schemas": ["ventes", "public"], "exclusions": ["tmp_*"]}
    saved = await stage.alice.put(
        f"{stage.sources}/erp", json={"label": "ERP", "connection": "pg-bob", "parameters": same}
    )
    assert saved.status_code == 200, saved.text

    # Un manifeste arrivé autrement dans le brouillon d'Alice : la collecte ne lit pas le
    # mot de passe de la connexion de Bob.
    await stage.draft(ALICE, {"sources/erp/manifest.yaml": _pg("erp", "pg-bob", database="rh")})
    refused = await stage.alice.post(f"{stage.sources}/erp/collect")
    assert _refusal(refused) == (400, LOCKED)
    assert stage.secrets_read == []


# --- Restaurer une sauvegarde de brouillon -----------------------------------------------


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


async def test_restaurer_un_manifeste_qui_cite_la_connexion_d_un_autre_est_refuse(
    stage: Stage,
) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    cases = {
        # Une source neuve avec la connexion de Bob.
        "sources/vol/manifest.yaml": _git("vol", "bob-gh", repository="bob/prive"),
        # La source publiée, vers un autre dépôt.
        "sources/depot/manifest.yaml": _git("depot", "bob-gh", repository="bob/prive"),
        # Une connexion inconnue répond pareil : l'existence d'un slug n'est pas révélée,
        # et un slug réservé d'avance ne servira pas à la connexion créée plus tard.
        "sources/futur/manifest.yaml": _git("futur", "pas-encore", repository="bob/prive"),
    }
    for path, manifest in cases.items():
        # Le document qui l'accompagne, lui, est permis : l'archive est refusée en entier.
        files = {"sources/vol/documents/lisez-moi.md": "x", path: manifest}
        refused = await _restore(stage, stage.alice, files)
        assert _refusal(refused) == (
            403,
            {"error": "draft_restore_connection", "error_args": {"path": path, "count": 1}},
        )
    assert await _draft_count(stage, stage.alice) == 0  # rien n'a été restauré


async def test_restaurer_sa_connexion_ou_la_cible_publiee_reste_permis(stage: Stage) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    await _forge_connection(stage.alice, "alice-gh")
    restored = await _restore(
        stage,
        stage.alice,
        {
            "sources/mienne/manifest.yaml": _git("mienne", "alice-gh", repository="alice/depot"),
            # La source publiée, renommée : la connexion de Bob lit toujours le même dépôt.
            "sources/depot/manifest.yaml": _git("depot", "bob-gh", label="Renommé"),
        },
    )
    assert restored.status_code == 200, restored.text
    assert sorted(restored.json()["restored"]) == [
        "sources/depot/manifest.yaml",
        "sources/mienne/manifest.yaml",
    ]
    # Bob restaure la même cible refusée à Alice : c'est sa connexion.
    mine = await _restore(
        stage, stage.bob, {"sources/vol/manifest.yaml": _git("vol", "bob-gh", repository="b/p")}
    )
    assert mine.status_code == 200, mine.text


# --- Collecter, chercher, surveiller ------------------------------------------------------


async def test_un_manifeste_non_publie_ne_lit_rien_avec_la_connexion_d_un_autre(
    stage: Stage,
) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    await stage.draft(
        ALICE,
        {
            "sources/vol/manifest.yaml": _git("vol", "bob-gh", repository="bob/prive"),
            "sources/depot/manifest.yaml": _git("depot", "bob-gh", repository="bob/prive"),
        },
    )
    for slug in ("vol", "depot"):
        collected = await stage.alice.post(f"{stage.sources}/{slug}/collect")
        assert _refusal(collected) == (400, LOCKED), slug
        for search in ("openapi-search", "diagrams-search"):
            searched = await stage.alice.post(f"{stage.sources}/{slug}/{search}")
            assert _refusal(searched) == (400, LOCKED), (slug, search)
        watched = await stage.alice.put(
            f"{stage.sources}/{slug}/watch", json={"enabled": True, "interval_minutes": 60}
        )
        assert _refusal(watched) == (400, LOCKED), slug
    # Ni jeton lu, ni dépôt demandé à la forge, ni flux enregistré pour le travailleur.
    assert stage.secrets_read == []
    assert stage.forge.cloned == []
    assert await db_fetchval(stage.app, "SELECT count(*) FROM branch_watches") == 0


async def test_une_source_publiee_se_collecte_par_qui_ne_voit_pas_sa_connexion(
    stage: Stage,
) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    collected = await stage.alice.post(f"{stage.sources}/depot/collect")
    assert collected.status_code == 200, collected.text
    assert collected.json()["added"] == 2
    assert stage.forge.cloned == ["octocat/r0"]
    # Son brouillon renomme la source : la cible est toujours celle qui est publiée.
    renamed = await stage.alice.put(f"{stage.sources}/depot", json=_update("bob-gh", label="R"))
    assert renamed.status_code == 200, renamed.text
    again = await stage.alice.post(f"{stage.sources}/depot/collect", params={"force": True})
    assert again.status_code == 200, again.text
    watched = await stage.alice.put(
        f"{stage.sources}/depot/watch", json={"enabled": False, "interval_minutes": 60}
    )
    assert watched.status_code == 200, watched.text


async def test_le_proprietaire_et_la_connexion_partagee_collectent_un_brouillon(
    stage: Stage,
) -> None:
    declared = await stage.bob.post(
        stage.sources, json={"slug": "neuve", "type": "git", **_update("bob-gh")}
    )
    assert declared.status_code == 201, declared.text
    mine = await stage.bob.post(f"{stage.sources}/neuve/collect")
    assert mine.status_code == 200, mine.text

    bob_gh = await db_fetchval(stage.app, "SELECT id FROM connections WHERE slug = 'bob-gh'")
    shared = await stage.bob.put(f"/api/connections/{bob_gh}/shared", json={"shared": True})
    assert shared.status_code == 200, shared.text
    chosen = await stage.alice.post(
        stage.sources,
        json={"slug": "choisie", "type": "git", **_update("bob-gh", repository="octocat/r1")},
    )
    assert chosen.status_code == 201, chosen.text
    theirs = await stage.alice.post(f"{stage.sources}/choisie/collect")
    assert theirs.status_code == 200, theirs.text
    assert stage.forge.cloned == ["octocat/r0", "octocat/r1"]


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


async def test_l_agent_ne_change_pas_la_cible_et_ne_collecte_pas_plus(stage: Stage) -> None:
    stage.publish("depot", _git("depot", "bob-gh"))
    token = await _agent(stage, ALICE)
    locked = {"error": "invalid_request", "fields": ["connection_target_locked"]}

    moved = _update("bob-gh", repository="octocat/r1")
    assert await _tool(stage, token, "update_source", source="depot", **moved) == (False, locked)
    declared = await _tool(
        stage, token, "declare_source", slug="vol", type="git", **_update("bob-gh")
    )
    assert declared == (False, {"error": "invalid_request", "fields": ["connection_invalid"]})
    assert stage.secrets_read == []

    ok, kept = await _tool(
        stage, token, "update_source", source="depot", **_update("bob-gh", label="Renommé")
    )
    assert ok and kept["source"]["label"] == "Renommé", kept

    await stage.draft(
        ALICE, {"sources/vol/manifest.yaml": _git("vol", "bob-gh", repository="bob/prive")}
    )
    assert await _tool(stage, token, "collect_source", source="vol") == (False, locked)
    assert stage.forge.cloned == []
