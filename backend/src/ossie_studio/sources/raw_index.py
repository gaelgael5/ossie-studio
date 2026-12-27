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

`with_raw` fait la fusion avec une vue, en une seule règle pour tous les lecteurs : le
`raw/` de la vue est entièrement ignoré (un `raw/` resté dans un dépôt d'avant l'epic
n'est lu par personne, ticket 1e5b3664).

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
import structlog

from ossie_studio.db.refusal import VALUE_REFUSED, undoable
from ossie_studio.db.text import is_storable_json, storable_json
from ossie_studio.read_timing import raw_db_read
from ossie_studio.sources.collect_core import RAW_DIR, crash_detail, log_crash
from ossie_studio.sources.paths import SOURCES_DIR
from ossie_studio.sources.raw_store import db_raw_digest

log = structlog.get_logger(__name__)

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


def with_raw(
    view_files: Mapping[str, tuple[str, Facts]], raw: RawIndex
) -> dict[str, tuple[str, Facts]]:
    """Les fichiers d'une vue de l'index, avec ceux de `sources/<source>/raw/` pris en
    base au lieu du dépôt. Les ancres choisies des modules, travail humain, ne sont
    pas dans raw (`sources/<source>/views/`, ticket 1e5b3664) : elles viennent de la
    vue comme les manifestes et les assets."""
    merged = {p: found for p, found in view_files.items() if not _is_raw_path(p)}
    merged.update(raw.files)
    return merged


def _current_version() -> int:
    # Import paresseux : l'extraction de l'index lit les modules des sources, dont la
    # collecte, qui écrit dans `raw_objects`.
    from ossie_studio.doc_index.extract import INDEXER_VERSION

    return INDEXER_VERSION


def _compute(rows: list[tuple[str, str, str]]) -> list[tuple[str, str, Facts]]:
    """(source, chemin, contenu) → (source, chemin, faits)."""
    return [(slug, path, _file_facts_guarded(slug, path, content)) for slug, path, content in rows]


def _file_facts_guarded(slug: str, path: str, content: str) -> Facts:
    """Les faits d'un fichier, ou des faits d'erreur s'il fait lever le calcul.

    Garde par fichier (ticket 4bda1580) : raw vient de dépôts tiers, et ce calcul est
    refait pour tout l'espace à chaque lecture. Sans elle, un seul fichier mal formé
    mettait en 500 Sources, Explorateur et Curation de tout l'espace, et la ligne,
    jamais mise à jour, relevait à chaque lecture. Le fichier n'est pas avalé : il
    garde le badge « erreur » et la trace (`facts_error`, journal avec la pile).

    La garde va jusqu'à ce que la base accepte (ticket bdc43b2a) : un texte que
    PostgreSQL refuse (`db/text.py`) ne fait pas lever le calcul, il faisait refuser
    l'écriture de tout le lot. Il est remplacé dans les faits, donnée dérivée ; le
    contenu d'origine reste tel quel dans `raw_objects.content`, et le journal nomme
    le fichier."""
    from ossie_studio.sources import raw_facts

    key = raw_index_path(slug, path)
    data = content.encode("utf-8")
    try:
        facts: Facts = raw_facts.file_facts(key, data)
        if not is_storable_json(facts):
            log.warning("raw_facts_text_replaced", source=slug, path=path)
            facts = storable_json(facts)
    except Exception as exc:  # `Exception` : une annulation n'est pas rattrapée.
        log_crash("raw_facts_failed", exc, source=slug, path=path)
        return _failed_facts(key, data, exc)
    return facts


def _failed_facts(key: str, data: bytes, exc: Exception) -> Facts:
    """Les faits d'erreur du fichier (`raw_facts.failed_facts`). Le motif cite parfois
    un morceau du fichier : il passe par le même filtre que les faits."""
    from ossie_studio.sources import raw_facts

    failed: Facts = storable_json(raw_facts.failed_facts(key, data, crash_detail(exc)))
    return failed


# Garde sur l'empreinte : un contenu changé entre-temps garde ses faits à calculer.
_SET_FACTS = (
    "UPDATE raw_objects SET facts = $4, facts_version = $5 "
    "WHERE space_id = $1 AND source_slug = $2 AND path = $3 AND checksum = $6"
)


async def _write_facts(
    conn: asyncpg.Connection,
    updates: list[tuple[Any, ...]],
    contents: Mapping[tuple[str, str], str],
) -> None:
    """Écrit les faits calculés : le lot d'abord, en un aller-retour, quel que soit le
    nombre de fichiers ; ligne à ligne seulement si la base refuse le lot.

    `executemany` est atomique : une ligne refusée annulait le lot, donc les faits de
    tout l'espace, à chaque lecture (ticket bdc43b2a). En repli, la ligne que la base
    refuse encore reçoit des faits d'erreur à la version courante : elle n'est pas
    recalculée à chaque lecture, elle garde le badge « erreur » et la trace
    (`facts_error`, journal avec la source et le chemin). Les autres sont écrites.

    Seul un refus de la valeur (`db/refusal.py`) désigne une ligne : une base coupée
    ou un verrou remontent, comme avant."""
    try:
        async with undoable(conn):
            await conn.executemany(_SET_FACTS, updates)
        return
    except VALUE_REFUSED as exc:
        log.warning("raw_facts_batch_refused", files=len(updates), error_type=type(exc).__name__)
    for update in updates:
        space_id, slug, path, _facts, version, crc = update
        try:
            async with undoable(conn):
                await conn.execute(_SET_FACTS, *update)
        except VALUE_REFUSED as exc:
            log_crash("raw_facts_refused", exc, source=slug, path=path)
            key = raw_index_path(slug, path)
            failed = _failed_facts(key, contents[(slug, path)].encode("utf-8"), exc)
            # Non gardée : si la base refuse aussi ces faits-là, l'erreur remonte au
            # lieu d'être avalée.
            await conn.execute(_SET_FACTS, space_id, slug, path, failed, version, crc)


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
    contents = {(r["source_slug"], r["path"]): r["content"] for r in rows}
    await _write_facts(
        conn,
        [
            (space_id, slug, path, facts, version, checksums[(slug, path)])
            for slug, path, facts in computed
        ],
        contents,
    )
    return len(computed)


@raw_db_read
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
