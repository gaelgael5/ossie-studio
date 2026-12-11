"""Publication du brouillon : un brouillon = un commit, sous l'identité de la
personne, avec SON jeton, sous un verrou par branche.

Ticket ee6b9813 (epic « Publication par branche personnelle et pull requests ») : le
commit va sur la branche personnelle `ossie/<identifiant>/<branche>`, recréée depuis la
base dans un espace de travail temporaire, poussée en remplaçant la précédente ; puis,
selon les droits : « relire et fusionner » → PR ouverte et fusionnée tout de suite par
la forge (le brouillon se vide) ; « ouvrir une PR » → PR ouverte vers la base, en file ;
ni l'un ni l'autre → branche « prête pour la fusion », en file. Une publication en
attente fige le brouillon (il reste tel quel) et désactive « Publier » ; avec le droit
de fusion, une file non vide aussi.

Décisions (feature « Écran et procédure de publication sous verrou ») : le
bouton n'est actif que si rien ne bloque (droit sur l'espace, conflits,
impacts, erreurs liées au brouillon, identifiant valide, aucune publication en
cours) ; le serveur revérifie tout. Le verrou est un verrou consultatif
PostgreSQL de session, tenu par la connexion de la requête (ticket 91befa23) : il se
relâche si le backend tombe."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any

import asyncpg
import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.cartographie_gabarits import object_linker
from ossie_studio.api.common import CurrentUser, SpacesRead
from ossie_studio.cartographie.fiches import Linker
from ossie_studio.cartographie.gabarits import GENERATED_DIR, fiche_of_path
from ossie_studio.cartographie.production import (
    Change,
    FicheFailed,
    Production,
    is_relevant,
    produce,
)
from ossie_studio.connections.service import db_get_connection
from ossie_studio.credentials.service import STATUS_VALID, resolve_personal_token
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.preparation import (
    auto_merge,
    draft_impacts,
    draft_state,
    ensure_validated,
    merge_context,
    pending_merges,
)
from ossie_studio.drafts.publications import (
    OUTCOME_MERGED,
    OUTCOME_PR,
    OUTCOME_READY,
    Publication,
    db_create_publication,
    db_mark_merged_at_once,
    db_pending_for_user,
    db_pending_queue,
    db_save_snapshot,
    personal_branch,
)
from ossie_studio.drafts.publish_progress import STEP_FICHES, ProgressKey, PublishProgress
from ossie_studio.drafts.settle import (
    ShelfState,
    branch_access,
    reconcile,
    settle_merged,
    shelf_state,
)
from ossie_studio.drafts.store import (
    COMMIT_MESSAGE_MAX,
    Draft,
    DraftObject,
    clean_commit_message,
    db_clear_commit_message,
    db_decision_agents,
    db_get_draft,
    db_get_draft_with_objects,
    db_list_objects,
)
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import PR_OPEN, ForgeError, ForgeStrategy, PullRequest
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.snapshots.store import SnapshotStore
from ossie_studio.snapshots.sync import STALE, draft_sync
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.gitcli import read_blobs, tree_blobs
from ossie_studio.spaces.workdir import _COMMIT_PREFIX, PublishObject, WorkdirError
from ossie_studio.spaces.worktrees import TempWorkspace, TempWorkspaces

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
DraftWorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]


class PublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str = ""


@dataclass
class Readiness:
    reasons: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    # Ce que la validation de la vue en dit (comptes, place dans la file).
    validation: dict[str, Any] = field(default_factory=dict)
    # La publication en attente de la personne (ticket ee6b9813), et le nombre de
    # publications en attente sur la branche.
    pending: Publication | None = None
    queue: int = 0
    # La mise de côté (ticket e1825225) : « Mettre de côté » possible, combien
    # d'objets, et ce qui empêche de rappeler.
    shelf: ShelfState | None = None

    @property
    def ok(self) -> bool:
        return not self.reasons

    def payload(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "reasons": self.reasons,
            "conflicts": self.conflicts,
            "validation": self.validation,
            "pending_publication": self.pending.payload() if self.pending else None,
            "queue": self.queue,
            **(self.shelf.payload() if self.shelf else {}),
        }


def _lock_key(branch_id: uuid.UUID) -> str:
    return f"publish:{branch_id}"


async def _publish_in_progress(conn: asyncpg.Connection, branch_id: uuid.UUID) -> bool:
    """Une publication tient-elle le verrou de la branche ? Lecture de pg_locks,
    sans jamais prendre le verrou : une simple vérification ne doit pas faire
    échouer une vraie publication (clé bigint = classid haut, objid bas).

    Sur la connexion de la requête (ticket 91befa23) : en prendre une seconde au pool
    pendant que la requête tient la sienne figeait l'application dès que dix pages de
    publication s'ouvraient en même temps (chacune attendait la connexion d'une autre)."""
    return bool(
        await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
            "AND granted AND objsubid = 1 "
            "AND classid::bigint = ((hashtextextended($1, 0) >> 32) & 4294967295) "
            "AND objid::bigint = (hashtextextended($1, 0) & 4294967295))",
            _lock_key(branch_id),
        )
    )


async def _credential_reason(
    conn: asyncpg.Connection, user: User, connection_id: uuid.UUID
) -> str | None:
    status = await conn.fetchval(
        "SELECT status FROM personal_credentials WHERE user_id = $1 AND connection_id = $2",
        user.id,
        connection_id,
    )
    if status is None or status == "a_saisir":
        return "credential_missing"
    if status != STATUS_VALID:
        return "credential_not_valid"
    return None


async def publish_readiness(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    *,
    snapshots: SnapshotStore | None = None,
) -> Readiness:
    """Ce qui bloque la publication du brouillon de `user`, lu sans attendre de passe
    de validation : la page de publication et l'agent (`get_publish_readiness`) disent
    la même chose au même instant (ticket 48618517). `snapshots` : le volume des clichés,
    pour bloquer tant qu'une image exposée n'est pas resynchronisée (ticket 417b9411)."""
    ready = Readiness()
    capabilities = await load_capabilities(conn, user, space_id)
    if "spaces:publish" not in capabilities:
        ready.reasons.append("no_publish_right")
    # Une publication en attente fige le brouillon ; avec le droit de fusion, la file de
    # la branche se traite d'abord, dans l'ordre (ticket ee6b9813).
    ready.pending = await db_pending_for_user(conn, branch_id, user.id)
    queue = await db_pending_queue(conn, branch_id)
    ready.queue = len(queue)
    if ready.pending is not None:
        ready.reasons.append("publication_pending")
    elif "spaces:pr_merge" in capabilities and queue:
        ready.reasons.append("publication_queue")
    ready.shelf = await shelf_state(conn, user, space_id, branch_id)
    state = await draft_state(conn, workdir.user_id, space_id, branch_id)
    ready.validation = state.summary()
    # Un brouillon sans objet laissé en base est vide (ticket a89957b6).
    draft = await db_get_draft_with_objects(conn, user.id, branch_id)
    if draft is None or draft.space_id != space_id:
        ready.reasons.append("empty_draft")
        return ready
    _d, objects, versions = await merge_context(conn, crypto, workdir, space_id, branch_id)
    ready.conflicts = [p.obj.path for p in pending_merges(objects, versions) if p.needs_decision]
    if ready.conflicts:
        ready.reasons.append("conflicts")
    _d2, _o, impacts = await draft_impacts(conn, crypto, workdir, space_id, branch_id)
    if any(not i.verified for i in impacts):
        ready.reasons.append("impacts_pending")
    # Ticket 417b9411 : un document modifié dont une image est exposée sur un site tiers
    # bloque tant que l'image n'est pas recalculée sur le contenu à publier.
    if snapshots is not None and any(
        i.state == STALE
        for i in await draft_sync(conn, crypto, workdir, snapshots, space_id, branch_id)
    ):
        ready.reasons.append("snapshots_stale")
    # Règle d'or (ticket d7139b17) : toute erreur de la vue bloque, et rien ne se
    # publie tant que la vue a des fichiers à valider, n'a pas été comparée au disque
    # ou a une passe dans la file (ticket 48618517).
    ready.reasons += state.reasons()
    space = await conn.fetchrow("SELECT connection_id FROM git_spaces WHERE id = $1", space_id)
    reason = await _credential_reason(conn, user, space["connection_id"])
    if reason:
        ready.reasons.append(reason)
    if await _publish_in_progress(conn, branch_id):
        ready.reasons.append("publish_in_progress")
    return ready


@router.get("/readiness")
async def get_readiness(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    # Une PR fusionnée ou fermée sur la forge est réglée avant d'afficher (e1825225).
    await reconcile(request.app.state, conn, crypto, space_id, branch_id, user)
    ready = await publish_readiness(
        conn, crypto, workdir, user, space_id, branch_id, snapshots=request.app.state.snapshots
    )
    return ready.payload()


async def _automerge(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> None:
    current = await db_get_draft(conn, workdir.user_id, branch_id)
    if current is None or current.space_id != space_id:
        return  # rien à fusionner : la vérification dira « brouillon vide »
    async with workdir.draft_lock(space_id, slug):
        await auto_merge(conn, crypto, workdir, space_id, branch_id)


def _decision_line(label: str, subject: str, agent: str | None) -> str:
    """Une décision du message de commit ; prise par un agent pour la personne,
    elle le dit."""
    return f"{label} : {subject}" + (f" (via l'agent {agent})" if agent else "")


def _message(comment: str, verified: list[tuple[str, str | None]]) -> str:
    """Message du commit. `verified` : (objet, agent ou None). Un avertissement ne
    s'accepte plus (ticket d7139b17) : il n'y figure pas."""
    lines = [f"{_COMMIT_PREFIX}{comment.strip()}"]
    decisions = [_decision_line("Impact vérifié", p, a) for p, a in verified]
    if decisions:
        lines += ["", *decisions]
    return "\n".join(lines) + "\n"


def _publish_error(exc: WorkdirError) -> ApiError:
    status = {
        "branch_changed_conflict": 409,
        "publish_credential_rejected": 403,
        "branch_not_found": 404,
        "repo_access_lost": 503,
        "worktree_busy": 409,
        "worktree_quota_open": 503,
        "worktree_quota_disk": 507,
        "worktree_push_refused": 409,
    }.get(exc.code, 502)
    return ApiError(exc.code, status_code=status)


def _forge_error(exc: ForgeError) -> ApiError:
    status = {
        "connection_token_invalid": 403,
        "forge_permission_denied": 403,
        "forge_pr_not_found": 404,
        "forge_branch_not_found": 404,
        "forge_refused": 409,
        "forge_merge_refused": 409,
    }.get(exc.code, 502)
    return ApiError(exc.code, status_code=status, reason=exc.reason)


def _pr_title(comment: str) -> str:
    first = comment.strip().splitlines()[0] if comment.strip() else ""
    return first[:120]


def _pr_payload(pr: PullRequest | None) -> dict[str, object] | None:
    if pr is None:
        return None
    return {"id": pr.id, "number": pr.number, "url": pr.url, "state": pr.state}


async def _open_or_adopt_pr(
    strategy: ForgeStrategy,
    client: httpx.AsyncClient,
    url: str,
    secret: str,
    repo: str,
    *,
    source: str,
    target: str,
    title: str,
    description: str,
) -> PullRequest:
    """Ouvre la PR de la branche personnelle vers la base ; si la forge refuse, reprend
    celle qu'une publication interrompue y a laissée (ticket c0e5d9c0)."""
    try:
        return await strategy.open_pull_request(
            client,
            url,
            secret,
            repo,
            source=source,
            target=target,
            title=title,
            description=description,
        )
    except ForgeError as refused:
        if refused.code != "forge_refused":
            raise
        # Une publication interrompue entre l'ouverture de la PR et son enregistrement
        # laisse une PR ouverte qu'aucune ligne `publications` ne connaît : la forge
        # refuse alors d'en ouvrir une seconde, à chaque essai. Elle est cherchée après
        # le refus, et non avant chaque ouverture : le cas nominal ne paie pas un appel
        # de plus à la forge.
        opened = await strategy.list_pull_requests(client, url, secret, repo, target=target)
        # Sécurité : seule LA PR ouverte de cette branche, dans ce dépôt, vers cette base
        # est reprise. Une PR venue d'un fork peut porter le même nom de branche : la
        # reprendre ferait fusionner, sans règle d'or, un contenu qui n'est pas celui
        # qu'on vient de pousser. Dans le doute (aucune, plusieurs), le refus reste.
        ours = [
            pr
            for pr in opened
            if pr.state == PR_OPEN
            and pr.source == source
            and pr.target == target
            and not pr.from_fork
        ]
        if len(ours) != 1:
            raise
        log.info("publication_pr_adopted", branch=source, pr=ours[0].id)
        return ours[0]


