"""Ce que rend la liste de chaque type de document (`list_documents`, epic « Primitives MCP —
écriture commune par type de document », ticket 2113e7bc).

Un lister par type de document lit l'espace **par le service de l'écran** (cartographie,
modèles, processus, référentiels, gouvernance) et rend ses documents triés, avec
leur identité, leur nom, leur fichier et les champs de synthèse que rendaient les
lectures par domaine qu'il remplace (`list_carto_types`, `list_carto_objects`,
`list_carto_models`, `list_referentiels`, `search_referentiel_values`,
`list_tags`, `list_classifications`, `list_certifications`). Il applique les
filtres propres à son type de document (déclarés dans le registre) ; l'identité partielle, la
recherche texte, la pagination et les versions sont communes (`document_reads`).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

import asyncpg

from ossie_studio.cartographie.catalog import ArchimateType, catalog
from ossie_studio.cartographie.decision import decision_keys, decision_path, decision_summary
from ossie_studio.cartographie.diagram import (
    MapView,
    diagram_path,
    diagram_slugs,
    graphic_path,
    read_diagram_from,
    rule_slugs,
    rules_path,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.indexed import (
    DECISION_FACT,
    PROCESS_FACT,
    SEQUENCE_FACT,
    Consulted,
    IndexedCartographie,
    partial,
)
from ossie_studio.cartographie.indexed import TEXT_FACT as CARTO_TEXT_FACT
from ossie_studio.cartographie.model import (
    is_valid_icon_name,
    object_path,
    object_ref,
    split_ref,
    type_path,
)
from ossie_studio.cartographie.object_links import (
    KINDS,
    SECTIONS,
    ObjectLinks,
    allowed_list,
    links_path,
)
from ossie_studio.cartographie.process import process_keys, process_path, process_summary
from ossie_studio.cartographie.referentiel_links import read_extend_data
from ossie_studio.cartographie.sequence import (
    annex_path,
    sequence_keys,
    sequence_path,
    sequence_summary,
)
from ossie_studio.cartographie.sequence_icons import (
    DEFAULT_GAP,
    ICON_SUFFIX,
    ICONS_DIR,
    ORIGIN_OSSIE,
    ORIGIN_SPACE,
    SETTINGS_PATH,
    icon_path,
    read_icon_catalog,
    read_space_gap,
    read_type_icons,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie, read_links_index
from ossie_studio.cartographie.walk import Link, around
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.governance import classification_rules as classification_rule_service
from ossie_studio.governance import tag_rules as tag_rule_service
from ossie_studio.governance.builtin_classification_rules import builtin_classification_rules
from ossie_studio.governance.builtin_tag_rules import builtin_rules
from ossie_studio.governance.classification_rules import classification_rules_from
from ossie_studio.governance.files import index_files as governance_index_files
from ossie_studio.governance.relation_profiles import builtin_profiles, profile_files_from
from ossie_studio.governance.relation_profiles import profile_document as relation_profile_document
from ossie_studio.governance.relation_profiles import profile_path as relation_profile_path
from ossie_studio.governance.repo import (
    cert_path,
    certs_from,
    path_or_none,
    scheme_path,
    schemes_from,
    tag_path,
    tags_from,
)
from ossie_studio.governance.tag_rules import tag_rules_from
from ossie_studio.mcp_surface.document_type_base import (
    Document,
    DocumentError,
    Item,
    ListComplement,
    Listed,
    ListFilter,
    ListQuery,
    Location,
)
from ossie_studio.mcp_surface.document_type_stores import (
    ClassificationRuleStore,
    TagRuleStore,
    sequence_content,
    sequence_document,
    value_version,
)
from ossie_studio.parsers.application import (
    MODULE_KIND,
    extend_file,
    is_view_name,
)
from ossie_studio.parsers.application import key_of as raw_key_of
from ossie_studio.referentiels import published
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.indexed import IndexedReferentiels
from ossie_studio.referentiels.model import model_key
from ossie_studio.referentiels.repo import (
    list_referentiels,
    model_path,
    read_referentiel,
    values_path,
)
from ossie_studio.referentiels.values import key_of
from ossie_studio.repo_files import DiskFiles, IndexTexts, RepoFiles
from ossie_studio.roundtrip import dump_yaml
from ossie_studio.sources import source_actions
from ossie_studio.sources.asset_files import extend_name
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.connection_use import (
    SpaceConnectionIndex,
    connection_problem,
    db_space_connection_index,
)
from ossie_studio.sources.curation import (
    CurationObject,
    read_tri_rules_raw,
)
from ossie_studio.sources.explorer import SourceEntries
from ossie_studio.sources.explorer_application import (
    application_view,
    members_by_module,
    module_detail,
)
from ossie_studio.sources.paths import (
    ASSETS_DIR,
    MANIFEST_FILENAME,
    SOURCES_DIR,
    VIEWS_DIR,
    is_valid_source_slug,
    source_rel_dir,
)
from ossie_studio.sources.raw_facts import IndexedSource, IndexedSources
from ossie_studio.sources.service import SourceEntry
from ossie_studio.sources.tri import TriRule

# --- Les filtres déclarés -----------------------------------------------------------------

NATURE = ListFilter(
    "nature",
    "'object' or 'relation' (a relationship is an object of a relationship type).",
    choices=("object", "relation"),
)
ARCHIMATE = ListFilter("archimate", "ArchiMate type, e.g. 'ApplicationComponent'.")
SOURCE = ListFilter(
    "source", "An object, as 'type/KEY' (or its key alone): the relationships that start from it."
)
CIBLE = ListFilter(
    "cible", "An object, as 'type/KEY' (or its key alone): the relationships that end on it."
)
VOISIN_DE = ListFilter(
    "voisin_de",
    "An object, as 'type/KEY' (or its key alone when a single type has it): the relationships "
    "around it in one call, both directions, each with its 'level' and, when it touches the "
    "object, its 'direction' (outgoing, incoming; both for one from the object to itself). "
    "The response adds 'neighbourhood', counted over all results and not only the page: per "
    "relationship type the incoming and outgoing ones at level 1, the number of objects "
    "reached, and where the walk was cut. limit: 1 gives the counts alone. Identity {type: "
    "...} follows a single relationship type. Not with 'source' or 'cible'.",
)
PROFONDEUR = ListFilter(
    "profondeur",
    "With 'voisin_de': how many levels to walk, '1' (default) to '3'. Beyond 1, every "
    "relationship between objects reached is returned, those between two neighbours "
    "included; a relationship's level is that of its end farthest from the object. The walk "
    "stops at 500 objects reached (neighbourhood.truncated_at_level).",
    choices=("1", "2", "3"),
)
VOISIN_TYPE = ListFilter(
    "voisin_type",
    "With 'voisin_de': the type (slug) of the objects to reach; the walk neither keeps nor "
    "goes through objects of other types.",
)
CONTAINS = ListFilter(
    "contains",
    "An object or relationship, as 'type/KEY': the models that keep it. Its key alone is "
    "accepted only when a single type has that key (refused, naming the objects, otherwise).",
)
DETAIL_OF = ListFilter(
    "detail_of", "Key of a business process of the map: the BPMN processes that detail it."
)
DECISION_DETAIL_OF = ListFilter(
    "detail_of", "Key of an object whose type is detailed in DMN: the decisions that detail it."
)
SOURCE_TYPE = ListFilter("type", "Type of the source, e.g. 'git', 'snowflake'.")
RAW_KIND = ListFilter(
    "kind", "Nature of the raw object (its x-kind), e.g. 'module', 'class', 'table', 'view'."
)
RAW_MODULE = ListFilter(
    "module",
    "A module of the source (its name or its title, from filters {kind: 'module'}): the raw "
    "objects that belong to it (nearest project file up the tree, as the Explorer does).",
)
ENTRY_MODULE = ListFilter(
    "module",
    "A module of the source (its name or its title, from "
    "list_documents(document_type='schema_raw', "
    "filters={kind: 'module'})): its entry points.",
)
ENTRY_CONTRACT = ListFilter(
    "contract_status",
    "'absent' = entry points missing from the OpenAPI contract of the source; 'linked' = "
    "matched to an operation; 'not_compared' = never compared to a contract.",
    choices=("linked", "absent", "not_compared"),
)
ENTRY_KIND = ListFilter(
    "kind", "'http' (verb and route), 'task' or 'message'.", choices=("http", "task", "message")
)
EQUALS = ListFilter(
    "equals",
    "Equality on simple top-level properties of the values, e.g. {pays: 'FR'}; all must "
    "match. Needs identity.referentiel.",
    type="object",
)


def _nature(base: ArchimateType | None) -> str:
    return "relation" if base is not None and base.is_relation else "object"


def _given(query: ListQuery, name: str) -> Any:
    return query.filters.get(name)


# --- Cartographie -------------------------------------------------------------------------


def _written_allowed(root: Path, slug: str) -> list[str]:
    """Les liens permis écrits pour le type (ticket 8349628a) ; fichier illisible : aucun."""
    try:
        return allowed_list(read_extend_data(root, slug))
    except CartographieError:
        return []


def carto_types(root: Path, query: ListQuery) -> list[Item]:
    space = read_cartographie(root)
    cat = catalog()
    counts: dict[str, int] = {}
    for _path, obj in space.objects.values():
        counts[obj.type] = counts.get(obj.type, 0) + 1
    out = []
    for ctype in sorted(space.types.values(), key=lambda t: (t.title.casefold(), t.slug)):
        base = cat.get(ctype.archimate)
        nature = _nature(base)
        if _given(query, "nature") not in (None, nature):
            continue
        if _given(query, "archimate") not in (None, ctype.archimate):
            continue
        out.append(
            Item(
                {"slug": ctype.slug},
                ctype.title,
                type_path(ctype.slug),
                {
                    "archimate": ctype.archimate,
                    "layer": base.layer if base and not base.is_relation else None,
                    "nature": nature,
                    "objects": counts.get(ctype.slug, 0),
                    "liens_permis": _written_allowed(root, ctype.slug),
                },
            )
        )
    return out


def _end(space: Cartographie, value: str | None) -> dict[str, Any] | None:
    """Une extrémité de relation : `ref` (`type/CLÉ`), clé, nom, type."""
    if value is None:
        return None
    found = space.find(value)
    if found is None:
        key = split_ref(value)[1]
        return {"ref": value, "key": key, "name": None, "type": None, "exists": False}
    return {
        "ref": found[1].ref,
        "key": found[1].key,
        "name": found[1].name,
        "type": found[1].type,
        "exists": True,
        "path": found[0],
    }


def carto_objects(root: Path, query: ListQuery) -> list[Item]:
    space = read_cartographie(root)
    cat = catalog()

    def item_of(ref: str) -> Item | None:
        path, obj = space.objects[ref]
        ctype = space.types.get(obj.type)
        archimate = ctype.archimate if ctype else None
        nature = _nature(cat.get(archimate or ""))
        wanted = {"nature": nature, "archimate": archimate}
        if any(_given(query, f) not in (None, value) for f, value in wanted.items()):
            return None
        summary: dict[str, Any] = {"archimate": archimate, "nature": nature}
        if obj.is_relation:
            summary["source"] = _end(space, obj.source)
            summary["target"] = _end(space, obj.target)
        return Item({"type": obj.type, "key": obj.key}, obj.name, path, summary)

    graph = _Graph(
        space.resolve,
        space.users,
        lambda ref: space.objects[ref][1],
        lambda: [obj for _path, obj in space.objects.values()],
    )
    around = _neighbours(graph, query, item_of)
    if around is not None:
        return around
    out = []
    for ref, (_path, obj) in space.objects.items():
        ends = space.ends(obj)
        if any(
            _given(query, f) is not None and (end is None or space.resolve(_given(query, f)) != end)
            for f, end in (("source", ends[0]), ("cible", ends[1]))
        ):
            continue
        item = item_of(ref)
        if item is not None:
            out.append(item)
    out.sort(key=lambda i: (i.name.casefold(), i.identity["key"]))
    return out


# --- Cartographie, tirée de l'index (ticket 06171fd3) ------------------------------------
#
# Mêmes éléments que `carto_types` et `carto_objects`, sans lire les fichiers
# (`cartographie/indexed.py`).


def carto_types_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    space = IndexedCartographie(snap)
    cat = catalog()
    counts: dict[str, int] = {}
    for obj in space.objects.values():
        counts[obj.type] = counts.get(obj.type, 0) + 1
    out = []
    ordered = sorted(
        space.types.items(), key=lambda t: (str(t[1].get("title") or "").casefold(), t[0])
    )
    for slug, fields in ordered:
        archimate = str(fields.get("archimate") or "")
        base = cat.get(archimate)
        nature = _nature(base)
        if _given(query, "nature") not in (None, nature):
            continue
        if _given(query, "archimate") not in (None, archimate):
            continue
        out.append(
            Item(
                {"slug": slug},
                str(fields.get("title") or ""),
                type_path(slug),
                {
                    "archimate": archimate,
                    "layer": base.layer if base and not base.is_relation else None,
                    "nature": nature,
                    "objects": counts.get(slug, 0),
                    "liens_permis": space.allowed_links.get(slug, []),
                },
                version=space.type_versions.get(slug),
            )
        )
    return out


def carto_objects_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    space = IndexedCartographie(snap)
    cat = catalog()

    def item_of(ref: str) -> Item | None:
        obj = space.objects[ref]
        fields = space.types.get(obj.type)
        archimate = str(fields.get("archimate") or "") if fields is not None else None
        nature = _nature(cat.get(archimate or ""))
        wanted = {"nature": nature, "archimate": archimate}
        if any(_given(query, f) not in (None, value) for f, value in wanted.items()):
            return None
        summary: dict[str, Any] = {"archimate": archimate, "nature": nature}
        if obj.is_relation:
            summary["source"] = space.end(obj.source)
            summary["target"] = space.end(obj.target)
        # Le texte intégral (documentation, propriétés cochées « indexée ») : la recherche
        # globale trouve l'objet par son contenu.
        return Item(
            {"type": obj.type, "key": obj.key},
            obj.name,
            obj.path,
            summary,
            text=space.text_of(obj),
            version=obj.blob,
        )

    graph = _Graph(space.resolve, space.users, lambda ref: space.objects[ref], space.objects.values)
    around = _neighbours(graph, query, item_of)
    if around is not None:
        return around
    out = []
    for ref, obj in space.objects.items():
        ends = (space.resolve(obj.source), space.resolve(obj.target))
        if any(
            _given(query, f) is not None and (end is None or space.resolve(_given(query, f)) != end)
            for f, end in (("source", ends[0]), ("cible", ends[1]))
        ):
            continue
        item = item_of(ref)
        if item is not None:
            out.append(item)
    out.sort(key=lambda i: (i.name.casefold(), i.identity["key"]))
    return out


# --- Liens d'un objet de la cartographie (ticket 7f7d3740) ---------------------------------
#
# Le type `carto_liens` n'avait aucune liste : `list_documents` tombait sur l'`assert` de
# `document_reads` (« Internal server error » côté agent). Les annexes ne sont pas dans
# l'index des documents (`cartographie/indexed.py` ne garde que types et objets) : la liste
# lit les fichiers, comme la fiche de l'objet, par `read_links_index`.

# Un fichier de liens qu'on ne peut pas rattacher à un objet est écarté de la liste, avec un
# avertissement dans la réponse : un fichier cassé ne doit pas faire tomber toute la liste
# (critère du ticket 7f7d3740), ni passer sous silence.
_LINKS_SKIPPED = {
    "object_links_unreadable": "Fichier de liens illisible, écarté de la liste ({detail}).",
    "object_links_orphan": (
        "Fichier de liens sans objet ({detail} n'existe pas dans la cartographie), écarté de "
        "la liste."
    ),
    "object_links_misplaced": (
        "Fichier rangé hors de cartographie/liens/<type>/<clé>.yaml, écarté de la liste."
    ),
}


# Les filtres des liens (ticket 2c2e642c) : « quels contrats couvrent les flux qui entrent
# dans telle application » en une requête, au lieu de lire les liens flux par flux. `source`
# et `cible` ont la forme et la résolution de ceux de `carto_objet` (`Cartographie.resolve`).
LINKS_SOURCE = ListFilter(
    "source",
    "An object, as 'type/KEY' (or its key alone): the links of the relationships (flows, "
    "compositions...) that start from it.",
)
LINKS_CIBLE = ListFilter(
    "cible",
    "An object, as 'type/KEY' (or its key alone): the links of the relationships that end on it.",
)
LINKS_CONTRAT = ListFilter(
    "contrat",
    "Key of a contract: the objects and relationships linked to it (the reverse path).",
)
LINKS_RESUME = ListFilter(
    "resume",
    "'true': each document gives 'counts' (contrats, datasets, documentation) instead of the "
    "lists, and objects without any link are listed too, with zero counts.",
    choices=("true",),
)


def _linked_contract(links: ObjectLinks, key: str) -> bool:
    return any(entry.get("contrat") == key for entry in links.contracts)


def carto_links(root: Path, query: ListQuery) -> list[Item]:
    """Les liens de chaque objet qui en a : son annexe, ou les contrats d'un flux restés à
    l'ancienne place (`with_legacy_contracts`) — les liens effectifs, ceux que montre sa
    fiche. Chaque élément porte le contenu des trois sections : l'agent n'a pas à relire
    chaque document pour savoir ce qu'il lie ; une relation, en plus, sa source et sa cible
    (ticket 2c2e642c), sous la forme de la liste des objets.

    Filtres (ticket 2c2e642c) : `source` / `cible` retiennent les relations dont
    l'extrémité est l'objet donné (inconnu : liste vide, comme pour `carto_objet`),
    `contrat` les objets liés à ce contrat, en ET. `resume` rend des comptes au lieu des
    listes, et garde les objets sans lien (zéro) : « combien de contrats par flux » sans
    tout rapatrier."""
    space = read_cartographie(root)
    index = read_links_index(root, space)
    resume = _given(query, LINKS_RESUME.name) is not None
    contract = _given(query, LINKS_CONTRAT.name)
    ends_wanted = [
        (rank, space.resolve(str(value)))
        for rank, name in enumerate((LINKS_SOURCE.name, LINKS_CIBLE.name))
        if (value := _given(query, name)) is not None
    ]
    # Avec `resume`, un objet sans lien compte aussi : tous les objets sont candidats.
    refs = list(space.objects) if resume else list(index.links)
    out = []
    for ref in refs:
        links = index.links.get(ref, ObjectLinks())
        obj = space.objects[ref][1]
        if ends_wanted:
            ends = space.ends(obj) if obj.is_relation else (None, None)
            if any(end is None or ends[rank] != end for rank, end in ends_wanted):
                continue
        if contract is not None and not _linked_contract(links, str(contract)):
            continue
        summary: dict[str, Any] = (
            {"counts": {SECTIONS[kind]: len(links.of(kind)) for kind in KINDS}}
            if resume
            else {SECTIONS[kind]: [dict(i) for i in links.of(kind)] for kind in KINDS}
        )
        if obj.is_relation:
            summary["source"] = _end(space, obj.source)
            summary["target"] = _end(space, obj.target)
        path = links_path(obj.type, obj.key)
        out.append(Item({"type": obj.type, "key": obj.key}, obj.name, path, summary))
    out.sort(key=lambda i: (i.identity["type"], i.identity["key"]))
    warnings = [
        {"path": p.path, "code": p.code, "message": _LINKS_SKIPPED[p.code].format(detail=p.detail)}
        for p in index.problems
        if p.code in _LINKS_SKIPPED
    ]
    return Listed(out, {"warnings": warnings} if warnings else {})


def links_tally(_query: ListQuery, _items: list[Item], facts: Mapping[str, Any]) -> dict[str, Any]:
    """Les fichiers de liens écartés de la liste (`carto_links`) ; rien s'il n'y en a pas."""
    warnings = facts.get("warnings")
    return {"warnings": warnings} if warnings else {}


# --- Voisins d'un objet de la cartographie (ticket 59ccd341) -------------------------------
#
# Le filtre `voisin_de` : les relations autour d'un objet, en un appel, sur 1 à 3 niveaux,
# avec un décompte. Le parcours est celui de la vue « Voisinage » (`cartographie/walk.py`),
# ici sur toutes les relations (ou un seul type) et sur la cartographie de la liste — d'ordinaire
# la seule partie de l'index que le parcours consulte (`carto_objects_snapshot`).

# Au-delà, le parcours s'arrête (décision de Gael du 9 décembre 2026) : il ne sert qu'à ne
# pas exploser sur un objet très relié ; l'agent pagine, la coupure est dite au décompte.
NEIGHBOURS_MAX = 500


@dataclass(frozen=True)
class _Graph:
    """Ce que le filtre `voisin_de` lit d'une cartographie, de fichiers ou d'index."""

    resolve: Callable[[str | None], str | None]
    # Les relations qui désignent un objet, comme source ou cible.
    users: Callable[[str], list[str]]
    # L'objet d'un identifiant `type/CLÉ` : type, clé, source et cible.
    node: Callable[[str], Any]
    objects: Callable[[], Any]


def _neighbours_wanted(graph: _Graph, query: ListQuery) -> tuple[str | None, int, str | None]:
    """L'objet de `voisin_de` (None : inconnu, la liste est vide comme pour `source` et
    `cible`), la profondeur et le type des voisins, contrôlés. Refus nommés : `profondeur`
    ou `voisin_type` sans `voisin_de`, `voisin_de` avec `source` ou `cible`, clé seule
    portée par plusieurs types (comme `contains`, ticket 3b52c6c7)."""
    wanted = str(_given(query, VOISIN_DE.name))
    clashing = [f.name for f in (SOURCE, CIBLE) if _given(query, f.name) is not None]
    if clashing:
        raise DocumentError(
            "list_filter_invalid",
            f"$.filters.{VOISIN_DE.name}",
            f"« {VOISIN_DE.name} » rend déjà les deux sens : ne pas le combiner avec "
            + " ni ".join(f"« {name} »" for name in clashing)
            + ".",
            received=[VOISIN_DE.name, *clashing],
            expected=[VOISIN_DE.name],
        )
    type_slug, key = split_ref(wanted)
    if type_slug is None:
        types = sorted({obj.type for obj in graph.objects() if obj.key == key})
        if len(types) > 1:
            raise DocumentError(
                "list_filter_invalid",
                f"$.filters.{VOISIN_DE.name}",
                f"« {key} » est la clé de plusieurs objets : désigner l'objet par type/CLÉ.",
                received=wanted,
                expected=[object_ref(t, key) for t in types],
            )
    depth = int(str(_given(query, PROFONDEUR.name) or "1"))
    neighbour_type = _given(query, VOISIN_TYPE.name)
    return graph.resolve(wanted), depth, str(neighbour_type) if neighbour_type else None


def _neighbours(
    graph: _Graph, query: ListQuery, item_of: Callable[[str], Item | None]
) -> Listed | None:
    """Les relations autour de l'objet de `voisin_de`, chacune avec son niveau et, si elle
    le touche, son sens ; None sans `voisin_de`. L'identité partielle `{type: …}` donne le
    seul type de relation suivi ; `voisin_type`, le seul type d'objet atteint."""
    if _given(query, VOISIN_DE.name) is None:
        for name in (PROFONDEUR.name, VOISIN_TYPE.name):
            if _given(query, name) is not None:
                raise DocumentError(
                    "list_filter_invalid",
                    f"$.filters.{name}",
                    f"Le filtre « {name} » ne vaut qu'avec « {VOISIN_DE.name} ».",
                    received=_given(query, name),
                    expected=[VOISIN_DE.name],
                )
        return None
    start, depth, neighbour_type = _neighbours_wanted(graph, query)
    facts: dict[str, Any] = {"object": start, "depth": depth, "truncated_at_level": None}
    if start is None:
        return Listed((), facts)
    followed = query.identity.get("type")

    def links_of(node: str) -> list[Link]:
        found: list[Link] = []
        for relation in graph.users(node):
            obj = graph.node(relation)
            if followed is None or obj.type == followed:
                found.append((relation, graph.resolve(obj.source), graph.resolve(obj.target)))
        return found

    def admitted(ref: str) -> bool:
        return neighbour_type is None or graph.node(ref).type == neighbour_type

    found = around(start, links_of, admitted, depth, NEIGHBOURS_MAX)
    facts["truncated_at_level"] = found.truncated_at
    out = []
    for relation, (level, direction) in found.relations.items():
        item = item_of(relation)
        if item is None:
            continue
        item.summary["level"] = level
        if direction is not None:
            item.summary["direction"] = direction
        out.append(item)
    out.sort(key=lambda i: (i.summary["level"], i.name.casefold(), i.identity["key"]))
    return Listed(out, facts)


