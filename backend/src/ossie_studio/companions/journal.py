"""Journal des échanges avec le compagnon (Gael, 08/12/2026 : « je voudrais m'assurer que
tu traces tous les appels et logs tous les échanges. Ça permettra d'améliorer
l'agent. »).

Tout un tour est rangé en base (`companion_journal`), indépendamment de la conversation
affichée : le message tel que tapé et tel que reçu par le compagnon (contexte d'écran,
fichiers joints), chaque appel d'outil de la surface Ossie avec ses arguments, son
résultat et sa durée, puis la réponse, son erreur et la durée du tour.

Les appels d'outils arrivent par la surface MCP (le moteur du compagnon rappelle Ossie),
pas par le relais de la réponse : ils sont rattachés au tour en cours de la personne
avec ce compagnon (`app.state`, un seul processus sert la surface et le relais). Un appel
hors tour (moteur qui rappelle après coup) reçoit son propre tour.

Lu par les administrateurs seulement (décision de Gael) ; purgé au-delà de la durée
réglée (`companion_journal_days`), à chaque nouveau tour.

Il survit à la suppression du compte (ticket 5f912462, Gael : « Garder le journal ») :
chaque ligne fige l'adresse de la personne (`user_label`), affichée quand le compte
n'existe plus. Elle reste vide si le compte n'existait déjà plus à l'écriture (un appel
d'outil qui arrive après la suppression).

Un tour refusé ou interrompu a toujours sa ligne « réponse » (ticket bcdd77c6) : pool
épuisé au moment de l'écrire, elle est gardée (`defer`) et rangée au passage suivant
(`catch_up` : message suivant, maintenance, arrêt du serveur).
"""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg
import structlog

from ossie_studio.db import PoolBusyError
from ossie_studio.db.like import like_contains

log = structlog.get_logger(__name__)

# Un résultat d'outil peut être gros (un document entier) : gardé jusqu'à 50 000
# caractères, la coupe est marquée — assez pour comprendre ce que l'agent a lu.
RESULT_MAX_CHARS = 50_000
_CUT = "\n…[coupé : {total} caractères au total]"

_TURNS_ATTR = "companion_journal_turns"
# Lignes « réponse » qui n'ont pas pu s'écrire, pool épuisé (ticket bcdd77c6).
_UNCLOSED_ATTR = "companion_journal_unclosed"


def _turns(state: Any) -> dict[tuple[uuid.UUID, str], uuid.UUID]:
    turns = getattr(state, _TURNS_ATTR, None)
    if turns is None:
        turns = {}
        setattr(state, _TURNS_ATTR, turns)
    return turns


def current_turn(state: Any, user_id: uuid.UUID, companion_id: str) -> uuid.UUID | None:
    return _turns(state).get((user_id, companion_id))


def clipped(text: str) -> str:
    if len(text) <= RESULT_MAX_CHARS:
        return text
    return text[:RESULT_MAX_CHARS] + _CUT.format(total=len(text))


async def purge(conn: asyncpg.Connection, days: int) -> int:
    done = await conn.execute(
        "DELETE FROM companion_journal WHERE created_at < now() - make_interval(days => $1)",
        days,
    )
    return int(done.split()[-1])


def follow_turn(state: Any, user_id: uuid.UUID, companion_id: str, turn_id: uuid.UUID) -> None:
    """Le tour accepté devient le tour en cours de la personne avec ce compagnon : les
    appels d'outils qui arrivent par la surface MCP s'y rattachent.

    À part de `start_turn` (ticket 6c37b0a7) : un message est rangé au journal avant de
    savoir s'il sera accepté, et un envoi refusé (« compagnon occupé ») ne doit pas
    détourner vers lui les appels d'outils du tour qui tourne encore."""
    _turns(state)[(user_id, companion_id)] = turn_id


def unfollow_turn(state: Any, user_id: uuid.UUID, companion_id: str, turn_id: uuid.UUID) -> None:
    """Le tour fini cesse d'être le tour en cours (ticket 88e928a7) : sans cela, un appel
    hors tour se rangeait sous le dernier tour connu au lieu de recevoir le sien. Retiré
    seulement s'il est encore le sien : la fin d'un tour ancien n'efface pas un tour plus
    récent qui se croiserait avec lui."""
    turns = _turns(state)
    if turns.get((user_id, companion_id)) == turn_id:
        del turns[(user_id, companion_id)]


async def start_turn(
    conn: asyncpg.Connection,
    *,
    user_id: uuid.UUID,
    companion_id: str,
    text: str,
    context: dict[str, Any] | None,
    attachments: list[dict[str, object]],
    prompt: str,
    keep_days: int,
) -> uuid.UUID:
    """Ouvre le tour : purge ce qui a passé la durée de conservation, range le message.
    Il ne devient le tour en cours qu'une fois accepté (`follow_turn`)."""
    await purge(conn, keep_days)
    turn_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO companion_journal "
        "(turn_id, user_id, companion_id, kind, content, context, attachments, prompt, "
        "user_label) VALUES ($1, $2, $3, 'user', $4, $5::jsonb, $6::jsonb, $7, "
        "COALESCE((SELECT email FROM users WHERE id = $2), ''))",
        turn_id,
        user_id,
        companion_id,
        text,
        None if context is None else json.dumps(context, ensure_ascii=False, default=str),
        json.dumps(attachments, ensure_ascii=False),
        prompt,
    )
    return turn_id


