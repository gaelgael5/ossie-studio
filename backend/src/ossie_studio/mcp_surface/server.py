"""Serveur MCP d'Ossie-studio (SDK officiel, Streamable HTTP, sans état).

Sans état : aucune session MCP n'est gardée côté serveur, chaque requête HTTP
est autonome. Les droits sont donc relus à chaque requête, et plusieurs
instances de l'application peuvent servir la surface sans partage.

Protection contre le rebinding DNS du SDK laissée désactivée : elle protège les
serveurs qu'un navigateur peut atteindre sans secret ; ici, toute requête doit
porter un jeton Bearer, qu'une page tierce ne peut pas fabriquer.
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import AbstractAsyncContextManager, AbstractContextManager, nullcontext
from importlib.metadata import version
from typing import Any

import structlog
from mcp.server import Server, ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.exceptions import MCPError
from mcp.types import (
    INVALID_PARAMS,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
    ToolAnnotations,
)
from pydantic import ValidationError
from starlette.applications import Starlette

from ossie_studio import read_timing
from ossie_studio.companions import journal
from ossie_studio.contrats.raw import db_raw_scope
from ossie_studio.db import PoolBusyError
from ossie_studio.errors import DATABASE_BUSY, ApiError
from ossie_studio.mcp_surface.authz import (
    allowed_primitives,
    authorize,
    caller_user,
    rights_user,
)
from ossie_studio.mcp_surface.branch import (
    BranchArgs,
    Target,
    check_view,
    find_branch,
    find_space,
    renamed_parameter,
)
from ossie_studio.mcp_surface.caller import McpCaller, current_caller
from ossie_studio.mcp_surface.catalog import BY_ID, CATALOG, Primitive
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.primitives import IMPLEMENTATIONS
from ossie_studio.mcp_surface.write_guide import aide_for
from ossie_studio.sources.pending import db_pending_sources

log = structlog.get_logger(__name__)

_INSTRUCTIONS = (
    "Ossie-studio builds a semantic layer from data sources versioned in Git spaces. "
    "Start with list_spaces, then name the space by its slug in 'space' with the other tools; "
    "omit 'branch' to work on the base branch of the space (the usual case). Reads show the "
    "published content by default; pass view='draft' to also see the unpublished draft of the "
    "user you act for (items marked unpublished are not validated yet). Writes always go to "
    "that user's draft. "
    # Après l'introspection du compagnon (08/12/2026) : ses erreurs venaient de noms devinés.
    "Never guess a name: copy document types, identity fields and list filters exactly as "
    "list_document_types gives them (names are often French, e.g. filter 'cible', type "
    "'carto_modele'); a refusal lists the possible names and suggests the closest. To show "
    "the user a document, give the link from get_document_url; get_current_page tells which "
    "page the user is looking at."
)


def _caller() -> McpCaller:
    caller = current_caller.get()
    if caller is None:  # la garde l'a posé ; son absence est un défaut de montage
        raise MCPError(INVALID_PARAMS, "unauthenticated")
    return caller


def _result(payload: dict[str, Any], *, error: bool = False) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structured_content=payload,
        is_error=error,
    )


def _refusal(code: str, **detail: object) -> CallToolResult:
    return _result({"error": code, **detail}, error=True)


def _primitive_refusal(primitive: str, code: str, detail: dict[str, Any]) -> CallToolResult:
    """Le refus d'une primitive, avec — pour une erreur de format — le renvoi vers ce
    qui en décrit la règle (`aide`), posé ici une fois pour toutes les primitives."""
    aide = aide_for(BY_ID[primitive].domain, code, detail)
    return _refusal(code, **detail, **({"aide": aide} if aide else {}))


def _annotations(primitive: Primitive) -> ToolAnnotations:
    if primitive.access == "read":
        return ToolAnnotations(read_only_hint=True)
    return ToolAnnotations(
        read_only_hint=False,
        destructive_hint=primitive.destructive,
        idempotent_hint=primitive.idempotent,
    )


def _result_text(result: CallToolResult) -> str:
    """Ce que l'agent a reçu, en texte (le contenu structuré, sinon les blocs texte)."""
    if isinstance(result.structured_content, dict):
        return json.dumps(result.structured_content, ensure_ascii=False, default=str)
    return "\n".join(getattr(block, "text", "") for block in result.content)


