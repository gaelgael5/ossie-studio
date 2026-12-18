"""Surveillance des branches distantes (ticket ccb505f1), de bout en bout par l'API.

Aucun appel réseau réel : GitHub, GitLab et Azure DevOps sont simulés par un
`httpx.MockTransport` branché sur la fabrique HTTP de l'application. La tête d'une
branche simulée est celle d'un dépôt nu local, qu'un test fait avancer par un vrai
commit ; la collecte lit ce même dépôt.
"""

from __future__ import annotations

import logging
import re
import subprocess
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.app import create_app
from ossie_studio.branch_watch import service as watch_service
from ossie_studio.branch_watch.scheduler import utcnow
from ossie_studio.branch_watch.store import KIND_SOURCE, KIND_SPACE, db_get_watch, db_save_settings
from ossie_studio.config import Settings
from ossie_studio.forges.registry import get_strategy
from ossie_studio.sources import source_actions
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, create_plain_user, login
from tests.space_connection_helpers import add_space_forge, insert_space

GH_TOKEN = "ghp_jeton-connexion-github"
GL_PAT = "glpat-jeton-connexion-gitlab"
AZ_PAT = "az-jeton-connexion-azure"
FEED_TOKEN = "glft-jeton-de-flux-tres-secret"
OTHER_FEED = "glft-jeton-de-flux-de-l-autre-hote"

FORGE_URLS = {
    "github": "https://github.com",
    "gitlab": "https://gitlab.example",
    "azure_devops": "https://dev.azure.com/org",
}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=f@f", "-c", "user.name=forge", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@dataclass
class Repo:
    bare: Path
    work: Path

    @property
    def url(self) -> str:
        return f"file://{self.bare}"

    def push(self) -> str:
        """Un contributeur pousse un commit sur `main` ; rend le nouveau sha."""
        _git(self.work, "commit", "-q", "--allow-empty", "-m", "nouveau")
        _git(self.work, "push", "-q", "origin", "main")
        return _git(self.work, "rev-parse", "HEAD")


def make_repo(tmp: Path, name: str) -> Repo:
    bare = tmp / f"{name}.git"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    work = tmp / f"{name}-work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    (work / "README.md").write_text("x", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "init")
    _git(work, "remote", "add", "origin", str(bare))
    _git(work, "push", "-q", "origin", "main")
    return Repo(bare, work)


def _heads(bare: Path) -> list[str]:
    out = _git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return [line for line in out.splitlines() if line]


def _rev_list(bare: Path, branch: str, count: int) -> list[str] | None:
    proc = subprocess.run(
        ["git", "rev-list", f"--max-count={count}", f"refs/heads/{branch}"],
        cwd=bare,
        capture_output=True,
        text=True,
    )
    return proc.stdout.split() if proc.returncode == 0 else None


@dataclass
class FakeForges:
    """Les trois forges simulées. `repos` : (forge, dépôt) → dépôt nu local ;
    `calls` : chaque lecture de tête de branche, (forge, dépôt, branche)."""

    repos: dict[tuple[str, str], Path] = field(default_factory=dict)
    calls: list[tuple[str, str, str]] = field(default_factory=list)
    gh_token: str = GH_TOKEN
    feed_token: str = FEED_TOKEN
    down: bool = False

    def _bare(self, forge: str, repo: str) -> Path | None:
        return self.repos.get((forge, repo))

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("injoignable")
        host, path = request.url.host, request.url.path
        if host == "api.github.com":
            return self._github(request, path)
        if host == "gitlab.example":
            return self._gitlab(request, path)
        if host == "dev.azure.com":
            return self._azure(request, path)
        return httpx.Response(404)

    def _github(self, request: httpx.Request, path: str) -> httpx.Response:
        if request.headers.get("Authorization") != f"Bearer {self.gh_token}":
            return httpx.Response(401, json={"message": "Bad credentials"})
        if path == "/user":
            return httpx.Response(200, json={"login": "octocat"})
        if match := re.fullmatch(r"/repos/(.+)/branches", path):
            bare = self._bare("github", match.group(1))
            if bare is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json=[{"name": h} for h in _heads(bare)])
        if match := re.fullmatch(r"/repos/(.+)/commits", path):
            repo, branch = match.group(1), request.url.params["sha"]
            self.calls.append(("github", repo, branch))
            bare = self._bare("github", repo)
            if bare is None:
                return httpx.Response(404, json={"message": "Not Found"})
            shas = _rev_list(bare, branch, int(request.url.params.get("per_page", "30")))
            if shas is None:
                return httpx.Response(404, json={"message": f"No commit found for SHA: {branch}"})
            return httpx.Response(200, json=[{"sha": s} for s in shas])
        if match := re.fullmatch(r"/repos/(.+)", path):
            if self._bare("github", match.group(1)) is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"full_name": match.group(1)})
        return httpx.Response(404)

    def _gitlab(self, request: httpx.Request, path: str) -> httpx.Response:
        if path.startswith("/api/v4/"):
            if request.headers.get("PRIVATE-TOKEN") != GL_PAT:
                return httpx.Response(401)
            if path == "/api/v4/user":
                return httpx.Response(200, json={"username": "gl"})
            if match := re.fullmatch(r"/api/v4/projects/(.+)/repository/branches", path):
                bare = self._bare("gitlab", match.group(1))
                if bare is None:
                    return httpx.Response(404)
                return httpx.Response(200, json=[{"name": h} for h in _heads(bare)])
            return httpx.Response(404)
        if request.url.params.get("feed_token") != self.feed_token:
            return httpx.Response(401)
        if match := re.fullmatch(r"/(.+)/-/commits/(.+)", path):
            repo, branch = match.group(1), match.group(2)
            self.calls.append(("gitlab", repo, branch))
            bare = self._bare("gitlab", repo)
            shas = _rev_list(bare, branch, 20) if bare else None
            if shas is None:
                return httpx.Response(404)
            entries = "".join(
                f"<entry><id>{FORGE_URLS['gitlab']}/{repo}/-/commit/{s}</id></entry>" for s in shas
            )
            return httpx.Response(
                200, text=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'
            )
        if match := re.fullmatch(r"/(.+)\.atom", path):
            if self._bare("gitlab", match.group(1)) is None:
                return httpx.Response(404)
            return httpx.Response(200, text='<feed xmlns="http://www.w3.org/2005/Atom"/>')
        return httpx.Response(404)

    def _azure(self, request: httpx.Request, path: str) -> httpx.Response:
        if path == "/org/_apis/connectionData":
            return httpx.Response(200, json={"authenticatedUser": {"providerDisplayName": "az"}})
        if match := re.fullmatch(r"/org/([^/]+)/_apis/git/repositories/([^/]+)/refs", path):
            repo = f"{match.group(1)}/{match.group(2)}"
            wanted = request.url.params.get("filter", "")
            if "/" in wanted:
                self.calls.append(("azure_devops", repo, wanted.removeprefix("heads/")))
            bare = self._bare("azure_devops", repo)
            if bare is None:
                return httpx.Response(404)
            refs = [
                {"name": f"refs/heads/{h}", "objectId": _git(bare, "rev-parse", f"refs/heads/{h}")}
                for h in _heads(bare)
            ]
            prefix = f"refs/{wanted}"
            return httpx.Response(
                200, json={"value": [r for r in refs if r["name"].startswith(prefix)]}
            )
        return httpx.Response(404)