def _walk_consulted(query: ListQuery) -> Consulted:
    """Les objets dont le parcours de `voisin_de` lit les relations, sur une partie de la
    cartographie (rien si la demande est refusée : la liste dira pourquoi)."""

    def consulted(snap: Snapshot) -> set[str]:
        space = IndexedCartographie(snap)
        read: set[str] = set()

        def users(ref: str) -> list[str]:
            read.add(ref)
            return space.users(ref)

        graph = _Graph(space.resolve, users, lambda ref: space.objects[ref], space.objects.values)
        try:
            _neighbours(graph, query, lambda _ref: None)
        except DocumentError:
            return set()
        return read

    return consulted


async def carto_objects_snapshot(
    conn: asyncpg.Connection, key: ViewKey, query: ListQuery
) -> Snapshot | None:
    """La partie de la cartographie que lit une recherche par relation (ticket 35cfae90) :
    les relations de l'objet de `source` ou `cible`, ou celles que parcourt `voisin_de`,
    sans charger les autres objets. None sans ces filtres : la liste lit tout."""
    if _given(query, VOISIN_DE.name) is not None:
        return await partial(
            conn, key, [str(_given(query, VOISIN_DE.name))], _walk_consulted(query)
        )
    values = [str(v) for f in (SOURCE, CIBLE) if (v := _given(query, f.name)) is not None]
    if not values:
        return None

    def consulted(snap: Snapshot) -> set[str]:
        space = IndexedCartographie(snap)
        return {ref for value in values if (ref := space.resolve(value)) is not None}

    return await partial(conn, key, values, consulted)


