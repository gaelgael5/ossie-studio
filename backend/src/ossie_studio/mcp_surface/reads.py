"""Primitives de lecture : ce que l'agent peut consulter pour aider la personne.

Une primitive ne vérifie pas les droits de l'appelant : le point de contrôle
(`authz.authorize`) l'a fait avant, espace compris. Elle respecte en revanche
les règles des espaces (espace, branche ou source introuvable, accès au dépôt
perdu…) et les signale par une `PrimitiveError` nommée.

Les lectures d'une branche passent par `branch.open_branch` (vue `draft` ou
`published`, marque `unpublished` de ce qui vient du brouillon).

Raw vit en base, par espace (epic « Raw hors du dépôt de travail », tickets 8e38a05e et
69c297b7) : la curation de l'agent (détail d'un asset, revue) lit l'objet raw en base par
le service de l'écran (`sources/curation_actions.py`), l'asset et les règles de tri dans
la vue lue ; rien n'est lu sous `sources/<source>/raw/` du dépôt.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from ossie_studio.api.publish import publish_readiness
from ossie_studio.drafts.preparation import changed_upstream
from ossie_studio.drafts.settle import reconcile
from ossie_studio.drafts.store import db_get_draft, db_list_objects
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.branch import (
    BranchArgs,
    BranchView,
    ObjectArgs,
    SourceArgs,
    ViewParam,
    branch_of,
    open_branch,
    source_dir,
    visible_spaces,
)
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.models import SpaceBranch, User
from ossie_studio.sources import curation_actions
from ossie_studio.sources.asset_files import extend_name
from ossie_studio.sources.curation import (
    ReviewResult,
    is_schema_file,
    read_enrichment,
    read_object_detail,
    read_tri_rules,
)
from ossie_studio.sources.curation_actions import CurationTarget
from ossie_studio.sources.paths import ASSETS_DIR
from ossie_studio.spaces.branch_service import db_list_branches
from ossie_studio.spaces.workdir import WorkdirError


def person_of(ctx: PrimitiveContext) -> User:
    """Primitives propres au brouillon : il faut une personne (connexion OAuth)."""
    if ctx.user is None:
        raise PrimitiveError("draft_requires_person")
    return ctx.user


def person_workdir(ctx: PrimitiveContext, user: User, branch: SpaceBranch) -> DraftWorkdir:
    return DraftWorkdir(
        ctx.state.workdir_manager,
        ctx.state.draft_views,
        ctx.state.pool,
        user.id,
        branch.id,
        conn=ctx.conn,
    )


def _source_exists(root: Path, directory: str) -> bool:
    return (root / directory).is_dir()


def curation_target(bv: BranchView) -> CurationTarget:
    """La branche lue, pour les lectures du service de la curation (`curation_actions`),
    comme à l'écran : la vue lue (`bv.workdir`, avec ou sans le brouillon) et le raw de
    l'espace en base. Une lecture n'écrit rien : aucun auteur."""
    return CurationTarget(bv.workdir, bv.space, bv.branch.git_ref, bv.username, bv.token, "")


# --- Se repérer -----------------------------------------------------------------------


async def list_spaces(ctx: PrimitiveContext, _args: ViewParam) -> dict[str, Any]:
    # Ceux que voit la personne pour qui l'agent agit, ou qui a émis la clé d'API (ticket
    # M1). Les mêmes que ceux que `space` désigne (branch.find_space).
    spaces = await visible_spaces(ctx.conn, ctx.rights_user)
    out: list[dict[str, Any]] = []
    for space in spaces:
        branches = await db_list_branches(ctx.conn, space.id)
        out.append(
            {
                "id": str(space.id),
                "name": space.name,
                "slug": space.slug,
                # La branche de base d'abord (kind `base`) : celle qu'on prend sans `branch`.
                "branches": [{"name": b.git_ref, "kind": b.kind} for b in branches],
            }
        )
    return {"spaces": out}


async def list_versions(ctx: PrimitiveContext, args: BranchArgs) -> dict[str, Any]:
    space, branch, username, token = await branch_of(ctx, args.space_id, args.branch_id)
    try:
        versions = await ctx.state.workdir_manager.list_versions(
            space.id, branch.git_ref, space.repo_url, username, token
        )
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    return {"versions": [asdict(v) for v in versions]}


# --- Le brouillon de la personne ------------------------------------------------------


async def get_my_draft(ctx: PrimitiveContext, args: BranchArgs) -> dict[str, Any]:
    user = person_of(ctx)
    space, branch, username, token = await branch_of(ctx, args.space_id, args.branch_id)
    draft = await db_get_draft(ctx.conn, user.id, branch.id)
    if draft is None or draft.space_id != space.id:
        return {"count": 0, "objects": []}
    objects = await db_list_objects(ctx.conn, draft.id)
    try:
        current = await person_workdir(ctx, user, branch).published_blobs(
            space.id, branch.git_ref, space.repo_url, username, token, [o.path for o in objects]
        )
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    return {
        "count": len(objects),
        "revision": draft.revision,
        "objects": [
            {
                "path": o.path,
                "state": o.state,
                "changed_upstream": changed_upstream(o, current.get(o.path)),
            }
            for o in objects
        ],
    }


async def get_publish_readiness(ctx: PrimitiveContext, args: BranchArgs) -> dict[str, Any]:
    user = person_of(ctx)
    space, branch, _username, _token = await branch_of(ctx, args.space_id, args.branch_id)
    try:
        # Une PR fusionnée ou fermée sur la forge est réglée d'abord (ticket e1825225).
        await reconcile(ctx.state, ctx.conn, ctx.state.crypto, space.id, branch.id, user)
        ready = await publish_readiness(
            ctx.conn,
            ctx.state.crypto,
            person_workdir(ctx, user, branch),
            user,
            space.id,
            branch.id,
            # Clichés à resynchroniser (ticket 417b9411) : l'agent lit la même chose que la page.
            snapshots=getattr(ctx.state, "snapshots", None),
        )
    except ApiError as exc:
        raise PrimitiveError(exc.code) from None
    return ready.payload()


# --- Sources et schémas bruts ---------------------------------------------------------


# --- Assets (curation) ----------------------------------------------------------------


def _asset_unpublished(bv: BranchView, directory: str, path: str) -> bool:
    """Un asset est non publié si son schéma **ou** son `.extend.yaml` (travail
    humain, ticket 7a284e55) l'est."""
    base = f"{directory}/{ASSETS_DIR}"
    return bv.unpublished(f"{base}/{path}") or bv.unpublished(f"{base}/{extend_name(path)}")