@dataclass
class Env:
    app: FastAPI
    client: AsyncClient
    forges: FakeForges
    tmp: Path
    space_id: str
    branch_id: str
    connections: dict[str, str]  # forge → slug de la connexion
    space_bare: Path  # dépôt nu de l'espace
    clone_urls: dict[str, str] = field(default_factory=dict)  # dépôt → dépôt nu local

    @property
    def sources(self) -> str:
        return f"/api/spaces/{self.space_id}/branches/{self.branch_id}/sources"


_TOKENS = {"github": GH_TOKEN, "gitlab": GL_PAT, "azure_devops": AZ_PAT}


async def _space_forges(app: FastAPI, space_id: uuid.UUID, connections: dict[str, str]) -> None:
    """Les forges de l'espace, aux slugs que citent les sources : une source ne cite qu'une
    connexion de son espace (ticket d6c0e8f2). La forge GitLab porte son jeton de flux,
    second secret de la connexion (ticket fd8c350e)."""
    for forge, slug in connections.items():
        await add_space_forge(
            app, space_id, slug=slug, label=forge, forge=forge, url=FORGE_URLS[forge],
            token=_TOKENS[forge], feed_token=FEED_TOKEN if forge == "gitlab" else None,
        )  # fmt: skip


@pytest.fixture
async def env(
    client: AsyncClient, app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Env:
    forges = FakeForges()
    app.state.http_client_factory = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(forges.handler)
    )
    await bootstrap_admin(client)
    for slug, category, value in (
        ("gh", "github", GH_TOKEN),
        ("gl", "gitlab", GL_PAT),
        ("az", "azure_devops", AZ_PAT),
    ):
        r = await client.post(
            "/api/secrets", json={"slug": slug, "label": slug, "category": category, "value": value}
        )
        assert r.status_code == 201, r.text
    connections: dict[str, str] = {}
    for forge, secret in (("github", "gh"), ("gitlab", "gl"), ("azure_devops", "az")):
        r = await client.post(
            "/api/connections",
            json={"label": forge, "forge": forge, "url": FORGE_URLS[forge], "secret_slug": secret},
        )
        assert r.status_code == 201, r.text
        connections[forge] = r.json()["slug"]
    space_repo = make_repo(tmp_path, "espace")
    async with app.state.pool.acquire() as conn:
        github_id = await conn.fetchval(
            "SELECT id FROM connections WHERE slug = $1", connections["github"]
        )
        space_id = await insert_space(conn, name="modele", like=github_id, repo_url=space_repo.url)
    # GitHub : la connexion du dépôt de l'espace, copie de la connexion GitHub (même slug),
    # est la forge GitHub de l'espace que citent les sources (ticket fd8c350e).
    await _space_forges(app, space_id, {f: s for f, s in connections.items() if f != "github"})
    base = await client.post(
        f"/api/spaces/{space_id}/branches/base", json={"new_ref": "work/principale"}
    )
    assert base.status_code == 201, base.text
    environment = Env(
        app,
        client,
        forges,
        tmp_path,
        str(space_id),
        base.json()["id"],
        connections,
        space_repo.bare,
    )

    class _LocalClone:
        """La collecte clone le dépôt nu local du dépôt déclaré (la forge est simulée) ;
        le reste (vérification de la branche à la déclaration) va à la vraie stratégie."""

        def __init__(self, forge: str) -> None:
            self.real = get_strategy(forge)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.real, name)

        def git_clone_url(self, _base: str, repository: str) -> str:
            return environment.clone_urls[repository]

        def git_username(self) -> str:
            return "x"

    monkeypatch.setattr(source_actions, "get_strategy", _LocalClone)
    return environment


async def declare_source(
    env: Env,
    forge: str,
    repository: str,
    slug: str,
    *,
    published: bool = False,
    sources: str | None = None,
) -> Repo:
    """Déclare une source Git sur un dépôt simulé de la forge. `published` : le manifeste
    est posé directement sur la base de l'espace (source publiée, visible de tous) ;
    `sources` : les sources d'un autre espace que celui de `env`."""
    repo = make_repo(env.tmp, slug)
    env.forges.repos[(forge, repository)] = repo.bare
    env.clone_urls[repository] = repo.url
    if published:
        manifest = SourceManifest(
            slug=slug,
            label=f"Source {slug}",
            type="git",
            connection=env.connections[forge],
            parameters={"repository": repository, "branch": "main", "parsers": ["markdown"]},
        )
        clone = env.tmp / f"publie-{slug}"
        _git(env.tmp, "clone", "-q", "-b", "work/principale", str(env.space_bare), str(clone))
        (clone / "sources" / slug).mkdir(parents=True)
        (clone / "sources" / slug / "manifest.yaml").write_text(dump_manifest(manifest))
        _git(clone, "add", "-A")
        _git(clone, "commit", "-q", "-m", "source publiée")
        _git(clone, "push", "-q", "origin", "work/principale")
        return repo
    r = await env.client.post(
        sources or env.sources,
        json={
            "slug": slug,
            "label": f"Source {slug}",
            "type": "git",
            "connection": env.connections[forge],
            "parameters": {"repository": repository, "branch": "main", "parsers": ["markdown"]},
        },
    )
    assert r.status_code == 201, r.text
    return repo


