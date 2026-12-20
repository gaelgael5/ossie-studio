from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from ossie_studio.forges.azure import AzureDevOpsStrategy
from ossie_studio.forges.github import GitHubStrategy
from ossie_studio.forges.gitlab import GitLabStrategy
from ossie_studio.sources.download import SourceDownloader, SourceDownloadError


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.email=a@a", "-c", "user.name=a", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def _make_repo(tmp_path: Path) -> tuple[str, Path]:
    """Crée un dépôt bare avec une branche main (un commit) et une copie de
    travail pour le faire évoluer. Rend l'URL file:// et la copie."""
    bare = tmp_path / "src.git"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    work = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    (work / "a.txt").write_text("un", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "initial")
    _git(work, "remote", "add", "origin", str(bare))
    _git(work, "push", "-q", "origin", "main")
    return f"file://{bare}", work


def _head(work: Path, branch: str) -> str:
    return _git(work, "rev-parse", branch)


@pytest.fixture
def downloader(tmp_path: Path) -> SourceDownloader:
    return SourceDownloader(tmp_path / "volume")


async def test_clone_premiere_descente(downloader: SourceDownloader, tmp_path: Path) -> None:
    url, work = _make_repo(tmp_path)
    space = uuid.uuid4()
    sha = await downloader.download(space, "api", url, "main", "x", None)
    assert sha == _head(work, "main")
    # Le code est présent sur le volume.
    assert (tmp_path / "volume" / str(space) / "api" / "a.txt").read_text() == "un"


async def test_descente_idempotente(downloader: SourceDownloader, tmp_path: Path) -> None:
    url, _ = _make_repo(tmp_path)
    space = uuid.uuid4()
    first = await downloader.download(space, "api", url, "main", "x", None)
    second = await downloader.download(space, "api", url, "main", "x", None)
    assert first == second


async def test_branche_avance(downloader: SourceDownloader, tmp_path: Path) -> None:
    url, work = _make_repo(tmp_path)
    space = uuid.uuid4()
    first = await downloader.download(space, "api", url, "main", "x", None)
    (work / "b.txt").write_text("deux", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "second")
    _git(work, "push", "-q", "origin", "main")
    second = await downloader.download(space, "api", url, "main", "x", None)
    assert second != first
    assert second == _head(work, "main")


async def test_changement_de_branche(downloader: SourceDownloader, tmp_path: Path) -> None:
    url, work = _make_repo(tmp_path)
    _git(work, "checkout", "-q", "-b", "develop")
    (work / "c.txt").write_text("trois", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "dev")
    _git(work, "push", "-q", "origin", "develop")
    space = uuid.uuid4()
    await downloader.download(space, "api", url, "main", "x", None)
    on_dev = await downloader.download(space, "api", url, "develop", "x", None)
    assert on_dev == _head(work, "develop")


# Bug fc2a3ea0 : la copie suit l'adresse que donne le manifeste au moment de la descente.


async def test_changement_de_depot_descend_le_nouveau_sans_appeler_l_ancien(
    downloader: SourceDownloader, tmp_path: Path
) -> None:
    url_a, _ = _make_repo(tmp_path / "a")
    url_b, work_b = _make_repo(tmp_path / "b")
    (work_b / "a.txt").write_text("depot B", encoding="utf-8")
    _git(work_b, "commit", "-q", "-am", "B")
    _git(work_b, "push", "-q", "origin", "main")
    space = uuid.uuid4()
    await downloader.download(space, "erp", url_a, "main", "x", None)
    # A disparaît : tout appel git vers lui échouerait (le jeton de la nouvelle
    # connexion ne doit pas partir vers l'ancien hôte).
    shutil.rmtree(tmp_path / "a" / "src.git")
    sha = await downloader.download(space, "erp", url_b, "main", "x", None)
    assert sha == _head(work_b, "main")
    workdir = downloader.source_path(space, "erp")
    assert (workdir / "a.txt").read_text() == "depot B"
    assert _git(workdir, "config", "--get", "remote.origin.url") == url_b


async def test_changement_de_depot_marque_jusqu_a_la_collecte_suivante(
    downloader: SourceDownloader, tmp_path: Path
) -> None:
    """Ticket 1cd69f74 : un reclonage depuis un autre dépôt est marqué, jusqu'à ce qu'une
    collecte en prenne acte. Ni un changement de branche seule, ni une adresse inchangée ne
    le marquent ; la suppression de la source retire la marque."""
    url_a, work_a = _make_repo(tmp_path / "a")
    url_b, _ = _make_repo(tmp_path / "b")
    _git(work_a, "checkout", "-q", "-b", "develop")
    _git(work_a, "push", "-q", "origin", "develop")
    space = uuid.uuid4()
    await downloader.download(space, "erp", url_a, "main", "x", None)
    await downloader.download(space, "erp", url_a, "develop", "x", None)
    assert not downloader.repo_changed(space, "erp")
    await downloader.download(space, "erp", url_b, "main", "x", None)
    assert downloader.repo_changed(space, "erp")
    await downloader.download(space, "erp", url_b, "main", "x", None)
    assert downloader.repo_changed(space, "erp")  # gardée jusqu'à la collecte
    downloader.acknowledge_repo_change(space, "erp")
    assert not downloader.repo_changed(space, "erp")
    await downloader.download(space, "erp", url_a, "main", "x", None)
    await downloader.remove(space, "erp")
    assert not downloader.repo_changed(space, "erp")


