"""Comparaison plein texte de la recherche de l'explorateur raw.

Gael (02/12/2026) : « quand on intègre des contrats via git, quand je fais des
recherches sur des mots clés rien ne ressort ». Un nom de contrat d'origine s'écrit
`openapi_acme_bookshop_reviews_v0.3`, son titre « Acme bookshop reader feedback
API » : on doit le retrouver en tapant « acme reviews » comme « Acme Bookshop ».

Règle : chaque mot tapé doit apparaître, dans n'importe lequel des champs, sans
tenir compte de la casse ni des accents. Les mots sont cherchés comme sous-chaînes
(« revi » trouve « reviews ») : les noms techniques collent leurs mots par des `_`,
des `-` ou des `.`, et un découpage en mots entiers les rendrait introuvables.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable


def fold(text: str) -> str:
    """Sans casse ni accents : « Équipe » et « equipe » se valent."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def query_words(text: str) -> list[str]:
    return fold(text).split()


def text_matches(words: list[str], fields: Iterable[str]) -> bool:
    """Vrai si chaque mot apparaît dans au moins un champ. Aucun mot : vrai."""
    if not words:
        return True
    haystack = "\n".join(fold(f) for f in fields if f)
    return all(word in haystack for word in words)
