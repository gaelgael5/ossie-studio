"""Aucun lien symbolique d'un dépôt n'est suivi (tickets 280c9dc9, 15e80eea, dc80d3d8).

Le dépôt d'un espace et le code descendu d'une source sont écrits par des personnes qui
n'administrent pas le serveur, et git y recrée les liens symboliques qu'elles poussent.
Suivre un tel lien, c'est lire ou écrire un fichier quelconque du serveur avec les droits
du backend (secrets d'environnement, `askpass.sh` que git exécute avec les jetons).

La règle, la même partout : un chemin qui **passe par un lien** — le fichier lui-même, ou
un de ses dossiers sous la racine — est absent à la lecture et refusé à l'écriture.

Alternative écartée : accepter le lien dont la cible résolue reste sous la racine
(`resolve()`). Il ferait lire ou écrire un autre fichier que celui que le chemin nomme,
donc contourner les droits par dossier, et un contenu qu'aucun écran ne produit n'a pas
de raison d'être suivi. La garde tient aussi sur les copies déjà extraites avec leurs
liens : elle joue au moment de lire ou d'écrire, pas à l'extraction.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


def is_git_dir_name(name: str) -> bool:
    """Le segment `name` désigne-t-il le dossier `.git` d'un dépôt ?

    Règle de sécurité (faille C1 du 17/12/2026) : un dossier `.git` sous la racine est un
    dépôt imbriqué, et git exécute des commandes tirées de sa configuration
    (`core.fsmonitor`…) dès qu'il l'examine, par exemple au `git status` d'une
    publication. Aucun contenu venu d'une personne ne passe donc par un tel dossier.
    La casse et les points ou espaces finaux sont ignorés : Windows et macOS lisent
    `.GIT` ou `.git.` comme `.git`, et un dépôt poussé sur la forge est extrait chez eux."""
    return name.rstrip(". ").lower() == ".git"


def names_git_dir(path: str) -> bool:
    """Le chemin relatif `path` (séparateur `/`) passe-t-il par un dossier `.git` ?"""
    return any(is_git_dir_name(part) for part in path.split("/"))


class LinkedPathError(OSError):
    """Le chemin passe par un lien symbolique, ou sort de la racine. C'est une `OSError` :
    un lecteur qui signale déjà un fichier illisible le signale de la même façon."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"lien symbolique refusé : {path.name}")


def crosses_link(root: Path, path: Path) -> bool:
    """`path` passe-t-il par un lien symbolique sous `root`, ou sort-il de `root` ?

    Chaque segment sous la racine est examiné sans être suivi (`lstat`) : un dossier
    parent peut lui-même être le lien. La racine n'est pas examinée (le volume peut être
    monté derrière un lien). Un segment qui n'existe pas arrête l'examen : rien ne peut
    être un lien au-delà."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return True
    current = root
    for part in parts:
        if part == "..":
            return True
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except (FileNotFoundError, NotADirectoryError):
            return False
        except (OSError, ValueError):
            # Segment illisible (boucle, nom trop long, octet nul) : refusé plutôt que
            # supposé sain.
            return True
        if stat.S_ISLNK(mode):
            return True
    return False


def crosses_link_to(root: Path, path: Path, *, itself: bool = True) -> bool:
    """`crosses_link`, pour écrire (`itself` vrai) ou supprimer (`itself` faux) `path`.
    Supprimer un lien lui-même ne passe par aucun lien : seuls ses dossiers parents
    comptent (décision de Gael du 11/12/2026, ticket 15e80eea), y compris dans une vue
    extraite avant `core.symlinks=false`, où le lien est encore un vrai lien.
    `Path.unlink` retire le lien sans toucher sa cible."""
    if itself:
        return crosses_link(root, path)
    return path.name == ".." or crosses_link(root, path.parent)


def is_plain_file(root: Path, path: Path) -> bool:
    """Un fichier ordinaire sous `root`, atteint sans passer par un lien."""
    return not crosses_link(root, path) and path.is_file()


def is_plain_dir(root: Path, path: Path) -> bool:
    """Un dossier ordinaire sous `root`, atteint sans passer par un lien."""
    return not crosses_link(root, path) and path.is_dir()


def plain_path(root: Path, path: Path) -> Path:
    """`path`, s'il ne passe par aucun lien ; sinon `LinkedPathError`. À appeler juste
    avant de lire, d'écrire, de déplacer ou de supprimer."""
    if crosses_link(root, path):
        raise LinkedPathError(path)
    return path


def read_plain_bytes(root: Path, path: Path) -> bytes:
    return plain_path(root, path).read_bytes()


def read_plain_text(root: Path, path: Path) -> str:
    return plain_path(root, path).read_text(encoding="utf-8")


# La racine de la vue où s'applique l'écriture en cours, pour les écrivains qui ne
# reçoivent qu'un chemin (`roundtrip.write_document`, appelé par toute la cartographie).
_WRITE_ROOT: ContextVar[Path | None] = ContextVar("tree_guard_write_root", default=None)


@contextmanager
def writing_under(root: Path) -> Iterator[None]:
    """Pendant le bloc, `check_write_target` contrôle aussi les dossiers parents des
    chemins écrits sous `root`."""
    token = _WRITE_ROOT.set(root)
    try:
        yield
    finally:
        _WRITE_ROOT.reset(token)


def check_write_target(path: Path) -> Path:
    """`path`, s'il peut être écrit : ni lien lui-même, ni (sous la racine posée par
    `writing_under`) atteint à travers un dossier lié ; sinon `LinkedPathError`.

    Sans racine connue, seul le fichier est contrôlé : remonter les dossiers jusqu'à la
    racine du système refuserait un volume monté derrière un lien."""
    root = _WRITE_ROOT.get()
    if root is not None and path.is_relative_to(root):
        return plain_path(root, path)
    if path.is_symlink():
        raise LinkedPathError(path)
    return path


def remove_tree(path: Path) -> list[str]:
    """Retire le dossier `path` du disque sans suivre aucun lien (ticket d26bd25a) : un
    lien à sa place est retiré comme lien, jamais sa cible ; dans le dossier, chaque lien
    est retiré comme fichier (`shutil.rmtree` n'y descend pas). Rien ne lève : rend les
    chemins qui n'ont pas pu être retirés (fichier verrouillé, droits), que l'appelant
    journalise ; un nettoyage ultérieur les reprendra."""
    failures: list[str] = []

    def failed(_fn: object, where: str, _exc: BaseException) -> None:
        failures.append(where)

    try:
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path, onexc=failed)
    except OSError:
        failures.append(str(path))
    return failures
