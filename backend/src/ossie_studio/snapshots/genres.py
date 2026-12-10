"""Les genres de diagramme exposables et l'empreinte de leur contenu (ticket 713ea657).

Un genre dit où vivent les fichiers d'un document (ceux dont l'image dépend), où se
tiennent ses pointeurs (`<document>.extend.yaml`, à côté de lui) et quelle capacité donne
le droit de le lire. Le socle est commun : un genre ajouté plus tard (séquences, BPMN,
DMN, classes) s'enregistre ici.

L'empreinte est calculée sur les fichiers du document eux-mêmes, jamais sur son fichier de
pointeurs : ajouter ou retirer un cliché ne change pas l'empreinte (ticket 417b9411,
« un changement du seul fichier extend ne déclenche pas de resynchronisation »). Une
séquence (ticket f67dbc4b) tient ses pointeurs dans son annexe, qui porte aussi du contenu
dessiné (références des items, objets liés) : l'annexe compte, sans sa clé `cliches`. Un
processus BPMN (ticket 59ac0d8d) ou une décision DMN (ticket acbc47fe) n'a qu'un fichier :
ses pointeurs vont à côté, dans un `<clé>.extend.yaml` qui n'est pas du contenu.

La clé d'un document de cartographie (séquence, processus, décision) est en majuscules et
ses fichiers en minuscules : `canonical` donne la clé sous laquelle un cliché est rangé,
quelle que soit la forme reçue de l'écran, pour que la publication retrouve ses clichés.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from ossie_studio.cartographie.decision import DECISION_SUFFIX, DECISIONS_DIR, decision_path
from ossie_studio.cartographie.diagram import (
    GRAPHIC_SUFFIX,
    MODEL_SUFFIX,
    MODELS_DIR,
    diagram_path,
    graphic_path,
)
from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.cartographie.process import PROCESS_SUFFIX, PROCESSES_DIR, process_path
from ossie_studio.cartographie.sequence import (
    ANNEX_SUFFIX,
    DETAIL_KEY,
    NAME_KEY,
    ORIGIN_KEY,
    SEQUENCE_SUFFIX,
    SEQUENCES_DIR,
    annex_path,
    sequence_path,
)
from ossie_studio.schema_extend import EXTEND_SUFFIX
from ossie_studio.slugs import is_valid_slug
from ossie_studio.snapshots.pointers import POINTERS_KEY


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
    # La clé sous laquelle un cliché est rangé (majuscules pour la cartographie).
    canonical: Callable[[str], str] = str
    # Quand le fichier des pointeurs est aussi un fichier du document (annexe d'une
    # séquence) : ses clés que le dessin ne lit pas, hors de l'empreinte.
    undrawn: frozenset[str] = frozenset({POINTERS_KEY})

    def document(self, key: str) -> str:
        return self.files(key)[0]


def _model_files(slug: str) -> tuple[str, ...]:
    return diagram_path(slug), graphic_path(slug)


def _model_pointers(slug: str) -> str:
    return f"{MODELS_DIR}/{slug}{EXTEND_SUFFIX}"


def _key_in(
    folder: str,
    suffixes: tuple[str, ...],
    valid: Callable[[str], bool],
    canonical: Callable[[str], str] = str,
) -> Callable[[str], str | None]:
    def key_of(path: str) -> str | None:
        name = path.removeprefix(f"{folder}/")
        if name == path or "/" in name:
            return None
        for suffix in suffixes:
            if name.endswith(suffix):
                key = canonical(name.removesuffix(suffix))
                return key if valid(key) else None
        return None

    return key_of


def _upper_key(key: str) -> bool:
    """Une clé de cartographie, reçue en majuscules ou en minuscules (nom de fichier)."""
    return is_valid_key(key.upper())


def _beside(folder: str) -> Callable[[str], str]:
    """Les pointeurs d'un document fait d'un seul fichier (BPMN, DMN) : un
    `<clé>.extend.yaml` à côté de lui, que rien d'autre n'écrit."""
    return lambda key: f"{folder}/{key.lower()}{EXTEND_SUFFIX}"


MODELS = "modeles"
SEQUENCES = "sequences"
PROCESSES = "processus"
DECISIONS = "decisions"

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
        # Ticket f67dbc4b : le Mermaid et son annexe ; les pointeurs vont dans l'annexe. Le
        # nom, le rattachement et l'origine sont des clés d'Ossie que le composant ne
        # dessine pas : les changer ne demande pas de recalcul.
        Genre(
            SEQUENCES,
            "cartographie:read",
            lambda key: (sequence_path(key), annex_path(key)),
            annex_path,
            _upper_key,
            _key_in(SEQUENCES_DIR, (SEQUENCE_SUFFIX, ANNEX_SUFFIX), is_valid_key, str.upper),
            canonical=str.upper,
            undrawn=frozenset({POINTERS_KEY, NAME_KEY, DETAIL_KEY, ORIGIN_KEY}),
        ),
        # Ticket 59ac0d8d : le fichier BPMN seul ; ses pointeurs à côté.
        Genre(
            PROCESSES,
            "cartographie:read",
            lambda key: (process_path(key),),
            _beside(PROCESSES_DIR),
            _upper_key,
            _key_in(PROCESSES_DIR, (PROCESS_SUFFIX,), is_valid_key, str.upper),
            canonical=str.upper,
        ),
        # Ticket acbc47fe : le fichier DMN seul ; le cliché cadre le graphe des décisions.
        # Une table de décision attend un export d'image de urban-dmn (son ticket 884646c9).
        Genre(
            DECISIONS,
            "cartographie:read",
            lambda key: (decision_path(key),),
            _beside(DECISIONS_DIR),
            _upper_key,
            _key_in(DECISIONS_DIR, (DECISION_SUFFIX,), is_valid_key, str.upper),
            canonical=str.upper,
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
    pointers = genre.pointers(key)
    digest = hashlib.sha256()
    for rel in files:
        path = root / rel
        digest.update(rel.encode("utf-8") + b"\0")
        if path.is_symlink():
            digest.update(b"\x01link")
        else:
            data = path.read_bytes() if path.is_file() else None
            if data is not None and rel == pointers:
                data = _drawn(data, genre.undrawn) or None
            digest.update(b"\x01absent" if data is None else data)
        digest.update(b"\0")
    return digest.hexdigest()


def _drawn(data: bytes, undrawn: frozenset[str]) -> bytes:
    """Ce que le dessin lit d'un fichier qui tient aussi les pointeurs (annexe d'une
    séquence) : sa forme lue sans les clés `undrawn`, en JSON stable ; vide s'il ne porte
    rien d'autre (le premier cliché d'une séquence sans annexe la crée : rien n'a changé).
    Illisible : tel quel."""
    try:
        value = yaml.safe_load(data.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        return data
    if not isinstance(value, dict):
        return data
    rest = {k: v for k, v in value.items() if k not in undrawn}
    if not rest:
        return b""
    return json.dumps(rest, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")


def document_of(path: str) -> tuple[Genre, str] | None:
    """Le genre et la clé du document dont `path` est un fichier de contenu ; None pour
    un autre fichier (le fichier de pointeurs compris)."""
    for genre in GENRES.values():
        key = genre.key_of(path)
        if key is not None:
            return genre, key
    return None
