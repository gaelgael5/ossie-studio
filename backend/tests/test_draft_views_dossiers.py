"""Dossiers du volume de travail (ticket D24) : aucun nom de branche accepté ne donne le
dossier d'un usage interne (vues de brouillon, liste des branches, publication), et une
vue sans témoin est purgée après le même délai qu'une autre."""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from ossie_studio.spaces import views as views_module
from ossie_studio.spaces.branch_service import is_valid_git_ref
from ossie_studio.spaces.views import DraftState, DraftViewManager, ViewContext
from ossie_studio.spaces.workdir import WorkdirManager


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=a@a", "-c", "user.name=a", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _status(copy: Path) -> str:
    return subprocess.run(
        ["git", "status", "--porcelain", "--ignored"],
        cwd=copy,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def _seed(tmp_path: Path, branches: list[str]) -> str:
    """Dépôt nu avec `main` et `branches`, chacune avec son propre `branche.txt`."""
    bare = tmp_path / "repo.git"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    for name in ["main", *branches]:
        if name != "main":
            _git(seed, "checkout", "-q", "-B", name, "main")
        (seed / "branche.txt").write_text(name)
        _git(seed, "add", "-A")
        _git(seed, "commit", "-q", "-m", name)
        _git(seed, "push", "-q", str(bare), name)
    return f"file://{bare}"


def _state() -> DraftState:
    return DraftState(draft_id=None, revision=0, objects=[])


async def _in_view(views: DraftViewManager, space: uuid.UUID, slug: str, url: str) -> str:
    """Contenu de `branche.txt` lu dans la vue de brouillon d'une personne sur `slug`."""

    async def load() -> DraftState:
        return _state()

    async def fn(ctx: ViewContext) -> tuple[str, None]:
        return (ctx.path / "branche.txt").read_text(), None

    return await views.run(
        space_id=space,
        slug=slug,
        repo_url=url,
        username="",
        token=None,
        user_id=_USER,
        load=load,
        fn=fn,
    )


async def _in_copy(workdir: WorkdirManager, space: uuid.UUID, slug: str, url: str) -> str:
    async with workdir.read_copy(space, slug, url, "", None) as (copy, _env, _head):
        return (copy / "branche.txt").read_text()


_USER = uuid.uuid4()

_PAIRS = [
    ("main", "main.views"),
    ("x/y", "x/y.views"),
    ("main", "main.publish-0123abcd"),
]


@pytest.mark.parametrize("view_first", [True, False], ids=["vue_d_abord", "copie_d_abord"])
@pytest.mark.parametrize(("viewed", "other"), _PAIRS, ids=[p[1] for p in _PAIRS])
async def test_branche_nommee_comme_un_dossier_interne(
    tmp_path: Path, viewed: str, other: str, view_first: bool
) -> None:
    assert is_valid_git_ref(other)
    url = _seed(tmp_path, [b for b in {viewed, other} if b != "main"])
    workdir = WorkdirManager(tmp_path / "work")
    views = DraftViewManager(workdir)
    space = uuid.uuid4()
    steps = [
        lambda: _in_view(views, space, viewed, url),
        lambda: _in_copy(workdir, space, other, url),
    ]
    for step in steps if view_first else reversed(steps):
        await step()
    assert await _in_view(views, space, viewed, url) == viewed
    assert await _in_copy(workdir, space, other, url) == other
    assert await _in_copy(workdir, space, viewed, url) == viewed
    # Rien des vues de `viewed` dans la copie de travail de l'autre branche.
    assert _status(workdir.copy_dir(space, other)) == ""


async def test_branche_nommee_comme_le_clone_de_la_liste_des_branches(tmp_path: Path) -> None:
    url = _seed(tmp_path, ["_map"])
    workdir = WorkdirManager(tmp_path / "work")
    space = uuid.uuid4()
    heads, _root = await workdir.remote_branches(space, url, "", None)
    assert heads == ["_map", "main"]
    assert await _in_copy(workdir, space, "_map", url) == "_map"
    heads, _root = await workdir.remote_branches(space, url, "", None)
    assert heads == ["_map", "main"]
    assert await _in_copy(workdir, space, "_map", url) == "_map"


@pytest.mark.parametrize(
    "name", ["main", "main.views", "_map", "x/y.views", "main.publish-0123abcd", "a.b/c"]
)
def test_aucun_nom_de_branche_valide_ne_donne_un_dossier_interne(name: str) -> None:
    """Les dossiers internes commencent par un point ; une copie de branche jamais."""
    assert is_valid_git_ref(name)
    workdir = WorkdirManager(Path("/nonexistent-ossie-test"))  # le dossier n'est pas lu
    assert not workdir.copy_dir(uuid.uuid4(), name).name.startswith(".")


# --- Purge d'une vue sans témoin ----------------------------------------------------


def _age(path: Path, seconds: float) -> None:
    past = time.time() - seconds
    os.utime(path, (past, past))


async def _failed_view(tmp_path: Path) -> tuple[DraftViewManager, uuid.UUID, Path]:
    """Une vue dont l'écriture a échoué : son témoin est supprimé, son dossier reste."""
    url = _seed(tmp_path, [])
    views = DraftViewManager(WorkdirManager(tmp_path / "work"))
    space = uuid.uuid4()

    async def load() -> DraftState:
        return _state()

    async def fn(ctx: ViewContext) -> tuple[None, None]:
        (ctx.path / "branche.txt").write_text("à moitié écrit")
        raise RuntimeError("écriture interrompue")

    with pytest.raises(RuntimeError):
        await views.run(
            space_id=space,
            slug="main",
            repo_url=url,
            username="",
            token=None,
            user_id=_USER,
            load=load,
            fn=fn,
        )
    view = views._view_dir(space, "main", _USER)
    assert view.is_dir() and not views._stamp_file(view).exists()
    return views, space, view


async def test_vue_sans_temoin_apres_un_echec_purgee_une_fois_le_delai_passe(
    tmp_path: Path,
) -> None:
    views, _space, view = await _failed_view(tmp_path)
    assert await views.purge_idle(max_idle_seconds=60) == 0
    _age(view, 120)
    assert await views.purge_idle(max_idle_seconds=60) == 1
    assert not view.exists()


async def test_vue_sans_temoin_dont_le_verrou_est_pris_gardee(tmp_path: Path) -> None:
    views, space, view = await _failed_view(tmp_path)
    _age(view, 120)
    async with views.lock_for(space, "main", _USER):
        assert await views.purge_idle(max_idle_seconds=60) == 0
    assert view.exists()


async def test_vue_creee_mais_jamais_marquee_purgee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Échec entre la création du worktree et l'écriture du témoin."""
    url = _seed(tmp_path, [])
    workdir = WorkdirManager(tmp_path / "work")
    views = DraftViewManager(workdir)
    space = uuid.uuid4()

    def broken(*_args: object, **_kwargs: object) -> None:
        raise OSError("disque plein")

    monkeypatch.setattr(views_module, "_apply", broken)
    with pytest.raises(OSError):
        await _in_view(views, space, "main", url)
    monkeypatch.undo()
    view = views._view_dir(space, "main", _USER)
    assert view.is_dir() and not views._stamp_file(view).exists()
    _age(view, 120)
    assert await views.purge_idle(max_idle_seconds=60) == 1
    assert not view.exists()
    # La copie a oublié le worktree : la vue se recrée au prochain usage.
    assert await _in_view(views, space, "main", url) == "main"


def _idle_views(tmp_path: Path, count: int) -> tuple[DraftViewManager, list[Path]]:
    """Des vues inutilisées depuis longtemps. Le dossier est créé avant le témoin une fois
    sur deux : selon le disque, les entrées sortent dans l'ordre de création ou des noms."""
    views = DraftViewManager(WorkdirManager(tmp_path / "work"))
    space = uuid.uuid4()
    paths = [views._view_dir(space, "main", uuid.uuid4()) for _ in range(count)]
    for i, view in enumerate(paths):
        view.parent.mkdir(parents=True, exist_ok=True)
        stamp = views._stamp_file(view)
        for make in (view.mkdir, stamp.touch) if i % 2 else (stamp.touch, view.mkdir):
            make()
        for path in (view, stamp):
            _age(path, 120)
    return views, paths


async def test_une_vue_et_son_temoin_comptent_pour_une_seule_purge(tmp_path: Path) -> None:
    views, paths = _idle_views(tmp_path, 20)
    assert await views.purge_idle(max_idle_seconds=60) == 20
    assert list(paths[0].parent.iterdir()) == []


async def test_temoin_reste_seul_purge(tmp_path: Path) -> None:
    views, [view] = _idle_views(tmp_path, 1)
    view.rmdir()
    assert await views.purge_idle(max_idle_seconds=60) == 1
    assert not views._stamp_file(view).exists()


async def test_vue_reutilisee_pendant_l_attente_du_verrou_gardee(tmp_path: Path) -> None:
    views, [view] = _idle_views(tmp_path, 1)
    lock = views._lock(str(view))
    await lock.acquire()

    async def use() -> None:
        async with lock:
            views._stamp_file(view).touch()

    using = asyncio.create_task(use())
    await asyncio.sleep(0)
    # Le verrou est rendu, la personne qui l'attendait passe avant la purge.
    lock.release()
    assert await views.purge_idle(max_idle_seconds=60) == 0
    await using
    assert view.is_dir()


async def test_vue_supprimee_pendant_la_purge_pas_comptee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une publication supprime une vue pendant que la purge en retire une autre."""
    views, paths = _idle_views(tmp_path, 2)
    remove = views._remove

    async def remove_both(_view: Path) -> None:
        for path in paths:
            await remove(path)

    monkeypatch.setattr(views, "_remove", remove_both)
    assert await views.purge_idle(max_idle_seconds=60) == 1


async def test_vues_de_l_ancienne_disposition_purgees_sans_toucher_une_branche(
    tmp_path: Path,
) -> None:
    """Un volume d'avant la correction : `<copie>.views/<personne>` est retiré une fois le
    délai passé ; la copie d'une branche nommée `x.views` (elle a son `.git`) reste."""
    url = _seed(tmp_path, ["x.views"])
    workdir = WorkdirManager(tmp_path / "work")
    views = DraftViewManager(workdir)
    space = uuid.uuid4()
    assert await _in_copy(workdir, space, "x.views", url) == "x.views"
    copy = workdir.copy_dir(space, "main")
    assert await _in_copy(workdir, space, "main", url) == "main"
    legacy = copy.parent / "main.views"
    _git(copy, "worktree", "add", "-q", "--detach", str(legacy / str(_USER)), "HEAD")
    (legacy / f"{_USER}.stamp").write_text("ancien")
    branch_copy = workdir.copy_dir(space, "x.views")
    for path in (legacy, branch_copy):
        _age(path, 120)
    assert await views.purge_idle(max_idle_seconds=60) == 1
    assert not legacy.exists()
    assert (branch_copy / ".git").is_dir()
    assert await _in_copy(workdir, space, "x.views", url) == "x.views"
    assert await _in_view(views, space, "main", url) == "main"