async def collect(env: Env, slug: str) -> dict[str, Any]:
    r = await env.client.post(f"{env.sources}/{slug}/collect")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def outdated(client: AsyncClient) -> dict[str, Any]:
    r = await client.get("/api/watches/outdated")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def source_badge(listing: dict[str, Any], slug: str) -> Any:
    return next(s for s in listing["sources"] if s["slug"] == slug)["watch"]


# --- Critères : GitLab, GitHub, Azure DevOps ---------------------------------------------


@pytest.mark.parametrize(
    ("forge", "repository", "behind"),
    [
        ("gitlab", "g/app", 1),
        ("github", "octo/app", 1),
        # Azure ne rend que la tête : « en retard », sans nombre de commits.
        ("azure_devops", "proj/app", None),
    ],
)
async def test_commit_pousse_signale_puis_collecte_efface(
    env: Env, forge: str, repository: str, behind: int | None
) -> None:
    repo = await declare_source(env, forge, repository, "app")
    first = await collect(env, "app")
    saved = await env.client.put(
        f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 240}
    )
    assert saved.status_code == 200, saved.text
    # GitLab : le jeton de flux est celui de la connexion citée, prêt (ticket fd8c350e).
    assert saved.json()["needs_feed_token"] is (forge == "gitlab")
    assert saved.json()["feed_token_ready"] is (forge == "gitlab")
    assert saved.json()["connection_label"] == forge

    t0 = utcnow()
    assert await env.app.state.branch_watcher.run_due(t0) == 1
    watch = (await env.client.get(f"{env.sources}/app/watch")).json()
    assert watch["status"] == "ok"
    assert watch["remote_commit"] == first["source_commit"]
    assert watch["outdated"] is False

    # Un commit poussé sur la branche : à la vérification suivante, la source est
    # « à mettre à jour » et l'indicateur global compte 1.
    pushed = repo.push()
    assert await env.app.state.branch_watcher.run_due(t0 + timedelta(minutes=30)) == 0
    assert await env.app.state.branch_watcher.run_due(t0 + timedelta(minutes=241)) == 1
    watch = (await env.client.get(f"{env.sources}/app/watch")).json()
    assert watch["outdated"] is True
    assert watch["remote_commit"] == pushed
    assert watch["behind_by"] == behind
    listing = (await env.client.get(env.sources)).json()
    assert source_badge(listing, "app") == {
        "enabled": True,
        "outdated": True,
        "behind_by": behind,
        "status": "ok",
        "error_code": None,
    }
    flagged = await outdated(env.client)
    assert flagged["count"] == 1
    assert flagged["watches"][0]["source_slug"] == "app"
    assert flagged["watches"][0]["space_id"] == env.space_id

    # Collecter la source : le badge disparaît, l'indicateur décompte.
    again = await collect(env, "app")
    assert again["source_commit"] == pushed
    listing = (await env.client.get(env.sources)).json()
    assert source_badge(listing, "app")["outdated"] is False
    assert (await outdated(env.client))["count"] == 0


async def test_la_surveillance_ne_collecte_jamais(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = await declare_source(env, "github", "octo/app", "app")
    await collect(env, "app")
    await env.client.put(f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 60})
    repo.push()

    async def interdit(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("la surveillance ne doit lancer aucune collecte")

    monkeypatch.setattr(source_actions, "collect", interdit)
    monkeypatch.setattr(source_actions, "start_collect", interdit)
    assert await env.app.state.branch_watcher.run_due(utcnow()) == 1
    checked = await env.client.post(f"{env.sources}/app/watch/check")
    assert checked.status_code == 200
    assert checked.json()["outdated"] is True


# --- Intervalle ----------------------------------------------------------------------------


async def test_intervalle_sous_le_minimum_refuse_avec_le_minimum(env: Env) -> None:
    await declare_source(env, "github", "octo/app", "app")
    r = await env.client.put(
        f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 14}
    )
    assert r.status_code == 400
    assert r.json() == {"error": "watch_interval_too_short", "error_args": {"minimum": 15}}
    space = await env.client.put(
        f"/api/spaces/{env.space_id}/watch", json={"enabled": True, "interval_minutes": 5}
    )
    assert space.json()["error"] == "watch_interval_too_short"
    # Par défaut : 4 heures.
    default = (await env.client.get(f"{env.sources}/app/watch")).json()
    assert default["interval_minutes"] == 240
    assert default["min_interval_minutes"] == 15


async def test_intervalle_non_entier_refus_nomme(env: Env) -> None:
    """Ticket c8d91e9d : l'écran envoie l'intervalle tel que saisi (formulaire en
    `noValidate`) ; un refus de forme sort au format de l'application, champ nommé,
    et non au format de FastAPI que l'écran affichait « Une erreur est survenue () »."""
    await declare_source(env, "github", "octo/app", "app")
    r = await env.client.put(
        f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 7.5}
    )
    assert r.status_code == 422
    assert r.json() == {
        "error": "invalid_request",
        "error_args": {"problems": [{"field": "interval_minutes", "type": "int_from_float"}]},
    }


async def test_chaque_flux_a_son_rythme(env: Env) -> None:
    await declare_source(env, "github", "octo/app", "app")
    await declare_source(env, "github", "octo/lib", "lib")
    await env.client.put(f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 60})
    await env.client.put(
        f"{env.sources}/lib/watch", json={"enabled": True, "interval_minutes": 240}
    )
    watcher = env.app.state.branch_watcher

    def reads(repo: str) -> int:
        return sum(1 for c in env.forges.calls if c[1] == repo)

    t0 = utcnow()
    await watcher.run_due(t0)
    assert (reads("octo/app"), reads("octo/lib")) == (1, 1)
    await watcher.run_due(t0 + timedelta(minutes=61))
    assert (reads("octo/app"), reads("octo/lib")) == (2, 1)
    await watcher.run_due(t0 + timedelta(minutes=122))
    assert (reads("octo/app"), reads("octo/lib")) == (3, 1)
    await watcher.run_due(t0 + timedelta(minutes=241))
    assert (reads("octo/app"), reads("octo/lib")) == (4, 2)


