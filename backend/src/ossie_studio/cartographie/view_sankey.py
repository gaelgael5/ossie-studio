"""La vue « Sankey » des relations (ticket f92a7f94, epic « Mise en forme des relations -
Sankey ») : son réglage et son contrôle. Les données de la fiche sont calculées dans
`view_sankey_data` (qui lit l'espace).

Réglage : `relation` (un type de relation), `objets` (filtre facultatif sur les voisins),
`epaisseur` : `{selon: nombre}` (défaut) ou `{selon: propriete, propriete}` — une
propriété numérique du type de relation.

Ce module ne lit pas l'espace : `views` l'importe pour son registre de contrôles.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.errors import CartographieError

if TYPE_CHECKING:
    from ossie_studio.cartographie.views import View, ViewContext

SANKEY = "sankey"
THICKNESS_COUNT = "nombre"
THICKNESS_PROPERTY = "propriete"
THICKNESS_SOURCES = (THICKNESS_COUNT, THICKNESS_PROPERTY)


def thickness(entry: Mapping[str, Any]) -> dict[str, Any]:
    """L'épaisseur réglée, avec sa valeur par défaut (le nombre de relations)."""
    raw = entry.get("epaisseur")
    raw = raw if isinstance(raw, dict) else {}
    return {"selon": raw.get("selon", THICKNESS_COUNT), "propriete": raw.get("propriete", "")}


def check_sankey(view: View, rank: int, context: ViewContext) -> None:
    """Refus nommés avec le rang : relation ou type d'objet inconnus ; épaisseur
    illisible ou selon un critère inconnu ; propriété absente du type de relation ou non
    numérique dans son schéma."""
    entry = view.entry
    relation = entry.get("relation")
    if not isinstance(relation, str) or relation not in context.relation_types:
        raise CartographieError(
            "view_relation_unknown", status=400, rank=rank, relation=str(relation)
        )
    objects = entry.get("objets") or []
    if not isinstance(objects, list) or not all(isinstance(o, str) for o in objects):
        raise CartographieError("view_entry_invalid", status=400, rank=rank, key="objets")
    for object_type in objects:
        if object_type not in context.object_types:
            raise CartographieError(
                "view_object_type_unknown", status=400, rank=rank, type=object_type
            )
    if "epaisseur" in entry and not isinstance(entry["epaisseur"], dict):
        raise CartographieError("view_entry_invalid", status=400, rank=rank, key="epaisseur")
    spec = thickness(entry)
    if spec["selon"] not in THICKNESS_SOURCES:
        raise CartographieError(
            "view_thickness_unknown", status=400, rank=rank, by=str(spec["selon"])
        )
    if spec["selon"] == THICKNESS_PROPERTY:
        prop = spec["propriete"]
        if prop not in context.properties.get(relation, ()):
            raise CartographieError(
                "view_thickness_property_unknown", status=400, rank=rank, property=str(prop)
            )
        if prop not in context.numeric.get(relation, ()):
            raise CartographieError(
                "view_thickness_property_not_numeric", status=400, rank=rank, property=prop
            )
