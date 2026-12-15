"""La forme de comparaison d'un terme du glossaire, sans dépendance : `format` la reprend,
et les modules qu'il importe (`domain`) s'en servent sans boucle d'import."""

from __future__ import annotations

import unicodedata


def fold(text: str) -> str:
    """La forme de comparaison d'un terme : sans casse ni accents, apostrophes
    typographiques et espaces unifiés (« Client  ACTIF » = « client actif »)."""
    decomposed = unicodedata.normalize("NFKD", text)
    bare = "".join(c for c in decomposed if not unicodedata.combining(c))
    bare = bare.replace("\u2019", "'").replace("\u2018", "'")
    return " ".join(bare.casefold().split())
