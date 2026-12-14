"""Explorateur raw : diagramme de classes d'un objet et de son voisinage (ticket docflow
3e4c5040, epic dfd37035 « Diagrammes de classes et de datasets »).

Le diagramme est **généré à la demande depuis l'index raw**, jamais écrit par un parseur
(`parsers/base.py` : un plugin n'écrit que du raw et ne lit pas la sortie d'un autre) ni
stocké. Il reprend le graphe des références de la vue graphe (`explorer_graph.py` : mêmes
voisins, même profondeur de 1 à 3, même plafond de 40 objets, mêmes droits) et l'écrit en
`classDiagram` Mermaid, que le composant `<urban-class>` dessine en lecture seule :

- un objet = une classe **par référence** (décision de Gael du 5 décembre 2026) : le texte
  ne déclare que la classe ; l'annexe la marque `contenu: reference`, avec la référence de
  l'objet (`reference: {cle: "<source>/<fichier>", type: "raw", nom}`), et le composant
  demande ses propriétés au délégué `schemaResolver`, qui rend le schéma de l'objet
  (`resolver_schema`). Son identifiant est un nom Mermaid sûr tiré de son titre ; le titre
  reste le libellé affiché ;
- une référence = une relation : l'héritage (`inherits` dans l'index) en `Base <|-- Fille`,
  toute autre référence (champ, liste, dictionnaire, clé étrangère déclarée ou virtuelle) en
  association `Origine --> "cardinalité" Cible : champ`, la cardinalité étant celle que
  l'index a lue dans le schéma (`1`, `0..1`, `1..*`, `*` pour un tableau) ;
- un type externe non collecté = une classe vide marquée `<<external>>`, sans référence
  (il n'y a pas d'objet à lire).

Mise en page (ticket d3011223, décision de Gael du 11 décembre 2026 dans 27b4eb50) : elle
n'est pas rangée dans raw, elle est rejouée sur le diagramme recalculé. Chaque boîte a une
clé stable d'une collecte à l'autre (`DiagramClass.place`, l'identifiant de son nœud dans le
graphe) ; `ClassDiagram.extend(positions)` rejoue des positions rangées par clé,
`ClassDiagram.positions(extend)` les relit dans l'annexe rendue par le composant, comme
`domains/diagram.py` le fait pour un domaine. Le rangement lui-même attend la réponse de
Gael (il s'oppose à la Règle — le travail vit dans Git, l'application est jetable,
docflow ossie-studio, Documentation) : aujourd'hui la route ne passe aucune position.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ossie_studio.diagram_text import EXTEND_VERSION, INDENT, box_id, box_label, position_of
from ossie_studio.sources.explorer_detail import REF_INHERITS

CLASS_HEADER = "classDiagram"
EXTERNAL_ANNOTATION = "external"
# Annexe du composant : la boîte tire son contenu de l'objet référencé.
CONTENT_REFERENCE = "reference"
# Type de l'objet référencé (`reference.type`) : un objet raw collecté.
REFERENCE_RAW = "raw"

# Cardinalité de l'index (`SchemaRef.cardinality`) → écriture UML ; la fiche : « tableau →
# "*" ».
_CARDINALITY = {"1": "1", "0..1": "0..1", "1..N": "1..*", "0..N": "*"}

# Mots que la grammaire `classDiagram` de Mermaid ne lit pas comme un nom de classe.
# Vérifié contre Mermaid 11.17.2 ; comparés sans casse, par prudence.
_RESERVED_CLASSES = frozenset(
    (
        "classdiagram class namespace note link style click callback href call cssclass "
        "classdef direction o _self _blank _parent _top"
    ).split()
)
_NOT_NAME_CHAR = re.compile(r"[^\w.\-]+")
# Ce que le composant sait afficher d'une propriété (`type`, `format` du JSON Schema).
_JSON_TYPES = frozenset(("string", "integer", "number", "boolean", "array", "object"))


@dataclass(frozen=True)
class DiagramClass:
    """Une classe du diagramme et l'objet raw qu'elle montre (`external` : un type non
    collecté, sans objet à ouvrir)."""

    id: str  # nom Mermaid de la classe : l'identifiant de la boîte dans le composant
    slug: str
    file: str
    title: str
    external: bool
    folder: str = ""  # dossier de l'objet dans l'arbre de l'explorateur (selon le mode)
    # Clé de rangement de sa position (ticket d3011223) : l'identifiant de son nœud dans le
    # graphe des références, `<source>/<fichier>` (ou `<source>/ext:<nom>` pour un type
    # externe). Stable d'une collecte à l'autre, contrairement à `id`, tiré du titre.
    place: str = ""

    @property
    def key(self) -> str:
        """La clé de l'objet dans la référence de la boîte (`reference.cle`) : sa source et
        son fichier, qui le désignent dans tout l'espace."""
        return f"{self.slug}/{self.file}"


