"""L'Explorateur raw, lu dans l'index des documents et dans le raw en base (tickets
ae14a99b « Un seul index » et e9016242, epic « Raw hors du dépôt de travail »).

Partagé par l'API de l'écran et la surface MCP. Il n'y a plus d'index propre à
l'Explorateur : ses sources se reconstruisent depuis l'index des documents de la vue
lue (manifestes, assets, gouvernance) et depuis le raw de l'espace **en base**
(`sources/raw_index.py` ; `with_raw` fait la fusion : le `raw/` de la vue n'est plus lu ;
les ancres choisies des modules, travail humain, viennent de `views/` de la vue), avec
les mêmes règles que les listes
de l'agent (`sources/raw_facts.py`, ticket 4618ee38), puis les tags, classifications et
relations virtuelles se calculent sur toutes les sources à la fois, comme avant, avec la
gouvernance lue dans le même index (ticket bb279dd6).

Badges « nouveau » / « modifié » : par rapport à la **collecte précédente** de la source
(`RawIndex.previous`), que la personne lise la vue publiée ou son brouillon — raw est par
espace, pas par branche.

Fraîcheur : celle de l'index des documents (`DraftWorkdir.indexed_view`) et du raw en
base (`db_raw_digest`, qui change à chaque collecte). Le résultat est gardé en mémoire
tant que les fichiers de `sources/` et `governance/` de la vue et le raw de l'espace
gardent la même empreinte. Un clic ne relit même pas l'index : tant que la tête publiée,
la révision du brouillon (`DraftWorkdir.view_signature`) et l'empreinte du raw (deux
lectures bon marché) n'ont pas bougé, le résultat déjà calculé sert tel quel. Une clé
d'API (sans personne) lit la vue publiée.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

import asyncpg
import structlog

from ossie_studio.doc_index import search
from ossie_studio.doc_index.extract import INDEXER_VERSION
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.governance.builtin_classification_rules import (
    BUILTIN_CLASSIFICATION_RULES_VERSION,
)
from ossie_studio.governance.builtin_tag_rules import BUILTIN_RULES_VERSION
from ossie_studio.governance.classification_rules import (
    active_classification_rules_from,
    classification_removals_from,
)
from ossie_studio.governance.files import GOVERNANCE_PREFIX, index_files
from ossie_studio.governance.relation_profiles import BUILTIN_PROFILES_VERSION, all_profiles_from
from ossie_studio.governance.repo import schemes_from
from ossie_studio.governance.tag_rules import (
    PATTERN_ENGINE,
    active_rules_from,
    tag_removals_from,
)
from ossie_studio.models import GitSpace
from ossie_studio.read_timing import measured_read, raw_db_read
from ossie_studio.sources.explorer import (
    INDEX_FORMAT,
    SourceEntries,
    SourceMeta,
    build_source_entries,
)
from ossie_studio.sources.explorer_classes import apply_classification_rules
from ossie_studio.sources.explorer_graph import ReferenceGraph
from ossie_studio.sources.explorer_relations import apply_relation_profiles
from ossie_studio.sources.explorer_tags import apply_tag_rules
from ossie_studio.sources.paths import SOURCES_DIR
from ossie_studio.sources.pending import db_pending_sources
from ossie_studio.sources.raw_facts import IndexedSources
from ossie_studio.sources.raw_index import Facts, db_raw_index, with_raw
from ossie_studio.sources.raw_store import (
    RawCollection,
    db_get_raw_object,
    db_list_raw_collections,
    db_raw_digest,
)
from ossie_studio.sources.tri import TRI_PATTERN_ENGINE

log = structlog.get_logger(__name__)

_SOURCES_PREFIX = f"{SOURCES_DIR}/"
_PREFIXES = (_SOURCES_PREFIX, GOVERNANCE_PREFIX)
# Le calcul dépend aussi du produit : format des entrées, règles et profils fournis,
# extraction de l'index, moteur des motifs `/…/` (passage à RE2, ticket a25d5ee4 : une
# règle refusée jusqu'ici peut s'appliquer). Une nouvelle livraison recalcule.
_PRODUCT = (
    f"v{INDEX_FORMAT}.{BUILTIN_RULES_VERSION}.{BUILTIN_CLASSIFICATION_RULES_VERSION}"
    f".{BUILTIN_PROFILES_VERSION}.{INDEXER_VERSION}.{PATTERN_ENGINE}.tri-{TRI_PATTERN_ENGINE}"
)


@dataclass(frozen=True)
class SourceSummary:
    """Une source, comme la liste de l'Explorateur la montre."""

    slug: str
    label: str
    type: str
    collected: bool
    objects: int
    documents: int
    declared: bool = True
    collected_by: str = ""
    pending: bool = False


