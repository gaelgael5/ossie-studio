"""La file des publications en attente et le traitement de la première (epic
« Publication par branche personnelle et pull requests », ticket 64a91c1c).

Décisions de Gael (28 novembre 2026) : « une fois qu'il a appuyé sur le bouton shelve,
sur le dessous on voit les PR qui sont en attente. En cliquant sur les PR, il les traite
(impérativement dans l'ordre) » ; « le relecteur descend la PR dans un worktree
temporaire, voit les modifications, peut les éditer (commits sur la branche), accepte,
puis fusionne sur la base. La règle d'or est vérifiée avant la fusion. »

Le relecteur traite **dans sa propre vue** : il a mis ses modifications de côté, son
brouillon est libre ; la branche de la publication y est chargée (descendue dans un
espace de travail temporaire, fermé aussitôt). Sa vue est alors exactement « base +
branche » : la règle d'or est la validation ordinaire de sa vue (même affichage que la
page de publication), « Éditer » ouvre l'éditeur du type de document sur sa vue, et un
objet que la base a changé entre-temps passe par la fenêtre de fusion existante. Ses
corrections sont commitées sur la branche de la publication, sous son identité et avec
son jeton ; accepter fusionne par la forge (ses protections s'appliquent) ; refuser
ferme la PR et rend le contenu au brouillon de l'auteur.

Une seule personne traite à la fois : un bail renouvelé par la page, qui expire sans
activité (`review_store.REVIEW_LEASE_SECONDS`).

Les fiches des producteurs de contenu (epic bc81f597, décisions de Gael du 11 décembre
2026) : les corrections commitées recalculent les fiches de la branche, et « Accepter et
fusionner » fusionne d'abord la base dans la branche puis recalcule ses fiches, pour que
deux publications en file qui touchent la même fiche ne se contredisent pas sur la
forge (`branch_fiches`)."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import structlog

from ossie_studio.api.cartographie_gabarits import object_linker
from ossie_studio.api.publish import _open_or_adopt_pr
from ossie_studio.cartographie.fiches import Linker
from ossie_studio.cartographie.production import FicheFailed
from ossie_studio.credentials.service import resolve_personal_token
from ossie_studio.crypto import CryptoService
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.branch_fiches import fiche_failed_error, merge_base, produce_fiches
from ossie_studio.drafts.preparation import (
    draft_state,
    ensure_validated,
    merge_context,
    pending_merges,
)
from ossie_studio.drafts.publications import (
    CLOSED,
    OUTCOME_PR,
    OUTCOME_READY,
    Publication,
    db_file_counts,
    db_get_publication,
    db_pending_for_user,
    db_pending_queue,
    db_set_pull_request,
)
from ossie_studio.drafts.review_store import (
    Review,
    db_claim,
    db_delete_review,
    db_get_review,
    db_review_of,
    db_reviews,
    db_save_corrected,
    db_save_loaded,
    db_touch,
)
from ossie_studio.drafts.settle import (
    BranchAccess,
    _delete_personal_branch,
    _forge_error,
    _passes,
    _workdir,
    branch_access,
    end_review,
    reconcile,
    settle_merged_or_defer,
    settle_returned,
)
from ossie_studio.drafts.shelf import blob_of
from ossie_studio.drafts.store import (
    Draft,
    DraftObject,
    db_get_draft,
    db_get_draft_with_objects,
    db_list_objects,
)
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import PR_MERGED, ForgeError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.snapshots.store import SnapshotStore
from ossie_studio.snapshots.sync import STALE, draft_sync
from ossie_studio.spaces.gitcli import git_argv, run_git
from ossie_studio.spaces.service import db_get_space
from ossie_studio.spaces.views import DraftState, ViewContext
from ossie_studio.spaces.workdir import _COMMIT_PREFIX, PublishObject, WorkdirError
from ossie_studio.spaces.worktrees import TempWorkspace

log = structlog.get_logger(__name__)


# --- Lire la branche d'une publication ----------------------------------------------------


async def _git_bytes(cwd: Path, env: dict[str, str], *args: str) -> bytes | None:
    proc = await asyncio.create_subprocess_exec(
        *git_argv(*args),
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, _ = await proc.communicate()
    return out if proc.returncode == 0 else None


async def _rev(ws: TempWorkspace, rev: str) -> str | None:
    code, out, _ = await run_git(["rev-parse", "--verify", "-q", rev], ws.path, ws.env)
    return out.strip() if code == 0 and out.strip() else None


async def _branch_changes(ws: TempWorkspace) -> tuple[str, list[DraftObject]]:
    """Ce que la branche ouverte dans `ws` change depuis son point de départ sur la
    base : (tête, objets avec leur base de départ et leur contenu sur la branche)."""
    base_ref = f"refs/remotes/origin/{ws.base}"
    code, mb, _ = await run_git(["merge-base", "HEAD", base_ref], ws.path, ws.env)
    if code != 0 or not mb.strip():
        raise ApiError("review_branch_missing", status_code=409)
    start = mb.strip()
    code, out, _ = await run_git(
        ["diff", "--name-status", "-z", "--no-renames", start, "HEAD"], ws.path, ws.env
    )
    if code != 0:
        raise WorkdirError("git_failed")
    parts = [p for p in out.split("\0") if p]
    objects: list[DraftObject] = []
    for status, path in zip(parts[0::2], parts[1::2], strict=False):
        content = None
        if not status.startswith("D"):
            content = await _git_bytes(ws.path, ws.env, "cat-file", "blob", f"HEAD:{path}")
        base = None if status.startswith("A") else await _rev(ws, f"{start}:{path}")
        objects.append(DraftObject(path, base, content))
    head = await _rev(ws, "HEAD") or ""
    return head, objects


# --- La file -----------------------------------------------------------------------------


async def _blocked(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, branch_id: uuid.UUID
) -> list[str]:
    """Ce qui empêche la personne de traiter une publication (hors verrou)."""
    reasons: list[str] = []
    if "spaces:pr_merge" not in await load_capabilities(conn, user, space_id):
        reasons.append("no_merge_right")
    if await db_pending_for_user(conn, branch_id, user.id) is not None:
        reasons.append("own_pending")
    if await db_review_of(conn, user.id, branch_id) is None:
        # Un brouillon sans objet n'a rien à mettre de côté (ticket a89957b6).
        draft = await db_get_draft_with_objects(conn, user.id, branch_id)
        if draft is not None and draft.space_id == space_id:
            reasons.append("draft_not_empty")
    return reasons


def _item(
    position: int,
    publication: Publication,
    author: str,
    files: int,
    review: Review | None,
    processable: bool,
) -> dict[str, object]:
    return {
        **publication.payload(),
        "position": position,
        "author": author,
        "files": files,
        "reviewer": review.reviewer_name if review is not None and review.fresh else None,
        "processable": processable,
    }


async def queue_payload(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """La file de la base, dans l'ordre d'arrivée, visible par tous ; seule la première
    est traitable, par qui a le droit de fusion et a mis ses modifications de côté."""
    await reconcile(state, conn, crypto, space_id, branch_id, user)
    access = await branch_access(conn, crypto, space_id, branch_id)
    queue = await db_pending_queue(conn, branch_id)
    ids = [p.id for p in queue]
    counts = await db_file_counts(conn, ids)
    reviews = await db_reviews(conn, ids)
    authors = {
        r["id"]: r["name"]
        for r in await conn.fetch(
            "SELECT id, coalesce(nullif(display_name, ''), email) AS name FROM users "
            "WHERE id = ANY($1::uuid[])",
            [p.user_id for p in queue],
        )
    }
    blocked = await _blocked(conn, user, space_id, branch_id)
    first_review = reviews.get(queue[0].id) if queue else None
    if first_review is not None and first_review.fresh and first_review.reviewer_id != user.id:
        blocked.append("review_in_progress")
    items = [
        _item(
            index + 1,
            publication,
            authors.get(publication.user_id, ""),
            counts.get(publication.id, 0),
            reviews.get(publication.id),
            index == 0 and not blocked,
        )
        for index, publication in enumerate(queue)
    ]
    mine = await db_review_of(conn, user.id, branch_id)
    review = None
    if mine is not None:
        publication = next(p for p in queue if p.id == mine.publication_id)
        review = await review_payload(
            conn, crypto, workdir, user, mine, publication, space_id,
            snapshots=getattr(state, "snapshots", None),
        )  # fmt: skip
        review["publication"] = items[queue.index(publication)]
    return {
        "base": access.slug,
        "items": items,
        "review_blocked": blocked,
        "review": review,
    }


# « Pas de brouillon relevé » : les corrections se lisent sans comparaison (« Enregistrer
# les corrections »). Distinct de None, qui veut dire « relevé : aucun brouillon ».
_UNCHECKED: Any = object()


async def _corrections(
    conn: asyncpg.Connection,
    review: Review,
    user: User,
    branch_id: uuid.UUID,
    verified: Draft | None = _UNCHECKED,
) -> tuple[list[DraftObject], set[str]]:
    """(objets du brouillon de traitement, chemins corrigés depuis le chargement).

    Ticket 74096333 : `verified` est le brouillon de traitement relevé avant la
    vérification de la règle d'or (« Accepter et fusionner ») ; s'il a changé depuis
    (identifiant ou révision), une écriture non vérifiée partirait : arrêt nommé
    `publish_not_ready` (raison `draft_changed`), comme « Publier » depuis db72c656."""
    if verified is _UNCHECKED:
        draft = await db_get_draft(conn, user.id, branch_id)
        objects = await db_list_objects(conn, draft.id) if draft is not None else []
    else:
        # Révision et objets dans un même instantané (raison de `_objects_as_verified`).
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            draft = await db_get_draft(conn, user.id, branch_id)
            objects = await db_list_objects(conn, draft.id) if draft is not None else []
        if _identity(draft) != _identity(verified):
            raise ApiError("publish_not_ready", status_code=409, reasons=["draft_changed"])
    current = {o.path: blob_of(o.content) for o in objects}
    changed = {
        p for p, blob in current.items() if p not in review.loaded or review.loaded[p] != blob
    }
    changed |= {p for p in review.loaded if p not in current}
    return objects, changed


def _identity(draft: Draft | None) -> tuple[uuid.UUID, int] | None:
    # L'identifiant en plus de la révision : un brouillon vidé puis recréé repart à une
    # révision déjà vue.
    return None if draft is None else (draft.id, draft.revision)


async def _golden(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    snapshots: SnapshotStore | None = None,
) -> tuple[list[str], list[str]]:
    """La règle d'or sur la vue « base + branche » du relecteur : (raisons, conflits)."""
    state = await draft_state(conn, user.id, space_id, branch_id)
    reasons = state.reasons()
    conflicts: list[str] = []
    stale = False
    if await db_get_draft(conn, user.id, branch_id) is not None:
        _d, objects, versions = await merge_context(conn, crypto, workdir, space_id, branch_id)
        conflicts = [p.obj.path for p in pending_merges(objects, versions) if p.needs_decision]
        # Ticket 417b9411 : une correction du relecteur change le contenu à fusionner ;
        # l'image exposée se recalcule dessus avant d'accepter.
        if snapshots is not None:
            items = await draft_sync(conn, crypto, workdir, snapshots, space_id, branch_id)
            stale = any(i.state == STALE for i in items)
    if conflicts:
        reasons.append("conflicts")
    if stale:
        reasons.append("snapshots_stale")
    return reasons, conflicts


