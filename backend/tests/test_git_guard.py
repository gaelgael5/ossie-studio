"""Seconde garde des commandes git du serveur (ticket b99d19b7).

Git lance des programmes que désigne le dépôt où il travaille : ses crochets
(`.git/hooks/`), et le moniteur de fichiers de son réglage `core.fsmonitor`. Les contrôles
de la restauration refusent une archive dont un dépôt en porterait. En seconde garde, le
serveur ne lance git qu'avec des options qui l'interdisent, pour un dépôt déjà sur le disque
comme pour une forme que ces contrôles n'auraient pas prévue.

Le dépôt de ces tests porte des crochets actifs et un moniteur. Témoins inoffensifs :
chacun ne fait que créer un fichier vide dans le dossier temporaire du test.
"""

from __future__ import annotations

import ast
import asyncio
import os
import subprocess
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.backup import restore_job
from ossie_studio.doc_index.service import blob_reader, tree_listing
from ossie_studio.drafts import merge, reviews
from ossie_studio.spaces.gitcli import (
    PROTOCOL_GUARD_OPTIONS,
    git_env,
    read_blobs,
    run_git,
    show_blobs,
    show_revisions,
)
from ossie_studio.spaces.workdir import WorkdirError, WorkdirManager

# La garde telle qu'en service : sans l'interrupteur que les autres tests lèvent pour
# simuler une forge par un dépôt local (ticket A6-bis).
pytestmark = pytest.mark.usefixtures("protocoles_locaux_interdits")

SRC = Path(__file__).parent.parent / "src"
CONTENT = b"titre: Le roman\n"
HOOKS = ("post-checkout", "reference-transaction", "pre-commit", "post-commit")
# Les réglages que toute commande git du serveur force, quoi que dise le dépôt.
FORCED = {
    "core.hookspath": "/dev/null",
    "core.fsmonitor": "false",
    "safe.barerepository": "explicit",
    "protocol.file.allow": "never",
    "protocol.ext.allow": "never",
}