async def test_une_seule_lecture_par_branche_et_par_jeton(env: Env) -> None:
    """Des flux de même cible et de même jeton : la forge n'est lue qu'une fois. Depuis le
    ticket fd8c350e, la connexion du dépôt d'un espace est une connexion de cet espace :
    l'espace et les deux sources qui la citent lisent avec le même jeton, une lecture."""
    async with env.app.state.pool.acquire() as conn:
        connection_id = await conn.fetchval(
            "SELECT id FROM connections WHERE slug = $1 AND space_id IS NULL",
            env.connections["github"],
        )
        space_id = await insert_space(
            conn, name="partage", like=connection_id, repo_url="https://github.com/octo/app.git"
        )
    watches = ((KIND_SPACE, ""), (KIND_SOURCE, "app"), (KIND_SOURCE, "app-bis"))
    async with env.app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
            "VALUES ($1, 'main', 'main', 'base', 'main')",
            space_id,
        )
        for kind, slug in watches:
            await db_save_settings(
                conn,
                space_id=space_id,
                kind=kind,
                source_slug=slug,
                label=slug or "partage",
                enabled=True,
                interval_minutes=240,
                connection_slug=env.connections["github"] if kind == KIND_SOURCE else "",
                repository="octo/app" if kind == KIND_SOURCE else "",
                branch="main" if kind == KIND_SOURCE else "",
                next_check_at=None,
            )
    repo = make_repo(env.tmp, "partage")
    env.forges.repos[("github", "octo/app")] = repo.bare
    assert await env.app.state.branch_watcher.run_due(utcnow()) == 3
    assert env.forges.calls == [("github", "octo/app", "main")]
    async with env.app.state.pool.acquire() as conn:
        for kind, slug in watches:
            watch = await db_get_watch(conn, space_id, kind, slug)
            assert watch is not None
            assert watch.remote_commit == _git(repo.bare, "rev-parse", "refs/heads/main")


# --- Erreurs ----------------------------------------------------------------------------


class _Log:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def warning(self, event: str, **kw: object) -> None:
        self.events.append((event, kw))

    info = warning


@pytest.mark.parametrize(
    ("breakage", "code"),
    [
        ("revoked", "connection_token_invalid"),
        ("branch_deleted", "forge_branch_not_found"),
        ("repo_deleted", "forge_repo_not_found"),
        ("down", "connection_url_unreachable"),
    ],
)
async def test_flux_en_erreur_avec_sa_cause_les_autres_continuent(
    env: Env, monkeypatch: pytest.MonkeyPatch, breakage: str, code: str
) -> None:
    gh = await declare_source(env, "github", "octo/app", "app")
    await declare_source(env, "gitlab", "g/lib", "lib")
    await collect(env, "app")
    await env.client.put(f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 60})
    await env.client.put(f"{env.sources}/lib/watch", json={"enabled": True, "interval_minutes": 60})
    watcher = env.app.state.branch_watcher
    t0 = utcnow()
    await watcher.run_due(t0)
    gh.push()
    await watcher.run_due(t0 + timedelta(minutes=61))
    assert (await env.client.get(f"{env.sources}/app/watch")).json()["outdated"] is True

    if breakage == "revoked":
        env.forges.gh_token = "un-autre-jeton"
    elif breakage == "branch_deleted":
        _git(gh.bare, "update-ref", "-d", "refs/heads/main")
    elif breakage == "repo_deleted":
        del env.forges.repos[("github", "octo/app")]
    else:
        env.forges.down = True
    log = _Log()
    monkeypatch.setattr(watch_service, "log", log)
    await watcher.run_due(t0 + timedelta(minutes=122))

    watch = (await env.client.get(f"{env.sources}/app/watch")).json()
    assert watch["status"] == "error"
    assert watch["error_code"] == code
    # Le signalement acquis tient malgré l'échec.
    assert watch["outdated"] is True
    other = (await env.client.get(f"{env.sources}/lib/watch")).json()
    if breakage != "down":
        assert other["status"] == "ok"  # l'autre flux a continué
    failures = [kw for event, kw in log.events if event == "branch_watch_failed"]
    assert len(failures) == (2 if breakage == "down" else 1)
    assert failures[0]["code"] == code

    # Pas de nouvelle tentative avant l'intervalle suivant : ni appel, ni ligne de journal.
    calls = len(env.forges.calls)
    await watcher.run_due(t0 + timedelta(minutes=150))
    assert len(env.forges.calls) == calls
    assert len([e for e in log.events if e[0] == "branch_watch_failed"]) == len(failures)


async def test_panne_inattendue_d_une_lecture_n_arrete_pas_les_autres_flux(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await declare_source(env, "github", "octo/app", "app")
    await declare_source(env, "github", "octo/lib", "lib")
    for slug in ("app", "lib"):
        await env.client.put(
            f"{env.sources}/{slug}/watch", json={"enabled": True, "interval_minutes": 60}
        )

    class _Fragile:
        """GitHub, sauf une lecture qui lève une exception imprévue."""

        def __init__(self, forge: str) -> None:
            self.real = get_strategy(forge)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.real, name)

        async def branch_head(self, client: httpx.AsyncClient, *args: str) -> Any:
            if args[2] == "octo/app":
                raise RuntimeError("imprévu")
            return await self.real.branch_head(client, *args)

    monkeypatch.setattr(watch_service, "get_strategy", _Fragile)
    assert await env.app.state.branch_watcher.run_due(utcnow()) == 2
    app_watch = (await env.client.get(f"{env.sources}/app/watch")).json()
    assert (app_watch["status"], app_watch["error_code"]) == ("error", "watch_check_failed")
    assert (await env.client.get(f"{env.sources}/lib/watch")).json()["status"] == "ok"