async def record_tool(
    conn: asyncpg.Connection,
    state: Any,
    *,
    user_id: uuid.UUID,
    companion_id: str,
    tool: str,
    arguments: dict[str, Any],
    result: str,
    outcome: str,
    duration_ms: float,
) -> None:
    turn_id = current_turn(state, user_id, companion_id) or uuid.uuid4()
    await conn.execute(
        "INSERT INTO companion_journal "
        "(turn_id, user_id, companion_id, kind, tool, arguments, result, outcome, duration_ms, "
        "user_label) VALUES ($1, $2, $3, 'tool', $4, $5::jsonb, $6, $7, $8, "
        "COALESCE((SELECT email FROM users WHERE id = $2), ''))",
        turn_id,
        user_id,
        companion_id,
        tool,
        json.dumps(arguments, ensure_ascii=False, default=str),
        clipped(result),
        outcome,
        duration_ms,
    )


@dataclass(frozen=True)
class TurnEnd:
    """La ligne « réponse » d'un tour : sa réponse, même vide, son erreur et sa durée."""

    turn_id: uuid.UUID
    user_id: uuid.UUID
    companion_id: str
    content: str
    tools: list[dict[str, object]]
    error: str | None
    duration_ms: float


async def end_turn(conn: asyncpg.Connection, end: TurnEnd) -> None:
    await conn.execute(
        "INSERT INTO companion_journal "
        "(turn_id, user_id, companion_id, kind, content, tools, error, duration_ms, user_label) "
        "VALUES ($1, $2, $3, 'assistant', $4, $5::jsonb, $6, $7, "
        "COALESCE((SELECT email FROM users WHERE id = $2), ''))",
        end.turn_id,
        end.user_id,
        end.companion_id,
        end.content,
        json.dumps(end.tools, ensure_ascii=False, default=str),
        end.error,
        end.duration_ms,
    )


def _unclosed(state: Any) -> list[TurnEnd]:
    unclosed = getattr(state, _UNCLOSED_ATTR, None)
    if unclosed is None:
        unclosed = []
        setattr(state, _UNCLOSED_ATTR, unclosed)
    return unclosed


def defer(state: Any, end: TurnEnd) -> None:
    """Garde la ligne « réponse » d'un tour qui n'a pas pu s'écrire, pool épuisé : elle
    sera rangée au passage suivant (`catch_up`), au lieu de laisser le tour sans réponse
    au journal (ticket bcdd77c6)."""
    unclosed = _unclosed(state)
    unclosed.append(end)
    log.warning("companion_journal_end_deferred", turn_id=str(end.turn_id), pending=len(unclosed))


@contextlib.asynccontextmanager
async def closing(
    pool: asyncpg.Pool, state: Any, end: TurnEnd
) -> AsyncIterator[asyncpg.Connection]:
    """Une connexion pour ranger la fin d'un tour (conversation…), puis sa ligne « réponse »
    au journal sur la même connexion. Pool épuisé, avant ou pendant : la ligne est gardée
    (`defer`) et l'erreur remonte."""
    try:
        async with pool.acquire() as conn:
            yield conn
            await end_turn(conn, end)
    except PoolBusyError:
        defer(state, end)
        raise


async def close_turn(pool: asyncpg.Pool, state: Any, end: TurnEnd) -> None:
    """Range la ligne « réponse » d'un tour, ou la garde si le pool est épuisé : l'appelant
    n'en reçoit jamais l'erreur `database_busy`."""
    with contextlib.suppress(PoolBusyError):
        async with closing(pool, state, end):
            pass


async def catch_up(conn: asyncpg.Connection, state: Any) -> None:
    """Range les lignes « réponse » gardées (`defer`), dans leur ordre. Un échec en route
    garde les suivantes pour le passage d'après."""
    unclosed = _unclosed(state)
    if not unclosed:
        return
    taken = list(unclosed)
    del unclosed[:]
    for index, end in enumerate(taken):
        try:
            await end_turn(conn, end)
        except BaseException:
            # Devant les lignes gardées entre-temps, pour garder l'ordre des tours.
            unclosed[:0] = taken[index:]
            raise
    log.info("companion_journal_caught_up", count=len(taken))


# --- Lecture (administrateurs) -------------------------------------------------------


@dataclass(frozen=True)
class TurnFilter:
    email: str = ""
    companion_id: str = ""
    # Texte cherché dans le message, la réponse, les arguments et résultats d'outils.
    text: str = ""
    errors_only: bool = False
    since: datetime | None = None
    until: datetime | None = None


