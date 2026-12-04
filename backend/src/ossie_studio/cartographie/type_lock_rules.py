"""Refus liés aux verrous d'un type (ticket 77515264), pour les routes de l'écran : objet
importé verrouillé, création bloquée. À part de `type_locks` (que lit la cartographie) :
ils lisent la provenance des imports, qui dépend elle-même de la cartographie."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.imported import imported_by_on_disk
from ossie_studio.cartographie.referentiel_links import read_extend_data
from ossie_studio.cartographie.type_locks import TypeLocks, parse_locks


def read_locks(root: Path, type_slug: str) -> TypeLocks:
    """Les verrous du type, lus dans son fichier d'extension (absent : aucun)."""
    return parse_locks(read_extend_data(root, type_slug))


def locked_object(root: Path, type_slug: str, key: str) -> bool:
    """Vrai si l'objet est créé par un import et que son type verrouille les objets
    importés : lecture seule."""
    return read_locks(root, type_slug).imported and bool(imported_by_on_disk(root, type_slug, key))


def refuse_locked(root: Path, type_slug: str, key: str) -> None:
    if locked_object(root, type_slug, key):
        raise CartographieError("object_locked", status=403, key=f"{type_slug}/{key}")


def refuse_creation(root: Path, type_slug: str) -> None:
    if read_locks(root, type_slug).creation:
        raise CartographieError("type_creation_blocked", status=403, slug=type_slug)


def split_locked(root: Path, refs: list[str]) -> tuple[list[str], list[str]]:
    """(à supprimer, verrouillés) parmi des `type/CLÉ` — la suppression en masse garde
    les objets verrouillés, comme ceux qu'un modèle retient."""
    free: list[str] = []
    locked: list[str] = []
    for ref in refs:
        type_slug, _, key = ref.partition("/")
        (locked if key and locked_object(root, type_slug, key) else free).append(ref)
    return free, locked