@dataclass(frozen=True)
class ClassDiagram:
    mermaid: str
    center: str  # identifiant de la classe de l'objet ouvert
    depth: int
    truncated: bool  # plafond du graphe atteint : l'écran propose de filtrer
    classes: tuple[DiagramClass, ...]

    def extend(self, positions: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """L'annexe à donner au composant avec le texte : chaque classe collectée tire son
        contenu de l'objet qu'elle référence, et porte la position rangée sous sa clé
        (`place`) s'il y en a une. C'est le rejeu décidé par Gael le 11 décembre 2026
        (ticket 27b4eb50, réalisation d3011223) : une boîte connue reprend sa place, une
        boîte nouvelle n'a pas de position et le composant la place sans chevaucher les
        autres (contrat, `annexe.positions`), une position dont l'objet n'est plus dans le
        diagramme n'y est pas. Sans positions, aucune : le composant place tout."""
        found = positions or {}
        items: dict[str, Any] = {}
        for c in self.classes:
            entry: dict[str, Any] = {}
            if not c.external:
                entry["contenu"] = CONTENT_REFERENCE
                entry["reference"] = {"cle": c.key, "type": REFERENCE_RAW, "nom": c.title}
            position = position_of(found.get(c.place)) if c.place else None
            if position is not None:
                entry["position"] = position
            if entry:
                items[c.id] = entry
        return {"version": EXTEND_VERSION, "items": items}

    def positions(self, extend: Any) -> dict[str, dict[str, float | int]]:
        """Les positions à ranger, par clé de boîte (`place`), d'après l'annexe rendue par
        le composant. Tout le reste de l'annexe est ignoré : seule la mise en page se
        garde, le contenu des boîtes vient toujours de raw."""
        items = extend.get("items") if isinstance(extend, Mapping) else None
        if not isinstance(items, Mapping):
            return {}
        out: dict[str, dict[str, float | int]] = {}
        for c in self.classes:
            entry = items.get(c.id)
            position = position_of(entry.get("position")) if isinstance(entry, Mapping) else None
            if position is not None and c.place:
                out[c.place] = position
        return out

    def payload(self, positions: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return {
            "mermaid": self.mermaid,
            "extend": self.extend(positions),
            "center": self.center,
            "depth": self.depth,
            "truncated": self.truncated,
            "classes": [
                {
                    "id": c.id,
                    "slug": c.slug,
                    "file": c.file,
                    "title": c.title,
                    "external": c.external,
                    "folder": c.folder,
                    # Clé sous laquelle se range la place de cette boîte (d3011223).
                    "place": c.place,
                }
                for c in self.classes
            ],
        }


def member_name(name: str) -> str:
    """Le libellé d'une relation (le champ dont elle part) en un seul mot : lettres,
    chiffres, `_`, `.`, `-` ; le reste devient `_`."""
    return _NOT_NAME_CHAR.sub("_", name) or "_"


def _property(prop: Mapping[str, Any]) -> dict[str, str]:
    """Ce que le composant lit d'une propriété : son `type` JSON Schema (le premier qui
    n'est pas `null` d'une liste : `["boolean", "null"]` est un booléen) et son `format`.
    Une propriété qui pointe vers un autre objet (`$ref`) est un objet. Le reste (type non
    résolu, énumération…) n'a pas de type : le composant affiche alors le sien."""
    if "$ref" in prop:
        return {"type": "object"}
    out: dict[str, str] = {}
    kind = prop.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    if isinstance(kind, str) and kind in _JSON_TYPES:
        out["type"] = kind
    fmt = prop.get("format")
    if isinstance(fmt, str) and fmt:
        out["format"] = fmt
    return out


def resolver_schema(schema: Mapping[str, Any] | None, title: str) -> dict[str, Any]:
    """Le JSON Schema que le délégué `schemaResolver` rend pour une classe : le titre de
    l'objet (libellé de la boîte) et ses propriétés, dans l'ordre du raw. Un schéma
    illisible (`None`) donne une boîte sans attribut, sans erreur."""
    props = schema.get("properties") if schema is not None else None
    properties: dict[str, Any] = {}
    for name, prop in props.items() if isinstance(props, Mapping) else []:
        if isinstance(prop, Mapping):
            properties[str(name)] = _property(prop)
    return {"title": title, "type": "object", "properties": properties}


def _class(head: str, external: bool) -> list[str]:
    if not external:
        return [f"{INDENT}class {head}"]
    return [
        f"{INDENT}class {head} {{",
        f"{INDENT}{INDENT}<<{EXTERNAL_ANNOTATION}>>",
        f"{INDENT}}}",
    ]


def _relation(edge: Mapping[str, Any], ids: Mapping[str, str]) -> str | None:
    source, target = ids.get(str(edge.get("from"))), ids.get(str(edge.get("to")))
    if source is None or target is None:
        return None
    if edge.get("kind") == REF_INHERITS:
        return f"{INDENT}{target} <|-- {source}"
    cardinality = _CARDINALITY.get(str(edge.get("cardinality") or ""))
    arrow = f'--> "{cardinality}"' if cardinality else "-->"
    label = member_name(str(edge.get("field") or ""))
    return f"{INDENT}{source} {arrow} {target} : {label}"


def class_diagram(graph: Mapping[str, Any]) -> ClassDiagram:
    """Le diagramme de classes d'un graphe de références (`ReferenceGraph.build`)."""
    ids: dict[str, str] = {}
    taken: set[str] = set()
    classes: list[DiagramClass] = []
    lines = [CLASS_HEADER]
    for node in graph.get("nodes") or []:
        node_id, title = str(node["id"]), str(node.get("title") or "")
        external = bool(node.get("external"))
        class_id = box_id(title, taken, _RESERVED_CLASSES, "C")
        ids[node_id] = class_id
        classes.append(
            DiagramClass(class_id, str(node.get("slug") or ""), str(node.get("file") or ""),
                         title, external, str(node.get("folder") or ""), node_id)
        )  # fmt: skip
        lines += _class(box_label(class_id, title), external)
    for edge in graph.get("edges") or []:
        line = _relation(edge, ids)
        if line is not None:
            lines.append(line)
    return ClassDiagram(
        mermaid="\n".join(lines) + "\n",
        center=ids.get(str(graph.get("center")), ""),
        depth=int(graph.get("depth") or 1),
        truncated=bool(graph.get("truncated")),
        classes=tuple(classes),
    )
