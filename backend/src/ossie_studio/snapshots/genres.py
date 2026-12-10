"""Les genres de diagramme exposables et l'empreinte de leur contenu (ticket 713ea657).

Un genre dit où vivent les fichiers d'un document (ceux dont l'image dépend), où se
tiennent ses pointeurs (`<document>.extend.yaml`, à côté de lui) et quelle capacité donne
le droit de le lire. Le socle est commun : un genre ajouté plus tard (séquences, BPMN,
DMN, classes) s'enregistre ici.

L'empreinte est calculée sur les fichiers du document eux-mêmes, jamais sur son fichier de
pointeurs : ajouter ou retirer un cliché ne change pas l'empreinte (ticket 417b9411,
« un changement du seul fichier extend ne déclenche pas de resynchronisation »).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ossie_studio.cartographie.diagram import (
    GRAPHIC_SUFFIX,
    MODEL_SUFFIX,
    MODELS_DIR,
    diagram_path,
    graphic_path,
)
from ossie_studio.schema_extend import EXTEND_SUFFIX
from ossie_studio.slugs import is_valid_slug


@dataclass(frozen=True)
class Genre:
    slug: str
    # Capacité qui donne le droit de lire un document de ce genre.
    read_capability: str
    # Les fichiers dont dépend l'image, le premier étant le document lui-même.
    files: Callable[[str], tuple[str, ...]]
    # Le fichier qui tient les pointeurs (GUID) des clichés du document.
    pointers: Callable[[str], str]
    valid_key: Callable[[str], bool]
    # La clé du document dont un chemin est un fichier de contenu ; None sinon.
    key_of: Callable[[str], str | None]
    # Le document se dessine en plusieurs vues (un modèle ArchiMate) : la vue cadrée fait
    # partie des paramètres du cliché.
    has_views: bool = False

    def document(self, key: str) -> str:
        return self.files(key)[0]


def _model_files(slug: str) -> tuple[str, ...]:
    return diagram_path(slug), graphic_path(slug)


def _model_pointers(slug: str) -> str:
    return f"{MODELS_DIR}/{slug}{EXTEND_SUFFIX}"


def _key_in(
    folder: str, suffixes: tuple[str, ...], valid: Callable[[str], bool]
) -> Callable[[str], str | None]:
    def key_of(path: str) -> str | None:
        name = path.removeprefix(f"{folder}/")
        if name == path or "/" in name:
            return None
        for suffix in suffixes:
            if name.endswith(suffix):
                key = name.removesuffix(suffix)
                return key if valid(key) else None
        return None

    return key_of


MODELS = "modeles"

GENRES: dict[str, Genre] = {
    g.slug: g
    for g in (
        Genre(
            MODELS,
            "cartographie:read",
            _model_files,
            _model_pointers,
            is_valid_slug,
            _key_in(MODELS_DIR, (MODEL_SUFFIX, GRAPHIC_SUFFIX), is_valid_slug),
            has_views=True,
        ),
    )
}


def genre_of(slug: str) -> Genre | None:
    return GENRES.get(slug)


def fingerprint(root: Path, genre: Genre, key: str) -> str | None:
    """L'empreinte du contenu du document sous `root` ; None s'il n'y est pas. Un lien
    symbolique n'est jamais suivi (il pourrait viser un fichier du serveur)."""
    files = genre.files(key)
    main = root / files[0]
    if main.is_symlink() or not main.is_file():
        return None
    digest = hashlib.sha256()
    for rel in files:
        path = root / rel
        digest.update(rel.encode("utf-8") + b"\0")
        if path.is_symlink():
            digest.update(b"\x01link")
        elif path.is_file():
            digest.update(path.read_bytes())
        else:
            digest.update(b"\x01absent")
        digest.update(b"\0")
    return digest.hexdigest()


def document_of(path: str) -> tuple[Genre, str] | None:
    """Le genre et la clé du document dont `path` est un fichier de contenu ; None pour
    un autre fichier (le fichier de pointeurs compris)."""
    for genre in GENRES.values():
        key = genre.key_of(path)
        if key is not None:
            return genre, key
    return None
