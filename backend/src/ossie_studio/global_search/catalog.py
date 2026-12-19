"""Ce que cherche la recherche globale (écran « Recherche globale » des maquettes,
décisions de Gael du 16/12/2026) : les noms de **ce que l'index des documents connaît
déjà**, dans l'espace et la branche regardés (brouillon de la personne compris, ou vue
publiée). D'autres contenus s'ajouteront plus tard.

- **Par section** (`SECTIONS`) : une section est une puce de la fenêtre (Cartographie,
  Contrats…) et regroupe des types de document du registre (`DocumentType`). Les pages de
  l'application sont cherchées par l'écran lui-même : elles ne sont pas des documents.
- **La liste de chaque type est celle de l'index** (`DocumentType.index_lister`, la même
  que `list_documents`) : aucun parcours du dépôt. Un type sans liste tirée de l'index
  n'est pas cherché.
- **Les définitions** ne sont pas un type du registre (l'agent ne les lit ni ne les écrit
  par les primitives communes) : la recherche les lit dans l'index par sa propre liste
  (`DEFINITIONS`, un `IndexOnlyType`), avec leur page.
- **Gardé en mémoire par vue** : la liste de tous les types se refait quand un fichier de
  la vue change sous les dossiers lus (`search.view_digest`), pas à chaque lettre tapée.
  Les droits ne sont pas dans ce qui est gardé : ils s'appliquent à chaque recherche.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import asyncpg

from ossie_studio.api.list_index import ListIndex
from ossie_studio.authz.kind_rights import KindRights
from ossie_studio.definitions.format import fold
from ossie_studio.doc_index import search
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.mcp_surface import internal_referentiels as internal
from ossie_studio.mcp_surface.document_type_base import IndexLister, Item, ListQuery
from ossie_studio.mcp_surface.document_types import get_document_type
from ossie_studio.mcp_surface.page_links import document_path
from ossie_studio.mcp_surface.write_errors import DOMAIN_ERRORS

ListView = Callable[[Snapshot | None, Path | None, list[Item], KindRights], list[Item]]


class SearchedType(Protocol):
    """Ce que la recherche lit d'un type de document : un type du registre
    (`DocumentType`), ou un type que seul l'index connaît (`IndexOnlyType`)."""

    @property
    def name(self) -> str: ...
    @property
    def read_capability(self) -> str: ...
    @property
    def index_types(self) -> tuple[str, ...]: ...
    @property
    def index_facts(self) -> str | tuple[str, ...] | None: ...
    @property
    def index_lister(self) -> IndexLister | None: ...
    @property
    def list_view(self) -> ListView | None: ...


@dataclass(frozen=True)
class IndexOnlyType:
    """Un type cherché hors du registre des types de document : sa liste tirée de l'index,
    la capacité qui le lit, le dossier dont il dépend (`folder`) et sa page (`page`). Sa
    page n'est pas dans la table des primitives (`page_links`), qui ne nomme que des types
    du registre : la page regardée n'y désignerait aucun document lisible par l'agent."""

    name: str
    read_capability: str
    index_types: tuple[str, ...]
    index_lister: IndexLister
    folder: str
    page: Callable[[Mapping[str, Any]], str | None]
    index_facts: str | tuple[str, ...] | None = None
    list_view: ListView | None = None


