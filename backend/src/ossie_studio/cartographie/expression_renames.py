"""Les expressions JSLT d'un espace qui lisent les propriétés d'un type de cartographie,
quand ce type est enregistré (ticket a8162553, décision de Gael du 9 décembre 2026) :

- décision 1 : **les expressions suivent le renommage** — conditions d'affichage (voir
  `property_conditions.with_renamed_conditions`), champs calculés, règles par couple
  (`calculs_relations`) et par relation (`calculs_par_relation`), y compris la propriété
  qu'elles calculent ;
- décision 2 : **retirer une propriété encore lue par une expression est refusé**, en
  nommant les expressions à corriger (`refuse_reading_expressions`).

Ce que chaque expression lit dépend de son entrée (`computed.context_of`) : `proprietes`
pour l'objet calculé, `source.proprietes` et `cible.proprietes` pour les extrémités d'une
relation. Une lecture n'est attribuée au type que quand son type est connu sans
ambiguïté : `$.relations[…].proprietes` (voisins de tout type) et `$.source.proprietes`
d'un calcul posé sur un type de relation (sources de plusieurs types) ne le sont pas, et
ne sont ni réécrits ni comptés — ce ne sont pas, en général, des propriétés de ce type.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.computed import Computed, RelationComputed
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.referentiel_links import extend_path
from ossie_studio.jslt_paths import Prefix, read_properties, renamed_reads
from ossie_studio.property_conditions import conditions_reading

if TYPE_CHECKING:
    from ossie_studio.cartographie.space import Cartographie

OWN: Prefix = ("proprietes",)
SOURCE: Prefix = ("source", "proprietes")
TARGET: Prefix = ("cible", "proprietes")


def renamed_computed_templates(
    computed: list[Computed], renames: Mapping[str, str]
) -> list[Computed]:
    """Les champs calculés du type, dont le template lit `$.proprietes.<ancien>`."""
    return [_moved(c, (OWN,), renames) for c in computed]


def renamed_couple_rules(
    source_slug: str, rules: list[RelationComputed], slug: str, renames: Mapping[str, str]
) -> list[RelationComputed]:
    """Les règles par couple rangées chez `source_slug`, après le renommage de
    propriétés du type `slug` : il peut être la source, le type de relation (la propriété
    calculée suit alors aussi) ou la cible."""
    if not renames:
        return rules
    out: list[RelationComputed] = []
    for rule in rules:
        template, _stuck = renamed_reads(
            rule.template, _couple_prefixes(source_slug, rule, slug), renames
        )
        prop = renames.get(rule.property, rule.property) if rule.relation == slug else rule.property
        out.append(replace(rule, template=template, property=prop))
    return sorted(out)


def followed_couple_rules(
    space: Cartographie, slug: str, renames: Mapping[str, str]
) -> dict[str, list[RelationComputed]]:
    """Les règles par couple des **autres** fichiers d'extension qui changent (celles du
    type enregistré passent par `renamed_couple_rules` avec ce qu'envoie l'écran)."""
    out: dict[str, list[RelationComputed]] = {}
    for source_slug, rules in space.relation_computed.items():
        if source_slug == slug:
            continue
        moved = renamed_couple_rules(source_slug, rules, slug, renames)
        if moved != rules:
            out[source_slug] = moved
    return out


def followed_relation_rules(
    space: Cartographie, slug: str, renames: Mapping[str, str]
) -> dict[str, dict[str, list[Computed]]]:
    """Les règles propres à une relation (fichier du type de relation, par clé) qui
    changent : le type renommé est le type de la relation (la propriété calculée suit
    aussi), ou le type de sa source ou de sa cible."""
    out: dict[str, dict[str, list[Computed]]] = {}
    if not renames:
        return out
    for relation_slug, by_key in space.object_computed.items():
        moved = {
            key: sorted(
                _moved(
                    replace(c, property=renames.get(c.property, c.property))
                    if relation_slug == slug
                    else c,
                    _relation_prefixes(space, relation_slug, key, slug),
                    renames,
                )
                for c in rules
            )
            for key, rules in by_key.items()
        }
        if moved != by_key:
            out[relation_slug] = moved
    return out


def refuse_reading_expressions(
    space: Cartographie,
    slug: str,
    names: Collection[str],
    *,
    settings: Mapping[str, Mapping[str, Any]],
    computed: list[Computed],
    couples: Mapping[str, list[RelationComputed]],
    relation_rules: Mapping[str, Mapping[str, list[Computed]]],
) -> None:
    """Décision 2 de Gael (ticket a8162553) : une propriété qui n'existe plus après cet
    enregistrement (retirée, ou renommée sans que la lecture ait pu être réécrite) ne doit
    plus être lue par aucune expression — sinon une condition masquerait le champ partout
    et un calcul effacerait sa valeur, en silence. Refus 409 « property_read » qui nomme
    les expressions (fichier : section), avant toute écriture. Tout est vu dans l'état
    d'après : une expression corrigée dans le même enregistrement ne compte plus."""
    wanted = set(names)
    if not wanted:
        return
    found: list[str] = []
    read: set[str] = set()
    own = extend_path(slug)

    def note(where: str, template: str, prefixes: list[Prefix]) -> None:
        hit = read_properties(template, prefixes) & wanted
        if hit:
            read.update(hit)
            found.append(where)

    for prop in conditions_reading(settings, wanted):
        read.update(read_properties(settings[prop]["condition"], ((),)) & wanted)
        found.append(f"{own} : proprietes.{prop}.condition")
    for c in computed:
        note(f"{own} : calculs.{c.property}", c.template, [OWN])
    for source_slug, rules in couples.items():
        for r in rules:
            where = f"{extend_path(source_slug)} : calculs_relations.{r.relation}.{r.target}"
            note(f"{where}.{r.property}", r.template, _couple_prefixes(source_slug, r, slug))
    for relation_slug, by_key in relation_rules.items():
        for key, own_rules in by_key.items():
            prefixes = _relation_prefixes(space, relation_slug, key, slug)
            for rule in own_rules:
                where = f"{extend_path(relation_slug)} : calculs_par_relation.{key}.{rule.property}"
                note(where, rule.template, prefixes)
    if found:
        raise CartographieError(
            "property_read",
            status=409,
            slug=slug,
            properties=", ".join(sorted(read)),
            expressions=", ".join(sorted(found)),
        )


