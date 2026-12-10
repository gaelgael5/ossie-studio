"""Diagrammes entité-relation des datasets (epic docflow dfd37035 « Diagrammes de classes et de
datasets » : tickets ca36a0b8, 5d908702, 947f7416 et 579e0064).

Décision validée par Gael : **le domaine Ossie fait foi**. Un diagramme n'est qu'une vue des
datasets et de leurs liens : le texte Mermaid (`erDiagram`) est **généré** ici à chaque
ouverture et n'est **jamais stocké**. Le composant `<urban-class>` le dessine ; seule la mise
en page (la position des boîtes) se range, à part (`domains/documents.py`, `read_layout`).

Trois diagrammes, écrits par le même code (`er_diagram`) :

- le **domaine entier** (`domain_diagram`, ticket ca36a0b8) : tous ses datasets ;
- **un dataset et ses voisins directs** (`dataset_diagram`, ticket 947f7416, décision 7 de
  l'epic) : les datasets du même domaine reliés à lui par une relation ou une référence ;
- un **diagramme ajouté** à un domaine (`chosen_diagram`, ticket 579e0064) : des datasets
  choisis dans ce domaine et dans d'autres, et des liens propres au diagramme.

Ce qui est écrit :

- **boîtes par référence** (décision 1 de l'epic) : une entité par dataset, sans attribut
  dans le texte ; l'annexe la marque `contenu: reference` avec la référence du dataset
  (`reference: {cle, type, nom}`), et le composant demande le contenu à son délégué
  `schemaResolver`, à qui Ossie rend le JSON Schema du dataset (`dataset_schema`). Son
  identifiant est un nom Mermaid sûr tiré du nom du dataset (`diagram_text.box_id`) ; son
  libellé est le nom du dataset, suivi de « (virtuel) » pour un dataset virtuel ;
- **une relation par relationship** : `from` (côté plusieurs) `}o--||` `to` (côté un), trait
  plein, libellé = nom de la relationship ;
- **une liaison par référence** (décision 8 de l'epic) : trait pointillé (`..`, la forme
  « non identifiante » de Mermaid), pour la distinguer à l'œil d'une relation ; libellé = nom
  de la référence ; les bouts suivent sa cardinalité (`n:1` → `}o..||`, `1:n` → `||..o{`) ;
- **un lien propre au diagramme** (ticket 579e0064) : trait pointillé lui aussi, libellé
  donné par la personne (le composant n'a que ces deux traits, encore en 1.1.0 : son annexe
  ne porte pas de style de relation ; un troisième rendu l'attend, ticket urban-class
  5d462997).

La place de chaque boîte se range sous sa **clé de rangement** (`place` de chaque entité
servie, ticket 2edcc93e) : l'écran qui déplace les boîtes l'envoie telle quelle, sans
dépendre de l'identifiant Mermaid, qui change si un autre dataset prend le même nom sûr.

Chaque liaison est précédée de son identifiant `%% @r-…`, calculé d'après sa nature et son
nom : le même d'un chargement à l'autre.

Ce module ne lit ni n'écrit aucun fichier : les domaines viennent de `domains/documents.py`,
seule porte de lecture et d'écriture des fichiers d'un domaine.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ossie_studio.diagram_text import (
    EXTEND_VERSION,
    INDENT,
    box_id,
    box_label,
    position_of,
    quoted,
    relation_id,
)
from ossie_studio.domains.documents import Dataset, Domain, Reference, Relationship

ER_HEADER = "erDiagram"
# Relationship Ossie : `from` porte la clé étrangère (côté plusieurs), `to` est le côté un.
# Même écriture que celle du composant quand on trace de `from` vers `to` (ticket 992b59ae
# du backlog `urban-class` : « FROM }o--|| TO »).
MANY_TO_ONE = "}o--||"
# Trait d'une relation (identifiante) et d'une référence ou d'un lien du diagramme (non
# identifiante, dessinée en pointillé par le composant).
SOLID = "--"
DOTTED = ".."
# Bouts d'une liaison entité-relation : côté gauche (`from`) puis côté droit (`to`).
_LEFT = {"1": "||", "n": "}o"}
_RIGHT = {"1": "||", "n": "o{"}
# Annexe du composant : la boîte tire son contenu de l'objet référencé.
CONTENT_REFERENCE = "reference"
# Type de l'objet référencé (`reference.type`) : un dataset d'un domaine.
REFERENCE_DATASET = "dataset"
VIRTUAL_MARK = "(virtuel)"
MISSING_MARK = "(introuvable)"
KEY_PRIMARY = "PK"
KEY_FOREIGN = "FK"
KEY_UNIQUE = "UK"
# Natures d'une liaison du diagramme.
LINK_RELATIONSHIP = "relationship"
LINK_REFERENCE = "reference"
LINK_DIAGRAM = "link"

# Mots que la grammaire `erDiagram` de Mermaid lit comme autre chose qu'un nom d'entité
# (sans tenir compte de la casse). Vérifié contre Mermaid 11.17.2.
_RESERVED_ENTITIES = frozenset(
    (
        "erdiagram direction style classdef class subgraph end title acctitle accdescr "
        "one many to only zero optionally u o"
    ).split()
)

# Type Ossie d'un champ (`documents.DATATYPES`) → ce qu'en dit un JSON Schema. Le composant
# en tire le type qu'il affiche (`type` et `format`) ; `Opaque` (structure ou type non
# interprété) n'a pas d'équivalent : il passe en `object`. Un champ sans type n'en déclare
# pas.
_JSON_TYPES: dict[str, dict[str, str]] = {
    "String": {"type": "string"},
    "Integer": {"type": "integer"},
    "Decimal": {"type": "number"},
    "Float": {"type": "number", "format": "double"},
    "Boolean": {"type": "boolean"},
    "Date": {"type": "string", "format": "date"},
    "Time": {"type": "string", "format": "time"},
    "DateTime": {"type": "string", "format": "date-time"},
    "DateTimeTz": {"type": "string", "format": "date-time"},
    "Opaque": {"type": "object"},
}


def dataset_key(domain: str, dataset: str) -> str:
    """Clé d'un dataset dans Ossie, portée par `reference.cle` : `<domaine>/<dataset>`. Un
    nom de domaine n'a pas de `/` et un dataset est unique dans son domaine : la clé désigne
    un seul dataset de la branche."""
    return f"{domain}/{dataset}"


def split_dataset_key(key: str) -> tuple[str, str] | None:
    """(domaine, dataset) d'une clé de dataset, None si ce n'en est pas une."""
    domain, found, dataset = key.partition("/")
    return (domain, dataset) if found and domain and dataset else None


def dataset_label(dataset: Dataset) -> str:
    """Libellé de l'entité : le nom du dataset, un dataset virtuel étant marqué."""
    return dataset.name if dataset.consultable else f"{dataset.name} {VIRTUAL_MARK}"


