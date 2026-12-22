"""Le raw que lit l'espace Contrats, pris en base (ticket docflow fe9b62bd, epic « Raw hors
du dépôt de travail »).

Une version ou un document « marqué depuis raw » (`source` + `chemin` dans
`contrat.yaml`, format inchangé) pointe vers ce que la collecte tient dans raw : la copie
intégrale d'un contrat (`contracts/…`, retrouvée par l'index des copies de son format,
`parsers/contract_copies.py`) ou la copie d'un markdown (`docs/<chemin>`). Raw vit en
base, par espace (`raw_objects`, ticket 8f46251b) : l'espace Contrats le lit là, jamais
dans `sources/<source>/raw/` du dépôt de travail. Le manifeste d'une source, lui, reste
dans Git : « la source existe » se lit dans la vue, « l'objet est dans raw » ici.

Les lectures de l'espace Contrats sont synchrones (dans la vue de la personne) :
`RawContracts` est l'état raw dont elles ont besoin, chargé avant (`db_raw_contracts`) :

- par source, les entrées des index de copies (mêmes fichiers qu'avant, en base) et les
  fichiers présents sous `contracts/` et `docs/` (chemin et empreinte, sans contenu) ;
- les opérations de chaque copie (relation Flux → contrats, ticket 38b57b11), calculées
  une fois par contenu ;
- les contenus demandés (affichage, téléchargement, migration), chargés à part
  (`db_with_contents`) : un contrat pèse jusqu'à quelques Mo, on ne charge que ceux
  qu'on montre.

Ce catalogue est gardé par espace tant que raw ne change pas (`db_raw_digest` : une
collecte ou le retrait d'une source le renouvelle) ; une copie inchangée garde ses
opérations d'un catalogue au suivant.

**Portée** (`raw_scope`, `db_raw_scope`) : les lectures profondes qui ne peuvent pas
recevoir `RawContracts` en paramètre — la cartographie (`read_cartographie` signale les
opérations citées par les flux), les règles de publication, les primitives MCP — le
trouvent dans la portée posée par la couche asynchrone qui les appelle. Hors portée, rien
n'est lu dans raw : ce qui en dépend est « inconnu », jamais « absent » (aucune référence
n'est déclarée cassée faute d'avoir pu la vérifier).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

import asyncpg

from ossie_studio.parsers.contract_copies import (
    CONTRACTS_DIR,
    COPY_KINDS,
    ContractEntry,
    parse_contracts_index,
)
from ossie_studio.parsers.markdown import DOCS_DIR
from ossie_studio.read_timing import raw_db_read
from ossie_studio.sources.code_contracts import is_code_contract
from ossie_studio.sources.collect_core import RAW_DIR, checksum
from ossie_studio.sources.paths import SOURCES_DIR
from ossie_studio.sources.raw_index import raw_index_path
from ossie_studio.sources.raw_store import (
    db_get_raw_object,
    db_list_raw_collections,
    db_list_raw_objects,
    db_raw_digest,
)

# Ce que l'espace Contrats lit de raw : les copies intégrales et les markdown collectés.
_READ_PREFIXES = (f"{CONTRACTS_DIR}/", f"{DOCS_DIR}/")
# Un contrat reconstruit depuis le code est toujours un document OpenAPI (ticket a3be8bb0).
_CODE_FORMAT = "openapi"


def _read_by_contrats(path: str) -> bool:
    """Un fichier raw que l'espace Contrats peut désigner : copie, markdown, ou contrat
    reconstruit depuis le code (ticket a3007ecb), posé à la racine de raw sans index."""
    return path.startswith(_READ_PREFIXES) or is_code_contract(path)


# Au-delà, les contenus des copies à analyser d'une source se lisent en une requête.
_FEW = 8
# Espaces dont le catalogue est gardé (un catalogue : des chemins et des opérations).
_MAX_SPACES = 64

RawKey = tuple[str, str]  # (source, chemin relatif à raw/)


def raw_path(source: str, rel: str) -> str:
    """Le chemin d'un fichier raw tel qu'on le montre (`sources/<source>/raw/<rel>`) :
    celui qu'il avait dans le dépôt, gardé par les écrans et les primitives."""
    return raw_index_path(source, rel)


def split_raw_path(path: str) -> RawKey | None:
    """(source, chemin relatif à raw/) d'un chemin `sources/<source>/raw/<rel>`, None
    pour un autre chemin (un fichier de la vue)."""
    parts = path.split("/", 3)
    if len(parts) == 4 and parts[0] == SOURCES_DIR and parts[2] == RAW_DIR and parts[3]:
        return parts[1], parts[3]
    return None