async def review_payload(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    review: Review,
    publication: Publication,
    space_id: uuid.UUID,
    *,
    snapshots: SnapshotStore | None = None,
) -> dict[str, object]:
    branch_id = publication.branch_id
    objects, changed = await _corrections(conn, review, user, branch_id)
    state = await draft_state(conn, user.id, space_id, branch_id)
    documents = {f.path: f.payload() for f in state.files if f.draft is not None}
    files = [
        {
            "path": o.path,
            "state": o.state,
            "document_type": documents.get(o.path, {}).get("document_type"),
            "identity": documents.get(o.path, {}).get("identity"),
            "corrected": o.path in changed,
        }
        for o in objects
    ]
    reasons, conflicts = await _golden(conn, crypto, workdir, user, space_id, branch_id, snapshots)
    return {
        "started_at": review.started_at.isoformat(),
        "files": files,
        "corrections": len(changed),
        "golden": {"ok": not reasons, "reasons": reasons, "conflicts": conflicts},
    }


# --- Traiter -----------------------------------------------------------------------------


async def _mine(
    conn: asyncpg.Connection, user: User, branch_id: uuid.UUID
) -> tuple[Review, Publication]:
    review = await db_review_of(conn, user.id, branch_id)
    if review is None:
        raise ApiError("review_not_found", status_code=404)
    publication = await db_get_publication(conn, review.publication_id)
    assert publication is not None
    return review, publication


