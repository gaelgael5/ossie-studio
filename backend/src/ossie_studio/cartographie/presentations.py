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
- `ordre` : propriété ajoutée du type de relation qui range les objets ; vide : par nom ;
- `ordre_sur` : `relation` (défaut : la propriété est celle du type de relation) ou
  `objet` (une propriété de l'objet relié, Gael : « j'ai ajouté une propriété sortValue
  dans l'objet target ») ;
- `objets` : types des objets reliés à montrer (ticket f827943f, Gael : « un filtre sur
  les objets en plus du type de relation ») ; absente ou vide : tous ;
- `titre` : titre du bloc dans la fiche (ticket 99ea4fc6, Gael : « la possibilité de
  mettre un titre au bloc ») ; absent : le titre du type de relation.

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
ORDER_SOURCES = ("relation", "objet")
# Au-delà, la fiche devient une pile de bandeaux.
MAX_PRESENTATIONS = 5
# Le titre tient sur la ligne d'en-tête du bloc.
MAX_TITLE = 80


@dataclass(frozen=True)
class Presentation:
    format: str
    relation: str
    direction: str = "sortantes"
    order: str = ""
    objects: tuple[str, ...] = ()
    order_on: str = "relation"
    title: str = ""

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "format": self.format,
            "relation": self.relation,
            "sens": self.direction,
        }
        if self.order:
            out["ordre"] = self.order
            if self.order_on != "relation":
                out["ordre_sur"] = self.order_on
        if self.objects:
            out["objets"] = list(self.objects)
        if self.title:
            out["titre"] = self.title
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
        objects = entry.get("objets") or [] if isinstance(entry, dict) else []
        order_on = entry.get("ordre_sur", "relation") if isinstance(entry, dict) else None
        title = entry.get("titre", "") if isinstance(entry, dict) else None
        if not all(isinstance(f, str) for f in [*fields, order_on, title]) or not (
            isinstance(objects, list) and all(isinstance(o, str) for o in objects)
        ):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{PRESENTATIONS_KEY}[{index}] illisible"
            )
        fmt, relation, direction, order = (str(f) for f in fields)
        out.append(
            Presentation(fmt, relation, direction, order, tuple(objects), str(order_on), str(title))
        )
    return out


def presentations_section(items: Iterable[Presentation]) -> list[dict[str, Any]] | None:
    """La section à écrire, dans l'ordre (None : retirée)."""
    return [item.payload() for item in items] or None


def check_presentations(
    items: list[Presentation],
    relation_properties: Mapping[str, Iterable[str]],
    object_types: Iterable[str] = (),
    object_properties: Mapping[str, Iterable[str]] | None = None,
) -> None:
    """Refus nommés, sur la première entrée fautive. `relation_properties` : pour chaque
    type de relation de l'espace, ses propriétés ajoutées ; `object_types` : les types
    d'objet de l'espace (filtre `objets`) ; `object_properties` : pour chaque type
    d'objet, ses propriétés ajoutées (ordre pris sur l'objet relié)."""
    known_objects = set(object_types)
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
        if len(item.title) > MAX_TITLE:
            raise CartographieError(
                "presentation_title_too_long", status=400, rank=rank, max=MAX_TITLE
            )
        if item.order_on not in ORDER_SOURCES:
            raise CartographieError(
                "presentation_order_source_unknown", status=400, rank=rank, source=item.order_on
            )
        if item.order and item.order_on == "objet":
            # Une propriété d'un des types d'objet montrés (tous si pas de filtre).
            by_type = object_properties or {}
            candidates = item.objects or tuple(by_type)
            if not any(item.order in set(by_type.get(t, ())) for t in candidates):
                raise CartographieError(
                    "presentation_order_unknown",
                    status=400,
                    rank=rank,
                    relation=item.relation,
                    property=item.order,
                )
        elif item.order and item.order not in set(relation_properties[item.relation]):
            raise CartographieError(
                "presentation_order_unknown",
                status=400,
                rank=rank,
                relation=item.relation,
                property=item.order,
            )
        for object_type in item.objects:
            if object_type not in known_objects:
                raise CartographieError(
                    "presentation_object_type_unknown",
                    status=400,
                    rank=rank,
                    type=object_type,
                )
