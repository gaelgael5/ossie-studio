"""Garde-fous des conditions d'affichage (ticket f285aac7).

Une condition d'affichage est une expression JSLT qu'évalue le serveur pour **toute
personne connectée** (`POST /api/jslt-condition`, `POST /api/jslt-conditions`). La borne
du moteur compte les nœuds visités, pas le travail d'un nœud : un seul appel de fonction
pouvait figer le serveur (une expression régulière à retour arrière exponentiel garde le
verrou global de l'interpréteur) ou épuiser sa mémoire (`repeat("a", 4000000000)`).

Ce module enveloppe, **pour les conditions seulement**, les fonctions du moteur dont un
appel coûte sans rapport avec la taille de l'expression :

- expressions régulières (`regexismatch`, `regexmatches`, `regexreplace`, `splitregex`, et
  le `pattern` d'un schéma passé à `schemaisvalid` / `schemaerrors`) : le motif est refusé
  **avant** d'être lancé s'il peut partir en retour arrière catastrophique. Le module `re`
  ne sait ni s'interrompre ni rendre le verrou : la seule protection en place est de ne
  pas lancer le motif. Sont refusés : une répétition qui contient une répétition de compte
  variable ou une alternative (`(a+)+`, `(a|ab)*`), une référence à un groupe, un motif ou
  un texte trop longs, et un motif dont le nombre de lectures possibles du texte dépasse
  `REGEX_STEPS`. Les motifs simples (classes, ancres, quantificateurs à plat, alternatives
  hors répétition) passent comme avant ;
- textes produits (`repeat`, `padleft`, `padright`, `replace`) : la taille du résultat est
  calculée avant de l'allouer ;
- distances (`levenshtein`, `similarity`) : le produit des deux longueurs est borné.

**Écart volontaire** : les imports et les champs calculés gardent le registre du moteur
tel quel (ils sont derrière des capacités d'écriture, et leurs documents sont plus gros).

**Premier filtre seulement** (décision de Gael, ticket f285aac7) : c'est une liste de
fonctions, pas une borne du langage. La borne est le processus d'évaluation
(`jslt_sandbox`), tué au-delà du délai et borné en mémoire. Ce filtre reste parce qu'il
répond tout de suite avec un motif précis (« motif non admis… », « résultat trop
grand… ») au lieu d'attendre le délai puis de faire remplacer le processus.

La lecture d'un motif s'appuie sur `re._parser`, interne à CPython (présent depuis 3.11) :
un élément inconnu de ce module est refusé, jamais accepté par défaut.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import lru_cache, wraps
from re import _constants as _sre  # type: ignore[attr-defined]
from re import _parser as _sre_parser  # type: ignore[attr-defined]
from typing import Any

from urban_json import FunctionRegistry, JsltError
from urban_json.functions.regexes import _compile

from ossie_studio.imports.jslt_engine import Wrapper, derived_registry

MAX_PATTERN = 500
MAX_SUBJECT = 10_000
# Nombre de lectures possibles du texte par le motif (positions de départ comprises) :
# quelques dizaines de millisecondes au pire, mesuré sur `a*b` contre 3 000 « a ».
REGEX_STEPS = 10_000_000
# Un texte produit par une condition : la borne du moteur pour `range` (un million).
MAX_TEXT = 1_000_000
# Cases du tableau d'une distance d'édition (produit des deux longueurs).
MAX_DISTANCE_CELLS = 1_000_000

_SINGLE = frozenset({_sre.LITERAL, _sre.NOT_LITERAL, _sre.ANY, _sre.IN, _sre.CATEGORY, _sre.AT})
_REPEATS = frozenset({_sre.MAX_REPEAT, _sre.MIN_REPEAT, _sre.POSSESSIVE_REPEAT})
_ASSERTS = frozenset({_sre.ASSERT, _sre.ASSERT_NOT})
_STARTS = frozenset({_sre.AT_BEGINNING, _sre.AT_BEGINNING_STRING})


class _Refused(Exception):
    """Le motif n'est pas de ceux qu'une condition peut lancer."""


def _refusal(name: str, reason: str) -> JsltError:
    return JsltError(f"{name} : {reason}")


def _single_reading(items: Any) -> bool:
    """Le corps d'une répétition n'offre qu'une façon de lire le texte : des caractères,
    des classes, des groupes et des répétitions de compte fixe. Une répétition de compte
    variable ou une alternative à l'intérieur multiplierait les lectures à chaque tour
    (retour arrière exponentiel)."""
    for op, av in items:
        if op in _SINGLE:
            continue
        if op is _sre.SUBPATTERN:
            inner = _single_reading(av[3])
        elif op is _sre.ATOMIC_GROUP:
            inner = _single_reading(av)
        elif op in _REPEATS:
            inner = av[0] == av[1] and _single_reading(av[2])
        else:
            inner = False
        if not inner:
            return False
    return True


def _readings(items: Any, length: int) -> int:
    """Majorant du nombre de façons dont le motif peut lire un texte de `length`
    caractères : le produit des choix de chaque répétition, la somme des alternatives.
    `_Refused` pour ce qu'une condition ne lance pas."""
    total = 1
    for op, av in items:
        if op in _SINGLE:
            continue
        if op is _sre.SUBPATTERN:
            total *= _readings(av[3], length)
        elif op is _sre.ATOMIC_GROUP:
            total *= _readings(av, length)
        elif op is _sre.BRANCH:
            total *= sum(_readings(branch, length) for branch in av[1])
        elif op in _ASSERTS:
            total *= _readings(av[1], length)
        elif op in _REPEATS:
            low, high, body = av
            if not _single_reading(body):
                raise _Refused("une répétition en contient une autre, ou une alternative")
            total *= min(high, length) - min(low, length) + 1
        elif op in (_sre.GROUPREF, _sre.GROUPREF_EXISTS):
            raise _Refused("référence à un groupe")
        else:
            # Élément que ce module ne connaît pas (autre version de Python) : refusé.
            raise _Refused(f"élément non reconnu : {op}")
    return total


