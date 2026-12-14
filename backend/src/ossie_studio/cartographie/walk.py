"""Parcours en largeur de la cartographie depuis un objet, partagé par la vue « Voisinage »
de la fiche d'un objet (ticket f0ac44f6) et le filtre `voisin_de` de `list_documents`
(ticket 59ccd341).

Le parcours ne lit pas la cartographie lui-même : il reçoit les liens d'un objet
(`links_of`) et ce qui peut être atteint (`admitted`). Il marche donc sur la cartographie
lue dans les fichiers (`Cartographie`) comme sur celle de l'index des documents
(`IndexedCartographie`), et suit les relations que l'appelant choisit : celles réglées dans
la vue, ou toutes, ou un seul type.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

# Un lien : (relation, source, cible), chaque extrémité en `type/CLÉ` résolu ; None, une
# extrémité absente ou introuvable — la relation est rendue, jamais traversée par là.
Link = tuple[str, str | None, str | None]
LinksOf = Callable[[str], Iterable[Link]]


def levels(
    start: str,
    links_of: LinksOf,
    admitted: Callable[[str], bool],
    depth: int,
    limit: int | None = None,
) -> tuple[dict[str, int], int | None]:
    """Le niveau de chaque objet atteint en `depth` pas au plus — la distance la plus
    courte, l'objet de départ au niveau 0 — et le niveau où le parcours s'est arrêté faute
    de place (None : rien de coupé). Un objet hors de `admitted` n'est ni gardé ni
    traversé ; un objet atteint par deux chemins n'est gardé qu'une fois. Au-delà de
    `limit` objets atteints (sans compter le départ), le parcours s'arrête : il garde les
    plus proches, dans l'ordre de `links_of`."""
    level = {start: 0}
    frontier = [start]
    for step in range(1, depth + 1):
        reached = []
        for node in frontier:
            for _relation, source, target in links_of(node):
                other = target if source == node else source
                if other is None or other in level or not admitted(other):
                    continue
                if limit is not None and len(level) > limit:
                    return level, step
                level[other] = step
                reached.append(other)
        frontier = reached
    return level, None


@dataclass(frozen=True)
class Around:
    """Les relations autour d'un objet (ticket 59ccd341) : pour chacune, son niveau et, si
    elle touche l'objet, son sens vu de lui."""

    start: str
    # Les objets atteints, avec leur niveau (le départ au niveau 0).
    level: dict[str, int]
    # Relation → (niveau, sens) ; sens : « outgoing », « incoming », « both » (une relation
    # de l'objet vers lui-même), None pour une relation qui ne le touche pas.
    relations: dict[str, tuple[int, str | None]]
    # Le premier niveau où le parcours a été coupé (`levels`) ; None : rien de coupé.
    truncated_at: int | None


def around(
    start: str,
    links_of: LinksOf,
    admitted: Callable[[str], bool],
    depth: int,
    limit: int | None = None,
) -> Around:
    """Les relations autour de `start`, sur `depth` niveaux.

    Au niveau 1 : les relations qui touchent l'objet, dans les deux sens — exactement ce que
    rendent ensemble les filtres `source` et `cible`. Au-delà : toutes les relations entre
    objets atteints, latérales comprises (deux voisins reliés entre eux, décision de Gael
    du 9 décembre 2026). Le niveau d'une relation est celui de son extrémité la plus
    éloignée de l'objet ; une extrémité absente compte un pas de plus que l'autre, si bien
    qu'une relation qui pend d'un objet du dernier niveau reste dehors."""
    level, truncated = levels(start, links_of, admitted, depth, limit)
    relations: dict[str, tuple[int, str | None]] = {}
    for node in [start] if depth == 1 else list(level):
        for relation, source, target in links_of(node):
            if relation in relations:
                continue
            known = [end for end in (source, target) if end is not None]
            if any(end not in level for end in known):
                continue
            # Au moins 1 : une relation de l'objet vers lui-même le touche.
            far = max(1, max(level[end] for end in known) + (1 if len(known) < 2 else 0))
            if far > depth:
                continue
            relations[relation] = (far, _direction(start, source, target))
    return Around(start, level, relations, truncated)


def _direction(start: str, source: str | None, target: str | None) -> str | None:
    if source == start and target == start:
        return "both"
    if source == start:
        return "outgoing"
    if target == start:
        return "incoming"
    return None
