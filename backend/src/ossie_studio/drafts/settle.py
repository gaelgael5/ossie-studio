"""Le parcours d'une publication en attente côté brouillon (epic « Publication par
branche personnelle et pull requests », ticket e1825225) : mettre de côté, rappeler,
retirer sa publication, et régler une publication fusionnée ou refusée.

Les règles de calcul vivent dans `drafts/shelf.py` ; ici, l'orchestration : droits,
forge, écriture du brouillon par `DraftWorkdir.replace_objects` (l'index des
documents suit), passe de validation demandée ensuite.

L'état d'une PR vient de la forge : une PR fusionnée ou fermée hors d'Ossie est relue
(au plus toutes les `RECONCILE_EVERY_SECONDS`) avant d'afficher ou d'agir, et la
publication est réglée comme si elle l'avait été dans Ossie. Le ticket « File des
publications » s'appuie sur `settle_merged` et `settle_returned` pour la relecture."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg
import structlog

from ossie_studio.api.branches import space_credentials
from ossie_studio.connections.space_connections import db_space_repo_connection
from ossie_studio.contrats import public_links
from ossie_studio.credentials.service import resolve_personal_token
from ossie_studio.crypto import CryptoService
from ossie_studio.doc_index.queue import PUBLISH, WRITE_BATCH, request_pass
from ossie_studio.doc_index.service import blob_reader, tree_listing
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.publications import (
    CLOSED,
    MERGED,
    OUTCOME_PR,
    WITHDRAWN,
    Publication,
    db_due_for_check,
    db_get_publication,
    db_pending_for_user,
    db_pending_queue,
    db_settle,
    db_snapshot,
    db_statuses,
)
from ossie_studio.drafts.review_store import (
    db_delete_review,
    db_get_review,
    db_review_of,
)
from ossie_studio.drafts.shelf import (
    RecallPlan,
    Shelf,
    db_add_to_shelf,
    db_delete_shelf,
    db_get_shelf,
    db_shelf_objects,
    plan_merged,
    plan_recall,
    plan_returned,
    plan_shelve,
)
from ossie_studio.drafts.store import (
    DraftObject,
    db_get_draft,
    db_list_objects,
    db_restore_commit_message,
)
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import PR_CLOSED, PR_MERGED, ForgeError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.remarks.follow import follow_publication, is_base_branch
from ossie_studio.snapshots.sync import settle_merged_snapshots, settle_returned_snapshots
from ossie_studio.sources.source_actions import forget_published_removals
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.views import DraftState, ViewContext
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

# Une PR en attente n'est pas relue sur la forge plus souvent que cela.
RECONCILE_EVERY_SECONDS = 30


@dataclass(frozen=True)
class BranchAccess:
    """Ce qu'il faut pour lire la branche de base et parler à sa forge."""

    space_id: uuid.UUID
    branch_id: uuid.UUID
    slug: str
    repo_url: str
    read_username: str
    read_token: str | None
    connection_id: uuid.UUID
    forge: str
    forge_url: str

    @property
    def repo(self) -> str:
        return get_strategy(self.forge).repo_name(self.forge_url, self.repo_url)


async def branch_access(
    conn: asyncpg.Connection, crypto: CryptoService, space_id: uuid.UUID, branch_id: uuid.UUID
) -> BranchAccess:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    connection = await db_space_repo_connection(conn, space)
    if connection is None:
        raise ApiError("space_not_found", status_code=404)
    return BranchAccess(
        space_id,
        branch_id,
        branch.git_ref,
        space.repo_url,
        username,
        token,
        space.connection_id,
        connection.forge,
        connection.url,
    )


def _workdir(
    state: Any, conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID
) -> DraftWorkdir:
    """La vue d'une personne (l'auteur d'une publication, pas forcément qui agit)."""
    return DraftWorkdir(
        state.workdir_manager, state.draft_views, state.pool, user_id, branch_id, conn=conn
    )


async def _passes(conn: asyncpg.Connection, access: BranchAccess, user_id: uuid.UUID) -> None:
    await request_pass(conn, ViewKey(access.space_id, access.branch_id, user_id), WRITE_BATCH)


# --- Régler une publication en attente ------------------------------------------------