@dataclass(frozen=True)
class _Catalog:
    """Ce que l'espace Contrats sait du raw de l'espace sans en lire les contenus."""

    digest: str = ""
    # source → entrées des index de copies (tous formats)
    copies: Mapping[str, tuple[ContractEntry, ...]] = field(default_factory=dict)
    # source → chemin relatif à raw/ → empreinte (sous `contracts/` et `docs/`)
    files: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # (source, copie) → (empreinte, opérations)
    operations: Mapping[RawKey, tuple[str, frozenset[str]]] = field(default_factory=dict)


class RawContracts:
    """Le raw de l'espace tel que l'espace Contrats le lit (voir le module). `asked` :
    les contenus demandés par une lecture alors qu'ils n'étaient pas chargés (présents en
    base) — une portée `db_raw_scope` les charge et refait la lecture (`reread`).
    `pending` : les sources en attente de publication pour la vue lue (ticket 15183a72,
    `sources.pending`) ; leur raw se lit comme celui d'une source de la vue."""

    def __init__(
        self,
        catalog: _Catalog | None = None,
        contents: Mapping[RawKey, str] | None = None,
        pending: frozenset[str] = frozenset(),
    ) -> None:
        self._catalog = catalog or _Catalog()
        self._contents = dict(contents or {})
        self.pending = pending
        self.asked: set[RawKey] = set()

    @property
    def fingerprint(self) -> str:
        """Ce qui distingue deux raws pour une lecture : l'empreinte du raw de l'espace, les
        sources en attente de la vue et les contenus chargés (clé d'un cache dérivé)."""
        pending = ",".join(sorted(self.pending))
        loaded = ",".join(f"{source}/{rel}" for source, rel in sorted(self._contents))
        return f"{self._catalog.digest}|{pending}|{loaded}"

    def with_contents(self, contents: Mapping[RawKey, str]) -> RawContracts:
        return RawContracts(self._catalog, {**self._contents, **contents}, self.pending)

    def with_pending(self, pending: frozenset[str]) -> RawContracts:
        """Le même raw, pour une vue dont ces sources sont en attente de publication."""
        return RawContracts(self._catalog, self._contents, pending)

    @classmethod
    def from_files(cls, files: Mapping[str, Mapping[str, str]]) -> RawContracts:
        """Le raw donné en fichiers (source → chemin relatif à raw/ → contenu), contenus
        chargés : ce que rendrait `db_raw_contracts` après une collecte qui les aurait
        écrits (outils, tests). Les opérations se calculent à la demande."""
        copies = {
            slug: tuple(
                entry
                for kind in COPY_KINDS.values()
                if kind.index in objects
                for entry in parse_contracts_index(objects[kind.index], kind.format).values()
            )
            for slug, objects in files.items()
        }
        present = {
            slug: {
                p: checksum(c.encode("utf-8")) for p, c in objects.items() if _read_by_contrats(p)
            }
            for slug, objects in files.items()
        }
        contents = {(slug, p): c for slug, objects in files.items() for p, c in objects.items()}
        return cls(_Catalog(copies=copies, files=present), contents)

    # --- Ce que porte raw ------------------------------------------------------------

    def _entry(self, fmt: str, source: str, path: str) -> ContractEntry | None:
        return next(
            (
                e
                for e in self._catalog.copies.get(source, ())
                if e.format == fmt and e.source == path
            ),
            None,
        )

    def copy(self, fmt: str, source: str, path: str) -> str | None:
        """La copie (chemin relatif à raw/) que la dernière collecte tient pour le contrat
        `path` de la source dans l'index de ce format, si elle est en base ; None sinon
        (contrat disparu du dépôt, devenu invalide, exclu, ou d'un autre format)."""
        entry = self._entry(fmt, source, path)
        if entry is None:
            return self._code_contract(fmt, source, path)
        rel = f"{CONTRACTS_DIR}/{entry.path}"
        return rel if self.has(source, rel) else None

    def _code_contract(self, fmt: str, source: str, path: str) -> str | None:
        """Un contrat reconstruit depuis le code (ticket a3007ecb, Gael 15/12/2026 : « les
        rendre exposables ») : désigné par son nom de fichier dans raw, que la collecte
        garde d'une fois à l'autre tant que la classe ou le fichier source existe
        (`code_contracts.code_contract_file`). La version suit donc chaque collecte qui
        le réécrit ; disparu, il manque comme une copie disparue. Cherché après l'index
        des copies : un contrat trouvé garde exactement sa résolution."""
        if fmt != _CODE_FORMAT or not is_code_contract(path):
            return None
        return path if self.has(source, path) else None

    def contract_format(self, source: str, path: str) -> str | None:
        """Le format du contrat `path` collecté dans la source (celui de l'index de copies
        qui le porte), ou None s'il n'y est pas."""
        return next((fmt for fmt in COPY_KINDS if self.copy(fmt, source, path) is not None), None)

    def declared_version(self, fmt: str, source: str, path: str) -> str:
        """La version déclarée d'un contrat collecté (`info.version` d'OpenAPI, retenue par
        l'index des copies), vide sinon."""
        entry = self._entry(fmt, source, path)
        return entry.version if entry is not None else ""

    def has(self, source: str, rel: str) -> bool:
        return rel in self._catalog.files.get(source, {})

    def checksum(self, source: str, rel: str) -> str | None:
        return self._catalog.files.get(source, {}).get(rel)

    def content(self, source: str, rel: str) -> bytes | None:
        """Le contenu d'un fichier raw, s'il a été chargé ; un fichier présent en base mais
        pas chargé est noté dans `asked`."""
        text = self._contents.get((source, rel))
        if text is not None:
            return text.encode("utf-8")
        if self.has(source, rel):
            self.asked.add((source, rel))
        return None

    def missing(self) -> set[RawKey]:
        """Les contenus demandés et pas encore chargés."""
        return {k for k in self.asked if k not in self._contents}

    def operations(self, source: str, rel: str) -> frozenset[str] | None:
        """Les opérations de la copie `rel` (vide pour une copie illisible) ; None si elle
        n'est pas une copie connue de raw."""
        found = self._catalog.operations.get((source, rel))
        if found is not None and found[0] == self.checksum(source, rel):
            return found[1]
        entry = next(
            (e for e in self._catalog.copies.get(source, ()) if f"{CONTRACTS_DIR}/{e.path}" == rel),
            None,
        )
        fmt = entry.format if entry is not None else _code_format(rel)
        data = self.content(source, rel) if fmt is not None else None
        if fmt is None or data is None:
            return None
        return frozenset(_file_operations(fmt, rel, data))