def _git(cwd: Path, *args: str) -> str:
    """git tel qu'une personne le lance, sans la garde : prépare le dépôt, et montre que
    son piège est armé."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd.parent),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Librairie",
        "GIT_AUTHOR_EMAIL": "librairie@example.com",
        "GIT_COMMITTER_NAME": "Librairie",
        "GIT_COMMITTER_EMAIL": "librairie@example.com",
    }
    return subprocess.check_output(["git", *args], cwd=cwd, env=env, text=True).strip()


@dataclass
class Trap:
    """Un dépôt dont les crochets et le moniteur de fichiers laissent chacun un témoin."""

    repo: Path
    env: dict[str, str]
    blob: str
    hook: Path
    monitor: Path

    def fired(self) -> list[str]:
        return [p.name for p in (self.hook, self.monitor) if p.exists()]

    def rearm(self) -> None:
        self.hook.unlink(missing_ok=True)
        self.monitor.unlink(missing_ok=True)


@pytest.fixture
def trap(tmp_path: Path) -> Trap:
    repo = tmp_path / "depot"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "livre.yaml").write_bytes(CONTENT)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "catalogue")
    found = Trap(
        repo,
        git_env(tmp_path / "home", None, "", None),
        _git(repo, "rev-parse", "HEAD:livre.yaml"),
        tmp_path / "crochet",
        tmp_path / "moniteur",
    )
    for name in HOOKS:
        hook = repo / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\n: > '{found.hook}'\n")
        hook.chmod(0o755)
    _git(repo, "config", "core.fsmonitor", f": > '{found.monitor}'; false")
    # Le piège est armé : sans la garde, git lance le crochet et le moniteur.
    _git(repo, "status", "--porcelain")
    _git(repo, "checkout", "-q", "-B", "main", "HEAD")
    assert found.fired() == ["crochet", "moniteur"]
    found.rearm()
    return found


# --- `run_git` ---------------------------------------------------------------------------


async def test_run_git_ne_lance_ni_crochet_ni_moniteur(trap: Trap) -> None:
    """Critère 3 : les commandes qui, sans la garde, lancent un crochet ou le moniteur."""
    for args in (
        ["status", "--porcelain"],
        ["checkout", "-q", "-B", "main", "HEAD"],
        ["commit", "-q", "--allow-empty", "-m", "essai"],
        ["add", "-A"],
        ["reset", "-q", "--hard", "HEAD"],
    ):
        code, _out, err = await run_git(args, trap.repo, trap.env)
        assert code == 0, err
    assert trap.fired() == []


async def test_run_git_ne_prend_pas_pour_depot_un_dossier_sans_git(tmp_path: Path) -> None:
    """Un dossier qui a la forme d'un dépôt sans dossier `.git` : ses réglages ne sont pas
    ceux qu'un contrôle a examinés. Git, lancé par le serveur, refuse d'y travailler."""
    folder = tmp_path / "espace" / "main"
    folder.mkdir(parents=True)
    _git(folder, "init", "-q", "--bare")
    monitor = tmp_path / "moniteur"
    with (folder / "config").open("a") as config:
        config.write(
            f"[core]\n\tbare = false\n\tworktree = .\n\tfsmonitor = \": > '{monitor}'; false\"\n"
        )
    (folder / "livre.yaml").write_bytes(CONTENT)
    # Sans la garde, git prend ce dossier pour dépôt et lance son moniteur.
    _git(folder, "add", "-A")
    _git(folder, "status", "--porcelain")
    assert monitor.exists()
    monitor.unlink()

    env = git_env(tmp_path / "home", None, "", None)
    for args in (["status", "--porcelain"], ["rev-parse", "--git-dir"], ["add", "-A"]):
        code, _out, _err = await run_git(args, folder, env)
        assert code != 0
    assert not monitor.exists()


# --- Les autres lancements de git --------------------------------------------------------


@pytest.fixture
def launches(trap: Trap, monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], Any]]:
    """Chaque processus lancé pendant le test : sa ligne de commande et son environnement."""
    seen: list[tuple[list[str], Any]] = []
    real_exec = asyncio.create_subprocess_exec
    real_run = subprocess.run

    async def spy_exec(*args: Any, **kwargs: Any) -> Any:
        seen.append(([str(a) for a in args], kwargs.get("env")))
        return await real_exec(*args, **kwargs)

    def spy_run(args: Any, **kwargs: Any) -> Any:
        seen.append(([str(a) for a in args], kwargs.get("env")))
        return real_run(args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy_exec)
    monkeypatch.setattr(subprocess, "run", spy_run)
    # `git merge-file` hérite du dossier courant du processus : ici, le dépôt piégé.
    monkeypatch.chdir(trap.repo)
    return seen


def _forced(argv: list[str]) -> dict[str, str]:
    """Les réglages donnés en tête d'une ligne de commande de git (`-c clé=valeur`) : le
    dernier donné l'emporte, comme pour git."""
    assert argv[0] == "git", argv
    found: dict[str, str] = {}
    rest = argv[1:]
    while rest[:1] == ["-c"]:
        key, _, value = rest[1].partition("=")
        found[key.lower()] = value
        rest = rest[2:]
    return found


async def _show_blobs(trap: Trap) -> None:
    assert await show_blobs(trap.repo, trap.env, "HEAD", ["livre.yaml"]) == {"livre.yaml": CONTENT}


async def _read_blobs(trap: Trap) -> None:
    assert await read_blobs(trap.repo, trap.env, [trap.blob]) == {trap.blob: CONTENT}


async def _show_revisions(trap: Trap) -> None:
    spec = ("HEAD", "livre.yaml")
    assert await show_revisions(trap.repo, trap.env, [spec]) == {spec: CONTENT.decode()}


async def _tree_listing(trap: Trap) -> None:
    assert await tree_listing(trap.repo, trap.env) == {"livre.yaml": trap.blob}


