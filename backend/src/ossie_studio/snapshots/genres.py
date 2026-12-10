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

Un modèle, un processus et une décision dessinent aussi **les noms à jour des objets de la
cartographie** qu'ils désignent, lus dans les fichiers de ces objets (ticket 540dbded,
décision de Gael du 10 décembre 2026 : « oui ») : renommer un objet change l'image sans
toucher au document. L'empreinte compte donc ces noms (`shows`), et eux seuls : une autre
propriété d'un objet, que l'image ne montre pas, ne demande pas de recalcul. Les objets
désignés se lisent un par un, jamais toute la cartographie.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.decision import (
    DECISION_SUFFIX,
    DECISIONS_DIR,
    decision_path,
    parse_decision,
)
from ossie_studio.cartographie.diagram import (
    GRAPHIC_SUFFIX,
    MODEL_SUFFIX,
    MODELS_DIR,
    diagram_path,
    graphic_path,
    parse_diagram,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    OBJECTS_DIR,
    is_valid_key,
    object_location,
    object_path,
    parse_object,
)
from ossie_studio.cartographie.process import (
    PROCESS_SUFFIX,
    PROCESSES_DIR,
    parse_process,
    process_path,
)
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
from ossie_studio.repo_files import DiskFiles
from ossie_studio.schema_extend import EXTEND_SUFFIX
from ossie_studio.slugs import is_valid_slug
from ossie_studio.snapshots.pointers import POINTERS_KEY
from ossie_studio.tree_guard import is_plain_dir


@dataclass(frozen=True, order=True)
class Shown:
    """Un objet de la cartographie dont l'image montre le nom, tel que le document le
    désigne (ticket 540dbded) : sa clé, et son type quand le document le donne. `by_key` :
    introuvable par son type, l'objet se cherche par sa clé seule, comme à l'ouverture d'un
    processus ou d'une décision (`resolve_reference`) ; un modèle cite le fichier même."""

    key: str
    type: str = ""
    by_key: bool = True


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
    # Les objets de la cartographie dont l'image montre le nom à jour (ticket 540dbded),
    # lus dans le document sous la racine ; None : l'image n'en montre aucun.
    shows: Callable[[Path, str], list[Shown]] | None = None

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


def _model_shows(root: Path, slug: str) -> list[Shown]:
    """Les objets qu'une vue du modèle dessine (nœuds et connexions), par le fichier que le
    modèle charge pour chacun (`documents`) : le composant y lit le nom (règle par défaut
    `name` ← `$.nom`). Un objet chargé qu'aucune vue ne place n'est pas dessiné."""
    rel = diagram_path(slug)
    try:
        diagram = parse_diagram(DiskFiles(root).read_text(rel), rel)
    except (OSError, UnicodeDecodeError, CartographieError):
        return []
    drawn: set[str] = set()
    for view in diagram.views:
        drawn.update(node.element.lower() for _where, node in view.walk() if node.element)
        drawn.update(c.relationship.lower() for c in view.connections)
    shown: list[Shown] = []
    for doc in dict.fromkeys(diagram.documents):
        place = object_location(doc)
        if place is not None and place[1] in drawn and object_path(*place) == doc:
            shown.append(Shown(place[1].upper(), place[0], by_key=False))
    return shown


def _references(
    parse: Callable[[str], Any], path: Callable[[str], str], undrawn: frozenset[str]
) -> Callable[[Path, str], list[Shown]]:
    """Les objets rattachés aux éléments d'un fichier BPMN ou DMN, dont le composant remet
    le nom à jour (`references`). Les rattachements `undrawn` portent sur un élément que le
    dessin ne trace pas (processus métier détaillé, collaboration, objet détaillé d'une
    décision) : leur nom ne change pas l'image."""

    def shows(root: Path, key: str) -> list[Shown]:
        try:
            found = parse(DiskFiles(root).read_text(path(key)))
        except (OSError, UnicodeDecodeError, ValueError, CartographieError):
            return []
        return [Shown(r.key, r.type) for r in found.references if r.kind not in undrawn]

    return shows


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
            shows=_model_shows,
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
            shows=_references(parse_process, process_path, frozenset({"process", "collaboration"})),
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
            shows=_references(parse_decision, decision_path, frozenset({"definitions"})),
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
    if genre.shows is not None:
        # Ticket 540dbded : le nom à jour de chaque objet montré, ou son absence.
        digest.update(b"\x02noms\0")
        for spot, place, name in shown_names(root, genre, key):
            digest.update(f"{spot.type}/{spot.key}\0{place or ''}\0".encode())
            if place is None:
                digest.update(b"\x01absent")
            else:
                digest.update(b"\x01illisible" if name is None else name.encode("utf-8"))
            digest.update(b"\0")
    return digest.hexdigest()


class _Objects:
    """Les fichiers d'objets d'une vue, lus sans suivre aucun lien symbolique
    (`tree_guard`). Les dossiers des types ne se listent qu'au besoin (clé seule)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files = DiskFiles(root)
        self._folders: list[str] | None = None

    def folders(self) -> list[str]:
        if self._folders is None:
            base = self.root / OBJECTS_DIR
            found = sorted(p.name for p in base.iterdir()) if is_plain_dir(self.root, base) else []
            self._folders = [f for f in found if is_valid_slug(f)]
        return self._folders

    def resolve(self, spot: Shown) -> str | None:
        """Le fichier de l'objet désigné : par son type et sa clé, sinon (`by_key`) par sa
        clé seule si un seul type la porte. Une clé ou un type mal formés (`..`) ne
        désignent aucun fichier."""
        if not is_valid_key(spot.key):
            return None
        if spot.type and is_valid_slug(spot.type):
            rel = object_path(spot.type, spot.key)
            if self.files.is_file(rel):
                return rel
        if not spot.by_key:
            return None
        found = [
            rel
            for rel in (object_path(folder, spot.key) for folder in self.folders())
            if self.files.is_file(rel)
        ]
        return found[0] if len(found) == 1 else None

    def name(self, rel: str) -> str | None:
        try:
            return parse_object(self.files.read_text(rel)).name
        except (OSError, UnicodeDecodeError, CartographieError):
            return None


def shown_objects(
    root: Path, genre: Genre, key: str, objects: _Objects | None = None
) -> list[tuple[Shown, str | None]]:
    """Les objets dont l'image du document montre le nom, chacun avec le fichier qui le
    porte sous `root` (None : introuvable, supprimé, ou clé ambiguë)."""
    if genre.shows is None:
        return []
    objects = objects or _Objects(root)
    return [(spot, objects.resolve(spot)) for spot in sorted(set(genre.shows(root, key)))]


def shown_names(root: Path, genre: Genre, key: str) -> list[tuple[Shown, str | None, str | None]]:
    """`shown_objects`, avec le nom lu dans chaque fichier (None : illisible)."""
    objects = _Objects(root)
    return [
        (spot, rel, objects.name(rel) if rel is not None else None)
        for spot, rel in shown_objects(root, genre, key, objects)
    ]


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