async def end_review(
    state: Any, conn: asyncpg.Connection, access: BranchAccess, publication_id: uuid.UUID
) -> None:
    """Le traitement de la publication s'arrête (fusionnée, refusée, relâchée, reprise
    par un autre) : le brouillon de traitement du relecteur est vidé, s'il est encore
    celui qui a été chargé (ticket 64a91c1c)."""
    review = await db_get_review(conn, publication_id)
    if review is None:
        return
    workdir = _workdir(state, conn, review.reviewer_id, access.branch_id)

    async def plan(
        _ctx: ViewContext, before: DraftState, _tx: asyncpg.Connection
    ) -> tuple[None, list[DraftObject] | None]:
        if before.draft_id is None or before.draft_id != review.draft_id:
            return None, None
        return None, []

    if review.draft_id is not None:
        await workdir.replace_objects(
            access.space_id,
            access.slug,
            access.repo_url,
            access.read_username,
            access.read_token,
            plan,
        )
        await _passes(conn, access, review.reviewer_id)
    await db_delete_review(conn, publication_id)


async def settle_merged(
    state: Any, conn: asyncpg.Connection, access: BranchAccess, publication: Publication
) -> bool:
    """La publication a été fusionnée sur la base : ce qui a été publié tel quel sort
    du brouillon de son auteur. Rend False si elle était déjà réglée.

    Vaut aussi pour la fusion faite dans la foulée de la publication (`api/publish.py`,
    ticket c0e5d9c0) : une écriture faite pendant la poussée (collecte, autre onglet)
    reste au brouillon."""
    workdir = _workdir(state, conn, publication.user_id, access.branch_id)
    # La base a bougé : sa copie se réaligne avant de lire.
    workdir.manager.forget_alignment(access.space_id, access.slug)

    async def plan(
        _ctx: ViewContext, before: DraftState, tx: asyncpg.Connection
    ) -> tuple[bool, list[DraftObject] | None]:
        snapshot = await db_snapshot(tx, publication.id)
        if not await db_settle(tx, publication.id, MERGED):
            return False, None
        merged.extend(snapshot)
        return True, plan_merged(before.objects, snapshot)

    merged: list[DraftObject] = []
    settled = await workdir.replace_objects(
        access.space_id, access.slug, access.repo_url, access.read_username, access.read_token, plan
    )
    if settled:
        await _forget_removed_sources(state, conn, access, merged)
        await _follow_remarks(state, conn, access, merged)
        await _close_orphan_links(state, conn, access)
        # Ticket 417b9411 : les clichés des documents fusionnés suivent la base (image
        # recalculée promue, liens d'un document supprimé retirés). Les corrections du
        # relecteur comptent : elles sont arrivées sur la base avec la publication.
        review = await db_get_review(conn, publication.id)
        corrected = list(review.loaded) if review is not None else []
        await settle_merged_snapshots(state, access, [o.path for o in merged] + corrected)
        await _passes(conn, access, publication.user_id)
        await request_pass(conn, ViewKey(access.space_id, access.branch_id), PUBLISH)
        await end_review(state, conn, access, publication.id)
        log.info("publication_settled", publication=str(publication.id), status=MERGED)
    return settled


async def settle_merged_or_defer(
    state: Any, conn: asyncpg.Connection, access: BranchAccess, publication: Publication
) -> bool:
    """`settle_merged` juste après une fusion faite par la forge (« Publier », « Accepter et
    fusionner », « Fusionner maintenant »). Repli volontaire (tickets f9816660 et d0fb2bec,
    décision de Gael du 27/12/2026) : la fusion a eu lieu, seule la sortie du brouillon
    échoue (copie non réalignée). Répondre une erreur dirait la fusion ratée alors qu'elle
    est faite : la publication reste en attente avec sa PR fusionnée, et la relecture
    suivante de la forge (`reconcile`) la règle. Rend False si rien n'a été réglé ici."""
    try:
        return await settle_merged(state, conn, access, publication)
    except WorkdirError as exc:
        log.info("publication_settle_deferred", publication=str(publication.id), code=exc.code)
        return False


async def _follow_remarks(
    state: Any, conn: asyncpg.Connection, access: BranchAccess, published: list[DraftObject]
) -> None:
    """Epic « Remarques », ticket 5 : une publication fusionnée sur la branche de base de
    l'espace emmène les remarques des objets qu'elle déplace et résout celles des objets
    (ou propriétés) qu'elle supprime. Le contenu d'avant d'un fichier supprimé se lit sur
    la copie de la base, seulement si une remarque le vise. Un échec ne défait pas la
    fusion : la comparaison suivante de la base rendra au pire ces remarques orphelines."""
    try:
        if not await is_base_branch(conn, access.branch_id):
            return

        async def read_old(blobs: list[str]) -> dict[str, bytes]:
            async with state.workdir_manager.read_copy(
                access.space_id,
                access.slug,
                access.repo_url,
                access.read_username,
                access.read_token,
            ) as (root, env, _head):
                return await blob_reader(root, env)(blobs)

        await follow_publication(conn, access.space_id, published, read_old)
    except Exception:
        log.exception("remarks_follow_publication_failed", space_id=str(access.space_id))