async def _blob_reader(trap: Trap) -> None:
    assert await blob_reader(trap.repo, trap.env)([trap.blob]) == {trap.blob: CONTENT}


async def _git_bytes(trap: Trap) -> None:
    assert await reviews._git_bytes(trap.repo, trap.env, "show", "HEAD:livre.yaml") == CONTENT


async def _merge_text(trap: Trap) -> None:
    merged = merge._merge_text(b"a\nb\n", b"a\nb\nc\n", b"z\na\nb\n")
    assert (merged.kind, merged.result) == ("text", b"z\na\nb\nc\n")


async def _prune_worktrees(trap: Trap) -> None:
    await restore_job._prune_worktrees(trap.repo, Path(trap.env["HOME"]))


@pytest.mark.parametrize(
    "launch",
    [
        _show_blobs,
        _read_blobs,
        _show_revisions,
        _tree_listing,
        _blob_reader,
        _git_bytes,
        _merge_text,
        _prune_worktrees,
    ],
)
async def test_chaque_lancement_de_git_porte_la_garde(
    trap: Trap,
    launches: list[tuple[list[str], Any]],
    launch: Callable[[Trap], Awaitable[None]],
) -> None:
    """Critère 3 : les huit lancements de git qui ne passent pas par `run_git`. Chacun rend
    ce qu'il rendait, lance git avec les réglages forcés, et ne laisse aucun témoin."""
    await launch(trap)
    assert len(launches) == 1
    argv, env = launches[0]
    assert FORCED.items() <= _forced(argv).items()
    # Les réglages personnels de git ne se lisent jamais dans le dépôt lui-même.
    assert env is None or Path(env["HOME"]) != trap.repo
    assert trap.fired() == []


async def test_run_git_porte_la_garde(trap: Trap, launches: list[tuple[list[str], Any]]) -> None:
    await run_git(["status", "--porcelain"], trap.repo, trap.env)
    assert len(launches) == 1
    assert FORCED.items() <= _forced(launches[0][0]).items()


def test_aucun_lancement_de_git_sans_la_garde() -> None:
    """Critère 3, pour les lancements à venir : dans le code du serveur, la commande `git`
    ne s'écrit qu'à un endroit, `git_argv`, qui pose la garde. Un lancement direct (premier
    argument d'un appel, ou premier élément d'une liste) fait échouer ce test."""
    direct: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            first: ast.expr | None = None
            if isinstance(node, ast.Call) and node.args:
                first = node.args[0]
            elif isinstance(node, ast.List | ast.Tuple) and node.elts:
                first = node.elts[0]
            if (
                isinstance(first, ast.Constant)
                and isinstance(first.value, str)
                and (first.value == "git" or first.value.startswith("git "))
            ):
                direct.append(path.relative_to(SRC).as_posix())
    assert direct == ["ossie_studio/spaces/gitcli.py"]


def test_l_interrupteur_de_forge_locale_reste_ferme_en_service() -> None:
    """Ticket A6-bis : l'interrupteur qui lève la garde des protocoles locaux vaut `False`
    dans le code et n'est écrit nulle part ailleurs ; seuls les tests le lèvent."""
    gitcli = (SRC / "ossie_studio" / "spaces" / "gitcli.py").read_text()
    assert "\nALLOW_LOCAL_FORGE: bool = False\n" in gitcli
    mentions = sorted(
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if "ALLOW_LOCAL_FORGE" in path.read_text()
    )
    assert mentions == ["ossie_studio/spaces/gitcli.py"]
    assert PROTOCOL_GUARD_OPTIONS == (
        "-c",
        "protocol.file.allow=never",
        "-c",
        "protocol.ext.allow=never",
    )


# --- Ticket A6-bis : aucun dépôt atteint par un protocole local -------------------------


@dataclass
class LocalRemote:
    """Une copie de travail dont le dépôt distant est un dossier du disque, piégé : son
    crochet de réception laisse un témoin."""

    copy: Path
    bare: Path
    env: dict[str, str]
    witness: Path


