"""Les cultures d'un modèle ArchiMate (epic 2c9c3656, ticket cde9907e).

Gael, 15/12/2026 : un modèle choisit ses cultures parmi celles que gère l'application ;
chaque élément et chaque relation du modèle peut y recevoir un libellé par culture, et le
modèle a une culture affichée : le dessin et l'export montrent alors ces libellés. Ces
libellés vivent **dans le fichier du modèle seulement** : l'objet et la relation de la
cartographie ne changent pas, et un autre modèle qui montre le même objet ne les voit pas.

Les trois clés sont celles du contrat de `urban-archimate` (0.13.0, ticket 131fe275 du
composant), qui dessine, enregistre et exporte lui-même dans la culture affichée :

    cultures: [en-GB, de]
    culture_affichee: en-GB
    libelles:
      en-GB: {APP-LIBRAIRIE: Online bookshop}

Ossie les lit et les écrit sans les interpréter, sauf pour ses propres exports (Mermaid,
PlantUML), faits ici sans le composant, et pour le ménage à l'écriture : les règles sont
celles de `savedCultureKeys` du composant, pour qu'un modèle écrit par un autre chemin
(outils MCP, compagnon) ressemble à celui qu'il enregistre.

Sans culture, aucune de ces clés n'est écrite : le fichier reste identique à l'octet près.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.model import CartoObject

if TYPE_CHECKING:
    from ossie_studio.cartographie.diagram import Diagram

CULTURES_KEY = "cultures"
SHOWN_KEY = "culture_affichee"
LABELS_KEY = "libelles"
KEYS = (CULTURES_KEY, SHOWN_KEY, LABELS_KEY)


def parse(data: dict[str, Any]) -> tuple[list[str], str, dict[str, dict[str, str]]]:
    """Les cultures, la culture affichée et les libellés (par culture, puis par clé) d'un
    document déjà contrôlé par le schéma du composant."""
    labels = data.get(LABELS_KEY) or {}
    return (
        list(data.get(CULTURES_KEY) or []),
        str(data.get(SHOWN_KEY) or ""),
        {culture: dict(by_key) for culture, by_key in labels.items()},
    )


def document(diagram: Diagram) -> dict[str, Any]:
    """Les clés à écrire : aucune pour un modèle sans culture (fichier inchangé)."""
    doc: dict[str, Any] = {}
    if diagram.cultures:
        doc[CULTURES_KEY] = list(diagram.cultures)
    if diagram.shown_culture:
        doc[SHOWN_KEY] = diagram.shown_culture
    if diagram.culture_labels:
        doc[LABELS_KEY] = {c: dict(by_key) for c, by_key in diagram.culture_labels.items()}
    return doc


def carried(data: Any) -> bool:
    """Vrai : le document porte ses cultures (même vides)."""
    return isinstance(data, dict) and any(key in data for key in KEYS)


def with_cultures_of(diagram: Diagram, stored: Diagram) -> Diagram:
    """`diagram` avec les cultures de `stored` (le modèle déjà écrit)."""
    return replace(
        diagram,
        cultures=stored.cultures,
        shown_culture=stored.shown_culture,
        culture_labels=stored.culture_labels,
    )


def cleaned(diagram: Diagram) -> Diagram:
    """Le modèle sans libellé orphelin, avant toute écriture, selon les règles du composant :
    une culture retirée emporte ses libellés, un élément ou une relation retiré du modèle
    aussi, une culture affichée qui n'est plus du modèle est retirée (l'affichage revient à
    l'origine), et un libellé vide n'en est pas un. Fait à chaque écriture et non laissé au
    composant seul : un retrait par un autre chemin (élément disparu retiré, outil MCP)
    laisserait sinon des libellés que rien ne montre."""
    retained = set(diagram.elements) | set(diagram.relationships)
    labels: dict[str, dict[str, str]] = {}
    # Dans l'ordre des cultures, clés triées : l'écriture du composant (`savedCultureKeys`),
    # pour qu'enregistrer depuis l'écran ou par un autre chemin donne le même fichier.
    for culture in diagram.cultures:
        by_key = diagram.culture_labels.get(culture, {})
        texts = {key: by_key[key] for key in sorted(by_key) if key in retained and by_key[key]}
        if texts:
            labels[culture] = texts
    shown = diagram.shown_culture if diagram.shown_culture in diagram.cultures else ""
    return replace(diagram, shown_culture=shown, culture_labels=labels)


def shown_objects(diagram: Diagram, objects: dict[str, CartoObject]) -> dict[str, CartoObject]:
    """Les objets d'un export Mermaid ou PlantUML, nommés dans la culture affichée.

    Ticket cde9907e : l'export suit la culture affichée, sans la marque « non traduit » (un
    objet sans libellé garde son nom d'origine). Le nom de l'objet est remplacé, et seulement
    lui : c'est la règle du composant (`resolveLabels`), où la culture s'applique au nom d'un
    élément, à l'étiquette par défaut d'une relation et aux étiquettes `x-etiquettes` dont la
    valeur est exactement `$.nom` ; les autres étiquettes ne changent jamais. Les exports
    lisent le nom à ces mêmes places (`labels.relation_label_texts`)."""
    shown = diagram.shown_culture
    if not shown or shown not in diagram.cultures:
        return objects
    by_key = diagram.culture_labels.get(shown, {})
    return {
        key: replace(obj, name=by_key[key]) if by_key.get(key) else obj
        for key, obj in objects.items()
    }
