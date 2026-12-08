"""Copie en base des journaux (Gael, 08/12/2026 : « il faut également que les logs soient
insérés en base de données dans une table partitionnée. L'activation des logs en base
est manuelle par l'administrateur […] techniquement je voudrais que ce soit une copie
des logs qui sortent sur stdout »).

Ce qui sort sur stdout, ce sont les événements structlog : un processeur (`tap`), placé
juste avant le rendu, en garde une copie quand la copie est activée. Rien d'autre ne
change : la sortie standard reste la référence, la base n'en est qu'un double.

La copie part dans une file mémoire (aucune requête sur le chemin d'un journal) ; une
tâche de fond la vide toutes les deux secondes dans `app_logs`, partitionnée par jour.
File pleine (base lente, coupée) : les événements de trop ne sont pas copiés — la sortie
standard les a toujours — et leur nombre est noté.

Activation et conservation : paramètres `logs_to_database` (0/1, coupé par défaut) et
`logs_retention_days` de la page « Paramètres », relus toutes les quinze secondes. Les
partitions plus anciennes que la conservation sont supprimées d'un coup (DROP TABLE),
sans balayer de lignes.
"""

from __future__ import annotations

import asyncio
import json
import queue
import time
from collections.abc import MutableMapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

import asyncpg

QUEUE_MAX = 20_000
BATCH_MAX = 5_000
FLUSH_EVERY_SECONDS = 2.0
REFRESH_EVERY_SECONDS = 15.0
PRUNE_EVERY_SECONDS = 3600.0

_queue: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()


class _State:
    enabled = False
    dropped = 0


STATE = _State()

# Les événements de la copie elle-même ne sont pas recopiés (pas de boucle).
_OWN_EVENTS = frozenset({"logsink_failed", "logsink_dropped"})


def tap(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Processeur structlog : une copie de l'événement, tel qu'il va sortir."""
    if STATE.enabled and event_dict.get("event") not in _OWN_EVENTS:
        if _queue.qsize() < QUEUE_MAX:
            _queue.put(dict(event_dict))
        else:
            STATE.dropped += 1
    return event_dict


def _row(event: dict[str, Any]) -> tuple[datetime, str, str, str]:
    stamp = event.pop("timestamp", None)
    try:
        at = datetime.fromisoformat(str(stamp)) if stamp else datetime.now(UTC)
    except ValueError:
        at = datetime.now(UTC)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    level = str(event.pop("level", "info"))
    name = str(event.pop("event", ""))[:500]
    return at, level, name, json.dumps(event, ensure_ascii=False, default=str)


def _partition(day: date) -> str:
    return f"app_logs_p{day:%Y%m%d}"


async def ensure_partition(conn: asyncpg.Connection, day: date) -> None:
    # Le nom et les bornes viennent d'une date : rien de saisi n'entre dans la requête.
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    end = start + timedelta(days=1)
    await conn.execute(
        f"CREATE TABLE IF NOT EXISTS {_partition(day)} PARTITION OF app_logs "
        f"FOR VALUES FROM ('{start.isoformat()}') TO ('{end.isoformat()}')"
    )


async def flush(pool: asyncpg.Pool) -> int:
    """Vide la file dans la base ; rend le nombre d'événements écrits."""
    events: list[dict[str, Any]] = []
    while len(events) < BATCH_MAX:
        try:
            events.append(_queue.get_nowait())
        except queue.Empty:
            break
    if not events or not STATE.enabled:
        return 0
    rows = [_row(e) for e in events]
    async with pool.acquire() as conn:
        for day in {r[0].astimezone(UTC).date() for r in rows}:
            await ensure_partition(conn, day)
        await conn.executemany(
            "INSERT INTO app_logs (logged_at, level, event, data) VALUES ($1, $2, $3, $4::jsonb)",
            rows,
        )
    return len(rows)


async def prune(conn: asyncpg.Connection, keep_days: int) -> list[str]:
    """Supprime les partitions entièrement plus anciennes que la conservation."""
    limit = datetime.now(UTC).date() - timedelta(days=keep_days)
    names = await conn.fetch(
        "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
        "JOIN pg_class p ON p.oid = i.inhparent WHERE p.relname = 'app_logs'"
    )
    dropped = []
    for row in names:
        name = str(row["relname"])
        try:
            day = datetime.strptime(name.removeprefix("app_logs_p"), "%Y%m%d").date()
        except ValueError:
            continue
        if day < limit:
            await conn.execute(f"DROP TABLE IF EXISTS {name}")
            dropped.append(name)
    return dropped


async def refresh(pool: asyncpg.Pool, settings: Any) -> int:
    """Relit l'activation ; rend la conservation en jours."""
    from ossie_studio.app_settings.service import LOGS_RETENTION_DAYS, LOGS_TO_DATABASE, value_of

    async with pool.acquire() as conn:
        STATE.enabled = bool(await value_of(conn, settings, LOGS_TO_DATABASE))
        return await value_of(conn, settings, LOGS_RETENTION_DAYS)


async def forever(pool: asyncpg.Pool, settings: Any) -> None:
    import structlog

    log = structlog.get_logger(__name__)
    keep_days = 14
    refreshed = pruned = 0.0
    while True:
        try:
            now = time.monotonic()
            if now - refreshed >= REFRESH_EVERY_SECONDS:
                keep_days = await refresh(pool, settings)
                refreshed = now
            if STATE.enabled and now - pruned >= PRUNE_EVERY_SECONDS:
                async with pool.acquire() as conn:
                    await prune(conn, keep_days)
                pruned = now
            await flush(pool)
            if STATE.dropped:
                log.warning("logsink_dropped", count=STATE.dropped)
                STATE.dropped = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("logsink_failed", error=type(exc).__name__)
        await asyncio.sleep(FLUSH_EVERY_SECONDS)


async def query(
    conn: asyncpg.Connection,
    *,
    since: datetime,
    until: datetime | None,
    levels: list[str],
    event: str,
    text: str,
    limit: int,
) -> list[dict[str, Any]]:
    clauses = ["logged_at >= $1"]
    params: list[Any] = [since]

    def add(sql: str, value: Any) -> None:
        params.append(value)
        clauses.append(sql.format(n=f"${len(params)}"))

    if until is not None:
        add("logged_at < {n}", until)
    if levels:
        add("level = ANY({n}::text[])", levels)
    if event:
        add("event ILIKE {n}", f"%{event}%")
    if text:
        add("data::text ILIKE {n}", f"%{text}%")
    params.append(limit)
    sql = (
        "SELECT logged_at, level, event, data FROM app_logs WHERE "  # noqa: S608
        + " AND ".join(clauses)
        + f" ORDER BY logged_at DESC LIMIT ${len(params)}"
    )
    rows = await conn.fetch(sql, *params)
    return [
        {
            "at": r["logged_at"].isoformat(),
            "level": r["level"],
            "event": r["event"],
            "data": json.loads(r["data"]) if isinstance(r["data"], str) else r["data"],
        }
        for r in rows
    ]