def neighbourhood_tally(
    query: ListQuery, items: list[Item], facts: Mapping[str, Any]
) -> dict[str, Any]:
    """Le décompte de `voisin_de` (ticket 59ccd341), sur tous les éléments retenus — après
    l'identité partielle, la recherche et les droits —, pas sur la seule page : par type de
    relation, les entrantes et les sortantes au niveau 1 (une relation de l'objet vers
    lui-même compte dans les deux) ; le nombre d'objets atteints ; le niveau où le parcours
    a été coupé (None : rien de coupé). Rien sans `voisin_de`."""
    if _given(query, VOISIN_DE.name) is None:
        return {}
    start = facts.get("object")
    by_type: dict[str, dict[str, int]] = {}
    reached: set[str] = set()
    for item in items:
        direction = item.summary.get("direction")
        if direction is not None:
            counts = by_type.setdefault(str(item.identity["type"]), {"incoming": 0, "outgoing": 0})
            for side in ("incoming", "outgoing"):
                if direction in (side, "both"):
                    counts[side] += 1
        for side in ("source", "target"):
            end = item.summary.get(side)
            if isinstance(end, dict) and end.get("exists") and end.get("ref") != start:
                reached.add(str(end["ref"]))
    return {
        "neighbourhood": {
            "object": start,
            "depth": facts.get("depth"),
            "relations": [{"type": t, **by_type[t]} for t in sorted(by_type)],
            "objects_reached": len(reached),
            "truncated_at_level": facts.get("truncated_at_level"),
            "max_objects": NEIGHBOURS_MAX,
        }
    }