def _code_format(rel: str) -> str | None:
    return _CODE_FORMAT if is_code_contract(rel) else None


def _file_operations(fmt: str, rel: str, data: bytes) -> set[str]:
    # Import paresseux : `contrats.operations` lit `contrats.format`, qui lit ce module.
    from ossie_studio.contrats.operations import file_operations

    return file_operations(fmt, rel, data)


def _compute(
    todo: list[tuple[str, str, str, str, str]],
) -> dict[RawKey, tuple[str, frozenset[str]]]:
    """(source, copie, format, empreinte, contenu) → opérations, hors de la boucle."""
    return {
        (slug, rel): (digest, frozenset(_file_operations(fmt, rel, text.encode("utf-8"))))
        for slug, rel, fmt, digest, text in todo
    }


# --- Chargement --------------------------------------------------------------------------


_CATALOGS: dict[uuid.UUID, _Catalog] = {}


async def _copy_contents(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, rels: list[str]
) -> dict[str, str]:
    if len(rels) > _FEW:
        # Une requête par lot : les contrats reconstruits sont à la racine de raw, où un
        # préfixe chargerait aussi tous les schémas de la source.
        rows = await conn.fetch(
            "SELECT path, content FROM raw_objects "
            "WHERE space_id = $1 AND source_slug = $2 AND path = ANY($3::text[])",
            space_id,
            slug,
            rels,
        )
        return {r["path"]: r["content"] for r in rows}
    out: dict[str, str] = {}
    for rel in rels:
        found = await db_get_raw_object(conn, space_id, slug, rel)
        if found is not None:
            out[rel] = found.current.content
    return out


async def _build(
    conn: asyncpg.Connection, space_id: uuid.UUID, digest: str, previous: _Catalog | None
) -> _Catalog:
    copies: dict[str, tuple[ContractEntry, ...]] = {}
    files: dict[str, dict[str, str]] = {}
    operations: dict[RawKey, tuple[str, frozenset[str]]] = {}
    todo: list[tuple[str, str, str, str, str]] = []
    for collection in await db_list_raw_collections(conn, space_id):
        slug = collection.source_slug
        present = {
            o.path: o.checksum
            for o in await db_list_raw_objects(conn, space_id, slug, with_content=False)
        }
        files[slug] = {p: c for p, c in present.items() if _read_by_contrats(p)}
        entries: list[ContractEntry] = []
        for kind in COPY_KINDS.values():
            found = (
                await db_get_raw_object(conn, space_id, slug, kind.index)
                if kind.index in present
                else None
            )
            if found is not None:
                entries += parse_contracts_index(found.current.content, kind.format).values()
        copies[slug] = tuple(entries)
        misses: dict[str, tuple[str, str]] = {}
        # Les opérations des contrats reconstruits aussi (ticket a3007ecb) : exposés, la
        # relation Flux → contrats les lit comme celles d'une copie.
        targets = [
            *((f"{CONTRACTS_DIR}/{e.path}", e.format) for e in entries),
            *((p, _CODE_FORMAT) for p in present if is_code_contract(p)),
        ]
        for rel, fmt in targets:
            digest_of = present.get(rel)
            if digest_of is None:
                continue
            known = previous.operations.get((slug, rel)) if previous is not None else None
            if known is not None and known[0] == digest_of:
                operations[(slug, rel)] = known
            else:
                misses[rel] = (fmt, digest_of)
        if misses:
            contents = await _copy_contents(conn, space_id, slug, sorted(misses))
            todo += [(slug, rel, *misses[rel], text) for rel, text in contents.items()]
    if todo:
        operations.update(await asyncio.to_thread(_compute, todo))
    return _Catalog(digest=digest, copies=copies, files=files, operations=operations)


