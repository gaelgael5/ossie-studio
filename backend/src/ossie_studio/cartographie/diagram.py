"""Format d'un modèle de cartographie : le modèle, son fichier de règles et son
fichier graphique (enabler e338fe14, epic « Cartographie — modèles et vues »).

Les trois structures sont **les mêmes** que celles que lit et rend le composant
`urban-archimate` : son contrat (`docs/contrat.md` du dépôt) et son JSON Schema,
livré avec le paquet Python et relu ici. Une seule définition des formes pour les
deux dépôts ; le modèle stocké est le modèle hydraté sans les `data`.

**Le modèle** — `cartographie/modeles/<slug>.modele.yaml` : identifiant, nom,
description, chemin du fichier de règles et du fichier graphique, `documents`
(chemins des objets chargés), ce qu'on en **retient** (`elements`,
`relationships` : des clés) et les `vues`, dont les nœuds et connexions désignent
les objets par leur clé (notes et cadres n'existent que dans la vue, comme les éléments
génériques et les liens dessinés seulement, ticket 4a43e2d2 : `generique`, un type et
un nom, rattaché à aucun objet ni à aucune relation de la cartographie). Deux types
pouvant porter la même clé (ticket 421832ee), une clé d'un modèle se lit par ses
`documents` (le chemin d'un objet porte son type) : un modèle ne retient pas deux
objets de même clé (`model_key_ambiguous`). Le format du standard ne change pas :
dans le modèle et pour le composant, une relation désigne ses extrémités par leur
clé seule ; dans la cartographie, par `type/CLÉ`. Ni
coordonnée ni contenu d'objet (décisions de Gael : « pas de graphique dans ce
document », les objets ne sont jamais recopiés).

**Le fichier de règles** — `cartographie/regles/<slug>.rules.yaml` : comment un
objet devient un élément ArchiMate, rangé par type de l'espace (à défaut, par type
ArchiMate). La règle d'un objet : celle de son type, sinon celle du type ArchiMate
sur lequel ce type repose (`x-archimate`), sinon la règle par défaut.

**Le fichier graphique** — `cartographie/modeles/<slug>.graphique.yaml`, un par
modèle : le dessin seul (positions absolues ou relatives, tailles, ancres, coudes,
position des libellés), par vue puis par nœud ou connexion.

Contrôles à la lecture, chacun avec l'identifiant en cause (`detail`) et sa place
dans le fichier (`field`) : une clé retenue absente des documents ; une relation
retenue dont la source ou la cible n'est pas retenue ; un nœud ou une connexion
qui désigne une clé non retenue, ou un nœud inconnu ; un lien dessiné seulement qui
touche une note ou un cadre, une relation qui touche un élément générique (mêmes règles
que le composant, ticket 4a43e2d2) ; un document dont aucun objet n'est retenu ; une
entrée du graphique sans nœud ni connexion (ignorée et signalée : un avertissement, qui
ne refuse rien).

Écriture : un fichier neuf suit l'ordre de `document()` ; un fichier existant n'est
réécrit que si son contenu change, et alors en aller-retour (`roundtrip.py`) : seules
les lignes qui changent bougent (décision de Gael, ticket 19102d5c — pas d'ordre fixe
promis pour un fichier modifié). La géométrie d'un nœud tient sur une ligne : déplacer
un nœud ne change qu'une ligne, du seul fichier graphique.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any, Protocol

import urban_archimate
import yaml
from jsonschema import Draft202012Validator

from ossie_studio.cartographie import model_cultures, model_legend
from ossie_studio.cartographie.catalog import ArchimateType, Catalog, catalog
from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.file_keys import file_keys, misnamed_files
from ossie_studio.cartographie.key_generation import active_rule
from ossie_studio.cartographie.model import (
    CARTO_DIR,
    LOCKED_KEY,
    CartoObject,
    object_path,
    split_ref,
    type_path,
)
from ossie_studio.cartographie.rules import Viewpoint, viewpoints
from ossie_studio.cartographie.space import Cartographie, read_cartographie, save_object
from ossie_studio.cartographie.space import delete_object as delete_space_object
from ossie_studio.cartographie.vanished import (
    placeholders,
    prune_vanished,
    stray_documents,
    vanished,
)
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.repo_files import DiskFiles, RepoFiles
from ossie_studio.roundtrip import write_document
from ossie_studio.slugs import is_valid_slug
from ossie_studio.tree_guard import plain_path

MODELS_DIR = f"{CARTO_DIR}/modeles"
RULES_DIR = f"{CARTO_DIR}/regles"
MODEL_SUFFIX = ".modele.yaml"
GRAPHIC_SUFFIX = ".graphique.yaml"
RULES_SUFFIX = ".rules.yaml"
# Le JSON Schema du modèle hydraté, tel que livré avec le composant.
CONTRACT_SCHEMA = urban_archimate.STATIC_DIR / "hydrated-model.schema.json"
# Un chemin de valeur du fichier de règles (`$.nom`, `$.proprietes.acces`) : la même
# grammaire que le composant (`src/rules/paths.ts`).
VALUE_PATH = re.compile(r"^\$(?:\.[A-Za-z0-9_-]+)+$")
# Le fichier de règles proposé à la création d'un modèle, et sa langue.
STANDARD_RULES = "standard"
DEFAULT_LANG = "fr"
# Signalé sans refuser : une entrée du graphique qui ne correspond à rien est ignorée.
WARNINGS = frozenset({"graphic_entry_unknown"})
# N'empêche pas d'ouvrir un modèle : le document en trop n'est pas transmis.
CLEANED_ON_OPEN = frozenset({"model_document_unused"})

# Ordre d'écriture des clés (celui du contrat).
# `couleur` : le fond d'une note, un id de la palette du composant (urban-archimate 0.17.0,
# ticket b7963f48) ; écrit tel quel, même inconnu de la palette (règle du composant).
_NODE_GEOMETRY = ("x", "y", "relatif", "dx", "dy", "l", "h", "couleur")
_SIZES = frozenset({"l", "h"})
# `place_source` / `place_cible` (urban-archimate 0.10.0) : la place d'un bout de flèche
# déplacé le long du côté d'un bloc, de 0 à 1 ; sans elles, le bout revenait vers le centre
# du bloc après relecture.
_CONNECTION_GEOMETRY = (
    "ancre_source",
    "ancre_cible",
    "place_source",
    "place_cible",
    "points",
    "libelle",
    "libelles",
)
_PLACES = ("place_source", "place_cible")
# `largeur` : une étiquette élargie à la souris (urban-archimate 0.2.4, ticket 4500481f).
_LABEL = ("position", "dx", "dy", "largeur")
_BLOCK = ("type", "name", "documentation", "properties")


def diagram_path(slug: str) -> str:
    return f"{MODELS_DIR}/{slug}{MODEL_SUFFIX}"


def graphic_path(slug: str) -> str:
    """Le fichier graphique d'un modèle : un par modèle, à côté de lui."""
    return f"{MODELS_DIR}/{slug}{GRAPHIC_SUFFIX}"


def rules_path(slug: str) -> str:
    return f"{RULES_DIR}/{slug}{RULES_SUFFIX}"


def is_warning(problem: Problem) -> bool:
    return problem.code in WARNINGS


# --- Schémas (ceux du composant) ----------------------------------------------------------


@cache
def contract_schema() -> dict[str, Any]:
    """Le JSON Schema du modèle hydraté livré avec `urban-archimate`."""
    data: dict[str, Any] = json.loads(CONTRACT_SCHEMA.read_text(encoding="utf-8"))
    _declare_label_positions(data)
    return data


def _declare_label_positions(schema: dict[str, Any]) -> None:
    """urban-archimate 0.2.1 écrit la position des étiquettes de rang 1 et plus sous
    `libelles` (ticket 159bdc09), mais le schéma livré avec le paquet ne la déclare pas
    et refuse toute clé en trop : un modèle dont on a déplacé une 2e étiquette serait
    refusé à l'enregistrement. Ossie la déclare ici en attendant le correctif du paquet
    (ticket urban-archimate 7cbe2459) ; sans effet dès que le schéma la porte."""
    connection = schema.get("$defs", {}).get("geometrieConnexion", {})
    props = connection.get("properties")
    if not isinstance(props, dict) or "libelles" in props or "libelle" not in props:
        return
    props["libelles"] = {
        "type": "object",
        "propertyNames": {"pattern": "^[1-9][0-9]*$"},
        "additionalProperties": props["libelle"],
    }