def _enrichment(scope: Any) -> dict[str, Any]:
    out = {
        "business_name": scope.business_name,
        "description": scope.description,
        "concept": scope.concept,
        "tags": scope.tags,
    }
    # Lien déclaré vers une propriété de référentiel (ticket 8269c642).
    if scope.referentiel:
        out["referentiel"] = scope.referentiel
    return out


async def read_asset(ctx: PrimitiveContext, args: ObjectArgs) -> dict[str, Any]:
    """Plus au catalogue (remplacée par `read_schema`, ticket 06ef8679) : gardée
    pour rendre l'état d'un asset après une écriture (`writes._asset_after`)."""
    if not is_schema_file(args.path):
        raise PrimitiveError("asset_not_retained", path=args.path)
    bv = await open_branch(ctx, args)
    return await asset_payload(bv, args.source, args.path)


async def asset_payload(bv: BranchView, source: str, path: str) -> dict[str, Any]:
    """Ce qu'on sait d'un asset : enrichissement métier de l'objet et de ses
    champs, statut (orphelin, non publié). `path` : nom du schéma sous `assets/`.

    Comme le détail d'un objet à l'écran Curation (ticket 8e38a05e) : les champs de
    l'objet raw viennent du raw de l'espace en base (`CurationTarget.raw_schemas`),
    l'asset et les règles de tri de la vue lue. **Orphelin** : aucun objet raw lisible
    de ce nom en base pour la source — ce que disent aussi la liste des assets
    (`list_documents`, type `schema_asset`) et l'écran."""
    directory = source_dir(source)
    if not is_schema_file(path):
        raise PrimitiveError("asset_not_retained", path=path)
    # Lu avant la vue : la connexion n'est pas tenue pendant la lecture de la vue.
    raw = (await curation_target(bv).raw_schemas(source, [path])).get(path)

    def read(root: Path) -> Any:
        if not _source_exists(root, directory):
            return None
        rules = read_tri_rules(root, source)
        return (
            read_object_detail(root, source, path, raw, rules),
            read_enrichment(root, source, path),
        )

    found = await bv.read(read)
    if found is None:
        raise PrimitiveError("source_not_found", source=source)
    detail, enrichment = found
    if enrichment is None:
        raise PrimitiveError("asset_not_retained", path=path)
    by_name = {f.name: f for f in enrichment.fields}
    if detail is not None:
        fields = [
            {
                "name": f.name,
                "type": f.type,
                "retained": f.retained,
                "ref": f.ref,
                "missing": f.missing,
                **(_enrichment(by_name[f.name]) if f.name in by_name else {}),
            }
            for f in detail.fields
        ]
    else:  # orphelin : le brut a disparu, l'asset reste
        fields = [{"name": f.name, "retained": True, **_enrichment(f)} for f in enrichment.fields]
    return {
        "view": bv.view,
        "source": source,
        "path": path,
        "title": enrichment.title,
        "orphan": detail is None,
        "unpublished": _asset_unpublished(bv, directory, path),
        "object": _enrichment(enrichment.object),
        "fields": fields,
    }


async def compute_review(bv: BranchView, slug: str) -> tuple[str, ReviewResult]:
    """(tête publiée, revue) d'une source : la revue de l'écran Curation, par le même
    calcul (`curation_actions.read_review`, ticket 8e38a05e). Le brut vient du raw de
    l'espace en base : la collecte d'avant comparée à la dernière ; les assets et les
    règles de tri, de la vue lue. La tête publiée n'est plus la base de la comparaison :
    elle garde l'application des décisions (`review_stale`). Partagé par la lecture
    `get_review` et l'écriture `apply_review` : l'agent lit, valide et applique la revue
    que l'écran montre."""
    source_dir(slug)
    try:
        return await curation_actions.read_review(curation_target(bv), slug)
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None


def review_payload(head_sha: str, review: ReviewResult) -> dict[str, Any]:
    # `base_sha` et `up_to_date` (point de reprise) ont disparu du contrat. `head_sha` :
    # la tête publiée, à rendre à `apply_review` (garde `review_stale`) ; la base de la
    # comparaison est la collecte d'avant, en base.
    return {
        "head_sha": head_sha,
        "objects": [asdict(o) for o in review.objects],
    }


async def get_review(ctx: PrimitiveContext, args: SourceArgs) -> dict[str, Any]:
    bv = await open_branch(ctx, args)
    # Raw est par espace, mais une vue ne voit que le raw des sources qu'elle déclare
    # (ticket 69c297b7) : une source absente de la vue n'a pas de revue.
    directory = source_dir(args.source)
    if not await bv.read(lambda root: _source_exists(root, directory)):
        raise PrimitiveError("source_not_found", source=args.source)
    head_sha, review = await compute_review(bv, args.source)
    return {"view": bv.view, "source": args.source, **review_payload(head_sha, review)}