# --- Modèles, graphiques, règles, processus (ticket 3ad04bfc) ------------------------------


class _FileCarto:
    """Les modèles, règles et processus d'une copie de travail."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files: RepoFiles = DiskFiles(root)
        self._space: Cartographie | None = None

    def space(self) -> MapView:
        if self._space is None:
            self._space = read_cartographie(self.root)
        return self._space

    def process(self, path: str) -> dict[str, Any]:
        try:
            text = (self.root / path).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return {"readable": False}
        return process_summary(text)

    def decision(self, path: str) -> dict[str, Any]:
        try:
            text = (self.root / path).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return {"readable": False}
        return decision_summary(text)

    def sequence(self, key: str) -> tuple[dict[str, Any], str | None] | None:
        """Le contenu d'une séquence telle qu'écrite et sa version (les deux fichiers)."""
        # Les nombres se lisent aussi sur les anciennes clés : pas de conversion ici.
        document = sequence_document(self.root, key, convert=False)
        return None if document is None else (document.content, document.version)

    def version(self, path: str) -> str | None:
        return None  # celle du fichier, calculée par la liste


class _IndexCarto:
    """Les modèles, règles et processus d'une vue, lus dans l'index des documents."""

    def __init__(self, snap: Snapshot) -> None:
        self._snap = snap
        self.files: RepoFiles = IndexTexts(snap.files, CARTO_TEXT_FACT)
        self._space: IndexedCartographie | None = None

    def space(self) -> MapView:
        if self._space is None:
            self._space = IndexedCartographie(self._snap)
        return self._space

    def process(self, path: str) -> dict[str, Any]:
        found = self._snap.files.get(path)
        if found is None:
            raise FileNotFoundError(path)
        summary = (found[1] or {}).get(PROCESS_FACT)
        if not isinstance(summary, dict):
            raise LookupError(f"{path} : processus non gardé par l'index")
        return summary

    def decision(self, path: str) -> dict[str, Any]:
        found = self._snap.files.get(path)
        if found is None:
            raise FileNotFoundError(path)
        summary = (found[1] or {}).get(DECISION_FACT)
        if not isinstance(summary, dict):
            raise LookupError(f"{path} : décision non gardée par l'index")
        return summary

    def sequence(self, key: str) -> tuple[dict[str, Any], str | None] | None:
        """Comme `_FileCarto.sequence`, du texte exact que l'index garde des deux fichiers
        (ticket b81d7bf6). Un fichier qui n'est pas en UTF-8 : la séquence est illisible et
        l'index ne sait pas refaire sa version."""
        found = self._snap.files.get(sequence_path(key))
        if found is None:
            return None
        mermaid = self._sequence_text(sequence_path(key), found)
        annex_found = self._snap.files.get(annex_path(key))
        annex = "" if annex_found is None else self._sequence_text(annex_path(key), annex_found)
        if mermaid is None or annex is None:
            return {"mermaid": "", "extend": None}, None
        return sequence_content(mermaid.encode("utf-8"), annex.encode("utf-8"))

    @staticmethod
    def _sequence_text(path: str, found: tuple[str, dict[str, Any] | None]) -> str | None:
        facts = found[1] or {}
        if SEQUENCE_FACT not in facts:
            raise LookupError(f"{path} : séquence non gardée par l'index")
        text = facts[SEQUENCE_FACT]
        return text if isinstance(text, str) else None

    def version(self, path: str) -> str | None:
        found = self._snap.files.get(path)
        return found[0] if found is not None else None


_Carto = _FileCarto | _IndexCarto


def _carto_models(provider: _Carto, query: ListQuery) -> list[Item]:
    cat = catalog()
    wanted = _contained_object(provider, _given(query, "contains"))
    out = []
    for slug in diagram_slugs(provider.files):
        read = read_diagram_from(provider.files, slug, provider.space, cat)
        diagram = read.diagram
        problems = [{"code": p.code, "detail": p.detail, "field": p.field} for p in read.errors]
        related = (graphic_path(slug),)
        version = provider.version(read.path)
        if diagram is None:  # illisible : nommé, sans contenu
            if not wanted:
                summary = {"readable": False, "problems": problems}
                out.append(
                    Item({"slug": slug}, slug, read.path, summary, related=related, version=version)
                )
            continue
        retained = diagram.elements + diagram.relationships
        if wanted and not _keeps(retained, diagram.documents, wanted):
            continue
        summary = {
            "readable": True,
            "id": diagram.id,
            "description": diagram.description,
            "objects": len(diagram.elements),
            "relations": len(diagram.relationships),
            # La maquette (ticket 4a43e2d2) : éléments génériques et liens dessinés seulement,
            # dans les vues, sans objet ni relation de la cartographie derrière eux.
            "generics": dict(zip(("elements", "links"), diagram.generics(), strict=True)),
            "views": [
                {"id": v.id, "name": v.name, "viewpoint": v.viewpoint or None}
                for v in diagram.views
            ],
            "rules": diagram.rules,
            "problems": problems,
        }
        name = diagram.name or diagram.id
        # La description est cherchée par la recherche globale (ticket feb1dd99), après le
        # nom : elle vient du texte du modèle que l'index garde déjà, sans relire le dépôt.
        # Les tags aussi (ticket ee5256c9) : un modèle tagué « finance » se trouve en tapant
        # « finance », sans réindexation (l'index garde le texte entier du modèle).
        out.append(
            Item(
                {"slug": slug},
                name,
                read.path,
                summary,
                text=" ".join([diagram.description or "", *(diagram.tags or ())]).strip(),
                related=related,
                version=version,
            )
        )
    return out


def _contained_object(provider: _Carto, wanted: str | None) -> str | None:
    """L'objet du filtre `contains`. Décision de Gael (ticket 3b52c6c7) : il se désigne par
    `type/CLÉ` ; la clé seule reste admise quand un seul type la porte (compatible avec les
    agents qui l'envoient déjà) et garde alors son sens d'avant, exact puisqu'elle ne
    désigne qu'un objet — sans la convertir en `type/CLÉ`, dont le chemin déduit pourrait
    différer du nom réel du fichier. Portée par plusieurs types, elle est refusée en
    nommant les objets : sinon la liste mêlerait les modèles de deux objets différents
    (identité par type, ticket 421832ee). Une clé qu'aucun objet ne porte garde aussi
    l'ancien sens (la clé retenue par le modèle)."""
    if not wanted:
        return None
    type_slug, key = split_ref(wanted)
    if type_slug is not None:
        return wanted
    types = sorted({obj.type for obj in provider.space().by_path().values() if obj.key == key})
    if len(types) > 1:
        raise DocumentError(
            "list_filter_invalid",
            f"$.filters.{CONTAINS.name}",
            f"« {key} » est la clé de plusieurs objets : désigner l'objet par type/CLÉ.",
            received=wanted,
            expected=[object_ref(t, key) for t in types],
        )
    return wanted


def _keeps(retained: list[str], documents: list[str], wanted: str) -> bool:
    """Le modèle retient-il cet objet (`type/CLÉ`, ou une clé seule) ?"""
    type_slug, key = split_ref(wanted)
    if key not in retained:
        return False
    return type_slug is None or object_path(type_slug, key) in documents


def _carto_graphics(provider: _Carto, query: ListQuery) -> list[Item]:
    out = []
    for slug in diagram_slugs(provider.files):
        path = graphic_path(slug)
        if provider.files.is_file(path):
            summary = {"model": diagram_path(slug)}
            out.append(Item({"slug": slug}, slug, path, summary, version=provider.version(path)))
    return out


def _carto_rules(provider: _Carto, query: ListQuery) -> list[Item]:
    return [
        Item({"slug": slug}, slug, rules_path(slug), version=provider.version(rules_path(slug)))
        for slug in rule_slugs(provider.files)
    ]