@router.get("/publish/progress")
async def get_publish_progress(
    request: Request, _: SpacesRead, user: CurrentUser, space_id: uuid.UUID, branch_id: uuid.UUID
) -> dict[str, object]:
    """L'avancement de la publication en cours de la personne sur la branche (ticket
    cae6084d) : l'étape, ce qui en est fait et le total ; aucune étape hors publication.
    Lu par la page pendant qu'elle attend la réponse de « Publier »."""
    progress: PublishProgress = request.app.state.publish_progress
    return progress.payload((branch_id, user.id))


async def _produce_fiches(
    ws: TempWorkspace,
    objects: list[PublishObject],
    link: Linker,
    progress: PublishProgress,
    key: ProgressKey,
) -> Production:
    """Les fiches du lot (epic bc81f597, ticket cae6084d), calculées dans l'arbre de la
    branche personnelle, qui porte déjà le brouillon. Ce que la publication change se lit
    contre la tête de la branche (la base du moment) ; les fiches de la branche aussi, pour
    n'écrire que celles qui diffèrent. Le calcul tourne hors de la boucle des requêtes et
    rend compte de son avancement."""
    relevant = [o for o in objects if is_relevant(o.path)]
    if not relevant:
        # Rien de ce qui fait une fiche : la cartographie n'est même pas lue.
        return Production()
    progress.set(key, STEP_FICHES)
    blobs = await tree_blobs(ws.path, ws.env, "HEAD", [o.path for o in relevant])
    contents = await read_blobs(ws.path, ws.env, list(blobs.values()))
    changes = [
        Change(o.path, contents.get(blobs[o.path]) if o.path in blobs else None, o.content)
        for o in relevant
    ]
    head = await tree_blobs(ws.path, ws.env, "HEAD", [GENERATED_DIR])

    def report(done: int, total: int) -> None:
        progress.set(key, STEP_FICHES, done, total)

    return await asyncio.to_thread(produce, ws.path, changes, head, link, report)


