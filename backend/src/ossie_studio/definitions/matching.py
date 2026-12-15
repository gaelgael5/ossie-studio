"""Repérer les termes du glossaire dans un texte, côté serveur (ticket docflow c56a976a,
epic « Définitions d'entreprise » b4ec4298). La même règle que l'écran
(`frontend/src/definitions/glossaryMatch.ts`, ticket 39a9960d) :

- sans casse ni accents : chaque caractère est replié par `definitions.format.fold`, la
  comparaison des termes du glossaire (les accents qui resteraient sont retirés) ;
- sur des mots entiers (lettres et chiffres) : « CA » ne repère pas « CAS » ;
- un terme ou l'un de ses synonymes ; un terme passe avant le synonyme d'une autre
  définition ;
- les pluriels calculés (ticket 071aa423, `definitions.plurals`) comptent comme des
  synonymes, après eux : ils sont reçus tout faits, jamais recalculés ici, pour que
  l'écran repère exactement les mêmes formes ;
- les termes des cultures et leurs pluriels (ticket 85b7abe2,
  `definitions.plurals.glossary_culture_names`) viennent en dernier, reçus tout faits de
  même ;
- un terme de plusieurs mots ne se repère que si ses mots ne sont séparés que d'espaces,
  d'apostrophes ou de traits d'union (« chiffre d'affaires », apostrophe typographique
  comprise ; pas « client. Actif ») ;
- quand deux repérages se chevauchent, le plus long l'emporte (longueur comptée comme en
  JavaScript, en unités UTF-16 ; à longueur égale, le premier dans le texte).

Un même jeu de cas (`frontend/src/definitions/glossaryMatch.cases.json`) est lu par les
tests des deux langages : il donne le même résultat en TypeScript et en Python.

**Texte utile d'un texte Markdown enregistré** (`markdown_texts`, fait `TEXT_FACT` de
l'index : description d'un objet de la cartographie, document rédigé d'un contrat) : ce que
l'écran repère dans ce texte affiché en lecture, sans le code (blocs et extraits) ni les
liens (texte et adresse), découpé par bloc : un terme ne déborde jamais d'un paragraphe,
d'un titre ou d'un élément de liste sur le suivant, ni d'un côté à l'autre d'un extrait de
code. Les titres en font partie (décision du 3 décembre 2026).

Technique : la classe de chaque caractère (mot, accent qui prolonge un mot, autre) et sa
forme repliée sont calculées une fois par caractère et appliquées par `str.translate` ; les
termes forment un arbre de préfixes par mots. Le coût est linéaire dans la longueur du
texte.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from ossie_studio.definitions.format import fold

_WORD, _MARK, _OTHER = "w", "m", " "
# Les blancs de `\s` en JavaScript (pas tout à fait ceux de Python), puis les apostrophes
# et les traits d'union : la classe JOINER de l'écran.
_JS_SPACES = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_JOINER = re.compile(f"[{_JS_SPACES}'\u2019\u02bc\\-\u2010\u2011]+")
# Un mot : un caractère de mot, suivi de caractères de mot ou d'accents.
_RUN = re.compile(f"{_WORD}[{_WORD}{_MARK}]*")


def _is_mark(char: str) -> bool:
    return unicodedata.category(char).startswith("M")


def _folded_char(char: str) -> str:
    """Un caractère replié comme un terme du glossaire (`fold`), sans accent restant."""
    return "".join(c for c in fold(char) if not _is_mark(c))


class _Folded(dict[int, str]):
    """Point de code → sa forme repliée, calculée à la première rencontre."""

    def __missing__(self, code: int) -> str:
        value = _folded_char(chr(code))
        self[code] = value
        return value


class _Classes(dict[int, str]):
    """Point de code → sa classe : mot (sa forme repliée commence par une lettre ou un
    chiffre), accent seul (il prolonge le mot en cours), autre."""

    def __missing__(self, code: int) -> str:
        char = chr(code)
        folded = _FOLDED[code]
        if folded and folded[0].isalnum():
            value = _WORD
        elif not folded and _is_mark(char):
            value = _MARK
        else:
            value = _OTHER
        self[code] = value
        return value


_FOLDED = _Folded()
_CLASSES = _Classes()

# Un mot du texte : sa forme repliée, son début et sa fin (exclue) en points de code.
_Token = tuple[str, int, int]


def _tokens(text: str) -> list[_Token]:
    classes = text.translate(_CLASSES)
    return [
        (text[m.start() : m.end()].translate(_FOLDED), m.start(), m.end())
        for m in _RUN.finditer(classes)
    ]


class Named(Protocol):
    """Une entrée du glossaire : une définition (`definitions.format.Definition`)."""

    @property
    def key(self) -> str: ...

    @property
    def term(self) -> str: ...

    @property
    def synonyms(self) -> Sequence[str]: ...


@dataclass
class _Node:
    children: dict[str, _Node] = field(default_factory=dict)
    key: str | None = None


@dataclass(frozen=True)
class Glossary:
    """L'arbre des termes et synonymes, par mots repliés."""

    root: _Node