def _where(f: TurnFilter) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    def add(sql: str, value: Any) -> None:
        params.append(value)
        clauses.append(sql.replace("$?", f"${len(params)}"))

    # Saisies cherchées littéralement (ticket f1d77c93) : `_` et `%` ne sont pas des jokers.
    if f.email:
        add("COALESCE(u.email, t.user_label) ILIKE $? ESCAPE '\\'", like_contains(f.email))
    if f.companion_id:
        add("t.companion_id = $?", f.companion_id)
    if f.since is not None:
        add("t.started_at >= $?", f.since)
    if f.until is not None:
        add("t.started_at < $?", f.until)
    if f.errors_only:
        clauses.append("t.errors > 0")
    if f.text:
        params.append(like_contains(f.text))
        n = f"${len(params)} ESCAPE '\\'"
        # Seul le numéro du paramètre est composé ; le motif passe en paramètre.
        text_clause = (
            "EXISTS (SELECT 1 FROM companion_journal j WHERE j.turn_id = t.turn_id AND "  # noqa: S608
            f"(j.content ILIKE {n} OR j.result ILIKE {n} OR j.arguments::text ILIKE {n}))"
        )
        clauses.append(text_clause)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


_TURNS_SQL = """
WITH t AS (
    SELECT turn_id,
           min(user_id::text)::uuid AS user_id,
           max(user_label) AS user_label,
           min(companion_id) AS companion_id,
           min(created_at) AS started_at,
           max(content) FILTER (WHERE kind = 'user') AS message,
           count(*) FILTER (WHERE kind = 'tool') AS tool_calls,
           count(*) FILTER (WHERE kind = 'tool' AND outcome <> 'ok')
             + count(*) FILTER (WHERE kind = 'assistant' AND error IS NOT NULL) AS errors,
           max(duration_ms) FILTER (WHERE kind = 'assistant') AS duration_ms,
           bool_or(kind = 'assistant') AS answered
    FROM companion_journal
    GROUP BY turn_id
)
SELECT t.*, COALESCE(u.email, t.user_label) AS email, u.id IS NULL AS account_deleted
FROM t LEFT JOIN users u ON u.id = t.user_id
"""


async def list_turns(
    conn: asyncpg.Connection, f: TurnFilter, *, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    where, params = _where(f)
    # Seuls des numéros de paramètres sont composés : les valeurs passent en paramètres.
    count_sql = f"SELECT count(*) FROM ({_TURNS_SQL}{where}) x"  # noqa: S608
    total = await conn.fetchval(count_sql, *params)
    rows = await conn.fetch(
        f"{_TURNS_SQL}{where} ORDER BY t.started_at DESC "
        f"LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}",
        *params,
        limit,
        offset,
    )
    turns = [
        {
            "turn_id": str(r["turn_id"]),
            "email": r["email"],
            "account_deleted": r["account_deleted"],
            "companion_id": r["companion_id"],
            "started_at": r["started_at"].isoformat(),
            "message": (r["message"] or "")[:300],
            "tool_calls": r["tool_calls"],
            "errors": r["errors"],
            "duration_ms": r["duration_ms"],
            "answered": r["answered"],
        }
        for r in rows
    ]
    return turns, int(total)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _event(r: asyncpg.Record) -> dict[str, Any]:
    data: dict[str, Any] = {"kind": r["kind"], "at": r["created_at"].isoformat()}
    if r["kind"] == "user":
        data.update(
            content=r["content"],
            context=_json(r["context"]),
            attachments=_json(r["attachments"]),
            prompt=r["prompt"],
        )
    elif r["kind"] == "tool":
        data.update(
            tool=r["tool"],
            arguments=_json(r["arguments"]),
            result=r["result"],
            outcome=r["outcome"],
            duration_ms=r["duration_ms"],
        )
    else:
        data.update(
            content=r["content"],
            tools=_json(r["tools"]),
            error=r["error"],
            duration_ms=r["duration_ms"],
        )
    return data


async def get_turn(conn: asyncpg.Connection, turn_id: uuid.UUID) -> dict[str, Any] | None:
    rows = await conn.fetch(
        "SELECT j.*, COALESCE(u.email, j.user_label) AS email, u.id IS NULL AS account_deleted "
        "FROM companion_journal j LEFT JOIN users u ON u.id = j.user_id "
        "WHERE j.turn_id = $1 ORDER BY j.id",
        turn_id,
    )
    if not rows:
        return None
    return {
        "turn_id": str(turn_id),
        "email": rows[0]["email"],
        "account_deleted": rows[0]["account_deleted"],
        "companion_id": rows[0]["companion_id"],
        "events": [_event(r) for r in rows],
    }


async def export_turns(conn: asyncpg.Connection, f: TurnFilter, limit: int) -> list[dict[str, Any]]:
    """Les tours filtrés, complets (pour analyse hors de l'application)."""
    turns, _ = await list_turns(conn, f, limit=limit, offset=0)
    out = []
    for summary in turns:
        found = await get_turn(conn, uuid.UUID(summary["turn_id"]))
        if found is not None:
            out.append({**summary, "events": found["events"]})
    return out
