"""Expressions régulières à retour arrière explosif (ticket a25d5ee4).

Un motif `/…/` d'une règle de tags, d'un profil de relations ou du champ `files` d'une
règle de classification est saisi par une personne, puis appliqué à chaque objet à chaque
reconstruction de l'index. Le moteur `re` revient en arrière sans limite et ne s'arrête
sur aucun délai (un fil qui le porte calcule jusqu'au bout) : un seul motif mal écrit
fige l'index de tout l'espace. `/(.|\\w)+_dto/` met une minute sur un nom de 28
caractères qui ne correspond pas, et les textes vont jusqu'à 512.

Écartés : un délai d'évaluation (impossible avec `re` sans processus à part, et un
processus par motif et par objet coûte trop cher) ; un autre moteur sans retour arrière
(nouvelle dépendance, à décider par Gael) ; une liste de motifs interdits (jamais
complète). Retenu : lire l'arbre du motif (l'analyseur de `re` lui-même) et refuser les
formes qui donnent au moteur beaucoup de façons de lire le même texte, cause de
l'explosion. C'est une **heuristique** : prudente (elle refuse quelques motifs que `re`
traiterait vite, comme `(\\w|_)+`, qui s'écrit `\\w+`), et qui peut laisser passer une
forme qu'elle ne sait pas lire (des répétitions cachées dans les branches d'une
alternative, par exemple).
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

# L'analyseur de `re` (modules privés, stables depuis Python 3.11) : c'est lui qui dit ce
# que le moteur fera du motif, mieux qu'une expression régulière sur le texte du motif.
# Chargés par leur nom : les annotations de types de la bibliothèque ne les décrivent pas.
_parser: Any = importlib.import_module("re._parser")
sre: Any = importlib.import_module("re._constants")

# Les caractères sur lesquels deux morceaux du motif sont comparés : l'ASCII, quelques
# caractères hors ASCII que `\w`, `\d`, `\s` ou `.` lisent aussi, et (par motif) ses
# propres caractères et les bornes de ses intervalles — sans eux, un intervalle de
# lettres grecques et `\w` sembleraient ne rien lire en commun.
_BASE_SAMPLE = frozenset(chr(c) for c in range(128)) | frozenset("éÉßñΩωа中٣\u00a0\u2028ǅ")
_CATEGORIES = {
    "CATEGORY_DIGIT": r"\d",
    "CATEGORY_NOT_DIGIT": r"\D",
    "CATEGORY_SPACE": r"\s",
    "CATEGORY_NOT_SPACE": r"\S",
    "CATEGORY_WORD": r"\w",
    "CATEGORY_NOT_WORD": r"\W",
    "CATEGORY_LINEBREAK": r"\n",
    "CATEGORY_NOT_LINEBREAK": r"[^\n]",
}
_REPEATS = (sre.MAX_REPEAT, sre.MIN_REPEAT)
# Longueur des textes comparés (`tag_rules._TEXT_MAX_LENGTH`) : une répétition sans
# maximum n'y lit jamais plus.
_TEXT = 512
# Coût d'une chaîne de répétitions qui peuvent s'échanger des caractères : le produit de
# leurs écarts (et des longueurs fixes qu'elles traversent), soit le nombre de découpages
# que le moteur peut essayer. Mesuré sur 512 caractères (machine partagée, durées
# variables) : deux `.*` (263 000) en moins d'une milliseconde ; `\w?[a-z]{1,40}\w\w{1,40}
# [A-Z]+?` sans la casse (1,6 million) 70 ms ; `\w+_\w+_\w+x` (135 millions) 0,35 s.
_MAX_CHAIN_COST = 1_000_000
_MAX_CHAINS = 16


def is_catastrophic(body: str) -> bool:
    """Le motif (sans ses barres obliques) peut-il faire exploser le moteur `re` ? Un
    motif illisible rend faux : la compilation le refusera."""
    try:
        tree = _parser.parse(body)
    except re.error:
        return False
    except RecursionError:  # des centaines de groupes imbriqués
        return True
    guard = _Guard(_BASE_SAMPLE | frozenset(_own_chars(tree)))
    return guard.ambiguous_repeat(tree) or guard.chain_cost(tree) > _MAX_CHAIN_COST


def _own_chars(seq: Any) -> Iterator[str]:
    """Les caractères écrits dans le motif et les bornes de ses intervalles."""
    for op, av in seq:
        if op is sre.LITERAL or op is sre.NOT_LITERAL:
            yield chr(av)
        elif op is sre.IN:
            for item_op, item in av:
                if item_op is sre.LITERAL:
                    yield chr(item)
                elif item_op is sre.RANGE:
                    yield from (chr(item[0]), chr(item[1]), chr((item[0] + item[1]) // 2))
        else:
            for child in _children(op, av, repeats=True):
                yield from _own_chars(child)


def _children(op: Any, av: Any, *, repeats: bool = False) -> list[Any]:
    """Les suites contenues dans un nœud ; celles des répétitions avec `repeats`. Une
    répétition possessive ne rend jamais une itération, mais son corps (comme celui d'un
    groupe atomique) revient en arrière pendant qu'il se lit : il est examiné."""
    if op is sre.SUBPATTERN:
        return [av[-1]]
    if op is sre.ATOMIC_GROUP:
        return [av]
    if op is sre.POSSESSIVE_REPEAT or (repeats and op in _REPEATS):
        return [av[2]]
    if op is sre.BRANCH:
        return list(av[1])
    if op in (sre.ASSERT, sre.ASSERT_NOT):
        return [av[1]]
    if op is sre.GROUPREF_EXISTS:
        return [s for s in av[1:] if s is not None]
    return []


