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
ne lisent que l'ASCII, comme `re.ASCII`.

À utiliser pour toute expression appliquée à un contenu qu'Ossie ne maîtrise pas.
"""

from __future__ import annotations

from typing import Any

import re2  # type: ignore[import-untyped]


def compile(
    pattern: str, *, ignore_case: bool = False, dot_all: bool = False, multi_line: bool = False
) -> Any:
    """L'expression compilée par RE2 ; elle a les méthodes de `re.Pattern` (`search`,
    `match`, `fullmatch`, `findall`, `finditer`, `sub`, `split`). `dot_all` : `.` lit
    aussi le saut de ligne (`re.S`) ; `ignore_case` : sans la casse (`re.I`) ; `multi_line` :
    `^` et `$` lisent aussi le début et la fin de chaque ligne (`re.M`). Une
    expression hors de la syntaxe RE2 lève `re2.error` à l'import du module qui la
    déclare : l'erreur se voit tout de suite."""
    options = re2.Options()
    # Une expression refusée lève une exception ; rien n'est écrit sur la sortie d'erreur.
    options.log_errors = False
    options.case_sensitive = not ignore_case
    options.dot_nl = dot_all
    return re2.compile(f"(?m){pattern}" if multi_line else pattern, options)
