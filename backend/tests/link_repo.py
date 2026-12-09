"""Arbres de travail extraits par git avec de vrais liens symboliques (tickets 280c9dc9,
15e80eea, dc80d3d8) : ce que contient la vue d'une branche, ou le code descendu d'une
source, quand quelqu'un a poussé des liens dans le dépôt.

Les liens ne sont pas posés à la main dans l'arbre lu : ils sont commités dans un dépôt
git temporaire, puis recréés par `git worktree add`, comme le fait l'application.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

SECRET_TEXT = "SECRET_DB_PASSWORD=hunter2\n"


@dataclass(frozen=True)
class LinkedTree:
    root: Path  # l'arbre extrait par git, liens compris
    outside: Path  # un dossier du serveur, hors de l'arbre
    secret: Path  # un fichier du serveur, dans `outside`
    outside_files: dict[str, str]  # ce que `outside` contient (nom → texte)

    def intact(self) -> bool:
        """Rien n'a été écrit, créé ni supprimé hors de l'arbre."""
        found = {p.name: p.read_text(encoding="utf-8") for p in self.outside.iterdir()}
        return found == self.outside_files


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=f@f", "-c", "user.name=forge", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def linked_tree(
    tmp_path: Path,
    files: dict[str, str],
    links: dict[str, str],
    outside_files: dict[str, str] | None = None,
) -> LinkedTree:
    """Un arbre extrait par git où `files` (chemin → texte) sont des fichiers ordinaires
    et `links` (chemin → cible) de vrais liens symboliques. Dans une cible, `{secret}` et
    `{outside}` valent le chemin absolu du fichier secret et du dossier hors de l'arbre.
    `outside_files` : d'autres fichiers posés dans ce dossier."""
    outside = tmp_path / "serveur"
    outside.mkdir()
    secret = outside / "secret.env"
    kept = {"secret.env": SECRET_TEXT, **(outside_files or {})}
    for name, text in kept.items():
        (outside / name).write_text(text, encoding="utf-8")
    repo = tmp_path / "depot"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    for rel, target in links.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).symlink_to(target.format(secret=secret, outside=outside))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "liens")
    root = tmp_path / "vue"
    _git(repo, "worktree", "add", "-q", "--detach", str(root), "HEAD")
    for rel in links:
        assert (root / rel).is_symlink(), rel  # git a bien recréé le lien
    return LinkedTree(root, outside, secret, kept)