@router.post("/publish")
async def publish_draft(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: PublishBody,
) -> dict[str, object]:
    comment = clean_commit_message(body.comment)
    if not comment.strip():
        raise ApiError("invalid_request", status_code=400, fields=["comment_required"])
    if len(comment) > COMMIT_MESSAGE_MAX:
        raise ApiError("invalid_request", status_code=400, fields=["comment_too_long"])
    # Ticket 91befa23 : le verrou de publication se prend sur la connexion de la requête,
    # plus sur une seconde prise au pool. Avec une connexion dédiée, cinq publications
    # simultanées tenaient les dix connexions de l'application, puis chacune en attendait
    # une troisième que personne ne rendait. Verrou de SESSION : aucune transaction de la
    # requête n'en dépend, il tombe avec la connexion si le backend tombe, et le rendu de
    # la connexion au pool le relâche de toute façon (`pg_advisory_unlock_all` d'asyncpg).
    got = await conn.fetchval(
        "SELECT pg_try_advisory_lock(hashtextextended($1, 0))", _lock_key(branch_id)
    )
    if not got:
        raise ApiError("publish_in_progress", status_code=409)
    try:
        return await _publish_locked(
            request, conn, crypto, workdir, user, space_id, branch_id, comment
        )
    finally:
        await conn.execute(
            "SELECT pg_advisory_unlock(hashtextextended($1, 0))", _lock_key(branch_id)
        )