@dataclass(frozen=True)
class Match:
    """Un terme repéré : début et fin (exclue) dans le texte (points de code), et la clé
    de sa définition."""

    start: int
    end: int
    key: str


def _insert(root: _Node, text: str, key: str) -> None:
    words = [t[0] for t in _tokens(text)]
    if not words:
        return
    node = root
    for word in words:
        node = node.children.setdefault(word, _Node())
    # Le premier arrivé garde le repérage : les termes passent avant les synonymes.
    if node.key is None:
        node.key = key


def build_glossary(
    entries: Iterable[Named],
    plurals: Mapping[str, Sequence[str]] | None = None,
    culture_names: Mapping[str, Sequence[str]] | None = None,
) -> Glossary | None:
    """L'arbre des termes, puis des synonymes, puis des pluriels calculés (par clé de
    définition, `definitions.plurals.glossary_plurals`), puis des noms des cultures (par
    clé, `glossary_culture_names`), dans l'ordre des définitions ; None : rien à repérer
    (glossaire vide)."""
    items = list(entries)
    root = _Node()
    for entry in items:
        _insert(root, entry.term, entry.key)
    for entry in items:
        for synonym in entry.synonyms:
            _insert(root, synonym, entry.key)
    # Après les synonymes : un nom écrit par quelqu'un garde le repérage devant une forme
    # calculée (ticket 071aa423, même ordre que `buildGlossary` à l'écran).
    for entry in items:
        for plural in (plurals or {}).get(entry.key, ()):
            _insert(root, plural, entry.key)
    for entry in items:
        for name in (culture_names or {}).get(entry.key, ()):
            _insert(root, name, entry.key)
    return Glossary(root) if root.children else None


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def find_terms(text: str, glossary: Glossary) -> list[Match]:
    """Les termes repérés dans `text`, dans l'ordre du texte, sans chevauchement."""
    words = _tokens(text)
    n = len(words)
    joinable: dict[int, bool] = {}

    def joins(k: int) -> bool:
        """Les mots `k` et `k + 1` peuvent-ils appartenir au même terme ?"""
        if k not in joinable:
            joinable[k] = _JOINER.fullmatch(text, words[k][2], words[k + 1][1]) is not None
        return joinable[k]

    # Pour chaque mot, le plus long terme qui y commence.
    candidates: list[tuple[int, int, str]] = []
    for i in range(n):
        node = glossary.root
        last, key = -1, None
        for j in range(i, n):
            if j > i and not joins(j - 1):
                break
            child = node.children.get(words[j][0])
            if child is None:
                break
            node = child
            if node.key is not None:
                last, key = j, node.key
        if key is not None:
            candidates.append((i, last, key))
    if not candidates:
        return []
    # Chevauchement : le plus long l'emporte (à longueur égale, le premier dans le texte).
    candidates.sort(key=lambda c: (-_utf16(text[words[c[0]][1] : words[c[1]][2]]), c[0]))
    taken = bytearray(n)
    kept: list[Match] = []
    for first, last, key in candidates:
        if any(taken[first : last + 1]):
            continue
        taken[first : last + 1] = b"\x01" * (last - first + 1)
        kept.append(Match(words[first][1], words[last][2], key))
    return sorted(kept, key=lambda m: m.start)


