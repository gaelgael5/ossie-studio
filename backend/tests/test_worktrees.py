"""Espaces de travail temporaires (epic « Publication par branche personnelle et pull
requests », enabler 7111d6f7) : un `git worktree` par opération, depuis le dépôt local de
la branche de base, dans un volume dédié, fermé quoi qu'il arrive, borné, nettoyé au
démarrage, et une seule opération à la fois par branche de base."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI

from ossie_studio.spaces.workdir import PublishObject, WorkdirError, WorkdirManager
from ossie_studio.spaces.worktrees import TempWorkspaces, base_lock_key, pg_base_lock
from tests.test_workdir import _head_of, _names_of, _refs, _seed_bare, _seed_bare_with

BASE = "main"


def _log(url: str, ref: str) -> list[str]:
    out = subprocess.run(
        ["git", "--git-dir", url.removeprefix("file://"), "log", "--format=%an <%ae>|%s", ref],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.splitlines()


def _file(url: str, ref: str, path: str) -> str:
    return subprocess.run(
        ["git", "--git-dir", url.removeprefix("file://"), "show", f"{ref}:{path}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@asynccontextmanager
async def _no_lock(_key: str, _conn: asyncpg.Connection | None = None) -> AsyncIterator[None]:
    yield


def _service(tmp_path: Path, **quota: int) -> tuple[TempWorkspaces, WorkdirManager]:
    manager = WorkdirManager(tmp_path / "work")
    return TempWorkspaces(manager, tmp_path / "worktrees", _no_lock, **quota), manager


def _worktree_list(manager: WorkdirManager, space_id: uuid.UUID) -> str:
    return subprocess.run(
        ["git", "-C", str(manager.copy_dir(space_id, BASE)), "worktree", "list"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


async def test_nouvelle_branche_depuis_la_base_commit_et_poussee(tmp_path: Path) -> None:
    """Critère 1 : la branche existe sur la forge avec le commit, sous l'identité de la
    personne ; elle part de la base."""
    url = _seed_bare(tmp_path)
    service, manager = _service(tmp_path)
    space_id = uuid.uuid4()
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/alice") as ws:
        assert ws.created and ws.path.parent == service.root
        await ws.write([PublishObject("dossier/a.yaml", None, b"a: 1\n")])
        sha = await ws.commit("publie a", "Alice", "alice@exemple.org")
        assert sha
        await ws.push(manager.env_for("alice", None))
    assert "refs/heads/ossie/alice" in _refs(url)
    assert _log(url, "ossie/alice") == ["Alice <alice@exemple.org>|publie a", "a <a@a>|i"]
    assert _file(url, "ossie/alice", "dossier/a.yaml") == "a: 1\n"
    # Rien à commiter : pas de commit vide.
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/alice") as ws:
        assert not ws.created
        assert await ws.commit("rien", "Alice", "alice@exemple.org") is None


async def test_branche_recreee_depuis_la_base_poussee_forcee(tmp_path: Path) -> None:
    """Une branche personnelle recréée repart de la base : la poussée forcée remplace
    la version précédente ; sans `force`, la forge la refuse."""
    url = _seed_bare(tmp_path)
    service, manager = _service(tmp_path)
    space_id = uuid.uuid4()
    env = manager.env_for("alice", None)
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/alice") as ws:
        await ws.write([PublishObject("a.yaml", None, b"a\n")])
        await ws.commit("premiere", "Alice", "alice@exemple.org")
        await ws.push(env)
    async with service.open(
        space_id, BASE, url, "x", None, branch="ossie/alice", from_base=True
    ) as ws:
        assert ws.created and not (ws.path / "a.yaml").exists()
        await ws.write([PublishObject("b.yaml", None, b"b\n")])
        await ws.commit("seconde", "Alice", "alice@exemple.org")
        with pytest.raises(WorkdirError):
            await ws.push(env)
        await ws.push(env, force=True)
    assert [line.split("|")[1] for line in _log(url, "ossie/alice")] == ["seconde", "i"]


async def test_l_espace_est_ferme_quoi_qu_il_arrive(tmp_path: Path) -> None:
    """Critère 2 : après l'opération, réussie ou non, le worktree n'existe plus."""
    url = _seed_bare(tmp_path)
    service, manager = _service(tmp_path)
    space_id = uuid.uuid4()
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/a") as ws:
        path = ws.path
        assert str(path) in _worktree_list(manager, space_id)
    assert not path.exists() and str(path) not in _worktree_list(manager, space_id)
    with pytest.raises(RuntimeError):
        async with service.open(space_id, BASE, url, "x", None, branch="ossie/a") as ws:
            path = ws.path
            raise RuntimeError("échec au milieu")
    assert not path.exists() and str(path) not in _worktree_list(manager, space_id)
    assert service.open_paths() == []


async def test_quota_d_espaces_ouverts_et_de_taille(tmp_path: Path) -> None:
    """Critère 3 : au-delà du quota, l'ouverture est refusée avec un code clair."""
    url = _seed_bare(tmp_path)
    service, _manager = _service(tmp_path, max_open=1)
    space_id = uuid.uuid4()
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/a"):
        with pytest.raises(WorkdirError) as exc:
            async with service.open(uuid.uuid4(), BASE, url, "x", None, branch="ossie/b"):
                pass
        assert exc.value.code == "worktree_quota_open"
    small, _ = _service(tmp_path / "petit", max_bytes=1)
    (small.root / "reste").mkdir()
    (small.root / "reste" / "gros").write_bytes(b"x" * 10)
    with pytest.raises(WorkdirError) as exc:
        async with small.open(space_id, BASE, url, "x", None, branch="ossie/a"):
            pass
    assert exc.value.code in ("worktree_quota_disk", "worktree_quota_open")