def _validator(schema: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator({"$defs": contract_schema()["$defs"], **schema})


@cache
def _validators() -> dict[str, Draft202012Validator]:
    """Les formes des trois fichiers, tirées du schéma du composant : le modèle
    stocké est le modèle hydraté sans les `data` (chemins seuls, sans `types`)."""
    hydrated = contract_schema()
    path = {"type": "string", "minLength": 1}
    properties = {k: v for k, v in hydrated["properties"].items() if k != "types"}
    properties.update(regles=path, graphique=path, documents={"type": "array", "items": path})
    # Les tags gouvernés du modèle (ticket ee5256c9) : une clé d'Ossie, pas du composant, qui
    # ne la reçoit jamais (`hydrate` ne la transmet pas) ; déclarée ici, dans la forme du
    # modèle stocké, comme `regles` et `graphique`, sans nouvelle version du paquet.
    properties.update(tags={"type": "array", "items": {"type": "string"}})
    model = {
        "type": "object",
        "properties": properties,
        "required": hydrated["required"],
        "additionalProperties": False,
    }
    return {
        "model": _validator(model),
        "rules": _validator({"$ref": "#/$defs/regles"}),
        "graphic": _validator({"$ref": "#/$defs/graphique"}),
        "relation": _validator({"$ref": "#/$defs/objet"}),
    }


def _where(parts: list[str | int]) -> str:
    """`vues[0].noeuds[1].element` : la place d'une valeur dans le fichier."""
    out = ""
    for part in parts:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out


def _shape(kind: str, path: str, data: Any) -> list[Problem]:
    validator = _validators()[kind]
    return [
        Problem(path, f"{kind}_invalid", error.message, field=_where(list(error.absolute_path)))
        for error in sorted(validator.iter_errors(data), key=lambda e: list(map(str, e.path)))
    ]


def _load(kind: str, path: str, text: str) -> Any:
    try:
        data = load_schema(text)
    except SchemaReadError as exc:
        raise CartographieError(f"{kind}_unreadable", detail=str(exc)) from None
    if data is None and kind != "model":
        return {}  # un fichier de règles ou un graphique vide : rien de propre
    if not isinstance(data, dict):
        raise CartographieError(f"{kind}_unreadable", detail="not a mapping")
    problems = _shape(kind, path, data)
    if problems:
        raise CartographieError(f"{kind}_invalid", problems=problems)
    return data


# --- Écriture déterministe ----------------------------------------------------------------

_BaseDumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


class _Flow(dict[str, Any]):
    """Une géométrie : écrite sur une seule ligne."""


class _Dumper(_BaseDumper):  # type: ignore[misc,valid-type]
    """Texte sur plusieurs lignes en bloc littéral `|`, géométries sur une ligne."""


def _str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


def _flow(dumper: yaml.SafeDumper, value: _Flow) -> yaml.MappingNode:
    return dumper.represent_mapping("tag:yaml.org,2002:map", value, flow_style=True)


_Dumper.add_representer(str, _str)
_Dumper.add_representer(_Flow, _flow)


def _dump(doc: dict[str, Any]) -> str:
    return yaml.dump(
        doc,
        Dumper=_Dumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1_000_000,
    )


def _number(value: Any) -> Any:
    """40.0 s'écrit 40 : un nombre entier ne change pas d'écriture au déplacement."""
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _ordered(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    """Les clés connues dans l'ordre du contrat, puis les autres dans leur ordre."""
    known = {k: data[k] for k in keys if k in data}
    return known | {k: v for k, v in data.items() if k not in keys}


# --- Le modèle ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Generic:
    """Un élément générique ou un lien dessiné seulement (maquette, ticket 4a43e2d2) : un
    type de l'espace, le type ArchiMate sous lequel il est dessiné et un nom. Il n'existe
    que dans la vue, comme une note : aucun objet, aucune relation de la cartographie."""

    type: str
    archimate: str
    name: str | None = None  # nom
    # Les items de la légende qui le marquent (urban-archimate 0.17.0, ticket 87a8eec1) : un
    # générique n'a pas de clé, ses marques sont sur lui (`model_legend`).
    legend: tuple[str, ...] = ()  # legende

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"type": self.type, "archimate": self.archimate}
        if self.name is not None:
            doc["nom"] = self.name
        if self.legend:
            doc["legende"] = list(self.legend)
        return doc

    @staticmethod
    def parse(data: Any) -> Generic | None:
        if not isinstance(data, dict):
            return None
        return Generic(
            type=data["type"],
            archimate=data["archimate"],
            name=data.get("nom"),
            legend=tuple(data.get("legende") or ()),
        )


@dataclass
class Node:
    """Un nœud de vue : place un objet (`element`), une note, un cadre ou un élément
    générique (`generic`). Son identifiant est propre à la vue : un même objet peut y
    figurer deux fois."""

    id: str
    element: str | None = None
    note: str | None = None
    frame: str | None = None  # cadre
    children: list[Node] = field(default_factory=list)
    generic: Generic | None = None  # generique

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"id": self.id}
        for key, value in (("element", self.element), ("note", self.note), ("cadre", self.frame)):
            if value is not None:
                doc[key] = value
        if self.generic is not None:
            doc["generique"] = self.generic.document()
        if self.children:
            doc["enfants"] = [child.document() for child in self.children]
        return doc

    @staticmethod
    def parse(data: dict[str, Any]) -> Node:
        return Node(
            id=data["id"],
            element=data.get("element"),
            note=data.get("note"),
            frame=data.get("cadre"),
            children=[Node.parse(child) for child in data.get("enfants") or []],
            generic=Generic.parse(data.get("generique")),
        )


@dataclass
class Connection:
    """Une connexion de vue : place une relation (`relationship`) entre deux nœuds, ou un
    lien dessiné seulement (`generic`, aucune relation derrière lui, ticket 4a43e2d2) ;
    exactement l'un des deux."""

    id: str
    relationship: str | None
    source: str  # de : identifiant du nœud
    target: str  # vers
    generic: Generic | None = None  # generique

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"id": self.id}
        if self.relationship is not None:
            doc["relationship"] = self.relationship
        if self.generic is not None:
            doc["generique"] = self.generic.document()
        doc["de"] = self.source
        doc["vers"] = self.target
        return doc


@dataclass
class View:
    id: str
    name: str = ""
    viewpoint: str = ""  # point de vue ArchiMate, facultatif
    nodes: list[Node] = field(default_factory=list)
    connections: list[Connection] = field(default_factory=list)

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"id": self.id}
        if self.name:
            doc["nom"] = self.name
        if self.viewpoint:
            doc["point_de_vue"] = self.viewpoint
        if self.nodes:
            doc["noeuds"] = [node.document() for node in self.nodes]
        if self.connections:
            doc["connexions"] = [c.document() for c in self.connections]
        return doc

    def walk(self) -> Iterator[tuple[str, Node]]:
        """Tous les nœuds, imbriqués compris, avec leur place dans le fichier."""

        def visit(nodes: list[Node], where: str) -> Iterator[tuple[str, Node]]:
            for i, node in enumerate(nodes):
                place = f"{where}[{i}]"
                yield place, node
                yield from visit(node.children, f"{place}.enfants")

        yield from visit(self.nodes, "noeuds")


@dataclass
class Diagram:
    """Le document du modèle : des chemins et des clés, jamais de contenu d'objet."""

    id: str
    rules: str  # chemin du fichier de règles
    graphic: str  # chemin du fichier graphique
    name: str = ""
    description: str = ""
    documents: list[str] = field(default_factory=list)
    elements: list[str] = field(default_factory=list)
    relationships: list[str] = field(default_factory=list)
    views: list[View] = field(default_factory=list)
    # Les cultures du modèle et leurs libellés (ticket cde9907e, `model_cultures`).
    cultures: list[str] = field(default_factory=list)
    shown_culture: str = ""
    culture_labels: dict[str, dict[str, str]] = field(default_factory=dict)
    # La légende du modèle, telle qu'écrite (ticket 87a8eec1, `model_legend`) ; None : aucune.
    legend: dict[str, Any] | None = None
    # Les tags gouvernés (ticket ee5256c9, `diagram_tags`). None : l'écriture ne les donne pas
    # (dessin rendu par le composant, agent qui ne les connaît pas) et `save_diagram` garde
    # ceux du fichier ; une liste vide les retire.
    tags: tuple[str, ...] | None = None

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {"id": self.id}
        if self.name:
            doc["nom"] = self.name
        if self.description:
            doc["description"] = self.description
        if self.tags:  # fichier neuf : après la description ; aucun : la clé disparaît
            doc["tags"] = list(self.tags)
        doc["regles"] = self.rules
        doc["graphique"] = self.graphic
        for key, values in (
            ("documents", self.documents),
            ("elements", self.elements),
            ("relationships", self.relationships),
        ):
            if values:
                doc[key] = list(values)
        if self.views:
            doc["vues"] = [view.document() for view in self.views]
        # La légende après les cultures : l'ordre d'écriture du composant.
        return doc | model_cultures.document(self) | model_legend.document(self)

    def generics(self) -> tuple[int, int]:
        """Le nombre d'éléments génériques et de liens dessinés seulement de ses vues
        (maquette, ticket 4a43e2d2)."""
        elements = sum(
            1 for view in self.views for _w, node in view.walk() if node.generic is not None
        )
        links = sum(1 for view in self.views for c in view.connections if c.generic is not None)
        return elements, links


def parse_diagram(text: str, path: str = "") -> Diagram:
    """Lit le document d'un modèle. Lève CartographieError « model_unreadable » ou
    « model_invalid » (problèmes de forme, avec leur place)."""
    return diagram_from(_load("model", path, text))


def diagram_from(data: dict[str, Any]) -> Diagram:
    """Le modèle d'un document déjà contrôlé (forme du contrat)."""
    cultures, shown, labels = model_cultures.parse(data)
    return Diagram(
        id=data["id"],
        rules=data["regles"],
        graphic=data["graphique"],
        name=data.get("nom") or "",
        description=data.get("description") or "",
        documents=list(data.get("documents") or []),
        elements=list(data.get("elements") or []),
        relationships=list(data.get("relationships") or []),
        views=[
            View(
                id=v["id"],
                name=v.get("nom") or "",
                viewpoint=v.get("point_de_vue") or "",
                nodes=[Node.parse(n) for n in v.get("noeuds") or []],
                connections=[
                    Connection(
                        c["id"],
                        c.get("relationship"),
                        c["de"],
                        c["vers"],
                        generic=Generic.parse(c.get("generique")),
                    )
                    for c in v.get("connexions") or []
                ],
            )
            for v in data.get("vues") or []
        ],
        cultures=cultures,
        shown_culture=shown,
        culture_labels=labels,
        legend=model_legend.parse(data),
        tags=tuple(data["tags"]) if "tags" in data else None,
    )


def dump_diagram(diagram: Diagram) -> str:
    return _dump(diagram.document())


# --- Le fichier graphique -----------------------------------------------------------------


@dataclass
class ViewGraphic:
    nodes: dict[str, dict[str, Any]] = field(default_factory=dict)
    connections: dict[str, dict[str, Any]] = field(default_factory=dict)
    # La place du cartouche « Légende » de la vue (urban-archimate 0.17.0, ticket 87a8eec1) ;
    # None : la vue ne le montre pas. Sans elle, un cartouche montré disparaissait à la relecture.
    legend: dict[str, Any] | None = None

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {}
        if self.nodes:
            doc["noeuds"] = {
                k: _Flow({g: _number(v) for g, v in _ordered(geo, _NODE_GEOMETRY).items()})
                for k, geo in self.nodes.items()
            }
        if self.connections:
            doc["connexions"] = {k: _connection(geo) for k, geo in self.connections.items()}
        if self.legend is not None:
            doc["legende"] = _Flow({k: _number(self.legend[k]) for k in ("x", "y")})
        return doc


def _connection(geo: dict[str, Any]) -> dict[str, Any]:
    out = _ordered(geo, _CONNECTION_GEOMETRY)
    for place in _PLACES:
        if place in out:
            out[place] = _number(out[place])
    if "points" in out:
        out["points"] = [_Flow({k: _number(p[k]) for k in ("x", "y")}) for p in out["points"]]
    if "libelle" in out:
        out["libelle"] = _label_geometry(out["libelle"])
    if "libelles" in out:
        out["libelles"] = {
            rank: _label_geometry(geo)
            for rank, geo in sorted(out["libelles"].items(), key=lambda rg: int(rg[0]))
        }
    return out


def _label_geometry(geo: dict[str, Any]) -> _Flow:
    return _Flow({k: _number(v) for k, v in _ordered(geo, _LABEL).items()})


@dataclass
class Graphic:
    """Le dessin d'un modèle, par vue (clé : l'identifiant de la vue)."""

    views: dict[str, ViewGraphic] = field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        return {"vues": {k: v.document() for k, v in self.views.items()}}

    def pruned(self, diagram: Diagram) -> Graphic:
        """Le graphique sans les entrées qui ne correspondent à aucune vue, aucun nœud
        ni aucune connexion du modèle, dans l'ordre du modèle."""
        out = Graphic()
        for view in diagram.views:
            current = self.views.get(view.id)
            if current is None:
                continue
            nodes = [node.id for _w, node in view.walk()]
            out.views[view.id] = ViewGraphic(
                nodes={n: current.nodes[n] for n in nodes if n in current.nodes},
                connections={
                    c.id: current.connections[c.id]
                    for c in view.connections
                    if c.id in current.connections
                },
                legend=current.legend,
            )
        return out


