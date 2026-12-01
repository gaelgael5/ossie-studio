"""L'aide d'une propriété (epic « Property grid - Aide sur une propriété », ticket
77e13556).

Gael (01/12/2026) : l'aide est le mot-clé standard `description` du JSON Schema de la
propriété — pas le fichier d'extension —, pour que le schéma reste standard et que les
agents la lisent d'office ; texte court, 300 caractères au plus, sans mise en forme.
Elle se saisit dans l'Inspecteur de propriété commun (types de la cartographie, modèles
des référentiels), dans l'éditeur visuel ou dans le YAML : la même clé partout.

Le refus est nommé, avant toute écriture. Comme pour les contrôles
(`property_controls`), seul ce que l'enregistrement change est vérifié : une aide plus
longue écrite avant cette règle reste lisible tant qu'on n'y touche pas.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ossie_studio.errors import ApiError

HELP_KEY = "description"
HELP_MAX = 300


def check_help(
    properties: Mapping[str, Any],
    before_properties: Mapping[str, Any] | None = None,
) -> None:
    """Refuse une aide de plus de 300 caractères sur une propriété dont l'aide change.
    `before_properties` : les propriétés d'avant, sous leurs noms d'après."""
    for name, schema in properties.items():
        if not isinstance(schema, Mapping):
            continue
        text = schema.get(HELP_KEY)
        if not isinstance(text, str) or len(text) <= HELP_MAX:
            continue
        old = before_properties.get(name) if before_properties is not None else None
        if isinstance(old, Mapping) and old.get(HELP_KEY) == text:
            continue
        raise ApiError("property_help_too_long", property=name, max=HELP_MAX)
