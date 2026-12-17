"""L'ordre des résultats de la recherche globale.

Un document est trouvé quand **chaque mot cherché** (sans casse ni accents) se lit dans
son nom, son identité ou le texte que sa liste rend cherchable (`Item.text`) ; avec des
opérateurs (« & », « | », « ! », voir `boolean_query`), quand il satisfait l'expression.
Il est d'autant mieux placé que le nom correspond :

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
from ossie_studio.global_search.boolean_query import BooleanQuery, parse
from ossie_studio.global_search.catalog import Entry

MATCH_NAME = "name"
MATCH_IDENTITY = "identity"
MATCH_CONTENT = "content"


@dataclass(frozen=True)
class Query:
    """La recherche lue dans `q`, opérateurs compris (`boolean_query`). `words` : les mots
    à trouver, hors négation ; eux seuls classent (ticket 8e48b01c). `positive` :
    l'expression où chaque négation est tenue pour vraie, ce qui reste à trouver une fois
    les négations vérifiées sur tout le document."""

    expression: BooleanQuery | None
    positive: BooleanQuery | None
    words: tuple[str, ...]

    @staticmethod
    def of(text: str) -> Query:
        expression = parse(fold(text))
        if expression is None:
            return Query(None, None, ())
        return Query(expression, _positive(expression), expression.positive_words())

    @property
    def empty(self) -> bool:
        # Rien à trouver, seulement des mots à écarter (« !avis ») : comme une recherche
        # vide, aucun résultat. Lister tout ce qui ne contient pas « avis » n'aurait pas
        # d'ordre utile, le classement ne se faisant que sur les mots cherchés ; et la
        # fenêtre fait de même pour les pages de l'application.
        return not self.words


# Vrai partout : un « et » sans mot.
_ALWAYS = BooleanQuery("words", ())


def _positive(expression: BooleanQuery) -> BooleanQuery:
    if expression.kind == "not":
        return _ALWAYS
    if expression.kind in ("and", "or"):
        operands = tuple(_positive(o) for o in expression.operands)
        return BooleanQuery(expression.kind, operands=operands)
    return expression


def score(entry: Entry, query: Query) -> int | None:
    """La place du document pour cette recherche (plus petit : mieux), ou None s'il ne
    correspond pas. Avec des opérateurs, le document doit d'abord satisfaire toute
    l'expression (négations comprises) ; sa place se calcule ensuite comme sans eux, sur
    les mots cherchés : avec « | », sur ceux que le nom contient."""
    if query.expression is None or query.positive is None:
        return None
    name = entry.folded_name
    # Un saut de ligne sépare les champs : la forme pliée n'en contient jamais, une phrase
    # entre guillemets ne se lit donc pas à cheval sur deux champs.
    labelled = f"{name}\n{entry.folded_identity}"
    everything = f"{labelled}\n{entry.folded_text}"
    if not query.expression.holds(everything):
        return None
    if query.positive.holds(name):
        present = [word for word in query.words if word in name]
        wanted = " ".join(present)
        if present and name == wanted:
            return 0
        if present and name.startswith(wanted):
            return 1
        name_words = entry.name_words
        if present and all(any(n.startswith(word) for n in name_words) for word in present):
            return 2
        return 3
    if query.positive.holds(labelled):
        return 4
    return 5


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
