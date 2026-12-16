"""Quelles tables la sauvegarde garde, et ce qu'elle relit du schéma (ticket 4bd30611).

Règle de Gael (16/12/2026) : toute la base, sauf le CONTENU des tables purement dérivées.
Une table de trop coûte de la place, une table oubliée coûte des données : toute table
absente de `STRUCTURE_ONLY` est sauvegardée, y compris celles qu'une migration future
ajoutera.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import asyncpg

# Tables dont seule la structure est gardée, et pourquoi chacune se reconstruit.
#
# Écartées après lecture du code (16/12/2026), donc sauvegardées :
# - `raw_collections`, `raw_objects` : la version de la collecte d'avant (onglet
#   « Changements ») et le journal des collectes ne se recréent pas, et les contrats
#   reconstruits se bloqueraient tant que chaque source ne serait pas recollectée
#   (piège 1). `source_collections` et l'ancienne table d'index de l'Explorateur raw,
#   nommées par le ticket, n'existent plus (migrations 0029 et 0059).
# - `scan_files` : l'état de la dernière collecte (fichiers lus, statuts, messages
#   d'erreur) que l'Explorateur et la fiche de la source affichent. Comme le raw qu'elle
#   décrit, seule une nouvelle collecte la referait ; au doute, gardée.
# - `validation_requests` : la file des passes demandées ; une ligne « en cours » d'une
#   autre machine est remise en attente par la reprise du travailleur (`queue.recover`).
STRUCTURE_ONLY: Mapping[str, str] = {
    "doc_index_content": (
        "cache dérivé de Git (migration 0054) : reconstruit par l'indexation des vues, "
        "`doc_index/passes.py`, à la première lecture ou passe de validation"
    ),
    "doc_index_view": "même cache que doc_index_content (migration 0054), reconstruit avec lui",
    "doc_index_file": "même cache que doc_index_content (migration 0054), reconstruit avec lui",
    "app_logs": (
        "copie en base des journaux de stdout (migration 0090) ; ses partitions sont "
        "recréées par `logsink.py` au premier événement du jour"
    ),
}


@dataclass(frozen=True)
class Column:
    name: str
    type: str


@dataclass(frozen=True)
class Table:
    name: str
    # Colonnes copiables, dans l'ordre de la table. Sans les colonnes calculées
    # (`GENERATED … STORED`) : la base les recalcule, et COPY FROM les refuse.
    columns: tuple[Column, ...]
    full: bool


async def db_list_tables(conn: asyncpg.Connection) -> list[Table]:
    """Les tables du schéma de l'application, par nom. Une partition n'est pas une
    table à part : ses lignes sont lues par sa table mère (celles de `app_logs` sont
    recréées par la copie des journaux)."""
    rows = await conn.fetch(
        """
        SELECT c.relname AS table_name,
               a.attname AS column_name,
               format_type(a.atttypid, a.atttypmod) AS column_type
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE n.nspname = current_schema()
          AND c.relkind IN ('r', 'p')
          AND NOT c.relispartition
          AND a.attnum > 0
          AND NOT a.attisdropped
          AND a.attgenerated = ''
        ORDER BY c.relname, a.attnum
        """
    )
    columns: dict[str, list[Column]] = {}
    for row in rows:
        columns.setdefault(row["table_name"], []).append(
            Column(row["column_name"], row["column_type"])
        )
    return [Table(name, tuple(cols), name not in STRUCTURE_ONLY) for name, cols in columns.items()]


async def db_foreign_keys(conn: asyncpg.Connection) -> list[tuple[str, str]]:
    """Les clés étrangères du schéma : (table qui référence, table référencée)."""
    rows = await conn.fetch(
        """
        SELECT src.relname AS source, dst.relname AS target
        FROM pg_constraint k
        JOIN pg_class src ON src.oid = k.conrelid
        JOIN pg_class dst ON dst.oid = k.confrelid
        JOIN pg_namespace n ON n.oid = src.relnamespace
        WHERE k.contype = 'f' AND n.nspname = current_schema()
        ORDER BY 1, 2
        """
    )
    return [(row["source"], row["target"]) for row in rows]


def broken_exclusions(foreign_keys: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Piège 2 : une table vidée ne doit être référencée que par des tables vidées, sinon
    la restauration échoue sur la clé étrangère ou laisse des lignes orphelines."""
    return [
        (source, target)
        for source, target in foreign_keys
        if target in STRUCTURE_ONLY and source not in STRUCTURE_ONLY
    ]


@dataclass(frozen=True)
class SequenceValue:
    name: str
    last_value: int
    is_called: bool


async def db_sequences(conn: asyncpg.Connection) -> list[SequenceValue]:
    """Valeur courante de chaque séquence (piège 4) : sans elle, la restauration
    repartirait de 1 et la prochaine insertion entrerait en collision de clé primaire.

    Lue dans la transaction de la sauvegarde, mais une séquence n'est pas
    transactionnelle : la valeur lue peut dépasser l'instantané, jamais lui être
    inférieure. Un trou dans la numérotation est admis, une collision ne l'est pas."""
    names = await conn.fetch(
        """
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = 'S' AND n.nspname = current_schema() ORDER BY 1
        """
    )
    values: list[SequenceValue] = []
    for row in names:
        # Identifiant tiré du catalogue, cité par `quote_ident` côté serveur : aucun texte
        # extérieur n'entre dans la requête.
        ident = await conn.fetchval("SELECT quote_ident($1)", row["relname"])
        seq = await conn.fetchrow(f"SELECT last_value, is_called FROM {ident}")  # noqa: S608
        values.append(SequenceValue(row["relname"], int(seq["last_value"]), bool(seq["is_called"])))
    return values