async def _gitlab_forge_id(env: Env) -> uuid.UUID:
    async with env.app.state.pool.acquire() as conn:
        found: uuid.UUID = await conn.fetchval(
            "SELECT id FROM connections WHERE slug = $1 AND space_id = $2",
            env.connections["gitlab"],
            uuid.UUID(env.space_id),
        )
    return found


async def _edit_gitlab_forge(env: Env, **changes: object) -> dict[str, Any]:
    """Un administrateur de l'espace modifie la forge GitLab de l'espace (ticket bafcd5de),
    celle que citent les sources GitLab ; rend la connexion telle que l'API la montre."""
    connection_id = await _gitlab_forge_id(env)
    body = {"label": "gitlab", "url": FORGE_URLS["gitlab"], **changes}
    edited = await env.client.put(
        f"/api/spaces/{env.space_id}/connections/forges/{connection_id}", json=body
    )
    assert edited.status_code == 200, edited.text
    payload: dict[str, Any] = edited.json()
    return payload


async def test_gitlab_sans_jeton_de_flux_refuse(env: Env) -> None:
    """Ticket fd8c350e : le jeton de flux est celui de la connexion d'espace que cite la
    source, posé par un administrateur de l'espace. Retiré, le flux ne s'active plus
    (refus nommé) ; un flux déjà actif échoue avec sa cause, sans lire la forge. Le
    réglage d'un flux ne nomme aucun jeton."""
    await declare_source(env, "gitlab", "g/app", "app")
    url = f"{env.sources}/app/watch"
    saved = await env.client.put(url, json={"enabled": True, "interval_minutes": 60})
    assert saved.status_code == 200, saved.text
    named = await env.client.put(
        url, json={"enabled": True, "interval_minutes": 60, "feed_secret_slug": "glfeed"}
    )
    assert named.status_code == 422
    assert named.json()["error_args"]["problems"] == [
        {"field": "feed_secret_slug", "type": "extra_forbidden"}
    ]

    removed = await _edit_gitlab_forge(env, remove_feed_secret=True)
    assert removed["has_feed_token"] is False
    block = (await env.client.get(url)).json()
    assert (block["needs_feed_token"], block["feed_token_ready"]) == (True, False)
    calls = len(env.forges.calls)
    checked = await env.client.post(f"{url}/check")
    assert checked.status_code == 200, checked.text
    assert checked.json()["error_code"] == "watch_feed_token_missing"
    assert len(env.forges.calls) == calls

    refused = await env.client.put(url, json={"enabled": True, "interval_minutes": 120})
    assert refused.status_code == 400
    assert refused.json()["error_args"]["fields"] == ["watch_feed_token_required"]
    # Arrêter la surveillance reste possible.
    stopped = await env.client.put(url, json={"enabled": False, "interval_minutes": 60})
    assert stopped.status_code == 200, stopped.text

    # Le jeton reposé par l'administrateur : le flux reprend.
    renewed = await _edit_gitlab_forge(env, feed_secret=FEED_TOKEN)
    assert renewed["has_feed_token"] is True
    again = await env.client.put(url, json={"enabled": True, "interval_minutes": 60})
    assert again.status_code == 200, again.text
    assert (await env.client.post(f"{url}/check")).json()["status"] == "ok"


# --- Redémarrage ----------------------------------------------------------------------------


@asynccontextmanager
async def _restarted(settings: Settings) -> AsyncIterator[tuple[FastAPI, AsyncClient]]:
    application = create_app(settings)
    async with LifespanManager(application):
        async with AsyncClient(
            transport=ASGITransport(app=application), base_url="http://test"
        ) as http:
            await login(http, ADMIN_EMAIL, ADMIN_PASSWORD)
            yield application, http


async def test_redemarrage_garde_le_rythme_et_les_signalements(
    env: Env, settings: Settings
) -> None:
    repo = await declare_source(env, "github", "octo/app", "app")
    await collect(env, "app")
    await env.client.put(f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 60})
    t0 = utcnow()
    await env.app.state.branch_watcher.run_due(t0)
    repo.push()
    await env.app.state.branch_watcher.run_due(t0 + timedelta(minutes=61))
    before = (await env.client.get(f"{env.sources}/app/watch")).json()
    assert before["outdated"] is True

    async with _restarted(settings) as (application, http):
        application.state.http_client_factory = env.app.state.http_client_factory
        assert (await outdated(http))["count"] == 1
        after = (await http.get(f"{env.sources}/app/watch")).json()
        assert after["next_check_at"] == before["next_check_at"]
        # Le rythme reprend : rien avant l'heure, la vérification à l'heure.
        assert await application.state.branch_watcher.run_due(t0 + timedelta(minutes=90)) == 0
        assert await application.state.branch_watcher.run_due(t0 + timedelta(minutes=122)) == 1
        assert (await outdated(http))["count"] == 1


# --- Espace : sa branche de base -------------------------------------------------------


