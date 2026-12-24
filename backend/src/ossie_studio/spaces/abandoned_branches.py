"""Les branches de publication abandonnées sur la forge (epic « Publications
abandonnées », ticket 66f3d824 ; cadrage de Gael du 23/12/2026) : « Le ménage des
branches et PR sur la forge. Il faut qu'on puisse les identifier côté admin, que l'on
puisse voir qui l'a créée. »

La liste est lue sur la forge à chaque demande, rien n'est stocké : elle reflète la forge
au moment où l'administrateur la regarde. Seules les branches `ossie/…` (les branches
personnelles de publication) sont considérées. Trois cas :

- `settled` (a) : la dernière publication de la branche est réglée (fusionnée, fermée,
  retirée), mais la branche est encore sur la forge ;
- `author_gone` (b) : une PR est encore ouverte et son auteur a quitté Ossie — compte
  désactivé avec une publication en attente, ou compte supprimé (ses publications partent
  avec lui, la PR ouverte le dit) ;
- `unknown` (c) : Ossie ne connaît pas la branche (aucune publication, aucune PR ouverte).

La branche d'une publication en attente d'un compte actif n'est jamais listée : elle
n'est pas abandonnée. La date montrée est celle du dernier commit de la branche (décision
de Gael), pour les trois cas.

Supprimer une branche abandonnée (ticket 05058285, « Agir depuis Ossie : fermer la PR et
supprimer la branche mais bien avec les droits de l'utilisateur sur le repo ») : avec le
jeton personnel de l'administrateur qui agit, jamais avec celui de l'espace, pour que la
forge applique ses droits et que l'historique de la forge porte son nom. Une PR encore
ouverte depuis la branche est d'abord fermée sans fusion. La publication en base n'est
réglée sur-le-champ si elle était en attente (auteur désactivé) : « fermée », son contenu
revient au brouillon de son auteur comme pour une PR fermée sur la forge, et elle ne
bloque plus la file. Si ce réglage échoue, la relecture des PR d'Ossie
(`drafts/settle.reconcile`) le refait plus tard."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg
import structlog

from ossie_studio.api.branches import space_credentials
from ossie_studio.audit.service import DELETED, audited
from ossie_studio.connections.space_connections import db_space_repo_connection
from ossie_studio.credentials.service import resolve_personal_token
from ossie_studio.crypto import CryptoService
from ossie_studio.drafts.publications import BRANCH_PREFIX, CLOSED, PENDING, db_get_publication
from ossie_studio.drafts.settle import branch_access, settle_returned
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import (
    MAX_BRANCH_TIPS,
    PR_MERGED,
    BranchTip,
    ForgeError,
    PullRequest,
)
from ossie_studio.forges.links import forge_branch_url
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import User
from ossie_studio.spaces.workdir import WorkdirError

SETTLED = "settled"
AUTHOR_GONE = "author_gone"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class _Known:
    """La dernière publication d'une branche personnelle, et son auteur."""

    status: str
    pr_url: str | None
    author: str
    disabled: bool


async def _known(conn: asyncpg.Connection, space_id: uuid.UUID) -> dict[str, _Known]:
    rows = await conn.fetch(
        "SELECT DISTINCT ON (p.personal_branch) p.personal_branch, p.status, p.pr_url, "
        "coalesce(nullif(u.display_name, ''), u.email) AS author, "
        "u.disabled_at IS NOT NULL AS disabled "
        "FROM publications p JOIN users u ON u.id = p.user_id "
        "WHERE p.space_id = $1 ORDER BY p.personal_branch, p.created_at DESC",
        space_id,
    )
    return {
        r["personal_branch"]: _Known(r["status"], r["pr_url"], r["author"], r["disabled"])
        for r in rows
    }


def _target(branch: str) -> str:
    """La branche visée, telle que la branche personnelle la porte :
    `ossie/<identifiant>/<branche visée>`."""
    parts = branch.split("/", 2)
    return parts[2] if len(parts) == 3 else ""


def _forge_error(exc: ForgeError) -> ApiError:
    status = {
        "connection_token_invalid": 403,
        "forge_permission_denied": 403,
        "forge_refused": 409,
    }.get(exc.code, 502)
    return ApiError(exc.code, status_code=status, reason=exc.reason)


def _row(
    tip: BranchTip,
    case: str,
    creator: str | None,
    creator_source: str,
    pr_url: str | None,
    status: str | None,
    branch_url: str | None,
) -> dict[str, Any]:
    return {
        "branch": tip.name,
        "case": case,
        "committed_at": tip.committed_at,
        "creator": creator or None,
        # `ossie` : la personne connue d'Ossie ; `forge` : le compte de la forge (auteur de
        # la PR ou du dernier commit), quand Ossie ne la connaît plus.
        "creator_source": creator_source,
        "branch_url": branch_url,
        "pr_url": pr_url,
        "publication_status": status,
    }


