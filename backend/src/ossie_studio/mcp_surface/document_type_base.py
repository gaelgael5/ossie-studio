"""Les types communs du registre des types de document d'écriture (enabler 7b4b8f3a) : un refus,
un champ d'identité, l'emplacement d'un document, un document lu, ce qu'un
validateur sait faire (lire, écrire, supprimer — par le service de l'écran), et ce
que rend la liste d'un type de document (`list_documents`, ticket 2113e7bc)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

import asyncpg

from ossie_studio.doc_index.search import Snapshot
from ossie_studio.doc_index.store import ViewKey

# --- Règles de validation déclarées par type de document (ticket d7139b17) --------------------

# Portée d'une règle : le document seul (réutilisable par empreinte), ses références
# (les identités citées existent dans la vue), ou entre fichiers (unicité, cohérence…).
Scope = Literal["document", "references", "cross_file"]
# Niveau : « error » bloque la publication, « warning » informe seulement.
Level = Literal["error", "warning"]


@dataclass(frozen=True)
class RuleDeclaration:
    """Une règle de validation pour un type de document : son nom (celui de ses
    constats), sa portée et son niveau. Le niveau déclaré est le **plus haut** que la
    règle peut donner pour ce type : `warning` rend informatif ce qu'elle trouve
    (le raw : « c'est juste de la récupération »), `error` garde son niveau à elle
    (une règle peut trouver une erreur ou un avertissement)."""

    rule: str
    scope: Scope
    level: Level = "error"


class DocumentError(Exception):
    """Un refus du registre ou d'un validateur : le code, le champ en cause (un nom
    d'identité, `path`, ou un JSONPath dans le contenu) et un message en français."""

    def __init__(self, code: str, field: str, message: str, **extra: Any) -> None:
        super().__init__(code)
        self.code = code
        self.field = field
        self.message = message
        self.extra = extra


@dataclass(frozen=True)
class IdentityField:
    name: str
    description: str  # en anglais, pour l'agent
    format: str  # la forme attendue, en clair
    # Le champ peut manquer à la création (write_documents) : le service le calcule (la clé
    # d'un objet d'un type à identifiant généré, ticket bf0709ed). Jamais pour lire,
    # remplacer ou supprimer.
    generated: bool = False


@dataclass(frozen=True)
class Location:
    """Où vit un document : le fichier de l'espace et, pour une valeur de
    référentiel, la valeur visée dans ce fichier (les valeurs de sa clé, dans l'ordre
    du modèle). `path` None : un document que le service nommera à sa création
    (certification nouvelle)."""

    document_type: str
    identity: dict[str, Any]
    path: str | None
    entry: tuple[Any, ...] | None = None


@dataclass(frozen=True)
class Document:
    """Un document lu : son contenu (objet pour le YAML/JSON, texte pour le XML), sa
    version (à rendre pour le remplacer, le modifier ou le supprimer) et son fichier."""

    content: Any
    version: str
    path: str


class Store(Protocol):
    """Le validateur d'un type de document : **le service de l'écran**, mêmes contrôles et mêmes
    refus nommés. Rien n'est validé ici qui ne le soit déjà par le service ; un
    validateur ne fait que traduire le document en appel du service."""

    def read(self, root: Path, location: Location) -> Document | None: ...

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        """Écrit (création ou remplacement complet) ; rend les avertissements."""
        ...

    def delete(self, root: Path, location: Location) -> None: ...


@runtime_checkable
class CheckingStore(Store, Protocol):
    """Le validateur d'un type de document qu'un import alimente (ticket 1612cce4) : il sait aussi
    valider un lot sans rien écrire. Gael : « il faut que le validateur appelle la même
    méthode » — `write` passe par `check` pour son document, et le moteur d'import
    appelle `check` sur ses lignes : l'écran, l'agent et l'import valident par un seul
    chemin. `scope` : ce que le type de document lit de l'espace pour valider (la cartographie
    pour un objet, le modèle pour une valeur de référentiel)."""

    def check(
        self, scope: Any, entries: Sequence[tuple[Location, Any]]
    ) -> list[tuple[int, Exception]]:
        """Les refus du lot, chacun avec le rang de son document ; vide : tout est
        valide. Rien n'est écrit."""
        ...


# --- Lister les documents d'un type (list_documents) ---------------------------------------


@dataclass(frozen=True)
class ListFilter:
    """Un filtre de list_documents propre à un type de document, déclaré dans le registre."""

    name: str
    description: str  # en anglais, pour l'agent
    type: Literal["string", "object"] = "string"
    choices: tuple[str, ...] = ()


@dataclass
class Item:
    """Un document dans une liste : son identité, son nom, son fichier et les champs de
    synthèse que rendaient les lectures par domaine. `version` None : celle du
    fichier ; `related` : d'autres fichiers du document (non publié si l'un l'est) ;
    `changes_under` : un répertoire dont la liste compte les fichiers non publiés
    (`unpublished_changes`, comme le rendait `list_sources`)."""

    identity: dict[str, Any]
    name: str
    path: str
    summary: dict[str, Any] = field(default_factory=dict)
    text: str = ""  # cherché par `search`, en plus du nom et de l'identité
    version: str | None = None
    related: tuple[str, ...] = ()
    changes_under: str | None = None


class Listed(list[Item]):
    """Les éléments d'une liste, et ce que le lister a constaté en la faisant (`facts`) :
    le décompte de la réponse le lit (`DocumentType.list_tally`, ticket 59ccd341 — l'objet
    d'un voisinage, la coupure de son parcours). Une liste ordinaire n'en porte aucun."""

    def __init__(self, items: Iterable[Item] = (), facts: Mapping[str, Any] | None = None) -> None:
        super().__init__(items)
        self.facts: dict[str, Any] = dict(facts or {})


def list_facts(items: list[Item]) -> Mapping[str, Any]:
    """Ce que le lister a constaté (`Listed.facts`) ; rien pour une liste ordinaire."""
    return items.facts if isinstance(items, Listed) else {}


@dataclass(frozen=True)
class ListQuery:
    """Les filtres d'une liste, déjà contrôlés : l'identité partielle et les filtres
    propres au type de document (le lister applique les seconds, et peut se servir de la
    première pour ne lire que le nécessaire)."""

    identity: Mapping[str, Any]
    filters: Mapping[str, Any]


@dataclass(frozen=True)
class ListComplement:
    """Ce qu'une liste ajoute à ses éléments depuis la base (ticket 1744d1c0 : la source qui
    cite une connexion hors de son espace). `load` lit la base **une fois** par appel de
    list_documents, avant la liste, pour l'espace listé ; `apply` complète ensuite les
    éléments en mémoire, sans requête, par la liste des fichiers comme par celle de
    l'index, en vue publiée comme en brouillon. Ce n'est pas une règle de validation : rien
    ne bloque la publication."""

    # (connexion, espace, branche listée).
    load: Callable[[asyncpg.Connection, uuid.UUID, uuid.UUID], Awaitable[Any]]
    apply: Callable[[Any, list[Item]], list[Item]]


Lister = Callable[[Path, ListQuery], list[Item]]
# La liste tirée de l'index des documents (ticket 06171fd3) : mêmes éléments que le
# `Lister`, sans lire les fichiers.
IndexLister = Callable[[Snapshot, ListQuery], list[Item]]
# Le décompte ajouté à la réponse d'une liste (ticket 59ccd341), calculé sur tous les
# éléments retenus — filtres, identité partielle, recherche, droits — et non sur la seule
# page, avec ce que le lister a constaté : des clés de plus dans la réponse, ou aucune.
ListTally = Callable[[ListQuery, list[Item], Mapping[str, Any]], dict[str, Any]]
# L'instantané réduit qu'une liste tirée de l'index lit à la place de tous les documents de
# ses types (ticket 35cfae90) ; None : la liste a besoin de tout.
IndexSnapshot = Callable[[asyncpg.Connection, ViewKey, ListQuery], Awaitable[Snapshot | None]]
