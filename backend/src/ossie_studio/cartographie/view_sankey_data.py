"""Les données de la vue « Sankey » pour la fiche d'un objet (ticket f92a7f94) : à gauche,
chaque objet source d'au moins une relation `relation` vers l'objet de la fiche ; à
droite, chaque objet cible d'une telle relation depuis lui (un objet peut être des deux
côtés). La valeur d'un ruban est le nombre de ces relations, ou la somme de la propriété
réglée ; une relation sans valeur, non numérique ou négative compte pour 0 et est
comptée à part (`sans_valeur`). Chaque ruban porte ses relations (libellé, valeur), pour
l'affichage au clic sans autre appel. Voisins rangés par valeur décroissante, puis par
nom.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.cartographie.presentation_tree import as_number, related
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.cartographie.view_sankey import THICKNESS_PROPERTY, thickness
from ossie_studio.cartographie.views import View


def _item(space: Cartographie, ref: str) -> dict[str, Any]:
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


def _title(space: Cartographie, type_slug: str, name: str) -> str:
    ctype = space.types.get(type_slug)
    schema = ctype.properties.get(name) if ctype else None
    title = schema.get("title") if isinstance(schema, dict) else None
    return title if isinstance(title, str) and title else name


def build_sankey(space: Cartographie, ref: str, view: View) -> dict[str, Any]:
    """`{sankey: {centre, entrants, sortants, sans_valeur, critere, relation_title}}` ; un
    voisin est `{…objet, valeur, relations: [{…relation, label, valeur}]}` ; `critere` :
    le titre de la propriété d'épaisseur, None pour le nombre de relations."""
    relation = str(view.entry.get("relation", ""))
    objects = tuple(view.entry.get("objets") or ())
    spec = thickness(view.entry)
    by_property = spec["selon"] == THICKNESS_PROPERTY
    missing = 0

    def value_of(relation_ref: str) -> float | None:
        if not by_property:
            return 1.0
        number = as_number(space.objects[relation_ref][1].properties.get(spec["propriete"]))
        return number if number is not None and number >= 0 else None

    def side(direction: str) -> list[dict[str, Any]]:
        nonlocal missing
        groups: dict[str, list[str]] = {}
        for relation_ref, other in related(space, ref, relation, direction, objects):
            groups.setdefault(other, []).append(relation_ref)
        nodes = []
        for other, refs in groups.items():
            rels = []
            for r in refs:
                value = value_of(r)
                if value is None:
                    missing += 1
                label = space.objects[r][1].name or ""
                rels.append({**_item(space, r), "label": label, "valeur": value})
            total = sum(r["valeur"] or 0 for r in rels)
            nodes.append({**_item(space, other), "valeur": total, "relations": rels})
        return sorted(nodes, key=lambda n: (-n["valeur"], str(n["name"]).casefold(), n["ref"]))

    incoming = side("entrantes")
    outgoing = side("sortantes")
    ctype = space.types.get(relation)
    return {
        "sankey": {
            "centre": _item(space, ref),
            "entrants": incoming,
            "sortants": outgoing,
            "sans_valeur": missing,
            "critere": _title(space, relation, spec["propriete"]) if by_property else None,
            "relation_title": ctype.title if ctype else relation,
        }
    }
