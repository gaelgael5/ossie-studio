"""Les fichiers d'une vue, lus sur le disque ou dans l'index des documents (tickets
bb279dd6 et 3ad04bfc, « Recherche par l'index (5/6 et 6/6) »).

Un lecteur qui lit par cet accès a une seule façon de lire, nourrie par les fichiers de
la copie de travail (`DiskFiles`) ou par le texte que l'index garde de certains fichiers
(`IndexTexts`) : mêmes fichiers, même ordre, mêmes erreurs.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

from ossie_studio.tree_guard import crosses_link, is_plain_dir, is_plain_file, read_plain_text


class RepoFiles(Protocol):
    def files_in(self, folder: str, suffix: str, *, recursive: bool) -> list[str]:
        """Les fichiers de `folder` dont le nom finit par `suffix` (chemins depuis la
        racine), triés comme `sorted(Path.glob(...))`."""
        ...

    def is_file(self, rel: str) -> bool: ...

    def read_text(self, rel: str) -> str:
        """Le texte du fichier ; lève OSError s'il manque, UnicodeDecodeError s'il
        n'est pas en UTF-8, comme `Path.read_text`."""
        ...


class DiskFiles:
    """Les fichiers d'une copie de travail. Règle de sécurité (ticket 15e80eea) : aucun
    lien symbolique du dépôt n'est suivi (`tree_guard`) — un fichier lié, ou atteint à
    travers un dossier lié, n'est ni listé ni lu : il désigne un fichier du serveur."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def files_in(self, folder: str, suffix: str, *, recursive: bool) -> list[str]:
        base = self.root / folder
        if not is_plain_dir(self.root, base):
            return []
        pattern = f"*{suffix}"
        found = base.rglob(pattern) if recursive else base.glob(pattern)
        # Le dossier de chaque fichier est contrôlé une fois, pas à chaque fichier : la
        # cartographie liste ainsi des milliers d'objets.
        linked_dirs: dict[Path, bool] = {}
        out: list[str] = []
        for path in sorted(found):
            parent = path.parent
            if parent not in linked_dirs:
                linked_dirs[parent] = crosses_link(self.root, parent)
            if not linked_dirs[parent] and not path.is_symlink():
                out.append(path.relative_to(self.root).as_posix())
        return out

    def is_file(self, rel: str) -> bool:
        return is_plain_file(self.root, self.root / rel)

    def read_text(self, rel: str) -> str:
        return read_plain_text(self.root, self.root / rel)


Files = Mapping[str, tuple[str, dict[str, Any] | None]]


def path_order(rel: str) -> tuple[str, ...]:
    """L'ordre de `sorted(Path.glob(...))` : par segments du chemin."""
    return tuple(rel.split("/"))


def decoded_text(data: bytes) -> str:
    """Le texte d'un fichier tel que `Path.read_text(encoding="utf-8")` le rend (fins de
    ligne CRLF et CR lues LF) ; lève UnicodeDecodeError s'il n'est pas en UTF-8."""
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def text_facts(key: str, data: bytes) -> dict[str, Any]:
    """Le fait qui garde le texte d'un fichier (None s'il n'est pas en UTF-8)."""
    try:
        return {key: decoded_text(data)}
    except UnicodeDecodeError:
        return {key: None}


class IndexTexts:
    """Les fichiers d'une vue de l'index (chemin → empreinte, faits), dont le texte est
    gardé dans le fait `key` (voir `text_facts`)."""

    def __init__(self, files: Files, key: str) -> None:
        self._files = files
        self._key = key

    def files_in(self, folder: str, suffix: str, *, recursive: bool) -> list[str]:
        prefix = f"{folder}/"
        out = []
        for rel in self._files:
            if not rel.startswith(prefix) or not rel.endswith(suffix):
                continue
            if not recursive and "/" in rel[len(prefix) :]:
                continue
            out.append(rel)
        return sorted(out, key=path_order)

    def is_file(self, rel: str) -> bool:
        return rel in self._files

    def read_text(self, rel: str) -> str:
        found = self._files.get(rel)
        if found is None:
            raise FileNotFoundError(rel)
        facts = found[1] or {}
        if self._key not in facts:
            raise LookupError(f"{rel} : texte non gardé par l'index ({self._key})")
        text = facts[self._key]
        if not isinstance(text, str):
            raise UnicodeDecodeError("utf-8", b"", 0, 1, "invalid start byte")
        return text