async def start(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    publication_id: uuid.UUID,
) -> None:
    """« Traiter » : la première publication est descendue et chargée dans la vue du
    relecteur. La reprendre (même relecteur) renouvelle simplement le bail."""
    await reconcile(state, conn, crypto, space_id, branch_id, user)
    queue = await db_pending_queue(conn, branch_id)
    if not queue or queue[0].id != publication_id:
        raise ApiError("review_not_first", status_code=409)
    publication = queue[0]
    current = await db_get_review(conn, publication.id)
    if current is not None and current.reviewer_id == user.id:
        await db_touch(conn, publication.id, user.id)
        return
    if current is not None and current.fresh:
        raise ApiError("review_in_progress", status_code=409, reviewer=current.reviewer_name)
    blocked = await _blocked(conn, user, space_id, branch_id)
    if blocked:
        raise ApiError("review_not_allowed", status_code=409, reasons=blocked)
    access = await branch_access(conn, crypto, space_id, branch_id)
    if current is not None:
        # Bail expiré d'un autre relecteur : son brouillon de traitement est vidé.
        await end_review(state, conn, access, publication.id)
    claimed, previous = await db_claim(conn, publication.id, user.id)
    if not claimed:
        assert previous is not None
        raise ApiError("review_in_progress", status_code=409, reviewer=previous.reviewer_name)
    try:
        await _load(state, conn, access, user, publication)
    except BaseException:
        await db_delete_review(conn, publication.id)
        raise
    log.info("publication_review_started", publication=str(publication.id))


