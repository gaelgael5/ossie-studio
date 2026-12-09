"""Objets raw en base, par espace (epic « Raw hors du dépôt de travail », ticket 8f46251b).

Le contenu de `sources/<source>/raw/` vit dans `raw_objects`, un fichier par ligne, au
même chemin relatif qu'avant : objets (schémas, contrats, documents, vues…) et index
techniques des parseurs (empreintes des fichiers source et versions des parseurs, qui
rendent la collecte incrémentale). Raw est **par espace** : le raw d'une source est
celui de sa dernière collecte, quelle que soit la branche qui l'a lancée.

Pour chaque objet, la base garde la version actuelle et celle de la collecte d'avant,
et son état depuis celle-ci : nouveau, modifié, inchangé. Une collecte remplace l'état
de la source d'un coup (`db_store_collection`) ; les écrans, la curation, les contrats et
la surface MCP lisent par `db_list_raw_objects` et `db_get_raw_object`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg

from ossie_studio.read_timing import raw_db_read
from ossie_studio.sources.collect_core import checksum

STATE_NEW = "new"
STATE_MODIFIED = "modified"
STATE_UNCHANGED = "unchanged"


@dataclass(frozen=True)
class RawCollection:
    """La dernière collecte d'une source et son compte rendu."""

    source_slug: str
    collected_at: datetime
    source_head: str
    branch_slug: str
    collected_by: str
    added: int
    modified: int
    deleted: int
    unchanged: int
    reevaluated: int
    # Libellé et type de la source à sa collecte (ticket 490a4b3c) : ce que l'Explorateur
    # montre d'une source que la vue de la personne ne déclare pas. Vides avant 0094.
    source_label: str = ""
    source_type: str = ""
    # Connexion et paramètres du manifeste collecté (décision de Gael, ticket e59f8a26) :
    # une autre branche ne déclare pas la même source autrement. None avant 0097.
    source_connection: str = ""
    source_parameters: dict[str, Any] | None = None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> RawCollection:
        return cls(
            source_slug=row["source_slug"],
            collected_at=row["collected_at"],
            source_head=row["source_head"],
            branch_slug=row["branch_slug"],
            collected_by=row["collected_by"],
            added=row["added"],
            modified=row["modified"],
            deleted=row["deleted"],
            unchanged=row["unchanged"],
            reevaluated=row["reevaluated"],
            source_label=row["source_label"],
            source_type=row["source_type"],
            source_connection=row["source_connection"],
            source_parameters=row["source_parameters"],
        )


@dataclass(frozen=True)
class CollectionInfo:
    """Ce qu'une collecte inscrit sur la source, avec l'état de ses fichiers raw."""

    source_head: str = ""
    branch_slug: str = ""
    collected_by: str = ""
    added: int = 0
    modified: int = 0
    deleted: int = 0
    unchanged: int = 0
    reevaluated: int = 0
    source_label: str = ""
    source_type: str = ""
    source_connection: str = ""
    source_parameters: dict[str, Any] | None = None


class RawRemovedError(Exception):
    """Le raw de la source a quitté la base pendant la collecte qui l'avait lu (source
    supprimée dans un brouillon, ticket 1e5b3664) : la collecte n'inscrit rien."""


@dataclass(frozen=True)
class RawObject:
    """Un fichier raw d'une source, dans son état de la dernière collecte. `content`
    est vide quand la lecture l'a écarté (`with_content=False`)."""

    path: str
    content: str
    checksum: str
    state: str
    collected_at: datetime
    source_head: str


@dataclass(frozen=True)
class RawObjectVersions:
    """Un objet raw et sa version de la collecte d'avant (`previous` : None pour un
    objet nouveau, le contenu actuel pour un objet inchangé)."""

    current: RawObject
    previous: str | None
    previous_checksum: str | None


@dataclass(frozen=True)
class RawDiff:
    """Écart entre l'état raw d'avant une collecte et celui d'après."""

    added: dict[str, str]
    modified: dict[str, str]
    removed: list[str]
    unchanged: list[str]


def diff_raw(before: dict[str, str], after: dict[str, str]) -> RawDiff:
    """Écart, par chemin et contenu, entre deux états raw d'une source."""
    added = {p: c for p, c in after.items() if p not in before}
    modified = {p: c for p, c in after.items() if p in before and before[p] != c}
    unchanged = sorted(p for p, c in after.items() if before.get(p) == c)
    removed = sorted(p for p in before if p not in after)
    return RawDiff(added=added, modified=modified, removed=removed, unchanged=unchanged)


