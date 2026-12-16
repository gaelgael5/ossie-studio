"""L'ordre des résultats de la recherche globale.

Un document est trouvé quand **chaque mot cherché** (sans casse ni accents) se lit dans
son nom, son identité ou le texte que sa liste rend cherchable (`Item.text`). Il est
d'autant mieux placé que le nom correspond :

0. le nom est exactement ce qui est cherché ;
1. le nom commence par ce qui est cherché ;
2. chaque mot cherché commence un mot du nom ;
3. chaque mot cherché se lit dans le nom ;
4. trouvé par son identité (une clé, un chemin) ;
5. trouvé dans le reste de ce que sa liste rend cherchable.

À égalité : le nom le plus court, puis l'ordre alphabétique, puis l'ordre des types de la
section. Le **meilleur résultat** est le premier de tous, sections confondues (à égalité,
la section qui vient d'abord).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ossie_studio.definitions.format import fold
from ossie_studio.global_search.catalog import Entry

MATCH_NAME = "name"
MATCH_IDENTITY = "identity"
MATCH_CONTENT = "content"


@dataclass(frozen=True)
class Query:
    folded: str
    words: tuple[str, ...]

    @staticmethod
    def of(text: str) -> Query:
        folded = fold(text)
        return Query(folded, tuple(folded.split()))

    @property
    def empty(self) -> bool:
        return not self.words


def score(entry: Entry, query: Query) -> int | None:
    """La place du document pour cette recherche (plus petit : mieux), ou None s'il ne
    correspond pas."""
    name = entry.folded_name
    if all(word in name for word in query.words):
        if name == query.folded:
            return 0
        if name.startswith(query.folded):
            return 1
        name_words = entry.name_words
        if all(any(n.startswith(word) for n in name_words) for word in query.words):
            return 2
        return 3
    labelled = f"{name} {entry.folded_identity}"
    if all(word in labelled for word in query.words):
        return 4
    everything = f"{labelled} {entry.folded_text}"
    if all(word in everything for word in query.words):
        return 5
    return None


def match_kind(rank: int) -> str:
    if rank <= 3:
        return MATCH_NAME
    return MATCH_IDENTITY if rank == 4 else MATCH_CONTENT


@dataclass(frozen=True)
class Found:
    entry: Entry
    rank: int
    type_order: int

    def order(self) -> tuple[int, int, str, int, str]:
        return (
            self.rank,
            len(self.entry.folded_name),
            self.entry.folded_name,
            self.type_order,
            self.entry.item.path,
        )


def ranked(entries: Sequence[tuple[int, Entry]], query: Query) -> list[Found]:
    """Les documents trouvés, du mieux placé au moins bien placé. `entries` : chaque
    document avec le rang de son type dans la section."""
    found = []
    for type_order, entry in entries:
        rank = score(entry, query)
        if rank is not None:
            found.append(Found(entry, rank, type_order))
    return sorted(found, key=Found.order)
