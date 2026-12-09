"""Lectures de la copie publiée par le brouillon (`drafts/workdir.py`) : versions d'un
objet pour la fusion (ticket e8ad7ffa)."""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.drafts.store import DraftObject
from ossie_studio.drafts.workdir import DraftWorkdir, ObjectVersions
from ossie_studio.spaces.workdir import WorkdirManager

BRANCH = "main"
_GIT_ID = ["-c", "user.email=a@a", "-c", "user.name=a"]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _forge(tmp_path: Path, count: int) -> tuple[str, dict[str, str]]:
    """Une forge dont `main` a deux commits : `a.txt` y change (v1 puis v2), et `count`
    fichiers `f/<i>.txt`, un binaire et un fichier vide. Rend l'URL et les empreintes
    (`a.txt@v1` : l'ancienne version de `a.txt`)."""
    bare, seed = tmp_path / "forge.git", tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", BRANCH, "--bare", str(bare)], check=True)
    subprocess.run(["git", "init", "-q", "-b", BRANCH, str(seed)], check=True)
    (seed / "a.txt").write_text("v1\n")
    _git(seed, "add", "-A")
    _git(seed, *_GIT_ID, "commit", "-q", "-m", "v1")
    blobs = {"a.txt@v1": _git(seed, "rev-parse", "HEAD:a.txt")}
    (seed / "a.txt").write_text("v2\n")
    (seed / "f").mkdir()
    for i in range(count):
        (seed / "f" / f"{i}.txt").write_text(f"fichier {i}\n")
    (seed / "bin.dat").write_bytes(bytes(range(256)) + b"\n\0\n")
    (seed / "vide.txt").write_bytes(b"")
    _git(seed, "add", "-A")
    _git(seed, *_GIT_ID, "commit", "-q", "-m", "v2")
    _git(seed, "push", "-q", str(bare), BRANCH)
    for path in ("a.txt", "bin.dat", "vide.txt", *(f"f/{i}.txt" for i in range(count))):
        blobs[path] = _git(seed, "rev-parse", f"HEAD:{path}")
    return f"file://{bare}", blobs


def _workdir(tmp_path: Path) -> DraftWorkdir:
    # `object_versions` ne lit que la copie publiée : ni vues, ni base de données.
    return DraftWorkdir(
        WorkdirManager(tmp_path / "vol"),
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        uuid.uuid4(),
        uuid.uuid4(),
    )


