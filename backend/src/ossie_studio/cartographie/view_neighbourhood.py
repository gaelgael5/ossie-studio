"""La vue « Voisinage » des relations (ticket f0ac44f6, epic « Mise en forme des relations -
Voisinage ») : son réglage et son contrôle. Les données de la fiche sont calculées dans
`view_neighbourhood_data` (qui lit l'espace).

Réglage : `relations` (1 à 5 types de relation, suivis dans les deux sens), `objets`
(filtre facultatif : un objet d'un autre type n'est ni affiché ni traversé),
`profondeur` (1 à 3, 2 par défaut ; la fiche peut en changer sans recharger).

Simulation orientée (ticket 3c8cc298) : `propagation`, facultative, donne pour une
relation de `relations` le sens dans lequel l'indisponibilité se propage :
`vers_cibles`, `vers_sources` ou `les_deux` (défaut). L'écran fait le calcul.

Ce module ne lit pas l'espace : `views` l'importe pour son registre de contrôles.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ossie_studio.cartographie.errors import CartographieError

if TYPE_CHECKING:
    from ossie_studio.cartographie.views import View, ViewContext

NEIGHBOURHOOD = "voisinage"
MAX_RELATIONS = 5
MAX_DEPTH = 3
DEFAULT_DEPTH = 2
PROPAGATIONS = ("vers_cibles", "vers_sources", "les_deux")


def check_neighbourhood(view: View, rank: int, context: ViewContext) -> None:
    """Refus nommés avec le rang : liste de relations vide, de plus de 5 ou illisible ;
    relation ou type d'objet inconnus ; profondeur hors de 1 à 3 ; propagation illisible,
    d'une valeur inconnue ou pour une relation absente de `relations`."""
    entry = view.entry
    relations = entry.get("relations")
    if (
        not isinstance(relations, list)
        or not all(isinstance(r, str) for r in relations)
        or not 1 <= len(relations) <= MAX_RELATIONS
    ):
        raise CartographieError(
            "view_relations_invalid", status=400, rank=rank, min=1, max=MAX_RELATIONS
        )
    for relation in relations:
        if relation not in context.relation_types:
            raise CartographieError(
                "view_relation_unknown", status=400, rank=rank, relation=relation
            )
    objects = entry.get("objets") or []
    if not isinstance(objects, list) or not all(isinstance(o, str) for o in objects):
        raise CartographieError("view_entry_invalid", status=400, rank=rank, key="objets")
    for object_type in objects:
        if object_type not in context.object_types:
            raise CartographieError(
                "view_object_type_unknown", status=400, rank=rank, type=object_type
            )
    propagation = entry.get("propagation", {})
    if not isinstance(propagation, dict):
        raise CartographieError("view_entry_invalid", status=400, rank=rank, key="propagation")
    for relation, way in propagation.items():
        if relation not in relations:
            raise CartographieError(
                "view_propagation_relation", status=400, rank=rank, relation=str(relation)
            )
        if way not in PROPAGATIONS:
            raise CartographieError(
                "view_propagation_unknown", status=400, rank=rank, value=str(way)
            )
    depth = entry.get("profondeur", DEFAULT_DEPTH)
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= MAX_DEPTH:
        raise CartographieError("view_depth_invalid", status=400, rank=rank, min=1, max=MAX_DEPTH)