def build_session_manager(app: Starlette) -> StreamableHTTPSessionManager:
    async def on_list_tools(
        _ctx: ServerRequestContext[Any], _params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        caller = _caller()
        async with app.state.pool.acquire() as conn:
            allowed = await allowed_primitives(conn, caller)
        tools = [
            Tool(
                name=p.id,
                description=p.description,
                input_schema=IMPLEMENTATIONS[p.id].args_model.model_json_schema(),
                annotations=_annotations(p),
            )
            for p in CATALOG
            if p.id in allowed
        ]
        return ListToolsResult(tools=tools)

    async def on_call_tool(
        _ctx: ServerRequestContext[Any], params: CallToolRequestParams
    ) -> CallToolResult:
        caller = _caller()
        name = params.name
        if name not in BY_ID:
            log.info("mcp_call", primitive=name, outcome="unknown_tool", **caller.log_fields())
            raise MCPError(INVALID_PARAMS, f"Unknown tool: {name}")
        # Les lectures de la primitive portent son nom (événements `read_timing`).
        read_timing.label_as(f"mcp:{name}")
        started = time.perf_counter()
        outcome = "ok"
        # Écriture : les chemins du brouillon touchés (jamais le contenu).
        written: list[str] | None = None
        journal_result = ""
        try:
            with _turn_activity(caller):
                try:
                    result = await _run(caller, name, params.arguments or {})
                except PoolBusyError:
                    # Ticket bcdd77c6 : pool épuisé après la garde de `/mcp` (prise de la
                    # connexion de l'outil, ou d'une seconde connexion pendant son
                    # exécution). Le SDK MCP en faisait une erreur interne sans nom ;
                    # l'agent reçoit le même refus nommé que la garde et l'API.
                    result = _refusal(DATABASE_BUSY)
            journal_result = _result_text(result)
            structured = result.structured_content
            content = structured if isinstance(structured, dict) else {}
            if result.is_error:
                outcome = str(content.get("error"))
            elif isinstance(content.get("changed_paths"), list):
                written = [str(p) for p in content["changed_paths"]]
            return result
        except Exception:
            outcome = "internal_error"
            raise
        finally:
            extra = {"changed_paths": written} if written is not None else {}
            # Journal des échanges avec le compagnon (08/12/2026) : l'appel complet,
            # arguments et résultat, rattaché au tour en cours de la personne.
            if caller.kind == "companion" and caller.user_id and caller.client_id:
                await _journal_tool(
                    caller,
                    name,
                    params.arguments or {},
                    journal_result,
                    outcome,
                    round((time.perf_counter() - started) * 1000, 1),
                )
            log.info(
                "mcp_call",
                primitive=name,
                outcome=outcome,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
                **extra,
                **caller.log_fields(),
            )

    def _turn_activity(caller: McpCaller) -> AbstractContextManager[None]:
        """Un outil d'Ossie qui s'exécute pour le compagnon d'une personne est de l'activité
        pour le tour en cours de cette personne avec lui (ticket b44dd67c, 11/12/2026) : un
        tour n'est pas arrêté « sans activité » pendant qu'Ossie travaille pour lui."""
        jobs = getattr(app.state, "companion_turn_jobs", None)
        if jobs is None or caller.kind != "companion" or not caller.user_id:
            return nullcontext()
        if not caller.client_id:
            return nullcontext()
        activity: AbstractContextManager[None] = jobs.tool_running(
            (caller.user_id, str(caller.client_id))
        )
        return activity

    async def _journal_tool(
        caller: McpCaller,
        name: str,
        arguments: dict[str, Any],
        result: str,
        outcome: str,
        duration_ms: float,
    ) -> None:
        # Le journal ne doit jamais faire échouer l'appel : une panne y est seulement notée.
        try:
            async with app.state.pool.acquire() as conn:
                await journal.record_tool(
                    conn,
                    app.state,
                    user_id=caller.user_id,  # type: ignore[arg-type]
                    companion_id=str(caller.client_id),
                    tool=name,
                    arguments=arguments,
                    result=result,
                    outcome=outcome,
                    duration_ms=duration_ms,
                )
        except Exception as exc:
            log.warning("companion_journal_failed", primitive=name, error=type(exc).__name__)

    async def _run(caller: McpCaller, name: str, arguments: dict[str, Any]) -> CallToolResult:
        implementation = IMPLEMENTATIONS[name]
        async with app.state.pool.acquire() as conn:
            # Droits avant arguments : une primitive refusée ne révèle rien de plus.
            if not await authorize(conn, caller, name):
                return _refusal("primitive_forbidden", primitive=name)
            renamed = renamed_parameter(arguments)
            if renamed is not None:
                return _primitive_refusal(name, "parameter_renamed", renamed)
            try:
                args = implementation.args_model.model_validate(arguments)
            except ValidationError as exc:
                fields = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
                return _primitive_refusal(name, "invalid_arguments", {"fields": fields})
            ctx = PrimitiveContext(
                conn=conn,
                caller=caller,
                user=await caller_user(conn, caller),
                state=app.state,
                rights_user=await rights_user(conn, caller),
            )
            space_id: uuid.UUID | None = None
            pending: frozenset[str] = frozenset()
            try:
                # `view` contrôlé ici pour toutes les primitives, y compris celles qui ne
                # lisent que le brouillon (get_my_draft, préparation) et ne passent pas par
                # open_branch : une valeur inconnue est refusée partout.
                write = BY_ID[name].access == "write"
                draft = check_view(getattr(args, "view", None), write=write) or write
                if isinstance(args, BranchArgs):
                    # L'espace, puis les droits sur lui, puis sa branche : les branches
                    # d'un espace interdit ne sont jamais citées dans un refus.
                    space = await find_space(conn, ctx.rights_user, args.space)
                    if not await authorize(conn, caller, name, space.id):
                        return _refusal("primitive_forbidden", primitive=name, space=space.slug)
                    branch = await find_branch(conn, space, args.branch)
                    args.aimed_at(Target(space.id, branch.id))
                    space_id = space.id
                    # Le brouillon de la personne lit une source en attente de publication
                    # comme une source de sa vue, comme l'écran (ticket 15183a72) ; la vue
                    # publiée n'en a jamais.
                    if draft and ctx.user is not None:
                        pending = await db_pending_sources(conn, space.id, branch.id, ctx.user.id)
            except PrimitiveError as exc:
                return _primitive_refusal(name, exc.code, exc.detail)
            # Le raw de l'espace en base (ticket fe9b62bd) : ce que les types de document
            # de l'espace Contrats et la cartographie (relations Flux → contrats) en lisent.
            scope: AbstractAsyncContextManager[object] = (
                db_raw_scope(conn, space_id, pending) if space_id is not None else nullcontext()
            )
            try:
                async with scope:
                    return _result(await implementation.run(ctx, args))
            except PrimitiveError as exc:
                return _primitive_refusal(name, exc.code, exc.detail)
            except ApiError as exc:
                # Ticket 6eedfa6c : une migration de format du brouillon en échec
                # (`DraftWorkdir.commit_to_branch`) est rendue par l'application HTTP via son
                # gestionnaire global ; la surface MCP n'en a pas. L'agent reçoit le même
                # refus nommé que l'écran, avec le fichier en cause. Les autres codes gardent
                # leur forme (changer le contrat MCP pour eux est laissé à Gael).
                if exc.code != "draft_migration_failed":
                    raise
                return _primitive_refusal(name, exc.code, dict(exc.args_dict))

    server: Server[Any] = Server(
        "ossie-studio",
        version=version("ossie-studio"),
        instructions=_INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )
    return StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
