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

Treemap (ticket faf9d73f) : avec un critère de taille, chaque nœud du deuxième niveau
porte sa `taille` : le nombre d'objets qui lui sont reliés par la relation réglée, ou la
valeur de la propriété réglée (None si elle manque, n'est pas un nombre ou est négative).

Couleur selon une propriété (ticket 91a0bb9c) : une relation d'étiquettes qui la règle
donne à chaque étiquette sa `valeur` (en texte, None sans valeur), et `color_scales` les
valeurs dans l'ordre des couleurs : celui de l'`enum` de la propriété, sinon
alphabétique. Treemap (ticket 9c0553e1) : la même règle pour les blocs du deuxième
niveau (`couleur_par` de la présentation, `node_color_scale`).
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any

from ossie_studio.cartographie.presentations import (
    SIZE_COUNT,
    TREEMAP,
    Presentation,
    Size,
    TreeLabel,
)
from ossie_studio.cartographie.space import Cartographie

# Au-delà, l'arbre ne se lit plus dans une fiche (et la réponse grossit trop).
MAX_NODES = 500


def as_number(value: Any) -> float | None:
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


def related(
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
    for relation_ref, other_ref in related(
        space, ref, presentation.relation, presentation.direction, presentation.objects
    ):
        relation = space.objects[relation_ref][1]
        other = space.objects[other_ref][1]
        holder = other if presentation.order_on == "objet" else relation
        value = holder.properties.get(presentation.order) if presentation.order else None
        found.append((relation_ref, other_ref, value, other.name or other.key))
    present = [v for _r, _o, v, _n in found if v not in (None, "")]
    numeric = bool(present) and all(as_number(v) is not None for v in present)

    def rank(item: tuple[str, str, Any, str]) -> tuple[int, Any, str]:
        _r, _o, value, name = item
        if value in (None, ""):
            return (1, 0, name.casefold())
        key: Any = as_number(value) if numeric else str(value).casefold()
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


def _text(value: Any) -> str | None:
    """Une valeur de propriété en texte de légende ; absente ou vide : None."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(t for v in value if (t := _text(v))) or None
    return str(value)


def _tag(space: Cartographie, ref: str, label: TreeLabel) -> dict[str, Any]:
    item = _item(space, ref)
    if label.color_by:
        item["valeur"] = _text(space.objects[ref][1].properties.get(label.color_by))
    return item


def _tags(
    space: Cartographie, ref: str, labels: tuple[TreeLabel, ...]
) -> list[list[dict[str, Any]]]:
    """Les étiquettes d'un nœud : pour chaque relation réglée, ses objets, par nom."""
    groups = []
    for label in labels:
        items = [
            _tag(space, other_ref, label)
            for _r, other_ref in related(space, ref, label.relation, label.direction, label.objects)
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


def node_size(space: Cartographie, ref: str, size: Size) -> float | None:
    """La taille d'un bloc de treemap : nombre d'objets reliés, ou valeur numérique
    positive ou nulle de la propriété (None sinon)."""
    if size.by == SIZE_COUNT:
        return float(len(related(space, ref, size.relation, size.direction, size.objects)))
    value = as_number(space.objects[ref][1].properties.get(size.property))
    return value if value is not None and value >= 0 else None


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
            if presentation.format == TREEMAP and level == 2:
                if presentation.size:
                    node["taille"] = node_size(space, other_ref, presentation.size)
                if presentation.color_by:
                    node["valeur"] = _text(
                        space.objects[other_ref][1].properties.get(presentation.color_by)
                    )
            count += 1
            siblings.append(node)
            if other_ref in seen:
                node["deja_present"] = True
                continue
            seen.add(other_ref)
            if level < depth:
                queue.append((other_ref, node["enfants"], level + 1))
    return {"noeuds": roots, "tronque": truncated}


def _schema_of(space: Cartographie, types: tuple[str, ...], name: str) -> dict[str, Any]:
    """Le schéma d'une propriété dans le premier type qui la porte (ceux donnés, sinon
    tous) ; vide à défaut."""
    for slug in types or tuple(space.types):
        ctype = space.types.get(slug)
        schema = ctype.properties.get(name) if ctype else None
        if isinstance(schema, dict):
            return schema
    return {}


def _scale(
    space: Cartographie, types: tuple[str, ...], name: str, present: set[str]
) -> dict[str, Any]:
    """Les couleurs d'une propriété : son nom, son titre, et les valeurs dans l'ordre des
    couleurs. Avec un `enum`, ses valeurs dans son ordre (une couleur stable par valeur),
    puis les valeurs présentes hors de l'`enum`, et `ordinal` : le nombre de valeurs de
    l'`enum`, que l'écran colore en dégradé (Gael : une palette ordinale pour ces
    propriétés) ; sinon les valeurs présentes, par ordre alphabétique (palette de
    teintes distinctes)."""
    schema = _schema_of(space, types, name)
    enum = schema.get("enum")
    ordered = [t for v in enum if (t := _text(v))] if isinstance(enum, list) else []
    extra = sorted(present - set(ordered), key=lambda v: (v.casefold(), v))
    title = schema.get("title")
    values = list(dict.fromkeys(ordered))
    scale: dict[str, Any] = {
        "propriete": name,
        "titre": title if isinstance(title, str) and title else name,
        "valeurs": values + extra,
    }
    if values:
        scale["ordinal"] = len(values)
    return scale


def _present(nodes: list[dict[str, Any]], index: int) -> set[str]:
    """Les valeurs portées par les étiquettes d'une relation, dans tout l'arbre."""
    found: set[str] = set()
    for node in nodes:
        groups = node.get("etiquettes") or []
        if index < len(groups):
            found.update(v for t in groups[index] if (v := t.get("valeur")))
        found |= _present(node["enfants"], index)
    return found


def color_scales(
    space: Cartographie, presentation: Presentation, tree: dict[str, Any]
) -> list[dict[str, Any] | None]:
    """Pour chaque relation d'étiquettes, ses couleurs (None sans `couleur_par`), voir
    `_scale`."""
    return [
        _scale(space, label.objects, label.color_by, _present(tree["noeuds"], index))
        if label.color_by
        else None
        for index, label in enumerate(presentation.tree_labels)
    ]


def node_color_scale(
    space: Cartographie, presentation: Presentation, tree: dict[str, Any]
) -> dict[str, Any]:
    """Les couleurs des blocs du deuxième niveau d'un treemap (ticket 9c0553e1), voir
    `_scale` ; les valeurs présentes sont celles des blocs."""
    present = {
        v for group in tree["noeuds"] for child in group["enfants"] if (v := child.get("valeur"))
    }
    return _scale(space, presentation.objects, presentation.color_by, present)