async def _close_orphan_links(state: Any, conn: asyncpg.Connection, access: BranchAccess) -> None:
    """Ticket F9 : une publication arrivée sur la base ferme les liens publics dont le
    contrat n'est plus publié, ni remplacé par un autre (`public_links.orphan_keys`).
    Toute la base est regardée, pas seulement ce que la publication a touché : un contrat
    retiré directement sur la forge est rattrapé à la publication suivante. Un échec (forge
    injoignable, état illisible) ne ferme rien et ne défait pas la fusion : la publication
    suivante refait le contrôle."""
    try:
        if not await is_base_branch(conn, access.branch_id):
            return
        links = await public_links.db_active_links(conn, access.space_id)
        if not links:
            return
        async with state.workdir_manager.read_copy(
            access.space_id,
            access.slug,
            access.repo_url,
            access.read_username,
            access.read_token,
        ) as (root, _env, _head):
            orphans = public_links.orphan_keys(root, [link.contract_key for link in links])
        if orphans:
            closed = await public_links.db_close_orphan_links(conn, links, orphans)
            log.info("public_links_closed", space_id=str(access.space_id), count=closed)
    except Exception:
        log.exception("public_links_follow_publication_failed", space_id=str(access.space_id))


async def settle_returned(
    state: Any,
    conn: asyncpg.Connection,
    access: BranchAccess,
    publication: Publication,
    status: str,
) -> bool:
    """La publication a été refusée, fermée (`closed`) ou retirée (`withdrawn`) : le
    contenu publié revient au brouillon de son auteur. Rend False si elle était déjà
    réglée."""
    workdir = _workdir(state, conn, publication.user_id, access.branch_id)

    async def plan(
        _ctx: ViewContext, before: DraftState, tx: asyncpg.Connection
    ) -> tuple[bool, list[DraftObject] | None]:
        snapshot = await db_snapshot(tx, publication.id)
        if not await db_settle(tx, publication.id, status):
            return False, None
        returned.extend(snapshot)
        return True, plan_returned(before.objects, snapshot)

    returned: list[DraftObject] = []
    settled = await workdir.replace_objects(
        access.space_id, access.slug, access.repo_url, access.read_username, access.read_token, plan
    )
    if settled:
        # Le contenu revient au brouillon avec son commentaire de commit.
        await db_restore_commit_message(
            conn, publication.user_id, access.branch_id, publication.comment
        )
        # Ticket b4fdd01b : les images recalculées pour cette publication (par son auteur,
        # ou par son relecteur avec ses corrections) partent au moment de l'abandon.
        review = await db_get_review(conn, publication.id)
        corrected = list(review.loaded) if review is not None else []
        await settle_returned_snapshots(state, conn, access, [o.path for o in returned] + corrected)
        await _passes(conn, access, publication.user_id)
        await end_review(state, conn, access, publication.id)
        log.info("publication_settled", publication=str(publication.id), status=status)
    return settled


async def _forget_removed_sources(
    state: Any, conn: asyncpg.Connection, access: BranchAccess, published: list[DraftObject]
) -> None:
    """Une source supprimée vient d'arriver sur la branche : son code descendu et son
    index de collecte partent maintenant, et non à la suppression dans le brouillon
    (ticket 822c2080). Un échec n'annule pas la publication, déjà faite : il est
    journalisé, et la recollecte ou une prochaine publication repartent proprement."""
    deleted = [o.path for o in published if o.content is None]
    try:
        await forget_published_removals(
            conn,
            state.source_downloader,
            state.workdir_manager,
            space_id=access.space_id,
            branch_slug=access.slug,
            repo_url=access.repo_url,
            username=access.read_username,
            token=access.read_token,
            deleted_paths=deleted,
        )
    except Exception as exc:  # la publication est faite : ne pas la faire échouer
        log.warning("published_sources_forget_failed", error=type(exc).__name__)


async def _delete_personal_branch(
    state: Any, access: BranchAccess, token: str, publication: Publication
) -> None:
    """La branche personnelle abandonnée est supprimée sur la forge ; un échec est
    journalisé (la branche sera de toute façon recréée à la prochaine publication)."""
    strategy = get_strategy(access.forge)
    try:
        async with state.http_client_factory() as client:
            await strategy.delete_branch(
                client, access.forge_url, token, access.repo, publication.personal_branch
            )
    except ForgeError as exc:
        log.info("personal_branch_kept", branch=publication.personal_branch, code=exc.code)


