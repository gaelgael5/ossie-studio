"""Les éléments d'un modèle disparus de la cartographie (ticket c152f66b).

Un import (ou une suppression) peut retirer un objet qu'un modèle cite encore. Avant ce
ticket, le modèle ne s'ouvrait plus (« carto_model_invalid ») et ne pouvait donc pas être
réparé depuis l'écran ; ouvert avant la suppression, il était refusé à l'enregistrement
par un code (`model_document_missing`) qui ne disait pas quoi faire.

Désormais :
- `vanished` nomme les éléments disparus : clé retenue sans objet (« absent »), et
  relation dont une extrémité a disparu (« extrémité ») — elle tomberait avec lui ;
- l'ouverture (`hydrate`) les transmet au composant sous un document de remplacement,
  pour qu'ils restent visibles à leur place au lieu d'être effacés en silence ;
- `prune_vanished` les retire, à la demande de la personne seulement (bouton « Retirer
  les éléments disparus »). Jamais de remplacement automatique d'une clé par une autre :
  rien ne prouve que `VNT-0007-1` est l'ancien `VNT-0007`.

Les contrôles d'enregistrement (`check_diagram`) ne changent pas : un modèle enregistré ne
cite jamais un document absent.

**Relation aux bouts déplacés** (ticket 976a3dc3) : un import forcé remplace la source ou la
cible d'une relation dessinée sans toucher aux modèles. Gael, 14/12/2026 : « La relation
change, les modèles gardent l'ancien trait et le signalent comme incohérent à l'ouverture,
à corriger à la main. » Elle est traitée comme un disparu de cause « bouts » : le modèle
s'ouvre (avant, `model_relation_end_not_retained` le refusait quand le nouveau bout n'y
était pas), le trait est transmis entre ses anciens nœuds, et le bandeau le nomme. Le
fichier du modèle n'est réécrit que par un enregistrement de la personne."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.model import CartoObject, object_path

if TYPE_CHECKING:
    from ossie_studio.cartographie.diagram import Diagram, Node, View
    from ossie_studio.cartographie.space import Cartographie

# Pourquoi un élément est disparu : son objet n'existe plus, ou (relation) une de ses
# extrémités n'existe plus.
CAUSE_ABSENT = "absent"
CAUSE_END = "extremite"
# La relation existe, mais ses bouts ne sont plus ceux du modèle (ticket 976a3dc3).
CAUSE_ENDS = "bouts"
# Type transmis au composant quand celui de l'objet disparu n'existe plus dans l'espace :
# un type ArchiMate, que la notation dessine sans schéma fourni par l'hôte.
FALLBACK_ELEMENT = "Grouping"
FALLBACK_RELATION = "Association"


@dataclass(frozen=True)
class Vanished:
    key: str
    type: str | None  # déduit du chemin du document ; None s'il n'est pas retrouvé
    relation: bool
    cause: str
    document: str | None  # le chemin cité par le modèle
    # Cause « bouts » : la source et la cible actuelles (`type/CLÉ`), que le bandeau oppose
    # au trait dessiné.
    ends: tuple[str, str] | None = None

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "cle": self.key,
            "type": self.type,
            "relation": self.relation,
            "cause": self.cause,
        }
        if self.ends is not None:
            out["source"], out["cible"] = self.ends
        return out


def _type_of(key: str, documents: Iterable[str]) -> tuple[str | None, str | None]:
    """(type, chemin) du document du modèle qui portait `key` : celui dont le chemin
    est celui qu'aurait l'objet (`objets/<type>/<clé>.yaml`)."""
    for doc in documents:
        parts = doc.split("/")
        if len(parts) >= 2 and object_path(parts[-2], key) == doc:
            return parts[-2], doc
    return None, None


def vanished(diagram: Diagram, space: Cartographie) -> list[Vanished]:
    """Les éléments et relations du modèle disparus de la cartographie, dans l'ordre du
    modèle (éléments d'abord). Vide pour un modèle sain."""
    by_path = space.by_path()
    loaded: dict[str, tuple[str, CartoObject]] = {}
    for doc in diagram.documents:
        obj = by_path.get(doc)
        if obj is not None:
            loaded.setdefault(obj.key, (doc, obj))
    missing_docs = [d for d in diagram.documents if d not in by_path]
    out: list[Vanished] = []
    gone: set[str] = set()
    for keys, relation in ((diagram.elements, False), (diagram.relationships, True)):
        for key in keys:
            if key not in loaded and key not in gone:
                type_slug, cited = _type_of(key, missing_docs)
                out.append(Vanished(key, type_slug, relation, CAUSE_ABSENT, cited))
                gone.add(key)
    moved = _moved_relations(diagram, space, loaded, gone)
    out.extend(moved)
    moved_keys = {v.key for v in moved}
    for key in diagram.relationships:
        if key in gone or key in moved_keys or key not in loaded:
            continue
        path, obj = loaded[key]
        ends = [space.find(obj.source), space.find(obj.target)]
        if any(end is None or end[1].key in gone for end in ends):
            out.append(Vanished(key, obj.type, True, CAUSE_END, path))
            gone.add(key)
        elif any(end[1].key in moved_keys for end in ends if end is not None):
            # Une relation qui cite une relation aux bouts déplacés : une fois celle-ci
            # écartée, le re-contrôle de l'ouverture refuserait la citante (contrôle 2).
            # Elle suit, sans être dite « disparue ».
            out.append(Vanished(key, obj.type, True, CAUSE_ENDS, path))
    return out


def _moved_relations(
    diagram: Diagram,
    space: Cartographie,
    loaded: dict[str, tuple[str, CartoObject]],
    gone: set[str],
) -> list[Vanished]:
    """Les relations retenues dont les bouts actuels ne sont plus ceux du modèle (ticket
    976a3dc3) : un bout que le modèle ne retient pas (le contrôle 2 de `check_diagram`),
    ou un trait qui relie d'autres éléments que la source et la cible actuelles, dans
    l'ordre (`model_connection_relation_ends`). Une relation dont un bout a disparu reste
    de cause « extrémité »."""
    retained = set(diagram.elements) | set(diagram.relationships)
    drawn: dict[str, set[tuple[str, str]]] = {}
    for view in diagram.views:
        elements = _node_elements(view)
        for c in view.connections:
            if c.relationship is not None and c.source in elements and c.target in elements:
                pair = (elements[c.source], elements[c.target])
                drawn.setdefault(c.relationship, set()).add(pair)
    out: list[Vanished] = []
    for key in diagram.relationships:
        if key in gone or key not in loaded:
            continue
        path, obj = loaded[key]
        source, target = space.find(obj.source), space.find(obj.target)
        if source is None or target is None or {source[1].key, target[1].key} & gone:
            continue
        kept = all(
            end[1].key in retained and end[1].key in loaded and loaded[end[1].key][0] == end[0]
            for end in (source, target)
        )
        actual = (source[1].key, target[1].key)
        if not kept or any(pair != actual for pair in drawn.get(key, ())):
            ends = (source[1].ref, target[1].ref)
            out.append(Vanished(key, obj.type, True, CAUSE_ENDS, path, ends))
    return out


def stray_documents(diagram: Diagram, space: Cartographie, gone: list[Vanished]) -> list[str]:
    """Les documents cités par le modèle, absents de la cartographie, qu'aucun élément
    disparu ne réclame : chargés sans clé retenue (ticket 246a3bfb).

    Un tel document était « inutile » (`model_document_unused`, ignoré à l'ouverture)
    avant que son objet ne soit supprimé — ce que rien ne refuse, puisqu'il n'est pas
    retenu. Il est traité comme avant : ni transmis, ni bloquant à l'ouverture, retiré
    au geste « Retirer les éléments disparus ». Pas nommé parmi les disparus : la
    personne ne le voyait pas dans le modèle."""
    by_path = space.by_path()
    claimed = {v.document for v in gone if v.document is not None}
    return [d for d in dict.fromkeys(diagram.documents) if d not in by_path and d not in claimed]


def _prune_nodes(nodes: list[Node], keys: set[str], removed: set[str]) -> list[Node]:
    """Les nœuds sans ceux des éléments retirés ; les enfants d'un nœud retiré
    remontent à sa place (ils restent dans le modèle)."""
    kept: list[Node] = []
    for node in nodes:
        children = _prune_nodes(node.children, keys, removed)
        if node.element is not None and node.element in keys:
            removed.add(node.id)
            kept.extend(children)
        else:
            kept.append(replace(node, children=children))
    return kept


def _prune_view(view: View, keys: set[str]) -> View:
    removed: set[str] = set()
    nodes = _prune_nodes(view.nodes, keys, removed)
    connections = [
        c
        for c in view.connections
        if c.relationship not in keys and c.source not in removed and c.target not in removed
    ]
    return replace(view, nodes=nodes, connections=connections)


def prune_vanished(diagram: Diagram, items: list[Vanished], stray: Iterable[str] = ()) -> Diagram:
    """Le modèle sans les éléments disparus : documents, clés retenues, nœuds et
    connexions des vues ; sans les documents `stray` (`stray_documents`) non plus. Le
    graphique se taille ensuite seul (`Graphic.pruned`)."""
    keys = {v.key for v in items}
    docs = {v.document for v in items if v.document is not None} | set(stray)
    return replace(
        diagram,
        documents=[d for d in diagram.documents if d not in docs],
        elements=[k for k in diagram.elements if k not in keys],
        relationships=[k for k in diagram.relationships if k not in keys],
        views=[_prune_view(view, keys) for view in diagram.views],
    )


def _node_elements(view: View) -> dict[str, str]:
    return {node.id: node.element for _where, node in view.walk() if node.element is not None}


def placeholders(
    diagram: Diagram, items: list[Vanished], known_types: set[str]
) -> tuple[list[dict[str, Any]], set[str]]:
    """Les documents de remplacement transmis au composant, et les relations disparues
    qu'aucune vue ne dessine : celles-là ne peuvent pas lui être transmises (une relation
    sans extrémités est refusée, et ses extrémités ne sont plus connues), elles sont
    seulement nommées dans le bandeau.

    Un remplacement porte la clé et le type ; le nom est celui que l'écran affiche
    (traduit côté écran), la clé en attendant. Une relation prend pour extrémités les
    éléments des nœuds qu'elle relie dans la première vue qui la dessine. Un type qui
    n'existe plus dans l'espace (`known_types`) est remplacé par un type ArchiMate."""
    ends: dict[str, tuple[str, str]] = {}
    for view in diagram.views:
        elements = _node_elements(view)
        for c in view.connections:
            relationship = c.relationship  # None : lien dessiné seulement (ticket 4a43e2d2)
            if relationship is None or relationship in ends:
                continue
            if c.source in elements and c.target in elements:
                ends[relationship] = (elements[c.source], elements[c.target])
    docs: list[dict[str, Any]] = []
    undrawn: set[str] = set()
    for item in items:
        fallback = FALLBACK_RELATION if item.relation else FALLBACK_ELEMENT
        type_slug = item.type if item.type in known_types else fallback
        data: dict[str, Any] = {"cle": item.key, "type": type_slug, "nom": item.key}
        if item.relation:
            if item.key not in ends:
                undrawn.add(item.key)
                continue
            data["source"], data["cible"] = ends[item.key]
        doc: dict[str, Any] = {"data": data}
        if item.document is not None:
            doc["chemin"] = item.document
        docs.append(doc)
    return docs, undrawn