@lru_cache(maxsize=256)
def _shape(source: str, flags: int) -> tuple[bool, Any]:
    """Le motif lu par `re`, et s'il est ancré au début du texte (une seule position de
    départ à essayer). Gardé : une liste de valeurs évalue le même motif à chaque ligne."""
    tree = _sre_parser.parse(source, flags)
    first = tree[0] if len(tree) else None
    anchored = (
        first is not None
        and first[0] is _sre.AT
        and first[1] in _STARTS
        and not tree.state.flags & re.MULTILINE
    )
    return anchored, tree


def check_pattern(name: str, pattern: Any, length: int) -> None:
    """Refuse (JsltError, donc le message d'erreur de la condition) un motif qu'une
    condition d'affichage ne peut pas lancer sur un texte de `length` caractères. Un motif
    illisible garde l'erreur du moteur."""
    text = pattern if isinstance(pattern, str) else str(pattern)
    if len(text) > MAX_PATTERN:
        raise _refusal(name, f"motif trop long ({len(text)} caractères, maximum {MAX_PATTERN})")
    if length > MAX_SUBJECT:
        raise _refusal(name, f"texte trop long ({length} caractères, maximum {MAX_SUBJECT})")
    compiled = _compile(text)
    try:
        anchored, tree = _shape(compiled.pattern, compiled.flags)
        cost = (1 if anchored else length + 1) * _readings(tree, length)
    except _Refused as exc:
        reason = f"motif non admis dans une condition d'affichage ({exc})"
        raise _refusal(name, reason) from None
    if cost > REGEX_STEPS:
        raise _refusal(name, f"motif trop coûteux pour un texte de {length} caractères")


def _size(value: Any) -> int:
    """La longueur du texte qu'une fonction de chaîne lira (un scalaire est converti)."""
    if value is None or isinstance(value, (dict, list)):
        return 0
    return len(value) if isinstance(value, str) else len(str(value))


