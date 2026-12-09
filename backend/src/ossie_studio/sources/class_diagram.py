"""Explorateur raw : diagramme de classes d'un objet et de son voisinage (ticket docflow
3e4c5040, epic dfd37035 « Diagrammes de classes et de datasets »).

Le diagramme est **généré à la demande depuis l'index raw**, jamais écrit par un parseur
(`parsers/base.py` : un plugin n'écrit que du raw et ne lit pas la sortie d'un autre) ni
stocké. Il reprend le graphe des références de la vue graphe (`explorer_graph.py` : mêmes
voisins, même profondeur de 1 à 3, même plafond de 40 objets, mêmes droits) et l'écrit en
`classDiagram` Mermaid, que le composant `<urban-class>` dessine en lecture seule :

- un objet = une classe. Son identifiant est un nom Mermaid sûr tiré de son titre ; le
  titre reste le libellé affiché ;
- ses propriétés = ses attributs, `<visibilité><type> <nom>`, lus dans son schéma : la
  visibilité quand le schéma la porte (`x-visibility`), le type en un seul mot (objet
  référencé, type non résolu tel qu'écrit, format ou type JSON Schema, `[]` pour un
  tableau, `Map~…~` pour un dictionnaire) ;
- une référence = une relation : l'héritage (`inherits` dans l'index) en `Base <|-- Fille`,
  toute autre référence (champ, liste, dictionnaire, clé étrangère déclarée ou virtuelle) en
  association `Origine --> "cardinalité" Cible : champ`, la cardinalité étant celle que
  l'index a lue dans le schéma (`1`, `0..1`, `1..*`, `*` pour un tableau) ;
- un type externe non collecté = une classe vide marquée `<<external>>`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from ossie_studio.diagram_text import INDENT, box_id, box_label
from ossie_studio.sources.explorer_detail import REF_INHERITS

CLASS_HEADER = "classDiagram"
EXTERNAL_ANNOTATION = "external"
ANY_TYPE = "any"

# `x-visibility` (conventions des schémas générés) → marque UML de Mermaid.
_VISIBILITY = {"public": "+", "private": "-", "protected": "#", "internal": "~"}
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
_NOT_TYPE_CHAR = re.compile(r"[^\w.\-\[\]~?,]+")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class DiagramClass:
    """Une classe du diagramme et l'objet raw qu'elle montre (`external` : un type non
    collecté, sans objet à ouvrir)."""

    id: str  # nom Mermaid de la classe : l'identifiant de la boîte dans le composant
    slug: str
    file: str
    title: str
    external: bool


@dataclass(frozen=True)
class ClassDiagram:
    mermaid: str
    center: str  # identifiant de la classe de l'objet ouvert
    depth: int
    truncated: bool  # plafond du graphe atteint : l'écran propose de filtrer
    classes: tuple[DiagramClass, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "mermaid": self.mermaid,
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
                }
                for c in self.classes
            ],
        }


def member_name(name: str) -> str:
    """Le nom d'un attribut (et le libellé de la relation qui en part) en un seul mot :
    lettres, chiffres, `_`, `.`, `-` ; le reste devient `_`."""
    return _NOT_NAME_CHAR.sub("_", name) or "_"


def _type_word(text: str) -> str:
    """Un type tel qu'écrit, en un seul mot Mermaid : les génériques `<T>` en `~T~`, sans
    espace ni parenthèse (une parenthèse ferait de l'attribut une méthode)."""
    compact = _SPACES.sub("", text).replace("<", "~").replace(">", "~")
    return _NOT_TYPE_CHAR.sub("_", compact) or ANY_TYPE


def type_word(prop: Mapping[str, Any], title_of: Callable[[str], str | None]) -> str:
    """Le type d'une propriété, lu dans son schéma, en un seul mot. `title_of` rend le
    titre de l'objet visé par un `$ref` (None : introuvable, on garde la fin du `$ref`)."""
    if "$ref" in prop:
        ref = str(prop["$ref"])
        return _type_word(title_of(ref) or ref.rsplit("/", 1)[-1])
    if "x-unresolved-type" in prop:
        return _type_word(str(prop["x-unresolved-type"]))
    items = prop.get("items")
    if prop.get("type") == "array" and isinstance(items, Mapping):
        return f"{type_word(items, title_of)}[]"
    extra = prop.get("additionalProperties")
    if prop.get("type") == "object" and isinstance(extra, Mapping):
        return f"Map~{type_word(extra, title_of)}~"
    if "enum" in prop:
        return "enum"
    kind = prop.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    return _type_word(str(prop.get("format") or kind or ANY_TYPE))


def _members(schema: Mapping[str, Any], title_of: Callable[[str], str | None]) -> list[str]:
    props = schema.get("properties")
    out: list[str] = []
    for name, prop in props.items() if isinstance(props, Mapping) else []:
        if not isinstance(prop, Mapping):
            continue
        mark = _VISIBILITY.get(str(prop.get("x-visibility") or ""), "")
        out.append(f"{mark}{type_word(prop, title_of)} {member_name(str(name))}")
    return out


def _class(head: str, body: list[str]) -> list[str]:
    if not body:
        return [f"{INDENT}class {head}"]
    return [
        f"{INDENT}class {head} {{",
        *(f"{INDENT}{INDENT}{line}" for line in body),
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


def class_diagram(
    graph: Mapping[str, Any],
    schemas: Mapping[str, Mapping[str, Any]],
    title_of: Callable[[str, str], str | None] = lambda slug, ref: None,
) -> ClassDiagram:
    """Le diagramme de classes d'un graphe de références (`ReferenceGraph.build`).
    `schemas` : le schéma de chaque objet du graphe, par identifiant de nœud
    (`<source>/<fichier>`) ; un objet sans schéma lisible est une classe sans attribut.
    `title_of(source, ref)` : le titre de l'objet visé par un `$ref` que porte un objet
    de `source` (ticket d12754d7 : la résolution dépend de la source de l'objet)."""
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
                         title, external)
        )  # fmt: skip
        slug = str(node.get("slug") or "")
        body = (
            [f"<<{EXTERNAL_ANNOTATION}>>"]
            if external
            else _members(schemas.get(node_id) or {}, partial(title_of, slug))
        )
        lines += _class(box_label(class_id, title), body)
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