async def test_base_d_un_espace_signalee_puis_mise_a_jour(env: Env) -> None:
    from ossie_studio.forges.base import repo_path

    space_repo = env.space_bare
    env.forges.repos[("github", repo_path(FORGE_URLS["github"], f"file://{space_repo}"))] = (
        space_repo
    )
    saved = await env.client.put(
        f"/api/spaces/{env.space_id}/watch", json={"enabled": True, "interval_minutes": 60}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["branch"] == "work/principale"
    t0 = utcnow()
    await env.app.state.branch_watcher.run_due(t0)
    assert (await env.client.get(f"/api/spaces/{env.space_id}/watch")).json()["outdated"] is False

    # Un contributeur pousse directement sur la base, hors de l'application.
    clone = env.tmp / "contributeur"
    _git(env.tmp, "clone", "-q", "-b", "work/principale", str(space_repo), str(clone))
    _git(clone, "commit", "-q", "--allow-empty", "-m", "hors application")
    _git(clone, "push", "-q", "origin", "work/principale")
    await env.app.state.branch_watcher.run_due(t0 + timedelta(minutes=61))

    spaces = (await env.client.get("/api/spaces")).json()["spaces"]
    assert spaces[0]["watch"]["outdated"] is True
    assert spaces[0]["watch"]["behind_by"] == 1
    flagged = await outdated(env.client)
    assert flagged["count"] == 1
    assert flagged["watches"][0]["kind"] == "space"

    # Mise à jour de l'espace sur sa base (geste volontaire) : le signalement tombe.
    updated = await env.client.post(f"/api/spaces/{env.space_id}/watch/update")
    assert updated.status_code == 200, updated.text
    assert updated.json()["outdated"] is False
    assert (await outdated(env.client))["count"] == 0


# --- Droits ------------------------------------------------------------------------------


async def test_sans_droit_de_modifier_bloc_en_lecture_seule_badge_visible(env: Env) -> None:
    # La source est publiée sur la base de l'espace : la lectrice la voit aussi.
    repo = await declare_source(env, "github", "octo/app", "app", published=True)
    await collect(env, "app")
    await env.client.put(f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 60})
    t0 = utcnow()
    await env.app.state.branch_watcher.run_due(t0)
    repo.push()
    await env.app.state.branch_watcher.run_due(t0 + timedelta(minutes=61))

    await create_plain_user(env.app, "lecteur@example.org", "motdepasse-solide")
    async with env.app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities, is_admin) VALUES ('Lecteur', $1, false) "
            "RETURNING id",
            ["spaces:read", "sources:read"],
        )
        await conn.execute(
            "UPDATE users SET profile_id = $1 WHERE email = 'lecteur@example.org'", profile
        )
    async with AsyncClient(transport=ASGITransport(app=env.app), base_url="http://test") as reader:
        await login(reader, "lecteur@example.org", "motdepasse-solide")
        block = (await reader.get(f"{env.sources}/app/watch")).json()
        assert block["can_edit"] is False
        assert block["outdated"] is True
        assert (await reader.get(env.sources)).json()["sources"][0]["watch"]["outdated"] is True
        assert (await outdated(reader))["count"] == 1
        refused = await reader.put(
            f"{env.sources}/app/watch", json={"enabled": False, "interval_minutes": 60}
        )
        assert refused.status_code == 403
        assert (await reader.post(f"{env.sources}/app/watch/check")).status_code == 403
        space_block = (await reader.get(f"/api/spaces/{env.space_id}/watch")).json()
        assert space_block["can_edit"] is False


# --- Aucun jeton dans les réponses ni dans les journaux --------------------------------


async def test_le_jeton_de_flux_n_apparait_ni_dans_l_api_ni_dans_les_journaux(
    env: Env,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.INFO)
    log = _Log()
    monkeypatch.setattr(watch_service, "log", log)
    repo = await declare_source(env, "gitlab", "g/app", "app")
    await collect(env, "app")
    bodies = [
        (
            await env.client.put(
                f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 60}
            )
        ).text
    ]
    repo.push()
    bodies.append((await env.client.post(f"{env.sources}/app/watch/check")).text)
    # Jeton révoqué : l'échec ne le montre pas non plus.
    env.forges.feed_token = "un-autre-jeton"
    bodies.append((await env.client.post(f"{env.sources}/app/watch/check")).text)
    for path in (
        f"{env.sources}/app/watch",
        env.sources,
        "/api/watches/outdated",
        "/api/secrets",
        f"/api/spaces/{env.space_id}/connections",
    ):
        bodies.append((await env.client.get(path)).text)
    assert '"error_code":"connection_token_invalid"' in bodies[2]
    assert '"has_feed_token":true' in bodies[-1]  # la connexion dit qu'elle l'a, sans plus
    for body in bodies:
        assert FEED_TOKEN not in body
    # La requête vers GitLab a bien été journalisée par le client HTTP… jeton masqué.
    assert "feed_token=***" in caplog.text
    assert FEED_TOKEN not in caplog.text
    assert FEED_TOKEN not in repr(log.events)
    captured = capsys.readouterr()
    assert FEED_TOKEN not in captured.out
    assert FEED_TOKEN not in captured.err


async def test_jeton_de_flux_range_avec_sa_connexion_d_espace(env: Env) -> None:
    """Ticket fd8c350e : le jeton de flux est un secret de l'espace, propre à sa connexion :
    absent du coffre, il part avec la connexion quand on la supprime."""
    vault = (await env.client.get("/api/secrets")).json()
    assert vault["categories"]["gitlab_feed"] == "Jeton de flux GitLab"
    assert [s for s in vault["secrets"] if s["category"] == "gitlab_feed"] == []
    connection_id = await _gitlab_forge_id(env)
    async with env.app.state.pool.acquire() as conn:
        feed_slug = await conn.fetchval(
            "SELECT feed_secret_slug FROM connections WHERE id = $1", connection_id
        )
        owner = await conn.fetchval("SELECT space_id FROM secrets WHERE slug = $1", feed_slug)
    assert owner == uuid.UUID(env.space_id)
    deleted = await env.client.delete(
        f"/api/spaces/{env.space_id}/connections/forges/{connection_id}"
    )
    assert deleted.status_code == 204, deleted.text
    async with env.app.state.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM secrets WHERE slug = $1", feed_slug) == 0


async def test_supprimer_la_source_retire_son_flux(env: Env) -> None:
    await declare_source(env, "github", "octo/app", "app")
    await env.client.put(f"{env.sources}/app/watch", json={"enabled": True, "interval_minutes": 60})
    r = await env.client.delete(f"{env.sources}/app")
    assert r.status_code == 204, r.text
    async with env.app.state.pool.acquire() as conn:
        assert await db_get_watch(conn, uuid.UUID(env.space_id), KIND_SOURCE, "app") is None


# --- Le jeton de flux appartient à la connexion d'espace (ticket fd8c350e) -------------------


OTHER_GITLAB = "https://gitlab.autre.example"