def _regex(name: str) -> Wrapper:
    def wrap(function: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(function)
        def guarded(ctx: Any, token: Any = None, pattern: Any = "", *rest: Any) -> Any:
            # Sans texte (null, objet, tableau), la fonction rend null sans lancer le motif.
            if _size(token) or isinstance(token, str):
                check_pattern(name, pattern, _size(token))
            if name == "regexreplace" and rest:
                # Chaque correspondance est remplacée : le résultat peut valoir le produit.
                _check_product(name, _size(token) + 1, _size(rest[0]) + 1, 4 * MAX_TEXT)
            return function(ctx, token, pattern, *rest)

        return guarded

    return wrap


def _longest_text(value: Any) -> int:
    """Le plus long texte d'une valeur JSON : ce que le `pattern` d'un schéma peut lire."""
    longest, stack = 0, [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            longest = max(longest, len(item))
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return longest


def _schema(name: str) -> Wrapper:
    def wrap(function: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(function)
        def guarded(ctx: Any, fragment: Any = None, schema_document: Any = None) -> Any:
            # Le `pattern` d'un schéma est une expression régulière comme une autre : la
            # même règle, à toute profondeur du schéma.
            length = _longest_text(fragment)
            stack = [schema_document]
            while stack:
                item = stack.pop()
                if isinstance(item, dict):
                    if isinstance(item.get("pattern"), str):
                        check_pattern(name, item["pattern"], length)
                    stack.extend(item.values())
                elif isinstance(item, list):
                    stack.extend(item)
            return function(ctx, fragment, schema_document)

        return guarded

    return wrap


def _check_product(name: str, left: int, right: int, limit: int) -> None:
    if left * right > limit:
        raise _refusal(name, f"résultat trop grand ({left} x {right}, maximum {limit})")


def _count(name: str, value: Any) -> int:
    """Un compte demandé par l'expression (répétitions, largeur). Illisible : 0, le moteur
    dira l'erreur ; infini : refusé ici (le moteur lèverait une erreur non rattrapée)."""
    try:
        return max(int(float(value)), 0)
    except OverflowError:
        raise _refusal(name, "nombre trop grand") from None
    except (TypeError, ValueError):
        return 0


def _repeat(function: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(function)
    def guarded(ctx: Any, token: Any = None, count: Any = 0) -> Any:
        _check_product("repeat", _size(token), _count("repeat", count), MAX_TEXT)
        return function(ctx, token, count)

    return guarded


def _pad(name: str) -> Wrapper:
    def wrap(function: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(function)
        def guarded(ctx: Any, token: Any = None, length: Any = 0, *rest: Any) -> Any:
            _check_product(name, _count(name, length), 1, MAX_TEXT)
            return function(ctx, token, length, *rest)

        return guarded

    return wrap


def _replace(function: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(function)
    def guarded(ctx: Any, token: Any = None, search: Any = None, replacement: Any = None) -> Any:
        _check_product("replace", _size(token) + 1, _size(replacement) + 1, 4 * MAX_TEXT)
        return function(ctx, token, search, replacement)

    return guarded


def _distance(name: str) -> Wrapper:
    def wrap(function: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(function)
        def guarded(ctx: Any, left: Any = None, right: Any = None) -> Any:
            _check_product(name, _size(left), _size(right), MAX_DISTANCE_CELLS)
            return function(ctx, left, right)

        return guarded

    return wrap


GUARDS: dict[str, Wrapper] = {
    **{name: _regex(name) for name in ("regexismatch", "regexmatches", "regexreplace")},
    "splitregex": _regex("splitregex"),
    "schemaisvalid": _schema("schemaisvalid"),
    "schemaerrors": _schema("schemaerrors"),
    "repeat": _repeat,
    "padleft": _pad("padleft"),
    "padright": _pad("padright"),
    "replace": _replace,
    "levenshtein": _distance("levenshtein"),
    "similarity": _distance("similarity"),
}


def guarded_registry() -> FunctionRegistry:
    """Le registre des conditions d'affichage : celui du moteur, garde-fous posés."""
    return _GUARDED


# Construit une fois, comme le registre du moteur.
_GUARDED = derived_registry(GUARDS)
