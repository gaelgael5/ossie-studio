"""La recherche avec opérateurs : « a & b », « a | b », « !a », parenthèses, « "phrase" ».

Gael, 17/12/2026 (ticket 8e48b01c) : « des "et : &" des "ou: |" et des "not: !" », dans
l'exploration des contrats et dans la recherche globale. Le front lit la même grammaire
(`frontend/src/search/booleanQuery.ts`) : toute règle changée ici l'est aussi là-bas.

- Un terme est le texte entre deux opérateurs ; chacun de ses mots doit être présent, en
  sous-chaîne : une saisie sans opérateur se lit comme avant (tous les mots).
- Priorité `!` > `&` > `|` ; deux termes côte à côte sans opérateur sont liés par « et ».
- Une saisie mal formée ne lève jamais d'erreur : la recherche part à chaque frappe, et
  « a & » est un état normal de la saisie. L'opérateur sans opérande est ignoré, la
  parenthèse non fermée est fermée en fin, la fermante en trop ignorée, le guillemet non
  fermé court jusqu'à la fin.

Le texte lu ici est déjà plié (`fold`) : sans casse ni accents, espaces unifiés.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Kind = Literal["words", "phrase", "not", "and", "or"]
_OPERATORS = frozenset("&|!()")


@dataclass(frozen=True)
class BooleanQuery:
    kind: Kind
    words: tuple[str, ...] = ()
    operands: tuple[BooleanQuery, ...] = ()

    def holds(self, text: str) -> bool:
        if self.kind == "words":
            return all(word in text for word in self.words)
        if self.kind == "phrase":
            return " ".join(self.words) in text
        if self.kind == "not":
            return not self.operands[0].holds(text)
        if self.kind == "and":
            return all(o.holds(text) for o in self.operands)
        return any(o.holds(text) for o in self.operands)

    def positive_words(self, negated: bool = False) -> tuple[str, ...]:
        """Les mots à trouver (hors négation) : ceux qui classent les résultats."""
        if self.kind in ("words", "phrase"):
            return () if negated else self.words
        if self.kind == "not":
            return self.operands[0].positive_words(not negated)
        found: dict[str, None] = {}
        for operand in self.operands:
            found.update(dict.fromkeys(operand.positive_words(negated)))
        return tuple(found)


# Un symbole : un opérateur (un caractère), ou un terme (des mots, ou une phrase).
_Symbol = str | BooleanQuery


def _symbols(folded: str) -> list[_Symbol]:
    out: list[_Symbol] = []
    text: list[str] = []

    def flush() -> None:
        words = tuple("".join(text).split())
        if words:
            out.append(BooleanQuery("words", words))
        text.clear()

    i = 0
    while i < len(folded):
        c = folded[i]
        if c == '"':
            flush()
            end = folded.find('"', i + 1)
            phrase = folded[i + 1 : end if end != -1 else len(folded)].split()
            if phrase:
                out.append(BooleanQuery("phrase", tuple(phrase)))
            i = end if end != -1 else len(folded)
        elif c in _OPERATORS:
            flush()
            out.append(c)
        else:
            text.append(c)
        i += 1
    flush()
    # Une fermante sans ouvrante est retirée d'avance : l'analyse n'a plus à s'en soucier.
    kept: list[_Symbol] = []
    depth = 0
    for symbol in out:
        if symbol == "(":
            depth += 1
        elif symbol == ")":
            if depth == 0:
                continue
            depth -= 1
        kept.append(symbol)
    return kept


def _combine(kind: Kind, operands: list[BooleanQuery | None]) -> BooleanQuery | None:
    kept = tuple(o for o in operands if o is not None)
    if len(kept) <= 1:
        return kept[0] if kept else None
    return BooleanQuery(kind, operands=kept)


class _Parser:
    def __init__(self, symbols: list[_Symbol]) -> None:
        self.symbols = symbols
        self.at = 0

    def peek(self) -> _Symbol | None:
        return self.symbols[self.at] if self.at < len(self.symbols) else None

    def or_(self) -> BooleanQuery | None:
        operands = [self.and_()]
        while self.peek() == "|":
            self.at += 1
            operands.append(self.and_())
        return _combine("or", operands)

    def and_(self) -> BooleanQuery | None:
        operands: list[BooleanQuery | None] = []
        while (symbol := self.peek()) is not None and symbol not in ("|", ")"):
            if symbol == "&":
                self.at += 1
            else:
                operands.append(self.unary())
        return _combine("and", operands)

    def unary(self) -> BooleanQuery | None:
        negated = False
        while self.peek() == "!":
            self.at += 1
            negated = not negated
        symbol = self.peek()
        # « ! » suivi d'un opérateur ou de rien : il ne nie rien, il est ignoré.
        if symbol is None or (isinstance(symbol, str) and symbol != "("):
            return None
        operand = self.primary()
        if operand is not None and negated:
            return BooleanQuery("not", operands=(operand,))
        return operand

    def primary(self) -> BooleanQuery | None:
        symbol = self.symbols[self.at]
        self.at += 1
        if isinstance(symbol, BooleanQuery):
            return symbol
        inner = self.or_()
        if self.peek() == ")":
            self.at += 1
        return inner


def parse(folded: str) -> BooleanQuery | None:
    """La recherche lue dans une saisie déjà pliée ; None si elle ne cherche rien."""
    return _Parser(_symbols(folded)).or_()