async def _objects_as_verified(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID, verified: Draft | None
) -> tuple[Draft, list[DraftObject]]:
    """Le brouillon et ses objets à pousser, s'il est resté celui qui a été vérifié
    (`verified`, relevé avant la passe de validation) ; sinon la publication s'arrête.

    Ticket db72c656 : entre la vérification et cette lecture, la publication ne tient pas
    le verrou de la vue ; une écriture dans le même brouillon (agent, autre onglet) s'y
    glissait et partait sans avoir été validée. La révision est comparée plutôt que le
    verrou tenu : la passe et la lecture des impacts le prennent elles-mêmes (il n'est
    pas réentrant), et le tenir pendant la poussée ferait attendre toutes les lectures de
    la personne. La publication s'arrête (le nouvel état n'a pas été validé) : la page
    relit ce qui bloque et la personne republie. « Revérifier puis publier » à sa place
    est un choix que le ticket réserve à Gael."""
    # Révision et objets dans un même instantané : lus en deux temps, une écriture
    # validée entre les deux donnerait l'ancienne révision avec les nouveaux objets.
    async with conn.transaction(isolation="repeatable_read", readonly=True):
        draft = await db_get_draft(conn, user_id, branch_id)
        objects = await db_list_objects(conn, draft.id) if draft is not None else []
    # L'identifiant en plus de la révision : un brouillon vidé puis recréé repart à une
    # révision déjà vue.
    if (
        draft is None
        or verified is None
        or (draft.id, draft.revision) != (verified.id, verified.revision)
    ):
        raise ApiError("publish_not_ready", status_code=409, reasons=["draft_changed"])
    return draft, objects