async def _load(
    state: Any,
    conn: asyncpg.Connection,
    access: BranchAccess,
    user: User,
    publication: Publication,
) -> None:
    async with state.worktrees.open(
        access.space_id,
        access.slug,
        access.repo_url,
        access.read_username,
        access.read_token,
        branch=publication.personal_branch,
        conn=conn,
    ) as ws:
        if ws.created:
            raise ApiError("review_branch_missing", status_code=409)
        head, objects = await _branch_changes(ws)

    async def plan(
        _ctx: ViewContext, before: DraftState, _tx: asyncpg.Connection
    ) -> tuple[None, list[DraftObject] | None]:
        if before.objects:
            raise ApiError("review_not_allowed", status_code=409, reasons=["draft_not_empty"])
        return None, objects

    try:
        await _workdir(state, conn, user.id, access.branch_id).replace_objects(
            access.space_id,
            access.slug,
            access.repo_url,
            access.read_username,
            access.read_token,
            plan,
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    draft = await db_get_draft(conn, user.id, access.branch_id)
    await db_save_loaded(
        conn,
        publication.id,
        draft.id if draft is not None else None,
        {o.path: blob_of(o.content) for o in objects},
        head,
    )
    await _passes(conn, access, user.id)


async def heartbeat(conn: asyncpg.Connection, user: User, branch_id: uuid.UUID) -> None:
    review, _publication = await _mine(conn, user, branch_id)
    await db_touch(conn, review.publication_id, user.id)


async def release(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> None:
    """« Arrêter le traitement » : le verrou est relâché, le brouillon de traitement
    vidé (les corrections non enregistrées sur la branche sont abandonnées)."""
    review, publication = await _mine(conn, user, branch_id)
    access = await branch_access(conn, crypto, space_id, branch_id)
    await end_review(state, conn, access, publication.id)
    log.info("publication_review_released", publication=str(review.publication_id))


async def _require_merge_right(conn: asyncpg.Connection, user: User, space_id: uuid.UUID) -> None:
    if "spaces:pr_merge" not in await load_capabilities(conn, user, space_id):
        raise ApiError("review_not_allowed", status_code=403, reasons=["no_merge_right"])


async def _secret(
    conn: asyncpg.Connection, crypto: CryptoService, user: User, access: BranchAccess
) -> str:
    token = await resolve_personal_token(conn, crypto, user.id, access.connection_id)
    if token is None:
        raise ApiError("publication_credential_missing", status_code=409)
    return token.reveal()


async def _linker(state: Any, conn: asyncpg.Connection, space_id: uuid.UUID) -> Linker:
    """Le lien vers la page d'un objet, que portent les fiches (comme « Publier »)."""
    space = await db_get_space(conn, space_id)
    if space is None:
        raise ApiError("space_not_found", status_code=404)
    return object_linker()


async def commit_corrections(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    *,
    verified: Draft | None = _UNCHECKED,
) -> int:
    """Les corrections du relecteur sont commitées sur la branche de la publication,
    sous son identité et avec son jeton ; rend le nombre de fichiers corrigés.
    `verified` : le brouillon relevé avant la vérification (voir `_corrections`).

    Les fiches que les corrections touchent sont recalculées et jointes au même commit,
    comme à la publication (décision de Gael du 11 décembre 2026) : seules celles qui
    diffèrent de la branche sont écrites ; une fiche qui ne se calcule pas arrête tout
    (`publish_fiche_failed`), rien n'est poussé et la correction reste à enregistrer."""
    review, publication = await _mine(conn, user, branch_id)
    await _require_merge_right(conn, user, space_id)
    await db_touch(conn, review.publication_id, user.id)
    objects, changed = await _corrections(conn, review, user, branch_id, verified)
    if not changed:
        return 0
    access = await branch_access(conn, crypto, space_id, branch_id)
    secret = await _secret(conn, crypto, user, access)
    strategy = get_strategy(access.forge)
    link = await _linker(state, conn, space_id)
    by_path = {o.path: o for o in objects}
    worktrees = state.worktrees
    try:
        async with worktrees.open(
            space_id,
            access.slug,
            access.repo_url,
            access.read_username,
            access.read_token,
            branch=publication.personal_branch,
            conn=conn,
        ) as ws:
            if ws.created:
                raise ApiError("review_branch_missing", status_code=409)
            writes: list[PublishObject] = []
            for path in sorted(changed):
                obj = by_path.get(path)
                if obj is None:
                    # Revenu à la base dans la vue du relecteur : la branche aussi.
                    content = await _git_bytes(
                        ws.path, ws.env, "cat-file", "blob", f"refs/remotes/origin/{ws.base}:{path}"
                    )
                else:
                    content = obj.content
                writes.append(PublishObject(path, None, content))
            await ws.write(writes)
            fiches = await produce_fiches(ws, writes, link)
            await ws.write([PublishObject(w.path, None, w.content) for w in fiches.writes])
            message = (
                f"{_COMMIT_PREFIX}Corrections de relecture : {publication.comment.strip()}"
            ).strip()
            sha = await ws.commit(message, user.display_name or user.email, user.email)
            if sha is not None:
                env = state.workdir_manager.env_for(strategy.git_username(), secret)
                await ws.push(env)
            loaded = dict(review.loaded)
            for item in writes:
                if item.path in by_path:
                    loaded[item.path] = blob_of(item.content)
                else:
                    loaded.pop(item.path, None)
    except WorkdirError as exc:
        raise _push_error(exc) from None
    except FicheFailed as exc:
        log.info("publication_review_fiche_failed", ref=exc.ref, gabarit=exc.gabarit)
        raise fiche_failed_error(exc) from None
    await db_save_corrected(conn, review.publication_id, loaded, sha or review.head)
    log.info("publication_review_corrected", publication=str(publication.id), files=len(changed))
    return len(changed)


def _push_error(exc: WorkdirError) -> ApiError:
    status = 403 if exc.code == "publish_credential_rejected" else 409
    return ApiError(exc.code, status_code=status)


async def _merge_base(
    state: Any,
    conn: asyncpg.Connection,
    user: User,
    access: BranchAccess,
    secret: str,
    publication: Publication,
) -> None:
    """La base fusionnée dans la branche de la publication et ses fiches recalculées,
    avant que la forge ne fusionne (décision de Gael du 11 décembre 2026) : deux
    publications en file qui touchent la même fiche ne font plus de conflit. Rien n'est
    poussé quand la branche contient déjà la base, quand la fusion n'a rien à corriger
    (la forge arrive au même résultat), ou quand un fichier qui n'est pas une fiche est
    en conflit : la forge en décide alors comme avant."""
    link = await _linker(state, conn, access.space_id)
    author = user.display_name or user.email
    try:
        async with state.worktrees.open(
            access.space_id,
            access.slug,
            access.repo_url,
            access.read_username,
            access.read_token,
            branch=publication.personal_branch,
            conn=conn,
        ) as ws:
            if ws.created:
                raise ApiError("review_branch_missing", status_code=409)
            merge = await merge_base(ws, link, author, user.email)
            if merge is None or not merge.needed:
                return
            message = (
                f"{_COMMIT_PREFIX}Fusion de {access.slug} et fiches recalculées : "
                f"{publication.comment.strip()}"
            ).strip()
            sha = await ws.commit(message, author, user.email)
            if sha is None:
                return
            strategy = get_strategy(access.forge)
            await ws.push(state.workdir_manager.env_for(strategy.git_username(), secret))
    except WorkdirError as exc:
        raise _push_error(exc) from None
    except FicheFailed as exc:
        log.info("publication_review_fiche_failed", ref=exc.ref, gabarit=exc.gabarit)
        raise fiche_failed_error(exc) from None
    log.info(
        "publication_review_base_merged",
        publication=str(publication.id),
        conflicts=len(merge.conflicts),
        fiches=len(merge.production.writes),
    )


async def accept(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> Publication:
    """« Accepter et fusionner » : règle d'or vérifiée sur la vue du relecteur,
    corrections commitées, base fusionnée dans la branche et fiches recalculées, PR
    ouverte au besoin (« prête »), fusion par la forge."""
    _review, publication = await _mine(conn, user, branch_id)
    await _require_merge_right(conn, user, space_id)
    if publication.pr_id and await _merged_on_forge(
        state, conn, crypto, user, space_id, publication
    ):
        # Ticket d0fb2bec : second clic après une fusion faite dont la sortie du brouillon a
        # échoué. La PR est fusionnée : rien à commiter ni à pousser (la branche
        # personnelle serait recréée), la publication se règle comme après la fusion.
        return await _settle_accepted(state, conn, crypto, user, space_id, branch_id, publication)
    # Ticket 74096333 : le brouillon de traitement tel qu'il est AVANT la passe et la
    # vérification, comparé à celui dont les corrections sont lues (`_corrections`).
    verified = await db_get_draft(conn, user.id, branch_id)
    await ensure_validated(state.validation, ViewKey(space_id, branch_id, user.id), conn)
    reasons, _conflicts = await _golden(
        conn, crypto, workdir, user, space_id, branch_id, getattr(state, "snapshots", None)
    )
    if reasons:
        raise ApiError("review_not_ready", status_code=409, reasons=reasons)
    await commit_corrections(state, conn, crypto, user, space_id, branch_id, verified=verified)
    access = await branch_access(conn, crypto, space_id, branch_id)
    secret = await _secret(conn, crypto, user, access)
    await _merge_base(state, conn, user, access, secret, publication)
    strategy = get_strategy(access.forge)
    title = (publication.comment.strip().splitlines() or [""])[0][:120]
    try:
        async with state.http_client_factory() as client:
            pr_id = publication.pr_id
            if publication.outcome == OUTCOME_READY or not pr_id:
                # Ticket 536f2f3e : un essai interrompu entre l'ouverture de la PR et son
                # enregistrement laisse une PR que la publication ne connaît pas ; ouvrir
                # de nouveau échouait (`forge_refused`) à chaque essai. Même reprise que
                # « Publier » (ticket c0e5d9c0), avec sa garde contre les PR de fork.
                pr = await _open_or_adopt_pr(
                    strategy,
                    client,
                    access.forge_url,
                    secret,
                    access.repo,
                    source=publication.personal_branch,
                    target=access.slug,
                    title=title,
                    description=f"{_COMMIT_PREFIX}{publication.comment.strip()}\n",
                )
                await db_set_pull_request(conn, publication.id, pr.id, pr.url)
                pr_id = pr.id
            await strategy.merge_pull_request(
                client, access.forge_url, secret, access.repo, pr_id, title
            )
    except ForgeError as exc:
        if exc.code == "forge_merge_refused":
            raise ApiError(exc.code, status_code=409, reason=exc.reason) from None
        raise _forge_error(exc) from None
    return await _settle_accepted(state, conn, crypto, user, space_id, branch_id, publication)


async def _merged_on_forge(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    publication: Publication,
) -> bool:
    """La PR de la publication est-elle déjà fusionnée sur la forge ? Une forge
    injoignable ici ne tranche rien : « Accepter » suit son chemin, qui dira l'erreur."""
    access = await branch_access(conn, crypto, space_id, publication.branch_id)
    secret = await _secret(conn, crypto, user, access)
    try:
        async with state.http_client_factory() as client:
            pr = await get_strategy(access.forge).get_pull_request(
                client, access.forge_url, secret, access.repo, publication.pr_id or ""
            )
    except ForgeError as exc:
        log.info("publication_review_pr_unread", publication=str(publication.id), code=exc.code)
        return False
    return pr.state == PR_MERGED


async def _settle_accepted(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    publication: Publication,
) -> Publication:
    """Après la fusion par la forge : la publication sort du brouillon et la branche
    personnelle est supprimée. Ticket d0fb2bec (décision de Gael, 27/12/2026) : la fusion est
    faite, la réponse le dit même si la copie ne se réaligne pas tout de suite ; la
    relecture suivante de la forge règle alors la publication."""
    access = await branch_access(conn, crypto, space_id, branch_id)
    secret = await _secret(conn, crypto, user, access)
    settled = await db_get_publication(conn, publication.id)
    assert settled is not None
    await settle_merged_or_defer(state, conn, access, settled)
    await _delete_personal_branch(state, access, secret, settled)
    log.info("publication_review_merged", publication=str(publication.id))
    merged = await db_get_publication(conn, publication.id)
    assert merged is not None
    return merged


async def refuse(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    comment: str,
) -> Publication:
    """« Refuser » : la PR est fermée (ou le « prête » retiré), avec un commentaire
    facultatif ; la branche est abandonnée et son contenu revient au brouillon de
    l'auteur."""
    _review, publication = await _mine(conn, user, branch_id)
    await _require_merge_right(conn, user, space_id)
    access = await branch_access(conn, crypto, space_id, branch_id)
    secret = await _secret(conn, crypto, user, access)
    strategy = get_strategy(access.forge)
    if publication.outcome == OUTCOME_PR and publication.pr_id:
        try:
            async with state.http_client_factory() as client:
                await strategy.close_pull_request(
                    client,
                    access.forge_url,
                    secret,
                    access.repo,
                    publication.pr_id,
                    comment.strip() or None,
                )
        except ForgeError as exc:
            if exc.code != "forge_pr_not_found":
                raise _forge_error(exc) from None
    await _delete_personal_branch(state, access, secret, publication)
    await settle_returned(state, conn, access, publication, CLOSED)
    log.info("publication_review_refused", publication=str(publication.id))
    refused = await db_get_publication(conn, publication.id)
    assert refused is not None
    return refused


async def diff(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    path: str,
) -> dict[str, object]:
    """« Voir » : le fichier dans la base et dans la vue du relecteur."""
    await _mine(conn, user, branch_id)
    _d, objects, versions = await merge_context(conn, crypto, workdir, space_id, branch_id)
    obj = next((o for o in objects if o.path == path), None)
    if obj is None:
        raise ApiError("not_found", status_code=404)
    base = versions[path].theirs

    def text(data: bytes | None) -> str | None:
        return data.decode("utf-8", errors="replace") if data is not None else None

    return {"path": path, "base": text(base), "mine": text(obj.content)}
