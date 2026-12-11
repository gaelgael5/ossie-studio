"""Le trigramme des types de la cartographie, `x-trigram` : ce qui dépend des autres types.
La forme et la place dans le fichier sont dans `model.py`.

Les objets n'en portent plus (ticket cbd86bc0, phase 3, Gael 10/12/2026 : « dans la phase 3
on supprimera le champs x-trigram dans les objets ») : l'ancien `_key` des objets (ticket
77a0c330) est refusé à l'écriture et retiré des fichiers (`trigram_cleanup.py`).

**Trigramme des types**, `x-trigram` (ticket 68e9dbd1, Gael 10/12/2026 : « un type quand on
le créé on donne un trigram au type. A la saisie, il est obligatoire ») : même forme, unique
**parmi les types** (relations comprises). Obligatoire à la
création (écran, API, agent) ; un type qui en a un ne le perd pas ; un type d'avant ce ticket
s'enregistre sans, Gael le saisit à la main dans sa fiche (décision 3).

Phase 2 (ticket 590b2342, Gael 10/12/2026 : « quand j'aurai renseigné les trigram des types,
on passera le champs trigram dans la fiche en lecture seule ») : un trigramme enregistré ne
change plus, pour aucun écrivain (écran, API, agent, import). Un type sans trigramme le reçoit
encore une fois ; un trigramme enregistré en erreur (mal formé, doublon) se corrige encore.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from ossie_studio.cartographie.errors import Problem
from ossie_studio.cartographie.model import (
    TYPE_TRIGRAM_KEY,
    CartoType,
    is_valid_trigram,
    normalized_trigram,
    type_path,
)

# --- Trigramme des types (ticket 68e9dbd1) -------------------------------------------------


def keep_type_trigram(ctype: CartoType, existing: CartoType | None) -> CartoType:
    """Le type à écrire, trigramme réglé : celui du type existant quand l'écriture ne le donne
    pas (`None` : agent ou import sans `x-trigram`) ; la saisie mise en forme sinon."""
    if ctype.trigram is None:
        return replace(ctype, trigram=existing.trigram if existing is not None else None)
    return replace(ctype, trigram=normalized_trigram(ctype.trigram))


def type_label(ctype: CartoType) -> str:
    """Le type qui porte un trigramme, tel que les refus le nomment : libellé et slug."""
    return f"{ctype.title} ({ctype.slug})"


def settled_trigram(types: Mapping[str, CartoType], ctype: CartoType) -> bool:
    """Le trigramme enregistré d'un type est figé : présent, bien formé, et porté par ce seul
    type (ticket 590b2342)."""
    trigram = ctype.trigram
    if not trigram or not is_valid_trigram(trigram):
        return False
    return not any(t.slug != ctype.slug and t.trigram == trigram for t in types.values())


def type_trigram_problems(
    types: Mapping[str, CartoType], ctype: CartoType, before: CartoType | None, *, create: bool
) -> list[Problem]:
    """Les refus du trigramme d'un type à écrire (`keep_type_trigram` déjà passé) :

    - absent à la création, ou vidé alors que le type en avait un : « type_trigram_required » ;
    - changé alors que le type en a déjà un, bien formé et à lui seul : « type_trigram_frozen »,
      avec le trigramme enregistré (ticket 590b2342, phase 2 : un trigramme enregistré ne
      change plus). Un trigramme enregistré en erreur (mal formé, ou porté aussi par un autre
      type, écrit à la main ou par deux brouillons) se corrige encore : sinon le type
      resterait bloqué sur son erreur ;
    - nouveau ou changé, et déjà porté par un autre type : « type_trigram_taken », avec ce
      type nommé. Un doublon déjà là (deux brouillons publiés) est signalé par la lecture,
      et le type qui le porte se modifie encore (même règle que les objets).

    La forme est contrôlée par `check_type`, une seule fois."""
    where = type_path(ctype.slug)
    if not ctype.trigram:
        if create or (before is not None and before.trigram):
            return [Problem(where, "type_trigram_required", field=TYPE_TRIGRAM_KEY)]
        return []
    saved = before.trigram if before is not None else None
    if before is not None and saved and ctype.trigram != saved and settled_trigram(types, before):
        return [Problem(where, "type_trigram_frozen", saved, field=TYPE_TRIGRAM_KEY)]
    if not is_valid_trigram(ctype.trigram):
        return []
    if before is not None and before.trigram == ctype.trigram:
        return []
    holders = [t for t in types.values() if t.slug != ctype.slug and t.trigram == ctype.trigram]
    if not holders:
        return []
    return [Problem(where, "type_trigram_taken", type_label(holders[0]), field=TYPE_TRIGRAM_KEY)]


def type_duplicate_problems(types: Iterable[CartoType]) -> list[Problem]:
    """À la lecture : chaque type dont le trigramme est porté aussi par un autre type (fichiers
    écrits à la main, deux brouillons publiés chacun de leur côté), les autres nommés."""
    index: dict[str, list[CartoType]] = {}
    for ctype in types:
        if ctype.trigram:
            index.setdefault(ctype.trigram, []).append(ctype)
    problems: list[Problem] = []
    for holders in index.values():
        if len(holders) < 2:
            continue
        for ctype in holders:
            others = ", ".join(type_label(t) for t in holders if t.slug != ctype.slug)
            problems.append(
                Problem(
                    type_path(ctype.slug), "type_trigram_duplicate", others, field=TYPE_TRIGRAM_KEY
                )
            )
    return problems
