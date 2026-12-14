"""Primitives pour améliorer l'agent et vérifier son travail (Gael, 08/12/2026) :

- `query_logs` : la copie en base des journaux du serveur (activée par l'administrateur) ;
- `list_companion_turns`, `read_companion_turn` : le journal des échanges avec le
  compagnon ;
- `snapshot_model` : l'état d'un modèle de cartographie, rendu comme son export, pour que
  l'agent constate le résultat de son travail.

Les trois premières sont réservées aux administrateurs (décision de Gael pour le
journal) : vérifié ici, sur la personne pour qui l'agent agit. Une clé d'API (personne
derrière) n'y a jamais accès.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ConfigDict, Field

from ossie_studio import logsink
from ossie_studio.companions import journal
from ossie_studio.mcp_surface.branch import BranchArgs, ViewParam, open_branch
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.document_reads import require_read, resolve_document_type
from ossie_studio.profiles.service import is_admin


async def _require_admin(ctx: PrimitiveContext, primitive: str) -> None:
    if ctx.user is None or not await is_admin(ctx.conn, ctx.user):
        raise PrimitiveError(
            "admin_required",
            primitive=primitive,
            message="Réservé aux administrateurs (la personne pour qui l'agent agit).",
        )


# --- Journaux du serveur -------------------------------------------------------------


class QueryLogsArgs(ViewParam):
    model_config = ConfigDict(extra="forbid")
    since_minutes: int = Field(
        default=60, ge=1, le=60 * 24 * 365, description="How far back, in minutes (default 60)."
    )
    until: str | None = Field(
        default=None, description="ISO 8601 end of the period (default: now)."
    )
    levels: list[str] = Field(
        default_factory=list,
        description="Keep only these levels, e.g. ['warning', 'error']. Empty: all.",
    )
    event: str = Field(
        default="", max_length=200, description="Part of the event name, e.g. 'mcp_call'."
    )
    text: str = Field(
        default="", max_length=200, description="Text searched in the other fields of the event."
    )
    limit: int = Field(default=100, ge=1, le=500)


async def query_logs(ctx: PrimitiveContext, args: QueryLogsArgs) -> dict[str, Any]:
    await _require_admin(ctx, "query_logs")
    until = None
    if args.until:
        try:
            until = datetime.fromisoformat(args.until)
        except ValueError:
            raise PrimitiveError("invalid_arguments", fields=["until"]) from None
    entries = await logsink.query(
        ctx.conn,
        since=datetime.now(UTC) - timedelta(minutes=args.since_minutes),
        until=until,
        levels=[level.lower() for level in args.levels],
        event=args.event,
        text=args.text,
        limit=args.limit,
    )
    out: dict[str, Any] = {"entries": entries, "count": len(entries)}
    if not logsink.STATE.enabled:
        out["note"] = (
            "The copy of the logs into the database is off (Settings > Parameters): only "
            "entries copied while it was on are here."
        )
    return out


# --- Journal du compagnon ------------------------------------------------------------


class ListTurnsArgs(ViewParam):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(default="", max_length=200, description="Part of the user's email.")
    text: str = Field(
        default="",
        max_length=200,
        description="Text searched in messages, answers, tool arguments and results.",
    )
    errors_only: bool = Field(default=False, description="Only turns with a failed tool call.")
    limit: int = Field(default=50, ge=1, le=200)


async def list_companion_turns(ctx: PrimitiveContext, args: ListTurnsArgs) -> dict[str, Any]:
    await _require_admin(ctx, "list_companion_turns")
    found = journal.TurnFilter(email=args.email, text=args.text, errors_only=args.errors_only)
    turns, total = await journal.list_turns(ctx.conn, found, limit=args.limit, offset=0)
    return {"turns": turns, "total": total}


class ReadTurnArgs(ViewParam):
    model_config = ConfigDict(extra="forbid")
    turn_id: str = Field(description="turn_id as list_companion_turns gives it.")


async def read_companion_turn(ctx: PrimitiveContext, args: ReadTurnArgs) -> dict[str, Any]:
    await _require_admin(ctx, "read_companion_turn")
    try:
        turn_id = uuid.UUID(args.turn_id)
    except ValueError:
        raise PrimitiveError("invalid_arguments", fields=["turn_id"]) from None
    found = await journal.get_turn(ctx.conn, turn_id)
    if found is None:
        raise PrimitiveError("turn_not_found", turn_id=args.turn_id)
    return found


# --- Instantané d'un modèle ----------------------------------------------------------


class SnapshotModelArgs(BranchArgs):
    slug: str = Field(min_length=1, max_length=200, description="Slug of the carto_modele.")
    format: str = Field(
        default="mermaid", description="'mermaid' (flowchart) or 'plantuml' (ArchiMate)."
    )
    view_id: str = Field(
        default="", max_length=200, description="View of the model; empty: its first view."
    )


async def snapshot_model(ctx: PrimitiveContext, args: SnapshotModelArgs) -> dict[str, Any]:
    # Import tardif : le module de l'export vit côté API (même rendu que l'écran).
    from ossie_studio.api.cartographie_model_export import FORMATS, _export
    from ossie_studio.cartographie.errors import CartographieError
    from ossie_studio.cartographie.export_mermaid import ExportError
    from ossie_studio.cartographie.space import read_cartographie

    await require_read(ctx, args.space_id, resolve_document_type("carto_modele"), "snapshot_model")
    offer = FORMATS.get(args.format)
    if offer is None:
        raise PrimitiveError("export_format_unknown", format=args.format, expected=sorted(FORMATS))
    bv = await open_branch(ctx, args)

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        return _export(root, space, args.slug, args.format, args.view_id, offer["versions"][0])

    try:
        result = await bv.read(read)
    except ExportError as exc:
        raise PrimitiveError(exc.code, detail=exc.detail) from None
    except CartographieError as exc:
        detail = {"slug": args.slug, **{k: str(v) for k, v in exc.detail.items()}}
        raise PrimitiveError(exc.code, problems=[str(p) for p in exc.problems], **detail) from None
    return {
        "view": bv.view,
        "slug": args.slug,
        "format": args.format,
        "view_id": result["view"],
        "views": result["views"],
        "text": result["text"],
        "nodes": result["nodes"],
        "connections": result["connections"],
        "skipped": result["skipped"],
        "generics": result["generics"],
        "note": (
            "This is the model as the page draws it (draft view included). Check that the "
            "nodes and connections are those you meant; 'skipped' lists what could not be drawn. "
            "'generics' counts the mock-up elements and drawn-only links (marked 'maquette'): "
            "they stand for no object or relation of the map."
        ),
    }
