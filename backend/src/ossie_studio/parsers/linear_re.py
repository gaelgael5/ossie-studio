"""Expressions régulières en temps linéaire pour lire un fichier collecté (faille H6,
ticket e4b892f0).

Un fichier collecté est écrit par n'importe qui peut pousser dans un dépôt suivi. Le
moteur `re` de Python revient en arrière : un motif comme `^#\\s+(.+?)\\s*$` (groupe
paresseux suivi d'espaces jusqu'à la fin de ligne), `<summary>(.*?)</summary>` ou
`<Project\\b[^>]*?\\bSdk=` prend un temps quadratique sur une ligne piégée, et garde le
verrou global de Python pendant tout ce temps : un fil ne protège pas le serveur.

RE2 garantit un temps linéaire, et lit la même syntaxe sauf les assertions avant ou
arrière et les références arrière, qu'il refuse à la compilation (donc au chargement du
module, jamais en pleine collecte). Différence à connaître : `\\s`, `\\w` et `\\b` sont
ASCII. Les options de `re` (IGNORECASE, MULTILINE, DOTALL) passent en drapeaux en ligne.
"""

from __future__ import annotations

import re
from typing import Any

import re2  # type: ignore[import-untyped]

_INLINE = ((re.IGNORECASE, "i"), (re.MULTILINE, "m"), (re.DOTALL, "s"))


def compile(pattern: str, flags: int = 0) -> Any:
    """Le motif compilé par RE2 (même interface que `re.Pattern` pour `search`, `match`,
    `fullmatch`, `findall`, `finditer`, `sub`, `split`). `flags` : combinaison de
    `re.IGNORECASE`, `re.MULTILINE`, `re.DOTALL` ; toute autre option est refusée."""
    unknown = flags & ~(re.IGNORECASE | re.MULTILINE | re.DOTALL)
    if unknown:
        raise ValueError(f"option non prise en charge par RE2 : {unknown}")
    inline = "".join(letter for flag, letter in _INLINE if flags & flag)
    return re2.compile(f"(?{inline}){pattern}" if inline else pattern)
