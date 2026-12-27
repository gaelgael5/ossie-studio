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
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from ossie_studio import linear_re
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
#
# Ces morceaux étaient trouvés par une seule expression, qui revenait en arrière sur un
# texte piégé (ticket 4c75c5fa). `_Skipped` lit maintenant le texte une seule fois, de
# gauche à droite, et rend exactement les mêmes morceaux. Les motifs ci-dessous n'en sont
# que les briques : aucun ne revient en arrière sur plus que ce qu'il vient de lire.
#
# Là où un morceau peut commencer : chaque branche lit une suite de caractères d'une seule
# sorte, ou un nombre borné de caractères.
_CANDIDATE = re.compile(
    r"^(?P<fence>[ ]{0,3}(?:`{3,}|~{3,}))"
    r"|(?P<ticks>`+)"
    r"|(?P<link>!?\[)"
    r"|(?P<autolink><[a-zA-Z][a-zA-Z0-9+.-]*:)"
    r"|(?P<url>\b(?:https?|ftp|mailto):)",
    re.MULTILINE,
)
# Une ligne de clôture : trois espaces au plus, au moins trois ` ou ~ (groupe 1). Le groupe 2
# est présent quand rien d'autre ne suit sur la ligne : elle peut alors fermer un bloc.
# Lu d'une traite sur tout le texte, par RE2 (voir `linear_re`).
_FENCE_LINE = linear_re.compile(r"^[ ]{0,3}(`{3,}|~{3,})([`~]*[ \t]*$)?", multi_line=True)
_TICKS = re.compile(r"`+")
# Une ligne vide : le code en ligne ne la franchit pas.
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
# Ce qui arrête chaque partie d'un lien ou d'une adresse : un seul caractère d'une classe.
_LINK_TEXT_END = re.compile(r"[\]\n]")
_LINK_TARGET_END = re.compile(r"[)\n]")
_AUTOLINK_END = re.compile(r"[>\s]")
_URL_END = re.compile(r"[\s<>()]")


class _Next:
    """La première position d'un motif à partir d'une position demandée. Les demandes ne
    reculent jamais : la réponse est gardée tant qu'une demande ne la dépasse pas, et le
    texte n'est donc lu qu'une fois, quel que soit le nombre de demandes."""

    def __init__(self, text: str, pattern: re.Pattern[str]) -> None:
        self._text = text
        self._pattern = pattern
        self._asked = 0
        self._found = -1

    def after(self, start: int) -> int:
        """La position trouvée, ou la longueur du texte s'il n'y en a plus."""
        if not self._asked <= start <= self._found:
            found = self._pattern.search(self._text, start)
            self._asked = start
            self._found = found.start() if found else len(self._text)
        return self._found


class _FenceLines:
    """Les lignes de clôture d'un texte, pour trouver où finit un bloc de code. Un bloc
    ouvert par n caractères est fermé par la première ligne suivante d'au moins n mêmes
    caractères, sans rien d'autre ; s'il n'y en a pas, par la plus longue qui en a moins (au
    moins trois) ; sinon il va jusqu'à la fin du texte."""

    def __init__(self, text: str) -> None:
        self._text_end = len(text)
        self._ranks: dict[int, int] = {}
        self._chars: list[str] = []
        self._counts: list[int] = []
        self._ends: list[int] = []
        for found in _FENCE_LINE.finditer(text):
            (start, end), (first, last) = found.span(), found.span(1)
            self._ranks[start] = len(self._chars)
            self._chars.append(text[first])
            self._counts.append(last - first)
            self._ends.append(end if found.span(2)[0] >= 0 else -1)
        # Par caractère, le plus grand nombre de caractères d'une ligne qui peut fermer un
        # bloc, de chaque rang à la fin : une ouverture sait ainsi sans lire la suite si elle
        # sera fermée, et par combien de caractères.
        self._best = {char: self._best_from(char) for char in "`~"}

    def _best_from(self, char: str) -> list[int]:
        best = [0] * (len(self._chars) + 1)
        for rank in range(len(self._chars) - 1, -1, -1):
            closes = self._chars[rank] == char and self._ends[rank] >= 0
            best[rank] = max(best[rank + 1], self._counts[rank] if closes else 0)
        return best

    def block_end(self, start: int) -> int:
        """La fin du bloc ouvert par la ligne qui commence à `start`. Les lignes lues pour
        la trouver sont dans le bloc : elles ne seront pas relues."""
        rank = self._ranks[start]
        char = self._chars[rank]
        needed = min(self._counts[rank], self._best[char][rank + 1])
        if needed < 3:
            return self._text_end
        rank += 1
        while self._chars[rank] != char or self._counts[rank] < needed or self._ends[rank] < 0:
            rank += 1
        return self._ends[rank]


