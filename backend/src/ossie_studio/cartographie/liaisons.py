"""La page « Liaisons » de la cartographie (ticket 12fd37ad, epic « Cartographie — types
et objets ») : pour chaque couple (type source, type cible) de l'espace, ce que permet
ArchiMate, et ce que la cartographie relie réellement.

Rien n'est recalculé ici : les relations permises viennent de la table d'Archi
(`rules.allowed_relations`, appliquée au type ArchiMate de base de chaque type), les types
de relation de l'espace utilisables de la **règle effective** (`Cartographie.effective` :
ArchiMate, moins les couples que le type source désactive, plus ceux qu'il ajoute), et
une relation « plus permise » est celle que la lecture de la cartographie signale déjà
(`relation_not_allowed`).

- **Axes** : les types d'objet de l'espace (ceux dont la base est un élément ArchiMate),
  par libellé. Les types de relation ne sont pas des axes : ils remplissent les cases.
- **Permises** : par couple, les relations ArchiMate permises (ordre du catalogue), et les
  écarts de la règle effective pour ce couple : `desactives`, les types de relation de
  l'espace qu'ArchiMate permet mais que le type source désactive ; `ajoutes`, ceux
  qu'ArchiMate ne permet pas mais que le type source ajoute. Les autres types de relation
  de l'espace qui reposent sur une relation permise sont utilisables (`relations[].types`
  dit lesquels reposent sur quoi). Un couple sans rien n'est pas rendu (taille de la
  réponse : un couple n'écrit que ses écarts).
- **Reliées** : par couple, les relations existantes de la vue lue (brouillon compris),
  rangées par type de relation. Une relation dont une extrémité est introuvable n'est pas
  comptée (elle est signalée ailleurs) ; une relation dont une extrémité n'est pas un type
  d'objet (une relation, typiquement une association vers un flux) va dans `hors_matrice`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.model import CartoType
from ossie_studio.cartographie.rules import LETTERS, allowed_relations
from ossie_studio.cartographie.space import Cartographie

# La lettre de chaque relation dans la table d'Archi (celle de l'annexe des relations de
# la spécification) : l'abréviation montrée dans les cases.
LETTER_OF = {name: letter for letter, name in LETTERS.items()}


def _axis(space: Cartographie, cat: Catalog) -> list[CartoType]:
    """Les types d'objet de l'espace (base : un élément ArchiMate connu), par libellé."""
    found = [
        t
        for t in space.types.values()
        if (base := cat.get(t.archimate)) is not None and not base.is_relation
    ]
    return sorted(found, key=lambda t: (t.title.casefold(), t.slug))


def _permitted(
    space: Cartographie, axis: list[CartoType], relation_slugs: list[str], cat: Catalog
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for source in axis:
        for target in axis:
            archimate = allowed_relations(source.archimate, target.archimate, cat)
            effective = set(space.effective(source.slug, target.slug, cat))
            based = {s: space.types[s].archimate in archimate for s in relation_slugs}
            disabled = [s for s in relation_slugs if based[s] and s not in effective]
            added = [s for s in relation_slugs if not based[s] and s in effective]
            if archimate or added:
                out.append(
                    {
                        "source": source.slug,
                        "cible": target.slug,
                        "archimate": archimate,
                        "desactives": disabled,
                        "ajoutes": added,
                    }
                )
    return out


def _end(space: Cartographie, ref: str) -> dict[str, Any]:
    obj = space.objects[ref][1]
    return {"ref": obj.ref, "key": obj.key, "name": obj.name or obj.key, "type": obj.type}


def _linked(
    space: Cartographie,
    axis: list[CartoType],
    relation_slugs: list[str],
    visible: Callable[[str], bool],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Les relations existantes rangées par couple et par type, et celles hors matrice."""
    axis_slugs = {t.slug for t in axis}
    relation_order = {slug: i for i, slug in enumerate(relation_slugs)}
    refused = {p.path for p in space.problems if p.code == "relation_not_allowed"}
    cells: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}
    outside: list[dict[str, Any]] = []
    for _ref, (path, obj) in space.objects.items():
        # Ticket 11e4a372 : une relation dont la personne ne voit aucune extrémité n'est
        # dans aucune liste de relations.
        if obj.type not in relation_order or not visible(obj.ref):
            continue
        source, target = space.ends(obj)
        if source is None or target is None:
            continue
        ends = _end(space, source), _end(space, target)
        item: dict[str, Any] = {
            "ref": obj.ref,
            "key": obj.key,
            "name": obj.name or "",
            "type": obj.type,
            "source": ends[0],
            "cible": ends[1],
            "permise": path not in refused,
        }
        couple = (str(ends[0]["type"]), str(ends[1]["type"]))
        if couple[0] in axis_slugs and couple[1] in axis_slugs:
            cells.setdefault(couple, {}).setdefault(obj.type, []).append(item)
        else:
            outside.append(item)

    def by_names(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            items,
            key=lambda i: (
                str(i["source"]["name"]).casefold(),
                str(i["cible"]["name"]).casefold(),
                i["ref"],
            ),
        )

    linked = [
        {
            "source": source,
            "cible": target,
            "types": [
                {"slug": slug, "relations": by_names(items)}
                for slug, items in sorted(by_type.items(), key=lambda kv: relation_order[kv[0]])
            ],
            "non_permises": sum(1 for items in by_type.values() for i in items if not i["permise"]),
        }
        for (source, target), by_type in sorted(cells.items())
    ]
    return linked, by_names(outside)


def liaisons(
    space: Cartographie,
    cat: Catalog | None = None,
    visible: Callable[[str], bool] = lambda _ref: True,
) -> dict[str, Any]:
    """Ce que montre la page « Liaisons » : les axes, les relations ArchiMate (lettre et
    types de l'espace qui les spécialisent), les couples permis et les couples reliés."""
    cat = cat or catalog()
    axis = _axis(space, cat)
    relation_slugs = space.relation_type_slugs(cat)
    linked, outside = _linked(space, axis, relation_slugs, visible)
    return {
        "types": [
            {
                "slug": t.slug,
                "title": t.title,
                "archimate": t.archimate,
                "layer": base.layer if (base := cat.get(t.archimate)) else "",
            }
            for t in axis
        ],
        "relations": [
            {
                "name": r.name,
                "lettre": LETTER_OF.get(r.name, ""),
                "types": [s for s in relation_slugs if space.types[s].archimate == r.name],
            }
            for r in cat.relations()
        ],
        "relation_types": [
            {"slug": s, "title": space.types[s].title, "archimate": space.types[s].archimate}
            for s in relation_slugs
        ],
        "permises": _permitted(space, axis, relation_slugs, cat),
        "reliees": linked,
        "hors_matrice": outside,
    }