async def test_nettoyage_au_demarrage(tmp_path: Path) -> None:
    """Critère 4 : ce qu'un arrêt brutal a laissé est supprimé, et la copie locale
    l'oublie à l'opération suivante."""
    url = _seed_bare(tmp_path)
    service, manager = _service(tmp_path)
    space_id = uuid.uuid4()
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/a") as ws:
        left = ws.path
        # Arrêt brutal simulé : le répertoire reste, la fermeture n'a pas lieu.
        shutil.copytree(left, f"{left}-copie", symlinks=True)
    restarted = TempWorkspaces(manager, service.root, _no_lock)
    (service.root / "laisse").mkdir()
    assert restarted.clean() == 2
    assert restarted.open_paths() == []
    async with restarted.open(space_id, BASE, url, "x", None, branch="ossie/a"):
        pass
    assert restarted.open_paths() == []


async def test_branche_de_base_absente(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    service, _manager = _service(tmp_path)
    with pytest.raises(WorkdirError) as exc:
        async with service.open(uuid.uuid4(), "absente", url, "x", None, branch="ossie/a"):
            pass
    assert exc.value.code in ("branch_not_found", "git_failed")
    assert service.open_paths() == []


async def test_meme_base_serialisee_bases_differentes_en_parallele(
    app: FastAPI, tmp_path: Path
) -> None:
    """Critère 5 : verrou consultatif PostgreSQL par branche de base."""
    pool: asyncpg.Pool = app.state.pool
    lock = pg_base_lock(pool, wait_seconds=5)
    space_a, space_b = uuid.uuid4(), uuid.uuid4()
    events: list[str] = []

    async def hold(space: uuid.UUID, name: str, release: asyncio.Event) -> None:
        async with lock(base_lock_key(space, BASE)):
            events.append(f"{name}:in")
            await release.wait()
            events.append(f"{name}:out")

    first, second, other = asyncio.Event(), asyncio.Event(), asyncio.Event()
    task_1 = asyncio.create_task(hold(space_a, "1", first))
    await asyncio.sleep(0.2)
    task_2 = asyncio.create_task(hold(space_a, "2", second))
    task_3 = asyncio.create_task(hold(space_b, "3", other))
    await asyncio.sleep(0.5)
    # La même base attend ; une autre base entre tout de suite.
    assert events == ["1:in", "3:in"]
    first.set()
    await asyncio.sleep(0.3)
    assert events[:4] == ["1:in", "3:in", "1:out", "2:in"]
    second.set()
    other.set()
    await asyncio.gather(task_1, task_2, task_3)

    # Une base tenue trop longtemps : refus explicite au bout de l'attente.
    short = pg_base_lock(pool, wait_seconds=1)
    held = asyncio.Event()

    async def keep() -> None:
        async with lock(base_lock_key(space_a, BASE)):
            held.set()
            await asyncio.sleep(2)

    keeper = asyncio.create_task(keep())
    await held.wait()
    with pytest.raises(WorkdirError) as exc:
        async with short(base_lock_key(space_a, BASE)):
            pass
    assert exc.value.code == "worktree_busy"
    await keeper


async def test_le_service_de_l_application_est_nettoye_au_demarrage(app: FastAPI) -> None:
    service: TempWorkspaces = app.state.worktrees
    assert service.root.is_dir() and service.open_paths() == []


@pytest.mark.parametrize("legacy", [True, False], ids=["lien-extrait", "fichier-texte"])
async def test_objet_publie_sur_un_lien_du_depot_refuse_hors_de_l_espace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    """Ticket 280c9dc9 : un lien poussé sur la forge est recréé par git dans l'espace de
    travail temporaire ; un objet publié ne s'écrit jamais à travers lui (fichier lié,
    dossier parent lié), rien n'est commité et l'espace est fermé. Depuis
    `core.symlinks=false` (ticket 15e80eea), le lien est extrait en fichier texte, que git
    garde comme lien : y écrire changerait la cible du lien publié, refusé de même."""
    if legacy:
        monkeypatch.setattr("ossie_studio.spaces.gitcli.CHECKOUT_OPTIONS", ())
    outside = tmp_path / "serveur"
    outside.mkdir()
    (outside / "askpass.sh").write_text("intact\n")

    def populate(seed: Path) -> None:
        os.symlink(str(outside / "askpass.sh"), seed / "governance" / "regles.yaml")
        os.symlink(str(outside), seed / "lie")

    url = _seed_bare_with(tmp_path, populate)
    service, _manager = _service(tmp_path)
    for path in ("governance/regles.yaml", "lie/a.yaml"):
        with pytest.raises(WorkdirError) as exc:
            async with service.open(uuid.uuid4(), BASE, url, "x", None, branch="ossie/bob") as ws:
                assert (ws.path / "governance" / "regles.yaml").is_symlink() is legacy
                await ws.write([PublishObject(path, None, b"#!/bin/sh\necho PWNED\n")])
        assert exc.value.code == "draft_path_invalid"
    assert (outside / "askpass.sh").read_text() == "intact\n"
    assert sorted(p.name for p in outside.iterdir()) == ["askpass.sh"]
    assert "refs/heads/ossie/bob" not in _refs(url)
    assert service.open_paths() == []


async def test_publier_la_suppression_d_un_lien_du_depot_le_retire(tmp_path: Path) -> None:
    """Décision de Gael du 11/12/2026 (ticket 15e80eea) : supprimer un lien symbolique
    existant reste permis à la publication, par l'espace de travail temporaire de
    « Publier » (recréé depuis la base, le lien y est extrait en fichier texte) : le lien
    quitte la branche, sa cible hors de l'espace reste intacte."""
    outside = tmp_path / "serveur"
    outside.mkdir()
    (outside / "askpass.sh").write_text("intact\n")
    url = _seed_bare_with(
        tmp_path,
        lambda seed: os.symlink(str(outside / "askpass.sh"), seed / "governance" / "regles.yaml"),
    )
    link_blob = _head_of(url, "main:governance/regles.yaml")
    service, manager = _service(tmp_path)
    async with service.open(uuid.uuid4(), BASE, url, "x", None, branch="ossie/bob") as ws:
        await ws.write([PublishObject("governance/regles.yaml", link_blob, None)])
        assert await ws.commit("retire le lien", "Bob", "bob@exemple.org")
        await ws.push(manager.env_for("bob", None))
    assert "governance/regles.yaml" not in _names_of(url, "ossie/bob")
    assert (outside / "askpass.sh").read_text() == "intact\n"


# --- Le verrou de base sur la connexion de l'appelant (ticket 91befa23) ----------------------


async def test_l_ouverture_passe_la_connexion_de_l_appelant_au_verrou(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    seen: list[object] = []

    @asynccontextmanager
    async def recording(_key: str, conn: asyncpg.Connection | None = None) -> AsyncIterator[None]:
        seen.append(conn)
        yield

    service = TempWorkspaces(WorkdirManager(tmp_path / "work"), tmp_path / "worktrees", recording)
    space_id = uuid.uuid4()
    caller: Any = object()
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/a", conn=caller):
        pass
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/a"):
        pass
    assert seen == [caller, None]


async def test_verrou_de_base_pris_sur_la_connexion_de_l_appelant(app: FastAPI) -> None:
    """Avec la connexion de l'appelant, le verrou n'en prend aucune au pool (pool vide :
    il aboutit quand même), tient pour les autres (`worktree_busy` après l'attente), se
    relâche en sortie, et laisse `lock_timeout` comme il l'a trouvé."""
    pool: asyncpg.Pool = app.state.pool
    lock = pg_base_lock(pool, wait_seconds=1)
    key = base_lock_key(uuid.uuid4(), BASE)
    async with pool.acquire() as mine, pool.acquire() as rival:
        held = [await pool.acquire() for _ in range(pool.get_max_size() - 2)]
        try:
            async with asyncio.timeout(15):
                async with lock(key, mine):
                    with pytest.raises(WorkdirError) as exc:
                        async with lock(key, rival):
                            pass
                    assert exc.value.code == "worktree_busy"
                    # Le rival, refusé, retrouve sa connexion en état (délai remis).
                    assert await rival.fetchval("SHOW lock_timeout") == "0"
                assert await mine.fetchval("SHOW lock_timeout") == "0"
                async with lock(key, rival):  # relâché : le rival l'obtient
                    pass
        finally:
            for conn in held:
                await pool.release(conn)
        advisory = "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted"
        assert await mine.fetchval(advisory) == 0


async def test_branche_absente_dont_le_nom_termine_une_autre_part_de_la_base(
    tmp_path: Path,
) -> None:
    """Ticket 983e89f0, critère 5 : `work/ossie/alice` existe, `ossie/alice` non. La
    branche personnelle est tenue pour absente : elle part de la base, pas de l'autre."""
    url = _seed_bare(tmp_path)
    service, manager = _service(tmp_path)
    space_id = uuid.uuid4()
    env = manager.env_for("alice", None)
    async with service.open(space_id, BASE, url, "x", None, branch="work/ossie/alice") as ws:
        await ws.write([PublishObject("autre.yaml", None, b"autre\n")])
        await ws.commit("autre branche", "Alice", "alice@exemple.org")
        await ws.push(env)
    async with service.open(space_id, BASE, url, "x", None, branch="ossie/alice") as ws:
        assert ws.created and not (ws.path / "autre.yaml").exists()
