"""Le trigramme des objets de la cartographie, `_key` (ticket 77a0c330, epic 2908ef8e) :
ce qui dépend des autres objets. La forme et la place dans le fichier sont dans `model.py`.

Gael (10/12/2026) : tous les types, relations comprises ; exactement trois lettres A-Z ;
**unique dans toute la cartographie** de la vue (brouillon de la personne compris), quel
que soit le type. Facultatif dans ce lot (ticket 2 : obligatoire, sur signal de Gael).

- **à l'écriture** (`save_object`, `save_objects` et donc l'écran, l'agent, les imports) :
  un trigramme nouveau ou changé, déjà porté par un autre objet, est refusé en nommant
  cet objet (type, clé, nom) ;
- **à la lecture** (et donc à la validation avant publication) : deux fichiers qui portent
  le même trigramme (écrits à la main, ou deux brouillons publiés chacun de leur côté)
  sont signalés, sur les deux.

Le contrôle se fait sur la cartographie que l'écriture a déjà lue (`read_cartographie`,
qui sert aussi à l'unicité de la clé et aux extrémités des relations) : il n'ajoute
aucune lecture de fichier. L'index des documents n'est pas joignable de l'écriture
commune, synchrone sur la copie de travail et sans connexion à la base.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import TYPE_CHECKING

from ossie_studio.cartographie.errors import Problem
from ossie_studio.cartographie.model import (
    TRIGRAM_KEY,
    CartoObject,
    is_valid_trigram,
    normalized_trigram,
)

if TYPE_CHECKING:
    from ossie_studio.cartographie.space import Cartographie


def keep_trigram(obj: CartoObject, existing: CartoObject | None) -> CartoObject:
    """L'objet à écrire, trigramme réglé : celui de l'objet existant quand l'écriture ne
    le donne pas (`None` : inspecteur, panneau latéral, import ou agent sans `_key`) ; la
    saisie mise en forme sinon (`normalized_trigram`)."""
    if obj.trigram is None:
        return replace(obj, trigram=existing.trigram if existing is not None else None)
    return replace(obj, trigram=normalized_trigram(obj.trigram))


def trigram_index(objects: Iterable[CartoObject]) -> dict[str, list[CartoObject]]:
    """Trigramme -> objets qui le portent, dans l'ordre reçu. Calculé à chaque écriture,
    sur l'état qu'elle valide : un index tenu par `Cartographie.put` garderait l'ancien
    trigramme d'un objet remplacé (échange de trigrammes dans un même lot)."""
    index: dict[str, list[CartoObject]] = {}
    for obj in objects:
        if obj.trigram:
            index.setdefault(obj.trigram, []).append(obj)
    return index


def holder_label(space: Cartographie, holder: CartoObject) -> str:
    """L'objet qui porte un trigramme, tel que le refus le nomme : type, clé, nom."""
    ctype = space.types.get(holder.type)
    return f"{ctype.title if ctype else holder.type} {holder.key} ({holder.name})"


def taken_problem(
    space: Cartographie,
    index: dict[str, list[CartoObject]],
    obj: CartoObject,
    path: str,
    before: CartoObject | None,
) -> Problem | None:
    """Le refus d'un trigramme déjà porté par un autre objet, ou None.

    Seul un trigramme **nouveau ou changé** est refusé (même règle que la valeur absente
    d'un référentiel lié, ticket 43478978) : un doublon déjà là (deux brouillons publiés)
    est signalé par la lecture, et l'objet qui le porte se modifie encore. Sans cela, un
    import ou une écriture de l'agent qui ne touche pas au trigramme serait refusé.
    Remettre son propre trigramme n'est pas un doublon : l'objet lui-même est écarté."""
    if not obj.trigram or not is_valid_trigram(obj.trigram):
        return None
    if before is not None and before.trigram == obj.trigram:
        return None
    others = [o for o in index.get(obj.trigram, []) if o.ref != obj.ref]
    if not others:
        return None
    return Problem(path, "object_trigram_taken", holder_label(space, others[0]), field=TRIGRAM_KEY)


def duplicate_problems(space: Cartographie) -> list[Problem]:
    """À la lecture : chaque fichier qui porte un trigramme porté aussi par un autre, avec
    les autres objets nommés. Bloquant à la publication comme une clé en double (écueil du
    ticket : « aligne-toi sur ce que fait la validation pour un doublon de clé »). Mais pas
    dans `Cartographie.duplicates` : `_refuse_duplicates` gèlerait alors toute écriture,
    jusqu'à celle qui corrige le doublon."""
    by_ref = {obj.ref: path for path, obj in space.objects.values()}
    problems: list[Problem] = []
    for holders in trigram_index(o for _p, o in space.objects.values()).values():
        if len(holders) < 2:
            continue
        for obj in holders:
            others = ", ".join(holder_label(space, o) for o in holders if o.ref != obj.ref)
            problems.append(
                Problem(by_ref[obj.ref], "object_trigram_duplicate", others, field=TRIGRAM_KEY)
            )
    return problems