def _searched(found: dict[str, Any]) -> str:
    """Le texte que la recherche globale cherche d'un processus ou d'une décision, après son
    nom : sa description (ticket feb1dd99) et ses tags (ticket 7658c23f), tirés de la
    synthèse que l'index garde (INDEXER_VERSION 38). Une synthèse d'avant (index pas encore
    refait, ou copie de travail) sans ces champs : texte vide, trouvé par son nom comme
    avant."""
    description = found.get("description")
    tags = found.get("tags")
    parts = [description if isinstance(description, str) else ""]
    parts += [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []
    return " ".join(parts).strip()


def _processes(provider: _Carto, query: ListQuery) -> list[Item]:
    wanted = _given(query, "detail_of")
    out = []
    for key in process_keys(provider.files):
        path = process_path(key)
        found = provider.process(path)
        version = provider.version(path)
        if not found.get("readable"):
            if not wanted:
                out.append(Item({"key": key}, key, path, {"readable": False}, version=version))
            continue
        if wanted and found.get("detail_of") != wanted:
            continue
        summary = {
            "readable": True,
            "detail_of": found.get("detail_of"),
            "has_diagram": found.get("has_diagram"),
            "elements": found.get("elements"),
        }
        name = found.get("name") or key
        out.append(Item({"key": key}, name, path, summary, text=_searched(found), version=version))
    return out


def _decisions(provider: _Carto, query: ListQuery) -> list[Item]:
    """Les décisions DMN (ticket 970e183d), comme les processus."""
    wanted = _given(query, "detail_of")
    out = []
    for key in decision_keys(provider.files):
        path = decision_path(key)
        found = provider.decision(path)
        version = provider.version(path)
        if not found.get("readable"):
            if not wanted:
                out.append(Item({"key": key}, key, path, {"readable": False}, version=version))
            continue
        if wanted and found.get("detail_of") != wanted:
            continue
        summary = {
            "readable": True,
            "version": found.get("version"),
            "detail_of": found.get("detail_of"),
            "has_diagram": found.get("has_diagram"),
            "decisions": found.get("decisions"),
            "inputs": found.get("inputs"),
        }
        name = found.get("name") or key
        out.append(Item({"key": key}, name, path, summary, text=_searched(found), version=version))
    return out


def _carto_on_files(
    build: Callable[[_Carto, ListQuery], list[Item]],
) -> Callable[[Path, ListQuery], list[Item]]:
    def lister(root: Path, query: ListQuery) -> list[Item]:
        return build(_FileCarto(root), query)

    return lister


def _carto_on_index(
    build: Callable[[_Carto, ListQuery], list[Item]],
) -> Callable[[Snapshot, ListQuery], list[Item]]:
    def lister(snap: Snapshot, query: ListQuery) -> list[Item]:
        return build(_IndexCarto(snap), query)

    return lister


carto_models = _carto_on_files(_carto_models)
carto_models_indexed = _carto_on_index(_carto_models)
carto_graphics = _carto_on_files(_carto_graphics)
carto_graphics_indexed = _carto_on_index(_carto_graphics)
carto_rules = _carto_on_files(_carto_rules)
carto_rules_indexed = _carto_on_index(_carto_rules)
processes = _carto_on_files(_processes)
processes_indexed = _carto_on_index(_processes)
decisions = _carto_on_files(_decisions)
decisions_indexed = _carto_on_index(_decisions)


SEQUENCE_DETAIL_OF = ListFilter(
    "detail_of",
    "Key (or type/KEY) of an object whose type is detailed by sequence diagrams: the sequences "
    "that detail it.",
)


def _resolved(space: MapView, value: Any) -> str | None:
    """L'objet (`type/CLÉ`) que désigne `value` dans la cartographie (clé seule comprise)."""
    found = space.find(value if isinstance(value, str) else None)
    return object_ref(found[1].type, found[1].key) if found is not None else None


def _sequences(provider: _Carto, query: ListQuery) -> list[Item]:
    """Les diagrammes de séquence : le Mermaid lu par le parseur du paquet urban-sequence
    (nombres de participants et de messages), nom, objet détaillé et liens lus dans
    l'annexe. La version d'un élément est celle du document (les deux fichiers), et l'annexe
    est un autre fichier du document (non publiée, la séquence l'est). Dans les fichiers ou
    dans l'index (ticket b81d7bf6), par le même calcul."""
    wanted = _given(query, "detail_of")
    space = provider.space() if wanted else None
    target = _resolved(space, str(wanted)) if space is not None else None
    out = []
    for key in sequence_keys(provider.files):
        found = provider.sequence(key)
        if found is None:
            continue
        content, version = found
        mermaid, extend = content["mermaid"], content["extend"]
        summary = sequence_summary(mermaid, None if extend is None else dump_yaml(extend))
        if wanted:
            detail = summary.get("detail_of")
            if space is None or _resolved(space, detail) != (target or wanted):
                continue
        # Le nom va dans l'élément (la clé à défaut) : la synthèse ne le remplace pas.
        name = summary.pop("name", None) or key
        # La description devient le texte cherché par la recherche globale (ticket feb1dd99),
        # avec les tags (ticket ee5256c9) ; retirées de la synthèse pour que la liste rende
        # les mêmes champs qu'avant.
        description = summary.pop("description", None) or ""
        text = " ".join([description, *(summary.pop("tags", None) or ())]).strip()
        path, related = sequence_path(key), (annex_path(key),)
        out.append(
            Item({"key": key}, name, path, summary, text=text, version=version, related=related)
        )
    return out


sequences = _carto_on_files(_sequences)
sequences_indexed = _carto_on_index(_sequences)


def sequence_icons(root: Path, query: ListQuery) -> list[Item]:
    """Le catalogue d'icônes des séquences (feature b5d89076), comme l'écran le liste : le jeu
    de base d'Ossie et les icônes de l'espace, qui s'y ajoutent ou remplacent celle de même
    nom, avec les types qui les proposent. Un SVG de l'espace refusé par les règles de l'enabler
    est listé aussi, avec le code de son refus : l'agent peut le lire et le corriger. Une icône
    d'Ossie n'a pas de fichier dans l'espace : sa version est celle de son contenu."""
    catalog = read_icon_catalog(root)
    # Seuls les fichiers dont le nom est une identité possible : un autre fichier du dossier
    # (nom inattendu) est signalé par la validation, il ne se lit pas comme une icône.
    refused = {
        stem: p.code
        for p in catalog.problems
        if is_valid_icon_name(
            stem := p.path.removeprefix(f"{ICONS_DIR}/").removesuffix(ICON_SUFFIX)
        )
        and p.path == icon_path(stem)
    }
    proposed: dict[str, list[str]] = {}
    for slug, name in read_type_icons(root).items():
        proposed.setdefault(name, []).append(slug)
    out = []
    for name in sorted(set(catalog.icons) | set(refused)):
        own = (root / icon_path(name)).is_file()
        icon = catalog.icons.get(name)
        summary: dict[str, Any] = {
            "origin": ORIGIN_SPACE if own else ORIGIN_OSSIE,
            "overrides": own and icon is not None and icon.overrides,
            "types": proposed.get(name, []),
        }
        if name in refused:
            summary |= {"origin": ORIGIN_SPACE, "overrides": False, "problem": refused[name]}
        version = None if own or icon is None else value_version(icon.svg)
        out.append(Item({"name": name}, name, icon_path(name), summary, version=version))
    return out


def sequence_settings(root: Path, query: ListQuery) -> list[Item]:
    """Le réglage des séquences de l'espace (feature b5d89076), s'il est écrit : l'écart entre
    participants, et le problème d'une valeur invalide (l'écart retombe alors sur 42)."""
    if not (root / SETTINGS_PATH).is_file():
        return []
    gap, problems = read_space_gap(root)
    summary: dict[str, Any] = {"participant_gap": gap, "default": DEFAULT_GAP}
    if problems:
        summary["problems"] = [p.code for p in problems]
    return [Item({}, "Réglage des séquences", SETTINGS_PATH, summary)]


# --- Référentiels -------------------------------------------------------------------------


class _FileReferentiels:
    """Les référentiels d'une vue, lus dans les fichiers."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def names(self) -> list[str]:
        return list_referentiels(self.root)

    def read(self, name: str) -> Any:
        return published.readable(name, lambda n: read_referentiel(self.root, n))

    def version(self, path: str) -> str | None:
        return None  # celle du fichier, calculée par la liste


class _IndexReferentiels:
    """Les référentiels d'une vue, lus dans l'index des documents (ticket c854ad1e)."""

    def __init__(self, snap: Snapshot) -> None:
        self.files = snap.files
        self.referentiels = IndexedReferentiels(snap.files)

    def names(self) -> list[str]:
        return self.referentiels.names()

    def read(self, name: str) -> Any:
        return published.readable(name, self.referentiels.read)

    def version(self, path: str) -> str | None:
        found = self.files.get(path)
        return found[0] if found is not None else None


_Referentiels = _FileReferentiels | _IndexReferentiels


def referentiel_models(root: Path, query: ListQuery) -> list[Item]:
    return _referentiel_models(_FileReferentiels(root))


def referentiel_models_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """`referentiel_models`, tirée de l'index des documents (ticket c854ad1e)."""
    return _referentiel_models(_IndexReferentiels(snap))


def _referentiel_models(provider: _Referentiels) -> list[Item]:
    out = []
    for summary in published.summaries_of(provider.names(), provider.read):
        name = summary.pop("name")
        title = summary.get("title") or name
        path = model_path(name)
        out.append(
            Item({"referentiel": name}, title, path, summary, version=provider.version(path))
        )
    return out


def _scalars(value: dict[str, Any]) -> str:
    return " ".join(str(v) for v in value.values() if isinstance(v, str | int | float))


def referentiel_values(root: Path, query: ListQuery) -> list[Item]:
    """Les valeurs, triées par clé comme `search_referentiel_values` ; `equals` filtre
    par égalité exactement comme elle (même fonction du service)."""
    return _referentiel_values(_FileReferentiels(root), query)


def referentiel_values_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """`referentiel_values`, tirée de l'index des documents (ticket c854ad1e)."""
    return _referentiel_values(_IndexReferentiels(snap), query)


def _referentiel_values(provider: _Referentiels, query: ListQuery) -> list[Item]:
    name = query.identity.get("referentiel")
    equals = _given(query, "equals") or {}
    if equals and not name:
        raise DocumentError(
            "list_filter_invalid",
            "$.filters.equals",
            "« equals » filtre les valeurs d'un référentiel : donner aussi identity.referentiel.",
        )
    names = [str(name)] if name else provider.names()
    out = []
    for ref_name in names:
        try:
            ref = provider.read(ref_name)
            found = published.search_in(ref, equals, sys.maxsize, 0)
        except ReferentielError as exc:
            if exc.code == "referentiel_filter_unknown":
                prop = exc.detail.get("property")
                raise DocumentError(
                    "list_filter_invalid",
                    f"$.filters.equals.{prop}",
                    f"« {prop} » n'est pas une propriété simple de premier niveau du "
                    f"référentiel « {ref_name} » : elle ne peut pas servir de filtre.",
                    received=prop,
                ) from None
            if name:
                raise
            continue  # un référentiel illisible ne casse pas la liste de tous
        fields = model_key(ref.model)
        for value in found["values"]:
            parts = key_of(value, fields) or ()
            single = len(fields) == 1 and parts
            key: Any = parts[0] if single else dict(zip(fields, parts, strict=False))
            out.append(
                Item(
                    {"referentiel": ref_name, "key": key},
                    " / ".join(str(p) for p in parts),
                    values_path(ref_name),
                    {"value": value},
                    text=_scalars(value),
                    version=value_version(value),
                )
            )
    return out


# --- Sources, en lecture seule (epic « lectures communes », ticket 88fd2cc5) --------------


def sources(root: Path, query: ListQuery) -> list[Item]:
    """Ce que rendait `list_sources` : chaque source et son manifeste ; un manifeste
    illisible est listé avec son erreur (`ok: false`), jamais ignoré en silence."""
    return _sources_list(_FileSources(root), query)


def sources_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """`sources`, tirée de l'index des documents (ticket 3492625e)."""
    return _sources_list(_IndexSources(snap), query)


def _sources_list(provider: _Provider, query: ListQuery) -> list[Item]:
    wanted = _given(query, "type")
    out = []
    for entry in provider.tree():
        manifest = entry.manifest
        if wanted is not None and (manifest is None or manifest.type != wanted):
            continue
        valid = is_valid_source_slug(entry.slug)
        directory = source_rel_dir(entry.slug) if valid else f"{SOURCES_DIR}/{entry.slug}"
        if manifest is None:
            summary: dict[str, Any] = {"ok": False, "error": entry.error}
            name, text = entry.slug, ""
        else:
            summary = {
                "ok": True,
                "label": manifest.label,
                "type": manifest.type,
                "connection": manifest.connection,
                "parameters": manifest.parameters,
            }
            # Le propriétaire « type/CLÉ » : la recherche globale le nomme sur le résultat.
            if manifest.owner:
                summary["owner"] = manifest.owner
            name, text = manifest.label or entry.slug, f"{manifest.type} {manifest.connection}"
        path = f"{directory}/{MANIFEST_FILENAME}"
        out.append(
            Item(
                {"source": entry.slug},
                name,
                path,
                summary,
                text=text,
                version=provider.version(path),
                changes_under=directory,
            )
        )
    return out


def sources_connection_problem(index: SpaceConnectionIndex, items: list[Item]) -> list[Item]:
    """Chaque source lisible avec `connection_problem` (tickets 1744d1c0 et 7ed258bb) : la
    même règle et le même champ que la liste des sources de l'écran, calculés sur les
    connexions de l'espace et les empreintes de la branche lues une fois
    (`SOURCES_COMPLEMENT`). `connection` reste le slug cité."""
    return [
        replace(
            item,
            summary={
                **item.summary,
                "connection_problem": connection_problem(
                    index,
                    item.summary["type"],
                    item.summary["connection"],
                    item.identity["source"],
                    item.summary["parameters"],
                ),
            },
        )
        if item.summary.get("ok")
        else item
        for item in items
    ]


SOURCES_COMPLEMENT = ListComplement(db_space_connection_index, sources_connection_problem)


# --- Schémas raw et d'assets, en lecture seule (ticket 56f3784a) --------------------------


class _FileSources:
    """Les sources d'une vue, lues dans les fichiers : manifestes et règles de tri.
    Rien de raw : raw vit en base (epic « Raw hors du dépôt de travail ») ; les listes
    qui le lisent passent par l'index et la base (`_IndexSources`)."""

    def __init__(self, root: Path) -> None:
        self.root = root

    # Les lectures du service commun des sources, comme l'écran (ticket 29e685a2).
    def slugs(self) -> list[str]:
        return [entry.slug for entry in source_actions.read_entries(self.root)]

    def tree(self) -> list[SourceEntry]:
        return source_actions.read_entries(self.root)

    def tri_rules_raw(self, source: str) -> list[dict[str, Any]]:
        return read_tri_rules_raw(self.root, source)

    def version(self, path: str) -> str | None:
        return None  # celle du fichier, calculée par la liste


class _IndexSources:
    """Les sources d'une vue, lues dans l'index des documents (ticket 4618ee38) : les
    mêmes règles, nourries par les faits que l'index garde de chaque fichier ; raw y
    vient de la base (`raw_documents.with_space_raw`, ticket 69c297b7)."""

    def __init__(self, snap: Snapshot) -> None:
        self.files = snap.files
        self.sources = IndexedSources(snap.files)

    def slugs(self) -> list[str]:
        return self.sources.slugs()

    def tree(self) -> list[SourceEntry]:
        return self.sources.tree()

    def tri_rules_raw(self, source: str) -> list[dict[str, Any]]:
        return self.sources.source(source).tri_rules_raw()

    def curation(self, source: str, rules: Any, show_excluded: bool) -> list[CurationObject]:
        return self.sources.source(source).curation(list(rules), show_excluded)

    def tri_rules(self, source: str) -> list[TriRule]:
        return self.sources.source(source).tri_rules()

    def application(self, source: str) -> _Application:
        return _Application.indexed(self.sources.source(source))

    def extension(self, path: str) -> dict[str, Any] | None:
        found = self.files.get(path)
        if found is None:
            return None
        facts = (found[1] or {}).get("raw_extend") or {}
        return dict(facts.get("summary") or {"readable": False})

    def version(self, path: str) -> str | None:
        found = self.files.get(path)
        return found[0] if found is not None else None


_Provider = _FileSources | _IndexSources


def _sources(provider: _Provider, query: ListQuery) -> list[str]:
    """La source demandée (refus nommé si elle n'existe pas), ou toutes."""
    wanted = query.identity.get("source")
    known = provider.slugs()
    if wanted is None:
        return known
    if wanted not in known:
        raise DocumentError(
            "write_identity_invalid",
            "source",
            f"La source « {wanted} » n'existe pas dans l'espace "
            "(list_documents, type de document « source »).",
            received=wanted,
        )
    return [str(wanted)]


class _Application:
    """La cartographie applicative d'une source, calculée comme la vue « Application »
    de l'Explorateur (même lecture de raw, mêmes règles) : ce que rendait
    `list_modules` pour chaque module, et les objets qui appartiennent à chacun."""

    def __init__(
        self,
        source: str,
        entries: SourceEntries,
        load: Callable[[str], dict[str, Any]],
    ) -> None:
        view = application_view(entries)
        modules: list[dict[str, Any]] = view["modules"]
        self.source, self.entries, self.modules = source, entries, modules
        # Les `.extend.yaml` de `raw/`, déjà lus (faits de l'index, raw en base).
        self._load = load
        by_id = {m["id"]: m for m in modules}
        members = members_by_module(entries)

        def ref(module: dict[str, Any]) -> dict[str, str]:
            return {"name": module["file"], "title": module["title"]}

        self.summaries = {
            m["file"]: {
                "nature": m["nature"],
                "targets": m["targets"],
                "language": m["language"],
                "project": m["project"],
                "counts": {
                    "classes": m["counts"]["classes"],
                    "entry_points": m["counts"]["entry_points"],
                    "public_methods": m["counts"]["methods"],
                },
                "depends_on": [
                    ref(by_id[d["id"]])
                    if d["id"] in by_id
                    else {"project": d["project"], "external": True}
                    for d in m["dependencies"]
                ],
                "used_by": [ref(by_id[d]) for d in m["dependents"] if d in by_id],
            }
            for m in modules
        }
        self.members = {m["file"]: {o.file for o in members[m["id"]]} for m in modules}
        self.titles = {m["title"].casefold(): m["file"] for m in modules}

    @classmethod
    def indexed(cls, source: IndexedSource) -> _Application:
        """La cartographie applicative d'une source, lue dans l'index des documents."""
        return cls(source.slug, source.entries(), load=source.extension_document)

    def members_of(self, source: str, wanted: str) -> set[str]:
        """Les objets d'un module, désigné par son nom de schéma ou son titre."""
        return self.members[self.module_name(source, wanted)]

    def module_name(self, source: str, wanted: str) -> str:
        """Le nom de schéma d'un module désigné par son nom ou son titre."""
        name = wanted if wanted in self.members else self.titles.get(wanted.casefold())
        if name is None:
            raise DocumentError(
                "list_filter_invalid",
                "$.filters.module",
                f"« {wanted} » n'est pas un module de la source « {source} » "
                "(list_documents, type de document « schema_raw », filters {kind: 'module'}).",
                received=wanted,
                expected=sorted(self.members),
            )
        return name

    def entry_points(self) -> list[tuple[dict[str, str], dict[str, Any]]]:
        """Les points d'entrée de chaque module, comme l'aperçu d'un module de la vue
        « Application » (`module_detail`) : (identité, contenu)."""
        out = []
        for module in self.modules:
            detail = module_detail(self.entries, module["file"], _no_text, self._load) or {}
            out += [_entry_point(p, module) for p in detail.get("entry_points", [])]
        return out


def _no_text(_name: str) -> str | None:
    """Aucun texte de `.extend.yaml` à relire : `module_detail` lit leurs faits."""
    return None


def _entry_point(
    point: dict[str, Any], module: dict[str, Any]
) -> tuple[dict[str, str], dict[str, Any]]:
    """Un point d'entrée : son identité (le schéma qui le porte, la méthode, et pour
    une route HTTP le verbe et la route ; jamais un chemin de fichier) et ce que
    rendait `list_entry_points`."""
    contract = point.get("contract")
    owner = point.get("owner_file") or module["file"]
    kind = str(point.get("kind") or "")
    verb_route = f"{point.get('verb') or ''} {point.get('route') or ''}".strip()
    endpoint = (verb_route or kind) if kind == "http" else kind
    # « * » : la classe elle-même est le point d'entrée (aucune méthode).
    identity = {"owner": owner, "method": point.get("method") or "*", "endpoint": endpoint}
    content = {
        "kind": point.get("kind"),
        "verb": point.get("verb"),
        "route": point.get("route"),
        "method": point.get("method"),
        "owner": point.get("owner"),
        "owner_name": owner,
        "module": module["title"],
        "module_name": module["file"],
        "contract_status": contract["status"] if contract else "not_compared",
        "contract_operations": (contract or {}).get("operations") or [],
    }
    return identity, content


def _extension_path(source: str, owner: str) -> str:
    return f"{source_rel_dir(source)}/{RAW_DIR}/{extend_file(raw_key_of(owner))}"


def entry_points_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Ce que rendait `list_entry_points` (ticket 15c43ed1) : les points d'entrée d'une
    source, filtrables par module, par état au contrat et par nature ; tirée de l'index
    des documents (ticket 4618ee38) et de raw en base (ticket 69c297b7)."""
    return _entry_points(_IndexSources(snap), query)


def _entry_points(provider: _IndexSources, query: ListQuery) -> list[Item]:
    wanted_module = _module_filter(query)
    status = _given(query, "contract_status")
    nature = _given(query, "kind")
    out = []
    for source in _sources(provider, query):
        app = provider.application(source)
        module = app.module_name(source, wanted_module) if wanted_module else None
        for identity, content in app.entry_points():
            if module is not None and content["module_name"] != module:
                continue
            if status is not None and content["contract_status"] != status:
                continue
            if nature is not None and content["kind"] != nature:
                continue
            carrier = content["owner"] or content["module"]
            name = f"{carrier}.{identity['method']}"
            if content["kind"] == "http":
                name = identity["endpoint"]
            out.append(
                Item(
                    {"source": source, **identity},
                    name,
                    _extension_path(source, identity["owner"]),
                    content,
                    text=f"{content['method'] or ''} {content['owner'] or ''} {content['module']}",
                    version=value_version(content),
                )
            )
    return out


def entry_point_indexed(snap: Snapshot, location: Location) -> Document | None:
    """Un point d'entrée lu comme `entry_points_indexed` le liste : depuis les faits de
    l'index, raw compris (pris en base, ticket 69c297b7)."""
    provider = _IndexSources(snap)
    source = str(location.identity["source"])
    if source not in provider.slugs():
        return None
    return _entry_point_document(provider.application(source), location)


def _entry_point_document(app: _Application, location: Location) -> Document | None:
    source = str(location.identity["source"])
    for identity, content in app.entry_points():
        if {"source": source, **identity} == dict(location.identity):
            return Document(content, value_version(content), location.path or "")
    return None


def _module_filter(query: ListQuery) -> Any:
    wanted = _given(query, "module")
    if wanted is not None and "source" not in query.identity:
        raise DocumentError(
            "list_filter_invalid",
            "$.filters.module",
            "« module » désigne un module d'une source : donner aussi identity.source.",
        )
    return wanted


def raw_schemas_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Ce que rendait `list_raw_schemas` : chaque schéma collecté, son nombre de champs
    et s'il est retenu en asset. Un module porte en plus ce que rendait `list_modules`
    (ticket dcc52af7) ; filtres `kind` (nature de l'objet) et `module` (ses objets).
    Tirée de l'index des documents (ticket 4618ee38) et de raw en base (ticket
    69c297b7)."""
    return _raw_schemas(_IndexSources(snap), query)


def _raw_schemas(provider: _IndexSources, query: ListQuery) -> list[Item]:
    wanted_kind = _given(query, "kind")
    wanted_module = _module_filter(query)
    out = []
    for source in _sources(provider, query):
        directory = source_rel_dir(source)
        objects = [o for o in provider.curation(source, (), True) if not o.orphan]
        needed = wanted_module is not None or any(o.kind == MODULE_KIND for o in objects)
        app = provider.application(source) if needed else None
        members = app.members_of(source, wanted_module) if app and wanted_module else None
        for obj in objects:
            if wanted_kind is not None and obj.kind != wanted_kind:
                continue
            if members is not None and obj.path not in members:
                continue
            summary = {"title": obj.title, "kind": obj.kind, "fields": obj.fields}
            module = app.summaries.get(obj.path, {}) if app else {}
            path = f"{directory}/{RAW_DIR}/{obj.path}"
            out.append(
                Item(
                    {"source": source, "name": obj.path},
                    obj.title or obj.path,
                    path,
                    {**summary, "retained": obj.retained, **module},
                    version=provider.version(path),
                )
            )
    return out


def module_views_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Les modules d'une source dont la vue a des ancres choisies (type `vue_module`),
    tirés de l'index des documents et de raw en base (ticket 69c297b7) : les ancres
    choisies d'une vue sont les faits `module_view` de son fichier sous `views/` (les
    liens qui ne sont pas tout en `auto`, ticket 1e5b3664), son titre celui du schéma
    du module en base."""
    provider = _IndexSources(snap)
    wanted = query.identity.get("module")
    wanted_key = raw_key_of(wanted) if isinstance(wanted, str) else None
    out = []
    for source in _sources(provider, query):
        directory = f"{source_rel_dir(source)}/{VIEWS_DIR}"
        prefix = f"{directory}/"
        names = sorted(
            path[len(prefix) :]
            for path in snap.files
            if path.startswith(prefix) and is_view_name(path[len(prefix) :])
        )
        for name in names:
            key = raw_key_of(name)
            if wanted_key is not None and key != wanted_key:
                continue
            path = f"{directory}/{name}"
            chosen = sorted(str(a[0]) for a in _fact(snap, path, "module_view") or [])
            if not chosen:
                continue
            schema = f"{source_rel_dir(source)}/{RAW_DIR}/{key}.schema.yaml"
            doc = (_fact(snap, schema, "raw_schema") or {}).get("doc")
            title = str(doc.get("title") or "") if isinstance(doc, dict) else ""
            out.append(
                Item(
                    {"source": source, "module": key},
                    title or key,
                    path,
                    {"title": title, "anchors": len(chosen), "links": chosen},
                    version=provider.version(path),
                )
            )
    return out


def _fact(snap: Snapshot, path: str, role: str) -> Any:
    found = snap.files.get(path)
    return (found[1] or {}).get(role) if found is not None else None


def raw_extensions_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Les objets raw qui ont une extension (`<clé>.extend.yaml` : méthodes d'une
    classe, fonctions libres d'un module), ce que lisait `get_functions` (ticket
    2c069134). Filtre `module` : les objets d'un module (la règle de l'Explorateur).
    Tirée de l'index des documents (ticket 4618ee38) et de raw en base (ticket
    69c297b7)."""
    return _raw_extensions(_IndexSources(snap), query)


def _raw_extensions(provider: _IndexSources, query: ListQuery) -> list[Item]:
    wanted_module = _module_filter(query)
    out = []
    for source in _sources(provider, query):
        directory = f"{source_rel_dir(source)}/{RAW_DIR}"
        objects = [o for o in provider.curation(source, (), True) if not o.orphan]
        members = (
            provider.application(source).members_of(source, wanted_module)
            if (wanted_module is not None)
            else None
        )
        for obj in objects:
            if members is not None and obj.path not in members:
                continue
            extension = f"{directory}/{extend_file(raw_key_of(obj.path))}"
            summary = provider.extension(extension)
            if summary is None:
                continue
            out.append(
                Item(
                    {"source": source, "name": obj.path},
                    obj.title or obj.path,
                    extension,
                    {"title": obj.title, "kind": obj.kind, **summary},
                    version=provider.version(extension),
                )
            )
    return out


def asset_schemas_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Ce que rendait `list_assets` : chaque asset retenu, orphelin ou non (son raw a
    disparu de la base), et la règle de tri qui l'écarte ; tirée de l'index des
    documents (ticket 4618ee38) et de raw en base (ticket 8e38a05e)."""
    return _asset_schemas(_IndexSources(snap), query)