def _moved(rule: Computed, prefixes: Collection[Prefix], renames: Mapping[str, str]) -> Computed:
    template, _stuck = renamed_reads(rule.template, prefixes, renames)
    return rule if template == rule.template else replace(rule, template=template)


def _couple_prefixes(source_slug: str, rule: RelationComputed, slug: str) -> list[Prefix]:
    """Sous quels chemins une règle par couple lit les propriétés du type `slug`."""
    prefixes: list[Prefix] = []
    if source_slug == slug:
        prefixes.append(SOURCE)
    if rule.relation == slug:
        prefixes.append(OWN)
    if rule.target == slug:
        prefixes.append(TARGET)
    return prefixes


def _relation_prefixes(
    space: Cartographie, relation_slug: str, key: str, slug: str
) -> list[Prefix]:
    """Sous quels chemins la règle propre à la relation `relation_slug/key` lit les
    propriétés du type `slug` ; les extrémités sont lues sur la relation elle-même (une
    relation introuvable : seule sa propre propriété est attribuable)."""
    prefixes: list[Prefix] = [OWN] if relation_slug == slug else []
    found = space.objects.get(f"{relation_slug}/{key}")
    if found is None:
        return prefixes
    relation = found[1]
    for prefix, end in ((SOURCE, relation.source), (TARGET, relation.target)):
        target = space.find(end) if end else None
        if target is not None and target[1].type == slug:
            prefixes.append(prefix)
    return prefixes
