"""La vue « Matrice » des relations (ticket a6024b5f, epic « Mise en forme des relations -
Matrice ») : son réglage et son contrôle. Les données de la fiche sont calculées dans
`view_matrix_data` (qui lit l'espace).

Mode Couverture : `lignes` = `{relation, sens, objets, profondeur}`, les objets atteints
depuis l'objet de la fiche par cette relation (profondeur 2 : les enfants des enfants,
par la même relation) ; `colonnes` = `{relation, sens, objets}`, les objets reliés aux
objets des lignes par cette relation ; une case compte les relations `colonnes.relation`
entre l'objet de la ligne et celui de la colonne.

Mode Échanges (ticket 1581831e) : `voisins` = `{relation, sens, objets}` (sens
`sortantes`, `entrantes` ou `les_deux`, défaut `les_deux`), les objets reliés à l'objet de
la fiche par cette relation ; lignes et colonnes = l'objet de la fiche puis ses voisins ;
une case compte les relations `voisins.relation` dont la source est l'objet de la ligne et
la cible celui de la colonne.

Option `presence_seule` (ticket eebf3bda, les deux modes) : booléen, faux par défaut ;
l'écran montre une coche au lieu du nombre. Les données ne changent pas.

Ce module ne lit pas l'espace : `views` l'importe pour son registre de contrôles.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.errors import CartographieError

if TYPE_CHECKING:
    from ossie_studio.cartographie.views import View, ViewContext

MATRIX = "matrice"
COVERAGE = "couverture"
EXCHANGES = "echanges"
MATRIX_MODES = (COVERAGE, EXCHANGES)
DIRECTIONS = ("sortantes", "entrantes")
# Les voisins d'un objet (mode Échanges) : un sens, ou les deux.
BOTH = "les_deux"
NEIGHBOUR_DIRECTIONS = (*DIRECTIONS, BOTH)
# Profondeur des lignes : l'objet de la fiche → niveau 1 (→ niveau 2).
MAX_ROW_DEPTH = 2
# Au-delà, la matrice ne se lit plus dans une fiche : les 50 premières lignes et colonnes.
MAX_AXIS = 50


def axis(entry: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Un axe réglé (`lignes`, `colonnes`, `voisins`), avec ses valeurs par défaut."""
    raw = entry.get(key)
    raw = raw if isinstance(raw, dict) else {}
    objects = raw.get("objets") or []
    return {
        "relation": raw.get("relation", ""),
        "sens": raw.get("sens", BOTH if key == "voisins" else "sortantes"),
        "objets": tuple(objects) if isinstance(objects, list) else objects,
        "profondeur": raw.get("profondeur", 1),
    }


def _check_axis(
    entry: Mapping[str, Any],
    key: str,
    rank: int,
    context: ViewContext,
    depth: bool,
    directions: tuple[str, ...] = DIRECTIONS,
) -> None:
    raw = entry.get(key)
    if not isinstance(raw, dict):
        raise CartographieError("view_entry_invalid", status=400, rank=rank, key=key)
    spec = axis(entry, key)
    if not isinstance(spec["relation"], str) or spec["relation"] not in context.relation_types:
        raise CartographieError(
            "view_relation_unknown", status=400, rank=rank, relation=str(spec["relation"])
        )
    if spec["sens"] not in directions:
        raise CartographieError(
            "view_direction_unknown", status=400, rank=rank, direction=str(spec["sens"])
        )
    objects = spec["objets"]
    if not isinstance(objects, tuple) or not all(isinstance(o, str) for o in objects):
        raise CartographieError("view_entry_invalid", status=400, rank=rank, key=key)
    for object_type in objects:
        if object_type not in context.object_types:
            raise CartographieError(
                "view_object_type_unknown", status=400, rank=rank, type=object_type
            )
    if depth:
        value = spec["profondeur"]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_ROW_DEPTH:
            raise CartographieError(
                "view_depth_invalid", status=400, rank=rank, min=1, max=MAX_ROW_DEPTH
            )


def check_matrix(view: View, rank: int, context: ViewContext) -> None:
    """Refus nommés avec le rang : mode inconnu ; axe absent ou illisible ; relation,
    sens, type d'objet inconnus ; profondeur des lignes hors de 1 à 2."""
    mode = view.entry.get("mode")
    if mode not in MATRIX_MODES:
        raise CartographieError("view_mode_unknown", status=400, rank=rank, mode=str(mode))
    if not isinstance(view.entry.get("presence_seule", False), bool):
        raise CartographieError("view_entry_invalid", status=400, rank=rank, key="presence_seule")
    if mode == EXCHANGES:
        _check_axis(view.entry, "voisins", rank, context, False, NEIGHBOUR_DIRECTIONS)
        return
    _check_axis(view.entry, "lignes", rank, context, depth=True)
    _check_axis(view.entry, "colonnes", rank, context, depth=False)