def _asset_schemas(provider: _IndexSources, query: ListQuery) -> list[Item]:
    out = []
    for source in _sources(provider, query):
        directory = source_rel_dir(source)
        for obj in provider.curation(source, provider.tri_rules(source), True):
            if obj.retained == "none":
                continue
            base = f"{directory}/{ASSETS_DIR}"
            summary = {
                "title": obj.title,
                "kind": obj.kind,
                "fields": obj.fields,
                "retained": obj.retained,
                "orphan": obj.orphan,
                "excluded_by": obj.excluded_by,
            }
            out.append(
                Item(
                    {"source": source, "name": obj.path},
                    obj.title or obj.path,
                    f"{base}/{obj.path}",
                    summary,
                    version=provider.version(f"{base}/{obj.path}"),
                    # Le travail humain sur l'asset (non publié s'il l'est).
                    related=(f"{base}/{extend_name(obj.path)}",),
                )
            )
    return out


# --- Règles (ticket 71347227) ------------------------------------------------------------


class _FileGovernance:
    """La gouvernance d'une copie de travail."""

    def __init__(self, root: Path) -> None:
        self.files: RepoFiles = DiskFiles(root)

    def version(self, path: str) -> str | None:
        return None  # celle du fichier, calculée par la liste


class _IndexGovernance:
    """La gouvernance d'une vue, lue dans l'index des documents (ticket bb279dd6)."""

    def __init__(self, snap: Snapshot) -> None:
        self.files: RepoFiles = governance_index_files(snap.files)
        self._blobs = snap.files

    def version(self, path: str) -> str | None:
        found = self._blobs.get(path)
        return found[0] if found is not None else None