def _count_cat_file(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Les processus `git cat-file` lancés (tous les modules passent par asyncio)."""
    seen: list[tuple[str, ...]] = []
    real = asyncio.create_subprocess_exec

    async def counting(*args: Any, **kwargs: Any) -> Any:
        if "cat-file" in args:
            seen.append(tuple(str(a) for a in args))
        return await real(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", counting)
    return seen


async def _versions(
    tmp_path: Path, url: str, objects: list[DraftObject]
) -> dict[str, ObjectVersions]:
    return await _workdir(tmp_path).object_versions(
        uuid.uuid4(), BRANCH, url, "x", None, objects
    )


async def test_object_versions_lecture_groupee_nombre_de_processus_constant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 1 : 60 suppressions → les contenus sont lus en un processus `git
    cat-file`, pas deux par objet."""
    url, blobs = _forge(tmp_path, 60)
    objects = [DraftObject(f"f/{i}.txt", blobs[f"f/{i}.txt"], None) for i in range(60)]
    seen = _count_cat_file(monkeypatch)
    versions = await _versions(tmp_path, url, objects)
    assert len(seen) == 1
    assert versions["f/7.txt"] == ObjectVersions(blobs["f/7.txt"], b"fichier 7\n", b"fichier 7\n")


async def test_object_versions_valeurs_inchangees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critères 2 et 3 : contenu publié et de base, binaire, vide, créé (base absente),
    base changée côté publié, absent côté publié, base inconnue de la copie."""
    url, blobs = _forge(tmp_path, 1)
    unknown = "0123456789abcdef0123456789abcdef01234567"
    objects = [
        DraftObject("a.txt", blobs["a.txt@v1"], b"mien\n"),
        DraftObject("bin.dat", blobs["bin.dat"], None),
        DraftObject("vide.txt", blobs["vide.txt"], b"x"),
        DraftObject("nouveau.txt", None, b"n\n"),
        DraftObject("f/0.txt", unknown, b"y"),
        DraftObject("disparu.txt", blobs["vide.txt"], None),
    ]
    versions = await _versions(tmp_path, url, objects)
    assert versions == {
        "a.txt": ObjectVersions(blobs["a.txt"], b"v2\n", b"v1\n"),
        "bin.dat": ObjectVersions(
            blobs["bin.dat"], bytes(range(256)) + b"\n\0\n", bytes(range(256)) + b"\n\0\n"
        ),
        "vide.txt": ObjectVersions(blobs["vide.txt"], b"", b""),
        "nouveau.txt": ObjectVersions(None, None, None),
        "f/0.txt": ObjectVersions(blobs["f/0.txt"], b"fichier 0\n", None),
        "disparu.txt": ObjectVersions(None, None, b""),
    }


async def test_object_versions_brouillon_vide_aucun_appel_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 4 : brouillon vide, aucun processus git."""
    url, _blobs = _forge(tmp_path, 1)
    seen: list[object] = []

    async def forbidden(*args: Any, **_kwargs: Any) -> Any:
        seen.append(args)
        raise AssertionError("aucun processus git attendu")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    assert await _versions(tmp_path, url, []) == {}
    assert seen == []


# --- Brouillon très volumineux (ticket docflow b74745bf) ------------------------------------

# 30 000 chemins de 100 octets : 3 Mio d'arguments, au-delà d'`ARG_MAX` (2 Mio sous Linux).
_HUGE = [f"nouveau/{i:05d}/{'x' * 80}.txt" for i in range(30_000)]


def _count_ls_tree(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Le nombre d'arguments de chaque processus `git ls-tree` lancé."""
    seen: list[int] = []
    real = asyncio.create_subprocess_exec

    async def counting(*args: Any, **kwargs: Any) -> Any:
        if "ls-tree" in args:
            seen.append(len(args))
        return await real(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", counting)
    return seen


async def test_object_versions_30000_chemins_aboutit_par_lots_bornes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket b74745bf : tous les chemins en arguments d'un seul `ls-tree` dépassaient
    `ARG_MAX` (« Argument list too long », 500). La lecture aboutit, mêmes valeurs qu'en
    petit, et le nombre de processus reste proportionnel au nombre de lots."""
    assert sum(len(p) + 1 for p in _HUGE) > 2 * 1024 * 1024
    url, blobs = _forge(tmp_path, 1)
    objects = [
        DraftObject("a.txt", blobs["a.txt@v1"], b"mien\n"),
        *(DraftObject(p, None, b"n\n") for p in _HUGE),
        DraftObject("f/0.txt", blobs["f/0.txt"], None),
    ]
    seen = _count_ls_tree(monkeypatch)

    versions = await _versions(tmp_path, url, objects)

    assert len(versions) == len(objects)
    assert versions["a.txt"] == ObjectVersions(blobs["a.txt"], b"v2\n", b"v1\n")
    assert versions["f/0.txt"] == ObjectVersions(blobs["f/0.txt"], b"fichier 0\n", b"fichier 0\n")
    assert versions[_HUGE[12_345]] == ObjectVersions(None, None, None)
    assert 1 < len(seen) <= 40


async def test_published_blobs_30000_chemins_aboutit(tmp_path: Path) -> None:
    url, blobs = _forge(tmp_path, 1)
    found = await _workdir(tmp_path).published_blobs(
        uuid.uuid4(), BRANCH, url, "x", None, ["a.txt", *_HUGE, "vide.txt"]
    )
    assert found == {"a.txt": blobs["a.txt"], "vide.txt": blobs["vide.txt"]}
