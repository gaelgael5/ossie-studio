"""Présentation des objets reliés dans la fiche d'un objet (ticket 2db5c355, Gael :
« dans une chaîne de valeur je voudrais pouvoir voir les étapes de la chaîne de valeur
comme une suite de chevrons, l'ordre étant défini par une propriété dans l'objet de la
relation »).

Réglée par type, dans la section `presentations` du fichier d'extension (réglages
d'Ossie à côté du type, pas dans son JSON Schema). Chaque entrée dit comment montrer
les objets reliés par un type de relation :

- `format` : `chevrons` (seul format pour l'instant ; la liste en accueillera d'autres) ;
- `relation` : slug du type de relation ;
- `sens` : `sortantes` (l'objet est la source : une chaîne de valeur « se compose de »
  ses étapes) ou `entrantes` ;
- `ordre` : propriété ajoutée du type de relation qui range les objets ; vide : par nom.

L'écran calcule l'affichage à partir des relations de la fiche (elles portent déjà
leurs propriétés) : rien n'est calculé ici, seul le réglage est lu, contrôlé et écrit.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ossie_studio.cartographie.errors import CartographieError

PRESENTATIONS_KEY = "presentations"
FORMATS = ("chevrons",)
DIRECTIONS = ("sortantes", "entrantes")
# Au-delà, la fiche devient une pile de bandeaux.
MAX_PRESENTATIONS = 5


@dataclass(frozen=True)
class Presentation:
    format: str
    relation: str
    direction: str = "sortantes"
    order: str = ""

    def payload(self) -> dict[str, str]:
        out = {"format": self.format, "relation": self.relation, "sens": self.direction}
        if self.order:
            out["ordre"] = self.order
        return out


def parse_presentations(data: Mapping[str, Any]) -> list[Presentation]:
    """La section `presentations` du fichier d'extension (déjà lu). Illisible :
    CartographieError « type_extend_unreadable »."""
    raw = data.get(PRESENTATIONS_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CartographieError(
            "type_extend_unreadable", detail=f"{PRESENTATIONS_KEY} : liste attendue"
        )
    out: list[Presentation] = []
    for index, entry in enumerate(raw):
        fields = (
            [entry.get(k, d) for k, d in (("format", None), ("relation", None),
                                          ("sens", "sortantes"), ("ordre", ""))]
            if isinstance(entry, dict)
            else [None]
        )  # fmt: skip
        if not all(isinstance(f, str) for f in fields):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{PRESENTATIONS_KEY}[{index}] illisible"
            )
        out.append(Presentation(*fields))
    return out


def presentations_section(items: Iterable[Presentation]) -> list[dict[str, str]] | None:
    """La section à écrire, dans l'ordre (None : retirée)."""
    return [item.payload() for item in items] or None


def check_presentations(
    items: list[Presentation], relation_properties: Mapping[str, Iterable[str]]
) -> None:
    """Refus nommés, sur la première entrée fautive. `relation_properties` : pour chaque
    type de relation de l'espace, ses propriétés ajoutées."""
    if len(items) > MAX_PRESENTATIONS:
        raise CartographieError("presentation_too_many", status=400, max=MAX_PRESENTATIONS)
    for rank, item in enumerate(items, start=1):
        if item.format not in FORMATS:
            raise CartographieError(
                "presentation_format_unknown", status=400, rank=rank, format=item.format
            )
        if item.direction not in DIRECTIONS:
            raise CartographieError(
                "presentation_direction_unknown", status=400, rank=rank, direction=item.direction
            )
        if item.relation not in relation_properties:
            raise CartographieError(
                "presentation_relation_unknown", status=400, rank=rank, relation=item.relation
            )
        if item.order and item.order not in set(relation_properties[item.relation]):
            raise CartographieError(
                "presentation_order_unknown",
                status=400,
                rank=rank,
                relation=item.relation,
                property=item.order,
            )
