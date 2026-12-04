"""Ce que l'écran reçoit du contenu d'un thème (tickets docflow eae7f3df et 5c0bd047, epic
« Thèmes ») : ses références, chacune avec le titre de l'élément, et ses documents locaux.

Deux écrans le montrent, avec la même forme : l'écran d'un thème (`api/themes.py`) et les
répertoires thématiques de l'arborescence Documentation (`api/documentation.py`,
`documentation/virtual.py`). La règle est donc écrite une fois, ici :

- une référence dont l'élément existe porte son titre et ce que son type y ajoute
  (`themes.elements`), `exists` vrai ;
- une **référence cassée** — l'élément a disparu, ou la référence est mal écrite — est
  rendue seule, `exists` faux ;
- une référence vers un élément que la personne **n'a pas le droit de lire** est rendue
  seule, `exists` nul : la cartographie (objets, modèles, séquences, processus, décisions)
  se lit avec `cartographie:read`, un document avec `documentation:read` — comme pour les
  objets cités d'une définition (`api/definitions.py`).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.themes.elements import ElementReader
from ossie_studio.themes.format import (
    DOCUMENTATION,
    REFERENCE_TYPES,
    Reference,
    Theme,
    local_documents,
)


@dataclass(frozen=True)
class Sight:
    """Ce que la personne peut lire des éléments référencés : la cartographie (objets,
    modèles, séquences, processus, décisions) et la Documentation."""

    cartographie: bool = True
    documentation: bool = True

    @classmethod
    def of(cls, capabilities: Collection[str]) -> Sight:
        """D'après les capacités de la personne dans l'espace."""
        return cls("cartographie:read" in capabilities, "documentation:read" in capabilities)

    def sees(self, kind: str) -> bool:
        return self.documentation if kind == DOCUMENTATION else self.cartographie

    @property
    def types(self) -> list[str]:
        """Les types d'éléments qu'elle peut chercher et ajouter, dans l'ordre du format."""
        return [kind for kind in REFERENCE_TYPES if self.sees(kind)]


def shown_element(reader: ElementReader, reference: Reference, sight: Sight) -> dict[str, Any]:
    """Une référence du thème : avec son titre si l'élément existe ; cassée (`exists`
    faux) sinon ; seule (`exists` nul) pour qui ne lit pas l'espace de l'élément."""
    bare: dict[str, Any] = {"type": reference.type, "id": reference.id, "title": ""}
    if reference.type in REFERENCE_TYPES and not sight.sees(reference.type):
        return {**bare, "exists": None}
    element = reader.element(reference)
    if element is None:
        return {**bare, "exists": False}
    return {**element.payload(), "exists": True}


def theme_content(
    root: Path, theme: Theme, sight: Sight, reader: ElementReader | None = None
) -> dict[str, Any]:
    """Le contenu d'un thème : `elements`, ses références dans l'ordre du format, et
    `documents`, ses documents locaux (slug dans le thème, titre, fichier). `reader` : le
    lecteur à partager quand on lit plusieurs thèmes d'une même copie de travail."""
    reader = reader or ElementReader(root)
    return {
        "elements": [shown_element(reader, r, sight) for r in theme.references],
        "documents": [
            {"slug": d.id, "title": d.title, "path": d.file}
            for d in local_documents(root, theme.slug)
        ],
    }
