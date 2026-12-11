"""Le contrôle et la reconstruction des fiches des producteurs de contenu (epic bc81f597,
ticket 79eb7c44).

Les fiches sont calculées à chaque publication d'après ce qu'elle contient (ticket cae6084d,
`production.py`). Une fiche peut pourtant ne plus correspondre à l'état publié : une pull
request fusionnée sur la forge après que la branche cible a bougé, une fiche modifiée à la
main dans le dépôt, un calcul qui a évolué avec l'application. Une fiche fausse ne se voit
pas : la recherche répond, avec un contenu périmé.

**Le contrôle** recalcule toutes les fiches de la portée (un type, ou tout l'espace) sur la
branche publiée et les compare aux fichiers présents, sans rien écrire. Il rend, par
gabarit : les fiches à jour, différentes, manquantes et en trop. Une fiche en trop est un
fichier `.gab.md` sans objet ou sans gabarit qui le produise ; elle se range sous le type et
le gabarit que nomme son chemin.

**« Tout régénérer »** corrige, dans le brouillon de la personne, ce qui diffère des fiches
recalculées sur la branche publiée : il écrit les fiches différentes ou manquantes et
supprime celles en trop, en comparant au brouillon (une fiche déjà corrigée n'est pas
réécrite, une fiche du brouillon revenue à jour sur la base y reprend sa version publiée).
Rien n'est publié à la place de la personne ; relancer sans rien avoir changé ne change
rien. La publication recalcule de toute façon chaque fiche du brouillon (`production.py`).
"""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.fiches import Linker, TypeTree
from ossie_studio.cartographie.gabarits import (
    GENERATED_DIR,
    fiche_of_path,
    fiche_path_of,
    producing,
)
from ossie_studio.cartographie.production import render_or_fail
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.tree_guard import is_plain_dir, is_plain_file, plain_path, read_plain_bytes

UP_TO_DATE, DIFFERENT, MISSING, EXTRA = "a_jour", "differentes", "manquantes", "en_trop"
STATES = (UP_TO_DATE, DIFFERENT, MISSING, EXTRA)


@dataclass
class GabaritCount:
    """Le compte d'un gabarit d'un type."""

    type: str
    gabarit: str
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(STATES, 0))

    def payload(self) -> dict[str, Any]:
        return {"type": self.type, "gabarit": self.gabarit, **self.counts}


@dataclass
class FicheCheck:
    """Le résultat du contrôle : les comptes par gabarit, et les fiches attendues de la
    portée (chemin → contenu), que « Tout régénérer » écrit."""

    groups: dict[tuple[str, str], GabaritCount] = field(default_factory=dict)
    expected: dict[str, bytes] = field(default_factory=dict)

    def count(self, path: str, state: str) -> None:
        type_slug, _stem, name = fiche_of_path(path) or ("", "", "")
        group = self.groups.setdefault((type_slug, name), GabaritCount(type_slug, name))
        group.counts[state] += 1

    def payload(self) -> dict[str, Any]:
        groups = [self.groups[key] for key in sorted(self.groups)]
        total = {state: sum(g.counts[state] for g in groups) for state in STATES}
        return {"gabarits": [g.payload() for g in groups], "total": total}


@dataclass
class Regeneration:
    """Ce que « Tout régénérer » a changé dans le brouillon."""

    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


def _in_scope(type_slug: str, types: Collection[str] | None) -> bool:
    return types is None or type_slug in types


def expected_fiches(
    space: Cartographie,
    link: Linker,
    types: Collection[str] | None = None,
    cat: Catalog | None = None,
) -> dict[str, bytes]:
    """Toutes les fiches de la portée, calculées : chaque objet d'un type à gabarits, pour
    chaque gabarit qui produit. Lève `FicheFailed` sur la première qui ne se calcule pas."""
    cat = cat or catalog()
    out: dict[str, bytes] = {}
    trees: dict[str, TypeTree] = {}
    for slug in sorted(space.gabarits):
        items = producing(space.gabarits[slug])
        if not items or slug not in space.types or not _in_scope(slug, types):
            continue
        for path, obj in sorted(space.objects_of(slug), key=lambda found: found[0]):
            for item in items:
                out[fiche_path_of(path, item.name)] = render_or_fail(
                    space, obj, item, trees, link, cat
                )
    return out


def present_fiches(root: Path, types: Collection[str] | None = None) -> dict[str, bytes]:
    """Les fichiers de fiches présents dans l'arbre, dans la portée (chemin → contenu). Un
    chemin qui passe par un lien symbolique est ignoré, comme partout."""
    out: dict[str, bytes] = {}
    base = root / GENERATED_DIR
    if not is_plain_dir(root, base):
        return out
    for type_dir in sorted(os.listdir(base)):
        if not _in_scope(type_dir, types) or not is_plain_dir(root, base / type_dir):
            continue
        for name in sorted(os.listdir(base / type_dir)):
            path = f"{GENERATED_DIR}/{type_dir}/{name}"
            if fiche_of_path(path) is not None and is_plain_file(root, root / path):
                out[path] = read_plain_bytes(root, root / path)
    return out


def check_fiches(
    root: Path, link: Linker, types: Collection[str] | None = None, cat: Catalog | None = None
) -> FicheCheck:
    """Le contrôle sur l'arbre `root` (la branche publiée) : rien n'est écrit."""
    space = read_cartographie(root, cat)
    out = FicheCheck(expected=expected_fiches(space, link, types, cat))
    present = present_fiches(root, types)
    for path, content in out.expected.items():
        current = present.get(path)
        out.count(
            path, MISSING if current is None else UP_TO_DATE if current == content else DIFFERENT
        )
    for path in present.keys() - out.expected.keys():
        out.count(path, EXTRA)
    return out


def regenerate(
    root: Path, expected: Mapping[str, bytes], types: Collection[str] | None = None
) -> Regeneration:
    """« Tout régénérer » dans l'arbre du brouillon `root` : les fiches attendues (calculées
    sur la branche publiée) y sont écrites là où elles diffèrent, et les fiches de la portée
    qu'aucun calcul ne produit en sont retirées. À appeler par l'écrivain du brouillon."""
    present = present_fiches(root, types)
    out = Regeneration()
    for path in sorted(expected):
        if present.get(path) != expected[path]:
            target = plain_path(root, root / path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(expected[path])
            out.written.append(path)
    for path in sorted(present.keys() - expected.keys()):
        plain_path(root, root / path).unlink()
        out.removed.append(path)
    return out
