"""Les objets reliés à un objet de la cartographie : ceux qu'une relation lui attache.

Sert la recherche dans un diagramme (Ctrl/Commande + F) : un objet posé sur un diagramme
se trouve aussi par le nom d'un objet auquel la cartographie le relie, que cet objet soit
dessiné ou non. Gael : « possibilité de rechercher sur le nom de l'objet lié ».

Règle, à une relation de distance, dans les deux sens :
- pour un objet, l'autre extrémité de chaque relation qui le désigne ;
- pour une relation, ses deux extrémités, puis comme pour un objet (une relation peut
  être l'extrémité d'une autre).
Une extrémité introuvable ne donne rien ; un objet relié par plusieurs relations n'est
rendu qu'une fois. Lu dans l'index des documents, sans parcourir le dépôt.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.cartographie.indexed import IndexedCartographie
from ossie_studio.cartographie.model import split_ref


def resolve_designation(space: IndexedCartographie, designation: str) -> str | None:
    """L'objet (`type/CLÉ`) que désigne ce qu'un diagramme garde d'un objet : `type/CLÉ`,
    ou la clé seule si un seul type la porte — la règle des références des processus,
    des décisions et des séquences (`resolve_reference`)."""
    return space.resolve(designation) or space.resolve(split_ref(designation)[1])


def related_objects(space: IndexedCartographie, ref: str) -> list[dict[str, Any]]:
    """Les objets reliés à l'objet `ref` (`type/CLÉ`, existant), rangés par nom : pour
    chacun `ref`, `key`, `name` (la clé, sans nom) et le titre de son type."""
    found: set[str] = set()

    def add(*ends: str | None) -> None:
        for end in ends:
            other = space.resolve(end)
            if other is not None and other != ref:
                found.add(other)

    obj = space.objects[ref]
    if obj.is_relation:
        add(obj.source, obj.target)
    for relation_ref in space.users(ref):
        relation = space.objects[relation_ref]
        add(relation.source, relation.target)

    def entry(other: str) -> dict[str, Any]:
        related = space.objects[other]
        ctype = space.types.get(related.type)
        return {
            "ref": related.ref,
            "key": related.key,
            "name": related.name or related.key,
            "type_title": str(ctype.get("title") or "") if ctype is not None else related.type,
        }

    return sorted(
        (entry(other) for other in found),
        key=lambda item: (str(item["name"]).casefold(), str(item["ref"])),
    )