@raw_db_read
async def db_raw_contracts(conn: asyncpg.Connection, space_id: uuid.UUID) -> RawContracts:
    """Le raw de l'espace pour l'espace Contrats, sans contenus. Le catalogue est gardé
    tant que raw ne change pas : une lecture ordinaire ne coûte que son empreinte."""
    digest = await db_raw_digest(conn, space_id)
    previous = _CATALOGS.get(space_id)
    catalog = previous
    if catalog is None or catalog.digest != digest:
        catalog = await _build(conn, space_id, digest, previous)
    _CATALOGS.pop(space_id, None)
    _CATALOGS[space_id] = catalog  # le plus récent en dernier
    while len(_CATALOGS) > _MAX_SPACES:
        del _CATALOGS[next(iter(_CATALOGS))]
    return RawContracts(catalog)


@raw_db_read
async def db_with_contents(
    conn: asyncpg.Connection, space_id: uuid.UUID, raw: RawContracts, wanted: Iterable[RawKey]
) -> RawContracts:
    """`raw` avec les contenus demandés, lus en base (ceux qui n'y sont pas restent
    absents)."""
    contents: dict[RawKey, str] = {}
    for source, rel in sorted(set(wanted)):
        found = await db_get_raw_object(conn, space_id, source, rel)
        if found is not None:
            contents[(source, rel)] = found.current.content
    return raw.with_contents(contents)


# --- Portée --------------------------------------------------------------------------------


@dataclass
class _Scope:
    raw: RawContracts
    load: Callable[[RawContracts], Awaitable[RawContracts]] | None = None


_SCOPE: ContextVar[_Scope | None] = ContextVar("contrats_raw", default=None)


def scoped_raw() -> RawContracts | None:
    """Le raw de la portée en cours, ou None hors portée."""
    scope = _SCOPE.get()
    return scope.raw if scope is not None else None


@contextmanager
def raw_scope(raw: RawContracts) -> Iterator[RawContracts]:
    """Pose `raw` pour les lectures synchrones faites dans ce bloc (y compris dans un
    fil lancé par `asyncio.to_thread`, qui copie le contexte)."""
    token = _SCOPE.set(_Scope(raw))
    try:
        yield raw
    finally:
        _SCOPE.reset(token)


@asynccontextmanager
async def db_raw_scope(
    conn: asyncpg.Connection, space_id: uuid.UUID, pending: frozenset[str] = frozenset()
) -> AsyncIterator[RawContracts]:
    """Portée posée par une couche qui ne sait pas d'avance ce que liront ses lectures
    (les primitives MCP) : le catalogue est chargé, les contenus le sont à la demande,
    par `reread`. `pending` : les sources en attente de publication pour la vue lue
    (`sources.pending`, ticket 15183a72), comme la passe de validation."""
    raw = (await db_raw_contracts(conn, space_id)).with_pending(pending)

    async def load(current: RawContracts) -> RawContracts:
        return await db_with_contents(conn, space_id, current, current.missing())

    token = _SCOPE.set(_Scope(raw, load))
    try:
        yield raw
    finally:
        _SCOPE.reset(token)


async def reread[T](run: Callable[[], Awaitable[T]]) -> T:
    """Une lecture de vue ; si elle a demandé des contenus raw pas encore chargés (portée
    `db_raw_scope`), ils sont chargés et la lecture refaite, une seule fois. Une lecture
    ne change rien : la refaire est sans effet de bord."""
    result = await run()
    scope = _SCOPE.get()
    if scope is None or scope.load is None or not scope.raw.missing():
        return result
    scope.raw = await scope.load(scope.raw)
    return await run()