@dataclass(frozen=True)
class ExplorerIndex:
    """Les sources de l'Explorateur dans une vue, à un état de l'index des documents et
    du raw de l'espace."""

    view: ViewKey
    signature: str
    sources: tuple[SourceEntries, ...]
    _by_slug: dict[str, SourceEntries] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        self._by_slug.update({s.slug: s for s in self.sources})

    def source(self, slug: str) -> SourceEntries | None:
        return self._by_slug.get(slug)

    def summaries(self) -> list[SourceSummary]:
        return [
            SourceSummary(
                slug=s.slug,
                label=s.label,
                type=s.type,
                collected=s.collected,
                objects=len(s.objects),
                # Fichiers hors objets : documents, contrats complets (ticket e79d008f)
                # et diagrammes (ticket ee2949c2).
                documents=len(s.documents) + len(s.contracts) + len(s.diagrams),
                declared=s.declared,
                collected_by=s.collected_by,
                pending=s.pending,
            )
            for s in self.sources
        ]


def explorer_sources(
    files: Mapping[str, tuple[str, Facts]],
    previous: Mapping[str, tuple[str, None]] | None,
    undeclared: Mapping[str, RawCollection] | None = None,
    pending: frozenset[str] = frozenset(),
) -> list[SourceEntries]:
    """Les sources de l'Explorateur, depuis les fichiers d'une vue de l'index fusionnés
    avec le raw de la base (`files` : sous `sources/` et `governance/`, avec leurs faits,
    voir `with_raw`) ; `previous` : les empreintes raw de la collecte d'avant
    (`RawIndex.previous`), base des badges « nouveau » / « modifié » (None : aucun
    badge). `undeclared` : les sources collectées que la vue ne déclare pas, avec leur
    dernière collecte (ticket 490a4b3c) ; leur raw doit être dans `files`. `pending` :
    celles d'entre elles en attente de publication (ticket 15183a72)."""
    sources = IndexedSources(files)
    before = IndexedSources(previous) if previous is not None else None
    governance = index_files(files)
    declared = sources.declared()
    others = {slug: c for slug, c in (undeclared or {}).items() if slug not in declared}
    slugs = sorted([*declared, *others])
    # Relations virtuelles des sources SQL (ticket b5f333b4) : avant les tags, pour que
    # les références soient complètes partout.
    profiles = all_profiles_from(governance)
    chosen = {
        slug: [profiles[p] for p in sources.source(slug).relation_profiles() if p in profiles]
        for slug in slugs
    }
    entries = []
    for slug in slugs:
        source = sources.source(slug)
        collection = others.get(slug)
        # Source non déclarée : son manifeste n'est pas dans la vue et ne doit pas être lu
        # ailleurs (il est dans le brouillon d'un autre). Libellé et type viennent de sa
        # collecte en base ; base, règles de tri et profils de relations sont des réglages
        # du manifeste, non exposés : arbre SQL sans niveau « base », pas de badge
        # « exclu » ni de relations virtuelles pour elle.
        meta = (
            SourceMeta(collection.source_label or slug, collection.source_type, "", [])
            if collection is not None
            else source.meta()
        )
        # Empreintes de la base des deux côtés (sha256 du contenu) : un objet absent de
        # la collecte d'avant est nouveau, une empreinte différente le dit modifié.
        entry = build_source_entries(
            slug,
            meta,
            source.layer(),
            before.source(slug).raw_blobs() if before is not None else None,
            source.raw_blobs(),
        )
        if collection is not None:
            entry = replace(
                entry,
                declared=False,
                collected_by=collection.collected_by,
                pending=slug in pending,
            )
        entries.append(entry)
    # Les tags se calculent sur toutes les sources à la fois (une chaîne d'héritage
    # peut en traverser deux) ; puis la classification des champs (ticket cfc33d51),
    # que la condition « tag » regarde ; retraits mémorisés (ticket 77ce0d79).
    tagged = apply_tag_rules(
        apply_relation_profiles(entries, chosen),
        active_rules_from(governance),
        {(r.object, r.tag) for r in tag_removals_from(governance)},
    )
    return apply_classification_rules(
        tagged,
        active_classification_rules_from(governance),
        schemes_from(governance),
        {r.key for r in classification_removals_from(governance)},
    )