def _local_remote(tmp_path: Path, bare_name: str) -> LocalRemote:
    copy = tmp_path / "copie"
    copy.mkdir()
    _git(copy, "init", "-q", "-b", "main")
    (copy / "livre.yaml").write_bytes(CONTENT)
    _git(copy, "add", "-A")
    _git(copy, "commit", "-q", "-m", "catalogue")
    bare = copy / bare_name
    _git(copy, "init", "-q", "--bare", bare_name)
    witness = tmp_path / "temoin"
    for name in ("pre-receive", "post-receive", "update", "post-update"):
        hook = bare / "hooks" / name
        hook.write_text(f"#!/bin/sh\n: > '{witness}'\n")
        hook.chmod(0o755)
    return LocalRemote(copy, bare, git_env(tmp_path / "home", None, "", None), witness)


# Les formes d'adresse : relative, absolue, `file://`, et aucune section `remote` (git
# prend alors le nom `origin` pour un chemin).
_ADDRESSES: list[tuple[str, Callable[[LocalRemote], str | None]]] = [
    ("depot", lambda r: "depot"),
    ("depot", lambda r: str(r.bare)),
    ("depot", lambda r: f"file://{r.bare}"),
    ("origin", lambda r: None),
]


@pytest.fixture(params=range(len(_ADDRESSES)), ids=["relative", "absolue", "file", "sans-remote"])
def local_remote(request: pytest.FixtureRequest, tmp_path: Path) -> LocalRemote:
    bare_name, address = _ADDRESSES[request.param]
    remote = _local_remote(tmp_path, bare_name)
    url = address(remote)
    if url is not None:
        _git(remote.copy, "remote", "add", "origin", url)
    # Le piège est armé : sans la garde, pousser lance le crochet du dossier local.
    _git(remote.copy, "push", "-q", "origin", "HEAD:refs/heads/armement")
    assert remote.witness.exists()
    remote.witness.unlink()
    return remote


async def test_aucun_depot_local_atteint_par_git(local_remote: LocalRemote) -> None:
    """Critères 1 et 2 : pousser, aller chercher, cloner et lister vers un dossier du
    disque échouent, et aucun crochet de ce dossier n'est lancé."""
    remote = local_remote
    for args in (
        ["push", "-q", "origin", "HEAD:refs/heads/main"],
        ["fetch", "-q", "origin"],
        ["ls-remote", "origin"],
    ):
        code, _out, err = await run_git(args, remote.copy, remote.env)
        assert code != 0, args
        assert "not allowed" in err, err
    code, _out, err = await run_git(
        ["clone", "-q", str(remote.bare), "clone"], remote.copy.parent, remote.env
    )
    assert code != 0 and "not allowed" in err, err
    assert not (remote.copy.parent / "clone").exists()
    assert not remote.witness.exists()


async def test_aucune_commande_lancee_par_une_adresse_ext(tmp_path: Path) -> None:
    """Une adresse `ext::` ferait lancer une commande par git : refusée elle aussi."""
    remote = _local_remote(tmp_path, "depot")
    _git(remote.copy, "remote", "add", "origin", f"ext::sh -c touch\\ {remote.witness}")
    code, _out, err = await run_git(["fetch", "-q", "origin"], remote.copy, remote.env)
    assert code != 0 and "not allowed" in err, err
    assert not remote.witness.exists()


async def test_echec_par_le_chemin_d_erreur_de_la_copie_de_travail(tmp_path: Path) -> None:
    """Critère 3 : l'échec suit le chemin d'erreur existant (`WorkdirError`)."""
    remote = _local_remote(tmp_path, "depot")
    _git(remote.copy, "push", "-q", str(remote.bare), "HEAD:refs/heads/main")
    remote.witness.unlink()
    manager = WorkdirManager(tmp_path / "volume")
    with pytest.raises(WorkdirError):
        await manager.create_base_branch(
            uuid.uuid4(), "work/principale", f"file://{remote.bare}", "x", None
        )
    assert not remote.witness.exists()