def _foreign_columns(domain: Domain) -> dict[str, set[str]]:
    foreign: dict[str, set[str]] = {}
    for rel in domain.relationships:
        foreign.setdefault(rel.from_dataset, set()).update(rel.from_columns)
    return foreign


def dataset_schema(domain: Domain, dataset: Dataset) -> dict[str, Any]:
    """Le JSON Schema d'un dataset, tel que le délégué `schemaResolver` du composant le
    rend : `title` = libellé de l'entité, une propriété par champ dans l'ordre du dataset,
    son type, sa description (le composant la montre en commentaire de l'attribut), et
    `x-keys` pour ses clés (`PK` : clé primaire déclarée ;
    `FK` : colonne `from_columns` d'une relationship du dataset ; `UK` : colonne d'une clé
    unique). `x-ossie-type` garde le type Ossie tel qu'il est écrit."""
    primary = set(dataset.primary_key)
    foreign = _foreign_columns(domain).get(dataset.name, set())
    unique = {column for key in dataset.unique_keys for column in key}
    properties: dict[str, Any] = {}
    for field in dataset.fields:
        prop: dict[str, Any] = dict(_JSON_TYPES.get(field.datatype, {}))
        if field.datatype:
            prop["x-ossie-type"] = field.datatype
        if field.description:
            prop["description"] = field.description
        keys = [
            key
            for key, members in (
                (KEY_PRIMARY, primary),
                (KEY_FOREIGN, foreign),
                (KEY_UNIQUE, unique),
            )
            if field.name in members
        ]
        if keys:
            prop["x-keys"] = keys
        properties[field.name] = prop
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": dataset_label(dataset),
        "type": "object",
        "properties": properties,
    }


