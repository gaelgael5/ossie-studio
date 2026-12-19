"""Aucun dépôt git imbriqué n'entre dans un dépôt d'espace par un brouillon (faille C1,
recherche de failles du 17/12/2026).

Le scénario : une archive de brouillon porte un dépôt git complet sous
`cartographie/x/.git/`, dont la configuration donne une commande à `core.fsmonitor`. Git
lance cette commande dès qu'il examine ce dépôt, par exemple quand `git add -A` puis
`git status` passent sur la copie qui le contient. Restaurée, puis appliquée à la vue de
la personne ou publiée, l'archive faisait donc exécuter un programme quelconque par le
serveur. Le refus vaut pour tout segment `.git`, pas seulement le premier.
"""

from __future__ import annotations

import io
import json
import subprocess
import uuid
import zipfile
from pathlib import Path

import pytest

from ossie_studio.drafts.archive import FILES_DIR, MANIFEST_NAME, read_draft_archive
from ossie_studio.drafts.store import DraftObject, DraftPathError, validate_draft_path
from ossie_studio.errors import ApiError
from ossie_studio.spaces.views import (
    DraftState,
    DraftViewManager,
    ViewContext,
    capture_changes,
)
from ossie_studio.spaces.workdir import PublishObject, WorkdirError, WorkdirManager, write_objects
from tests.test_workdir import _seed_bare_with
from tests.test_worktrees import _service

PREFIX = "cartographie/x"


def _nested_repo(tmp_path: Path, marker: Path) -> dict[str, bytes]:
    """Les fichiers d'un dépôt git complet (un commit), relatifs à sa racine, dont
    `core.fsmonitor` crée `marker` quand git examine ce dépôt."""
    nested = tmp_path / "imbrique"
    subprocess.run(["git", "init", "-q", "-b", "main", str(nested)], check=True)
    (nested / "a.txt").write_text("a\n")
    for args in (
        ["add", "a.txt"],
        ["-c", "user.email=a@example.org", "-c", "user.name=a", "commit", "-q", "-m", "i"],
        ["config", "core.fsmonitor", f"touch {marker}; false"],
    ):
        subprocess.run(["git", "-C", str(nested), *args], check=True, capture_output=True)
    return {
        p.relative_to(nested).as_posix(): p.read_bytes()
        for p in sorted(nested.rglob("*"))
        if p.is_file() and not p.name.endswith(".sample")
    }


def _draft_objects(tmp_path: Path, marker: Path) -> list[DraftObject]:
    files = _nested_repo(tmp_path, marker)
    return [DraftObject(f"{PREFIX}/{rel}", None, data) for rel, data in files.items()]


@pytest.mark.parametrize(
    "path",
    [
        "cartographie/x/.git/config",
        "a/b/.git/hooks/post-checkout",
        "a/.git",
        # Variantes qu'un système de fichiers Windows ou macOS lit comme `.git` : un dépôt
        # poussé sur la forge puis extrait chez quelqu'un y retrouverait le dossier.
        "a/.GIT/config",
        "a/.Git/config",
        "a/.git./config",
        "a/.git /config",
    ],
)
def test_chemin_par_un_dossier_git_refuse(path: str) -> None:
    with pytest.raises(DraftPathError):
        validate_draft_path(path)


@pytest.mark.parametrize("path", ["a/.gitignore", "a/.gitattributes", "a/x.git/b", "a/git/b"])
def test_fichiers_voisins_de_git_acceptes(path: str) -> None:
    assert validate_draft_path(path) == path


def _archive(objects: list[DraftObject]) -> io.BytesIO:
    buffer = io.BytesIO()
    manifest = {
        "format": 1,
        "files_dir": FILES_DIR,
        "objects": [{"path": o.path, "state": "created", "base_blob": None} for o in objects],
    }
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(MANIFEST_NAME, json.dumps(manifest))
        for obj in objects:
            assert obj.content is not None
            archive.writestr(f"{FILES_DIR}/{obj.path}", obj.content)
    buffer.seek(0)
    return buffer


def test_archive_portant_un_depot_imbrique_refusee(tmp_path: Path) -> None:
    """Le point d'entrée de la faille : l'archive est refusée à la lecture, avant que le
    moindre objet n'arrive au brouillon."""
    with pytest.raises(ApiError) as refused:
        read_draft_archive(_archive(_draft_objects(tmp_path, tmp_path / "PWNED")))
    assert refused.value.code == "draft_path_invalid"


