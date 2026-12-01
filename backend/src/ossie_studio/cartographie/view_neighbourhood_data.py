"""Les données de la vue « Voisinage » pour la fiche d'un objet (ticket f0ac44f6).

Parcours en largeur depuis l'objet de la fiche, toujours jusqu'à 3 niveaux (la fiche
choisit la profondeur affichée sans recharger), en suivant les relations réglées dans les
deux sens ; un objet d'un type hors du filtre n'est ni gardé ni traversé. Chaque objet
porte son niveau (distance la plus courte) ; un objet atteint par deux chemins n'est
gardé qu'une fois. Au-delà de `MAX_NODES` objets, on garde les plus proches (niveau, puis
nom) et `tronque_niveau` dit le premier niveau amputé. Les arêtes sont les relations
réglées entre objets gardés : type, source, cible, libellé, et de quoi montrer leur
détail.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.cartographie.space import Cartographie
from ossie_studio.cartographie.view_neighbourhood import MAX_DEPTH
from ossie_studio.cartographie.views import View

# Au-delà, le graphe ne se lit plus dans une fiche.
MAX_NODES = 60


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


def build_neighbourhood(space: Cartographie, ref: str, view: View) -> dict[str, Any]:
    """`{voisinage: {noeuds, aretes, relations, tronque_niveau}}` : un nœud est
    `{…objet, niveau}` (l'objet de la fiche au niveau 0) ; une arête est
    `{…relation, relation, source, cible, label}` ; `relations` : les types suivis
    `{slug, title}`, dans l'ordre réglé (légende)."""
    relations = [r for r in view.entry.get("relations") or [] if isinstance(r, str)]
    followed = set(relations)
    objects = set(view.entry.get("objets") or ())

    def edges_of(node: str) -> list[tuple[str, str, str]]:
        """Les relations suivies touchant `node` : (relation, source, cible)."""
        found = []
        for relation_ref in space.users(node):
            relation = space.objects[relation_ref][1]
            if relation.type not in followed:
                continue
            source, target = space.ends(relation)
            if source in space.objects and target in space.objects and node in (source, target):
                found.append((relation_ref, source, target))
        return found

    def admitted(other: str) -> bool:
        return not objects or space.objects[other][1].type in objects

    level = {ref: 0}
    frontier = [ref]
    for depth in range(1, MAX_DEPTH + 1):
        reached = []
        for node in frontier:
            for _r, source, target in edges_of(node):
                other = target if source == node else source
                if other not in level and admitted(other):
                    level[other] = depth
                    reached.append(other)
        frontier = reached

    def rank(node: str) -> tuple[int, str, str]:
        obj = space.objects[node][1]
        return (level[node], (obj.name or obj.key).casefold(), node)

    ordered = sorted(level, key=rank)
    kept = ordered[:MAX_NODES]
    cut = ordered[MAX_NODES:]
    kept_set = set(kept)
    edges: dict[str, dict[str, Any]] = {}
    for node in kept:
        for relation_ref, source, target in edges_of(node):
            if relation_ref in edges or source not in kept_set or target not in kept_set:
                continue
            relation = space.objects[relation_ref][1]
            edges[relation_ref] = {
                **_item(space, relation_ref),
                "relation": relation.type,
                "source": source,
                "cible": target,
                "label": relation.name or "",
            }
    return {
        "voisinage": {
            "noeuds": [{**_item(space, n), "niveau": level[n]} for n in kept],
            "aretes": sorted(edges.values(), key=lambda e: (e["source"], e["cible"], e["ref"])),
            "relations": [
                {"slug": r, "title": space.types[r].title if r in space.types else r}
                for r in relations
            ],
            "tronque_niveau": min(level[n] for n in cut) if cut else None,
        }
    }