def reference_ends(reference: Reference) -> str:
    """Les bouts d'une liaison de référence, d'après sa cardinalité (`n:1`, `1:n`, `1:1`,
    `n:n`) ; sans cardinalité lisible, d'après sa nature : un champ vise un seul objet, une
    liste ou un dictionnaire en vise plusieurs."""
    left, sep, right = reference.cardinality.replace(" ", "").lower().partition(":")
    left, right = left.replace("*", "n"), right.replace("*", "n")
    if not sep or left not in _LEFT or right not in _RIGHT:
        left, right = ("1", "n") if reference.kind in ("list", "map") else ("n", "1")
    return f"{_LEFT[left]}{DOTTED}{_RIGHT[right]}"


@dataclass(frozen=True)
class DiagramEntity:
    """Une entité du diagramme et le dataset qu'elle montre."""

    id: str  # nom Mermaid de l'entité : l'identifiant de la boîte dans le composant
    domain: str
    dataset: str
    consultable: bool
    key: str  # clé du dataset, portée par `reference.cle`
    # Le dataset existe-t-il ? Faux pour un dataset choisi dans un diagramme ajouté puis
    # retiré de son domaine (ticket 579e0064) : boîte vide marquée « (introuvable) ».
    found: bool = True


@dataclass(frozen=True)
class DiagramRelation:
    """Une liaison du diagramme et ce qu'elle montre : une relationship ou une référence
    d'un domaine, ou un lien propre au diagramme (`name` = son libellé)."""

    id: str  # `r-…`, écrit dans le texte (`%% @r-…`)
    kind: str  # relationship | reference | link
    name: str
    domain: str  # domaine de la relationship ou de la référence ; vide pour un lien
    source: str  # clé du dataset de départ
    target: str  # clé du dataset d'arrivée


