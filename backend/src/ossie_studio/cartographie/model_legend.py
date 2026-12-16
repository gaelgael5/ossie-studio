"""La légende d'un modèle ArchiMate (epic 4ce37664, ticket 87a8eec1).

Gael, 16/12/2026 : une légende propre à chaque modèle, des items (un libellé, une couleur)
qu'on coche sur les objets ; l'objet marqué porte une pastille de la couleur de l'item, et
un cartouche « Légende » peut être montré sur le dessin.

Le composant `urban-archimate` (0.17.0) porte tout : il dessine pastilles et cartouche, et
enregistre la légende sous ces formes :

    legende:                      # dans le modèle, après les cultures
      items:
        - {id: a, libelle: Groupe applicatif, couleur: '#2e7d32'}
      elements:                   # par clé d'élément, les ids de ses items
        APP-LIBRAIRIE: [a]

plus `generique.legende` sur un élément générique (il n'a pas de clé) et, dans le
graphique, `vues.<vue>.legende: {x, y}` pour la place du cartouche d'une vue.

Ossie ne lit pas ces clés pour lui-même (ni indexation, ni export Mermaid ou PlantUML, qui
n'en portent aucune trace selon le contrat du composant) : il les garde. Sans cela, le
modèle relu par le serveur et réécrit (`Diagram.document`) les perdait à chaque
« Enregistrer ». Le ménage à l'écriture reprend les règles du composant (`savedLegend`),
pour qu'un modèle réécrit par un autre chemin (outil MCP, retrait des disparus) ne garde
pas de marquage que rien ne montre.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.errors import Problem

if TYPE_CHECKING:
    from ossie_studio.cartographie.diagram import Diagram, Node, View

KEY = "legende"


def parse(data: dict[str, Any]) -> dict[str, Any] | None:
    """La légende telle qu'écrite, d'un document déjà contrôlé par le schéma du composant."""
    legend = data.get(KEY)
    if not isinstance(legend, dict):
        return None
    out: dict[str, Any] = {"items": [dict(item) for item in legend.get("items") or []]}
    if legend.get("elements"):
        out["elements"] = {key: list(ids) for key, ids in legend["elements"].items()}
    return out


def document(diagram: Diagram) -> dict[str, Any]:
    """La clé à écrire : aucune pour un modèle sans légende (fichier inchangé)."""
    if not diagram.legend:
        return {}
    return {KEY: diagram.legend}


def carried(data: Any) -> bool:
    """Vrai : le document porte sa légende."""
    return isinstance(data, dict) and KEY in data


def with_legend_of(diagram: Diagram, stored: Diagram) -> Diagram:
    """`diagram` avec la légende de `stored` (le modèle déjà écrit)."""
    return replace(diagram, legend=stored.legend)


def item_ids(diagram: Diagram) -> list[str]:
    return [str(item.get("id")) for item in (diagram.legend or {}).get("items") or []]


def problems(diagram: Diagram, path: str) -> list[Problem]:
    """Deux items de même id : le composant refuse alors d'ouvrir le modèle (contrôle 7 du
    contrat, `legende-item-en-double`). Refusé à l'écriture, quel que soit l'appelant, plutôt
    que d'écrire un modèle qui ne s'ouvrirait plus."""
    seen: set[str] = set()
    out: list[Problem] = []
    for i, item_id in enumerate(item_ids(diagram)):
        if item_id in seen:
            out.append(
                Problem(path, "model_legend_item_duplicate", item_id, field=f"{KEY}.items[{i}]")
            )
        seen.add(item_id)
    return out


def cleaned(diagram: Diagram) -> Diagram:
    """Le modèle sans marquage orphelin, avant toute écriture, selon les règles du composant :
    un marquage vers une clé qui n'est pas un élément retenu (relation, élément retiré) ou
    vers un item absent est retiré, un élément sans item n'est pas écrit, les clés sont
    triées et les ids suivent l'ordre des items. Sans item, aucune légende n'est écrite et
    les éléments génériques perdent leurs marques."""
    ids = item_ids(diagram)
    known = set(ids)

    def ordered(marks: list[str] | tuple[str, ...]) -> tuple[str, ...]:
        return tuple(i for i in ids if i in marks)

    views = [_clean_view(view, ordered) for view in diagram.views]
    if not ids:
        return replace(diagram, legend=None, views=views)
    retained = set(diagram.elements)
    raw = (diagram.legend or {}).get("elements") or {}
    elements = {
        key: list(ordered(raw[key]))
        for key in sorted(raw)
        if key in retained and any(i in known for i in raw[key])
    }
    legend: dict[str, Any] = {"items": [dict(item) for item in diagram.legend["items"]]}  # type: ignore[index]
    if elements:
        legend["elements"] = elements
    return replace(diagram, legend=legend, views=views)


def _clean_view(view: View, ordered: Any) -> View:
    def clean(node: Node) -> Node:
        children = [clean(child) for child in node.children]
        generic = node.generic
        if generic is not None and generic.legend:
            generic = replace(generic, legend=ordered(generic.legend))
        return replace(node, children=children, generic=generic)

    return replace(view, nodes=[clean(node) for node in view.nodes])
