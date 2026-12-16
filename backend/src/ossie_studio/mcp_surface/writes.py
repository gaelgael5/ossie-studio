"""Primitives d'écriture : l'agent travaille dans le brouillon de la personne.

Règles (epic « Primitives MCP d'écriture ») :
- réservées à un agent connecté pour une personne : jamais proposées à une clé
  d'API (`person_only` au catalogue), et refusées ici aussi sans personne ;
- toute écriture va dans le brouillon de la personne, par le même service que
  l'écran (`sources/curation_actions.py`) : une seule règle métier ;
- la réponse dit ce qui a été écrit (révision du brouillon, chemins touchés) et
  l'état de l'objet après, lu en vue brouillon (`unpublished`).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.authz.kind_rights import ASSET, CREATE, UPDATE
from ossie_studio.mcp_surface import reads
from ossie_studio.mcp_surface.branch import (
    BranchArgs,
    BranchView,
    ObjectArgs,
    open_branch,
    source_dir,
)
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError, agent_name
from ossie_studio.profiles.kind_guard import kind_refusal
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.sources import curation_actions
from ossie_studio.sources.curation import (
    AssetNotRetainedError,
    AssetOriginMissingError,
    ReviewDecisions,
    is_retained,
    is_schema_file,
)
from ossie_studio.sources.curation_actions import (
    CurationTarget,
    UnknownFieldsError,
    WriteResult,
    domain_changes,
)
from ossie_studio.sources.pending import db_pending_sources
from ossie_studio.spaces.workdir import WorkdirError

# --- Arguments --------------------------------------------------------------------------


class SourceWriteArgs(BranchArgs):
    source: str = Field(description="Source slug (list_documents, document type 'source').")


class ObjectWriteArgs(SourceWriteArgs):
    path: str = Field(description="Schema file name, e.g. 'customer.schema.yaml' (from the lists).")


class RetainArgs(ObjectWriteArgs):
    fields: list[str] | None = Field(
        default=None, description="Fields to retain; omit to retain the whole object."
    )


class EnrichValues(BaseModel):
    """Seules les clés données changent ; une valeur vide retire la clé."""

    model_config = ConfigDict(extra="forbid")
    business_name: str | None = None
    description: str | None = None
    concept: str | None = None
    tags: list[str] | None = None


class EnrichArgs(ObjectWriteArgs):
    object: EnrichValues | None = Field(
        default=None, description="Enrichment of the object itself."
    )
    fields: dict[str, EnrichValues] = Field(
        default_factory=dict, description="Enrichment per field name."
    )


class ReviewFieldRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    name: str


class ApplyReviewArgs(SourceWriteArgs):
    head_sha: str = Field(description="head_sha returned by get_review.")
    apply_fields: list[ReviewFieldRef] = Field(
        default_factory=list, description="Changed retained fields to refresh from the raw."
    )
    take_fields: list[ReviewFieldRef] = Field(
        default_factory=list, description="Appeared fields to add to the asset."
    )
    remove_fields: list[ReviewFieldRef] = Field(
        default_factory=list, description="Disappeared fields to remove from the asset."
    )
    remove_objects: list[str] = Field(
        default_factory=list, description="Assets whose raw object disappeared, to remove."
    )
    retain_objects: list[str] = Field(
        default_factory=list, description="New raw objects to retain as assets."
    )


class RefreshArgs(SourceWriteArgs):
    paths: list[str] | None = Field(
        default=None, description="Assets to refresh; omit to refresh all retained assets."
    )


# --- Mécanique commune ---------------------------------------------------------------------


async def open_for_write(ctx: PrimitiveContext, args: BranchArgs) -> tuple[BranchView, Any]:
    """Branche ouverte en vue brouillon, et la personne pour qui écrire.

    Deuxième barrière derrière le catalogue : sans personne (clé d'API), refus."""
    if ctx.user is None:
        raise PrimitiveError("draft_requires_person")
    return await open_branch(ctx, args, write=True), ctx.user


def write_target(ctx: PrimitiveContext, bv: BranchView, author: str) -> CurationTarget:
    return CurationTarget(
        bv.workdir,
        bv.space,
        bv.branch.git_ref,
        bv.username,
        bv.token,
        author,
        via=f"via l'agent {agent_name(ctx)}",
        strict=True,
    )


async def _source_ready(ctx: PrimitiveContext, bv: BranchView, slug: str) -> None:
    """La source est dans la vue, ou en attente de publication pour la personne (déclarée
    dans le brouillon d'une autre personne sur la branche) : l'agent garde la règle de
    l'écran (décision de Gael du 11/12/2026, ticket 15183a72)."""
    directory = source_dir(slug)
    if await bv.read(lambda root: (root / directory).is_dir()):
        return
    user_id = ctx.user.id if ctx.user is not None else None
    if slug not in await db_pending_sources(ctx.conn, bv.space.id, bv.branch.id, user_id):
        raise PrimitiveError("source_not_found", source=slug)


def _check_path(path: str) -> None:
    if not is_schema_file(path):
        raise PrimitiveError("curation_path_invalid", path=path)


async def _write(action: Callable[[], Awaitable[WriteResult]]) -> WriteResult:
    """Exécute le geste ; traduit ses refus en refus nommés pour l'agent."""
    try:
        return await action()
    except UnknownFieldsError as exc:
        raise PrimitiveError("field_not_found", fields=exc.fields) from None
    except AssetOriginMissingError as exc:
        raise PrimitiveError("asset_origin_missing", path=exc.path) from None
    except AssetNotRetainedError as exc:
        raise PrimitiveError("asset_not_retained", path=exc.path) from None
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None


def written_payload(result: WriteResult) -> dict[str, Any]:
    return {
        "view": "draft",
        "changed": result.revision is not None,
        "revision": result.revision,
        # Les fichiers de domaine que le suivi des assets a touchés en font partie
        # (ticket f4cf2f77) : la liste reste exacte.
        "changed_paths": [*result.paths, *result.domain_paths],
        **domain_changes(result),
    }


async def _asset_after(ctx: PrimitiveContext, args: ObjectWriteArgs) -> dict[str, Any] | None:
    """L'asset tel qu'il est après l'écriture (vue brouillon), None s'il n'existe plus."""
    try:
        return await reads.read_asset(
            ctx,
            ObjectArgs(
                space=args.space,
                branch=args.branch,
                view="draft",
                source=args.source,
                path=args.path,
            ).aimed_at(args.target),
        )
    except PrimitiveError as exc:
        if exc.code == "asset_not_retained":
            return None
        raise


# --- Curation -------------------------------------------------------------------------------


async def retain_asset(ctx: PrimitiveContext, args: RetainArgs) -> dict[str, Any]:
    _check_path(args.path)
    bv, user = await open_for_write(ctx, args)
    await _source_ready(ctx, bv, args.source)
    await _require_retain_action(ctx, bv, user, args)
    target = write_target(ctx, bv, user.email)
    result = await _write(
        lambda: curation_actions.retain(target, args.source, args.path, args.fields)
    )
    return {**written_payload(result), "asset": await _asset_after(ctx, args)}


async def _require_retain_action(
    ctx: PrimitiveContext, bv: BranchView, user: Any, args: RetainArgs
) -> None:
    """La règle de la route de l'écran (`api/curation.py`, ticket 7c2b2a5e) : retenir un
    objet pas encore retenu crée l'asset (« créer »), retenir un asset déjà retenu le
    modifie (« modifier »). Le catalogue n'a ouvert la primitive que sur l'une des deux ;
    l'action exacte se décide ici, sur la vue brouillon où l'écriture aura lieu, avant
    d'écrire."""
    retained = await bv.read(lambda root: is_retained(root, args.source, args.path))
    action = UPDATE if retained else CREATE
    rights = await load_kind_rights(ctx.conn, user, bv.space.id)
    if not rights.allows(ASSET, action):
        # Même code que l'écran (`kind_forbidden` quand un profil règle les assets, sinon
        # `forbidden`), avec le genre et l'action pour que l'agent sache quoi demander.
        refused = kind_refusal(rights, ASSET, action)
        raise PrimitiveError(
            refused.code,
            kind=ASSET,
            action=action,
            message=(
                f"Le profil de la personne ne permet pas l'action « {action} » sur « {ASSET} » "
                "(asset déjà retenu : « update », sinon « create »), à l'écran non plus."
            ),
        )


async def remove_asset(ctx: PrimitiveContext, args: ObjectWriteArgs) -> dict[str, Any]:
    _check_path(args.path)
    bv, user = await open_for_write(ctx, args)
    await _source_ready(ctx, bv, args.source)
    target = write_target(ctx, bv, user.email)
    result = await _write(lambda: curation_actions.remove(target, args.source, args.path))
    return {**written_payload(result), "asset": await _asset_after(ctx, args)}


async def enrich_asset(ctx: PrimitiveContext, args: EnrichArgs) -> dict[str, Any]:
    _check_path(args.path)
    bv, user = await open_for_write(ctx, args)
    await _source_ready(ctx, bv, args.source)
    target = write_target(ctx, bv, user.email)
    object_values = args.object.model_dump(exclude_unset=True) if args.object else None
    field_values = {name: v.model_dump(exclude_unset=True) for name, v in args.fields.items()}
    result = await _write(
        lambda: curation_actions.enrich(target, args.source, args.path, object_values, field_values)
    )
    return {**written_payload(result), "asset": await _asset_after(ctx, args)}


async def refresh_assets(ctx: PrimitiveContext, args: RefreshArgs) -> dict[str, Any]:
    for path in args.paths or []:
        _check_path(path)
    bv, user = await open_for_write(ctx, args)
    await _source_ready(ctx, bv, args.source)
    target = write_target(ctx, bv, user.email)
    result = await _write(lambda: curation_actions.refresh(target, args.source, args.paths))
    return {**written_payload(result), "refreshed": [p.rsplit("/", 1)[-1] for p in result.paths]}


# --- Règles de tri et revue -------------------------------------------------------------------

_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")


def _group(refs: list[ReviewFieldRef]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for ref in refs:
        grouped.setdefault(ref.path, []).append(ref.name)
    return grouped


async def apply_review(ctx: PrimitiveContext, args: ApplyReviewArgs) -> dict[str, Any]:
    if not _SHA_RE.match(args.head_sha):
        raise PrimitiveError("invalid_arguments", fields=["head_sha"])
    refs = [*args.apply_fields, *args.take_fields, *args.remove_fields]
    for path in (*(r.path for r in refs), *args.remove_objects, *args.retain_objects):
        _check_path(path)
    bv, user = await open_for_write(ctx, args)
    await _source_ready(ctx, bv, args.source)
    decisions = ReviewDecisions(
        apply_fields=_group(args.apply_fields),
        take_fields=_group(args.take_fields),
        remove_fields=_group(args.remove_fields),
        remove_objects=list(dict.fromkeys(args.remove_objects)),
        retain_objects=list(dict.fromkeys(args.retain_objects)),
    )
    # La revue que l'agent a lue (même calcul que get_review et que l'écran :
    # `curation_actions.read_review`, raw en base, ticket 8e38a05e) : ses décisions
    # doivent toutes y correspondre, sinon rien n'est écrit. L'application lit les
    # mêmes objets raw en base (`CurationTarget.raw_schemas`).
    head_sha, review = await reads.compute_review(bv, args.source)
    if head_sha != args.head_sha:
        raise PrimitiveError("review_stale")
    invalid = curation_actions.invalid_review_decisions(review, decisions)
    if invalid:
        raise PrimitiveError("review_decision_invalid", decisions=invalid)
    target = write_target(ctx, bv, user.email)
    result = await _write(
        lambda: curation_actions.apply_review(target, args.source, args.head_sha, decisions)
    )
    after_head, after = await reads.compute_review(bv, args.source)
    after_review = reads.review_payload(after_head, after)
    return {**written_payload(result), "review": after_review}