# Un calcul à la fois par vue : dix clics pendant un calcul attendent celui en cours.
_LOCKS: dict[ViewKey, asyncio.Lock] = {}
_CACHE: dict[tuple[ViewKey, str], ExplorerIndex] = {}
_CACHE_MAX = 16
# Le dernier résultat par état bon marché de la vue (espace, branche, personne, vue lue,
# tête publiée et révision du brouillon, empreinte du raw de l'espace) : un clic qui ne
# change rien ne relit rien.
_RecentKey = tuple[uuid.UUID, uuid.UUID, uuid.UUID, str, str, str, bool, str]
_RECENT: dict[_RecentKey, ExplorerIndex] = {}
_RECENT_MAX = 32
# Graphe des références (avec l'index inverse) par (vue, signature, mode).
_GRAPH_CACHE: dict[tuple[ViewKey, str, str], ReferenceGraph] = {}
_GRAPH_CACHE_MAX = 32


async def _signature(
    conn: asyncpg.Connection, view: ViewKey, raw_digest: str, everything: bool, pending: str
) -> str:
    mine = await search.view_digest(conn, view, _PREFIXES) or ""
    # Les deux index d'une même vue (avec ou sans les sources non déclarées) ne se
    # confondent ni dans le cache des index ni dans celui des graphes ; une source qui
    # n'est plus en attente (brouillon de l'autre supprimé, ticket 15183a72) non plus.
    scope = "all" if everything else "declared"
    return f"{_PRODUCT}:{mine}:{raw_digest}:{scope}:{pending}"


async def _build(
    conn: asyncpg.Connection, view: ViewKey, everything: bool, pending: frozenset[str]
) -> list[SourceEntries]:
    snap: Snapshot = await search.snapshot(conn, view, (), facts_prefix=_PREFIXES)
    # Le raw des sources que la vue déclare, pris en base (raw est par espace).
    declared = IndexedSources(snap.files).declared()
    undeclared: dict[str, RawCollection] = {}
    if everything:
        # Et celui des sources collectées que la vue ne déclare pas (ticket 490a4b3c) :
        # le droit d'explorer le raw est `sources:read` sur l'espace, pas le fait d'avoir
        # déclaré la source. Seule la base de l'espace est lue, jamais un autre brouillon.
        undeclared = {
            c.source_slug: c
            for c in await db_list_raw_collections(conn, view.space_id)
            if c.source_slug not in declared
        }
    raw = await db_raw_index(conn, view.space_id, sources=[*declared, *undeclared])
    return explorer_sources(with_raw(snap.files, raw), raw.previous, undeclared, pending)


async def ensure_index(
    conn: asyncpg.Connection,
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_ref: str,
    username: str,
    token: str | None,
    *,
    everything: bool = False,
) -> ExplorerIndex:
    """Les sources de l'Explorateur dans la vue que lit la personne, à jour de l'index
    des documents et du raw en base. Le cas courant — rien n'a bougé — ne recalcule
    rien. Lève WorkdirError (à traduire par l'appelant). Une lecture mesurée : la vue,
    l'index et le raw en base dans un seul événement (ticket 558ea09f).

    `everything` : ajoute les sources collectées que la vue ne déclare pas, marquées
    `declared=False` (ticket 490a4b3c). Réservé aux **lectures** de l'Explorateur et de
    la surface MCP : fermé par défaut, parce que la curation, les domaines, les contrats
    et les écritures s'appuient sur cet index pour décider sur quoi écrire."""
    async with measured_read("explorer_index", space_id=str(space.id), branch=branch_ref):
        return await _ensure_index(
            conn, workdir, space, branch_ref, username, token, everything
        )


