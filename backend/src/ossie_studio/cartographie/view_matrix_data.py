"""Les données de la vue « Matrice » pour la fiche d'un objet (ticket a6024b5f) : lignes,
colonnes et cases, calculées depuis l'objet de la fiche (voir `view_matrix`).

Lignes rangées par nom ; en profondeur 2, groupées sous leur parent du niveau 1 (rangés
par nom), qui sert d'intertitre. Colonnes rangées par nom, seulement celles qui ont au
moins une case non vide. Chaque case porte les relations comptées, avec de quoi montrer
leur détail. Au-delà de `MAX_AXIS` lignes ou colonnes : les premières, et `tronque`.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.cartographie.presentation_tree import related
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.cartographie.view_matrix import BOTH, EXCHANGES, MAX_AXIS, axis
from ossie_studio.cartographie.views import View


def _item(space: Cartographie, ref: str) -> dict[str, Any]:
    """Ce qu'il faut pour montrer un objet (ou une relation) et son détail."""
    _path, obj = space.objects[ref]
    ctype = space.types.get(obj.type)
    return {
        "ref": obj.ref,
        "key": obj.key,
        "name": obj.name or obj.key,
        "type": obj.type,
        "type_title": ctype.title if ctype else obj.type,
        "documentation": obj.documentation or "",
    }


def _by_name(space: Cartographie, refs: list[str]) -> list[str]:
    def name(ref: str) -> tuple[str, str]:
        obj = space.objects[ref][1]
        return ((obj.name or obj.key).casefold(), ref)

    return sorted(dict.fromkeys(refs), key=name)


def _relations(space: Cartographie, refs: list[str]) -> list[dict[str, Any]]:
    """Les relations comptées d'une case, avec leur détail et leur libellé."""
    return [{**_item(space, r), "label": space.objects[r][1].name or ""} for r in refs]


def build_exchanges(space: Cartographie, ref: str, view: View) -> dict[str, Any]:
    """Mode Échanges (ticket 1581831e) : lignes et colonnes = l'objet de la fiche (index
    0) puis ses voisins par nom ; une case (source en ligne, cible en colonne) compte les
    relations `voisins.relation`, entre voisins comprises (l'écran peut ne garder que
    celles de l'objet) ; pas de diagonale. Au-delà de `MAX_AXIS` objets : les premiers."""
    spec = axis(view.entry, "voisins")
    directions = ("sortantes", "entrantes") if spec["sens"] == BOTH else (spec["sens"],)
    found = [
        other
        for direction in directions
        for _r, other in related(space, ref, spec["relation"], direction, spec["objets"])
        if other != ref
    ]
    members = [ref, *_by_name(space, found)]
    truncated = len(members) > MAX_AXIS
    members = members[:MAX_AXIS]
    position = {m: i for i, m in enumerate(members)}
    links: dict[tuple[int, int], list[str]] = {}
    for i, source in enumerate(members):
        for relation_ref, target in related(space, source, spec["relation"], "sortantes", ()):
            j = position.get(target)
            if j is not None and j != i:
                links.setdefault((i, j), []).append(relation_ref)
    axis_items = [{**_item(space, m), "groupe": None} for m in members]
    return {
        "matrice": {
            "groupes": [],
            "lignes": axis_items,
            "colonnes": [_item(space, m) for m in members],
            "cases": [
                {"ligne": i, "colonne": j, "relations": _relations(space, refs)}
                for (i, j), refs in sorted(links.items())
            ],
            "tronque": truncated,
        }
    }


def build_matrix(space: Cartographie, ref: str, view: View) -> dict[str, Any]:
    """`{matrice: {groupes, lignes, colonnes, cases, tronque}}` : `lignes[i].groupe` est
    l'index de son parent dans `groupes` (profondeur 2) ou None ; une case est
    `{ligne, colonne, relations}`."""
    if view.entry.get("mode") == EXCHANGES:
        return build_exchanges(space, ref, view)
    rows_spec = axis(view.entry, "lignes")
    cols_spec = axis(view.entry, "colonnes")

    def reached(source: str) -> list[str]:
        pairs = related(
            space, source, rows_spec["relation"], rows_spec["sens"], rows_spec["objets"]
        )
        return _by_name(space, [other for _r, other in pairs])

    groups: list[str] = []
    rows: list[tuple[str, int | None]] = []
    if rows_spec["profondeur"] == 2:
        for parent in reached(ref):
            groups.append(parent)
            rows.extend((child, len(groups) - 1) for child in reached(parent))
    else:
        rows = [(child, None) for child in reached(ref)]
    truncated = len(rows) > MAX_AXIS
    rows = rows[:MAX_AXIS]
    # Les relations de chaque ligne vers ses colonnes.
    links: dict[tuple[int, str], list[str]] = {}
    for index, (row_ref, _group) in enumerate(rows):
        for relation_ref, other in related(
            space, row_ref, cols_spec["relation"], cols_spec["sens"], cols_spec["objets"]
        ):
            links.setdefault((index, other), []).append(relation_ref)
    columns = _by_name(space, [other for _i, other in links])
    truncated = truncated or len(columns) > MAX_AXIS
    columns = columns[:MAX_AXIS]
    position = {c: j for j, c in enumerate(columns)}
    cells = [
        {
            "ligne": index,
            "colonne": position[other],
            "relations": _relations(space, refs),
        }
        for (index, other), refs in sorted(
            links.items(), key=lambda kv: (kv[0][0], position.get(kv[0][1], -1))
        )
        if other in position
    ]
    return {
        "matrice": {
            "groupes": [_item(space, g) for g in groups],
            "lignes": [{**_item(space, r), "groupe": g} for r, g in rows],
            "colonnes": [_item(space, c) for c in columns],
            "cases": cells,
            "tronque": truncated,
        }
    }
