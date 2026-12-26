"""Lecture d'un environnement de déploiement dbt Cloud (ticket 8871061f) : tous ses nœuds,
par la Discovery API (GraphQL), avec le service token de la connexion.

Décisions de Gael (17/12/2026) : une source = un environnement de déploiement ; tout est
collecté, le tri se fait en curation. Lecture seule : aucun job n'est lancé, aucune donnée
n'est lue, seulement la structure.

Ce que la documentation de la Discovery API confirme : l'état « appliqué » donne les
modèles, sources, seeds, snapshots, tests et exposures, la « définition » donne les
métriques. Elle ne confirme ni les modèles sémantiques, ni les macros, ni le lignage
colonne. Décision de Gael (24/12/2026) : les tenter sans bloquer. Chacun a sa requête ;
si l'API ne le connaît pas, la collecte continue sans lui et le journal le dit.

Les champs demandés ne sont pas tous vérifiables sans compte réel. Quand l'API refuse la
requête d'un type, les champs qu'elle ne connaît pas sont cherchés un à un et le type est
relu avec tous les autres ; le journal nomme ceux qui manquent. Seul un refus de la requête
mène là : une panne de dbt, une réponse illisible ou une erreur qu'on ne sait pas lire
arrêtent la lecture, et raw garde ce qu'il avait (ticket f044e897).

Pagination par curseur (`first`, `after`, `pageInfo`) jusqu'à la dernière page. Un
curseur qui n'avance pas, ou moins de nœuds que le `totalCount` annoncé, arrêtent la
lecture : mieux vaut ne rien écrire qu'écrire un environnement tronqué.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import httpx
import structlog

from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.dbt_cloud import (
    QUERY_REFUSED,
    UNEXPECTED,
    DbtAccess,
    discovery_query,
    http_client,
)

log = structlog.get_logger(__name__)

PAGE_SIZE = 500
# Garde-fou : 5 000 pages de 500, soit 2,5 millions de nœuds par type.
MAX_PAGES = 5000

ENVIRONMENT_NOT_FOUND = "dbt_environment_not_found"
NOT_APPLIED = "dbt_environment_not_applied"
READ_INCOMPLETE = "dbt_read_incomplete"
# Notes du journal de collecte.
TYPE_UNAVAILABLE = "dbt_type_unavailable"
FIELDS_REDUCED = "dbt_fields_reduced"
COLUMNS_UNREAD = "dbt_columns_unread"
COLUMN_LINEAGE_UNAVAILABLE = "dbt_column_lineage_unavailable"

ERROR_CODES: tuple[str, ...] = (ENVIRONMENT_NOT_FOUND, NOT_APPLIED, READ_INCOMPLETE)

# Le seul champ sans lequel un nœud ne se lit pas.
_ID = "uniqueId"
_BASIC = (_ID, "name", "description", "resourceType", "filePath", "tags")
_COLUMN = "catalog.columns."
_COLUMN_NAME = f"{_COLUMN}name"
_CATALOG = (
    "catalog.owner",
    _COLUMN_NAME,
    f"{_COLUMN}type",
    f"{_COLUMN}description",
    f"{_COLUMN}tags",
)
_PARENTS = "parents.uniqueId"
_CHILDREN = "children.uniqueId"


@dataclass(frozen=True)
class NodeType:
    """Un type de nœud et sa requête : `state` (`applied` ou `definition`), le champ de
    connexion GraphQL, et les champs demandés à chaque nœud, un chemin par champ
    (`catalog.columns.name`) pour pouvoir en retirer un seul."""

    resource_type: str
    state: str
    field: str
    fields: tuple[str, ...]
    # Type confirmé par la documentation : un refus de l'API arrête la collecte. Sinon,
    # le type est tenté et son absence notée.
    confirmed: bool = True
    # Nœud matérialisé, qui a des colonnes dans le catalogue.
    has_columns: bool = False


NODE_TYPES: tuple[NodeType, ...] = (
    NodeType(
        "model",
        "applied",
        "models",
        (
            *_BASIC,
            *("meta", "fqn", "database", "schema", "alias"),
            *("materializedType", "access", "config"),
            *_CATALOG,
            _PARENTS,
            _CHILDREN,
        ),
        has_columns=True,
    ),
    NodeType(
        "source",
        "applied",
        "sources",
        (
            *_BASIC,
            *("meta", "fqn", "database", "schema", "identifier"),
            *("sourceName", "sourceDescription"),
            *_CATALOG,
            _CHILDREN,
        ),
        has_columns=True,
    ),
    NodeType(
        "seed",
        "applied",
        "seeds",
        (*_BASIC, "meta", "fqn", "database", "schema", "alias", *_CATALOG, _CHILDREN),
        has_columns=True,
    ),
    NodeType(
        "snapshot",
        "applied",
        "snapshots",
        (*_BASIC, "meta", "fqn", "database", "schema", "alias", *_CATALOG, _PARENTS, _CHILDREN),
        has_columns=True,
    ),
    NodeType(
        "test", "applied", "tests", (*_BASIC, "meta", "fqn", "testType", "columnName", _PARENTS)
    ),
    NodeType(
        "exposure",
        "applied",
        "exposures",
        (*_BASIC, "meta", "fqn", "exposureType", "url", "ownerName", _PARENTS),
    ),
    NodeType(
        "metric",
        "definition",
        "metrics",
        (*_BASIC, "meta", "type", "formula", "filter", _PARENTS),
    ),
    NodeType(
        "semantic_model",
        "definition",
        "semanticModels",
        (*_BASIC, "meta", _PARENTS),
        confirmed=False,
    ),
    NodeType("macro", "definition", "macros", (*_BASIC, "meta"), confirmed=False),
)

# Lignage colonne : non documenté dans la Discovery API, tenté à part (voir en tête).
_COLUMN_LINEAGE = (
    _ID,
    _COLUMN_NAME,
    f"{_COLUMN}lineage.uniqueId",
    f"{_COLUMN}lineage.name",
)

_ENVIRONMENT = "query ($id: BigInt!) { environment(id: $id) { dbtProjectName } }"


def _selection(fields: Iterable[str]) -> str:
    """La sélection GraphQL de ces chemins : `catalog.owner` → `catalog { owner }`."""
    tree: dict[str, Any] = {}
    for path in fields:
        branch = tree
        for name in path.split("."):
            branch = branch.setdefault(name, {})

    def render(branch: dict[str, Any]) -> str:
        return " ".join(f"{n} {{ {render(sub)} }}" if sub else n for n, sub in branch.items())

    return render(tree)


def _page_query(node_type: NodeType, fields: Iterable[str]) -> str:
    return (
        "query ($id: BigInt!, $first: Int!, $after: String) { environment(id: $id) { "
        f"{node_type.state} {{ {node_type.field}(first: $first, after: $after) {{ "
        f"edges {{ node {{ {_selection(fields)} }} }} pageInfo {{ hasNextPage endCursor }} "
        "totalCount } } } }"
    )


@dataclass(frozen=True)
class DbtColumn:
    name: str
    type: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    # Colonnes en amont (« nœud.colonne »), quand l'API rend le lignage colonne.
    lineage: tuple[str, ...] = ()


@dataclass(frozen=True)
class DbtNode:
    """Un nœud d'un environnement, normalisé : ce qu'en garde raw, champs nommés comme dbt
    les donne. `columns` vaut None quand le catalogue ne les a pas (`dbt docs generate`
    jamais lancé dans l'environnement), une liste (éventuellement vide) sinon."""

    resource_type: str
    unique_id: str
    name: str
    package: str = ""
    path: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict)
    owner: str = ""
    group: str = ""
    database: str = ""
    schema: str = ""
    alias: str = ""
    materialization: str = ""
    columns: tuple[DbtColumn, ...] | None = None
    parents: tuple[str, ...] = ()
    children: tuple[str, ...] = ()
    # Ce qui est propre au type (url d'une exposure, formule d'une métrique…).
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReadNote:
    source: str
    cause: str
    detail: str = ""


