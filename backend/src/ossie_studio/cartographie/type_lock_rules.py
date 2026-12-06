"""Refus liés aux verrous d'un objet, pour les routes de l'écran : objet importé que son
type verrouille (ticket 77515264), verrou posé sur sa fiche (ticket fb3e6ee5), création
bloquée. À part de `type_locks` (que lit la cartographie) : ils lisent la provenance des
imports, qui dépend elle-même de la cartographie.

Les deux verrous se cumulent (décision de Gael, 06/12/2026 : le verrou de fiche
« s'ajoute » au verrou de type, qui reste tel quel). Une relation dont une extrémité est
verrouillée l'est aussi : la créer, la modifier ou la supprimer changerait ce que montre
la fiche verrouillée. L'import et l'écriture de l'agent ne passent pas par ici."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.imported import imported_by_on_disk
from ossie_studio.cartographie.model import (
    OBJECT_SUFFIX,
    OBJECTS_DIR,
    is_valid_key,
    object_ref,
    split_ref,
)
from ossie_studio.cartographie.object_lock import file_read_lockable
from ossie_studio.cartographie.referentiel_links import read_extend_data
from ossie_studio.cartographie.type_locks import TypeLocks, parse_locks
from ossie_studio.slugs import is_valid_slug

# Ce qui verrouille un objet, tel que la fiche le dit au survol des boutons.
BY_OBJECT, BY_TYPE, BY_END = "object", "type", "end"


@dataclass(frozen=True)
class ObjectLock:
    """Les verrous qui portent sur un objet. `ends` : pour une relation, ses extrémités
    verrouillées (`type/CLÉ`)."""

    by_object: bool = False
    by_type: bool = False
    ends: tuple[str, ...] = ()

    @property
    def locked(self) -> bool:
        return self.by_object or self.by_type or bool(self.ends)

    @property
    def by(self) -> str | None:
        """Le verrou que la fiche cite : le type d'abord, car le verrou de fiche ne peut
        pas le lever (critère 3) ; puis la fiche ; puis une extrémité."""
        if self.by_type:
            return BY_TYPE
        if self.by_object:
            return BY_OBJECT
        return BY_END if self.ends else None

    def payload(self) -> dict[str, object]:
        return {BY_OBJECT: self.by_object, BY_TYPE: self.by_type, "ends": list(self.ends)}


def read_locks(root: Path, type_slug: str) -> TypeLocks:
    """Les verrous du type, lus dans son fichier d'extension (absent : aucun)."""
    return parse_locks(read_extend_data(root, type_slug))


def _type_locked(root: Path, type_slug: str, key: str) -> bool:
    return read_locks(root, type_slug).imported and bool(imported_by_on_disk(root, type_slug, key))


def _own_lock(root: Path, type_slug: str, key: str) -> tuple[bool, bool]:
    """(verrou de fiche, verrou de type) de l'objet lui-même, sans ses extrémités."""
    obj = file_read_lockable(root, type_slug, key)
    return bool(obj is not None and obj.locked), _type_locked(root, type_slug, key)


def _end_ref(root: Path, value: str) -> tuple[str, str] | None:
    """(type, clé) d'une extrémité de relation. Une clé seule (forme d'avant le ticket
    421832ee) est cherchée dans les dossiers des types, sans lire toute la cartographie :
    la suppression en masse passe ici pour chaque objet du lot. Ambiguë : None, comme
    `Cartographie.resolve`."""
    type_slug, key = split_ref(value)
    if type_slug is not None:
        return type_slug, key
    if not is_valid_key(key):
        return None
    found = sorted((root / OBJECTS_DIR).glob(f"*/{key.lower()}{OBJECT_SUFFIX}"))
    return (found[0].parent.name, key) if len(found) == 1 else None


def locked_ends(root: Path, ends: tuple[str | None, ...]) -> tuple[str, ...]:
    """Les extrémités verrouillées (fiche ou type) parmi `ends`, en `type/CLÉ`. Une
    extrémité qui est elle-même une relation compte par ses propres verrous seulement :
    on ne remonte pas à ses extrémités (pas de récursion sur un graphe qui peut boucler)."""
    out: list[str] = []
    for value in ends:
        found = _end_ref(root, value) if value else None
        if found is None or not is_valid_slug(found[0]):
            continue
        if any(_own_lock(root, *found)):
            out.append(object_ref(*found))
    return tuple(dict.fromkeys(out))


def object_lock(root: Path, type_slug: str, key: str) -> ObjectLock:
    """Les verrous d'un objet : sa fiche, son type, et pour une relation ses extrémités."""
    obj = file_read_lockable(root, type_slug, key)
    ends = locked_ends(root, (obj.source, obj.target)) if obj is not None else ()
    flag = bool(obj is not None and obj.locked)
    return ObjectLock(by_object=flag, by_type=_type_locked(root, type_slug, key), ends=ends)


def locked_object(root: Path, type_slug: str, key: str) -> bool:
    """Vrai si l'objet est en lecture seule sur l'écran (un verrou au moins)."""
    return object_lock(root, type_slug, key).locked


def _refuse(lock: ObjectLock, ref: str) -> None:
    if lock.locked:
        by = lock.by or BY_OBJECT
        raise CartographieError("object_locked", status=403, key=ref, by=by, ends=list(lock.ends))


def refuse_locked(root: Path, type_slug: str, key: str) -> None:
    """Refuse toute écriture de l'écran sur un objet verrouillé (403 `object_locked`, avec
    ce qui le verrouille) : modifier, supprimer, tags, champs calculés."""
    _refuse(object_lock(root, type_slug, key), object_ref(type_slug, key))


def refuse_locked_ends(root: Path, ref: str, source: str | None, target: str | None) -> None:
    """Refuse de créer une relation dont une extrémité est verrouillée : avant le ticket
    fb3e6ee5 la création ne vérifiait rien, et « + Relier… » ajoutait une relation à une
    fiche verrouillée."""
    _refuse(ObjectLock(ends=locked_ends(root, (source, target))), ref)


def refuse_locked_detail(root: Path, before: str | None, after: str | None) -> None:
    """Refuse de rattacher un document de détail (BPMN, DMN, séquence) à un objet
    verrouillé, ou de l'en détacher : la section « Détail » de la fiche changerait.
    `before`, `after` : l'objet détaillé avant et après, `type/CLÉ` (None : aucun).
    Inchangé : rien à refuser. Éditer le contenu du document n'est pas concerné (hors
    périmètre du ticket : on ne fige que la fiche et ses relations)."""
    if before == after:
        return
    for ref in (before, after):
        found = split_ref(ref) if ref else None
        if found is not None and found[0] is not None:
            refuse_locked(root, found[0], found[1])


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
