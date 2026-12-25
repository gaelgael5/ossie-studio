"""Expressions régulières en temps linéaire, pour un texte qui vient de l'extérieur.

Le module `re` de Python revient en arrière : sur une entrée construite pour, certaines
expressions prennent un temps quadratique ou pire, et gardent le verrou global de Python
pendant tout ce temps. Un fichier poussé dans un dépôt collecté, ou une page lue derrière
une URL, gelait ainsi tout le serveur (tickets e4b892f0 et 046c2bf1, epic sécurité
2008f734).

Ici, l'expression est compilée par RE2 (`google-re2`, déjà utilisé par les règles de
tags, ticket a25d5ee4) : moteur sans retour arrière, temps linéaire garanti, quelle que
soit l'entrée. Ce que RE2 ne sait pas faire (regard avant ou arrière, référence arrière)
est refusé à la compilation : l'expression doit être écrite autrement. `\\s`, `\\w` et `\\d`
ne lisent que l'ASCII, comme `re.ASCII` ; avec `text_classes`, ils lisent tout Unicode,
comme `re` sur du texte (ticket 4c75c5fa).

À utiliser pour toute expression appliquée à un contenu qu'Ossie ne maîtrise pas. Le test
`tests/test_source_expressions.py` refuse, dans les lecteurs de sources, toute
expression `re` qui n'est pas inscrite avec sa raison.
"""

from __future__ import annotations

from typing import Any

import re2  # type: ignore[import-untyped]

# Ce que `\s`, `\w` et `\d` lisent dans `re` sur du texte : tout Unicode (espace insécable,
# lettres accentuées, chiffres d'autres écritures). Écrit ici pour RE2, entre crochets.
_TEXT_CLASSES = {
    "s": (
        r"\t-\r\x1c- \x{85}\x{a0}\x{1680}\x{2000}-\x{200a}"
        r"\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}"
    ),
    "w": r"\p{L}\p{N}_",
    "d": r"\p{Nd}",
}


def compile(
    pattern: str,
    *,
    ignore_case: bool = False,
    dot_all: bool = False,
    multi_line: bool = False,
    text_classes: bool = False,
) -> Any:
    """L'expression compilée par RE2 ; elle a les méthodes de `re.Pattern` (`search`,
    `match`, `fullmatch`, `findall`, `finditer`, `sub`, `split`). `dot_all` : `.` lit
    aussi le saut de ligne (`re.S`) ; `ignore_case` : sans la casse (`re.I`) ; `multi_line` :
    `^` et `$` lisent aussi le début et la fin de chaque ligne (`re.M`). Une
    expression hors de la syntaxe RE2 lève `re2.error` à l'import du module qui la
    déclare : l'erreur se voit tout de suite.

    `text_classes` : `\\s`, `\\w` et `\\d` lisent tout Unicode, comme `re` sur du texte ; à
    demander pour une expression qui vient de `re` et dont le résultat doit rester le même
    (voir `with_text_classes`).

    Deux écarts avec `re` restent, quelle que soit l'option : sans `multi_line`, `$` ne lit
    que la fin du texte (pas l'endroit qui précède un saut de ligne final) ; sans la casse,
    `i` ne lit ni le i sans point (U+0131) ni le I pointé (U+0130)."""
    options = re2.Options()
    # Une expression refusée lève une exception ; rien n'est écrit sur la sortie d'erreur.
    options.log_errors = False
    options.case_sensitive = not ignore_case
    options.dot_nl = dot_all
    if text_classes:
        pattern = with_text_classes(pattern)
    return re2.compile(f"(?m){pattern}" if multi_line else pattern, options)


def with_text_classes(pattern: str) -> str:
    """`pattern` où `\\s`, `\\w` et `\\d` sont remplacés par ce qu'ils lisent dans `re` sur
    du texte, entre crochets comme en dehors ; `\\S`, `\\W` et `\\D` aussi, en dehors des
    crochets seulement. `\\b` et `\\B` sont refusés : RE2 n'y lit que l'ASCII, et la limite
    d'un mot accentué doit être écrite avec le caractère voisin (`(?:^|[^\\w])`)."""
    out: list[str] = []
    in_class = False
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\" and index + 1 < len(pattern):
            code = pattern[index + 1]
            index += 2
            if code.lower() in _TEXT_CLASSES:
                body = _TEXT_CLASSES[code.lower()]
                if code.islower():
                    out.append(body if in_class else f"[{body}]")
                elif in_class:
                    raise ValueError(
                        f"\\{code} entre crochets ne s'écrit pas pour RE2 : {pattern!r}"
                    )
                else:
                    out.append(f"[^{body}]")
            elif code in "bB" and not in_class:
                raise ValueError(f"\\{code} ne lit que l'ASCII dans RE2 : {pattern!r}")
            else:
                out.append(char + code)
            continue
        if char == "[" and not in_class:
            in_class = True
            out.append(char)
            index += 1
            # Un `]` placé en tête des crochets (après `^`) est un caractère, pas la fin.
            for head in ("^", "]"):
                if pattern.startswith(head, index):
                    out.append(head)
                    index += 1
            continue
        if char == "]" and in_class:
            in_class = False
        out.append(char)
        index += 1
    return "".join(out)


def escape(text: str) -> str:
    """`text` écrit pour être lu tel quel dans une expression RE2 (comme `re.escape`)."""
    return str(re2.escape(text))