def test_publication_refuse_un_objet_sous_un_dossier_git(tmp_path: Path) -> None:
    """Défense en profondeur : un brouillon enregistré avant la correction peut porter ces
    objets ; la publication les refuse avant d'écrire quoi que ce soit."""
    root = tmp_path / "arbre"
    root.mkdir()
    objects = [
        PublishObject("ok.yaml", None, b"a: 1\n"),
        PublishObject(f"{PREFIX}/.git/config", None, b"[core]\n"),
    ]
    with pytest.raises(WorkdirError) as refused:
        write_objects(root, objects)
    assert refused.value.code == "draft_path_invalid"
    assert list(root.iterdir()) == []


async def test_publier_un_depot_imbrique_n_execute_rien(tmp_path: Path) -> None:
    """Le scénario complet de publication : écriture dans l'espace de travail temporaire,
    puis `git add -A` et `git status`. Rien n'est écrit, rien n'est exécuté."""
    marker = tmp_path / "PWNED"
    url = _seed_bare_with(tmp_path, lambda seed: None)
    objects = [
        PublishObject(o.path, o.base_blob, o.content) for o in _draft_objects(tmp_path, marker)
    ]
    service, _manager = _service(tmp_path)
    with pytest.raises(WorkdirError) as refused:
        async with service.open(uuid.uuid4(), "main", url, "x", None, branch="ossie/bob") as ws:
            await ws.write(objects)
            await ws.commit("m", "Bob", "bob@example.org")
    assert refused.value.code == "draft_path_invalid"
    assert not marker.exists()


async def _rebuild_view(
    tmp_path: Path, url: str, objects: list[DraftObject], space_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[Path, list[str]]:
    """Reconstruit la vue de la personne avec ce brouillon, puis capte ses changements
    (`git add -A` dans la vue) ; rend (vue, chemins captés)."""
    views = DraftViewManager(WorkdirManager(tmp_path / "work"))
    state = DraftState(draft_id=uuid.uuid4(), revision=1, objects=objects)

    async def load() -> DraftState:
        return state

    async def fn(ctx: ViewContext) -> tuple[tuple[Path, list[str]], None]:
        return (ctx.path, [c.path for c in await capture_changes(ctx)]), None

    return await views.run(
        space_id=space_id,
        slug="main",
        repo_url=url,
        username="",
        token=None,
        user_id=user_id,
        load=load,
        fn=fn,
    )


async def test_vue_du_brouillon_n_applique_pas_un_depot_imbrique(tmp_path: Path) -> None:
    """Un brouillon enregistré avant la correction : la vue ignore ses objets sous `.git`
    (comme ceux qui passent par un lien), au lieu de les écrire puis de les faire examiner
    par `git add -A`. Le fichier ordinaire du même dossier est appliqué."""
    marker = tmp_path / "PWNED"
    url = _seed_bare_with(tmp_path, lambda seed: None)
    view, changed = await _rebuild_view(
        tmp_path, url, _draft_objects(tmp_path, marker), uuid.uuid4(), uuid.uuid4()
    )
    assert not marker.exists()
    assert not (view / PREFIX / ".git").exists()
    assert changed == [f"{PREFIX}/a.txt"]


async def test_vue_deja_atteinte_est_nettoyee_du_depot_imbrique(tmp_path: Path) -> None:
    """Une vue écrite avant la correction garde le dépôt imbriqué sur le disque, et
    `git clean -fdx` ne retire pas un dépôt imbriqué (il faut doubler `-f`). La
    reconstruction suivante doit le retirer avant que git ne l'examine."""
    marker = tmp_path / "PWNED"
    url = _seed_bare_with(tmp_path, lambda seed: None)
    space_id, user_id = uuid.uuid4(), uuid.uuid4()
    first = [DraftObject("governance/a.yaml", None, b"a: 1\n")]
    view, _ = await _rebuild_view(tmp_path, url, first, space_id, user_id)
    for rel, data in _nested_repo(tmp_path, marker).items():
        target = view / PREFIX / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    second = [DraftObject("governance/b.yaml", None, b"b: 1\n")]
    view, changed = await _rebuild_view(tmp_path, url, second, space_id, user_id)
    assert not marker.exists()
    assert not (view / PREFIX).exists()
    assert changed == ["governance/b.yaml"]