async def test_adresse_inchangee_met_a_jour_sans_recloner(
    downloader: SourceDownloader, tmp_path: Path
) -> None:
    url, _ = _make_repo(tmp_path)
    space = uuid.uuid4()
    await downloader.download(space, "api", url, "main", "x", None)
    marker = downloader.source_path(space, "api") / ".git" / "ossie-test-marker"
    marker.write_text("même copie", encoding="utf-8")
    await downloader.download(space, "api", url, "main", "x", None)
    assert marker.exists()  # pas de reclonage : la copie est la même


async def test_nouveau_depot_injoignable_ne_garde_pas_l_ancienne_copie(
    downloader: SourceDownloader, tmp_path: Path
) -> None:
    url_a, _ = _make_repo(tmp_path)
    space = uuid.uuid4()
    await downloader.download(space, "erp", url_a, "main", "x", None)
    with pytest.raises(SourceDownloadError) as exc:
        await downloader.download(space, "erp", f"file://{tmp_path}/absent.git", "main", "x", None)
    assert exc.value.code in {"repo_not_found", "forge_unreachable", "auth_failed"}
    # Rien qui pointe encore vers A sous un manifeste qui dit B.
    assert not downloader.source_path(space, "erp").exists()


async def test_branche_inexistante_refuse(downloader: SourceDownloader, tmp_path: Path) -> None:
    url, _ = _make_repo(tmp_path)
    with pytest.raises(SourceDownloadError) as exc:
        await downloader.download(uuid.uuid4(), "api", url, "absente", "x", None)
    assert exc.value.code == "branch_not_found"


@pytest.mark.parametrize("first", [False, True], ids=["mise_a_jour", "clone"])
async def test_branche_jamais_lue_comme_une_option(
    downloader: SourceDownloader, tmp_path: Path, first: bool
) -> None:
    """Ticket 65931471 : une branche `--upload-pack=…` (manifeste poussé hors d'Ossie)
    n'est pas une option de git, au clone comme à la mise à jour : rien n'est exécuté."""
    url, _ = _make_repo(tmp_path)
    space = uuid.uuid4()
    if not first:
        await downloader.download(space, "api", url, "main", "x", None)
    witness = tmp_path / "PWNED"
    with pytest.raises(SourceDownloadError):
        await downloader.download(space, "api", url, f"--upload-pack=touch {witness}", "x", None)
    assert not witness.exists()


async def test_copie_corrompue_reclone(downloader: SourceDownloader, tmp_path: Path) -> None:
    url, work = _make_repo(tmp_path)
    space = uuid.uuid4()
    await downloader.download(space, "api", url, "main", "x", None)
    # On casse la copie : .git présent mais illisible.
    git_dir = tmp_path / "volume" / str(space) / "api" / ".git"
    shutil.rmtree(git_dir)
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("corrompu", encoding="utf-8")
    sha = await downloader.download(space, "api", url, "main", "x", None)
    assert sha == _head(work, "main")


async def test_suppression_retire_le_code(downloader: SourceDownloader, tmp_path: Path) -> None:
    url, _ = _make_repo(tmp_path)
    space = uuid.uuid4()
    await downloader.download(space, "api", url, "main", "x", None)
    workdir = tmp_path / "volume" / str(space) / "api"
    assert workdir.exists()
    await downloader.remove(space, "api")
    assert not workdir.exists()


async def test_slug_traversant_refuse(downloader: SourceDownloader) -> None:
    with pytest.raises(SourceDownloadError) as exc:
        await downloader.download(uuid.uuid4(), "../evil", "file:///x", "main", "x", None)
    assert exc.value.code == "slug_invalid"


def test_git_clone_url() -> None:
    assert GitHubStrategy().git_clone_url("https://github.com", "org/repo") == (
        "https://github.com/org/repo.git"
    )
    assert GitLabStrategy().git_clone_url("https://gitlab.com/", "grp/proj") == (
        "https://gitlab.com/grp/proj.git"
    )
    assert AzureDevOpsStrategy().git_clone_url("https://dev.azure.com/org", "projet/depot") == (
        "https://dev.azure.com/org/projet/_git/depot"
    )


