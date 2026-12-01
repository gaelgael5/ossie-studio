"""Les données d'une vue des relations pour la fiche d'un objet (ticket 9dcdab3d) : chaque
format livré ajoute les siennes (`VIEW_BUILDERS`) à l'entrée réglée. Une vue d'un format
inconnu n'est pas envoyée."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ossie_studio.cartographie.space import Cartographie
from ossie_studio.cartographie.view_matrix import MATRIX
from ossie_studio.cartographie.view_matrix_data import build_matrix
from ossie_studio.cartographie.view_neighbourhood import NEIGHBOURHOOD
from ossie_studio.cartographie.view_neighbourhood_data import build_neighbourhood
from ossie_studio.cartographie.view_sankey import SANKEY
from ossie_studio.cartographie.view_sankey_data import build_sankey
from ossie_studio.cartographie.views import View, view_formats

# Les données propres à chaque format, calculées depuis l'objet de la fiche.
VIEW_BUILDERS: dict[str, Callable[[Cartographie, str, View], dict[str, Any]]] = {
    MATRIX: build_matrix,
    SANKEY: build_sankey,
    NEIGHBOURHOOD: build_neighbourhood,
}


def object_views(space: Cartographie, ref: str, type_slug: str) -> list[dict[str, Any]]:
    """Les vues réglées dans le type de l'objet, formats livrés seulement, dans l'ordre,
    chacune avec ses données."""
    known = view_formats()
    out = []
    for view in space.views.get(type_slug, []):
        if view.format not in known:
            continue
        build = VIEW_BUILDERS.get(view.format)
        out.append({**view.payload(), **(build(space, ref, view) if build else {})})
    return out
