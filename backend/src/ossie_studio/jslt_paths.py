"""Les propriétés qu'une expression JSLT lit, et leur renommage dans le texte (ticket
a8162553, décision de Gael du 9 décembre 2026 : « les expressions suivent le
renommage », comme les gabarits de lien).

On s'appuie sur l'arbre du moteur (`parse_ast`), jamais sur un remplacement de texte :
un texte entre guillemets qui contient `$.statut` n'est pas un chemin, et une propriété
dont le nom est le préfixe d'une autre (`statut`, `statut_precedent`) ne se confond pas,
puisqu'on compare des segments entiers.

Une propriété se lit sous un **préfixe** de chemin propre au contexte d'évaluation : `()`
pour une condition d'affichage (propriétés à la racine), `("proprietes",)` pour un champ
calculé, `("source", "proprietes")` pour la source d'une relation, etc. Seuls comptent
les chemins évalués contre l'entrée de l'expression : dans le corps d'une boucle
(`$source`) ou dans l'argument paresseux d'une fonction, `$` désigne un autre document
(un élément de `relations`…) et ses propriétés ne sont pas celles du type.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from urban_json import FunctionRegistry
from urban_json.ast import JsltBase
from urban_json.ast.nodes import JsltFunctionCall, JsltPath
from urban_json.jsonpath.path import PathScope
from urban_json.jsonpath.selectors import NameSelector

from ossie_studio.imports.jslt_engine import (
    TemplateSyntaxError,
    UnsupportedConstructError,
    function_registry,
    parse_ast,
)

Prefix = tuple[str, ...]
_IDENTIFIER = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
# Attributs d'un nœud qui ne sont pas des sous-expressions évaluées : `directives` n'est
# jamais évalué (lu par le rendu seulement), `source` est traité à part (boucle).
_NOT_CHILDREN = frozenset({"source", "location", "compiled", "kind", "directives", "parent"})
# Fonctions dont les arguments paresseux s'évaluent contre l'entrée elle-même (branches
# d'`ifelse`, expression et repli de `trydefault`) : leurs chemins lisent bien le type.
# Les autres fonctions paresseuses (`filter`, `map`, `sort`, `sumby`…) empilent chaque
# élément comme source courante : `$` y désigne l'élément. Liste relevée dans le
# registre d'urban-json ; une nouvelle fonction paresseuse est traitée comme celles qui
# empilent (aucune réécriture) tant qu'elle n'est pas ajoutée ici.
_LAZY_ON_INPUT = frozenset({"ifelse", "trydefault"})


@dataclass(frozen=True)
class PropertyRead:
    """Une lecture de la propriété `name` ; `span` : la place du nom dans le texte (début,
    fin exclue), None quand le texte du chemin n'a pas pu être relu (forme inattendue)."""

    name: str
    span: tuple[int, int] | None


def property_reads(source: str, prefixes: Collection[Prefix]) -> list[PropertyRead]:
    """Les propriétés lues par l'expression sous l'un des préfixes. Une expression qui ne
    s'analyse pas ne lit rien ici : elle est refusée ou signalée par ailleurs (syntaxe)."""
    try:
        tree = parse_ast(source)
    except (TemplateSyntaxError, UnsupportedConstructError):
        return []
    registry = function_registry()
    reads: list[PropertyRead] = []
    for path in _root_paths(tree, registry):
        names = _names(path)
        if names is None:
            continue
        for prefix in prefixes:
            depth = len(prefix)
            if len(names) > depth and tuple(names[:depth]) == prefix:
                reads.append(PropertyRead(names[depth], _span(source, path, names, depth)))
    return reads


def read_properties(source: str, prefixes: Collection[Prefix]) -> set[str]:
    """Les noms des propriétés lues sous l'un des préfixes."""
    return {r.name for r in property_reads(source, prefixes)}


def renamed_reads(
    source: str, prefixes: Collection[Prefix], renames: Mapping[str, str]
) -> tuple[str, set[str]]:
    """Le texte où chaque lecture d'une propriété renommée porte le nouveau nom, et les
    anciens noms qui n'ont pas pu être réécrits (forme de chemin inattendue). Les
    renommages s'appliquent ensemble, sur les positions du texte d'origine : un
    échange `a` ↔ `b` ne réécrit pas deux fois."""
    edits: list[tuple[int, int, str]] = []
    stuck: set[str] = set()
    for read in property_reads(source, prefixes):
        if read.name not in renames:
            continue
        if read.span is None:
            stuck.add(read.name)
            continue
        edits.append((*read.span, renames[read.name]))
    out = source
    for start, end, name in sorted(set(edits), reverse=True):
        out = out[:start] + name + out[end:]
    return out, stuck