async def _ensure_index(
    conn: asyncpg.Connection,
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_ref: str,
    username: str,
    token: str | None,
    everything: bool,
) -> ExplorerIndex:
    seen, state = await workdir.view_signature(
        space.id, branch_ref, space.repo_url, username, token
    )
    # Une collecte change le raw de l'espace sans toucher à la vue lue.
    raw_digest = await db_raw_digest(conn, space.id)
    # Les sources en attente de publication (ticket 15183a72) changent avec le brouillon
    # des autres, sans toucher à la vue lue ni au raw.
    pending = (
        await db_pending_sources(conn, space.id, workdir.branch_id, workdir.user_id)
        if everything
        else frozenset()
    )
    waiting = ",".join(sorted(pending))
    recent_key = (
        space.id,
        workdir.branch_id,
        workdir.user_id,
        seen,
        state,
        raw_digest,
        everything,
        waiting,
    )
    found = _RECENT.get(recent_key)
    if found is not None:
        return found
    view = await workdir.indexed_view(space.id, branch_ref, space.repo_url, username, token)
    signature = await _signature(conn, view, raw_digest, everything, waiting)
    found = _CACHE.get((view, signature))
    if found is not None:
        _remember(recent_key, found)
        return found
    async with _LOCKS.setdefault(view, asyncio.Lock()):
        found = _CACHE.get((view, signature))
        if found is not None:
            _remember(recent_key, found)
            return found
        index = ExplorerIndex(
            view, signature, tuple(await _build(conn, view, everything, pending))
        )
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[(view, signature)] = index
        _remember(recent_key, index)
        log.info(
            "raw_explorer_sources_built",
            space_id=str(space.id),
            branch=branch_ref,
            draft=view.user_id is not None,
            sources=len(index.sources),
            objects=sum(len(s.objects) for s in index.sources),
        )
    return index


def _remember(key: _RecentKey, index: ExplorerIndex) -> None:
    if len(_RECENT) >= _RECENT_MAX:
        _RECENT.clear()
    _RECENT[key] = index


def reference_graph(index: ExplorerIndex, mode: str) -> ReferenceGraph:
    """Graphe des références de l'espace (avec l'index inverse), gardé tant que
    l'index ne change pas : un clic ne relit pas toutes les sources."""
    cache_key = (index.view, index.signature, mode)
    cached = _GRAPH_CACHE.get(cache_key)
    if cached is not None:
        return cached
    graph = ReferenceGraph(list(index.sources), mode)
    if len(_GRAPH_CACHE) >= _GRAPH_CACHE_MAX:
        _GRAPH_CACHE.clear()
    _GRAPH_CACHE[cache_key] = graph
    return graph


# --- Contenus raw lus par l'Explorateur (aperçus, téléchargement) ----------------------


@raw_db_read
async def raw_text(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, path: str
) -> str | None:
    """Le contenu d'un fichier raw de la source (`path` relatif à `raw/`), lu en base :
    celui de sa dernière collecte ; None s'il n'existe pas. Les ancres choisies des
    modules ne sont pas dans raw (ticket 1e5b3664) : l'Explorateur les lit par les faits
    de la vue (`views/`)."""
    found = await db_get_raw_object(conn, space_id, slug, path)
    return found.current.content if found is not None else None


@raw_db_read
async def raw_texts(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, paths: list[str]
) -> dict[str, str]:
    """Les contenus de plusieurs fichiers raw d'une source, en une lecture (chemin →
    contenu ; un fichier absent n'y est pas). Sert à l'aperçu d'un module, qui lit les
    `.extend.yaml` de tous ses objets."""
    if not paths:
        return {}
    rows = await conn.fetch(
        "SELECT path, content FROM raw_objects "
        "WHERE space_id = $1 AND source_slug = $2 AND path = ANY($3::text[])",
        space_id,
        slug,
        sorted(set(paths)),
    )
    return {r["path"]: r["content"] for r in rows}
