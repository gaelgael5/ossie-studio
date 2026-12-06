"""Le registre des types de diagramme, pour les droits par genre (ticket 6aee9bd6).

Gael (06/12/2026) : des droits ajouter / modifier / supprimer sur « chaque type de
diagramme ». Le genre `diagramme` est typé (`diagramme:bpmn`…) et ses lignes, dans la
grille de l'écran des profils, viennent **d'ici** : un type de diagramme ajouté plus tard
s'enregistre ici et apparaît dans la grille sans toucher à l'écran (critère 7), et son
contrôle passe par la même fonction `KindRights.allows`.

Chaque type dit quelle capacité le donnait avant ce ticket (`capability`) : c'est son
repli quand un profil ne le règle pas. Les diagrammes de la cartographie étaient gardés
par `cartographie:write`, le diagramme de classes d'un domaine par `curation:write` ;
garder ces replis est ce qui fait qu'un profil sans réglage se comporte comme avant
(critère 1).
"""

from __future__ import annotations

from dataclasses import dataclass

ARCHIMATE = "archimate"
BPMN = "bpmn"
DMN = "dmn"
SEQUENCE = "sequence"
CLASSES = "classes"


@dataclass(frozen=True)
class DiagramType:
    slug: str
    # Libellé de la ligne dans la grille (écran en français, comme les titres des types
    # de la cartographie que la grille montre déjà tels quels).
    label: str
    # La capacité d'écriture qui gardait ce diagramme avant le réglage par genre.
    capability: str
    # Les actions qui ont un geste pour ce type (les autres cases de la grille sont
    # montrées « sans objet ») : le diagramme de classes est généré depuis le domaine,
    # seule sa mise en page s'écrit.
    actions: tuple[str, ...] = ("create", "update", "delete")


DIAGRAM_TYPES: dict[str, DiagramType] = {
    d.slug: d
    for d in (
        DiagramType(ARCHIMATE, "Modèle ArchiMate", "cartographie:write"),
        DiagramType(BPMN, "Processus BPMN", "cartographie:write"),
        DiagramType(DMN, "Décision DMN", "cartographie:write"),
        DiagramType(SEQUENCE, "Diagramme de séquence", "cartographie:write"),
        DiagramType(
            CLASSES, "Diagramme de classes / datasets", "curation:write", actions=("update",)
        ),
    )
}