def _tracked(env: Env, sent: list[tuple[str, str | None]]) -> None:
    """Note (hôte, feed_token) de chaque appel sortant. `gitlab.autre.example` est une
    seconde forge GitLab simulée, mêmes dépôts, dont le jeton de flux est OTHER_FEED."""
    other = FakeForges(repos=env.forges.repos, calls=env.forges.calls, feed_token=OTHER_FEED)

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.host, request.url.params.get("feed_token")))
        if request.url.host == "gitlab.autre.example":
            return other._gitlab(request, request.url.path)
        return env.forges.handler(request)

    env.app.state.http_client_factory = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    )


async def test_jeton_de_flux_d_un_espace_ne_sert_pas_un_autre_espace(env: Env) -> None:
    """Critère 4 du ticket fd8c350e : le jeton de flux GitLab de l'espace A ne se choisit
    pas pour un flux de l'espace B. Dans B, la forge GitLab de même slug et de même adresse
    n'a pas de jeton de flux : le flux ne s'active pas, le réglage ne peut pas nommer le
    jeton de A, et la vérification de B ne l'envoie jamais ; le flux de A lit avec le sien."""
    sent: list[tuple[str, str | None]] = []
    _tracked(env, sent)
    await declare_source(env, "gitlab", "g/app", "app")
    settings = {"enabled": True, "interval_minutes": 60}
    a_saved = await env.client.put(f"{env.sources}/app/watch", json=settings)
    assert a_saved.status_code == 200, a_saved.text

    space_repo = make_repo(env.tmp, "espace-b")
    async with env.app.state.pool.acquire() as conn:
        github_id = await conn.fetchval(
            "SELECT id FROM connections WHERE slug = $1 AND space_id IS NULL",
            env.connections["github"],
        )
        space_b = await insert_space(conn, name="espace B", like=github_id, repo_url=space_repo.url)
        a_feed = await conn.fetchval(
            "SELECT feed_secret_slug FROM connections WHERE id = $1", await _gitlab_forge_id(env)
        )
    await add_space_forge(
        env.app, space_b, slug=env.connections["gitlab"], label="gitlab", forge="gitlab",
        url=FORGE_URLS["gitlab"], token=GL_PAT, identity="gl",
    )  # fmt: skip
    base = await env.client.post(
        f"/api/spaces/{space_b}/branches/base", json={"new_ref": "work/principale"}
    )
    assert base.status_code == 201, base.text
    b_sources = f"/api/spaces/{space_b}/branches/{base.json()['id']}/sources"
    await declare_source(env, "gitlab", "g/lib", "lib", sources=b_sources)
    b_watch = f"{b_sources}/lib/watch"

    block = (await env.client.get(b_watch)).json()
    assert (block["needs_feed_token"], block["feed_token_ready"]) == (True, False)
    refused = await env.client.put(b_watch, json=settings)
    assert refused.status_code == 400
    assert refused.json()["error_args"]["fields"] == ["watch_feed_token_required"]
    named = await env.client.put(b_watch, json={**settings, "feed_secret_slug": a_feed})
    assert named.status_code == 422
    assert named.json()["error_args"]["problems"] == [
        {"field": "feed_secret_slug", "type": "extra_forbidden"}
    ]

    # Même actif (réglage rangé directement), le flux de B ne lit rien avec le jeton de A.
    async with env.app.state.pool.acquire() as conn:
        await db_save_settings(
            conn,
            space_id=space_b,
            kind=KIND_SOURCE,
            source_slug="lib",
            label="lib",
            enabled=True,
            interval_minutes=60,
            connection_slug=env.connections["gitlab"],
            repository="g/lib",
            branch="main",
            next_check_at=None,
        )
    sent.clear()
    assert await env.app.state.branch_watcher.run_due(utcnow()) == 2
    async with env.app.state.pool.acquire() as conn:
        b_state = await db_get_watch(conn, space_b, KIND_SOURCE, "lib")
    assert b_state is not None
    assert (b_state.last_status, b_state.last_error_code) == ("error", "watch_feed_token_missing")
    assert [c for c in env.forges.calls if c[1] == "g/lib"] == []
    assert sent == [("gitlab.example", FEED_TOKEN)]  # le seul envoi : le flux de A
    assert (await env.client.get(f"{env.sources}/app/watch")).json()["status"] == "ok"


ANOTHER_GITLAB = (
    ("gl-autre", OTHER_GITLAB, OTHER_FEED),
    ("gl-sans-flux", "https://gitlab.example/", None),
)


async def _more_gitlab_forges(env: Env) -> None:
    """Deux autres forges GitLab de l'espace, que la source peut citer : sur un autre hôte
    avec son propre jeton de flux, et sur le même hôte (à la barre finale près) sans."""
    for slug, address, feed in ANOTHER_GITLAB:
        await add_space_forge(
            env.app, env.space_id, slug=slug, label=slug, forge="gitlab", url=address,
            token=GL_PAT, identity=slug, feed_token=feed,
        )  # fmt: skip


async def _move_source(env: Env, connection: str) -> None:
    moved = await env.client.put(
        f"{env.sources}/app",
        json={
            "label": "Source app",
            "connection": connection,
            "parameters": {"repository": "g/app", "branch": "main", "parsers": ["markdown"]},
        },
    )
    assert moved.status_code == 200, moved.text


async def test_le_flux_lit_avec_le_jeton_de_la_connexion_citee(env: Env) -> None:
    """Ticket fd8c350e : un flux ne garde aucun jeton à lui ; il lit avec le jeton de flux de
    la connexion que cite sa source. La source passe sur la forge GitLab d'un autre hôte : le
    réglage réenregistré, la vérification envoie le jeton de cette connexion à son hôte,
    jamais celui de la première (règle des tickets ef4ca39b et d1a2c1c4). Sur une forge sans
    jeton de flux, même hôte compris, le flux ne s'active pas."""
    sent: list[tuple[str, str | None]] = []
    _tracked(env, sent)
    await _more_gitlab_forges(env)
    await declare_source(env, "gitlab", "g/app", "app")
    url = f"{env.sources}/app/watch"
    settings = {"enabled": True, "interval_minutes": 60}
    assert (await env.client.put(url, json=settings)).status_code == 200

    await _move_source(env, "gl-autre")
    saved = await env.client.put(url, json=settings)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["connection_label"], saved.json()["feed_token_ready"]) == (
        "gl-autre",
        True,
    )
    sent.clear()
    checked = await env.client.post(f"{url}/check")
    assert checked.json()["status"] == "ok", checked.text
    assert sent == [("gitlab.autre.example", OTHER_FEED)]

    await _move_source(env, "gl-sans-flux")
    refused = await env.client.put(url, json=settings)
    assert refused.status_code == 400
    assert refused.json()["error_args"]["fields"] == ["watch_feed_token_required"]


