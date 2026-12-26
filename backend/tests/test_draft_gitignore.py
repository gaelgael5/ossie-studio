"""Un fichier écrit par Ossie entre dans le brouillon et dans le commit publié, même si le
`.gitignore` du dépôt l'ignore (ticket C4, recherche de bugs du 24/12/2026).

Le scénario : le dépôt d'un espace porte un `.gitignore` (`build/`, `*.log`). Une
personne enregistre `domaines/build/client.yaml` ou `documentation/journal.log` : l'écriture
répondait sans erreur, mais `git add -A` n'ajoutait pas le fichier, qui disparaissait du
brouillon ; à la publication, l'objet manquait au commit. Le `.gitignore` du dépôt n'est
jamais modifié : il appartient au dépôt de la personne.
"""

from __future__ import annotations

import subprocess
import uuid
from collections.abc import Callable
from pathlib import Path

from ossie_studio.drafts.store import DraftObject
from ossie_studio.spaces.views import DraftState, DraftViewManager, ViewContext, capture_changes
from ossie_studio.spaces.workdir import PublishObject, WorkdirManager
from tests.test_workdir import _seed_bare_with
from tests.test_worktrees import _service

IGNORE = "build/\n*.log\n"
WRITTEN = ("domaines/build/client.yaml", "domaines/ventes/client.yaml", "documentation/journal.log")


def _with_gitignore(text: str = IGNORE) -> Callable[[Path], None]:
    def populate(seed: Path) -> None:
        (seed / ".gitignore").write_text(text)

    return populate


def _names_of(url: str, ref: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", url.removeprefix("file://"), "ls-tree", "-r", "--name-only", ref],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(out.split())


async def _in_view(
    tmp_path: Path,
    url: str,
    write: Callable[[Path], None],
    objects: list[DraftObject] | None = None,
    ids: tuple[uuid.UUID, uuid.UUID] | None = None,
) -> list[tuple[str, bytes | None]]:
    """Reconstruit la vue avec ce brouillon, y écrit, puis capte : (chemin, contenu)."""
    views = DraftViewManager(WorkdirManager(tmp_path / "work"))
    state = DraftState(draft_id=uuid.uuid4(), revision=1, objects=objects or [])
    space_id, user_id = ids or (uuid.uuid4(), uuid.uuid4())

    async def load() -> DraftState:
        return state

    async def fn(ctx: ViewContext) -> tuple[list[tuple[str, bytes | None]], None]:
        write(ctx.path)
        return [(c.path, c.content) for c in await capture_changes(ctx)], None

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


def _writes(*paths: str) -> Callable[[Path], None]:
    def write(root: Path) -> None:
        for rel in paths:
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"nom: client\n")

    return write


async def test_ecriture_au_chemin_ignore_captee(tmp_path: Path) -> None:
    url = _seed_bare_with(tmp_path, _with_gitignore())
    captured = await _in_view(tmp_path, url, _writes(*WRITTEN))
    assert sorted(p for p, _ in captured) == sorted(WRITTEN)
    assert all(content == b"nom: client\n" for _, content in captured)


async def test_gitignore_de_sous_dossier_et_negation(tmp_path: Path) -> None:
    """Un `.gitignore` de sous-dossier ; une règle de négation qui ré-ignore."""
    url = _seed_bare_with(tmp_path, _with_gitignore("*.yaml\n!garde.yaml\n"))

    def write(root: Path) -> None:
        _writes("domaines/ventes/client.yaml", "garde.yaml", "domaines/ventes/x.json")(root)
        (root / "domaines" / "ventes" / ".gitignore").write_text("*.json\n")

    captured = sorted(p for p, _ in await _in_view(tmp_path, url, write))
    assert captured == [
        "domaines/ventes/.gitignore",
        "domaines/ventes/client.yaml",
        "domaines/ventes/x.json",
        "garde.yaml",
    ]


async def test_gitignore_modifie_dans_le_meme_brouillon(tmp_path: Path) -> None:
    url = _seed_bare_with(tmp_path, _with_gitignore())

    def write(root: Path) -> None:
        (root / ".gitignore").write_text(IGNORE + "domaines/\n")
        _writes("domaines/ventes/client.yaml")(root)

    captured = sorted(p for p, _ in await _in_view(tmp_path, url, write))
    assert captured == [".gitignore", "domaines/ventes/client.yaml"]


async def test_vue_reconstruite_garde_l_objet_au_chemin_ignore(tmp_path: Path) -> None:
    """La vue reconstruite depuis un brouillon qui porte un objet au chemin ignoré (`git
    clean -ffdx` retire les fichiers ignorés) le garde après l'écriture suivante."""
    url = _seed_bare_with(tmp_path, _with_gitignore())
    draft = [DraftObject("domaines/build/client.yaml", None, b"nom: client\n")]
    captured = await _in_view(tmp_path, url, _writes("domaines/ventes/client.yaml"), draft)
    assert sorted(p for p, _ in captured) == [
        "domaines/build/client.yaml",
        "domaines/ventes/client.yaml",
    ]


async def test_suppression_d_un_fichier_ignore_deja_publie(tmp_path: Path) -> None:
    def populate(seed: Path) -> None:
        (seed / "build").mkdir()
        (seed / "build" / "client.yaml").write_text("nom: client\n")
        subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
        (seed / ".gitignore").write_text(IGNORE)  # posé après : le fichier reste suivi

    url = _seed_bare_with(tmp_path, populate)
    assert "build/client.yaml" in _names_of(url, "main")

    def remove(root: Path) -> None:
        (root / "build" / "client.yaml").unlink()

    assert await _in_view(tmp_path, url, remove) == [("build/client.yaml", None)]


async def test_commit_de_publication_porte_l_objet_au_chemin_ignore(tmp_path: Path) -> None:
    url = _seed_bare_with(tmp_path, _with_gitignore())
    service, _manager = _service(tmp_path)
    async with service.open(uuid.uuid4(), "main", url, "x", None, branch="ossie/bob") as ws:
        await ws.write(
            [
                PublishObject("domaines/build/client.yaml", None, b"nom: client\n"),
                PublishObject("domaines/ventes/client.yaml", None, b"nom: client\n"),
            ]
        )
        assert await ws.commit("m", "Bob", "bob@example.org")
        await ws.push({}, force=True)
    names = _names_of(url, "ossie/bob")
    assert "domaines/build/client.yaml" in names and "domaines/ventes/client.yaml" in names


async def test_publication_directe_porte_l_objet_au_chemin_ignore(tmp_path: Path) -> None:
    url = _seed_bare_with(tmp_path, _with_gitignore())
    await WorkdirManager(tmp_path / "vol").push_objects(
        uuid.uuid4(),
        "main",
        url,
        "x",
        None,
        "bob",
        "jeton",
        [PublishObject("documentation/journal.log", None, b"texte\n")],
        "Bob",
        "bob@example.org",
        "journal",
    )
    assert "documentation/journal.log" in _names_of(url, "main")


async def test_arborescence_initiale_posee_malgre_le_gitignore(tmp_path: Path) -> None:
    url = _seed_bare_with(tmp_path, _with_gitignore("sources/\nossie-space.yaml\n"))
    await WorkdirManager(tmp_path / "vol").create_base_branch(
        uuid.uuid4(), "work/principale", url, "x", None
    )
    names = _names_of(url, "work/principale")
    assert "sources/.gitkeep" in names and "ossie-space.yaml" in names
