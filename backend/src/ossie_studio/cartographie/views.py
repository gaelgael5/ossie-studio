"""Les vues des relations dans la fiche des objets d'un type (ticket 9dcdab3d, epic
« Mise en forme des relations - Matrice »).

Gael (01/12/2026) : la matrice, le voisinage et le Sankey forment un bloc indépendant des
présentations. Une présentation (section `presentations`) décrit une seule relation vue
depuis l'objet ; une vue porte sur plusieurs relations ou plusieurs niveaux. Section
`vues` du fichier d'extension du type, à côté de `presentations` : une liste ordonnée
d'entrées `{format, titre, …}`, les clés propres à chaque format étant définies par le
ticket du format. Au plus `MAX_VIEWS` vues par type, en plus des présentations.

Un format inconnu (pas encore livré, ou retiré) est lu sans erreur : la vue est ignorée
dans la fiche et conservée telle quelle à l'écriture (une entrée identique à celle du
fichier passe le contrôle sans être comprise).

Chaque format livré s'enregistre dans `VIEW_CHECKS` (son contrôle) ; `VIEW_FORMATS` en
découle.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.view_matrix import MATRIX, check_matrix
from ossie_studio.cartographie.view_neighbourhood import NEIGHBOURHOOD, check_neighbourhood
from ossie_studio.cartographie.view_sankey import SANKEY, check_sankey

VIEWS_KEY = "vues"
# Au-delà, la fiche devient une pile de zones (Gael : 5, comme les présentations).
MAX_VIEWS = 5
# Le titre tient sur la ligne d'en-tête de la zone.
MAX_VIEW_TITLE = 80


@dataclass(frozen=True)
class View:
    """Une vue réglée : son format, son titre, et l'entrée telle qu'écrite (toutes ses
    clés, celles du format comprises)."""

    format: str
    title: str = ""
    entry: Mapping[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        """L'entrée à écrire : format et titre d'abord, puis les clés du format."""
        out: dict[str, Any] = {"format": self.format}
        if self.title:
            out["titre"] = self.title
        out.update({k: v for k, v in self.entry.items() if k not in ("format", "titre")})
        return out


@dataclass(frozen=True)
class ViewContext:
    """Ce qu'un format peut vérifier : les types de relation et d'objet de l'espace, les
    propriétés ajoutées de chaque type, et celles qui sont des nombres."""

    relation_types: frozenset[str] = frozenset()
    object_types: frozenset[str] = frozenset()
    properties: Mapping[str, Iterable[str]] = field(default_factory=dict)
    numeric: Mapping[str, Iterable[str]] = field(default_factory=dict)


# Le contrôle propre à chaque format livré : refus nommés avec le rang.
VIEW_CHECKS: dict[str, Callable[[View, int, ViewContext], None]] = {
    MATRIX: check_matrix,
    SANKEY: check_sankey,
    NEIGHBOURHOOD: check_neighbourhood,
}


def view_formats() -> tuple[str, ...]:
    """Les formats de vue livrés."""
    return tuple(VIEW_CHECKS)


def view_from_entry(entry: Mapping[str, Any]) -> View:
    """Une vue depuis une entrée (fichier ou requête) ; titre sans les espaces autour."""
    return View(str(entry["format"]), str(entry.get("titre", "")).strip(), dict(entry))


def parse_views(data: Mapping[str, Any]) -> list[View]:
    """La section `vues` du fichier d'extension (déjà lu). Illisible : CartographieError
    « type_extend_unreadable »."""
    raw = data.get(VIEWS_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CartographieError("type_extend_unreadable", detail=f"{VIEWS_KEY} : liste attendue")
    views: list[View] = []
    for index, entry in enumerate(raw):
        if not (
            isinstance(entry, dict)
            and isinstance(entry.get("format"), str)
            and isinstance(entry.get("titre", ""), str)
        ):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{VIEWS_KEY}[{index}] illisible"
            )
        views.append(view_from_entry(entry))
    return views


def views_section(items: Iterable[View]) -> list[dict[str, Any]] | None:
    """La section à écrire, dans l'ordre (None : retirée)."""
    return [item.payload() for item in items] or None


def check_views(items: list[View], previous: Iterable[View], context: ViewContext) -> None:
    """Refus nommés, sur la première entrée fautive : au plus `MAX_VIEWS` ; un format
    livré (ou une entrée identique à une entrée déjà écrite, qu'on conserve) ; un titre
    de `MAX_VIEW_TITLE` caractères au plus ; puis le contrôle du format."""
    if len(items) > MAX_VIEWS:
        raise CartographieError("view_too_many", status=400, max=MAX_VIEWS)
    kept = [p.payload() for p in previous]
    for rank, item in enumerate(items, start=1):
        if len(item.title) > MAX_VIEW_TITLE:
            raise CartographieError(
                "view_title_too_long", status=400, rank=rank, max=MAX_VIEW_TITLE
            )
        check = VIEW_CHECKS.get(item.format)
        if check is None:
            if item.payload() in kept:
                continue
            raise CartographieError(
                "view_format_unknown", status=400, rank=rank, format=item.format
            )
        check(item, rank, context)
