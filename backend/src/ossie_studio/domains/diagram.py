"""Diagramme entité-relation d'un domaine (ticket docflow ca36a0b8, epic dfd37035
« Diagrammes de classes et de datasets »).

Décision validée par Gael (fiche du ticket) : **le domaine Ossie fait foi**. Le diagramme
n'est qu'une vue de ses datasets et de ses relationships : le texte Mermaid (`erDiagram`) est
**généré** ici à chaque ouverture et après chaque écriture du domaine, et n'est **jamais
stocké**. Le composant `<urban-class structure="host">` le dessine ; il ne possède en propre
que la mise en page.

Ce qui est écrit, d'après la fiche et le contrat du composant :

- une entité par dataset, consultable ou virtuel, dans l'ordre du domaine. Son identifiant
  est un nom Mermaid sûr tiré du nom du dataset (`diagram_text.box_ids`) ; le nom du dataset
  reste le libellé affiché ;
- ses champs comme attributs, `<type> <nom> [PK][, FK]` : le type Ossie du champ, `PK` pour
  un champ de la clé primaire déclarée, `FK` pour une colonne `from_columns` d'une
  relationship du dataset ;
- une relation par relationship : `from` (côté plusieurs) `}o--||` `to` (côté un), libellé =
  nom de la relationship, précédée de son identifiant `%% @r-…` (calculé d'après ce nom : le
  même d'un chargement à l'autre).

Ce module ne lit ni n'écrit aucun fichier : le domaine vient de `domains/documents.py`, seule
porte de lecture et d'écriture des fichiers d'un domaine.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ossie_studio.diagram_text import (
    INDENT,
    ascii_word,
    box_ids,
    box_label,
    is_safe_id,
    layout_extend,
    layout_positions,
    quoted,
    relation_id,
)
from ossie_studio.domains.documents import Dataset, Domain, DomainField

ER_HEADER = "erDiagram"
# Relationship Ossie : `from` porte la clé étrangère (côté plusieurs), `to` est le côté un.
# Même écriture que celle du composant quand on trace de `from` vers `to` (ticket 992b59ae
# du backlog `urban-class` : « FROM }o--|| TO »).
MANY_TO_ONE = "}o--||"
# Mermaid exige un type devant chaque attribut ; un champ sans type Ossie (dataset manuel)
# reçoit ce repère, neutre et lisible par Mermaid.
NO_TYPE = "_"
KEY_PRIMARY = "PK"
KEY_FOREIGN = "FK"

# Mots que la grammaire `erDiagram` de Mermaid lit comme autre chose qu'un nom d'entité
# (sans tenir compte de la casse). Vérifié contre Mermaid 11.17.2.
_RESERVED_ENTITIES = frozenset(
    (
        "erdiagram direction style classdef class subgraph end title acctitle accdescr "
        "one many to only zero optionally u o"
    ).split()
)
# Dans un bloc d'attributs, ces mots sont des clés, jamais un nom ni un type.
_RESERVED_ATTRIBUTES = frozenset({"pk", "fk", "uk"})


@dataclass(frozen=True)
class DiagramEntity:
    """Une entité du diagramme et le dataset qu'elle montre."""

    id: str  # nom Mermaid de l'entité : l'identifiant de la boîte dans le composant
    dataset: str
    consultable: bool


@dataclass(frozen=True)
class DiagramRelation:
    """Une relation du diagramme et la relationship qu'elle montre."""

    id: str  # `r-…`, écrit dans le texte (`%% @r-…`)
    relationship: str


@dataclass(frozen=True)
class DomainDiagram:
    """Le diagramme d'un domaine : son texte Mermaid et la correspondance entre les
    identifiants du composant et les noms du domaine (l'écran en a besoin pour ouvrir le
    bon dataset au clic, et la bonne relationship à la modification)."""

    mermaid: str
    entities: tuple[DiagramEntity, ...] = ()
    relations: tuple[DiagramRelation, ...] = ()
    # Relationships non dessinées : un de leurs datasets n'est pas dans le domaine (fichier
    # écrit à la main ; `check_domain` les refuse à l'écriture).
    skipped: tuple[str, ...] = ()

    def ids(self) -> dict[str, str]:
        """Nom du dataset → identifiant de son entité."""
        return {e.dataset: e.id for e in self.entities}

    def extend(self, positions: Mapping[str, Any]) -> dict[str, Any]:
        """L'annexe à donner au composant avec le texte : les positions rangées par
        dataset, pour les datasets encore dans le domaine."""
        return layout_extend(positions, self.ids())

    def positions(self, extend: Any) -> dict[str, dict[str, float | int]]:
        """Les positions à ranger par dataset, d'après l'annexe rendue par le composant."""
        return layout_positions(extend, self.ids())

    def payload(self) -> dict[str, Any]:
        return {
            "mermaid": self.mermaid,
            "entities": [
                {"id": e.id, "dataset": e.dataset, "consultable": e.consultable}
                for e in self.entities
            ],
            "relations": [{"id": r.id, "relationship": r.relationship} for r in self.relations],
            "skipped": list(self.skipped),
        }


def _attribute_name(name: str) -> tuple[str, str]:
    """(nom écrit, commentaire) d'un attribut : le nom du champ s'il est sûr, sinon un nom
    réduit, le vrai nom passant en commentaire de l'attribut."""
    if is_safe_id(name) and name.lower() not in _RESERVED_ATTRIBUTES:
        return name, ""
    reduced = ascii_word(name) or "champ"
    if reduced[0].isdigit() or reduced.lower() in _RESERVED_ATTRIBUTES:
        reduced = f"{reduced}_"
    return reduced, name


def _attribute(field: DomainField, primary: set[str], foreign: set[str]) -> str:
    kind = ascii_word(field.datatype) or NO_TYPE
    name, comment = _attribute_name(field.name)
    keys = [
        key
        for key, members in ((KEY_PRIMARY, primary), (KEY_FOREIGN, foreign))
        if field.name in members
    ]
    line = f"{kind} {name}"
    if keys:
        line += f" {', '.join(keys)}"
    if comment:
        line += f" {quoted(comment)}"
    return line


def _entity(dataset: Dataset, entity_id: str, foreign: set[str]) -> list[str]:
    head = f"{INDENT}{box_label(entity_id, dataset.name)}"
    if not dataset.fields:
        return [head]
    primary = set(dataset.primary_key)
    lines = [f"{head} {{"]
    lines += [f"{INDENT}{INDENT}{_attribute(f, primary, foreign)}" for f in dataset.fields]
    lines.append(f"{INDENT}}}")
    return lines


def domain_diagram(domain: Domain) -> DomainDiagram:
    """Le diagramme entité-relation du domaine. Un domaine sans dataset donne l'en-tête
    seul : l'écran affiche alors son état vide."""
    ids = box_ids((d.name for d in domain.datasets), _RESERVED_ENTITIES, "D")
    foreign: dict[str, set[str]] = {}
    for rel in domain.relationships:
        foreign.setdefault(rel.from_dataset, set()).update(rel.from_columns)
    lines = [ER_HEADER]
    for dataset in domain.datasets:
        lines += _entity(dataset, ids[dataset.name], foreign.get(dataset.name, set()))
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
    return DomainDiagram(
        mermaid="\n".join(lines) + "\n",
        entities=tuple(DiagramEntity(ids[d.name], d.name, d.consultable) for d in domain.datasets),
        relations=tuple(relations),
        skipped=tuple(skipped),
    )