@raw_db_read
async def db_load_raw_files(
    conn: asyncpg.Connection, space_id: uuid.UUID, source_slug: str
) -> dict[str, str]:
    """État raw d'une source (chemin → contenu), point de départ de la collecte
    suivante. Vide pour une source jamais collectée."""
    rows = await conn.fetch(
        "SELECT path, content FROM raw_objects WHERE space_id = $1 AND source_slug = $2",
        space_id,
        source_slug,
    )
    return {r["path"]: r["content"] for r in rows}


async def db_store_collection(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    source_slug: str,
    *,
    before: dict[str, str],
    after: dict[str, str],
    info: CollectionInfo,
    require_existing: bool = False,
) -> RawDiff:
    """Inscrit une collecte : `after` devient l'état raw de la source, `before` (l'état
    lu au départ de la collecte) devient la version précédente. Un objet modifié est
    écrasé (sa version d'avant gardée), un objet disparu est retiré, les autres passent
    « inchangé ». Une seule transaction : l'état n'est jamais à moitié écrit.

    `before` date du départ de la collecte, des minutes plus tôt : la base a pu changer
    depuis (source supprimée dans un autre brouillon, exclusion enregistrée). Les états
    « nouveau / modifié / inchangé » viennent de l'écart `before` → `after` ; ce qui est
    écrit et retiré vient de l'état **réel** de la base, lu ici (ticket 4e64ba7b).

    `require_existing` : la collecte a lu une collecte précédente au départ. Si celle-ci
    a quitté la base depuis, `RawRemovedError` est levée et rien n'est écrit."""
    diff = diff_raw(before, after)
    async with conn.transaction():
        # Décision de Gael (ticket 4e64ba7b) : le raw retiré pendant la collecte (source
        # supprimée dans un brouillon, pour tout l'espace) n'est pas réinscrit ; la collecte
        # abandonne. Constaté sous verrou, dans cette transaction, et non par une lecture
        # préalable : un retrait juste avant l'inscription doit être vu. Même ordre de
        # verrous que `db_prune_raw` (la ligne de la collecte d'abord).
        if require_existing and (
            await conn.fetchval(
                "SELECT 1 FROM raw_collections WHERE space_id = $1 AND source_slug = $2 FOR UPDATE",
                space_id,
                source_slug,
            )
            is None
        ):
            raise RawRemovedError(source_slug)
        collected_at = await conn.fetchval(
            "INSERT INTO raw_collections (space_id, source_slug, collected_at, changed_at, "
            "source_head, branch_slug, collected_by, added, modified, deleted, unchanged, "
            "reevaluated, source_label, source_type, source_connection, source_parameters) "
            "VALUES ($1, $2, now(), now(), $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14) "
            "ON CONFLICT (space_id, source_slug) DO UPDATE SET "
            "collected_at = EXCLUDED.collected_at, changed_at = EXCLUDED.changed_at, "
            "source_head = EXCLUDED.source_head, "
            "branch_slug = EXCLUDED.branch_slug, collected_by = EXCLUDED.collected_by, "
            "added = EXCLUDED.added, modified = EXCLUDED.modified, "
            "deleted = EXCLUDED.deleted, unchanged = EXCLUDED.unchanged, "
            "reevaluated = EXCLUDED.reevaluated, "
            "source_label = EXCLUDED.source_label, source_type = EXCLUDED.source_type, "
            "source_connection = EXCLUDED.source_connection, "
            "source_parameters = EXCLUDED.source_parameters "
            "RETURNING collected_at",
            space_id,
            source_slug,
            info.source_head,
            info.branch_slug,
            info.collected_by,
            info.added,
            info.modified,
            info.deleted,
            info.unchanged,
            info.reevaluated,
            info.source_label,
            info.source_type,
            info.source_connection,
            info.source_parameters,
        )
        # Ce que la base porte vraiment à cet instant (ticket 4e64ba7b). Écrire le seul
        # écart avec `before` laissait un raw amputé quand une autre requête avait retiré
        # des fichiers pendant la collecte : un objet « inchangé » n'était pas réécrit, et
        # l'index le disant déjà traité, aucune collecte suivante ne le rendait. La ligne
        # de `raw_collections` écrite ci-dessus, puis `FOR UPDATE`, tiennent les autres
        # écritures de ce raw à l'écart jusqu'à la fin de cette transaction, qui est
        # courte : aucun verrou n'est tenu pendant la collecte elle-même.
        actual = {
            row["path"]: row["checksum"]
            for row in await conn.fetch(
                "SELECT path, checksum FROM raw_objects "
                "WHERE space_id = $1 AND source_slug = $2 FOR UPDATE",
                space_id,
                source_slug,
            )
        }
        # Ce qui était nouveau ou modifié à la collecte d'avant ne l'est plus : la
        # version précédente de chaque objet devient sa version actuelle.
        await conn.execute(
            "UPDATE raw_objects SET state = 'unchanged', previous_content = NULL, "
            "previous_checksum = checksum "
            "WHERE space_id = $1 AND source_slug = $2 AND state <> 'unchanged'",
            space_id,
            source_slug,
        )
        gone = sorted(path for path in actual if path not in after)
        if gone:
            await conn.execute(
                "DELETE FROM raw_objects WHERE space_id = $1 AND source_slug = $2 "
                "AND path = ANY($3::text[])",
                space_id,
                source_slug,
                gone,
            )
        # Un objet inchangé pour la collecte n'est réécrit que si la base ne le porte
        # plus tel quel (retiré ou réécrit entre-temps) : la comparaison reste par
        # contenu, sinon tout passerait par une réécriture à chaque collecte.
        restored = [
            (path, after[path], digest, STATE_UNCHANGED, None, digest)
            for path in diff.unchanged
            if actual.get(path) != (digest := checksum(after[path].encode("utf-8")))
        ]
        rows = restored + [
            (path, content, checksum(content.encode("utf-8")), STATE_NEW, None, None)
            for path, content in sorted(diff.added.items())
        ] + [
            (
                path,
                content,
                checksum(content.encode("utf-8")),
                STATE_MODIFIED,
                before[path],
                checksum(before[path].encode("utf-8")),
            )
            for path, content in sorted(diff.modified.items())
        ]
        if rows:
            await conn.executemany(
                "INSERT INTO raw_objects (space_id, source_slug, path, content, checksum, "
                "state, previous_content, previous_checksum, collected_at, source_head) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) "
                "ON CONFLICT (space_id, source_slug, path) DO UPDATE SET "
                "content = EXCLUDED.content, checksum = EXCLUDED.checksum, "
                "state = EXCLUDED.state, previous_content = EXCLUDED.previous_content, "
                "previous_checksum = EXCLUDED.previous_checksum, "
                "collected_at = EXCLUDED.collected_at, source_head = EXCLUDED.source_head, "
                # Contenu changé : ses faits sont à recalculer (`sources/raw_index.py`).
                "facts = NULL, facts_version = 0",
                [(space_id, source_slug, *row, collected_at, info.source_head) for row in rows],
            )
    return diff


