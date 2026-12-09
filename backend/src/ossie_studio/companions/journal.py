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
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg

from ossie_studio.db.like import like_contains

# Un résultat d'outil peut être gros (un document entier) : gardé jusqu'à 50 000
# caractères, la coupe est marquée — assez pour comprendre ce que l'agent a lu.
RESULT_MAX_CHARS = 50_000
_CUT = "\n…[coupé : {total} caractères au total]"

_TURNS_ATTR = "companion_journal_turns"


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
        "(turn_id, user_id, companion_id, kind, content, context, attachments, prompt) "
        "VALUES ($1, $2, $3, 'user', $4, $5::jsonb, $6::jsonb, $7)",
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
        "(turn_id, user_id, companion_id, kind, tool, arguments, result, outcome, duration_ms) "
        "VALUES ($1, $2, $3, 'tool', $4, $5::jsonb, $6, $7, $8)",
        turn_id,
        user_id,
        companion_id,
        tool,
        json.dumps(arguments, ensure_ascii=False, default=str),
        clipped(result),
        outcome,
        duration_ms,
    )


async def end_turn(
    conn: asyncpg.Connection,
    *,
    turn_id: uuid.UUID,
    user_id: uuid.UUID,
    companion_id: str,
    content: str,
    tools: list[dict[str, object]],
    error: str | None,
    duration_ms: float,
) -> None:
    await conn.execute(
        "INSERT INTO companion_journal "
        "(turn_id, user_id, companion_id, kind, content, tools, error, duration_ms) "
        "VALUES ($1, $2, $3, 'assistant', $4, $5::jsonb, $6, $7)",
        turn_id,
        user_id,
        companion_id,
        content,
        json.dumps(tools, ensure_ascii=False, default=str),
        error,
        duration_ms,
    )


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
        add("u.email ILIKE $? ESCAPE '\\'", like_contains(f.email))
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
SELECT t.*, u.email
FROM t JOIN users u ON u.id = t.user_id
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
        "SELECT j.*, u.email FROM companion_journal j JOIN users u ON u.id = j.user_id "
        "WHERE j.turn_id = $1 ORDER BY j.id",
        turn_id,
    )
    if not rows:
        return None
    return {
        "turn_id": str(turn_id),
        "email": rows[0]["email"],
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