@dataclass(frozen=True)
class _Element:
    """Un élément d'une suite mise à plat : `var` (répétition variable, `span` façons de
    s'arrêter), `fixed` (lu `count` fois), `atom` (un caractère). `optional` : il peut
    ne rien lire."""

    kind: str
    chars: frozenset[str] = frozenset()
    span: int = 0
    count: int = 1
    optional: bool = False


class _Guard:
    def __init__(self, sample: frozenset[str]) -> None:
        self.sample = sample

    # --- Une répétition qui peut découper son texte de plusieurs façons ---------------

    def ambiguous_repeat(self, seq: Any) -> bool:
        for op, av in seq:
            if op in _REPEATS:
                _low, high, body = av
                # Celle d'un élément variable (`(a+)+`, `((a+))+`, `(a?){30}`), ou celle
                # d'alternatives qui commencent pareil (`(a|aa)+`, `(.|\w)+`).
                if high >= 2 and (_has_variable(body) or self.ambiguous_branch(body)):
                    return True
            if any(self.ambiguous_repeat(c) for c in _children(op, av, repeats=True)):
                return True
        return False

    def ambiguous_branch(self, seq: Any) -> bool:
        """Une alternative dont deux branches peuvent commencer par le même caractère
        (casse confondue : la comparaison sans la casse obéit à la même garde), ou dont
        une branche peut être vide."""
        for op, av in seq:
            if op is sre.BRANCH:
                branches = list(av[1])
                if any(_nullable(b) for b in branches):
                    return True
                firsts = [_folded(self.first(b)) for b in branches]
                for index, first in enumerate(firsts):
                    if any(first & other for other in firsts[index + 1 :]):
                        return True
            if any(self.ambiguous_branch(c) for c in _children(op, av, repeats=True)):
                return True
        return False

    # --- Plusieurs répétitions à la suite qui s'échangent des caractères -------------

    def chain_cost(self, seq: Any) -> int:
        """Le coût de la pire chaîne de la suite (voir `_MAX_CHAIN_COST`), et de celles
        des suites qu'elle contient sans les mettre à plat (assertions, corps répétés).
        Une chaîne court tant qu'aucun élément obligatoire ne lit que des caractères
        qu'aucune de ses répétitions ne lit : un tel caractère borne leur étendue, le
        découpage de part et d'autre est déterminé (`[A-Z]+_[A-Z]+_[A-Z]+`). Une
        répétition étrangère aux chaînes en cours en ouvre une autre, sans les couper si
        elle est facultative (trois `\\w+` séparés par des `\\s*` : une seule chaîne)."""
        best = 1
        chains: list[tuple[int, frozenset[str]]] = []  # coût, caractères lus
        for element, nested in self.flatten(seq, optional=False):
            for inner in nested:
                best = max(best, self.chain_cost(inner))
            if element is None:
                continue
            chars = _folded(element.chars)
            kept = [_extended(cost, chain, element, chars) for cost, chain in chains]
            if element.kind == "var" and not any(chars & chain for _cost, chain in chains):
                kept.append((element.span + 1, chars))
            # Les plus coûteuses suffisent : la liste reste courte quel que soit le motif.
            chains = sorted({c for c in kept if c[1]}, key=lambda c: -c[0])[:_MAX_CHAINS]
            best = max(best, *(cost for cost, _chain in chains), 1)
        return best

    def flatten(self, seq: Any, *, optional: bool) -> Iterator[tuple[_Element | None, list[Any]]]:
        """Les éléments de la suite, groupes non répétés ouverts, chacun avec les suites
        à examiner à part."""
        for op, av in seq:
            atom = self.atom(op, av)
            if atom is not None:
                yield _Element("atom", atom, optional=optional), []
            elif op is sre.SUBPATTERN:
                yield from self.flatten(av[-1], optional=optional)
            elif op is sre.ATOMIC_GROUP:
                yield from self.flatten(av, optional=optional)
            elif op in _REPEATS and av[1] <= 1:
                # Facultatif (`a?`, `(…)?`) : une façon de plus de découper (vingt `a?`
                # suivis de `a{20}` : 21 millions), et ses éléments, qui peuvent
                # manquer, ne bornent rien.
                if av[0] != av[1]:
                    yield _Element("var", self.chars(av[2]), span=1, optional=True), []
                yield from self.flatten(av[2], optional=True)
            elif op in _REPEATS:
                low, high, body = av
                chars = self.chars(body)
                if low == high:
                    yield _Element("fixed", chars, count=high, optional=optional), [body]
                else:
                    span = min(high - low, _TEXT)
                    yield _Element("var", chars, span=span, optional=optional or low == 0), [body]
            elif op is sre.POSSESSIVE_REPEAT:
                # Elle ne rend rien, mais relit tout ce qui suit à chaque découpage des
                # répétitions d'avant : elle compte comme elles (`a+[A-Z]*A++` sans la
                # casse, 90 ms).
                low, high, body = av
                span = min(high - low, _TEXT)
                yield _Element("var", self.chars(body), span=span, optional=low == 0), [body]
            elif op is sre.GROUPREF:
                yield _Element("var", self.sample, span=_TEXT, optional=True), []
            elif op in (sre.BRANCH, sre.GROUPREF_EXISTS):
                parts = _children(op, av)
                chars = frozenset().union(*(self.chars(p) for p in parts))
                skippable = optional or any(_nullable(p) for p in parts)
                if any(_has_variable(p) for p in parts):
                    # Une branche qui contient des répétitions compte, dans la chaîne,
                    # pour autant de découpages que sa pire chaîne (au moins une
                    # répétition entière) : `[^x]*?(?:…[A-Z]+[A-Z]+?)?` en cachait deux.
                    span = max(_TEXT, *(self.chain_cost(p) for p in parts))
                    yield _Element("var", chars, span=span, optional=skippable), parts
                else:
                    yield _Element("atom", chars, optional=skippable), parts
            else:  # ancres, assertions : rien de lu ici
                yield None, _children(op, av)

    # --- Les caractères d'un morceau du motif ----------------------------------------

    def first(self, seq: Any) -> frozenset[str]:
        """Les caractères par lesquels la suite peut commencer."""
        out: frozenset[str] = frozenset()
        for op, av in seq:
            out |= self.node_first(op, av)
            if not _node_nullable(op, av):
                break
        return out

    def node_first(self, op: Any, av: Any) -> frozenset[str]:
        atom = self.atom(op, av)
        if atom is not None:
            return atom
        if op is sre.GROUPREF:
            return self.sample  # inconnu : tout
        if op in (sre.ASSERT, sre.ASSERT_NOT, sre.AT):
            return frozenset()  # rien de lu
        return frozenset().union(*(self.first(c) for c in _children(op, av, repeats=True)))

    def chars(self, seq: Any) -> frozenset[str]:
        """Tous les caractères que la suite peut lire."""
        out: frozenset[str] = frozenset()
        for op, av in seq:
            atom = self.atom(op, av)
            if atom is not None:
                out |= atom
            elif op is sre.GROUPREF:
                out |= self.sample
            else:
                for child in _children(op, av, repeats=True):
                    out |= self.chars(child)
        return out

    def atom(self, op: Any, av: Any) -> frozenset[str] | None:
        """Les caractères d'un élément qui en lit un seul, None pour un autre élément."""
        if op is sre.LITERAL:
            return frozenset({chr(av)})
        if op is sre.NOT_LITERAL:
            return self.sample - {chr(av)}
        if op is sre.ANY:
            return self.sample
        if op is sre.IN:
            return self.in_set(av)
        return None

    def in_set(self, items: Iterable[tuple[Any, Any]]) -> frozenset[str]:
        chars: set[str] = set()
        negate = False
        for op, av in items:
            if op is sre.NEGATE:
                negate = True
            elif op is sre.LITERAL:
                chars.add(chr(av))
            elif op is sre.RANGE:
                low, high = av
                chars |= {c for c in self.sample if low <= ord(c) <= high}
            elif op is sre.CATEGORY:
                pattern = re.compile(_CATEGORIES.get(str(av), r"[\s\S]"))
                chars |= {c for c in self.sample if pattern.fullmatch(c)}
        return self.sample - chars if negate else frozenset(chars)


