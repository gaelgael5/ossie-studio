from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import asyncpg

if TYPE_CHECKING:
    # Annotation seulement : la collecte écrit l'index elle-même (`SourceCollector._run`)
    # et importe ce module ; un import à l'exécution serait circulaire.
    from ossie_studio.sources.collect import FileStatus


@dataclass(frozen=True)
class ScanFile:
    path: str
    crc: str
    cible: str
    statut: str
    message: str
    scanned_at: datetime

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> ScanFile:
        return cls(
            path=row["path"],
            crc=row["crc"],
            cible=row["cible"],
            statut=row["statut"],
            message=row["message"],
            scanned_at=row["scanned_at"],
        )


# Décision de Gael (ticket e59f8a26, migration 0098) : l'index de travail est par
# (espace, source), comme le raw qu'il décrit. Par branche, la collecte l'écrivait pour la
# branche qui lançait et l'Explorateur le lisait pour la branche regardée : « dernière
# collecte » et badges d'erreur contredisaient les objets montrés.


async def db_delete_orphan_scan_files(
    conn: asyncpg.Connection, *, space_id: uuid.UUID, source_slug: str
) -> None:
    """Efface l'index de travail d'une source qui n'a plus de raw dans l'espace. Une source
    encore collectée garde le sien : l'index est celui de l'espace, et la publication de
    la suppression sur une branche ne doit pas effacer celui d'une recollecte venue d'une
    autre (il part normalement avec le raw, `db_delete_raw`)."""
    await conn.execute(
        "DELETE FROM scan_files WHERE space_id = $1 AND source_slug = $2 AND NOT EXISTS ("
        "SELECT 1 FROM raw_collections WHERE space_id = $1 AND source_slug = $2)",
        space_id,
        source_slug,
    )


async def db_replace_scan_files(
    conn: asyncpg.Connection,
    *,
    space_id: uuid.UUID,
    source_slug: str,
    files: list[FileStatus],
) -> None:
    """Remet à plat l'index de travail d'une source : on efface l'inventaire
    précédent et on réinscrit les fichiers vus à cette collecte. Appelée dans la
    transaction qui inscrit le raw (`SourceCollector._run`) : la ligne de la collecte,
    verrouillée, sérialise deux collectes de la même source lancées de deux branches."""
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM scan_files WHERE space_id = $1 AND source_slug = $2",
            space_id,
            source_slug,
        )
        if not files:
            return
        await conn.executemany(
            "INSERT INTO scan_files (space_id, source_slug, path, crc, cible, statut, message) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7)",
            [(space_id, source_slug, f.path, f.crc, f.cible, f.statut, f.message) for f in files],
        )


async def db_list_scan_files(
    conn: asyncpg.Connection,
    *,
    space_id: uuid.UUID,
    source_slug: str,
) -> list[ScanFile]:
    """L'index de travail de la collecte qui a produit le raw de la source, quelle que
    soit la branche d'où on regarde."""
    rows = await conn.fetch(
        "SELECT path, crc, cible, statut, message, scanned_at FROM scan_files "
        "WHERE space_id = $1 AND source_slug = $2 ORDER BY path",
        space_id,
        source_slug,
    )
    return [ScanFile.from_row(r) for r in rows]
