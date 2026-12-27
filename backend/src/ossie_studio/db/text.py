"""Ce que PostgreSQL refuse dans un texte, dit une seule fois (ticket bdc43b2a).

Deux choses, dans une colonne `text` comme dans une valeur `jsonb`, clés comprises :

- le caractère nul (U+0000) ;
- un demi-caractère UTF-16 (« substitut », U+D800 à U+DFFF), qui n'a pas d'écriture en
  UTF-8. Python en garde dans ses textes quand il lit un nom de fichier ou un octet qui
  n'est pas de l'UTF-8 (`surrogateescape`), ou l'échappement d'un demi-caractère dans un
  JSON.

Un seul texte de ce genre fait refuser toute la requête qui le porte, donc tout un lot
d'écritures. Les gardes « par fichier » entourent un calcul ; elles ne voient pas ce
refus, qui arrive à l'écriture. Tout ce qui range en base un texte venu d'un dépôt ou
d'un appelant passe donc par ici, au lieu de redire la règle à sa façon :

- `is_storable` : la base peut ranger ce texte tel quel (un nom de fichier à écarter
  avant tout calcul, par exemple) ;
- `storable_text` : le même texte, ce que la base refuse remplacé ;
- `is_storable_json`, `storable_json` : pareil pour une valeur JSON, clés comprises.

Remplacé par U+FFFD (« caractère de remplacement »), jamais retiré : retirer un
caractère recolle ce qui l'entourait en un autre mot, que rien n'a contrôlé, et fait
se confondre deux clés ou deux noms proches ; le remplacement laisse aussi une trace
visible. Deux demi-caractères qui se suivent dans l'ordre forment un vrai caractère
(l'échappement JSON d'un émoji, lu moitié par moitié) : il est recomposé, comme
PostgreSQL le fait en lisant un `jsonb`.

Ce filtre ne dit rien des autres refus d'une valeur `jsonb` (nombre non fini, valeur
qui ne se sérialise pas) : ils ne tiennent pas à un texte.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REPLACEMENT = "\ufffd"

_REFUSED = re.compile("[\x00\ud800-\udfff]")


def is_storable(text: str) -> bool:
    """PostgreSQL peut ranger ce texte tel quel."""
    return _REFUSED.search(text) is None


def storable_text(text: str) -> str:
    """Le texte tel que PostgreSQL peut le ranger ; le même objet s'il n'y a rien à
    remplacer."""
    if is_storable(text):
        return text
    # L'aller-retour par UTF-16 recompose les paires et remplace les demi-caractères
    # isolés ; le caractère nul, qui est de l'UTF-16 valide, est remplacé ensuite.
    paired = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return paired.replace("\x00", REPLACEMENT)


def is_storable_json(value: Any) -> bool:
    """Aucun texte de la valeur JSON, clé ou valeur, n'est refusé par PostgreSQL."""
    if isinstance(value, str):
        return is_storable(value)
    if isinstance(value, Mapping):
        return all(
            (not isinstance(k, str) or is_storable(k)) and is_storable_json(v)
            for k, v in value.items()
        )
    if isinstance(value, list | tuple):
        return all(is_storable_json(v) for v in value)
    return True


def storable_json(value: Any) -> Any:
    """La valeur JSON telle que PostgreSQL peut la ranger : `storable_text` sur chaque
    texte, clés comprises ; le même objet s'il n'y a rien à remplacer. Deux clés
    devenues identiques n'en font plus qu'une (la dernière)."""
    return value if is_storable_json(value) else _replaced(value)


def _replaced(value: Any) -> Any:
    if isinstance(value, str):
        return storable_text(value)
    if isinstance(value, Mapping):
        return {
            storable_text(k) if isinstance(k, str) else k: _replaced(v) for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_replaced(v) for v in value]
    return value