async def abandoned_branches(
    state: Any, conn: asyncpg.Connection, crypto: CryptoService, space_id: uuid.UUID
) -> dict[str, Any]:
    """Les branches `ossie/…` abandonnées du dépôt de l'espace, lues sur la forge avec le
    jeton de lecture de l'espace. Une forge injoignable ou un jeton refusé lève une
    ApiError avec le code de la forge : l'écran le dit, il ne montre pas une liste vide."""
    space, _username, token = await space_credentials(conn, crypto, space_id)
    connection = await db_space_repo_connection(conn, space)
    if connection is None:
        raise ApiError("space_not_found", status_code=404)
    strategy = get_strategy(connection.forge)
    repo = strategy.repo_name(connection.url, space.repo_url)
    known = await _known(conn, space_id)
    try:
        async with state.http_client_factory() as client:
            tips = await strategy.list_branch_tips(
                client, connection.url, token or "", repo, BRANCH_PREFIX
            )
            unknown = [t for t in tips if t.name not in known]
            open_prs: dict[str, PullRequest] = {}
            for target in sorted({_target(t.name) for t in unknown} - {""}):
                for pr in await strategy.list_pull_requests(
                    client, connection.url, token or "", repo, target=target
                ):
                    if not pr.from_fork:
                        open_prs[pr.source] = pr
    except ForgeError as exc:
        raise _forge_error(exc) from None

    def url(tip: BranchTip) -> str | None:
        return forge_branch_url(connection.forge, connection.url, repo, tip.name)

    rows: list[dict[str, Any]] = []
    for tip in tips:
        seen = known.get(tip.name)
        if seen is not None:
            if seen.status == PENDING and not seen.disabled:
                continue  # publication en attente : la branche sert encore
            case = AUTHOR_GONE if seen.status == PENDING else SETTLED
            rows.append(_row(tip, case, seen.author, "ossie", seen.pr_url, seen.status, url(tip)))
            continue
        opened = open_prs.get(tip.name)
        if opened is not None:
            rows.append(_row(tip, AUTHOR_GONE, opened.author, "forge", opened.url, None, url(tip)))
        else:
            rows.append(_row(tip, UNKNOWN, tip.author, "forge", None, None, url(tip)))
    return {"branches": rows, "truncated": len(tips) >= MAX_BRANCH_TIPS}


async def _settle_closed(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    publication_id: uuid.UUID,
) -> None:
    """La publication en attente d'un auteur parti est réglée « fermée ». Une copie qui
    ne se réaligne pas laisse la publication en attente : `reconcile` la reprend."""
    publication = await db_get_publication(conn, publication_id)
    if publication is None or publication.status != PENDING:
        return
    access = await branch_access(conn, crypto, space_id, branch_id)
    try:
        await settle_returned(state, conn, access, publication, CLOSED)
    except WorkdirError as exc:
        log.info("abandoned_branch_settle_failed", publication=str(publication_id), code=exc.code)


log = structlog.get_logger(__name__)
AUDIT_TYPE = "space_branch"
# Commentaire laissé sur une PR fermée depuis cette liste.
CLOSE_COMMENT = "Fermée depuis Ossie : branche de publication abandonnée."


async def delete_abandoned_branch(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch: str,
) -> dict[str, Any]:
    """Ferme la PR encore ouverte depuis `branch` puis supprime la branche, avec le jeton
    personnel de `user`. Une branche déjà absente de la forge n'est pas une erreur (rejeu
    sans effet). Refusé : une branche hors de `ossie/`, celle d'une publication en attente
    d'un compte actif, celle dont la publication en attente vient d'être fusionnée."""
    if not branch.startswith(BRANCH_PREFIX) or ".." in branch:
        raise ApiError("abandoned_branch_not_ossie", status_code=409, branch=branch)
    space, _username, _token = await space_credentials(conn, crypto, space_id)
    connection = await db_space_repo_connection(conn, space)
    if connection is None:
        raise ApiError("space_not_found", status_code=404)
    latest = await conn.fetchrow(
        "SELECT p.id, p.branch_id, p.status, p.pr_id, u.disabled_at IS NOT NULL AS disabled "
        "FROM publications p JOIN users u ON u.id = p.user_id "
        "WHERE p.space_id = $1 AND p.personal_branch = $2 ORDER BY p.created_at DESC LIMIT 1",
        space_id,
        branch,
    )
    pending = latest is not None and latest["status"] == PENDING
    if pending and not latest["disabled"]:
        raise ApiError("abandoned_branch_pending", status_code=409, branch=branch)
    personal = await resolve_personal_token(conn, crypto, user.id, space.connection_id)
    if personal is None:
        raise ApiError("abandoned_branch_credential_missing", status_code=409)
    secret = personal.reveal()
    strategy = get_strategy(connection.forge)
    repo = strategy.repo_name(connection.url, space.repo_url)
    closed: list[str] = []
    try:
        async with state.http_client_factory() as client:
            if pending and latest["pr_id"]:
                pr = await strategy.get_pull_request(
                    client, connection.url, secret, repo, latest["pr_id"]
                )
                if pr.state == PR_MERGED:
                    raise ApiError("abandoned_branch_merged", status_code=409, branch=branch)
            target = _target(branch)
            opened = (
                await strategy.list_pull_requests(
                    client, connection.url, secret, repo, target=target
                )
                if target
                else []
            )
            for pr in opened:
                if pr.source == branch and not pr.from_fork:
                    await strategy.close_pull_request(
                        client, connection.url, secret, repo, pr.id, CLOSE_COMMENT
                    )
                    closed.append(pr.url)
            try:
                await strategy.delete_branch(client, connection.url, secret, repo, branch)
                deleted = True
            except ForgeError as exc:
                if exc.code != "forge_branch_not_found":
                    raise
                deleted = False  # déjà supprimée : rien à faire
    except ForgeError as exc:
        raise _forge_error(exc) from None
    if pending:
        await _settle_closed(state, conn, crypto, space_id, latest["branch_id"], latest["id"])
    detail: dict[str, object] = {
        "space_id": str(space_id),
        "space": space.name,
        "branch": branch,
        "closed_pull_requests": closed,
        "already_gone": not deleted,
    }
    async with audited(
        conn, user, DELETED, AUDIT_TYPE, f"{space_id}:{branch}", f"{space.name} · {branch}", detail
    ):
        pass
    return {"branch": branch, "deleted": deleted, "closed_pull_requests": closed}