def parse_graphic(text: str, path: str = "") -> Graphic:
    """Lit un fichier graphique (vide : aucun dessin). Lève CartographieError
    « graphic_unreadable » ou « graphic_invalid »."""
    return graphic_from(_finite(_load("graphic", path, text)))


def _finite(value: Any) -> Any:
    """Ticket 04660086, comme 9fd73cf5 pour BPMN et DMN : YAML lit `.nan`, `.inf` et
    `1.0e999` comme des nombres que le contrat accepte, et un nombre non fini dans
    l'aperçu des modèles fait échouer sa réponse JSON. Repli à 0 à la lecture : la forme
    est déplacée, le fichier reste intact tant qu'on ne déplace rien. Une largeur ou une
    hauteur non finie est retirée (taille par défaut) : 0 serait refusé par le contrat
    (`exclusiveMinimum`) et le modèle ne pourrait plus être enregistré."""
    if isinstance(value, float) and not math.isfinite(value):
        return 0.0
    if isinstance(value, dict):
        return {
            k: _finite(v)
            for k, v in value.items()
            if not (k in _SIZES and isinstance(v, float) and not math.isfinite(v))
        }
    if isinstance(value, list):
        return [_finite(v) for v in value]
    return value


def graphic_from(data: dict[str, Any]) -> Graphic:
    """Le graphique d'un document déjà contrôlé (forme du contrat)."""
    return Graphic(
        views={
            view_id: ViewGraphic(
                nodes=dict(view.get("noeuds") or {}),
                connections=dict(view.get("connexions") or {}),
                legend=dict(view["legende"]) if isinstance(view.get("legende"), dict) else None,
            )
            for view_id, view in (data.get("vues") or {}).items()
        }
    )


def dump_graphic(graphic: Graphic) -> str:
    return _dump(graphic.document())


# --- Le fichier de règles -----------------------------------------------------------------


@dataclass
class Rules:
    """Les blocs de traduction : `elements` et `relationships` par type (de l'espace,
    à défaut ArchiMate), et un bloc `defaut` facultatif. Un bloc porte `name`,
    `documentation`, `properties` et des attributs ArchiMate (`accessType`…) dont
    les valeurs sont des chemins (`$.proprietes.acces`) ou des littéraux."""

    lang: str = ""
    default: dict[str, Any] | None = None
    elements: list[dict[str, Any]] = field(default_factory=list)
    relationships: list[dict[str, Any]] = field(default_factory=list)

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {}
        if self.lang:
            doc["lang"] = self.lang
        if self.default is not None:
            doc["defaut"] = _block(self.default)
        if self.elements:
            doc["elements"] = [_block(b) for b in self.elements]
        if self.relationships:
            doc["relationships"] = [_block(b) for b in self.relationships]
        return doc

    def blocks(self) -> Iterator[tuple[str, dict[str, Any]]]:
        """Chaque bloc avec sa place dans le fichier."""
        if self.default is not None:
            yield "defaut", self.default
        for section in ("elements", "relationships"):
            for i, block in enumerate(getattr(self, section)):
                yield f"{section}[{i}]", block


def _block(block: dict[str, Any]) -> dict[str, Any]:
    out = _ordered(block, _BLOCK)
    if "properties" in out:
        out["properties"] = [
            _ordered(p, ("propertyDefinitionRef", "value")) for p in out["properties"]
        ]
    return out


def parse_rules(text: str, path: str = "") -> Rules:
    """Lit un fichier de règles (vide : aucune règle propre, la règle par défaut
    s'applique). Lève CartographieError « rules_unreadable » ou « rules_invalid »."""
    data = _load("rules", path, text)
    return Rules(
        lang=data.get("lang") or "",
        default=data.get("defaut"),
        elements=list(data.get("elements") or []),
        relationships=list(data.get("relationships") or []),
    )


def dump_rules(rules: Rules) -> str:
    return _dump(rules.document())


class MapObject(Protocol):
    """Ce que les contrôles d'un modèle lisent d'un objet de la cartographie."""

    @property
    def key(self) -> str: ...
    @property
    def type(self) -> str: ...
    @property
    def source(self) -> str | None: ...
    @property
    def target(self) -> str | None: ...
    @property
    def is_relation(self) -> bool: ...


class MapView(Protocol):
    """Ce que les contrôles d'un modèle et de ses règles lisent de la cartographie : la
    cartographie lue dans les fichiers (`Cartographie`) ou dans l'index des documents
    (`IndexedCartographie`, ticket 3ad04bfc)."""

    def archimate_of(self, type_slug: str) -> str | None:
        """Le type ArchiMate d'un type de l'espace ; None s'il n'existe pas."""
        ...

    def by_path(self) -> Mapping[str, MapObject]:
        """Les objets, par chemin de leur fichier."""
        ...

    def find(self, value: str | None) -> tuple[str, MapObject] | None: ...


def _is_relation(space: MapView, cat: Catalog, obj: MapObject) -> bool:
    archimate = space.archimate_of(obj.type)
    base = cat.get(archimate) if archimate is not None else None
    return base.is_relation if base is not None else obj.is_relation


def default_rule(space: Cartographie, cat: Catalog | None = None) -> dict[str, Any]:
    """La règle par défaut, livrée avec Ossie (ticket 00d7cd6d) : elle s'applique à
    tout objet sans règle propre, si bien qu'un premier modèle s'affiche sans rien
    écrire. `name` ← nom, `documentation` ← documentation ; chaque attribut propre à un
    type ArchiMate (sens d'un accès, force d'une influence…) ← la même propriété de
    l'objet, déjà en valeur ArchiMate ; chaque propriété ajoutée à un type de l'espace
    ← une propriété ArchiMate du même nom, dont le composant déduit la définition du
    schéma du type. Un chemin qui ne mène à rien pour un objet n'y fait rien paraître."""
    cat = cat or catalog()
    block: dict[str, Any] = {"name": "$.nom", "documentation": "$.documentation"}
    for archimate_type in cat.types.values():
        for attribute in archimate_type.attributes:
            if attribute.exchange:
                block.setdefault(attribute.exchange, f"$.proprietes.{attribute.name}")
    names = dict.fromkeys(
        name for slug in sorted(space.types) for name in space.types[slug].properties
    )
    if names:
        block["properties"] = [
            {"propertyDefinitionRef": name, "value": f"$.proprietes.{name}"} for name in names
        ]
    return block


def with_default(rules: Rules, space: Cartographie, cat: Catalog | None = None) -> Rules:
    """Les règles telles que le composant les reçoit : le bloc `defaut` est toujours là
    (celui du fichier s'il en a un, sinon la règle par défaut d'Ossie)."""
    if rules.default is not None:
        return rules
    return replace(rules, default=default_rule(space, cat))


def rule_block(
    rules: Rules, obj: CartoObject, space: Cartographie, cat: Catalog | None = None
) -> dict[str, Any] | None:
    """Le bloc de règles d'un objet : celui de son type de l'espace, sinon celui du
    type ArchiMate sur lequel ce type repose, sinon le bloc par défaut (None : aucun)."""
    cat = cat or catalog()
    return _type_block(rules, obj.type, _is_relation(space, cat, obj), space) or rules.default


def _type_block(
    rules: Rules, type_slug: str, is_relation: bool, space: Cartographie
) -> dict[str, Any] | None:
    """Le bloc propre à un type de l'espace, ou à son type ArchiMate (None : aucun)."""
    section = rules.relationships if is_relation else rules.elements
    by_type = {str(b.get("type")): b for b in section}
    ctype = space.types.get(type_slug)
    for candidate in (type_slug, ctype.archimate if ctype else None):
        if candidate is not None and candidate in by_type:
            return by_type[candidate]
    return None


def check_rules(rules: Rules, path: str, space: MapView, cat: Catalog) -> list[Problem]:
    """Les problèmes d'un fichier de règles : un type inconnu (ni de l'espace ni
    ArchiMate), rangé dans la mauvaise section ou réglé deux fois, un chemin de
    valeur mal écrit."""
    problems: list[Problem] = []
    for section in ("elements", "relationships"):
        seen: set[str] = set()
        for i, block in enumerate(getattr(rules, section)):
            where, slug = f"{section}[{i}]", str(block.get("type"))
            if slug in seen:
                problems.append(Problem(path, "rules_type_duplicate", slug, field=where))
            seen.add(slug)
            archimate = space.archimate_of(slug)
            base = cat.get(archimate if archimate is not None else slug)
            if base is None:
                problems.append(Problem(path, "rules_type_unknown", slug, field=where))
            elif base.is_relation != (section == "relationships"):
                problems.append(Problem(path, "rules_type_wrong_section", slug, field=where))
    for where, block in rules.blocks():
        values = [(k, v) for k, v in block.items() if k not in ("type", "properties")]
        values += [
            (f"properties[{i}].value", p.get("value"))
            for i, p in enumerate(block.get("properties") or [])
        ]
        for key, value in values:
            if isinstance(value, str) and value.startswith("$") and not VALUE_PATH.fullmatch(value):
                problems.append(Problem(path, "rules_path_invalid", value, field=f"{where}.{key}"))
    return problems


# --- Contrôles du modèle ------------------------------------------------------------------


def is_valid_rules_path(path: str) -> bool:
    """Un fichier de règles du dossier des règles, sans détour (`..`, `.`, segment vide) :
    le seul qu'un modèle peut citer, et le seul que sa lecture ouvre."""
    parts = path.split("/")
    return (
        path.startswith(f"{RULES_DIR}/")
        and path.endswith(RULES_SUFFIX)
        and all(part not in ("", ".", "..") for part in parts)
    )