@dataclass
class EnvironmentRead:
    project: str
    nodes: dict[str, DbtNode] = field(default_factory=dict)
    notes: list[ReadNote] = field(default_factory=list)
    calls: int = 0
    # Champs que l'API a refusés pour l'un des types.
    fields_refused: set[str] = field(default_factory=set)
    # Types dont l'API refuse les colonnes : leur absence ne vient pas du catalogue.
    columns_refused: set[str] = field(default_factory=set)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _tags(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(sorted({t for t in value if isinstance(t, str) and t}))


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        # Un scalaire JSON peut arriver sérialisé.
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return dict(value) if isinstance(value, dict) else {}


def _ids(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    found = {_text(v.get("uniqueId")) for v in value if isinstance(v, dict)}
    return tuple(sorted(i for i in found if i))


def package_of(unique_id: str) -> str:
    """Le package d'un nœud : `TYPE.PACKAGE.NOM` (forme documentée de l'identifiant)."""
    parts = unique_id.split(".")
    return parts[1] if len(parts) >= 3 else ""


def _columns(catalog: Any) -> tuple[DbtColumn, ...] | None:
    if not isinstance(catalog, dict) or not isinstance(catalog.get("columns"), list):
        return None
    columns = [
        DbtColumn(
            name=_text(c.get("name")),
            type=_text(c.get("type")),
            description=_text(c.get("description")),
            tags=_tags(c.get("tags")),
        )
        for c in catalog["columns"]
        if isinstance(c, dict) and _text(c.get("name"))
    ]
    return tuple(sorted(columns, key=lambda c: c.name))


_DETAIL_FIELDS: Mapping[str, tuple[str, ...]] = {
    "model": ("access",),
    "source": ("sourceName", "sourceDescription"),
    "test": ("testType", "columnName"),
    "exposure": ("exposureType", "url", "ownerName"),
    "metric": ("type", "formula", "filter"),
}


def node_from_api(node_type: NodeType, raw: Mapping[str, Any]) -> DbtNode | None:
    """Un nœud tel que l'API le rend, normalisé ; None s'il n'a pas d'identifiant."""
    unique_id = _text(raw.get("uniqueId"))
    if not unique_id:
        return None
    config = _mapping(raw.get("config"))
    meta = _mapping(raw.get("meta")) or _mapping(config.get("meta"))
    catalog = raw.get("catalog")
    owner = _text(meta.get("owner")) or (
        _text(catalog.get("owner")) if isinstance(catalog, dict) else ""
    )
    details = {
        key: raw[key]
        for key in _DETAIL_FIELDS.get(node_type.resource_type, ())
        if raw.get(key) not in (None, "", [])
    }
    return DbtNode(
        resource_type=node_type.resource_type,
        unique_id=unique_id,
        name=_text(raw.get("name")) or unique_id,
        package=package_of(unique_id),
        path=_text(raw.get("filePath")),
        description=_text(raw.get("description")),
        tags=_tags(raw.get("tags")),
        meta=meta,
        owner=owner,
        group=_text(config.get("group")),
        # Les trois noms dans l'entrepôt, écrits tels que dbt les donne : ils serviront
        # à relier le nœud à la table d'une source de base.
        database=_text(raw.get("database")),
        schema=_text(raw.get("schema")),
        alias=_text(raw.get("alias")) or _text(raw.get("identifier")),
        materialization=_text(raw.get("materializedType")) or _text(config.get("materialized")),
        columns=_columns(catalog) if node_type.has_columns else None,
        parents=_ids(raw.get("parents")),
        children=_ids(raw.get("children")),
        details=details,
    )


class EnvironmentReader:
    """Lit un environnement. `progress(lus, types, type courant)` suit l'avancée."""

    def __init__(
        self,
        access: DbtAccess,
        environment_id: str,
        *,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> None:
        self._access = access
        self._id = int(environment_id)
        self._progress = progress

    async def read(self) -> EnvironmentRead:
        async with http_client() as client:
            data = await discovery_query(client, self._access, _ENVIRONMENT, {"id": self._id})
            environment = data.get("environment")
            if not isinstance(environment, dict):
                raise DbEngineError(ENVIRONMENT_NOT_FOUND)
            read = EnvironmentRead(project=_text(environment.get("dbtProjectName")), calls=1)
            for done, node_type in enumerate(NODE_TYPES):
                if self._progress:
                    self._progress(done, len(NODE_TYPES), node_type.field)
                await self._read_type(client, read, node_type)
            if not any(n.resource_type in _APPLIED_TYPES for n in read.nodes.values()):
                # Aucun run réussi : rien d'« appliqué ». La collecte s'arrête sans rien
                # écrire, raw garde ce qu'il avait.
                raise DbEngineError(NOT_APPLIED)
            await self._read_column_lineage(client, read)
            unread = sorted(
                n.unique_id
                for n in read.nodes.values()
                if n.columns is None and n.resource_type in _COLUMN_TYPES - read.columns_refused
            )
            if unread:
                read.notes.append(ReadNote("", COLUMNS_UNREAD, f"{len(unread)}"))
            if self._progress:
                self._progress(len(NODE_TYPES), len(NODE_TYPES), "")
        return read

    async def _read_type(
        self, client: httpx.AsyncClient, read: EnvironmentRead, node_type: NodeType
    ) -> None:
        try:
            raws = await self._pages(client, read, node_type, node_type.fields)
        except DbEngineError as exc:
            if exc.code != QUERY_REFUSED:
                raise
            try:
                raws = await self._read_known_fields(client, read, node_type)
            except DbEngineError as again:
                if again.code != QUERY_REFUSED or node_type.confirmed:
                    raise
                read.notes.append(ReadNote(node_type.field, TYPE_UNAVAILABLE))
                return
        for raw in raws:
            node = node_from_api(node_type, raw)
            if node is not None:
                read.nodes[node.unique_id] = node

    async def _read_known_fields(
        self, client: httpx.AsyncClient, read: EnvironmentRead, node_type: NodeType
    ) -> list[dict[str, Any]]:
        """Relit un type sans les seuls champs que l'API refuse, et les nomme au journal.
        Lève `dbt_query_refused` quand l'API ne connaît pas le type lui-même."""
        if not await self._accepts(client, read, node_type, ()):
            raise DbEngineError(QUERY_REFUSED)
        # Un champ refusé pour un type l'est souvent pour les suivants : ceux-là se vérifient
        # d'abord, un par un, ce qui évite presque toujours une nouvelle recherche.
        suspects = tuple(f for f in node_type.fields if f in read.fields_refused)
        others = tuple(f for f in node_type.fields if f not in read.fields_refused)
        refused = [f for f in suspects if not await self._accepts(client, read, node_type, (f,))]
        refused += await self._refused(client, read, node_type, others)
        read.fields_refused.update(refused)
        dropped = set(refused)
        if _COLUMN_NAME in dropped:
            # Une colonne sans nom ne se garde pas : ses autres champs ne servent à rien.
            dropped.update(f for f in node_type.fields if f.startswith(_COLUMN))
            read.columns_refused.add(node_type.resource_type)
        kept = tuple(f for f in node_type.fields if f not in dropped)
        raws = await self._pages(client, read, node_type, kept)
        if refused:
            log.info("dbt_cloud_fields_refused", type=node_type.field, fields=refused)
            read.notes.append(ReadNote(node_type.field, FIELDS_REDUCED, ", ".join(refused)))
        return raws

    async def _refused(
        self,
        client: httpx.AsyncClient,
        read: EnvironmentRead,
        node_type: NodeType,
        fields: tuple[str, ...],
    ) -> list[str]:
        """Ceux de ces champs que l'API ne connaît pas, cherchés par moitiés : quelques
        petites requêtes, et le résultat ne dépend pas du texte de ses erreurs."""
        if await self._accepts(client, read, node_type, fields):
            return []
        if len(fields) == 1:
            return list(fields)
        half = len(fields) // 2
        return [
            *await self._refused(client, read, node_type, fields[:half]),
            *await self._refused(client, read, node_type, fields[half:]),
        ]

    async def _accepts(
        self,
        client: httpx.AsyncClient,
        read: EnvironmentRead,
        node_type: NodeType,
        fields: tuple[str, ...],
    ) -> bool:
        """L'API accepte-t-elle une requête de ces champs (et de l'identifiant) ? Tout
        autre échec qu'un refus de la requête est levé."""
        query = _page_query(node_type, (_ID, *fields))
        read.calls += 1
        try:
            await discovery_query(
                client, self._access, query, {"id": self._id, "first": 1, "after": None}
            )
        except DbEngineError as exc:
            if exc.code != QUERY_REFUSED:
                raise
            return False
        return True

    async def _pages(
        self,
        client: httpx.AsyncClient,
        read: EnvironmentRead,
        node_type: NodeType,
        fields: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        query = _page_query(node_type, fields)
        found: list[dict[str, Any]] = []
        after: str | None = None
        total: int | None = None
        for _ in range(MAX_PAGES):
            data = await discovery_query(
                client, self._access, query, {"id": self._id, "first": PAGE_SIZE, "after": after}
            )
            read.calls += 1
            connection = _connection(data, node_type)
            if connection is None:
                if after is not None:
                    raise DbEngineError(READ_INCOMPLETE)
                # Environnement sans état de ce genre : rien à lire pour ce type.
                return found
            edges = connection.get("edges")
            if not isinstance(edges, list):
                raise DbEngineError(UNEXPECTED)
            found += [
                e["node"] for e in edges if isinstance(e, dict) and isinstance(e.get("node"), dict)
            ]
            if isinstance(connection.get("totalCount"), int):
                total = connection["totalCount"]
            page = connection.get("pageInfo")
            if not isinstance(page, dict) or not page.get("hasNextPage"):
                break
            cursor = page.get("endCursor")
            if not isinstance(cursor, str) or not cursor or cursor == after:
                raise DbEngineError(READ_INCOMPLETE)
            after = cursor
        else:
            raise DbEngineError(READ_INCOMPLETE)
        if total is not None and len(found) < total:
            log.info("dbt_cloud_read_short", type=node_type.field, read=len(found), total=total)
            raise DbEngineError(READ_INCOMPLETE)
        return found

    async def _read_column_lineage(self, client: httpx.AsyncClient, read: EnvironmentRead) -> None:
        models = NODE_TYPES[0]
        try:
            raws = await self._pages(client, read, models, _COLUMN_LINEAGE)
        except DbEngineError as exc:
            if exc.code != QUERY_REFUSED:
                raise
            read.notes.append(ReadNote("", COLUMN_LINEAGE_UNAVAILABLE))
            return
        for raw in raws:
            node = read.nodes.get(_text(raw.get("uniqueId")))
            catalog = raw.get("catalog")
            if node is None or node.columns is None or not isinstance(catalog, dict):
                continue
            lineage = {
                _text(c.get("name")): _lineage(c.get("lineage"))
                for c in catalog.get("columns") or []
                if isinstance(c, dict)
            }
            columns = tuple(
                DbtColumn(c.name, c.type, c.description, c.tags, lineage.get(c.name, ()))
                for c in node.columns
            )
            read.nodes[node.unique_id] = replace(node, columns=columns)


def _lineage(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    found = {
        f"{_text(v.get('uniqueId'))}.{_text(v.get('name'))}"
        for v in value
        if isinstance(v, dict) and _text(v.get("uniqueId")) and _text(v.get("name"))
    }
    return tuple(sorted(found))


def _connection(data: Mapping[str, Any], node_type: NodeType) -> dict[str, Any] | None:
    environment = data.get("environment")
    if not isinstance(environment, dict):
        raise DbEngineError(ENVIRONMENT_NOT_FOUND)
    state = environment.get(node_type.state)
    if state is None:
        return None
    if not isinstance(state, dict):
        raise DbEngineError(UNEXPECTED)
    connection = state.get(node_type.field)
    if connection is None:
        return None
    if not isinstance(connection, dict):
        raise DbEngineError(UNEXPECTED)
    return connection


_APPLIED_TYPES = frozenset(t.resource_type for t in NODE_TYPES if t.state == "applied")
_COLUMN_TYPES = frozenset(t.resource_type for t in NODE_TYPES if t.has_columns)