async def db_delete_raw(conn: asyncpg.Connection, space_id: uuid.UUID, source_slug: str) -> None:
    """Retire tout le raw d'une source (et sa dernière collecte), avec l'index de travail
    de cette collecte."""
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM raw_collections WHERE space_id = $1 AND source_slug = $2",
            space_id,
            source_slug,
        )
        # Décision de Gael (ticket e59f8a26) : `scan_files` est par espace, comme le raw, et
        # décrit la collecte qui l'a produit ; il part avec lui. Le garder jusqu'à la
        # publication de la suppression (ticket 822c2080, quand l'index était par branche)
        # montrait l'index d'un raw disparu, et le reprenait sur une source redéclarée.
        await conn.execute(
            "DELETE FROM scan_files WHERE space_id = $1 AND source_slug = $2",
            space_id,
            source_slug,
        )


@raw_db_read
async def db_get_raw_collection(
    conn: asyncpg.Connection, space_id: uuid.UUID, source_slug: str
) -> RawCollection | None:
    row = await conn.fetchrow(
        "SELECT * FROM raw_collections WHERE space_id = $1 AND source_slug = $2",
        space_id,
        source_slug,
    )
    return RawCollection.from_row(row) if row is not None else None


@raw_db_read
async def db_list_raw_collections(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> list[RawCollection]:
    """Les sources de l'espace qui ont du raw, avec leur dernière collecte."""
    rows = await conn.fetch(
        "SELECT * FROM raw_collections WHERE space_id = $1 ORDER BY source_slug", space_id
    )
    return [RawCollection.from_row(r) for r in rows]


@raw_db_read
async def db_raw_digest(conn: asyncpg.Connection, space_id: uuid.UUID) -> str:
    """Empreinte bon marché du raw de l'espace : change à chaque collecte, à chaque
    retrait hors collecte (exclusion, `db_prune_raw`) et à chaque retrait d'une source.
    Sert de clé aux caches de ce qui se calcule sur raw."""
    digest: str | None = await conn.fetchval(
        "SELECT string_agg(source_slug || '@' || changed_at::text, ',' ORDER BY source_slug) "
        "FROM raw_collections WHERE space_id = $1",
        space_id,
    )
    return digest or ""


def _like_prefix(prefix: str) -> str:
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped}%"