def _extended(
    cost: int, chain: frozenset[str], element: _Element, chars: frozenset[str]
) -> tuple[int, frozenset[str]]:
    """La chaîne (`cost`, `chain`) après `element` : prolongée s'il lit un de ses
    caractères, intacte s'il peut ne rien lire, coupée sinon."""
    if chars & chain:
        if element.kind == "var":
            return cost * (element.span + 1), chain | chars
        if element.kind == "fixed":
            return cost * max(element.count, 1), chain
        return cost, chain
    if element.optional:
        return cost, chain
    return 1, frozenset()


def _has_variable(seq: Any) -> bool:
    """Un élément de longueur variable (répétition dont le minimum n'est pas le maximum,
    référence arrière) quelque part dans la suite."""
    for op, av in seq:
        if op in _REPEATS and av[0] != av[1]:
            return True
        if op is sre.GROUPREF:
            return True
        if any(_has_variable(c) for c in _children(op, av, repeats=True)):
            return True
    return False


def _nullable(seq: Any) -> bool:
    return all(_node_nullable(op, av) for op, av in seq)


def _node_nullable(op: Any, av: Any) -> bool:
    if op in _REPEATS or op is sre.POSSESSIVE_REPEAT:
        return av[0] == 0 or _nullable(av[2])
    if op is sre.SUBPATTERN:
        return _nullable(av[-1])
    if op is sre.ATOMIC_GROUP:
        return _nullable(av)
    if op is sre.BRANCH:
        return any(_nullable(b) for b in av[1])
    return op not in (sre.LITERAL, sre.NOT_LITERAL, sre.ANY, sre.IN)


def _folded(chars: frozenset[str]) -> frozenset[str]:
    """Casse confondue : `(ab|AB)+` est ambigu dès que la comparaison ignore la casse."""
    return frozenset(c.lower() for c in chars)