def _root_paths(node: Any, registry: FunctionRegistry) -> Iterator[JsltPath]:
    """Les chemins évalués contre l'entrée de l'expression."""
    yield from _walk(node, True, registry, set())


def _walk(node: Any, at_root: bool, registry: FunctionRegistry, seen: set[int]) -> Iterator[Any]:
    if id(node) in seen:
        return
    seen.add(id(node))
    if isinstance(node, JsltPath):
        # `nom:$.chemin` part d'une variable, pas de l'entrée.
        if at_root and node.variable is None:
            yield node
        return
    inside = at_root
    loop = getattr(node, "source", None)
    if loop is not None:
        # Un nœud porteur de `$source` (boucle d'un tableau, objet projeté) : la source
        # est évaluée dehors, tout le reste (corps, `$where`) contre l'élément courant.
        yield from _walk(loop, at_root, registry, seen)
        inside = False
    if isinstance(node, JsltFunctionCall):
        # Argument paresseux ou chemin brut : la fonction l'évalue contre ce qu'elle
        # empile (clé de tri par élément, `distinct`…), pas contre l'entrée.
        lazy = () if node.name.lower() in _LAZY_ON_INPUT else registry.lazy_args_of(node.name)
        deferred = {*lazy, *registry.path_args_of(node.name)}
        for index, argument in enumerate(node.arguments):
            yield from _walk(argument, inside and index not in deferred, registry, seen)
    for key, value in vars(node).items():
        if key in _NOT_CHILDREN or (isinstance(node, JsltFunctionCall) and key == "arguments"):
            continue
        for child in _children(value):
            yield from _walk(child, inside, registry, seen)


def _children(value: Any) -> Iterator[JsltBase]:
    if isinstance(value, JsltBase):
        yield value
    elif isinstance(value, list | tuple):
        yield from (v for v in value if isinstance(v, JsltBase))
    elif isinstance(value, dict):
        yield from (v for v in value.values() if isinstance(v, JsltBase))


def _names(path: JsltPath) -> list[str] | None:
    """Les noms des premiers segments simples du chemin (`$.a.b["c"]`), arrêtés au
    premier segment qui n'est pas un nom ; None pour un chemin local ou récursif en
    tête (`$..statut` lit n'importe quel niveau : impossible à attribuer au type)."""
    compiled = path.compiled
    if compiled.scope is not PathScope.GLOBAL:
        return None
    names: list[str] = []
    for segment in compiled.segments:
        selectors = segment.selectors
        if segment.is_recursive:
            return names or None
        if len(selectors) != 1 or not isinstance(selectors[0], NameSelector):
            break
        names.append(selectors[0].name)
    return names


def _span(source: str, path: JsltPath, names: list[str], depth: int) -> tuple[int, int] | None:
    """La place, dans le texte, du nom du segment `depth` : relu depuis le début du
    chemin, segment par segment (`.nom`, `["nom"]` ou `['nom']`)."""
    location = path.location
    if location is None:
        return None
    pos = _skip_blank(source, location.start_index)
    if not source.startswith("$", pos):
        return None
    pos += 1
    for index in range(depth + 1):
        name = names[index]
        pos = _skip_blank(source, pos)
        if source.startswith(".", pos) and not source.startswith("..", pos):
            start = _skip_blank(source, pos + 1)
            end = start + len(name)
            if source[start:end] != name or source[end : end + 1] in _IDENTIFIER:
                return None
        elif source.startswith("[", pos):
            quote_at = _skip_blank(source, pos + 1)
            quote = source[quote_at : quote_at + 1]
            start = quote_at + 1
            end = start + len(name)
            if quote not in ("'", '"') or source[start:end] != name:
                return None
            if source[end : end + 1] != quote:
                return None
            close = _skip_blank(source, end + 1)
            if not source.startswith("]", close):
                return None
            if index == depth:
                return start, end
            pos = close + 1
            continue
        else:
            return None
        if index == depth:
            return start, end
        pos = end
    return None


def _skip_blank(source: str, pos: int) -> int:
    while pos < len(source) and source[pos].isspace():
        pos += 1
    return pos
