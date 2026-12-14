from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest

from ossie_studio.spaces.workdir import (
    PublishObject,
    WorkdirError,
    WorkdirManager,
    write_objects,
)


def _seed_bare(tmp_path: Path, name: str = "repo") -> str:
    bare = tmp_path / f"{name}.git"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    work = tmp_path / f"seed_{name}"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    for args in (
        ["-c", "user.email=a@a", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "i"],
        ["remote", "add", "origin", str(bare)],
        ["push", "-q", "origin", "main"],
    ):
        subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True)
    return f"file://{bare}"


def _refs(url: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-remote", url.removeprefix("file://")],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(line.split("\t")[1] for line in out.splitlines() if "\t" in line)


async def test_create_base_pose_arborescence(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    assert "refs/heads/work/principale" in _refs(url)


async def test_base_existante_rejetee(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    with pytest.raises(WorkdirError) as exc:
        await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    assert exc.value.code == "branch_exists"


async def test_child_depuis_la_base(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    await manager.create_child_branch(space_id, "work/principale", "work/feature-a", url, "x", None)
    assert "refs/heads/work/feature-a" in _refs(url)


async def test_child_sans_base_introuvable(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    with pytest.raises(WorkdirError) as exc:
        await manager.create_child_branch(uuid.uuid4(), "absente", "f", url, "x", None)
    assert exc.value.code == "branch_not_found"


async def test_depot_injoignable_signale_l_acces(tmp_path: Path) -> None:
    manager = WorkdirManager(tmp_path / "vol")
    with pytest.raises(WorkdirError) as exc:
        await manager.create_base_branch(
            uuid.uuid4(), "p", f"file://{tmp_path / 'absent.git'}", "x", None
        )
    assert exc.value.code == "repo_access_lost"


def _write(relpath: str, text: str):
    def write(workdir: Path) -> None:
        target = workdir / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    return write


def _advance_forge(tmp_path: Path, url: str, ref: str, name: str) -> None:
    # Fait avancer la branche directement sur la forge (autre contributeur),
    # pour éprouver la réconciliation et le refus de publication.
    bare = url.removeprefix("file://")
    clone = tmp_path / f"other_{name}"
    subprocess.run(["git", "clone", "-q", bare, str(clone)], check=True, capture_output=True)
    for args in (
        ["-c", "protocol.version=0", "fetch", "-q", "origin", ref],
        ["checkout", "-q", "-B", ref, "FETCH_HEAD"],
    ):
        subprocess.run(["git", "-C", str(clone), *args], check=True, capture_output=True)
    (clone / f"{name}.txt").write_text("forge")
    for args in (
        ["add", "-A"],
        ["-c", "user.email=f@f", "-c", "user.name=f", "commit", "-q", "-m", "forge"],
        ["-c", "protocol.version=0", "push", "-q", "origin", ref],
    ):
        subprocess.run(["git", "-C", str(clone), *args], check=True, capture_output=True)


def _clone_file(tmp_path: Path, url: str, ref: str, relpath: str, name: str) -> str:
    bare = url.removeprefix("file://")
    clone = tmp_path / f"read_{name}"
    subprocess.run(
        ["git", "clone", "-q", "-b", ref, bare, str(clone)], check=True, capture_output=True
    )
    return (clone / relpath).read_text()


def _push_tag(tmp_path: Path, url: str, tagname: str, annotated: bool, name: str) -> None:
    # Pose un tag « à la main » sur la tête de la racine, sur la forge.
    bare = url.removeprefix("file://")
    clone = tmp_path / f"tagger_{name}"
    subprocess.run(["git", "clone", "-q", bare, str(clone)], check=True, capture_output=True)
    make = (
        ["-c", "user.email=t@t", "-c", "user.name=t", "tag", "-a", tagname, "-m", "manuel", "HEAD"]
        if annotated
        else ["tag", tagname, "HEAD"]
    )
    push = ["-c", "protocol.version=0", "push", "-q", "origin", f"refs/tags/{tagname}"]
    for args in (make, push):
        subprocess.run(["git", "-C", str(clone), *args], check=True, capture_output=True)


async def test_tag_version_cree_un_tag_annote(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    created = await manager.tag_version(
        space_id, "work/principale", url, "x", None, "Première", "Alice", "alice@example.org"
    )
    assert created.number == 1
    assert created.already_exists is False
    assert "refs/tags/version/1" in _refs(url)

    listed = await manager.list_versions(space_id, "work/principale", url, "x", None)
    assert len(listed) == 1
    assert listed[0].number == 1
    assert listed[0].label == "Première"
    assert listed[0].author == "Alice"


async def test_tag_version_rien_a_figer(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    await manager.tag_version(space_id, "work/principale", url, "x", None, "A", "Alice", "a@a")
    # Même tête, autre libellé : rien de neuf à figer.
    with pytest.raises(WorkdirError) as exc:
        await manager.tag_version(space_id, "work/principale", url, "x", None, "B", "Alice", "a@a")
    assert exc.value.code == "nothing_to_version"


async def test_tag_version_rejeu_signale(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    await manager.tag_version(space_id, "work/principale", url, "x", None, "A", "Alice", "a@a")
    # Même tête, même libellé : sans effet, signalé.
    again = await manager.tag_version(
        space_id, "work/principale", url, "x", None, "A", "Alice", "a@a"
    )
    assert again.number == 1
    assert again.already_exists is True


async def test_tag_version_numero_suit_le_depot(tmp_path: Path) -> None:
    url = _seed_bare(tmp_path)
    # Un tag version/5 posé à la main (léger) : le numéro suivant suit le dépôt,
    # et le tag léger est ignoré au listage.
    _push_tag(tmp_path, url, "version/5", annotated=False, name="m5")
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    created = await manager.tag_version(
        space_id, "work/principale", url, "x", None, "Six", "Alice", "a@a"
    )
    assert created.number == 6
    listed = await manager.list_versions(space_id, "work/principale", url, "x", None)
    assert [v.number for v in listed] == [6]


async def test_tag_version_ignore_les_etiquettes_finissant_par_version(tmp_path: Path) -> None:
    """Ticket 99f13024 (écarté) : `ls-remote --tags origin version/*` compare la fin du
    nom et rend aussi `refs/tags/autre/version/7` ; seul le nom exact `version/<n>`
    compte, ni pour le numéro suivant ni au listage."""
    url = _seed_bare(tmp_path)
    _push_tag(tmp_path, url, "autre/version/7", annotated=True, name="autre7")
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    assert "refs/tags/autre/version/7" in _refs(url)
    created = await manager.tag_version(
        space_id, "work/principale", url, "x", None, "Un", "Alice", "a@a"
    )
    assert created.number == 1
    listed = await manager.list_versions(space_id, "work/principale", url, "x", None)
    assert [v.number for v in listed] == [1]


async def test_tag_version_numero_pris_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    await manager.tag_version(space_id, "work/principale", url, "x", None, "A", "Alice", "a@a")
    # La tête avance sur la forge (sinon « rien à figer »).
    _advance_forge(tmp_path, url, "work/principale", "x")

    async def _stale(*_args: object, **_kwargs: object) -> list[int]:
        return []  # vue périmée : le manager croit que le numéro 1 est libre

    monkeypatch.setattr(manager, "_remote_version_numbers", _stale)
    with pytest.raises(WorkdirError) as exc:
        await manager.tag_version(space_id, "work/principale", url, "x", None, "B", "Alice", "a@a")
    assert exc.value.code == "version_taken"
    # Le tag reste tel quel sur la forge (push sans force, aucune réécriture).
    assert "refs/tags/version/1" in _refs(url)


async def test_copie_de_lecture_jette_les_commits_locaux_herites(tmp_path: Path) -> None:
    # Transition depuis l'ancien modèle : une copie qui porte un commit local non
    # publié est réalignée sur la forge (le commit est jeté, et journalisé).
    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "work/principale", url, "x", None)
    copy = manager.copy_dir(space_id, "work/principale")
    (copy / "local.txt").write_text("hérité")
    _local_commit(copy)
    _advance_forge(tmp_path, url, "work/principale", "x")
    seen = await manager.read_branch(
        space_id, "work/principale", url, "x", None, lambda wc: sorted(p.name for p in wc.iterdir())
    )
    assert "local.txt" not in seen
    assert "x.txt" in seen  # la tête distante est bien là


def _local_commit(copy: Path) -> None:
    for args in (
        ["add", "-A"],
        ["-c", "user.email=a@a", "-c", "user.name=a", "commit", "-q", "-m", "hérité"],
    ):
        subprocess.run(["git", "-C", str(copy), *args], check=True, capture_output=True)


# --- Liens symboliques du dépôt de l'espace (ticket 280c9dc9) ---------------------------
# Un objet publié ne s'écrit jamais à travers un lien que git a recréé dans l'arbre.


def _seed_bare_with(tmp_path: Path, populate: Callable[[Path], None]) -> str:
    """Une forge dont `main` porte ce que `populate` pose (de vrais liens symboliques)."""
    bare = tmp_path / "liens.git"
    seed = tmp_path / "seed_liens"
    subprocess.run(["git", "init", "-q", "-b", "main", "--bare", str(bare)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    (seed / "governance").mkdir()
    (seed / "governance" / "tags.yaml").write_text("tags: []\n")
    populate(seed)
    for args in (
        ["add", "-A"],
        ["-c", "user.email=a@a", "-c", "user.name=a", "commit", "-q", "-m", "i"],
        ["push", "-q", str(bare), "main"],
    ):
        subprocess.run(["git", "-C", str(seed), *args], check=True, capture_output=True)
    return f"file://{bare}"


def _tree_with_link(tmp_path: Path) -> tuple[Path, Path]:
    """Un arbre de travail déjà extrait avec un lien de fichier et un dossier lié, et le
    dossier du serveur qu'ils désignent."""
    outside = tmp_path / "serveur"
    outside.mkdir()
    (outside / "askpass.sh").write_text("intact\n")
    root = tmp_path / "arbre"
    (root / "governance").mkdir(parents=True)
    os.symlink(str(outside / "askpass.sh"), root / "governance" / "regles.yaml")
    os.symlink(str(outside), root / "lie")
    os.symlink(str(outside / "pas-encore"), root / "governance" / "casse.yaml")
    return root, outside


@pytest.mark.parametrize(
    "path",
    ["governance/regles.yaml", "lie/a.yaml", "lie/sous/a.yaml", "governance/casse.yaml"],
    ids=["fichier_lie", "dossier_parent_lie", "sous_dossier_d_un_lien", "lien_casse"],
)
def test_write_objects_a_travers_un_lien_refuse_sans_rien_ecrire(
    tmp_path: Path, path: str
) -> None:
    root, outside = _tree_with_link(tmp_path)
    objects = [
        PublishObject("governance/avant.yaml", None, b"a: 1\n"),
        PublishObject(path, None, b"#!/bin/sh\necho PWNED\n"),
    ]
    with pytest.raises(WorkdirError) as exc:
        write_objects(root, objects)
    assert exc.value.code == "draft_path_invalid"
    assert (outside / "askpass.sh").read_text() == "intact\n"
    assert sorted(p.name for p in outside.iterdir()) == ["askpass.sh"]
    # Refus en entier : l'objet sain qui précède n'est pas écrit non plus.
    assert not (root / "governance" / "avant.yaml").exists()


def test_write_objects_suppression_a_travers_un_lien_refusee(tmp_path: Path) -> None:
    """Supprimer à travers un dossier lié est refusé ; supprimer le lien lui-même est
    permis (décision de Gael du 11/12/2026, ticket 15e80eea) : sa cible reste intacte."""
    root, outside = _tree_with_link(tmp_path)
    with pytest.raises(WorkdirError) as exc:
        write_objects(root, [PublishObject("lie/askpass.sh", "0" * 40, None)])
    assert exc.value.code == "draft_path_invalid"
    assert (root / "governance" / "regles.yaml").is_symlink()
    write_objects(root, [PublishObject("governance/regles.yaml", "0" * 40, None)])
    assert not (root / "governance" / "regles.yaml").is_symlink()
    assert not (root / "governance" / "regles.yaml").exists()
    assert (outside / "askpass.sh").read_text() == "intact\n"


def test_write_objects_fichiers_ordinaires_ecrits_et_supprimes(tmp_path: Path) -> None:
    root, _outside = _tree_with_link(tmp_path)
    (root / "governance" / "ancien.yaml").write_text("x\n")
    write_objects(
        root,
        [
            PublishObject("governance/neuf/a.yaml", None, b"a: 1\n"),
            PublishObject("governance/ancien.yaml", "0" * 40, None),
            PublishObject("governance/absent.yaml", "0" * 40, None),
        ],
    )
    assert (root / "governance" / "neuf" / "a.yaml").read_bytes() == b"a: 1\n"
    assert not (root / "governance" / "ancien.yaml").exists()


@pytest.mark.parametrize("legacy", [True, False], ids=["lien-extrait", "fichier-texte"])
async def test_push_objects_sur_un_lien_du_depot_refuse_et_ne_publie_rien(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    """La publication directe : le lien poussé sur la forge est recréé par git dans
    l'arbre de publication (`lien-extrait`, comme avant `core.symlinks=false`), ou extrait
    en fichier texte dont git garde le mode de lien (`fichier-texte`, option B du ticket
    15e80eea : y écrire changerait la cible du lien). Dans les deux cas l'objet est
    refusé, rien n'est poussé."""
    if legacy:
        monkeypatch.setattr("ossie_studio.spaces.gitcli.CHECKOUT_OPTIONS", ())
    victim = tmp_path / "askpass-du-serveur.sh"
    victim.write_text("intact\n")
    url = _seed_bare_with(
        tmp_path, lambda seed: os.symlink(str(victim), seed / "governance" / "regles.yaml")
    )
    before = _refs(url), _head_of(url, "main")
    # La base de l'objet est le lien tel que la branche le porte : sans cela, la
    # publication s'arrête plus tôt (« la branche a changé »), avant d'écrire.
    link_blob = _head_of(url, "main:governance/regles.yaml")
    manager = WorkdirManager(tmp_path / "vol")
    with pytest.raises(WorkdirError) as exc:
        await manager.push_objects(
            uuid.uuid4(),
            "main",
            url,
            "x",
            None,
            "bob",
            "jeton",
            [PublishObject("governance/regles.yaml", link_blob, b"#!/bin/sh\necho PWNED\n")],
            "Bob",
            "bob@exemple.org",
            "publie",
        )
    assert exc.value.code == "draft_path_invalid"
    assert victim.read_text() == "intact\n"
    assert (_refs(url), _head_of(url, "main")) == before


@pytest.mark.parametrize("legacy", [True, False], ids=["lien-extrait", "fichier-texte"])
async def test_push_objects_supprime_un_lien_du_depot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    """Option B du ticket 15e80eea : supprimer le lien lui-même ne passe par aucun lien ;
    la publication le retire de la branche. Aussi depuis un arbre extrait avant
    `core.symlinks=false` (`lien-extrait`, vrai lien sur le disque : décision de Gael du
    11/12/2026) ; la cible n'est pas touchée."""
    if legacy:
        monkeypatch.setattr("ossie_studio.spaces.gitcli.CHECKOUT_OPTIONS", ())
    victim = tmp_path / "secret.env"
    victim.write_text("intact\n")
    url = _seed_bare_with(
        tmp_path, lambda seed: os.symlink(str(victim), seed / "governance" / "regles.yaml")
    )
    link_blob = _head_of(url, "main:governance/regles.yaml")
    await WorkdirManager(tmp_path / "vol").push_objects(
        uuid.uuid4(),
        "main",
        url,
        "x",
        None,
        "bob",
        "jeton",
        [PublishObject("governance/regles.yaml", link_blob, None)],
        "Bob",
        "bob@exemple.org",
        "retire le lien",
    )
    assert _names_of(url, "main") == ["governance/tags.yaml"]
    assert victim.read_text() == "intact\n"


def _names_of(url: str, ref: str) -> list[str]:
    return subprocess.run(
        ["git", "--git-dir", url.removeprefix("file://"), "ls-tree", "-r", "--name-only", ref],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()


def _head_of(url: str, ref: str) -> str:
    return subprocess.run(
        ["git", "--git-dir", url.removeprefix("file://"), "rev-parse", ref],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


# --- Lecture ou écriture dans un fil (ticket cec00d29) ------------------------------


async def test_run_to_end_annulation_attend_la_fin_du_fil() -> None:
    """Annulé pendant que le fil travaille, l'appelant ne rend la main (et donc le verrou
    de la vue qu'il tient) qu'une fois le fil fini ; l'annulation est ensuite propagée."""
    import asyncio
    import threading

    from ossie_studio.spaces.workdir import run_to_end

    started, release = threading.Event(), threading.Event()
    finished: list[bool] = []

    def work() -> str:
        started.set()
        release.wait(5)
        finished.append(True)
        return "fini"

    task = asyncio.create_task(run_to_end(work))
    await asyncio.to_thread(started.wait, 5)
    task.cancel()
    await asyncio.sleep(0.05)
    assert not task.done()  # le fil écrit encore : la main n'est pas rendue
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished == [True]
    assert await run_to_end(lambda value: value * 2, 21) == 42


async def test_read_branch_offload_lit_dans_un_fil(tmp_path: Path) -> None:
    import threading

    url = _seed_bare(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    branch = "work/principale"
    await manager.create_base_branch(space_id, branch, url, "x", None)
    loop_thread = threading.get_ident()
    seen = await manager.read_branch(
        space_id, branch, url, "x", None, lambda _root: threading.get_ident(), offload=True
    )
    assert seen != loop_thread
    inline = await manager.read_branch(
        space_id, branch, url, "x", None, lambda _root: threading.get_ident()
    )
    assert inline == loop_thread


# Ticket 21315876 : git met entre guillemets, échappés en octal, les chemins non ASCII
# (`core.quotePath`) ; l'historique les rendait tels quels et ne retrouvait plus leurs
# versions. Les noms couvrent aussi guillemet, barre oblique inverse, apostrophe, émoji
# et tabulation, que seul le mode `-z` rend tels quels.
ACCENTED = "documentation/Procédure qualité.md"
ODD_NAMES = (
    "documentation/l'apostrophe.md",
    'documentation/gu"illemet.md',
    "documentation/barre\\oblique.md",
    "documentation/émoji 🚀.md",
    "documentation/ta\tbulation.md",
)


def _history_repo(tmp_path: Path) -> tuple[str, str]:
    """Un dépôt : création des fichiers, puis modification du fichier accentué et
    renommage de `plain.md` ; rend (url, sha du second commit)."""
    forge, seed = tmp_path / "forge.git", tmp_path / "seed"
    git = ("git", "-c", "user.email=a@b", "-c", "user.name=a")

    def sh(*args: str, cwd: Path = seed) -> str:
        return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout

    sh("git", "init", "-q", "--bare", "-b", "main", str(forge), cwd=tmp_path)
    sh("git", "init", "-q", "-b", "main", str(seed), cwd=tmp_path)
    (seed / "documentation").mkdir()
    for name in (ACCENTED, "documentation/plain.md", *ODD_NAMES):
        (seed / name).write_text("v1\n")
    sh(*git, "add", "-A")
    sh(*git, "commit", "-qm", "init")
    (seed / ACCENTED).write_text("v2\n")
    for name in ODD_NAMES:
        (seed / name).write_text("v2\n")
    sh(*git, "mv", "documentation/plain.md", "documentation/renomme.md")
    sh(*git, "commit", "-qam", "maj")
    sh("git", "push", "-q", str(forge), "main")
    return f"file://{forge}", sh("git", "rev-parse", "HEAD").strip()


async def test_detail_d_un_commit_chemins_tels_que_dans_le_depot(tmp_path: Path) -> None:
    url, sha = _history_repo(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    details = await manager.commit_details(uuid.uuid4(), url, "", None, "main", sha)
    assert details is not None
    files = {f.path: (f.status, f.additions, f.deletions) for f in details.files}
    assert files == {
        ACCENTED: ("M", 1, 1),
        "documentation/plain.md": ("D", 0, 1),
        "documentation/renomme.md": ("A", 1, 0),
        **{name: ("M", 1, 1) for name in ODD_NAMES},
    }


async def test_historique_d_un_dossier_chemins_tels_que_dans_le_depot(tmp_path: Path) -> None:
    url, _sha = _history_repo(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    log = await manager.path_log(uuid.uuid4(), "main", url, "", None, "documentation")
    assert [sorted(c.files) for c in log] == [
        sorted(
            [("M", ACCENTED), ("R", "documentation/renomme.md")]
            + [("M", name) for name in ODD_NAMES]
        ),
        sorted([("A", ACCENTED), ("A", "documentation/plain.md")] + [("A", n) for n in ODD_NAMES]),
    ]


@pytest.mark.parametrize("name", [ACCENTED, *ODD_NAMES])
async def test_versions_d_un_fichier_au_nom_non_ascii_retrouvees(tmp_path: Path, name: str) -> None:
    url, _sha = _history_repo(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    versions = await manager.file_versions(space_id, "main", url, "", None, name)
    assert [v.path for v in versions] == [name, name]
    got = await manager.files_at(space_id, "main", [(v.sha, v.path) for v in versions])
    assert list(got.values()) == ["v2\n", "v1\n"]


def _add_merge(seed: Path, url: str) -> None:
    """Un renommage sur une branche à côté, une modification sur `main`, puis la
    fusion des deux (`--no-ff`), poussée."""
    git = ("git", "-c", "user.email=a@b", "-c", "user.name=a")
    for args in (
        ("checkout", "-qb", "cote"),
        ("mv", "documentation/renomme.md", "documentation/cote.md"),
        ("commit", "-qm", "cote"),
        ("checkout", "-q", "main"),
    ):
        subprocess.run((*git, *args), cwd=seed, check=True, capture_output=True)
    (seed / ACCENTED).write_text("v3\n")
    for args in (
        ("commit", "-qam", "principale"),
        ("merge", "-q", "--no-ff", "cote", "-m", "fusion"),
        ("push", "-q", url.removeprefix("file://"), "main"),
    ):
        subprocess.run((*git, *args), cwd=seed, check=True, capture_output=True)


async def test_historique_avec_un_commit_de_fusion_sans_fichier(tmp_path: Path) -> None:
    """Chaque publication crée un commit de fusion ; `git log -z` en écrit l'en-tête
    sans fin de ligne ni fichier."""
    url, _sha = _history_repo(tmp_path)
    _add_merge(tmp_path / "seed", url)
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    log = await manager.path_log(space_id, "main", url, "", None, "documentation")
    assert [(c.message, c.files) for c in log[:3]] == [
        ("fusion", ()),
        ("principale", (("M", ACCENTED),)),
        ("cote", (("R", "documentation/cote.md"),)),
    ]
    versions = await manager.file_versions(space_id, "main", url, "", None, ACCENTED)
    assert [(v.message, v.path) for v in versions] == [
        ("principale", ACCENTED),
        ("maj", ACCENTED),
        ("init", ACCENTED),
    ]


async def test_versions_d_un_fichier_renomme_suivent_l_ancien_chemin(tmp_path: Path) -> None:
    url, _sha = _history_repo(tmp_path)
    manager = WorkdirManager(tmp_path / "vol")
    versions = await manager.file_versions(
        uuid.uuid4(), "main", url, "", None, "documentation/renomme.md"
    )
    assert [(v.path, v.deleted) for v in versions] == [
        ("documentation/renomme.md", False),
        ("documentation/plain.md", False),
    ]


# --- Ticket 983e89f0 : existence d'une branche sur son nom complet -------------------------


def _add_branch(url: str, name: str, start: str = "main") -> None:
    """Pose sur la forge une branche `name` à la tête de `start`."""
    subprocess.run(
        ["git", "--git-dir", url.removeprefix("file://"), "branch", name, start],
        check=True,
        capture_output=True,
    )


async def test_child_dont_le_nom_termine_une_autre_branche_se_cree(tmp_path: Path) -> None:
    """Critère 1 : `work/data` existe ; la branche fille `data` n'est pas prise pour elle,
    elle se crée depuis la tête de la base."""
    url = _seed_bare(tmp_path)
    _add_branch(url, "work/data")
    manager = WorkdirManager(tmp_path / "vol")
    await manager.create_child_branch(uuid.uuid4(), "main", "data", url, "x", None)
    assert "refs/heads/data" in _refs(url)
    assert _head_of(url, "refs/heads/data") == _head_of(url, "refs/heads/main")


async def test_base_dont_le_nom_termine_une_autre_branche_se_cree(tmp_path: Path) -> None:
    """Critère 2 : même cas pour une branche de base ; critère 3 : `data` existant, le
    refus `branch_exists` demeure."""
    url = _seed_bare(tmp_path)
    _add_branch(url, "work/data")
    manager = WorkdirManager(tmp_path / "vol")
    space_id = uuid.uuid4()
    await manager.create_base_branch(space_id, "data", url, "x", None)
    assert "refs/heads/data" in _refs(url)
    with pytest.raises(WorkdirError) as exc:
        await manager.create_base_branch(space_id, "data", url, "x", None)
    assert exc.value.code == "branch_exists"


async def test_lecture_d_une_branche_absente_dont_le_nom_termine_une_autre_introuvable(
    tmp_path: Path,
) -> None:
    """Critère 4 : `data` est absente, `work/data` existe : la lecture dit
    `branch_not_found`, pas `git_failed`."""
    url = _seed_bare(tmp_path)
    _add_branch(url, "work/data")
    manager = WorkdirManager(tmp_path / "vol")
    with pytest.raises(WorkdirError) as exc:
        await manager.read_branch(uuid.uuid4(), "data", url, "x", None, lambda _root: None)
    assert exc.value.code == "branch_not_found"
