"""Les liens d'une définition vers le reste de l'espace (epic « Définitions d'entreprise »
b4ec4298).

**Objets de la cartographie** (ticket docflow 8b25f7c6) : la définition désigne des objets
(relations comprises) par leur identifiant `type/CLÉ` (règle d'identité de la cartographie,
ticket 421832ee), dans la rubrique `objets` de son fichier. Rien n'est écrit dans les
fichiers des objets : la fiche d'un objet retrouve les définitions qui le citent en lisant
les définitions.

Un objet disparu (supprimé, ou dont la clé a changé) reste cité : la définition l'affiche
comme introuvable, et la validation avant publication le signale en **avertissement** sur le
fichier de la définition (`definitions.rules`). Jamais de remplacement automatique d'une
référence par une autre.

L'objet se lit à son chemin, déduit de son type et de sa clé (`cartographie.model.object_path`) :
une lecture de fichier par référence, sans relire toute la cartographie.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    CartoObject,
    object_path,
    parse_object,
    parse_type,
    split_ref,
    type_path,
)

# `<slug du type>/<CLÉ>` : le type est obligatoire (une clé seule n'est unique que dans son
# type depuis le ticket 421832ee).
_OBJECT_REF = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*/[A-Z0-9]+(?:-[A-Z0-9]+)*$")


def is_object_ref(value: str) -> bool:
    return bool(_OBJECT_REF.fullmatch(value))


def find_object(root: Path, ref: str) -> CartoObject | None:
    """L'objet que désigne `ref` dans la vue, ou None s'il n'existe pas (ou plus)."""
    if not is_object_ref(ref):
        return None
    type_slug, key = split_ref(ref)
    file = root / object_path(type_slug or "", key)
    if not file.is_file():
        return None
    try:
        obj = parse_object(file.read_text(encoding="utf-8"))
    except (CartographieError, OSError, UnicodeDecodeError):
        return None
    return obj if obj.key == key and obj.type == type_slug else None


@dataclass
class ObjectReader:
    """Résout des références d'objets dans une vue, en gardant les titres des types lus."""

    root: Path
    _titles: dict[str, str] = field(default_factory=dict)

    def type_title(self, slug: str) -> str:
        if slug not in self._titles:
            title = slug
            file = self.root / type_path(slug)
            try:
                title = parse_type(slug, file.read_text(encoding="utf-8")).title or slug
            except (CartographieError, OSError, UnicodeDecodeError):
                pass
            self._titles[slug] = title
        return self._titles[slug]

    def entry(self, ref: str) -> dict[str, Any]:
        """Un objet cité, pour la fiche de la définition : son type (et son titre), sa clé,
        son nom, s'il est une relation, et s'il existe encore (`found`)."""
        type_slug, key = split_ref(ref)
        obj = find_object(self.root, ref)
        return {
            "ref": ref,
            "type": type_slug or "",
            "key": key,
            "type_title": self.type_title(type_slug) if type_slug else "",
            "name": obj.name if obj is not None else "",
            "relation": obj.is_relation if obj is not None else False,
            "found": obj is not None,
        }


def hidden_entry(ref: str) -> dict[str, Any]:
    """Un objet cité, montré à qui ne lit pas la cartographie : sa référence seule (ni son
    nom ni son existence, que le droit `cartographie:read` protège)."""
    type_slug, key = split_ref(ref)
    return {
        "ref": ref,
        "type": type_slug or "",
        "key": key,
        "type_title": "",
        "name": "",
        "relation": False,
        "found": None,
    }


def missing_objects(root: Path, refs: tuple[str, ...]) -> list[str]:
    """Les références (bien formées) qui ne désignent plus aucun objet de la vue."""
    return [r for r in refs if is_object_ref(r) and find_object(root, r) is None]
