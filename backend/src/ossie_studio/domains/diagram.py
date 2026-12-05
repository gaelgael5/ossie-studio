"""Diagramme entité-relation d'un domaine (tickets docflow ca36a0b8 et 5d908702, epic
dfd37035 « Diagrammes de classes et de datasets »).

Décision validée par Gael (fiche du ticket) : **le domaine Ossie fait foi**. Le diagramme
n'est qu'une vue de ses datasets et de ses relationships : le texte Mermaid (`erDiagram`) est
**généré** ici à chaque ouverture et après chaque écriture du domaine, et n'est **jamais
stocké**. Le composant `<urban-class>` le dessine.

Décision de Gael du 5 décembre 2026 : **boîtes par référence**. Le texte ne porte pas les
champs. Chaque entité est déclarée sans attribut, et l'annexe la marque
`contenu: reference` avec la référence du dataset (`reference: {cle, type, nom}`) ; le
composant demande alors le contenu à son délégué `schemaResolver`, à qui Ossie rend le JSON
Schema du dataset (`dataset_schema`). Les colonnes affichées sont donc celles du domaine au
moment du chargement, sans copie dans le texte.

Ce qui est écrit :

- une entité par dataset, consultable ou virtuel, dans l'ordre du domaine. Son identifiant
  est un nom Mermaid sûr tiré du nom du dataset (`diagram_text.box_ids`) ; son libellé est le
  nom du dataset, suivi de « (virtuel) » pour un dataset virtuel ;
- une relation par relationship : `from` (côté plusieurs) `}o--||` `to` (côté un), libellé =
  nom de la relationship, précédée de son identifiant `%% @r-…` (calculé d'après ce nom : le
  même d'un chargement à l'autre).

Ce module ne lit ni n'écrit aucun fichier : le domaine vient de `domains/documents.py`, seule
porte de lecture et d'écriture des fichiers d'un domaine.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from ossie_studio.diagram_text import (
    EXTEND_VERSION,
    INDENT,
    box_ids,
    box_label,
    quoted,
    relation_id,
)
from ossie_studio.domains.documents import Dataset, Domain

ER_HEADER = "erDiagram"
# Relationship Ossie : `from` porte la clé étrangère (côté plusieurs), `to` est le côté un.
# Même écriture que celle du composant quand on trace de `from` vers `to` (ticket 992b59ae
# du backlog `urban-class` : « FROM }o--|| TO »).
MANY_TO_ONE = "}o--||"
# Annexe du composant : la boîte tire son contenu de l'objet référencé.
CONTENT_REFERENCE = "reference"
# Type de l'objet référencé (`reference.type`) : un dataset d'un domaine.
REFERENCE_DATASET = "dataset"
VIRTUAL_MARK = "(virtuel)"
KEY_PRIMARY = "PK"
KEY_FOREIGN = "FK"
KEY_UNIQUE = "UK"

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
    son type, et `x-keys` pour ses clés (`PK` : clé primaire déclarée ; `FK` : colonne
    `from_columns` d'une relationship du dataset ; `UK` : colonne d'une clé unique).
    `x-ossie-type` garde le type Ossie tel qu'il est écrit."""
    primary = set(dataset.primary_key)
    foreign = _foreign_columns(domain).get(dataset.name, set())
    unique = {column for key in dataset.unique_keys for column in key}
    properties: dict[str, Any] = {}
    for field in dataset.fields:
        prop: dict[str, Any] = dict(_JSON_TYPES.get(field.datatype, {}))
        if field.datatype:
            prop["x-ossie-type"] = field.datatype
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


@dataclass(frozen=True)
class DiagramEntity:
    """Une entité du diagramme et le dataset qu'elle montre."""

    id: str  # nom Mermaid de l'entité : l'identifiant de la boîte dans le composant
    dataset: str
    consultable: bool
    key: str  # clé du dataset, portée par `reference.cle`


@dataclass(frozen=True)
class DiagramRelation:
    """Une relation du diagramme et la relationship qu'elle montre."""

    id: str  # `r-…`, écrit dans le texte (`%% @r-…`)
    relationship: str


@dataclass(frozen=True)
class DomainDiagram:
    """Le diagramme d'un domaine : son texte Mermaid, son annexe, et la correspondance entre
    les identifiants du composant et les noms du domaine (l'écran en a besoin pour ouvrir le
    bon dataset au clic, et la bonne relationship à la modification)."""

    mermaid: str
    entities: tuple[DiagramEntity, ...] = ()
    relations: tuple[DiagramRelation, ...] = ()
    # Relationships non dessinées : un de leurs datasets n'est pas dans le domaine (fichier
    # écrit à la main ; `check_domain` les refuse à l'écriture).
    skipped: tuple[str, ...] = ()
    # Empreinte de ce que le diagramme montre, contenu des datasets compris : elle change
    # dès qu'un dataset, un champ ou une relationship change. L'écran la compare à celle du
    # diagramme ouvert pour dire « le modèle a changé ».
    revision: str = ""

    def extend(self) -> dict[str, Any]:
        """L'annexe à donner au composant avec le texte : chaque entité tire son contenu du
        dataset qu'elle référence."""
        return {
            "version": EXTEND_VERSION,
            "items": {
                e.id: {
                    "contenu": CONTENT_REFERENCE,
                    "reference": {"cle": e.key, "type": REFERENCE_DATASET, "nom": e.dataset},
                }
                for e in self.entities
            },
        }

    def payload(self) -> dict[str, Any]:
        return {
            "mermaid": self.mermaid,
            "extend": self.extend(),
            "entities": [
                {"id": e.id, "dataset": e.dataset, "consultable": e.consultable, "key": e.key}
                for e in self.entities
            ],
            "relations": [{"id": r.id, "relationship": r.relationship} for r in self.relations],
            "skipped": list(self.skipped),
            "revision": self.revision,
        }


def _revision(mermaid: str, schemas: dict[str, Any]) -> str:
    text = json.dumps({"mermaid": mermaid, "schemas": schemas}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def domain_diagram(domain: Domain) -> DomainDiagram:
    """Le diagramme entité-relation du domaine. Un domaine sans dataset donne l'en-tête
    seul : l'écran affiche alors son état vide."""
    ids = box_ids((d.name for d in domain.datasets), _RESERVED_ENTITIES, "D")
    lines = [ER_HEADER]
    for dataset in domain.datasets:
        lines.append(f"{INDENT}{box_label(ids[dataset.name], dataset_label(dataset))}")
    relations: list[DiagramRelation] = []
    skipped: list[str] = []
    taken: set[str] = set()
    for rel in domain.relationships:
        if rel.from_dataset not in ids or rel.to_dataset not in ids:
            skipped.append(rel.name)
            continue
        rel_id = relation_id(rel.name, taken)
        relations.append(DiagramRelation(rel_id, rel.name))
        lines.append(f"{INDENT}%% @{rel_id}")
        lines.append(
            f"{INDENT}{ids[rel.from_dataset]} {MANY_TO_ONE} {ids[rel.to_dataset]}"
            f" : {quoted(rel.name)}"
        )
    mermaid = "\n".join(lines) + "\n"
    schemas = {dataset_key(domain.name, d.name): dataset_schema(domain, d) for d in domain.datasets}
    return DomainDiagram(
        mermaid=mermaid,
        entities=tuple(
            DiagramEntity(ids[d.name], d.name, d.consultable, dataset_key(domain.name, d.name))
            for d in domain.datasets
        ),
        relations=tuple(relations),
        skipped=tuple(skipped),
        revision=_revision(mermaid, schemas),
    )