def check_diagram(
    diagram: Diagram, path: str, slug: str, space: MapView, cat: Catalog
) -> list[Problem]:
    """Les contrôles du modèle contre la cartographie de la branche (les quatre
    premiers contrôles du contrat, et ceux qui garantissent qu'il se lit)."""
    problems: list[Problem] = []

    def add(code: str, detail: str, where: str) -> None:
        problems.append(Problem(path, code, detail, field=where))

    if not is_valid_rules_path(diagram.rules):
        add("model_rules_path_invalid", diagram.rules, "regles")
    if diagram.graphic != graphic_path(slug):
        add("model_graphic_path_invalid", diagram.graphic, "graphique")

    by_path = space.by_path()
    loaded: dict[str, str] = {}  # clé -> document
    for i, doc in enumerate(diagram.documents):
        obj = by_path.get(doc)
        if doc in diagram.documents[:i]:
            add("model_document_duplicate", doc, f"documents[{i}]")
        elif obj is None:
            add("model_document_missing", doc, f"documents[{i}]")
        elif obj.key in loaded:  # deux types, même clé : la clé du modèle serait ambiguë
            add("model_key_ambiguous", obj.key, f"documents[{i}]")
        else:
            loaded[obj.key] = doc

    retained = set(diagram.elements) | set(diagram.relationships)
    # Les bouts actuels de chaque relation retenue (clés), pour les comparer au trait.
    relation_ends: dict[str, tuple[str, str]] = {}
    for section, keys, relation in (
        ("elements", diagram.elements, False),
        ("relationships", diagram.relationships, True),
    ):
        for i, key in enumerate(keys):
            where = f"{section}[{i}]"
            if key in keys[:i]:
                add("model_key_repeated", key, where)
            elif key not in loaded:  # contrôle 1
                add("model_key_without_document", key, where)
            elif _is_relation(space, cat, by_path[loaded[key]]) != relation:
                if relation:
                    add("model_relationship_not_relation", key, where)
                else:
                    add("model_element_is_relation", key, where)
            elif relation:  # contrôle 2
                obj = by_path[loaded[key]]
                source, target = space.find(obj.source), space.find(obj.target)
                missing = False
                for found in (source, target):
                    if (
                        found is None
                        or found[1].key not in retained
                        or loaded.get(found[1].key) != found[0]
                    ):
                        add("model_relation_end_not_retained", key, where)
                        missing = True
                if not missing and source is not None and target is not None:
                    relation_ends[key] = (source[1].key, target[1].key)

    known_viewpoints = viewpoints()
    view_ids: set[str] = set()
    for vi, view in enumerate(diagram.views):
        place = f"vues[{vi}]"
        if view.id in view_ids:
            add("model_view_duplicate", view.id, place)
        view_ids.add(view.id)
        if view.viewpoint and view.viewpoint not in known_viewpoints:
            add("model_viewpoint_unknown", view.viewpoint, f"{place}.point_de_vue")
        node_ids: set[str] = set()
        # Ce que place chaque nœud : un lien dessiné relie deux éléments (objets ou
        # génériques), une relation jamais un générique (mêmes règles que le composant).
        generic_nodes: set[str] = set()
        boxes: set[str] = set()  # notes et cadres
        node_elements: dict[str, str] = {}
        for where, node in view.walk():  # contrôle 3 (nœuds)
            if node.id in node_ids:
                add("model_node_duplicate", node.id, f"{place}.{where}")
            node_ids.add(node.id)
            if node.element is not None:
                node_elements[node.id] = node.element
            if node.element is not None and node.element not in diagram.elements:
                add("model_node_not_retained", node.id, f"{place}.{where}.element")
            if node.generic is not None:
                generic_nodes.add(node.id)
            elif node.element is None:
                boxes.add(node.id)
        connection_ids: set[str] = set()
        for ci, connection in enumerate(view.connections):  # contrôle 3 (connexions)
            where = f"{place}.connexions[{ci}]"
            if connection.id in connection_ids:
                add("model_connection_duplicate", connection.id, where)
            connection_ids.add(connection.id)
            ends = {connection.source, connection.target}
            if connection.generic is not None:  # lien dessiné seulement (ticket 4a43e2d2)
                if ends & boxes:
                    add("model_link_end_not_element", connection.id, f"{where}.generique")
            elif connection.relationship not in diagram.relationships:
                add("model_connection_not_retained", connection.id, f"{where}.relationship")
            elif ends & generic_nodes:
                add("model_relationship_on_generic", connection.id, f"{where}.relationship")
            elif _ends_differ(connection, node_elements, relation_ends):
                # Ticket 976a3dc3 : un import forcé change les bouts d'une relation sans
                # toucher aux modèles (Gael, 14/12/2026 : « les modèles gardent l'ancien
                # trait et le signalent comme incohérent […] Les validations à la
                # publication sont là pour corriger »). Sans ce contrôle, un trait entre
                # les anciens bouts passait partout : le composant ne compare pas non plus.
                relationship = connection.relationship or ""
                add("model_connection_relation_ends", relationship, f"{where}.relationship")
            for end, node_id in (("de", connection.source), ("vers", connection.target)):
                if node_id not in node_ids:
                    add("model_connection_node_unknown", connection.id, f"{where}.{end}")

    for key, doc in loaded.items():  # contrôle 4
        if key not in retained:
            add("model_document_unused", doc, f"documents[{diagram.documents.index(doc)}]")
    problems += model_legend.problems(diagram, path)  # contrôle 7 (ticket 87a8eec1)
    return problems


def _ends_differ(
    connection: Connection,
    node_elements: Mapping[str, str],
    relation_ends: Mapping[str, tuple[str, str]],
) -> bool:
    """Le trait relie-t-il d'autres éléments que les bouts actuels de sa relation, dans
    l'ordre (une source et une cible échangées sont aussi un autre trait) ? Faux quand
    on ne peut pas comparer : un bout introuvable ou absent du modèle est déjà signalé
    (`model_relation_end_not_retained`), un nœud sans élément n'a rien à comparer."""
    actual = relation_ends.get(connection.relationship or "")
    drawn = (node_elements.get(connection.source), node_elements.get(connection.target))
    if actual is None or drawn[0] is None or drawn[1] is None:
        return False
    return drawn != actual


def check_graphic(graphic: Graphic, path: str, diagram: Diagram) -> list[Problem]:
    """Contrôle 5 : une entrée du graphique sans vue, nœud ou connexion du modèle
    (ignorée et signalée, sans refus)."""
    problems: list[Problem] = []
    views = {view.id: view for view in diagram.views}
    for view_id, drawing in graphic.views.items():
        view = views.get(view_id)
        if view is None:
            problems.append(
                Problem(path, "graphic_entry_unknown", view_id, field=f"vues.{view_id}")
            )
            continue
        nodes = {node.id for _w, node in view.walk()}
        connections = {c.id for c in view.connections}
        for section, ids, known in (
            ("noeuds", drawing.nodes, nodes),
            ("connexions", drawing.connections, connections),
        ):
            for entry in ids:
                if entry not in known:
                    where = f"vues.{view_id}.{section}.{entry}"
                    problems.append(Problem(path, "graphic_entry_unknown", entry, field=where))
    return problems


# --- Lecture et écriture dans une copie de travail ----------------------------------------


@dataclass
class DiagramRead:
    """Un modèle lu avec ses fichiers et tout ce qui a été trouvé : `diagram` est
    None si le document du modèle est illisible, `rules` si les règles le sont."""

    slug: str
    path: str
    diagram: Diagram | None
    rules: Rules | None
    graphic: Graphic
    problems: list[Problem]

    @property
    def errors(self) -> list[Problem]:
        """Les problèmes qui empêchent d'ouvrir ou d'enregistrer le modèle."""
        return [p for p in self.problems if not is_warning(p)]


def list_diagrams(root: Path) -> list[str]:
    """Les slugs des modèles de la branche, par nom de fichier."""
    return diagram_slugs(DiskFiles(root))


def _slugs(files: RepoFiles, folder: str, suffix: str) -> list[str]:
    return sorted(
        rel.rsplit("/", 1)[-1][: -len(suffix)]
        for rel in files.files_in(folder, suffix, recursive=False)
    )


def _slug_of(name: str) -> str | None:
    return name if is_valid_slug(name) else None


def diagram_slugs(files: RepoFiles) -> list[str]:
    """`list_diagrams`, lu par `files` (la copie de travail ou l'index des documents).
    Un fichier au nom qui n'est pas un slug valide est écarté (défaut D7) :
    `misnamed_diagram_files` le donne à la validation."""
    return file_keys(files, MODELS_DIR, MODEL_SUFFIX, _slug_of, diagram_path)


def misnamed_diagram_files(files: RepoFiles) -> list[str]:
    """Les modèles dont le nom de fichier n'est pas un slug valide."""
    return misnamed_files(files, MODELS_DIR, MODEL_SUFFIX, _slug_of, diagram_path)


def _read_file[T](
    files: RepoFiles,
    path: str,
    parse: Callable[[str, str], T],
    problems: list[Problem],
    kind: str,
    allowed: bool = True,
) -> T | None:
    """Lit un des trois fichiers ; un fichier absent ou illisible devient un problème.
    Un chemin que le modèle ne peut pas citer (`allowed` faux, signalé par ses contrôles)
    n'est jamais ouvert : il compte comme absent (il pourrait viser un fichier hors du
    dépôt)."""
    if not allowed or not files.is_file(path):
        problems.append(Problem(path, f"{kind}_missing"))
        return None
    try:
        result = parse(files.read_text(path), path)
    except UnicodeDecodeError as exc:
        problems.append(Problem(path, f"{kind}_unreadable", str(exc)))
        return None
    except CartographieError as exc:
        problems.extend(
            exc.problems or [Problem(path, exc.code, str(exc.detail.get("detail", "")))]
        )
        return None
    return result


def read_diagram(
    root: Path, slug: str, space: Cartographie | None = None, cat: Catalog | None = None
) -> DiagramRead:
    """Lit un modèle, ses règles et son graphique, avec tous les contrôles.
    Refus nommé « model_not_found » si le modèle n'existe pas."""
    cat = cat or catalog()

    def space_of() -> MapView:
        return space if space is not None else read_cartographie(root, cat)

    return read_diagram_from(DiskFiles(root), slug, space_of, cat)


def read_diagram_from(
    files: RepoFiles, slug: str, space_of: Callable[[], MapView], cat: Catalog
) -> DiagramRead:
    """`read_diagram`, lu par `files` (la copie de travail ou l'index des documents) ;
    `space_of` donne la cartographie, lue seulement si le modèle se lit."""
    path = diagram_path(slug)
    if not is_valid_slug(slug) or not files.is_file(path):
        raise CartographieError("model_not_found", status=404, slug=slug)
    problems: list[Problem] = []
    diagram = _read_file(files, path, parse_diagram, problems, "model")
    if diagram is None:
        return DiagramRead(slug, path, None, None, Graphic(), sorted(set(problems)))
    space = space_of()
    problems.extend(check_diagram(diagram, path, slug, space, cat))
    rules = _read_file(
        files, diagram.rules, parse_rules, problems, "rules", is_valid_rules_path(diagram.rules)
    )
    if rules is not None:
        problems.extend(check_rules(rules, diagram.rules, space, cat))
    graphic = _read_file(
        files,
        diagram.graphic,
        parse_graphic,
        problems,
        "graphic",
        diagram.graphic == graphic_path(slug),
    )
    if graphic is not None:
        problems.extend(check_graphic(graphic, diagram.graphic, diagram))
    return DiagramRead(slug, path, diagram, rules, graphic or Graphic(), sorted(set(problems)))