_Governance = _FileGovernance | _IndexGovernance


def _on_files(
    build: Callable[[_Governance, ListQuery], list[Item]],
) -> Callable[[Path, ListQuery], list[Item]]:
    def lister(root: Path, query: ListQuery) -> list[Item]:
        return build(_FileGovernance(root), query)

    return lister


def _on_index(
    build: Callable[[_Governance, ListQuery], list[Item]],
) -> Callable[[Snapshot, ListQuery], list[Item]]:
    def lister(snap: Snapshot, query: ListQuery) -> list[Item]:
        return build(_IndexGovernance(snap), query)

    return lister


def _rule_items(
    provider: _Governance, store: Any, builtins: Any, files: Any, state_file: str, extra: Any
) -> list[Item]:
    """Les règles natives (fournies par Ossie, leur état dans le dépôt) puis celles du
    dépôt, valides ou non (une règle invalide porte ses erreurs)."""
    disabled = store.service.builtin_disabled_from(provider.files)
    out = []
    for rule in builtins:
        doc = store.native_with(rule.id, disabled)
        summary = {"native": True, "enabled": doc["enabled"], **extra(rule), "errors": []}
        out.append(
            Item({"id": rule.id}, rule.name, state_file, summary, version=value_version(doc))
        )
    for found in files:
        rule_id = PurePosixPath(found.rel).stem
        rule = found.rule
        summary = {
            "native": False,
            "enabled": rule.enabled if rule else None,
            **(extra(rule) if rule else {}),
            "errors": list(found.errors),
        }
        out.append(
            Item(
                {"id": rule_id},
                rule.name if rule else rule_id,
                found.rel,
                summary,
                version=provider.version(found.rel),
            )
        )
    return out


