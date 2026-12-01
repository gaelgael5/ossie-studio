"""L'arbre d'une présentation au format `arbre` (ticket 1b8195c5, epic « Mise en forme des
relations - Arbre ») : depuis l'objet de la fiche, la même relation suivie de niveau en
niveau, dans le même sens, avec le même filtre par type d'objet et le même ordre qu'au
premier niveau, jusqu'à la profondeur réglée.

Construit en largeur : un objet déjà présent plus haut (ou plus tôt au même niveau, ou
l'objet de la fiche) est montré une fois de plus, marqué `deja_present`, sans enfants ;
cela protège aussi des boucles. Au-delà de `MAX_NODES` nœuds, l'arbre est tronqué et le
dit (`tronque`).

Chaque nœud porte de quoi afficher son détail sans autre appel : nom, type, titre du
type, documentation — comme `relations[].other` pour les chevrons. L'espace est celui
que la fiche lit déjà : rien n'est relu.

Étiquettes (ticket 1fb8fac3) : chaque nœud (pas la racine) porte, pour chaque relation
d'étiquettes réglée, les objets qui lui sont reliés par elle, rangés par nom, avec le
même détail que les nœuds.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any

from ossie_studio.cartographie.presentations import Presentation, TreeLabel
from ossie_studio.cartographie.space import Cartographie

# Au-delà, l'arbre ne se lit plus dans une fiche (et la réponse grossit trop).
MAX_NODES = 500


def _number(value: Any) -> float | None:
    """Une valeur d'ordre vue comme un nombre, si elle en est un (jamais un booléen)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _related(
    space: Cartographie, ref: str, relation_type: str, direction: str, objects: tuple[str, ...]
) -> list[tuple[str, str]]:
    """Les objets reliés à `ref` par un type de relation, dans un sens, selon un filtre
    par type d'objet : couples (référence de la relation, référence de l'objet relié)."""
    outgoing = direction == "sortantes"
    found: list[tuple[str, str]] = []
    for relation_ref in space.users(ref):
        relation = space.objects[relation_ref][1]
        if relation.type != relation_type:
            continue
        source, target = space.ends(relation)
        if (source if outgoing else target) != ref:
            continue
        other = space.objects.get((target if outgoing else source) or "")
        if other is None or (objects and other[1].type not in objects):
            continue
        found.append((relation_ref, other[1].ref))
    return found


def children(space: Cartographie, ref: str, presentation: Presentation) -> list[tuple[str, str]]:
    """Les objets reliés à `ref` par la relation de la présentation, dans son sens et selon
    son filtre, rangés par son ordre (même règle que les chevrons : nombres si toutes les
    valeurs en sont, sinon alphabétique ; sans valeur, à la fin ; à égalité, par nom).
    Rend des couples (référence de la relation, référence de l'objet relié)."""
    found: list[tuple[str, str, Any, str]] = []
    for relation_ref, other_ref in _related(
        space, ref, presentation.relation, presentation.direction, presentation.objects
    ):
        relation = space.objects[relation_ref][1]
        other = space.objects[other_ref][1]
        holder = other if presentation.order_on == "objet" else relation
        value = holder.properties.get(presentation.order) if presentation.order else None
        found.append((relation_ref, other_ref, value, other.name or other.key))
    present = [v for _r, _o, v, _n in found if v not in (None, "")]
    numeric = bool(present) and all(_number(v) is not None for v in present)

    def rank(item: tuple[str, str, Any, str]) -> tuple[int, Any, str]:
        _r, _o, value, name = item
        if value in (None, ""):
            return (1, 0, name.casefold())
        key: Any = _number(value) if numeric else str(value).casefold()
        return (0, key, name.casefold())

    return [
        (relation_ref, other_ref) for relation_ref, other_ref, _v, _n in sorted(found, key=rank)
    ]


def _item(space: Cartographie, ref: str) -> dict[str, Any]:
    """Ce qu'il faut pour montrer un objet et son détail sans autre appel."""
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


def _tags(
    space: Cartographie, ref: str, labels: tuple[TreeLabel, ...]
) -> list[list[dict[str, Any]]]:
    """Les étiquettes d'un nœud : pour chaque relation réglée, ses objets, par nom."""
    groups = []
    for label in labels:
        items = [
            _item(space, other_ref)
            for _r, other_ref in _related(
                space, ref, label.relation, label.direction, label.objects
            )
        ]
        groups.append(sorted(items, key=lambda i: (str(i["name"]).casefold(), i["ref"])))
    return groups


def _node(
    space: Cartographie, ref: str, relation_ref: str, labels: tuple[TreeLabel, ...]
) -> dict[str, Any]:
    node = {**_item(space, ref), "relation": relation_ref, "deja_present": False, "enfants": []}
    if labels:
        node["etiquettes"] = _tags(space, ref, labels)
    return node


def build_tree(
    space: Cartographie, root_ref: str, presentation: Presentation, max_nodes: int = MAX_NODES
) -> dict[str, Any]:
    """L'arbre de la présentation depuis `root_ref` : `{noeuds, tronque}`, `noeuds` étant
    le premier niveau (chaque nœud porte ses `enfants`)."""
    depth = presentation.tree_depth
    seen = {root_ref}
    roots: list[dict[str, Any]] = []
    queue: deque[tuple[str, list[dict[str, Any]], int]] = deque([(root_ref, roots, 1)])
    count = 0
    truncated = False
    while queue:
        ref, siblings, level = queue.popleft()
        for relation_ref, other_ref in children(space, ref, presentation):
            if count >= max_nodes:
                truncated = True
                queue.clear()
                break
            node = _node(space, other_ref, relation_ref, presentation.tree_labels)
            count += 1
            siblings.append(node)
            if other_ref in seen:
                node["deja_present"] = True
                continue
            seen.add(other_ref)
            if level < depth:
                queue.append((other_ref, node["enfants"], level + 1))
    return {"noeuds": roots, "tronque": truncated}