@dataclass(frozen=True)
class DomainDiagram:
    """Un diagramme : son texte Mermaid, et la correspondance entre les identifiants du
    composant et ce qu'ils montrent (l'écran en a besoin pour ouvrir le bon dataset au
    clic). `places` : la clé sous laquelle se range la position de chaque boîte (le nom du
    dataset dans un diagramme d'un seul domaine, sa clé ailleurs) → identifiant."""

    mermaid: str
    entities: tuple[DiagramEntity, ...] = ()
    relations: tuple[DiagramRelation, ...] = ()
    # Liaisons non dessinées : un de leurs datasets n'est pas dans le domaine (fichier
    # écrit à la main ; `check_domain` les refuse à l'écriture).
    skipped: tuple[str, ...] = ()
    # Empreinte de ce que le diagramme montre, contenu des datasets compris : elle change
    # dès qu'un dataset, un champ ou un lien change. L'écran la compare à celle du
    # diagramme ouvert pour dire « le modèle a changé ».
    revision: str = ""
    places: tuple[tuple[str, str], ...] = ()
    # L'empreinte entière, dont `revision` est le début : celle d'un cliché exposé (ticket
    # 91a40b5e) la reprend, une collision y ferait garder une image périmée.
    digest: str = ""

    def ids(self) -> dict[str, str]:
        """Clé de rangement d'une boîte → identifiant de son entité."""
        return dict(self.places)

    def extend(self, positions: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """L'annexe à donner au composant avec le texte : chaque entité tire son contenu du
        dataset qu'elle référence, et porte la position rangée pour elle s'il y en a une.
        Une position dont la boîte n'est plus dans le diagramme n'y est pas : la boîte
        nouvelle est placée par le composant (contrat, `annexe.positions`)."""
        found = positions or {}
        place_of = {box: place for place, box in self.places}
        items: dict[str, Any] = {}
        for e in self.entities:
            entry: dict[str, Any] = {}
            if e.found:
                entry["contenu"] = CONTENT_REFERENCE
                entry["reference"] = {"cle": e.key, "type": REFERENCE_DATASET, "nom": e.dataset}
            position = position_of(found.get(place_of.get(e.id, "")))
            if position is not None:
                entry["position"] = position
            items[e.id] = entry
        return {"version": EXTEND_VERSION, "items": items}

    def positions(self, extend: Any) -> dict[str, dict[str, float | int]]:
        """Les positions à ranger, par clé de rangement, d'après l'annexe rendue par le
        composant. Tout le reste de l'annexe est ignoré : le diagramme ne possède en propre
        que sa mise en page."""
        items = extend.get("items") if isinstance(extend, Mapping) else None
        if not isinstance(items, Mapping):
            return {}
        out: dict[str, dict[str, float | int]] = {}
        for place, box in self.places:
            entry = items.get(box)
            position = position_of(entry.get("position")) if isinstance(entry, Mapping) else None
            if position is not None:
                out[place] = position
        return out

    def payload(self, positions: Mapping[str, Any] | None = None) -> dict[str, Any]:
        place_of = {box: place for place, box in self.places}
        return {
            "mermaid": self.mermaid,
            "extend": self.extend(positions),
            "entities": [
                {
                    "id": e.id,
                    "domain": e.domain,
                    "dataset": e.dataset,
                    "consultable": e.consultable,
                    "key": e.key,
                    "found": e.found,
                    # Clé sous laquelle l'écran range la place de cette boîte (2edcc93e).
                    "place": place_of.get(e.id, ""),
                }
                for e in self.entities
            ],
            "relations": [
                {
                    "id": r.id,
                    "kind": r.kind,
                    "name": r.name,
                    "domain": r.domain,
                    "from": r.source,
                    "to": r.target,
                }
                for r in self.relations
            ],
            "skipped": list(self.skipped),
            "revision": self.revision,
        }


@dataclass(frozen=True)
class Box:
    """Une boîte à dessiner : un dataset d'un domaine, ou un dataset introuvable."""

    domain: str
    dataset: str
    found: Dataset | None
    place: str  # clé de rangement de sa position


@dataclass(frozen=True)
class HandLink:
    """Un lien propre à un diagramme ajouté (ticket 579e0064) : purement graphique, il relie
    deux datasets (par leur clé) et ne s'écrit jamais dans un domaine."""

    source: str
    target: str
    label: str = ""


def _digest(mermaid: str, schemas: Mapping[str, Any]) -> str:
    text = json.dumps({"mermaid": mermaid, "schemas": schemas}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def er_diagram(
    boxes: Sequence[Box],
    domains: Mapping[str, Domain],
    hand_links: Iterable[HandLink] = (),
    whole: Mapping[str, Domain] | None = None,
    home: str | None = None,
) -> DomainDiagram:
    """Le diagramme entité-relation de ces boîtes : leurs entités, dans l'ordre donné, puis
    les relationships et les références de leurs domaines dont les deux bouts sont dessinés,
    puis les liens propres au diagramme. Une relationship ou une référence dont un bout
    n'est pas dans son domaine est nommée dans `skipped`. `whole` : les domaines entiers,
    quand `domains` n'en garde qu'une partie — l'empreinte porte le schéma que rendra le
    délégué, calculé sur le domaine entier. `home` : le domaine du diagramme ; le libellé
    d'une boîte d'un autre domaine commence par le nom de son domaine."""
    taken: set[str] = set()
    ids: dict[str, str] = {}
    entities: list[DiagramEntity] = []
    lines = [ER_HEADER]
    for box in boxes:
        key = dataset_key(box.domain, box.dataset)
        if key in ids:
            continue
        ids[key] = box_id(box.dataset, taken, _RESERVED_ENTITIES, "D")
        if box.found is not None:
            label = dataset_label(box.found)
        else:
            label = f"{box.dataset} {MISSING_MARK}"
        if home is not None and box.domain != home:
            label = f"{box.domain} / {label}"
        consultable = box.found.consultable if box.found is not None else True
        exists = box.found is not None
        entities.append(DiagramEntity(ids[key], box.domain, box.dataset, consultable, key, exists))
        lines.append(f"{INDENT}{box_label(ids[key], label)}")

    relations: list[DiagramRelation] = []
    skipped: list[str] = []
    rel_ids: set[str] = set()

    def link(kind: str, name: str, domain: str, source: str, target: str, ends: str) -> None:
        if source not in ids or target not in ids:
            return
        # Une relationship garde l'identifiant calculé sur son nom seul (celui d'avant les
        # références) : la sélection d'une relation survit au passage à cette version.
        seed = name if kind == LINK_RELATIONSHIP else f"{kind}\x00{domain}\x00{name}"
        if kind == LINK_DIAGRAM:
            seed = f"{kind}\x00{source}\x00{target}\x00{name}"
        rid = relation_id(seed, rel_ids)
        relations.append(DiagramRelation(rid, kind, name, domain, source, target))
        lines.append(f"{INDENT}%% @{rid}")
        lines.append(f"{INDENT}{ids[source]} {ends} {ids[target]} : {quoted(name)}")

    shown_domains = list(dict.fromkeys(b.domain for b in boxes if b.found is not None))
    for name in shown_domains:
        domain = domains[name]
        present = {d.name for d in domain.datasets}
        for rel in domain.relationships:
            if rel.from_dataset not in present or rel.to_dataset not in present:
                skipped.append(rel.name)
                continue
            source, target = dataset_key(name, rel.from_dataset), dataset_key(name, rel.to_dataset)
            link(LINK_RELATIONSHIP, rel.name, name, source, target, MANY_TO_ONE)
        for ref in domain.references:
            if ref.from_dataset not in present or ref.to_dataset not in present:
                skipped.append(ref.name)
                continue
            source, target = dataset_key(name, ref.from_dataset), dataset_key(name, ref.to_dataset)
            link(LINK_REFERENCE, ref.name, name, source, target, reference_ends(ref))
    for hand in hand_links:
        link(LINK_DIAGRAM, hand.label, "", hand.source, hand.target, f"||{DOTTED}||")

    mermaid = "\n".join(lines) + "\n"
    schemas = {
        dataset_key(box.domain, box.found.name): dataset_schema(
            (whole or domains)[box.domain], box.found
        )
        for box in boxes
        if box.found is not None
    }
    places = tuple((box.place, ids[dataset_key(box.domain, box.dataset)]) for box in boxes)
    digest = _digest(mermaid, schemas)
    return DomainDiagram(
        mermaid=mermaid,
        entities=tuple(entities),
        relations=tuple(relations),
        skipped=tuple(skipped),
        revision=digest[:16],
        places=tuple(dict.fromkeys(places)),
        digest=digest,
    )


def domain_diagram(domain: Domain) -> DomainDiagram:
    """Le diagramme entité-relation du domaine entier (ticket ca36a0b8). Un domaine sans
    dataset donne l'en-tête seul : l'écran affiche alors son état vide. Les positions s'y
    rangent par nom de dataset (`<domaine>.class.yaml`)."""
    boxes = [Box(domain.name, d.name, d, d.name) for d in domain.datasets]
    return er_diagram(boxes, {domain.name: domain})


def _restricted(domain: Domain, kept: set[str]) -> Domain:
    """Le domaine réduit à ces datasets et aux liens dont les deux bouts en sont."""

    def inside(link: Relationship | Reference) -> bool:
        return link.from_dataset in kept and link.to_dataset in kept

    return Domain(
        name=domain.name,
        datasets=[d for d in domain.datasets if d.name in kept],
        relationships=[r for r in domain.relationships if inside(r)],
        references=[r for r in domain.references if inside(r)],
    )


def neighbours(domain: Domain, dataset: str) -> list[str]:
    """Les datasets du domaine reliés directement à `dataset` par une relationship ou une
    référence, dans un sens ou dans l'autre, dans l'ordre du domaine (décision 7 de l'epic :
    les voisins directs, pas ceux de second rang)."""
    linked: set[str] = set()
    for a, b in [(r.from_dataset, r.to_dataset) for r in domain.relationships] + [
        (r.from_dataset, r.to_dataset) for r in domain.references
    ]:
        if a == dataset:
            linked.add(b)
        if b == dataset:
            linked.add(a)
    linked.discard(dataset)
    return [d.name for d in domain.datasets if d.name in linked]


def dataset_diagram(domain: Domain, dataset: Dataset) -> DomainDiagram:
    """Le diagramme consultable depuis un dataset (ticket 947f7416) : le dataset, puis ses
    voisins directs, et tous les liens du domaine entre ces boîtes (deux voisins reliés
    entre eux aussi, une référence d'un dataset à lui-même aussi). Les positions s'y rangent
    par nom de dataset (`<domaine>.<nom>.class.yaml`)."""
    shown = [dataset.name, *neighbours(domain, dataset.name)]
    boxes = [Box(domain.name, n, domain.dataset(n), n) for n in shown]
    # Les liens dessinés sont ceux dont les deux bouts sont dans le diagramme : un domaine
    # restreint à ces datasets, pour que les autres liens ne soient pas dits « non dessinés ».
    view = _restricted(domain, set(shown))
    return er_diagram(boxes, {domain.name: view}, whole={domain.name: domain})


def chosen_diagram(
    objects: Sequence[tuple[str, str]],
    domains: Mapping[str, Domain | None],
    hand_links: Iterable[HandLink] = (),
    home: str | None = None,
) -> DomainDiagram:
    """Le diagramme ajouté à un domaine (ticket 579e0064) : les datasets choisis
    (`(domaine, dataset)`, dans l'ordre), les liens de leurs domaines entre eux, reconstruits
    à chaque ouverture, et les liens propres au diagramme. Un dataset (ou un domaine)
    introuvable donne une boîte « (introuvable) », sans contenu ; une boîte d'un autre
    domaine que `home` porte le nom de son domaine. Les positions s'y rangent par clé de
    dataset (`<domaine>/<dataset>`)."""
    boxes: list[Box] = []
    views: dict[str, Domain] = {}
    for domain_name, name in objects:
        domain = domains.get(domain_name)
        found = domain.dataset(name) if domain is not None else None
        boxes.append(Box(domain_name, name, found, dataset_key(domain_name, name)))
    for domain_name in dict.fromkeys(d for d, _n in objects):
        domain = domains.get(domain_name)
        if domain is None:
            continue
        views[domain_name] = _restricted(domain, {n for d, n in objects if d == domain_name})
    present = {dataset_key(b.domain, b.dataset) for b in boxes}
    links = [h for h in hand_links if h.source in present and h.target in present]
    whole = {name: d for name, d in domains.items() if d is not None}
    return er_diagram(boxes, views, links, whole, home)
