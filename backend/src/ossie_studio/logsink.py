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
standard les a toujours — et leur nombre est noté ; de même pour un lot dont l'écriture
échoue et pour un événement que la base refuse, qui n'emporte que lui.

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

from ossie_studio.db.like import like_contains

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


def _text(value: str) -> str:
    """Un texte que PostgreSQL accepte (ticket 5c4b0905) : il refuse le caractère nul en
    `text` comme en `jsonb`, et asyncpg ne sait pas encoder un demi-caractère UTF-16
    isolé. Un seul tel événement faisait échouer tout le lot : il est nettoyé ici."""
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, dict):
        return {_text(k): _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _row(event: dict[str, Any]) -> tuple[datetime, str, str, str]:
    """La ligne d'un événement ; lève TypeError ou ValueError s'il ne se sérialise pas
    (clé non textuelle, référence circulaire)."""
    stamp = event.pop("timestamp", None)
    try:
        at = datetime.fromisoformat(str(stamp)) if stamp else datetime.now(UTC)
    except ValueError:
        at = datetime.now(UTC)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    level = _text(str(event.pop("level", "info")))
    name = _text(str(event.pop("event", ""))[:500])
    data = json.dumps(event, ensure_ascii=False, default=str)
    # Nettoyé après sérialisation, sur un objet sans cycle : relu puis réécrit. Remplacer
    # « \u0000 » dans le texte JSON abîmerait un antislash légitime suivi de « u0000 ».
    if "\\u0000" in data or not _encodable(data):
        data = json.dumps(_clean(json.loads(data)), ensure_ascii=False)
    return at, level, name, data


def _encodable(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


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
    rows = []
    for event in events:
        try:
            rows.append(_row(event))
        except (TypeError, ValueError):
            # Ne se sérialise pas (clé non textuelle, cycle) : lui seul n'est pas copié.
            STATE.dropped += 1
    pending = rows
    try:
        return await _insert(pool, pending)
    except Exception:
        # Lot retiré de la file mais pas écrit (base coupée, pool saturé) : ce qui reste
        # est compté, pour que `logsink_dropped` dise ce qui manque (ticket 5c4b0905).
        # Pas remis en file : une base coupée longtemps la ferait déborder (`QUEUE_MAX`).
        STATE.dropped += len(pending)
        raise


# `$4::text::jsonb` et non `$4::jsonb` (ticket c5166934) : le pool encode `jsonb` par
# `json.dumps` (db/__init__.py), qui réencodait la chaîne JSON de `_row` en une chaîne
# JSON rangée comme telle. Passée en `text`, c'est PostgreSQL qui la lit : un objet.
_INSERT = (
    "INSERT INTO app_logs (logged_at, level, event, data) VALUES ($1, $2, $3, $4::text::jsonb)"
)


async def _insert(pool: asyncpg.Pool, pending: list[tuple[datetime, str, str, str]]) -> int:
    """Écrit les lignes et les retire de `pending` une fois traitées (écrites ou
    comptées) : si une coupure interrompt l'écriture, `pending` dit ce qui reste."""
    if not pending:
        return 0
    async with pool.acquire() as conn:
        for day in {r[0].astimezone(UTC).date() for r in pending}:
            await ensure_partition(conn, day)
        try:
            await conn.executemany(_INSERT, pending)
            written = len(pending)
            pending.clear()
            return written
        except asyncpg.PostgresError:
            pass
        # `executemany` est atomique : une ligne refusée annule le lot. Repli ligne à
        # ligne, pour que l'événement refusé n'emporte que lui.
        written = handled = 0
        try:
            for row in pending:
                try:
                    await conn.execute(_INSERT, *row)
                    written += 1
                except asyncpg.PostgresError:
                    STATE.dropped += 1
                handled += 1
        finally:
            del pending[:handled]
        return written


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
    # Saisie cherchée littéralement (ticket f1d77c93) : `_` et `%` ne sont pas des jokers.
    if event:
        add("event ILIKE {n} ESCAPE '\\'", like_contains(event))
    if text:
        # Lecture tolérante (ticket c5166934) : les lignes écrites avant la correction
        # sont des chaînes JSON, cherchées dans leur texte décodé (`#>> '{}'`) plutôt
        # que dans leur forme échappée. Pas de migration qui réécrirait la table en
        # service : ces lignes disparaissent avec la conservation (`logs_retention_days`).
        add(
            "(CASE WHEN jsonb_typeof(data) = 'string' THEN data #>> '{{}}' "
            "ELSE data::text END) ILIKE {n} ESCAPE '\\'",
            like_contains(text),
        )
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
