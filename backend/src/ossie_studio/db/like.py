"""Motif `LIKE` / `ILIKE` « contient » pour une saisie libre."""

from __future__ import annotations

# Ticket f1d77c93 : à employer avec `ESCAPE '\'` dans la requête. Sans échappement, `_`
# et `%` saisis valent des jokers et `\` échappe le caractère suivant : `j_dupont` trouvait
# `jxdupont`, `C:\temp` ne trouvait pas `C:\temp`. Même règle que `users.service._like_term`,
# sans son repli des accents (les colonnes cherchées ici ne sont pas repliées).

def like_contains(text: str) -> str:
    """Le motif qui cherche `text` littéralement, n'importe où dans la valeur."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