def _texts(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def definitions_indexed(snap: Snapshot, _query: ListQuery) -> list[Item]:
    """Les définitions de la vue, par l'index (`doc_index.extract._definition`) : le terme
    pour nom ; les synonymes et le mot dans chaque culture pour texte cherché."""
    return [
        Item(
            dict(doc.identity),
            doc.name,
            doc.path,
            {"readable": doc.fields.get("readable", True)},
            " ".join([*_texts(doc.fields.get("synonyms")), *_texts(doc.fields.get("cultures"))]),
        )
        for doc in snap.docs
        if doc.document_type == "definition"
    ]


def _definition_page(identity: Mapping[str, Any]) -> str | None:
    key = identity.get("key")
    return f"/definitions/{quote(key, safe='')}" if isinstance(key, str) and key else None


DEFINITIONS = IndexOnlyType(
    name="definition",
    read_capability="definitions:read",
    index_types=("definition",),
    index_lister=definitions_indexed,
    folder="definitions/",
    page=_definition_page,
)

INDEX_ONLY: dict[str, IndexOnlyType] = {DEFINITIONS.name: DEFINITIONS}


def searched_type(name: str) -> SearchedType:
    """Le type cherché de ce nom : hors registre d'abord, sinon celui du registre."""
    return INDEX_ONLY.get(name) or get_document_type(name)


def page_of(document_type: str, identity: Mapping[str, Any]) -> str | None:
    """La page qui montre le document (sans l'espace : c'est celui regardé) ; None si le
    type n'a pas de page."""
    local = INDEX_ONLY.get(document_type)
    if local is not None:
        return local.page(identity)
    try:
        return document_path(document_type, dict(identity))
    except KeyError:
        return None


@dataclass(frozen=True)
class Section:
    """Une puce de la fenêtre : sa clé (traduite par l'écran) et ses types de document,
    dans l'ordre où leurs résultats se départagent à égalité."""

    key: str
    document_types: tuple[str, ...]


# L'ordre est celui des puces. Les parties d'un document (graphique et règles d'un
# modèle, fiche et liens d'un objet, versions d'un contrat, règles de gouvernance,
# relations, références et métriques d'un domaine de données) ne sont pas des résultats :
# leur document l'est. Les types lus dans raw (schémas, points d'entrée…) relèvent de
# l'Explorateur de la collecte, qui a sa propre recherche.
SECTIONS: tuple[Section, ...] = (
    Section(
        "cartographie",
        (
            "carto_objet",
            "carto_type",
            "carto_modele",
            "sequence",
            "processus",
            "decision",
            "theme",
            "theme_document",
        ),
    ),
    Section("contrats", ("contrat", "contrat_document")),
    Section("referentiels", ("referentiel_modele", "referentiel_valeur")),
    Section("definitions", (DEFINITIONS.name,)),
    Section("documentation", ("documentation",)),
    Section("collecte", ("source", "domaine", "dataset")),
    Section("gouvernance", ("tag", "classification", "certification")),
)

SECTION_KEYS: tuple[str, ...] = tuple(s.key for s in SECTIONS)


def section_types() -> list[tuple[str, SearchedType]]:
    """Chaque type de document cherché, avec sa section, dans l'ordre des sections."""
    return [(s.key, searched_type(name)) for s in SECTIONS for name in s.document_types]


def read_capabilities() -> tuple[str, ...]:
    """Les capacités de lecture des types cherchés : l'une d'elles suffit à chercher."""
    return tuple(dict.fromkeys(t.read_capability for _, t in section_types()))


def _prefixes(facts: str | tuple[str, ...] | None) -> tuple[str, ...]:
    if facts is None:
        return ()
    return (facts,) if isinstance(facts, str) else facts


# Les dossiers dont dépend ce qui est gardé : ceux dont les listes lisent les faits, celui
# de la cartographie, dont viennent les documents des types et des objets, et ceux des
# types hors registre.
WATCHED: tuple[str, ...] = tuple(
    sorted(
        {"cartographie/"}
        | {p for _, t in section_types() for p in _prefixes(t.index_facts)}
        | {t.folder for t in INDEX_ONLY.values()}
    )
)


# Le document qui en contient un autre : son nom sert de contexte au résultat (le type
# d'un objet, le référentiel d'une valeur, le domaine d'un dataset…). Type du contenu →
# (type du parent, champ d'identité du contenu qui le désigne).
PARENTS: dict[str, tuple[str, str]] = {
    "carto_objet": ("carto_type", "type"),
    "referentiel_valeur": ("referentiel_modele", "referentiel"),
    "dataset": ("domaine", "domain"),
    "contrat_document": ("contrat", "key"),
    "theme_document": ("theme", "theme"),
}


@dataclass(frozen=True)
class Entry:
    """Un document qu'on peut trouver : son type, sa section, l'élément de sa liste, le
    nom de ce qui le contient (`context`), et les textes de comparaison déjà pliés (sans
    casse ni accents)."""

    section: str
    document_type: str
    item: Item
    name: str  # le nom montré : celui du document, sinon son identité
    context: str
    folded_name: str
    folded_identity: str
    folded_text: str

    @property
    def name_words(self) -> list[str]:
        return self.folded_name.split()


def _text_of(value: Any) -> str:
    if isinstance(value, Mapping):
        return "/".join(str(v) for v in value.values() if v not in (None, ""))
    return "" if value is None else str(value)


def identity_text(identity: Mapping[str, Any]) -> str:
    """L'identité d'un document en un texte (`application/APP-CAISSE`)."""
    return "/".join(t for t in (_text_of(v) for v in identity.values()) if t)


def own_identity(identity: Mapping[str, Any]) -> str:
    """La part de l'identité propre au document : son dernier champ (la clé d'un objet,
    d'une valeur…). Les premiers désignent ce qui le contient (le type d'un objet, le
    référentiel d'une valeur) : chercher « pays » ne trouve pas chaque valeur des pays."""
    values = list(identity.values())
    return _text_of(values[-1]) if values else ""


def shown_name(item: Item) -> str:
    return item.name.strip() or identity_text(item.identity)


def entry_of(section: str, document_type: str, item: Item, context: str = "") -> Entry:
    name = shown_name(item)
    return Entry(
        section,
        document_type,
        item,
        name,
        context,
        fold(name),
        fold(own_identity(item.identity)),
        fold(item.text),
    )


@dataclass(frozen=True)
class Catalog:
    """Ce qu'une vue donne à chercher : les éléments de chaque type, le nom des documents
    qui en contiennent d'autres (`PARENTS`), le cliché de la cartographie (droits « voir »
    par type d'objet, appliqués à chaque recherche) et les référentiels internes de la vue
    (cachés sans le droit de les lire)."""

    entries: dict[str, list[Entry]]
    items: dict[str, list[Item]]
    parents: dict[tuple[str, str], str]
    carto: Snapshot
    internal_referentiels: frozenset[str]
    # Le nom de chaque objet de la cartographie par sa référence « type/CLÉ » : le
    # propriétaire d'un contrat ou d'une source est nommé sur son résultat.
    objects: Mapping[str, str] = field(default_factory=dict)

    def owner(self, ref: str) -> dict[str, str]:
        """Le propriétaire « type/CLÉ » d'un résultat : sa référence, et, si l'objet est
        connu, son nom et le titre de son type (comme la fiche : « Application — Caisse »)."""
        out = {"ref": ref}
        name = self.objects.get(ref)
        if name is not None:
            type_slug = ref.split("/", 1)[0]
            out["name"] = name
            out["type_title"] = self.parents.get(("carto_type", type_slug), type_slug)
        return out

    def context(self, document_type: str, identity: Mapping[str, Any]) -> str:
        """Le nom de ce qui contient le document (son identité s'il n'est pas trouvé)."""
        parent = PARENTS.get(document_type)
        if parent is None:
            return ""
        value = _text_of(identity.get(parent[1]))
        return self.parents.get((parent[0], value), value)

    def entry(self, section: str, document_type: str, item: Item) -> Entry:
        return entry_of(section, document_type, item, self.context(document_type, item.identity))


EMPTY = Catalog({}, {}, {}, Snapshot(), frozenset())


async def build_catalog(conn: asyncpg.Connection, key: ViewKey) -> Catalog:
    """Lit la liste de chaque type dans l'index, comme `list_documents` : un cliché par
    combinaison de types et de dossiers lus, partagé par les types qui la demandent."""
    snaps: dict[tuple[tuple[str, ...], tuple[str, ...]], Snapshot] = {}

    async def snap_for(doc_type: SearchedType) -> Snapshot:
        wanted = (tuple(doc_type.index_types), _prefixes(doc_type.index_facts))
        if wanted not in snaps:
            snaps[wanted] = await search.snapshot(
                conn, key, wanted[0], facts_prefix=wanted[1] or None
            )
        return snaps[wanted]

    items: dict[str, list[Item]] = {}
    carto = Snapshot()
    referentiels = Snapshot()
    for _, doc_type in section_types():
        lister = doc_type.index_lister
        if lister is None:  # pragma: no cover - chaque type des sections en a une
            continue
        snap = await snap_for(doc_type)
        if doc_type.name == "carto_objet":
            carto = snap
        if internal.guarded(doc_type.name):
            referentiels = snap
        try:
            items[doc_type.name] = list(lister(snap, ListQuery({}, {})))
        except DOMAIN_ERRORS:
            # Un type que l'index ne sait pas lister (fichier illisible) ne prive pas la
            # recherche des autres.
            items[doc_type.name] = []
    containers = {parent for parent, _ in PARENTS.values()}
    parents = {
        (name, identity_text(item.identity)): shown_name(item)
        for name in containers
        for item in items.get(name, [])
    }
    hidden = frozenset(internal.internal_names_indexed(referentiels.files))
    objects = {
        identity_text(item.identity): shown_name(item) for item in items.get("carto_objet", [])
    }
    catalog = Catalog({}, items, parents, carto, hidden, objects)
    for section, doc_type in section_types():
        catalog.entries[doc_type.name] = [
            catalog.entry(section, doc_type.name, item) for item in items.get(doc_type.name, [])
        ]
    return catalog


# Une entrée par vue (espace, branche, personne ou publiée), les plus anciennes sortent.
_CATALOGS: ListIndex[Catalog] = ListIndex(max_entries=64)


async def catalog_for(conn: asyncpg.Connection, key: ViewKey) -> Catalog:
    """Le catalogue de la vue, refait seulement quand un des dossiers lus a changé."""
    digest = await search.view_digest(conn, key, WATCHED)
    if digest is None:
        return EMPTY
    cache_key = (key.space_id, key.branch_id, key.user_id)
    found = _CATALOGS.get(cache_key, digest)
    if found is None:
        found = await build_catalog(conn, key)
        _CATALOGS.put(cache_key, digest, found)
    return found


def forget_catalogs() -> None:
    """Vide les catalogues gardés (tests)."""
    _CATALOGS.clear()


def without_internal(entries: Iterable[Entry], hidden: frozenset[str]) -> list[Entry]:
    """Sans les valeurs et modèles des référentiels internes cachés."""
    return [e for e in entries if e.item.identity.get("referentiel") not in hidden]