class _TickRuns:
    """Les suites d'accents graves d'un paragraphe (jusqu'à la ligne vide `limit`), pour
    trouver où finit un extrait de code. Un extrait ouvert par n accents graves est fermé
    par la première suite d'exactement n ; s'il n'y en a pas, l'ouverture perd ses premiers
    accents graves jusqu'à trouver une suite de sa longueur. Les longueurs encore à venir
    sont tenues triées : chaque question coûte une recherche, pas une relecture."""

    def __init__(self, text: str, begin: int, limit: int) -> None:
        self.limit = limit
        self._spans = [found.span() for found in _TICKS.finditer(text, begin, limit)]
        self._passed = 0
        self._ranks: dict[int, list[int]] = {}
        for rank, (first, last) in enumerate(self._spans):
            self._ranks.setdefault(last - first, []).append(rank)
        self._left = {length: len(ranks) for length, ranks in self._ranks.items()}
        self._lengths = sorted(self._ranks)

    def code(self, stop: int, count: int) -> tuple[int, int] | None:
        """L'extrait de code ouvert par la suite de `count` accents graves qui finit à
        `stop` : (début, fin), None si aucune suite ne le ferme."""
        while self._passed < len(self._spans) and self._spans[self._passed][0] < stop:
            first, last = self._spans[self._passed]
            self._passed += 1
            self._left[last - first] -= 1
            if not self._left[last - first]:
                del self._lengths[bisect_left(self._lengths, last - first)]
        at = bisect_right(self._lengths, count) - 1
        if at < 0:
            return None
        length = self._lengths[at]
        ranks = self._ranks[length]
        return stop - length, self._spans[ranks[bisect_left(ranks, self._passed)]][1]


class _Skipped:
    """Les morceaux d'un texte Markdown que l'écran ne repère pas."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._fences: _FenceLines | None = None
        self._runs: _TickRuns | None = None
        self._blank_line = _Next(text, _BLANK_LINE)
        self._link_text_end = _Next(text, _LINK_TEXT_END)
        self._link_target_end = _Next(text, _LINK_TARGET_END)
        self._autolink_end = _Next(text, _AUTOLINK_END)
        self._url_end = _Next(text, _URL_END)

    def spans(self) -> list[tuple[int, int]]:
        """(début, fin) de chaque morceau, dans l'ordre du texte, sans chevauchement."""
        out: list[tuple[int, int]] = []
        position = 0
        while (found := _CANDIDATE.search(self._text, position)) is not None:
            start, stop = found.span()
            kind = found.lastgroup
            if kind == "ticks":
                # Un extrait peut commencer après les premiers accents graves de la suite.
                code = self._code(start, stop)
                start, end = code or (start, None)
            elif kind == "fence":
                end = self._block_end(start)
            elif kind == "link":
                end = self._link_end(stop)
            elif kind == "autolink":
                end = self._autolink_end_after(stop)
            else:
                end = self._url_end_after(stop)
            if end is None:
                # Rien ne commence ici : une suite d'accents graves ou un crochet est
                # passé en entier, le reste d'un caractère (`<http://…` garde son adresse).
                position = stop if kind in ("ticks", "link") else start + 1
            else:
                out.append((start, end))
                position = end
        return out

    def _block_end(self, start: int) -> int:
        if self._fences is None:
            self._fences = _FenceLines(self._text)
        return self._fences.block_end(start)

    def _code(self, start: int, stop: int) -> tuple[int, int] | None:
        limit = self._blank_line.after(stop)
        if self._runs is None or self._runs.limit != limit:
            self._runs = _TickRuns(self._text, stop, limit)
        return self._runs.code(stop, stop - start)

    def _link_end(self, stop: int) -> int | None:
        """`[texte](adresse)` ou `![texte](adresse)`, sans saut de ligne ; `stop` suit `[`."""
        bracket = self._link_text_end.after(stop)
        if not self._text.startswith("](", bracket):
            return None
        end = self._link_target_end.after(bracket + 2)
        return end + 1 if self._text.startswith(")", end) else None

    def _autolink_end_after(self, stop: int) -> int | None:
        """`<schéma:adresse>`, sans espace ; `stop` suit `:`."""
        end = self._autolink_end.after(stop)
        return end + 1 if self._text.startswith(">", end) else None

    def _url_end_after(self, stop: int) -> int | None:
        """Une adresse nue, d'au moins un caractère après `schéma:` ; `stop` suit `:`."""
        end = self._url_end.after(stop)
        return end if end > stop else None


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
    for start, end in _Skipped(markdown).spans():
        pieces.append(markdown[position:start])
        position = end
    pieces.append(markdown[position:])
    out: list[str] = []
    for piece in pieces:
        for block in _blocks(piece):
            text = _EMPHASIS.sub("", block).strip()
            if any(char.isalnum() for char in text):
                out.append(text)
    return out