@pytest.fixture
def silent_forge() -> Iterator[str]:
    """Une « forge » qui accepte la connexion puis ne répond plus jamais (transfert
    figé, coupure sans fermeture) : l'adresse d'un dépôt chez elle."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        server.settimeout(0.2)
        while not stop.is_set():
            try:
                held.append(server.accept()[0])  # gardée ouverte, jamais servie
            except TimeoutError:
                continue

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.getsockname()[1]}/org/depot.git"
    stop.set()
    thread.join()
    for conn in held:
        conn.close()
    server.close()


@pytest.mark.parametrize("stall", [2, 3600], ids=["sans_progres", "delai_global"])
async def test_clone_fige_arrete_au_bout_du_delai_et_libere_la_source(
    tmp_path: Path, silent_forge: str, stall: int
) -> None:
    """Ticket 3abe7ca7 : une forge qui cesse de répondre pendant le clone ne laisse pas
    la descente « en cours » sans fin. Le transfert sans progrès est arrêté au bout de
    `stall` secondes (réglage de git) ; à défaut, le délai global tue le processus.
    L'échec porte un code stable, et la source est libérée : une nouvelle descente
    démarre (et échoue de même) au lieu d'attendre le verrou."""
    downloader = SourceDownloader(tmp_path / "volume", git_timeout=3, git_stall_seconds=stall)
    space = uuid.uuid4()
    for _ in range(2):
        started = time.monotonic()
        with pytest.raises(SourceDownloadError) as exc:
            await downloader.download(space, "s", silent_forge, "main", "u", "jeton")
        assert exc.value.code == "forge_unreachable"
        assert time.monotonic() - started < 20
    assert not (tmp_path / "volume" / str(space) / "s").exists()


async def test_fetch_fige_arrete_et_copie_gardee(tmp_path: Path, silent_forge: str) -> None:
    """Ticket 3abe7ca7 : même garantie à la mise à jour d'une copie existante (fetch) ;
    la copie descendue n'est pas touchée."""
    url, _work = _make_repo(tmp_path)
    downloader = SourceDownloader(tmp_path / "volume", git_timeout=3, git_stall_seconds=3600)
    space = uuid.uuid4()
    first = await downloader.download(space, "s", url, "main", "u", None)
    copy = tmp_path / "volume" / str(space) / "s"
    # La forge de la copie se fige. L'adresse demandée est la même que celle de la copie :
    # depuis le ticket fc2a3ea0, une adresse différente fait recloner au lieu de `fetch`.
    _git(copy, "remote", "set-url", "origin", silent_forge)
    started = time.monotonic()
    with pytest.raises(SourceDownloadError) as exc:
        await downloader.download(space, "s", silent_forge, "main", "u", None)
    assert exc.value.code == "forge_unreachable"
    assert time.monotonic() - started < 20
    assert _git(copy, "rev-parse", "HEAD") == first


async def test_clone_arrete_par_la_personne_git_tue_copie_partielle_retiree_verrou_rendu(
    tmp_path: Path, silent_forge: str
) -> None:
    """Décision de Gael (ticket 3abe7ca7) : « Arrêter la collecte » annule la tâche pendant
    un clone figé. git est tué (jamais laissé orphelin, interdit du ticket), le clone
    partiel retiré et le verrou de la source rendu, sans attendre les délais."""
    downloader = SourceDownloader(tmp_path / "volume", git_timeout=3600, git_stall_seconds=3600)
    space = uuid.uuid4()
    target = tmp_path / "volume" / str(space) / "s"
    port = silent_forge.split(":")[2].split("/")[0]
    task = asyncio.create_task(downloader.download(space, "s", silent_forge, "main", "u", "j"))
    for _ in range(100):  # le clone a démarré : un git parle à la forge muette
        await asyncio.sleep(0.1)
        if _git_processes(port):
            break
    assert _git_processes(port), "le clone n'a pas démarré"
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 10
    assert _git_processes(port) == []
    assert not target.exists()
    assert not downloader._lock(str(target)).locked()


async def test_fetch_arrete_par_la_personne_copie_retiree_la_suivante_reclone(
    tmp_path: Path, silent_forge: str
) -> None:
    """Même arrêt pendant la mise à jour d'une copie : git tué peut y laisser un verrou que
    la santé locale ne voit pas ; la copie est retirée et la descente suivante reclone."""
    url, _work = _make_repo(tmp_path)
    downloader = SourceDownloader(tmp_path / "volume", git_timeout=3600, git_stall_seconds=3600)
    space = uuid.uuid4()
    first = await downloader.download(space, "s", url, "main", "u", None)
    copy = tmp_path / "volume" / str(space) / "s"
    _git(copy, "remote", "set-url", "origin", silent_forge)
    port = silent_forge.split(":")[2].split("/")[0]
    task = asyncio.create_task(downloader.download(space, "s", silent_forge, "main", "u", None))
    for _ in range(100):
        await asyncio.sleep(0.1)
        if _git_processes(port):
            break
    assert _git_processes(port), "le fetch n'a pas démarré"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _git_processes(port) == []
    assert not copy.exists() and not downloader._lock(str(copy)).locked()
    assert await downloader.download(space, "s", url, "main", "u", None) == first


def _git_processes(port: str) -> list[str]:
    """Les processus qui parlent à la forge muette, lus dans /proc (le conteneur du banc
    n'a pas `pgrep`)."""
    found: list[str] = []
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            text = cmdline.read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue  # processus terminé entre-temps
        if f"127.0.0.1:{port}" in text:
            found.append(cmdline.parent.name)
    return found