def terms_in(texts: Iterable[str], glossary: Glossary) -> set[str]:
    """Les clés des définitions repérées dans ces textes (chacun repéré à part : un terme
    ne déborde pas d'un texte sur le suivant)."""
    return {m.key for text in texts for m in find_terms(text, glossary)}


# --- Texte utile d'une description Markdown ----------------------------------------------------

# Le fait de l'index des documents qui garde le texte utile d'un texte Markdown enregistré
# (description d'un objet de la cartographie, document rédigé d'un contrat).
TEXT_FACT = "glossary_text"

# Ce que l'écran ne repère pas (ticket 39a9960d) : les blocs de code clôturés (un bloc
# jamais refermé va jusqu'à la fin), le code en ligne (sans franchir une ligne vide), les
# images et les liens (texte et adresse), les adresses entre chevrons ou nues.
_SKIPPED = re.compile(
    r"^[ ]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^[ ]{0,3}(?P=fence)[`~]*[ \t]*$"
    r"|^[ ]{0,3}(?:`{3,}|~{3,}).*\Z"
    r"|(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=ticks)(?!`)"
    r"|!?\[[^\]\n]*\]\([^)\n]*\)"
    r"|<[a-zA-Z][a-zA-Z0-9+.-]*:[^>\s]*>"
    r"|\b(?:https?|ftp|mailto):[^\s<>()]+",
    re.MULTILINE | re.DOTALL,
)
# Une ligne qui commence un bloc : titre, élément de liste, citation, ligne de tableau. Un
# titre tient sur sa ligne.
_BLOCK_START = re.compile(r"[ \t]*(?:#{1,6}(?:[ \t]|$)|[-*+][ \t]|\d+[.)][ \t]|>|\|)")
_HEADING = re.compile(r"[ \t]*#{1,6}(?:[ \t]|$)")
# Les marques d'emphase (gras, italique, barré) ne coupent pas un terme à l'écran.
_EMPHASIS = re.compile(r"[*~]+")


def _blocks(piece: str) -> list[str]:
    """Les blocs d'un morceau de Markdown : une ligne vide ou le début d'un bloc ferme le
    bloc en cours."""
    out: list[str] = []
    current: list[str] = []

    def flush() -> None:
        if current:
            out.append("\n".join(current))
            current.clear()

    for line in piece.split("\n"):
        if not line.strip():
            flush()
            continue
        if _BLOCK_START.match(line):
            flush()
        current.append(line)
        if _HEADING.match(line):
            flush()
    flush()
    return out


def text_facts(markdown: str) -> dict[str, list[str]]:
    """Le fait que l'index garde d'un texte Markdown enregistré (`TEXT_FACT`) : son texte
    utile (`markdown_texts`) ; rien s'il n'en a pas."""
    texts = markdown_texts(markdown)
    return {TEXT_FACT: texts} if texts else {}


def markdown_texts(markdown: str) -> list[str]:
    """Le texte utile d'une description Markdown pour le glossaire : les morceaux de texte
    hors code et hors liens, découpés par bloc (ceux sans lettre ni chiffre écartés)."""
    pieces: list[str] = []
    position = 0
    for skipped in _SKIPPED.finditer(markdown):
        pieces.append(markdown[position : skipped.start()])
        position = skipped.end()
    pieces.append(markdown[position:])
    out: list[str] = []
    for piece in pieces:
        for block in _blocks(piece):
            text = _EMPHASIS.sub("", block).strip()
            if any(char.isalnum() for char in text):
                out.append(text)
    return out