def save_diagram(
    root: Path,
    slug: str,
    diagram: Diagram,
    graphic: Graphic,
    *,
    create: bool,
    cat: Catalog | None = None,
) -> list[Problem]:
    """Écrit le modèle et son graphique. Refus nommé (rien n'est écrit) si le modèle
    ne passe pas les contrôles (« model_invalid »), si son identifiant est déjà pris
    par un autre modèle, s'il existe déjà (création) ou n'existe pas (modification).
    À la création, un fichier de règles absent est créé vide (`lang` seule).

    Les entrées du graphique qui ne correspondent à rien ne sont pas écrites ; elles
    sont rendues en avertissement."""
    cat = cat or catalog()
    path = diagram_path(slug)
    if not is_valid_slug(slug):
        raise CartographieError("model_slug_invalid", slug=slug)
    exists = (root / path).exists()
    if create and exists:
        raise CartographieError("model_exists", status=409, slug=slug)
    if not create and not exists:
        raise CartographieError("model_not_found", status=404, slug=slug)
    for other in list_diagrams(root):
        if other != slug and _diagram_id(root, other) == diagram.id:
            raise CartographieError("model_id_taken", status=409, id=diagram.id, slug=other)
    # Ticket cde9907e : aucun libellé orphelin n'est écrit, quel que soit l'appelant ; ni,
    # ticket 87a8eec1, aucun marquage de légende orphelin.
    diagram = model_legend.cleaned(model_cultures.cleaned(diagram))
    if diagram.tags is None and exists:
        diagram = replace(diagram, tags=_stored_tags(root / path))
    problems = _shape("model", path, diagram.document())
    problems += _shape("graphic", diagram.graphic, graphic.document())
    missing_rules = not (root / diagram.rules).is_file()
    if not problems:
        space = read_cartographie(root, cat)
        problems = check_diagram(diagram, path, slug, space, cat)
        if missing_rules and not create:
            problems.append(Problem(diagram.rules, "rules_missing"))
    if problems:
        raise CartographieError("model_invalid", problems=problems)
    warnings = check_graphic(graphic, diagram.graphic, diagram)
    if missing_rules:  # création : le fichier de règles est créé vide, la règle par défaut suffit
        # Jamais à travers un lien symbolique du dépôt (ticket cfe61975) : un fichier de
        # règles lié (cible absente) ou un dossier `regles/` lié ferait écrire dehors.
        rules_file = plain_path(root, root / diagram.rules)
        rules_file.parent.mkdir(parents=True, exist_ok=True)
        rules_file.write_text(dump_rules(Rules(lang=DEFAULT_LANG)), encoding="utf-8")
    (root / MODELS_DIR).mkdir(parents=True, exist_ok=True)
    _write_if_changed(root / path, diagram, parse_diagram, dump_diagram, Diagram.document)
    _write_if_changed(
        root / diagram.graphic,
        graphic.pruned(diagram),
        parse_graphic,
        dump_graphic,
        Graphic.document,
    )
    return sorted(set(warnings))


def _stored_tags(file: Path) -> tuple[str, ...] | None:
    """Les tags du modèle tel qu'écrit. Ticket ee5256c9 : une écriture qui ne les donne pas
    (dessin enregistré depuis urban-archimate, qui ne connaît pas la clé ; import ; agent) ne
    les efface pas ; seule la route des tags les change. Fichier illisible : aucun à garder,
    le réécrire est justement ce que l'écriture fait."""
    try:
        return parse_diagram(file.read_text(encoding="utf-8")).tags
    except (CartographieError, UnicodeDecodeError, OSError):
        return None


def _write_if_changed[T](
    file: Path,
    value: T,
    parse: Callable[[str, str], T],
    dump: Callable[[T], str],
    document: Callable[[T], Any],
) -> None:
    """Écrit `value` sauf si le fichier dit déjà la même chose : un fichier écrit à la
    main garde sa mise en forme (et ses commentaires) tant que son contenu ne change
    pas, et enregistrer un déplacement ne touche que le graphique."""
    if file.is_file():
        try:
            if parse(file.read_text(encoding="utf-8"), "") == value:
                return
        except (CartographieError, UnicodeDecodeError):
            pass  # illisible : réécrit
    # Contenu changé : aller-retour (14bb8eb8), seules les lignes changées bougent.
    write_document(file, document(value), lambda _d: dump(value))


def _diagram_id(root: Path, slug: str) -> str | None:
    try:
        return parse_diagram((root / diagram_path(slug)).read_text(encoding="utf-8")).id
    except (CartographieError, UnicodeDecodeError):
        return None


def save_rules(root: Path, slug: str, rules: Rules, cat: Catalog | None = None) -> Rules:
    """Écrit un fichier de règles ; refus nommé « rules_invalid » s'il ne passe pas
    les contrôles."""
    cat = cat or catalog()
    if not is_valid_slug(slug):
        raise CartographieError("rules_slug_invalid", slug=slug)
    path = rules_path(slug)
    problems = _shape("rules", path, rules.document())
    if not problems:
        problems = check_rules(rules, path, read_cartographie(root, cat), cat)
    if problems:
        raise CartographieError("rules_invalid", problems=problems)
    write_document(root / path, rules.document(), lambda _d: dump_rules(rules))
    return rules


def delete_diagram(root: Path, slug: str) -> None:
    """Supprime un modèle et son graphique ; jamais les objets, ni le fichier de
    règles (d'autres modèles peuvent s'en servir)."""
    if not is_valid_slug(slug):
        raise CartographieError("model_not_found", status=404, slug=slug)
    # Un dossier lié ferait supprimer les fichiers de même nom hors de la vue (cfe61975).
    model = plain_path(root, root / diagram_path(slug))
    graphic = plain_path(root, root / graphic_path(slug))
    if not model.is_file():
        raise CartographieError("model_not_found", status=404, slug=slug)
    model.unlink()
    if graphic.is_file():
        graphic.unlink()


def list_rules(root: Path) -> list[str]:
    """Les slugs des fichiers de règles de la branche."""
    return rule_slugs(DiskFiles(root))


def rule_slugs(files: RepoFiles) -> list[str]:
    """`list_rules`, lu par `files` (la copie de travail ou l'index des documents)."""
    return _slugs(files, RULES_DIR, RULES_SUFFIX)


def models_retaining_described(root: Path, ref: str) -> list[tuple[str, str, str]]:
    """Les modèles (slug, nom, description) qui retiennent un objet ou une relation
    (`type/CLÉ`) : son document est chargé et sa clé retenue. La description est vide si le
    modèle n'en a pas ; un modèle illisible est ignoré (sa description ne fait jamais
    échouer la fiche d'un objet)."""
    type_slug, key = split_ref(ref)
    document = object_path(type_slug or "", key)
    out: list[tuple[str, str, str]] = []
    for slug in list_diagrams(root):
        try:
            diagram = parse_diagram((root / diagram_path(slug)).read_text(encoding="utf-8"))
        except (CartographieError, UnicodeDecodeError):
            continue
        retained = key in diagram.elements or key in diagram.relationships
        if retained and document in diagram.documents:
            out.append((slug, diagram.name or diagram.id, diagram.description or ""))
    return out


def models_retaining(root: Path, ref: str) -> list[tuple[str, str]]:
    """Les modèles (slug, nom) qui retiennent un objet ou une relation (`type/CLÉ`). Forme
    à deux éléments gardée pour la suppression d'un objet et les outils MCP ; la fiche d'un
    objet lit `models_retaining_described`."""
    return [(slug, name) for slug, name, _description in models_retaining_described(root, ref)]


def models_by_document(root: Path) -> dict[str, list[tuple[str, str]]]:
    """Pour chaque document d'objet, les modèles (slug, nom) qui le retiennent (document
    chargé et clé retenue), lus une fois pour un lot (aperçu d'import, ticket c2639308).
    Un modèle illisible est ignoré, comme dans `models_retaining`."""
    out: dict[str, list[tuple[str, str]]] = {}
    for slug in list_diagrams(root):
        try:
            diagram = parse_diagram((root / diagram_path(slug)).read_text(encoding="utf-8"))
        except (CartographieError, UnicodeDecodeError):
            continue
        retained = set(diagram.elements) | set(diagram.relationships)
        for doc in dict.fromkeys(diagram.documents):
            type_slug = doc.rsplit("/", 2)[-2] if doc.count("/") >= 2 else ""
            if any(object_path(type_slug, key) == doc for key in retained):
                out.setdefault(doc, []).append((slug, diagram.name or diagram.id))
    return out


def delete_object(root: Path, ref: str, cat: Catalog | None = None) -> None:
    """Supprime un objet (`type/CLÉ`) : refusé tant qu'un modèle le retient
    (« object_in_model », avec les modèles), puis comme `space.delete_object`
    (relations qui l'utilisent)."""
    models = models_retaining(root, ref)
    if models:
        raise CartographieError(
            "object_in_model",
            status=409,
            key=ref,
            models=", ".join(name for _slug, name in models),
            slugs=[slug for slug, _name in models],
        )
    delete_space_object(root, ref, cat)


def _by_key(diagram: Diagram, space: Cartographie) -> dict[str, CartoObject]:
    """Les objets d'un modèle par leur clé, lus par ses documents."""
    by_path = {p: o for p, o in space.objects.values()}
    return {by_path[d].key: by_path[d] for d in diagram.documents if d in by_path}


def model_document(space: Cartographie, obj: CartoObject) -> dict[str, Any]:
    """Le contenu d'un objet tel que le reçoit le composant : une relation y désigne
    ses extrémités par leur clé seule (celle des nœuds du modèle)."""
    doc = obj.document()
    # Le contrat du composant (`hydrated-model.schema.json`, `$defs/objet`) refuse toute clé
    # qu'il ne connaît pas (`additionalProperties: false`) : les tags gouvernés (ticket
    # 77a27410) restent dans le fichier de l'objet, jamais transmis au dessin. Les garder
    # ferait refuser l'ouverture de tout modèle qui retient un objet tagué. Sans risque à
    # l'enregistrement : le composant ne rend pas les objets, seulement le modèle et les
    # nouvelles relations.
    doc.pop("tags", None)
    # Le verrou de fiche (ticket fb3e6ee5) aussi : clé inconnue du contrat du composant.
    doc.pop(LOCKED_KEY, None)
    for field_name, value in (("source", obj.source), ("cible", obj.target)):
        end = space.find(value)
        if field_name in doc and end is not None:
            doc[field_name] = end[1].key
    return doc


# --- L'aperçu d'une vignette ----------------------------------------------------------------

# Taille d'un nœud sans `l`/`h` et pas de la mise en place de secours : ceux du
# composant (`src/model/geometry.ts`), pour que l'aperçu ressemble au dessin.
DEFAULT_NODE_SIZE = (120, 55)
_FALLBACK_STEP = (160, 95)


