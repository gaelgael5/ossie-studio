"""Le raw de l'espace vu comme des fichiers de l'index (epic « Raw hors du dépôt de
travail », ticket 8f46251b).

L'Explorateur, la curation et les listes de l'agent lisent les sources par
`IndexedSources` (`sources/raw_facts.py`) : des fichiers « chemin → empreinte et
faits ». Jusqu'ici, ceux de `sources/<source>/raw/` venaient de l'index des documents
d'une vue. Ils viennent maintenant de la base (`raw_objects`), au même chemin :

- `files` : `sources/<source>/raw/<chemin>` → (empreinte, faits) de la dernière
  collecte, à fusionner avec les fichiers de la vue hors `raw/` (manifestes, assets) ;
- `previous` : même clé → empreinte de la collecte d'avant, pour les objets qui
  existaient déjà ; un objet absent de `previous` est nouveau. C'est la base des
  badges « nouveau » / « modifié » (`IndexedSource.raw_blobs`).

`with_raw` fait la fusion avec une vue, en une seule règle pour tous les lecteurs.

Les faits sont calculés une fois par contenu et par version d'extraction
(`INDEXER_VERSION`), puis gardés en base : une collecte remet à calculer ceux des
fichiers qu'elle change, et la collecte les recalcule aussitôt (`db_refresh_raw_facts`) ;
une lecture recalcule ceux qu'une nouvelle livraison a rendus périmés.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.parsers.application import is_view_name
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.paths import SOURCES_DIR
from ossie_studio.sources.raw_store import db_raw_digest

Facts = dict[str, Any] | None


def raw_index_path(source_slug: str, path: str) -> str:
    """Le chemin d'un fichier raw dans l'index : celui qu'il avait dans le dépôt."""
    return f"{SOURCES_DIR}/{source_slug}/{RAW_DIR}/{path}"


@dataclass(frozen=True)
class RawIndex:
    """Le raw de l'espace en fichiers d'index (voir le module)."""

    digest: str
    files: dict[str, tuple[str, Facts]]
    previous: dict[str, tuple[str, None]]


def _is_raw_path(path: str) -> bool:
    parts = path.split("/", 3)
    return len(parts) == 4 and parts[0] == SOURCES_DIR and parts[2] == RAW_DIR


def _is_module_view(path: str) -> bool:
    return is_view_name(path.split("/", 3)[3])


def with_raw(
    view_files: Mapping[str, tuple[str, Facts]], raw: RawIndex
) -> dict[str, tuple[str, Facts]]:
    """Les fichiers d'une vue de l'index, avec ceux de `sources/<source>/raw/` pris en
    base au lieu du dépôt. Exception : les `.view.yaml` des modules, dont les ancres
    déplacées à l'écran (ticket a1fd0663) sont du travail humain écrit dans le
    brouillon — ceux de la vue l'emportent, comme à la collecte."""
    merged = {p: found for p, found in view_files.items() if not _is_raw_path(p)}
    merged.update(raw.files)
    merged.update(
        {p: found for p, found in view_files.items() if _is_raw_path(p) and _is_module_view(p)}
    )
    return merged


def _current_version() -> int:
    # Import paresseux : l'extraction de l'index lit les modules des sources, dont la
    # collecte, qui écrit dans `raw_objects`.
    from ossie_studio.doc_index.extract import INDEXER_VERSION

    return INDEXER_VERSION


def _compute(rows: list[tuple[str, str, str]]) -> list[tuple[str, str, Facts]]:
    """(source, chemin, contenu) → (source, chemin, faits)."""
    from ossie_studio.sources.raw_facts import file_facts

    return [
        (slug, path, file_facts(raw_index_path(slug, path), content.encode("utf-8")))
        for slug, path, content in rows
    ]


async def db_refresh_raw_facts(
    conn: asyncpg.Connection, space_id: uuid.UUID, source_slug: str | None = None
) -> int:
    """Calcule les faits périmés ou manquants du raw de l'espace (ou d'une source).
    Rend le nombre de fichiers recalculés."""
    version = _current_version()
    rows = await conn.fetch(
        "SELECT source_slug, path, content, checksum FROM raw_objects "
        "WHERE space_id = $1 AND ($2::text IS NULL OR source_slug = $2) "
        "AND facts_version <> $3",
        space_id,
        source_slug,
        version,
    )
    if not rows:
        return 0
    computed = await asyncio.to_thread(
        _compute, [(r["source_slug"], r["path"], r["content"]) for r in rows]
    )
    checksums = {(r["source_slug"], r["path"]): r["checksum"] for r in rows}
    # Garde sur l'empreinte : un contenu changé entre-temps garde ses faits à calculer.
    await conn.executemany(
        "UPDATE raw_objects SET facts = $4, facts_version = $5 "
        "WHERE space_id = $1 AND source_slug = $2 AND path = $3 AND checksum = $6",
        [
            (space_id, slug, path, facts, version, checksums[(slug, path)])
            for slug, path, facts in computed
        ],
    )
    return len(computed)


async def db_raw_index(
    conn: asyncpg.Connection, space_id: uuid.UUID, *, sources: Iterable[str] | None = None
) -> RawIndex:
    """Le raw de l'espace (ou des sources données) en fichiers d'index, faits à jour."""
    await db_refresh_raw_facts(conn, space_id)
    digest = await db_raw_digest(conn, space_id)
    wanted = sorted(set(sources)) if sources is not None else None
    rows = await conn.fetch(
        "SELECT source_slug, path, checksum, facts, previous_checksum FROM raw_objects "
        "WHERE space_id = $1 AND ($2::text[] IS NULL OR source_slug = ANY($2::text[])) "
        "ORDER BY source_slug, path",
        space_id,
        wanted,
    )
    files: dict[str, tuple[str, Facts]] = {}
    previous: dict[str, tuple[str, None]] = {}
    for r in rows:
        key = raw_index_path(r["source_slug"], r["path"])
        files[key] = (r["checksum"], r["facts"])
        if r["previous_checksum"] is not None:
            previous[key] = (r["previous_checksum"], None)
    return RawIndex(digest=digest, files=files, previous=previous)