def _tag_rule_items(provider: _Governance, query: ListQuery) -> list[Item]:
    return _rule_items(
        provider,
        TagRuleStore(),
        builtin_rules(),
        tag_rules_from(provider.files),
        tag_rule_service.BUILTIN_STATE_FILE,
        lambda r: {"tags": list(r.tags)},
    )


def _classification_rule_items(provider: _Governance, query: ListQuery) -> list[Item]:
    schemes = schemes_from(provider.files)

    def extra(rule: Any) -> dict[str, Any]:
        return {
            "scheme": rule.scheme,
            "values": list(rule.values),
            "effect_errors": classification_rule_service.effect_errors(rule, schemes),
        }

    return _rule_items(
        provider,
        ClassificationRuleStore(),
        builtin_classification_rules(),
        classification_rules_from(provider.files),
        classification_rule_service.BUILTIN_STATE_FILE,
        extra,
    )


tag_rule_items = _on_files(_tag_rule_items)
tag_rule_items_indexed = _on_index(_tag_rule_items)
classification_rule_items = _on_files(_classification_rule_items)
classification_rule_items_indexed = _on_index(_classification_rule_items)


def tri_rules(root: Path, query: ListQuery) -> list[Item]:
    """Les règles de tri de chaque source (la section `triage` de son manifeste)."""
    return _tri_rules(_FileSources(root), query)


def tri_rules_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """`tri_rules`, tirée de l'index des documents (ticket 3492625e)."""
    return _tri_rules(_IndexSources(snap), query)


def _tri_rules(provider: _Provider, query: ListQuery) -> list[Item]:
    out = []
    for source in _sources(provider, query):
        rules = provider.tri_rules_raw(source)
        out.append(
            Item(
                {"source": source},
                source,
                f"{source_rel_dir(source)}/{MANIFEST_FILENAME}",
                {"rules": len(rules)},
                version=value_version(rules),
            )
        )
    return out


# --- Gouvernance --------------------------------------------------------------------------


def _relation_profile_items(provider: _Governance, query: ListQuery) -> list[Item]:
    """Les profils de relations, comme l'écran les liste : le profil fourni n'apparaît
    qu'une fois (sa version de l'espace s'il en a une), puis ceux de l'espace."""
    files = {
        f.rel.rsplit("/", 1)[-1].removesuffix(".yaml"): f
        for f in profile_files_from(provider.files)
    }
    builtins = {p.id: p for p in builtin_profiles()}
    out = []
    for profile_id in [*builtins, *sorted(set(files) - set(builtins))]:
        file = files.get(profile_id)
        profile = file.profile if file else builtins[profile_id]
        summary: dict[str, Any] = {
            "builtin": profile_id in builtins,
            "customized": file is not None and profile_id in builtins,
        }
        if profile is None:
            summary["errors"] = list(file.errors) if file else []
        else:
            summary |= {"name": profile.name, "rules": len(profile.rules)}
        doc = relation_profile_document(profile) if profile else None
        path = relation_profile_path(profile_id)
        out.append(
            Item(
                {"id": profile_id},
                profile.name if profile else profile_id,
                path,
                summary,
                text=profile.description if profile else "",
                # Le profil fourni non personnalisé n'a pas de fichier : la version de
                # son contenu, comme à la lecture.
                version=(value_version(doc) if file is None and doc else provider.version(path)),
            )
        )
    return out


def _tags(provider: _Governance, query: ListQuery) -> list[Item]:
    out = []
    for tag in tags_from(provider.files):
        # Même écart que les classifications (ticket cd5968b4) : un identifiant écrit à
        # la main inutilisable (`A B`) est signalé par la validation, pas listé.
        path = path_or_none(tag_path, tag.id)
        if path is None:
            continue
        summary = {k: v for k, v in asdict(tag).items() if k != "id"}
        out.append(
            Item(
                {"id": tag.id},
                tag.id,
                path,
                summary,
                text=tag.description,
                version=provider.version(path),
            )
        )
    return out


def _classifications(provider: _Governance, query: ListQuery) -> list[Item]:
    out = []
    for scheme in schemes_from(provider.files):
        # Identifiant écrit à la main inutilisable (`a/b`, ticket a1f86c01) : écarté de la
        # liste, signalé par la validation, au lieu de faire échouer toute la liste.
        path = path_or_none(scheme_path, scheme.id)
        if path is None:
            continue
        summary = {k: v for k, v in asdict(scheme).items() if k not in ("id", "name")}
        out.append(
            Item(
                {"id": scheme.id},
                scheme.name,
                path,
                summary,
                text=scheme.description,
                version=provider.version(path),
            )
        )
    return out


def _certifications(provider: _Governance, query: ListQuery) -> list[Item]:
    out = []
    for cert in certs_from(provider.files):
        path = path_or_none(cert_path, cert.id)  # même écart que les classifications
        if path is None:
            continue
        summary = {k: v for k, v in asdict(cert).items() if k not in ("slug", "name")}
        out.append(
            Item(
                {"slug": cert.slug},
                cert.name,
                path,
                summary,
                text=cert.description,
                version=provider.version(path),
            )
        )
    return out


relation_profile_items = _on_files(_relation_profile_items)
relation_profile_items_indexed = _on_index(_relation_profile_items)
tags = _on_files(_tags)
tags_indexed = _on_index(_tags)
classifications = _on_files(_classifications)
classifications_indexed = _on_index(_classifications)
certifications = _on_files(_certifications)
certifications_indexed = _on_index(_certifications)