def resolve_geometry(view: View, drawing: ViewGraphic | None) -> dict[str, tuple[float, ...]]:
    """La géométrie absolue (x, y, largeur, hauteur) de chaque nœud d'une vue :
    position absolue, relative à un autre nœud, ou, sans géométrie, une grille
    dans l'ordre du modèle. Une géométrie circulaire retombe sur la grille."""
    geometries = drawing.nodes if drawing else {}
    order = [node.id for _w, node in view.walk()]
    resolved: dict[str, tuple[float, ...]] = {}

    def resolve(node_id: str, seen: frozenset[str]) -> tuple[float, ...]:
        if node_id in resolved:
            return resolved[node_id]
        geo = geometries.get(node_id) or {}
        width = geo.get("l", DEFAULT_NODE_SIZE[0])
        height = geo.get("h", DEFAULT_NODE_SIZE[1])
        parent = geo.get("relatif")
        if parent in order and parent not in seen:
            px, py, *_ = resolve(parent, seen | {node_id})
            x, y = px + geo.get("dx", 0), py + geo.get("dy", 0)
        elif "x" in geo or "y" in geo:
            x, y = geo.get("x", 0), geo.get("y", 0)
        else:
            index = order.index(node_id) if node_id in order else 0
            x = 20 + (index % 5) * _FALLBACK_STEP[0]
            y = 20 + (index // 5) * _FALLBACK_STEP[1]
        resolved[node_id] = (x, y, width, height)
        return resolved[node_id]

    for node_id in order:
        resolve(node_id, frozenset())
    return resolved


def preview(diagram: Diagram, graphic: Graphic, space: Cartographie) -> dict[str, Any]:
    """L'aperçu de la première vue, pour une vignette : des cadres (géométrie
    absolue, libellé, nature) et des traits d'un centre à l'autre."""
    if not diagram.views:
        return {"boxes": [], "links": []}
    view = diagram.views[0]
    geometry = resolve_geometry(view, graphic.views.get(view.id))
    objects = _by_key(diagram, space)
    boxes: list[dict[str, Any]] = []
    for _w, node in view.walk():
        x, y, width, height = geometry[node.id]
        if node.element is not None:
            found = objects.get(node.element)
            label, kind = (found.name if found else node.element), "element"
        elif node.generic is not None:  # maquette (ticket 4a43e2d2)
            ctype = space.types.get(node.generic.type)
            title = ctype.title if ctype else node.generic.type
            label, kind = (node.generic.name or title), "generique"
        elif node.note is not None:
            label, kind = node.note, "note"
        else:
            label, kind = node.frame or "", "cadre"
        boxes.append({"x": x, "y": y, "l": width, "h": height, "label": label, "kind": kind})
    links = []
    for connection in view.connections:
        ends = [geometry.get(connection.source), geometry.get(connection.target)]
        if ends[0] is None or ends[1] is None:
            continue
        (x1, y1, w1, h1), (x2, y2, w2, h2) = ends[0], ends[1]
        links.append({"x1": x1 + w1 / 2, "y1": y1 + h1 / 2, "x2": x2 + w2 / 2, "y2": y2 + h2 / 2})
    return {"boxes": boxes, "links": links}


# --- Boîte à outils et délégué de pose (ticket f5421cc7) ----------------------------------

# Le groupe des relations existantes : son libellé est donné par l'écran (traduit).
RELATIONS_GROUP = "relations"
# L'identifiant de l'outil « élément générique » d'un type (ticket 4a43e2d2) : propre à
# Ossie, le composant ne le rend à aucun délégué (il pose l'élément lui-même).
GENERIC_TOOL = "generique:"


def view_allows(vp: Viewpoint | None, base: ArchimateType | None) -> bool:
    """Ce qu'une vue admet, pour la boîte à outils comme pour le collage (ticket 5c7290d2) :
    un type de l'espace dont le type ArchiMate est connu et, si la vue a un point de vue,
    permis par lui."""
    return base is not None and (vp is None or vp.allows(base.name))


def toolbox(
    space: Cartographie,
    viewpoint: str = "",
    cat: Catalog | None = None,
    elements: Iterable[str] = (),
    placed: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """La boîte à outils d'une vue : un outil (libellé, pictogramme, identifiant
    `type/CLÉ`, que le composant rend tel quel au délégué de pose) par objet existant
    de l'espace, rangé par type, puis les relations existantes. Le point de vue de la
    vue (s'il en a un) filtre les types. Aucun outil de création d'objet (Gael :
    « juste ceux qui existent déjà ») ; notes et cadres viennent du composant.

    En tête de chaque type d'élément, son élément générique (maquette, ticket 4a43e2d2,
    Gael : « pour chaque type de la boîte à outils ajouter un composant générique
    accroché à aucun objet de la carto ») : il se pose sans appeler Ossie, sous le nom du
    type ; un type sans objet a donc lui aussi son groupe.

    Relations existantes (ticket da6d73de, Gael : « que celles existantes par rapport
    aux éléments qui sont dans le diagramme ») : seulement celles dont la source et la
    cible sont toutes deux parmi les éléments du modèle (`elements`, `type/CLÉ` ou clé
    seule), moins celles déjà posées dans la vue (`placed`). L'écran y passe les
    éléments posés sur la vue courante, pas tous ceux du modèle (Gael : « les relations
    possibles par rapport aux objets sur la zone de travail »). Moins de deux éléments
    distincts, pas de groupe des relations (Gael : « moins de deux objets la liste des
    relations est vide ») : une relation d'un objet vers lui-même n'est pas proposée seule."""
    cat = cat or catalog()
    vp = viewpoints().get(viewpoint) if viewpoint else None
    wanted = {space.resolve(e) or e for e in elements}
    relatable = len(wanted) >= 2
    shown = {space.resolve(p) or p for p in placed}
    groups: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    for ctype in sorted(space.types.values(), key=lambda t: (t.title.casefold(), t.slug)):
        base = cat.get(ctype.archimate)
        if base is None or not view_allows(vp, base):
            continue
        objects = sorted(
            space.objects_of(ctype.slug), key=lambda po: (po[1].name.casefold(), po[1].key)
        )
        if base.is_relation:
            if not relatable:
                continue
            relations += [
                _relation_tool(space, obj, base.icon())
                for _path, obj in objects
                if obj.ref not in shown and set(space.ends(obj)) <= wanted
            ]
        else:
            tools = [_generic_tool(ctype.slug, ctype.title, base)] + [
                {"cle": o.ref, "libelle": o.name or o.key, "icone": base.icon()}
                for _p, o in objects
            ]
            groups.append({"id": ctype.slug, "libelle": ctype.title, "outils": tools})
    if relations:
        relations.sort(key=lambda tool: str(tool["libelle"]).casefold())
        groups.append({"id": RELATIONS_GROUP, "libelle": "", "outils": relations})
    return groups


def _generic_tool(slug: str, title: str, base: ArchimateType) -> dict[str, Any]:
    """L'outil « élément générique » d'un type : son libellé est le nom de l'élément posé."""
    return {
        "cle": f"{GENERIC_TOOL}{slug}",
        "libelle": title or slug,
        "icone": base.icon(),
        "generique": {"type": slug, "archimate": base.name},
    }


def generic_link_types(
    space: Cartographie, source_type: str, target_type: str, cat: Catalog | None = None
) -> list[dict[str, Any]]:
    """Les types de relation d'un lien dessiné seulement (délégué `allowedGenericRelations`,
    ticket 4a43e2d2) : une extrémité au moins est un élément générique, il n'y a donc pas
    deux objets à donner à la fenêtre « Relier ». Ce sont ceux de la règle effective de
    l'espace entre les types des deux extrémités, comme pour un tracé ordinaire ; un type
    inconnu de l'espace n'en permet aucun. Rien n'est créé : le lien n'existe que dans la
    vue."""
    cat = cat or catalog()
    out = []
    for slug in space.effective(source_type, target_type, cat):
        ctype = space.types[slug]
        out.append(
            {
                "type": slug,
                "archimate": ctype.archimate,
                "libelle": ctype.title or slug,
                "schema": space.component_type(slug),
            }
        )
    return out


def attach_choices(
    space: Cartographie, generic_type: str, archimate: str, cat: Catalog | None = None
) -> dict[str, Any]:
    """Les objets auxquels rattacher un élément générique (« Rattacher à un objet », ticket
    4a43e2d2) : ceux des types de l'espace qui reposent sur son type ArchiMate, le type du
    générique en tête, rangés par type (forme de la fenêtre « Rattacher » des processus).
    Un type ArchiMate inconnu ou de relation n'en admet aucun. Rien n'est écrit : l'objet
    choisi revient au composant par la pose."""
    cat = cat or catalog()
    base = cat.get(archimate)
    if base is None or base.is_relation:
        return {"objets": [], "archimate": [], "types": []}
    types = sorted(
        (t for t in space.types.values() if t.archimate == base.name),
        key=lambda t: (t.slug != generic_type, t.title.casefold(), t.slug),
    )
    objects = [
        {"cle": obj.key, "nom": obj.name or obj.key, "type": ctype.slug}
        for ctype in types
        for _p, obj in sorted(
            space.objects_of(ctype.slug), key=lambda po: (po[1].name.casefold(), po[1].key)
        )
    ]
    return {
        "objets": objects,
        "archimate": [{"name": base.name, "label": base.label}],
        "types": [{"slug": t.slug, "title": t.title, "archimate": t.archimate} for t in types],
    }


def _relation_tool(space: Cartographie, obj: CartoObject, icon: str) -> dict[str, Any]:
    """Une relation existante : son nom, puis ses deux extrémités par leur nom."""

    def name(key: str | None) -> str:
        found = space.find(key)
        return found[1].name if found else str(key)

    label = f"{obj.name or obj.key} ({name(obj.source)} → {name(obj.target)})"
    return {"cle": obj.ref, "libelle": label, "icone": icon}


def drop(
    read: DiagramRead, space: Cartographie, key: str, cat: Catalog | None = None
) -> dict[str, Any]:
    """Ce que rend le délégué de pose pour un outil (`type/CLÉ`) : l'objet (chemin
    et contenu), le schéma de son type, et son bloc de règles (règle propre au type,
    sinon celle de son type ArchiMate, sinon la règle par défaut). Refus nommé si
    l'objet n'existe pas."""
    found = space.find(key)
    if found is None:
        raise CartographieError("object_not_found", status=404, key=key)
    path, obj = found
    out: dict[str, Any] = {"objet": {"chemin": path, "data": model_document(space, obj)}}
    ctype = space.types.get(obj.type)
    if ctype is not None:
        out["schemaType"] = {
            "chemin": type_path(ctype.slug),
            "data": space.component_type(ctype.slug),
        }
    block = rule_block(with_default(read.rules or Rules(), space, cat), obj, space, cat)
    if block is not None:
        out["regles"] = block
    return out


# Les raisons d'un refus au collage : l'écran les traduit pour la personne.
PASTE_GONE = "object_not_found"
PASTE_VIEWPOINT = "viewpoint_forbidden"


def paste(
    read: DiagramRead,
    space: Cartographie,
    refs: Iterable[str],
    viewpoint: str = "",
    cat: Catalog | None = None,
) -> dict[str, Any]:
    """Ce que rend le délégué de collage d'urban-archimate (ticket 5c7290d2) pour les
    objets copiés (`type/CLÉ`, ou clé seule) et la vue cible : en une fois, les objets
    acceptés avec les mêmes données que la pose (objet, schéma de son type, bloc de règles
    propre à son type, sans doublon), et les refusés avec leur raison — objet qui n'existe
    plus, type que la vue n'admet pas (`view_allows`, la règle de la boîte à outils).
    Comme la pose, rien n'est écrit : coller pose dans la vue les objets qui existent."""
    cat = cat or catalog()
    vp = viewpoints().get(viewpoint) if viewpoint else None
    rules = with_default(read.rules or Rules(), space, cat)
    objects: list[dict[str, Any]] = []
    schemas: dict[str, dict[str, Any]] = {}
    blocks: dict[str, dict[str, dict[str, Any]]] = {"elements": {}, "relationships": {}}
    refused: list[dict[str, Any]] = []
    for ref in dict.fromkeys(refs):
        found = space.find(ref)
        if found is None:
            refused.append({"ref": ref, "code": PASTE_GONE})
            continue
        path, obj = found
        ctype = space.types.get(obj.type)
        base = cat.get(ctype.archimate) if ctype is not None else None
        if not view_allows(vp, base):
            refused.append({"ref": ref, "code": PASTE_VIEWPOINT, "point_de_vue": viewpoint})
            continue
        objects.append({"ref": ref, "chemin": path, "data": model_document(space, obj)})
        if ctype is None or ctype.slug in schemas:
            continue
        schemas[ctype.slug] = {
            "chemin": type_path(ctype.slug),
            "data": space.component_type(ctype.slug),
        }
        is_relation = _is_relation(space, cat, obj)
        block = _type_block(rules, obj.type, is_relation, space)
        if block is not None:
            section = "relationships" if is_relation else "elements"
            blocks[section][str(block.get("type"))] = block
    return {
        "objects": objects,
        "schemas": list(schemas.values()),
        "rules": {section: list(by_type.values()) for section, by_type in blocks.items()},
        "refused": refused,
    }


def _end_info(space: Cartographie, ref: str) -> dict[str, Any]:
    obj = space.objects[ref][1]
    ctype = space.types.get(obj.type)
    return {
        "ref": ref,
        "cle": obj.key,
        "nom": obj.name or obj.key,
        "type_title": ctype.title if ctype else obj.type,
        "archimate": space.archimate(ref),
    }


def connect_choices(
    read: DiagramRead, space: Cartographie, source: str, target: str, cat: Catalog | None = None
) -> dict[str, Any]:
    """Ce que montre la fenêtre « Relier » (délégué `connect` d'urban-archimate, ticket
    b7e31e48), quand on relie deux objets du diagramme (`type/CLÉ` ou clé seule) :

    - les relations existantes de la source vers la cible, avec leur document tel que
      le reçoit le composant (extrémités en clé seule). Seulement dans le sens tiré
      (bug b064d1cb, Gael : « la fenêtre affiche également des flux qui vont dans
      l'autre sens, c'est un bug ») : celles de la cible vers la source se retrouvent
      en tirant la liaison dans l'autre sens. `sens` reste dans la réponse (toujours
      « direct ») pour ne pas rompre le contrat du composant ;
    - les schémas et blocs de règles propres des types de relation en jeu (ceux des
      relations existantes et ceux que l'on peut créer de la source vers la cible) ;
    - les clés déjà prises dans chacun de ces types (clé proposée d'une nouvelle).

    Rien n'est écrit : une relation nouvelle est écrite à l'enregistrement du modèle.
    Refus nommé si l'un des deux objets n'existe pas."""
    cat = cat or catalog()
    ends: list[str] = []
    for given in (source, target):
        found = space.resolve(given)
        if found is None:
            raise CartographieError("object_not_found", status=404, key=given)
        ends.append(found)
    src, dst = ends
    existing = []
    for ref, (path, obj) in space.objects.items():
        between = space.ends(obj)
        if obj.source is None or between != (src, dst):
            continue
        ctype = space.types.get(obj.type)
        existing.append(
            {
                "ref": ref,
                "cle": obj.key,
                "nom": obj.name or obj.key,
                "type": obj.type,
                "type_title": ctype.title if ctype else obj.type,
                "archimate": space.archimate(ref),
                "sens": "direct",
                "objet": {"chemin": path, "data": model_document(space, obj)},
            }
        )
    existing.sort(key=lambda e: (str(e["nom"]).casefold(), str(e["ref"])))
    creatable = [t.slug for t in space.relation_types(src, dst, cat)]
    slugs = [s for s in dict.fromkeys([str(e["type"]) for e in existing] + creatable)]
    rules = with_default(read.rules or Rules(), space, cat)
    blocks = [_type_block(rules, slug, True, space) for slug in slugs]
    return {
        "source": _end_info(space, src),
        "cible": _end_info(space, dst),
        "existantes": existing,
        "schemasType": [
            {"chemin": type_path(slug), "data": space.component_type(slug)}
            for slug in slugs
            if slug in space.types
        ],
        "regles": [b for b in dict((id(b), b) for b in blocks if b is not None).values()],
        "cles": {slug: sorted(o.key for _p, o in space.objects_of(slug)) for slug in slugs},
    }


# --- Enregistrer depuis le composant (ticket c3dd045c) ------------------------------------


@dataclass(frozen=True)
class ObjectChange:
    """Un objet modifié dans l'inspecteur du diagramme (ticket 5468fbed) : son nom, sa
    documentation et ses propriétés ; la clé, le type et les extrémités ne changent pas."""

    ref: str
    name: str
    documentation: str
    properties: dict[str, Any]


def save_changed_objects(
    root: Path,
    changes: list[ObjectChange],
    cat: Catalog,
    refuse: Callable[[Path, CartoObject], None] | None = None,
) -> None:
    """Écrit les objets modifiés dans l'inspecteur, avec les contrôles de leur fiche
    (`save_object`) : un refus nomme l'objet (« model_object_refused »). `refuse` : le
    refus des verrous d'objet, passé par la route (voir `save_drawing`)."""
    if not changes:
        return
    space = read_cartographie(root, cat)
    for change in changes:
        current = space.objects.get(change.ref)
        if current is None:
            raise CartographieError(
                "model_object_refused", status=404, key=change.ref, reason="object_not_found"
            )
        existing = current[1]
        obj = replace(
            existing,
            name=change.name.strip(),
            documentation=change.documentation,
            properties=change.properties,
        )
        try:
            # Bug 8e3d90ce : l'inspecteur du diagramme écrit le même fichier que la fiche,
            # qui refuse toute modification d'un objet verrouillé ; sans ce refus, il
            # contournait le verrou (Gael, 06/12/2026 : « le diagram ne permet que de le
            # pointer »). Demandé sur l'objet tel qu'il est écrit : c'est lui qui porte
            # le verrou, pas la modification reçue.
            if refuse is not None:
                refuse(root, existing)
            save_object(root, obj, create=False, cat=cat)
        except CartographieError as exc:
            raise CartographieError(
                "model_object_refused",
                status=exc.status,
                problems=exc.problems,
                key=change.ref,
                reason=exc.code,
            ) from None


def save_drawing(
    root: Path,
    slug: str,
    modele: Any,
    graphique: Any,
    new_relations: list[Any],
    cat: Catalog | None = None,
    changes: list[ObjectChange] | None = None,
    prune: bool = False,
    refuse_relation: Callable[[Path, CartoObject], None] | None = None,
    refuse_object: Callable[[Path, CartoObject], None] | None = None,
    provisional: Iterable[str] = (),
) -> tuple[list[str], list[Problem]]:
    """Enregistre ce que rend le composant : les nouvelles relations tracées (chacune
    créée comme tout objet : clé unique, schéma du type, relation permise), puis le
    modèle tel quel, les documents des nouvelles relations ajoutés, et son graphique,
    après les contrôles du format. Rend les clés créées et les avertissements.

    `changes` : les objets modifiés dans l'inspecteur du diagramme (ticket 5468fbed),
    écrits d'abord, avec les contrôles de leur fiche.

    Une nouvelle relation refusée l'est avec sa clé (« model_relation_refused »), un
    objet modifié refusé aussi (« model_object_refused ») ; l'appelant écrit tout dans
    une seule opération du brouillon, si bien qu'un refus, à quelque étape que ce
    soit, n'écrit rien.

    `prune` : retirer d'abord les éléments disparus de la cartographie (bouton
    « Retirer les éléments disparus », ticket c152f66b) ; sans lui, un modèle qui en
    cite est refusé (« model_invalid ») avec leur liste en `disparus`.

    `refuse_relation` : le refus des verrous d'objet (ticket fb3e6ee5), passé par la route.
    Il vit dans `type_lock_rules`, qui lit la provenance des imports, laquelle importe ce
    module : l'importer ici ferait un cycle d'imports. `refuse_object` : le même refus pour
    un objet de `changes` (bug 8e3d90ce), passé de la même façon. Sans eux (appelant qui
    n'est pas l'écran), aucun verrou n'est contrôlé.

    `provisional` (ticket 51f4a51c) : les clés des nouvelles relations que l'écran a
    posées faute de mieux, le type ayant une règle d'identifiant active. Voir
    `_provisional_key` ; la clé calculée remplace la provisoire dans le modèle. Une clé
    calculée par un champ calculé du type (ticket b9423b1a) remplace de même la clé
    envoyée : une relation tracée porte la clé d'une relation créée sur sa fiche."""
    cat = cat or catalog()
    path = diagram_path(slug)
    if not is_valid_slug(slug) or not (root / path).is_file():
        raise CartographieError("model_not_found", status=404, slug=slug)
    problems = _shape("model", path, modele)
    problems += _shape("graphic", graphic_path(slug), graphique)
    if problems:
        raise CartographieError("model_invalid", problems=problems)
    save_changed_objects(root, changes or [], cat, refuse_object)
    # Le composant désigne les extrémités d'une nouvelle relation par la clé de leur
    # nœud : on la lit par les documents du modèle rendu (ticket 421832ee).
    space = read_cartographie(root, cat)
    by_path = {p: o for p, o in space.objects.values()}
    refs = {by_path[d].key: by_path[d].ref for d in diagram_from(modele).documents if d in by_path}
    created: list[CartoObject] = []
    asked = set(provisional)
    # Combien de nouvelles relations portent chaque clé : une clé provisoire portée aussi par
    # une autre nouvelle relation (clé choisie) serait renommée chez elle aussi.
    drawn = Counter(str(d.get("cle") or "") for d in new_relations if isinstance(d, dict))
    # Clé provisoire -> clé calculée (ticket 51f4a51c), appliqué d'un coup au modèle.
    renamed: dict[str, str] = {}
    for index, data in enumerate(new_relations):
        relation = _new_relation(data, index)
        relation = replace(
            relation,
            source=refs.get(relation.source or "", relation.source),
            target=refs.get(relation.target or "", relation.target),
        )
        temporary = relation.key if _provisional_key(space, relation, asked) else None
        sent = relation.key
        try:
            # Gael, 06/12/2026 (ticket fb3e6ee5) : le verrou ne fige pas l'objet dans un
            # diagramme (le poser, le déplacer, le retirer d'une vue restent libres), mais
            # une relation créée vers un objet verrouillé est refusée, comme sur la fiche.
            if refuse_relation is not None:
                refuse_relation(root, relation)
            if temporary is not None:
                _refuse_provisional(space, temporary, renamed, drawn)
                # Sans clé : `save_object` la fait calculer par la règle du type, comme une
                # création depuis la fiche (même contrôle d'unicité, mêmes refus).
                relation = replace(relation, key="")
            relation = save_object(root, relation, create=True, cat=cat)
            if temporary is None and relation.key != sent:
                # Clé calculée par un champ calculé du type (cause commune n° 5, ticket
                # b9423b1a) : comme une clé provisoire, la clé envoyée est remplacée partout
                # où le modèle la cite, donc elle ne doit citer rien d'autre. Le refus
                # arrive après l'écriture de la relation : l'appelant n'écrit rien.
                _refuse_provisional(space, sent, renamed, drawn)
                temporary = sent
        except CartographieError as exc:
            raise CartographieError(
                "model_relation_refused",
                status=exc.status,
                problems=exc.problems,
                key=temporary or sent,
                reason=exc.code,
                name=relation.name,
                **_rule_refusal(exc),
            ) from None
        if temporary is not None:
            renamed[temporary] = relation.key
        created.append(relation)
    diagram = _with_keys(diagram_from(modele), renamed, {r.key: r.type for r in created})
    for relation in created:
        document = object_path(relation.type, relation.key)
        if document not in diagram.documents:
            diagram.documents.append(document)
    if prune:  # geste de la personne : « Retirer les éléments disparus » (ticket c152f66b)
        current = read_cartographie(root, cat)
        gone = vanished(diagram, current)
        # Les documents absents non retenus partent aussi (ticket 246a3bfb) : sans eux, le
        # contrôle d'enregistrement refuserait encore le modèle que le geste devait réparer.
        diagram = prune_vanished(diagram, gone, stray_documents(diagram, current, gone))
    try:
        warnings = save_diagram(root, slug, diagram, graphic_from(graphique), create=False, cat=cat)
    except CartographieError as exc:
        # Un objet supprimé pendant que le modèle était ouvert : le refus nomme les
        # éléments disparus, pour que l'écran propose de les retirer au lieu d'un code.
        gone = (
            vanished(diagram, read_cartographie(root, cat)) if exc.code == "model_invalid" else []
        )
        if gone:
            raise CartographieError(
                "model_invalid", problems=exc.problems, disparus=[v.payload() for v in gone]
            ) from None
        raise
    return [relation.key for relation in created], warnings


def _provisional_key(space: Cartographie, relation: CartoObject, asked: set[str]) -> bool:
    """Ticket 51f4a51c (décision 4 de Gael, 11/12/2026 : « les relations dessinées dans un
    diagramme ArchiMate suivent la règle d'identifiant du type »). Le contrat du composant
    exige une `cle` pour chaque nouvelle relation, bien avant l'enregistrement : l'écran en
    pose une provisoire et la nomme à part (`cles_provisoires`), sans toucher au contrat.

    Une liste à part plutôt qu'une forme de clé réservée : toute clé reste une clé
    possible, et un appelant qui envoie une clé choisie, sans la dire provisoire, la garde
    (décision 1 de Gael). Provisoire mais type sans règle active (règle coupée entre le
    dessin et l'enregistrement) : la clé reçue est gardée, comme une clé saisie."""
    return (
        bool(relation.key)
        and relation.key in asked
        and active_rule(space, relation.type) is not None
    )


def _refuse_provisional(
    space: Cartographie, key: str, renamed: dict[str, str], drawn: Mapping[str, int]
) -> None:
    """Une clé provisoire est remplacée partout où le modèle la cite (`_with_keys`) : elle
    ne doit donc citer rien d'autre. Déjà la clé d'un objet de la cartographie (le modèle
    peut citer une relation existante par cette clé), ou celle d'une autre nouvelle relation
    du même envoi : refusée, plutôt que de renommer par erreur une autre citation."""
    existing = any(o.key == key for _p, o in space.objects.values())
    if existing or key in renamed or drawn.get(key, 0) > 1:
        raise CartographieError("object_key_taken", status=409, key=key)


def _rule_refusal(exc: CartographieError) -> dict[str, object]:
    """Les précisions d'un refus de la règle d'identifiant (ticket 51f4a51c), pour que
    l'écran dise pourquoi la clé n'a pas pu être calculée, comme la fiche. `key` y est la
    clé obtenue par la règle : rendue en `rule_key`, `key` restant celle de la relation."""
    if not exc.code.startswith("key_rule_"):
        return {}
    out = {
        k: exc.detail[k]
        for k in ("type", "rule_code", "detail", "message", "attempts")
        if k in exc.detail
    }
    if "key" in exc.detail:
        out["rule_key"] = exc.detail["key"]
    return out


def _with_keys(diagram: Diagram, renamed: Mapping[str, str], types: Mapping[str, str]) -> Diagram:
    """Le modèle où chaque clé provisoire est remplacée par la clé calculée (ticket
    51f4a51c) : la liste des relations, la connexion de chaque vue (toutes les vues : une
    relation peut figurer sur plusieurs), les libellés par culture, et un document qui
    citerait le fichier provisoire. Le graphique n'est pas touché : il range les connexions
    par leur identifiant de vue, jamais par la clé de la relation.

    Remplacement simultané (une citation lue une seule fois dans `renamed`) et non clé par
    clé : la clé calculée d'une relation peut être la clé provisoire d'une autre du même
    envoi ; renommer l'une après l'autre les inverserait."""
    if not renamed:
        return diagram

    def key(value: str) -> str:
        return renamed.get(value, value)

    paths = {
        object_path(types[new], old): object_path(types[new], new) for old, new in renamed.items()
    }
    return replace(
        diagram,
        documents=[paths.get(d, d) for d in diagram.documents],
        relationships=[key(k) for k in diagram.relationships],
        views=[
            replace(
                view,
                connections=[
                    replace(c, relationship=key(c.relationship)) if c.relationship else c
                    for c in view.connections
                ],
            )
            for view in diagram.views
        ],
        culture_labels={
            culture: {key(k): text for k, text in by_key.items()}
            for culture, by_key in diagram.culture_labels.items()
        },
    )


def _new_relation(data: Any, index: int) -> CartoObject:
    """Une nouvelle relation rendue par le composant (forme d'un objet du contrat)."""
    key = str(data.get("cle") or "") if isinstance(data, dict) else ""
    problems = _shape("relation", f"nouvellesRelations[{index}]", data)
    if problems:
        raise CartographieError(
            "model_relation_refused", problems=problems, key=key, reason="relation_invalid"
        )
    properties = data.get("proprietes")
    return CartoObject(
        key=data["cle"],
        type=data["type"],
        name=str(data.get("nom") or "").strip(),
        documentation=str(data.get("documentation") or ""),
        properties=properties if isinstance(properties, dict) else {},
        source=data.get("source"),
        target=data.get("cible"),
    )


# --- Le modèle hydraté (entrée du composant) ----------------------------------------------


def hydrate(read: DiagramRead, space: Cartographie, cat: Catalog | None = None) -> dict[str, Any]:
    """Le modèle hydraté que reçoit `urban-archimate` : chaque référence (règles,
    graphique, schémas des types présents, objets) porte son contenu en `data`.

    Un modèle « à nettoyer » s'ouvre quand même : un document sans objet retenu n'est
    pas transmis (le composant le refuserait), et l'enregistrement le retire du
    modèle. Un modèle qui cite des objets disparus de la cartographie s'ouvre aussi
    (ticket c152f66b) : chacun est transmis sous un document de remplacement, et
    nommé dans `disparus` ; l'écran le signale et propose de le retirer. Tout autre
    problème refuse l'ouverture (« model_invalid », avec eux)."""
    if read.diagram is None or read.rules is None:
        raise CartographieError("model_invalid", status=409, problems=read.errors, slug=read.slug)
    diagram = read.diagram
    gone = vanished(diagram, space)
    # Ticket 246a3bfb : un document chargé sans clé retenue dont l'objet a été supprimé
    # ne bloque pas plus l'ouverture qu'avant la suppression (il n'est pas transmis).
    stray = stray_documents(diagram, space, gone)
    blocking = [p for p in read.errors if p.code not in CLEANED_ON_OPEN]
    if gone or stray:
        # Les problèmes qui restent une fois les disparus retirés : seuls ceux-là
        # refusent l'ouverture ; ceux des autres fichiers (règles) sont gardés tels quels.
        pruned = prune_vanished(diagram, gone, stray)
        others = [p for p in blocking if p.path != read.path]
        rest = check_diagram(pruned, read.path, read.slug, space, cat or catalog())
        blocking = others + [p for p in rest if p.code not in CLEANED_ON_OPEN]
    if blocking:
        raise CartographieError("model_invalid", status=409, problems=blocking, slug=read.slug)
    by_path = {p: o for p, o in space.objects.values()}
    retained = set(diagram.elements) | set(diagram.relationships)
    gone_keys = {v.key for v in gone}
    objects = [
        (doc, by_path[doc])
        for doc in diagram.documents
        if doc in by_path and by_path[doc].key in retained and by_path[doc].key not in gone_keys
    ]
    replacements, undrawn = placeholders(diagram, gone, set(space.types))
    used = list(
        dict.fromkeys(
            [obj.type for _doc, obj in objects] + [d["data"]["type"] for d in replacements]
        )
    )
    out: dict[str, Any] = {"id": diagram.id}
    if diagram.name:
        out["nom"] = diagram.name
    if diagram.description:
        out["description"] = diagram.description
    rules = with_default(read.rules, space)  # jamais sans bloc `defaut`
    out["regles"] = {"chemin": diagram.rules, "data": rules.document()}
    out["graphique"] = {"chemin": diagram.graphic, "data": read.graphic.document()}
    out["types"] = [
        {"chemin": type_path(slug), "data": space.component_type(slug)}
        for slug in used
        if slug in space.types
    ]
    out["documents"] = [
        {"chemin": doc, "data": model_document(space, obj)} for doc, obj in objects
    ] + replacements
    shown = prune_vanished(diagram, [v for v in gone if v.key in undrawn]) if undrawn else diagram
    # Les cultures passent telles quelles : le composant (0.13.0) dessine lui-même la culture
    # affichée et marque ce qui n'est pas traduit (ticket cde9907e). Écarté : renommer les
    # objets ici, ce qui ferait prendre une traduction pour le nom d'origine.
    # La légende aussi (ticket 87a8eec1) : le composant dessine pastilles et cartouche.
    stored = model_legend.cleaned(model_cultures.cleaned(shown)).document()
    for key in ("elements", "relationships", "vues", *model_cultures.KEYS, model_legend.KEY):
        if key in stored:
            out[key] = stored[key]
    if gone:
        out["disparus"] = [{**v.payload(), "dessine": v.key not in undrawn} for v in gone]
    return out