async def reconcile(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    viewer: User,
) -> None:
    """Relit sur la forge l'état des PR en attente de la branche (fusionnées ou fermées
    hors d'Ossie) et règle les publications concernées. Une forge injoignable ne
    bloque rien : la publication reste en attente."""
    due = await db_due_for_check(conn, branch_id, RECONCILE_EVERY_SECONDS)
    if not due:
        return
    access = await branch_access(conn, crypto, space_id, branch_id)
    strategy = get_strategy(access.forge)
    async with state.http_client_factory() as client:
        states: list[tuple[Publication, str]] = []
        for publication in due:
            try:
                pr = await strategy.get_pull_request(
                    client,
                    access.forge_url,
                    access.read_token or "",
                    access.repo,
                    publication.pr_id or "",
                )
            except ForgeError as exc:
                log.info("publication_check_failed", publication=str(publication.id), code=exc.code)
                continue
            states.append((publication, pr.state))
    for publication, pr_state in states:
        try:
            await _settle_from_forge(state, conn, crypto, access, publication, pr_state, viewer)
        except WorkdirError as exc:
            # Ticket f9816660 : repli volontaire, comme la forge injoignable ci-dessus. La
            # copie ne se réaligne pas (forge en panne, base occupée) : la publication reste
            # en attente et la relecture suivante la règle ; la file et l'état de
            # publication s'affichent au lieu d'une erreur 500.
            log.info("publication_settle_failed", publication=str(publication.id), code=exc.code)


async def _settle_from_forge(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    access: BranchAccess,
    publication: Publication,
    pr_state: str,
    viewer: User,
) -> None:
    if pr_state == PR_MERGED:
        await settle_merged(state, conn, access, publication)
    elif pr_state == PR_CLOSED:
        settled = await settle_returned(state, conn, access, publication, CLOSED)
        if settled and publication.user_id == viewer.id:
            token = await resolve_personal_token(conn, crypto, viewer.id, access.connection_id)
            if token is not None:
                await _delete_personal_branch(state, access, token.reveal(), publication)


# --- Ce que la personne peut faire ----------------------------------------------------


@dataclass
class ShelfState:
    shelf: Shelf | None
    shelve_allowed: bool  # une publication en attente (la sienne, ou la file) bloque
    shelvable: int  # ce que « Mettre de côté » prendrait
    recall_blocked: list[str]

    def payload(self) -> dict[str, object]:
        return {
            "shelf": self.shelf.payload() if self.shelf else None,
            "shelve_allowed": self.shelve_allowed,
            "shelvable": self.shelvable,
            "recall_blocked": self.recall_blocked,
        }


async def shelf_state(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, branch_id: uuid.UUID
) -> ShelfState:
    capabilities = await load_capabilities(conn, user, space_id)
    pending = await db_pending_for_user(conn, branch_id, user.id)
    queue = await db_pending_queue(conn, branch_id)
    blocked_by_queue = "spaces:pr_merge" in capabilities and bool(queue)
    # Pendant un traitement, le brouillon est celui de la publication traitée : il ne
    # se met pas de côté (ticket 64a91c1c).
    reviewing = await db_review_of(conn, user.id, branch_id) is not None
    shelve_allowed = (pending is not None or blocked_by_queue) and not reviewing
    shelvable = 0
    if shelve_allowed:
        draft = await db_get_draft(conn, user.id, branch_id)
        if draft is not None:
            snapshot = await db_snapshot(conn, pending.id) if pending else []
            objects = await db_list_objects(conn, draft.id)
            shelvable = len(plan_shelve(objects, snapshot, None).shelved)
    shelf = await db_get_shelf(conn, user.id, branch_id)
    blocked: list[str] = []
    if shelf is None:
        blocked.append("shelf_empty")
    if pending is not None:
        blocked.append("publication_pending")
    elif blocked_by_queue:
        blocked.append("publication_queue")
    return ShelfState(shelf, shelve_allowed, shelvable, blocked)


# --- Actions -----------------------------------------------------------------------------