async def _publish_locked(
    request: Request,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    comment: str,
) -> dict[str, object]:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    await _automerge(conn, crypto, workdir, space_id, branch_id, branch.git_ref)
    # Ticket db72c656 : le brouillon tel qu'il est AVANT la passe et la vérification,
    # relu avec les objets à pousser (`_objects_as_verified`). La fusion automatique
    # l'écrit : il se relève après elle.
    verified = await db_get_draft(conn, user.id, branch_id)
    # Le serveur revérifie : une passe à jour sur la vue, après la fusion automatique,
    # avant de lire ce qui bloque (on ne se fie pas à l'écran, ticket 48618517).
    await ensure_validated(
        request.app.state.validation, ViewKey(space_id, branch_id, user.id), conn
    )
    ready = await publish_readiness(
        conn, crypto, workdir, user, space_id, branch_id, snapshots=request.app.state.snapshots
    )
    # Le verrou est le nôtre : « publication en cours » ne bloque pas ici.
    reasons = [r for r in ready.reasons if r != "publish_in_progress"]
    if reasons:
        raise ApiError("publish_not_ready", status_code=409, reasons=reasons)
    draft, objects = await _objects_as_verified(conn, user.id, branch_id, verified)
    _d, _o, impacts = await draft_impacts(conn, crypto, workdir, space_id, branch_id)
    space, read_username, read_token = await space_credentials(conn, crypto, space_id)
    connection = await db_get_connection(conn, space.connection_id)
    token = await resolve_personal_token(conn, crypto, user.id, space.connection_id)
    if connection is None or token is None:
        raise ApiError("publish_not_ready", status_code=409, reasons=["credential_not_valid"])
    impact_agents = await db_decision_agents(conn, draft.id, "impact_verified")
    message = _message(
        comment, [(i.path, impact_agents.get(i.path)) for i in impacts if i.verified]
    )
    strategy = get_strategy(connection.forge)
    secret = token.reveal()
    personal = personal_branch(user, branch.git_ref)
    publish_objects = [PublishObject(o.path, o.base_blob, o.content) for o in objects]
    worktrees: TempWorkspaces = request.app.state.worktrees
    progress: PublishProgress = request.app.state.publish_progress
    progress_key = (branch_id, user.id)
    link = object_linker(request.app.state.settings, space.slug)
    try:
        # La branche personnelle repart toujours de la base du moment.
        async with worktrees.open(
            space_id,
            branch.git_ref,
            space.repo_url,
            read_username,
            read_token,
            branch=personal,
            from_base=True,
            conn=conn,
        ) as ws:
            # Une fiche du brouillon n'écrase le travail de personne : elle est recalculée
            # sur l'état publié (ticket cae6084d), quelle que soit sa version sur la base.
            checked = [o for o in publish_objects if fiche_of_path(o.path) is None]
            if await ws.moved(checked):
                raise WorkdirError("branch_changed_conflict")
            ws.write(publish_objects)
            # Les fiches partent dans le même commit que les changements, pour les trois
            # issues ; la publication attend la fin du calcul.
            fiches = await _produce_fiches(ws, publish_objects, link, progress, progress_key)
            ws.write([PublishObject(w.path, None, w.content) for w in fiches.writes])
            sha = await ws.commit(message, user.display_name or user.email, user.email)
            if sha is None:
                raise ApiError("publish_not_ready", status_code=409, reasons=["empty_draft"])
            await ws.push(workdir.manager.env_for(strategy.git_username(), secret), force=True)
    except WorkdirError as exc:
        raise _publish_error(exc) from None
    except FicheFailed as exc:
        # Comme la règle d'or : rien n'est poussé, rien n'est enregistré.
        log.info("publication_fiche_failed", ref=exc.ref, gabarit=exc.gabarit)
        raise ApiError(
            "publish_fiche_failed",
            status_code=409,
            objet=exc.name,
            ref=exc.ref,
            gabarit=exc.gabarit,
            cause=exc.cause,
        ) from None
    finally:
        progress.clear(progress_key)
    capabilities = await load_capabilities(conn, user, space_id)
    repo = strategy.repo_name(connection.url, space.repo_url)
    target_ref, draft_id, commit_sha = branch.git_ref, draft.id, sha

    async def record(opened: PullRequest | None) -> Publication:
        """La publication, en attente, avec ce qui a été publié (pour la mise de côté,
        le retour au brouillon, et la sortie du brouillon à la fusion)."""
        async with conn.transaction():
            created = await db_create_publication(
                conn,
                space_id=space_id,
                branch_id=branch_id,
                user_id=user.id,
                personal_branch=personal,
                target_ref=target_ref,
                outcome=OUTCOME_PR if opened else OUTCOME_READY,
                pr_id=opened.id if opened else None,
                pr_url=opened.url if opened else None,
                comment=comment,
                commit_sha=commit_sha,
            )
            # La publication garde son commentaire ; la suivante repart d'un commentaire vide.
            await db_clear_commit_message(conn, draft_id)
            await db_save_snapshot(conn, created.id, objects)
        return created

    pr: PullRequest | None = None
    merged, merge_refused = False, ""
    if not {"spaces:pr_merge", "spaces:pr_open"} & capabilities:
        publication = await record(None)
    else:
        try:
            async with request.app.state.http_client_factory() as client:
                pr = await _open_or_adopt_pr(
                    strategy,
                    client,
                    connection.url,
                    secret,
                    repo,
                    source=personal,
                    target=branch.git_ref,
                    title=_pr_title(comment),
                    description=message,
                )
                # Ticket c0e5d9c0 : la publication est enregistrée (et validée en base)
                # dès que la PR existe, AVANT la demande de fusion. Enregistrée après,
                # un échec de la fusion autre qu'un refus (délai, 5xx, 403) laissait sur
                # la forge une PR qu'aucun écran ne connaissait : « Publier » était refusé
                # à chaque essai, et « Retirer ma publication » ne la trouvait pas.
                publication = await record(pr)
                if "spaces:pr_merge" in capabilities:
                    try:
                        pr = await strategy.merge_pull_request(
                            client, connection.url, secret, repo, pr.id, _pr_title(comment)
                        )
                        merged = True
                    except ForgeError as exc:
                        # Tout autre échec remonte tel quel (la réponse ne change pas) ; la
                        # publication reste en attente avec sa PR : « Fusionner
                        # maintenant » et « Retirer ma publication » la règlent, et une PR
                        # fusionnée malgré l'erreur l'est par la relecture de la forge.
                        if exc.code != "forge_merge_refused":
                            raise
                        # La forge refuse (protection de branche) : la PR reste ouverte,
                        # la publication entre dans la file.
                        merge_refused = exc.reason or exc.code
                if merged:
                    try:
                        await strategy.delete_branch(client, connection.url, secret, repo, personal)
                    except ForgeError as exc:
                        log.info("personal_branch_kept", branch=personal, code=exc.code)
        except ForgeError as exc:
            raise _forge_error(exc) from None
    if merged:
        # Fusionnée par la forge : ce qui vient d'être publié tel quel sort du brouillon,
        # par la même règle qu'une fusion faite plus tard (ticket e1825225). Déjà réglée
        # (une relecture de la forge est passée entre-temps) : rien de plus à faire.
        access = await branch_access(conn, crypto, space_id, branch_id)
        try:
            await settle_merged(request.app.state, conn, access, publication)
        except WorkdirError as exc:
            # Ticket f9816660 : repli volontaire. La fusion est faite sur la forge ; seule
            # la sortie du brouillon échoue (copie non réalignée). Répondre 500 dirait la
            # publication ratée alors qu'elle a eu lieu : la publication reste en attente
            # avec sa PR fusionnée, et la relecture suivante de la forge la règle.
            log.info("publication_settle_deferred", publication=str(publication.id), code=exc.code)
        publication = await db_mark_merged_at_once(conn, publication.id) or publication
        log.info("draft_publication_done", space_id=str(space_id), objects=len(objects))
    else:
        # Publication en attente : le brouillon est figé tel quel (ticket ee6b9813).
        log.info("draft_publication_pending", space_id=str(space_id), outcome=publication.outcome)
    return {
        "commit": sha,
        "published": len(objects),
        "outcome": OUTCOME_MERGED if merged else publication.outcome,
        "branch": personal,
        "pull_request": _pr_payload(pr),
        "publication": publication.payload(),
        "merge_refused": merge_refused or None,
        "fiches": fiches.payload(),
    }