@raw_db_read
async def db_list_raw_objects(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    source_slug: str,
    *,
    prefix: str = "",
    with_content: bool = True,
) -> list[RawObject]:
    """Les fichiers raw d'une source, triés par chemin ; `prefix` filtre par début de
    chemin (`docs/`, `contracts/`). Sans contenu (`with_content=False`) pour lister
    sans charger les textes."""
    content = "content" if with_content else "''::text AS content"
    rows = await conn.fetch(
        f"SELECT path, {content}, checksum, state, collected_at, source_head "  # noqa: S608
        "FROM raw_objects WHERE space_id = $1 AND source_slug = $2 AND path LIKE $3 "
        "ORDER BY path",
        space_id,
        source_slug,
        _like_prefix(prefix),
    )
    return [_object(r) for r in rows]


@raw_db_read
async def db_get_raw_object(
    conn: asyncpg.Connection, space_id: uuid.UUID, source_slug: str, path: str
) -> RawObjectVersions | None:
    """Un fichier raw et sa version de la collecte d'avant, ou None s'il n'existe pas."""
    row = await conn.fetchrow(
        "SELECT path, content, checksum, state, collected_at, source_head, "
        "previous_content, previous_checksum FROM raw_objects "
        "WHERE space_id = $1 AND source_slug = $2 AND path = $3",
        space_id,
        source_slug,
        path,
    )
    if row is None:
        return None
    return _versions(row)


@raw_db_read
async def db_get_raw_objects(
    conn: asyncpg.Connection, space_id: uuid.UUID, source_slug: str, paths: Iterable[str]
) -> dict[str, RawObjectVersions]:
    """Comme `db_get_raw_object`, pour plusieurs fichiers d'une source en une requête
    (ticket 8e38a05e : rafraîchir, revoir, retenir plusieurs objets). Les fichiers
    absents n'y sont pas."""
    wanted = sorted(set(paths))
    if not wanted:
        return {}
    rows = await conn.fetch(
        "SELECT path, content, checksum, state, collected_at, source_head, "
        "previous_content, previous_checksum FROM raw_objects "
        "WHERE space_id = $1 AND source_slug = $2 AND path = ANY($3::text[])",
        space_id,
        source_slug,
        wanted,
    )
    return {r["path"]: _versions(r) for r in rows}


async def db_prune_raw(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    source_slug: str,
    *,
    rewritten: dict[str, str],
    removed: list[str],
) -> None:
    """Retire des fichiers du raw d'une source et en réécrit d'autres, hors collecte :
    l'exclusion d'un répertoire retire tout de suite ses objets (ticket 8e38a05e), et
    réécrit les index techniques qui les citaient. La dernière collecte reste celle
    qu'elle était ; un fichier réécrit garde sa version de la collecte d'avant (un
    fichier inchangé passe donc « modifié »). Une seule transaction."""
    async with conn.transaction():
        # Même ordre de verrous que `db_store_collection` — la ligne de la collecte
        # d'abord, ses fichiers ensuite (ticket 4e64ba7b). Sans cela les deux écritures,
        # prises en sens inverse, peuvent s'interbloquer et la base en annule une.
        await conn.execute(
            "SELECT 1 FROM raw_collections WHERE space_id = $1 AND source_slug = $2 FOR UPDATE",
            space_id,
            source_slug,
        )
        if removed:
            await conn.execute(
                "DELETE FROM raw_objects WHERE space_id = $1 AND source_slug = $2 "
                "AND path = ANY($3::text[])",
                space_id,
                source_slug,
                sorted(removed),
            )
        if rewritten:
            await conn.executemany(
                "UPDATE raw_objects SET "
                "previous_content = CASE WHEN state = 'unchanged' THEN content "
                "ELSE previous_content END, "
                "state = CASE WHEN state = 'unchanged' THEN 'modified' ELSE state END, "
                "content = $4, checksum = $5, facts = NULL, facts_version = 0 "
                "WHERE space_id = $1 AND source_slug = $2 AND path = $3 AND checksum <> $5",
                [
                    (space_id, source_slug, path, content, checksum(content.encode("utf-8")))
                    for path, content in sorted(rewritten.items())
                ],
            )
        if removed or rewritten:
            # Le raw a changé hors collecte : les caches fondés sur `db_raw_digest`
            # doivent le voir (migration 0073).
            await conn.execute(
                "UPDATE raw_collections SET changed_at = now() "
                "WHERE space_id = $1 AND source_slug = $2",
                space_id,
                source_slug,
            )


def _versions(row: asyncpg.Record) -> RawObjectVersions:
    current = _object(row)
    if current.state == STATE_NEW:
        previous = None
    elif current.state == STATE_UNCHANGED:
        previous = current.content
    else:
        previous = row["previous_content"]
    return RawObjectVersions(
        current=current, previous=previous, previous_checksum=row["previous_checksum"]
    )


def _object(row: asyncpg.Record) -> RawObject:
    return RawObject(
        path=row["path"],
        content=row["content"],
        checksum=row["checksum"],
        state=row["state"],
        collected_at=row["collected_at"],
        source_head=row["source_head"],
    )