async def test_la_collecte_fait_suivre_au_flux_le_jeton_de_la_nouvelle_connexion(
    env: Env,
) -> None:
    """La collecte fait suivre au flux la connexion du manifeste, sans réenregistrement : le
    flux lit alors avec le jeton de flux de cette connexion ; sans jeton de flux, il échoue
    avec sa cause et n'envoie rien, même vers le même hôte."""
    sent: list[tuple[str, str | None]] = []
    _tracked(env, sent)
    await _more_gitlab_forges(env)
    await declare_source(env, "gitlab", "g/app", "app")
    url = f"{env.sources}/app/watch"
    await env.client.put(url, json={"enabled": True, "interval_minutes": 60})

    await _move_source(env, "gl-autre")
    await collect(env, "app")
    sent.clear()
    checked = await env.client.post(f"{url}/check")
    assert checked.json()["status"] == "ok", checked.text
    assert sent == [("gitlab.autre.example", OTHER_FEED)]

    await _move_source(env, "gl-sans-flux")
    await collect(env, "app")
    sent.clear()
    checked = await env.client.post(f"{url}/check")
    assert checked.status_code == 200, checked.text
    assert checked.json()["error_code"] == "watch_feed_token_missing"
    assert sent == []


async def test_changer_l_hote_de_la_connexion_retire_son_jeton_de_flux(env: Env) -> None:
    """Ticket fd8c350e (règle du ticket e88b2f7b) : un administrateur de l'espace change
    l'hôte de la forge GitLab sans ressaisir le jeton de flux. Le jeton est retiré : jamais
    envoyé au nouvel hôte, ni par la vérification ni par la tâche de fond. Ressaisi pour le
    nouvel hôte, le flux reprend avec lui."""
    sent: list[tuple[str, str | None]] = []
    _tracked(env, sent)
    await declare_source(env, "gitlab", "g/app", "app")
    url = f"{env.sources}/app/watch"
    await env.client.put(url, json={"enabled": True, "interval_minutes": 60})

    moved = await _edit_gitlab_forge(env, url=OTHER_GITLAB, secret=GL_PAT)
    assert moved["has_feed_token"] is False
    sent.clear()
    checked = await env.client.post(f"{url}/check")
    assert checked.status_code == 200, checked.text
    assert checked.json()["error_code"] == "watch_feed_token_missing"
    async with env.app.state.pool.acquire() as conn:
        await conn.execute("UPDATE branch_watches SET next_check_at = NULL")
    await env.app.state.branch_watcher.run_due(utcnow())
    assert sent == []

    renewed = await _edit_gitlab_forge(env, url=OTHER_GITLAB, feed_secret=OTHER_FEED)
    assert renewed["has_feed_token"] is True
    sent.clear()
    checked = await env.client.post(f"{url}/check")
    assert checked.json()["status"] == "ok", checked.text
    assert sent == [("gitlab.autre.example", OTHER_FEED)]


async def test_jeton_de_flux_garde_si_l_adresse_ne_change_qu_a_la_barre_finale(
    env: Env,
) -> None:
    sent: list[tuple[str, str | None]] = []
    _tracked(env, sent)
    await declare_source(env, "gitlab", "g/app", "app")
    url = f"{env.sources}/app/watch"
    await env.client.put(url, json={"enabled": True, "interval_minutes": 60})
    kept = await _edit_gitlab_forge(env, url="https://gitlab.example/")
    assert kept["has_feed_token"] is True
    sent.clear()
    checked = await env.client.post(f"{url}/check")
    assert checked.json()["status"] == "ok", checked.text
    assert sent == [("gitlab.example", FEED_TOKEN)]


async def test_la_connexion_du_depot_ne_quitte_pas_l_hote_du_depot(env: Env) -> None:
    """Le flux d'un espace lit avec la connexion de son dépôt, une connexion de l'espace
    (ticket fd8c350e). Changer l'hôte de cette connexion est refusé, refus nommé et avant
    tout appel : git remettrait son jeton à l'hôte du dépôt (ticket d1a2c1c4). Le jeton de
    flux reste en place et le flux continue."""
    sent: list[tuple[str, str | None]] = []
    _tracked(env, sent)
    env.forges.repos[("gitlab", "g/espace")] = env.space_bare
    gitlab_id = await _gitlab_forge_id(env)
    async with env.app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE git_spaces SET connection_id = $1, repo_url = $2 WHERE id = $3",
            gitlab_id,
            "https://gitlab.example/g/espace.git",
            uuid.UUID(env.space_id),
        )
    url = f"/api/spaces/{env.space_id}/watch"
    saved = await env.client.put(url, json={"enabled": True, "interval_minutes": 60})
    assert saved.status_code == 200, saved.text
    assert saved.json()["connection_label"] == "gitlab"
    first = await env.client.post(f"{url}/check")
    assert first.json()["status"] == "ok", first.text
    assert ("gitlab.example", FEED_TOKEN) in sent

    sent.clear()
    refused = await env.client.put(
        f"/api/spaces/{env.space_id}/connections/forges/{gitlab_id}",
        json={"label": "gitlab", "url": OTHER_GITLAB, "secret": GL_PAT},
    )
    assert refused.status_code == 400
    assert refused.json()["error_args"] == {
        "fields": ["space_repo_outside_connection"],
        "repo_url": "https://gitlab.example/g/espace.git",
    }
    assert sent == []
    checked = await env.client.post(f"{url}/check")
    assert checked.json()["status"] == "ok", checked.text
    assert sent == [("gitlab.example", FEED_TOKEN)]
