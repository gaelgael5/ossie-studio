"""Primitives des sources : déclarer, modifier, supprimer, collecter, contrats.

Elles appellent le service des sources commun à l'écran et à l'agent
(`sources/source_actions.py`, ticket 1920df67) : une seule règle métier, une
validation à un seul endroit. Ses refus (`SourceError`) deviennent des refus nommés
pour l'agent, avec les mêmes codes et les mêmes détails que l'écran.

Comme toute écriture : réservées à un agent connecté pour une personne, dans le
brouillon de la personne.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from pydantic import Field

from ossie_studio.contrats.source_owner_sync import (
    apply_source_owner,
    owner_resolver,
    source_contracts,
)
from ossie_studio.drafts.store import db_get_draft, db_list_objects
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.branch import (
    BranchArgs,
    BranchView,
    branch_of,
    open_branch,
    source_dir,
)
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.writes import SourceWriteArgs, open_for_write
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources import source_actions as actions
from ossie_studio.sources.connection_use import check_may_modify, record_access_print
from ossie_studio.sources.jobs import FAILED, CollectJobs
from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.sources.service import (
    SourceEntry,
    SourceExistsError,
    SourceNotFoundError,
    declare_source,
    delete_source,
    update_source,
)
from ossie_studio.sources.source_error import SourceError
from ossie_studio.spaces.workdir import WorkdirError

# L'appel attend la collecte ce temps-là au plus ; au-delà, il rend l'état et
# l'agent suit avec get_collect_status (la collecte continue en tâche de fond).
COLLECT_WAIT_SECONDS = 10.0

_ABSENT = object()


# --- Arguments --------------------------------------------------------------------------

# Ticket 02db8d37 : « l'outil d'écriture d'une source accepte la règle ».
_NAMING_HELP = (
    "Optional naming rule of exposed contracts: {template, remove_words, key_template}. The "
    "template mixes fixed text and variables {titre} (contract title or class name), "
    "{fichier} (collected file name), {dossier:n} (n-th folder from the end of the origin "
    "path, 1 = the folder holding the file), {source} (source label); remove_words are whole "
    "words dropped from the variables, case ignored; key_template (optional, same variables "
    "and removed words) gives the contract key, otherwise taken from the name. Each field is "
    "optional, one is enough: without template, the name is the proposal made without a "
    "rule, remove_words dropped from it (e.g. {remove_words: [Controller]} alone). Or "
    "{preset: <slug>} alone: use a naming preset of the space (list_contract_naming_presets), "
    "which then names the contracts of every source that uses it."
)

# Ticket 83d5fc46 : « l'outil qui écrit une source accepte le propriétaire ».
_OWNER_HELP = (
    "Optional owner of the source: 'type/KEY' of a cartography object of a type checked "
    "'source owner' (x-source-owner). Exposing a contract of the source (expose_contract) "
    "gives it this owner. Choosing one requires reading the cartography."
)

# Gael, 19/12/2026 : « associer un domaine […] dans l'exposition tu le remplis par défaut ».
_DOMAIN_HELP = (
    "Optional contract domain of the source: slug of a domain of the Contracts space. "
    "Exposing a contract of the source (expose_contract) without a domain creates it there."
)


class DeclareSourceArgs(BranchArgs):
    slug: str = Field(description="Slug of the new source (lowercase, digits, single hyphens).")
    label: str
    type: str = Field(description="'git' or a database engine.")
    connection: str = Field(default="", description="Connection slug (forge or database).")
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description="Type-specific parameters, as in the manifest (document type 'source').",
    )
    contract_naming: dict[str, Any] | None = Field(default=None, description=_NAMING_HELP)
    owner: str = Field(default="", description=_OWNER_HELP)
    contract_domain: str = Field(default="", description=_DOMAIN_HELP)


class UpdateSourceArgs(SourceWriteArgs):
    label: str
    connection: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    contract_naming: dict[str, Any] | None = Field(
        default=None,
        description=f"{_NAMING_HELP} Omitted: the rule is kept; all fields empty (e.g. "
        "{template: ''}) removes it.",
    )
    owner: str | None = Field(
        default=None, description=f"{_OWNER_HELP} Omitted: kept; empty: removed."
    )
    contract_domain: str | None = Field(
        default=None, description=f"{_DOMAIN_HELP} Omitted: kept; empty: removed."
    )
    # Ticket a7e882d1 : l'écran propose de reporter le nouveau propriétaire sur les contrats
    # exposés depuis la source. L'agent peut le demander, jamais par défaut : il ne voit pas la
    # liste avant d'écrire, et un propriétaire posé à la main n'est pas à écraser sans le dire.
    update_contracts_owner: bool = Field(
        default=False,
        description=(
            "When the owner changes: also give the new owner (or none) to the contracts that "
            "have a version exposed from this source and whose owner is the previous owner of "
            "the source or empty; a contract with another owner keeps it. Requires the "
            "contracts write right. Default: contracts keep their owner."
        ),
    )


class CollectSourceArgs(SourceWriteArgs):
    force: bool = Field(default=False, description="Collect even if nothing changed.")


# --- Outils ---------------------------------------------------------------------------------


def _refusal(exc: ApiError | SourceError) -> PrimitiveError:
    """Refus du service des sources (ou de l'espace) → refus nommé pour l'agent (même
    code, mêmes détails que l'écran)."""
    return PrimitiveError(exc.code, **exc.args_dict)


async def _snapshot(ctx: PrimitiveContext, user: User, bv: BranchView) -> dict[str, object]:
    """Objets du brouillon de la personne (chemin → contenu), pour dire ce qui a changé."""
    draft = await db_get_draft(ctx.conn, user.id, bv.branch.id)
    if draft is None or draft.space_id != bv.space.id:
        return {}
    return {o.path: o.content for o in await db_list_objects(ctx.conn, draft.id)}


async def _reads_cartographie(ctx: PrimitiveContext, user: User, bv: BranchView) -> bool:
    """La personne lit la cartographie de l'espace : sinon, comme à l'écran, le propriétaire
    d'une source ou d'un contrat exposé ne peut être que gardé ou retiré (ticket 83d5fc46)."""
    return "cartographie:read" in await load_capabilities(ctx.conn, user, bv.space.id)


def _changed(before: dict[str, object], after: dict[str, object]) -> list[str]:
    return sorted(
        p for p in set(before) | set(after) if before.get(p, _ABSENT) != after.get(p, _ABSENT)
    )


# --- Déclarer, modifier, supprimer ------------------------------------------------------------


async def declare_source_primitive(
    ctx: PrimitiveContext, args: DeclareSourceArgs
) -> dict[str, Any]:
    bv, user = await open_for_write(ctx, args)
    before = await _snapshot(ctx, user, bv)
    try:
        manifest, connection = await actions.prepare_manifest(
            ctx.conn,
            ctx.state.crypto,
            ctx.state.http_client_factory,
            user=user,
            space_id=bv.space.id,
            slug=args.slug.strip(),
            label=args.label,
            source_type=args.type,
            connection=args.connection,
            parameters=args.parameters,
            contract_naming=args.contract_naming,
            owner=args.owner,
            contract_domain=args.contract_domain,
        )
        # La règle de l'écran (décision de Gael, ticket e59f8a26) : une source déjà
        # collectée dans l'espace ne se déclare pas sous le même nom avec d'autres réglages.
        await actions.check_declaration_matches_collected(
            ctx.conn,
            bv.workdir,
            bv.space,
            bv.branch.git_ref,
            bv.username,
            bv.token,
            manifest,
        )
        await declare_source(
            bv.workdir,
            bv.space,
            bv.branch.git_ref,
            bv.username,
            bv.token,
            user.email,
            user.email,
            manifest,
            reads_cartographie=await _reads_cartographie(ctx, user, bv),
        )
        # Enregistrée par Ossie, par une personne autorisée : l'empreinte (ticket 7ed258bb).
        await record_access_print(ctx.conn, user, bv.space.id, bv.branch.id, manifest)
    except (ApiError, SourceError) as exc:
        raise _refusal(exc) from None
    except SourceExistsError:
        raise PrimitiveError("source_slug_taken", slug=args.slug.strip()) from None
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    return {
        "view": "draft",
        "changed_paths": _changed(before, await _snapshot(ctx, user, bv)),
        "source": actions.entry_payload(SourceEntry(manifest.slug, manifest, None), connection),
    }


async def update_source_primitive(ctx: PrimitiveContext, args: UpdateSourceArgs) -> dict[str, Any]:
    bv, user = await open_for_write(ctx, args)
    before = await _snapshot(ctx, user, bv)
    try:
        existing = await actions.existing_manifest(
            ctx.conn, ctx.state.crypto, bv.workdir, bv.space.id, bv.branch.git_ref, args.source
        )
        # Même règle que l'écran (ticket 7ed258bb) : la connexion personnelle d'une autre
        # personne, seuls les administrateurs modifient la source.
        await check_may_modify(ctx.conn, user, bv.space.id, existing)
        manifest, connection = await actions.prepare_manifest(
            ctx.conn,
            ctx.state.crypto,
            ctx.state.http_client_factory,
            user=user,
            kept=existing.connection,
            space_id=bv.space.id,
            slug=args.source,
            label=args.label,
            source_type=existing.type,
            connection=args.connection,
            parameters=args.parameters,
            # Les règles de tri se gèrent à part : une modification les préserve.
            triage=existing.triage,
            contract_naming=(
                existing.contract_naming if args.contract_naming is None else args.contract_naming
            ),
            owner=existing.owner if args.owner is None else args.owner,
            contract_domain=(
                existing.contract_domain if args.contract_domain is None else args.contract_domain
            ),
        )
        await update_source(
            bv.workdir,
            bv.space,
            bv.branch.git_ref,
            bv.username,
            bv.token,
            user.email,
            user.email,
            manifest,
            reads_cartographie=await _reads_cartographie(ctx, user, bv),
        )
        await record_access_print(ctx.conn, user, bv.space.id, bv.branch.id, manifest)
    except (ApiError, SourceError) as exc:
        raise _refusal(exc) from None
    except SourceNotFoundError:
        raise PrimitiveError("source_not_found", source=args.source) from None
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    contracts = None
    if args.update_contracts_owner and manifest.owner != existing.owner:
        contracts = await _update_contracts_owner(
            ctx, user, bv, manifest.slug, existing.owner, manifest.owner
        )
    return {
        "view": "draft",
        "changed_paths": _changed(before, await _snapshot(ctx, user, bv)),
        "source": actions.entry_payload(SourceEntry(manifest.slug, manifest, None), connection),
        **({"contracts_owner": contracts} if contracts is not None else {}),
    }


async def _update_contracts_owner(
    ctx: PrimitiveContext, user: User, bv: BranchView, slug: str, previous: str, owner: str
) -> dict[str, Any]:
    """Les contrats que l'écran cocherait d'office (ticket a7e882d1) reçoivent le nouveau
    propriétaire, contrat par contrat, après la source qui reste écrite. Sans le droit
    d'écrire les contrats, rien ne change et la réponse le dit, comme le message de l'écran."""
    capabilities = await load_capabilities(ctx.conn, user, bv.space.id)
    if "contrats:write" not in capabilities:
        return {"updated": [], "failed": [], "skipped": "forbidden"}
    reads_cartographie = "cartographie:read" in capabilities

    def write(root: Path) -> list[dict[str, object]]:
        listed = source_contracts(root, slug, previous)
        keys = [str(c["key"]) for c in listed if c["checked"]]
        resolve = owner_resolver(root, slug, owner, reads_cartographie=reads_cartographie)
        return apply_source_owner(root, slug, keys, resolve)

    results: list[list[dict[str, object]]] = []
    try:
        await bv.workdir.commit_to_branch(
            bv.space.id,
            bv.branch.git_ref,
            bv.space.repo_url,
            bv.username,
            bv.token,
            user.email,
            user.email,
            f"contrats : propriétaire de la source {slug}",
            lambda root: results.append(write(root)),
            offload=True,
        )
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    done = results[-1] if results else []
    return {
        "updated": [r["key"] for r in done if "error" not in r],
        "failed": [r for r in done if "error" in r],
    }


async def delete_source_primitive(ctx: PrimitiveContext, args: SourceWriteArgs) -> dict[str, Any]:
    if not is_valid_source_slug(args.source):
        raise PrimitiveError("source_not_found", source=args.source)
    bv, user = await open_for_write(ctx, args)
    before = await _snapshot(ctx, user, bv)
    try:
        # Mêmes droits que la modification (ticket 7ed258bb).
        await actions.check_source_modifiable(
            ctx.conn, ctx.state.crypto, bv.workdir, user, bv.space.id, bv.branch.git_ref,
            args.source,
        )  # fmt: skip
        await delete_source(
            bv.workdir,
            bv.space,
            bv.branch.git_ref,
            bv.username,
            bv.token,
            user.email,
            user.email,
            args.source,
        )
        # Même nettoyage que l'écran, par la même fonction (ticket 2c4cb4b8) : le code
        # descendu part tout de suite, l'index de collecte avec le raw (ticket e59f8a26) ;
        # la surveillance aussi pour une source jamais publiée, mais pour une source
        # publiée elle attend la publication de la suppression — elle n'est encore qu'un
        # brouillon personnel.
        await actions.after_source_deleted(
            ctx.conn,
            ctx.state.source_downloader,
            bv.workdir,
            bv.space,
            bv.branch.git_ref,
            bv.username,
            bv.token,
            args.source,
        )
    except SourceError as exc:
        raise _refusal(exc) from None
    except SourceNotFoundError:
        raise PrimitiveError("source_not_found", source=args.source) from None
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    return {"view": "draft", "changed_paths": _changed(before, await _snapshot(ctx, user, bv))}


# --- Collecte --------------------------------------------------------------------------------


def _jobs(ctx: PrimitiveContext) -> CollectJobs:
    jobs: CollectJobs = ctx.state.collect_jobs
    return jobs


def _job_payload(job_payload: dict[str, object], source: str) -> dict[str, Any]:
    return {"view": "draft", "source": source, **job_payload}


async def collect_source(ctx: PrimitiveContext, args: CollectSourceArgs) -> dict[str, Any]:
    directory = source_dir(args.source)
    bv, user = await open_for_write(ctx, args)
    if not await bv.read(lambda root: (root / directory).is_dir()):
        raise PrimitiveError("source_not_found", source=args.source)
    # Même tâche de fond que l'écran, même clé : une collecte lancée par l'agent se voit
    # à l'écran, et inversement ; une collecte en cours n'est pas relancée.
    job = actions.start_collect(
        ctx.state,
        ctx.state.crypto,
        user,
        bv.space.id,
        bv.branch.id,
        bv.branch.git_ref,
        args.source,
        args.force,
    )
    assert job.task is not None
    await asyncio.wait({job.task}, timeout=COLLECT_WAIT_SECONDS)
    if job.state == FAILED and job.error is not None:
        raise PrimitiveError(str(job.error["error"]), **dict(job.error["error_args"]))  # type: ignore[call-overload]
    return _job_payload(job.payload(), args.source)


async def get_collect_status(ctx: PrimitiveContext, args: SourceWriteArgs) -> dict[str, Any]:
    if ctx.user is None:
        raise PrimitiveError("draft_requires_person")
    space, branch, _username, _token = await branch_of(ctx, args.space_id, args.branch_id)
    job = _jobs(ctx).get(actions.job_key(space.id, branch.id, ctx.user, args.source))
    return _job_payload(job.payload() if job is not None else {"state": "idle"}, args.source)


# --- Préréglages de nommage des contrats (ticket 369cfbd2) ------------------------------------


async def list_contract_naming_presets(ctx: PrimitiveContext, args: BranchArgs) -> dict[str, Any]:
    """Les préréglages de l'espace, lus comme l'écran les lit (même fonction) : l'agent
    en désigne un à l'écriture d'une source (`contract_naming: {preset: <slug>}`)."""
    bv = await open_branch(ctx, args)
    return {"view": bv.view, "presets": await bv.read(actions.naming_presets_listing)}