async def shelve(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> int:
    """« Mettre de côté » : ce qui diffère de « base + publication en attente » part
    dans la mise de côté ; rend le nombre d'objets mis de côté."""
    await reconcile(state, conn, crypto, space_id, branch_id, user)
    current = await shelf_state(conn, user, space_id, branch_id)
    if not current.shelve_allowed:
        raise ApiError("shelve_not_allowed", status_code=409)
    access = await branch_access(conn, crypto, space_id, branch_id)
    pending = await db_pending_for_user(conn, branch_id, user.id)

    async def plan(
        _ctx: ViewContext, before: DraftState, tx: asyncpg.Connection
    ) -> tuple[int, list[DraftObject] | None]:
        snapshot = await db_snapshot(tx, pending.id) if pending else []
        result = plan_shelve(before.objects, snapshot, pending.id if pending else None)
        if not result.shelved:
            return 0, None
        await db_add_to_shelf(
            tx, user_id=user.id, space_id=space_id, branch_id=branch_id, objects=result.shelved
        )
        return len(result.shelved), result.draft

    count = await _workdir(state, conn, user.id, branch_id).replace_objects(
        space_id, access.slug, access.repo_url, access.read_username, access.read_token, plan
    )
    if not count:
        raise ApiError("shelve_nothing", status_code=409)
    await _passes(conn, access, user.id)
    return count


async def recall(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> RecallPlan:
    """« Rappeler mes modifications » : la mise de côté, recomparée à la base du
    moment, revient au brouillon."""
    await reconcile(state, conn, crypto, space_id, branch_id, user)
    current = await shelf_state(conn, user, space_id, branch_id)
    if current.recall_blocked:
        raise ApiError("recall_not_allowed", status_code=409, reasons=current.recall_blocked)
    assert current.shelf is not None
    shelf_id = current.shelf.id
    access = await branch_access(conn, crypto, space_id, branch_id)

    async def plan(
        ctx: ViewContext, before: DraftState, tx: asyncpg.Connection
    ) -> tuple[RecallPlan, list[DraftObject] | None]:
        objects = await db_shelf_objects(tx, shelf_id)
        statuses = await db_statuses(
            tx, [o.publication_id for o in objects if o.publication_id is not None]
        )
        heads = await tree_listing(ctx.path, ctx.env, ctx.head)
        result = plan_recall(objects, before.objects, statuses, heads)
        await db_delete_shelf(tx, shelf_id)
        return result, result.draft

    result = await _workdir(state, conn, user.id, branch_id).replace_objects(
        space_id, access.slug, access.repo_url, access.read_username, access.read_token, plan
    )
    await _passes(conn, access, user.id)
    log.info(
        "shelf_recalled",
        recalled=len(result.recalled),
        identical=len(result.identical),
        kept_newer=len(result.kept_newer),
    )
    return result


async def withdraw(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> Publication:
    """« Retirer ma publication » : la PR est fermée (ou le « prête » retiré), la
    branche personnelle supprimée, et le contenu publié revient au brouillon."""
    publication = await db_pending_for_user(conn, branch_id, user.id)
    if publication is None:
        raise ApiError("publication_not_pending", status_code=409)
    access = await branch_access(conn, crypto, space_id, branch_id)
    token = await resolve_personal_token(conn, crypto, user.id, access.connection_id)
    if token is None:
        raise ApiError("publication_credential_missing", status_code=409)
    secret = token.reveal()
    strategy = get_strategy(access.forge)
    status = WITHDRAWN
    if publication.outcome == OUTCOME_PR and publication.pr_id:
        try:
            async with state.http_client_factory() as client:
                pr = await strategy.get_pull_request(
                    client, access.forge_url, secret, access.repo, publication.pr_id
                )
                if pr.state == PR_MERGED:
                    await settle_merged(state, conn, access, publication)
                    raise ApiError("publication_already_merged", status_code=409)
                if pr.state == PR_CLOSED:
                    status = CLOSED  # fermée entre-temps sur la forge
                else:
                    await strategy.close_pull_request(
                        client, access.forge_url, secret, access.repo, publication.pr_id
                    )
        except ForgeError as exc:
            if exc.code != "forge_pr_not_found":
                raise _forge_error(exc) from None
    await _delete_personal_branch(state, access, secret, publication)
    await settle_returned(state, conn, access, publication, status)
    log.info("publication_withdrawn", publication=str(publication.id), status=status)
    settled = await db_get_publication(conn, publication.id)
    assert settled is not None
    return settled


def _forge_error(exc: ForgeError) -> ApiError:
    status = {
        "connection_token_invalid": 403,
        "forge_permission_denied": 403,
        "forge_refused": 409,
    }.get(exc.code, 502)
    return ApiError(exc.code, status_code=status, reason=exc.reason)
