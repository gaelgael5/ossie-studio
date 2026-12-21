"""Remarques (epic « Remarques », ticket 6) : un agent lit les remarques et y répond pour
le compte de la personne. Décision de Gael : il ne crée, ne résout, ne rouvre, ne tague ni
ne supprime aucune remarque ; aucune primitive ici ne le permet.

Les droits sont ceux de la personne, relus à chaque appel (`ctx.rights_user`) et décidés
par les mêmes règles que l'écran (`remarks/policy.py`) :

- prendre part sur un espace : `remarks:use` et `spaces:read` sur lui, plus la lecture de
  l'objet visé, domaine du fichier et droits par type compris (`remarks/reading.py`,
  décision 2 de Gael du 21/12/2026). Comme pour `read_document`, un agent ne voit jamais un
  référentiel interne (`internal_referentiels.agents_may_see_internal`) ;
- voir une remarque : publique, ou privée dont la personne est l'auteur ou une destinataire
  (`VISIBLE_SQL`). Une remarque invisible répond `remark_not_found`, comme une inconnue.
  Une remarque purgée (ticket 3) répond `remark_purged`, d'après sa trace, à qui prend
  part sur son espace ; à tout autre, `remark_not_found`.

Répondre écrit pour une personne : une clé d'API, qui n'agit pour personne, ne le peut pas
(`person_only` au catalogue, et `remark_reply_requires_person` ici). Le message est marqué
écrit par l'agent (`agent_label`) pour le compte de la personne.

Le nom `remark` n'a rien à voir avec `get_review` / `apply_review` (revue de la Curation).
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import Field

from ossie_studio.api.referentiels import INTERNAL_READ
from ossie_studio.api.remarks import MAX_TEXT, clean_path, clean_text
from ossie_studio.companions.catalog import BY_ID as COMPANIONS
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.branch import SPACE_DESCRIPTION, ViewParam, find_space, visible_spaces
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError, agent_name
from ossie_studio.mcp_surface.internal_referentiels import agents_may_see_internal
from ossie_studio.models import GitSpace, User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.remarks.policy import REMARKS, SPACE_READ
from ossie_studio.remarks.reading import SpaceReading
from ossie_studio.remarks.service import (
    STATE_SQL,
    db_add_message,
    db_find_remarks,
    db_get_remark,
    db_purged_remark_space,
    db_remark_space,
    db_remark_summaries,
)

MAX_LIST = 200
REMARK_DESCRIPTION = "Id of the remark, exactly as list_remarks gives it."


class ListRemarksArgs(ViewParam):
    # Un filtre facultatif : sans espace, les remarques de tous les espaces où la personne
    # prend part (« où je suis tagué » se lit ainsi d'un appel).
    space: str | None = Field(
        default=None,
        max_length=200,
        description=SPACE_DESCRIPTION + " Omit it for every space where the user takes part.",
    )
    path: str | None = Field(
        default=None,
        max_length=1024,
        description=(
            "Only the remarks on this object: its file path relative to the root of the space "
            "(e.g. 'cartographie/objets/livre/liv-1.yaml', the path read_document gives)."
        ),
    )
    state: str = Field(
        default="open",
        description=(
            "'open' (the default: neither resolved nor orphan), 'resolved', 'orphan' (its "
            "object or property is no longer found in the published content) or 'all'."
        ),
    )
    tagged: bool = Field(
        default=False, description="Only the remarks where the user is a recipient (tagged)."
    )
    limit: int = Field(default=50, ge=1, le=MAX_LIST, description="At most this many remarks.")


class RemarkArgs(ViewParam):
    remark: uuid.UUID = Field(description=REMARK_DESCRIPTION)


class ReplyRemarkArgs(RemarkArgs):
    text: str = Field(max_length=MAX_TEXT, description="The reply, in Markdown; not empty.")


def _holder(ctx: PrimitiveContext) -> User:
    if ctx.rights_user is None:  # personne disparue : `authorize` a déjà refusé
        raise PrimitiveError("primitive_forbidden")
    return ctx.rights_user


async def _capabilities(ctx: PrimitiveContext, user: User, space_id: uuid.UUID) -> set[str]:
    """Les capacités de la personne sur l'espace, telles que l'agent les exerce : sans la
    lecture des référentiels internes, qu'un agent n'a jamais (`read_document` de même)."""
    caps = await load_capabilities(ctx.conn, user, space_id)
    if not agents_may_see_internal(ctx.caller):
        caps.discard(INTERNAL_READ)
    return caps


async def _taking_part(
    ctx: PrimitiveContext, user: User, spaces: list[GitSpace]
) -> dict[uuid.UUID, set[str]]:
    """Les capacités de la personne sur chacun de ces espaces où elle tient le droit
    « Remarques » (et voit l'espace)."""
    out: dict[uuid.UUID, set[str]] = {}
    for space in spaces:
        caps = await _capabilities(ctx, user, space.id)
        if REMARKS in caps and SPACE_READ in caps:
            out[space.id] = caps
    return out


async def list_remarks(ctx: PrimitiveContext, args: ListRemarksArgs) -> dict[str, Any]:
    user = _holder(ctx)
    if args.state not in STATE_SQL:
        raise PrimitiveError("remark_state_unknown", state=args.state, accepted=list(STATE_SQL))
    path: str | None = None
    if args.path is not None:
        try:
            path = clean_path(args.path)
        except ApiError as exc:
            raise PrimitiveError(exc.code, path=args.path) from None
    if args.space is not None:
        spaces = [await find_space(ctx.conn, user, args.space)]
        caps = await _taking_part(ctx, user, spaces)
        if not caps:
            raise PrimitiveError(
                "remarks_forbidden",
                space=spaces[0].slug,
                hint="The user lacks the 'Remarks' right on this space.",
            )
    else:
        spaces = await visible_spaces(ctx.conn, user)
        caps = await _taking_part(ctx, user, spaces)
    rows = await db_find_remarks(
        ctx.conn, user.id, list(caps), path=path, state=args.state, tagged=args.tagged
    )
    # L'objet visé, espace par espace : une remarque ne montre rien de ce que la personne
    # ne lit pas déjà à l'écran (domaine du fichier, droits par type).
    readings = {space_id: SpaceReading(ctx.conn, space_id) for space_id in caps}
    seen = [
        row["id"]
        for row in rows
        if await readings[row["space_id"]].sees(user, caps[row["space_id"]], row["path"])
    ]
    slugs = {s.id: s.slug for s in spaces}
    remarks = [
        {**summary, "space": slugs[uuid.UUID(summary["space_id"])]}
        for summary in await db_remark_summaries(ctx.conn, seen[: args.limit])
    ]
    return {"remarks": remarks, "truncated": len(seen) > args.limit}


async def _visible_remark(
    ctx: PrimitiveContext, user: User, remark_id: uuid.UUID
) -> tuple[GitSpace, dict[str, Any]]:
    """La remarque et sa conversation, si la personne la voit ; sinon `remark_not_found`,
    sans rien révéler (remarque inconnue, privée d'autrui, espace ou domaine non vu).
    Une remarque visible sur un espace où la personne n'a plus le droit « Remarques » :
    `remarks_forbidden`."""
    not_found = PrimitiveError("remark_not_found", remark=str(remark_id))
    spaces = await visible_spaces(ctx.conn, user)
    space_id = await db_remark_space(ctx.conn, remark_id)
    if space_id is None:
        # Purgée : sa trace ne garde que son espace. « Purgée » n'est dit qu'à qui prend
        # part sur cet espace ; la trace n'en dit pas plus (ni auteur, ni visibilité).
        purged_in = await db_purged_remark_space(ctx.conn, remark_id)
        purged_space = next((s for s in spaces if s.id == purged_in), None)
        if purged_space is not None and await _taking_part(ctx.conn, user, [purged_space]):
            raise PrimitiveError(
                "remark_purged",
                remark=str(remark_id),
                space=purged_space.slug,
                hint="The remark was resolved, then deleted after the retention delay.",
            )
        raise not_found
    space = next((s for s in spaces if s.id == space_id), None)
    if space is None:
        raise not_found
    remark = await db_get_remark(ctx.conn, space.id, remark_id, user.id)
    if remark is None:
        raise not_found
    caps = await _capabilities(ctx, user, space.id)
    if REMARKS not in caps:
        raise PrimitiveError(
            "remarks_forbidden",
            space=space.slug,
            hint="The user lacks the 'Remarks' right on this space.",
        )
    if not await SpaceReading(ctx.conn, space.id).sees(user, caps, str(remark["path"])):
        raise not_found
    return space, remark


async def read_remark(ctx: PrimitiveContext, args: RemarkArgs) -> dict[str, Any]:
    space, remark = await _visible_remark(ctx, _holder(ctx), args.remark)
    return {**remark, "space": space.slug}


async def agent_label(ctx: PrimitiveContext) -> str:
    """Le nom de l'agent montré à côté de son message : le compagnon par son nom au
    catalogue, un client OAuth par le nom qu'il s'est donné, sinon sa référence."""
    caller = ctx.caller
    companion = COMPANIONS.get(caller.client_id or "") if caller.kind == "companion" else None
    if companion is not None:
        return companion.label
    if caller.kind == "oauth" and caller.client_id:
        name = await ctx.conn.fetchval(
            "SELECT client_name FROM oauth_clients WHERE client_id = $1", caller.client_id
        )
        if isinstance(name, str) and name.strip():
            return name.strip()[:200]
    return agent_name(ctx)[:200]


async def reply_remark(ctx: PrimitiveContext, args: ReplyRemarkArgs) -> dict[str, Any]:
    # Une clé d'API n'agit pour personne : elle n'écrit jamais au nom de quelqu'un.
    if ctx.user is None:
        raise PrimitiveError("remark_reply_requires_person")
    try:
        text = clean_text(args.text)
    except ApiError as exc:
        raise PrimitiveError(exc.code) from None
    space, _remark = await _visible_remark(ctx, ctx.user, args.remark)
    message = await db_add_message(
        ctx.conn, args.remark, ctx.user, text, agent_label=await agent_label(ctx)
    )
    return {"remark": str(args.remark), "space": space.slug, "message": message}
