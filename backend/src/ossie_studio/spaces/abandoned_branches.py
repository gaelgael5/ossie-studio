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
de Gael), pour les trois cas."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.api.branches import space_credentials
from ossie_studio.connections.space_connections import db_space_repo_connection
from ossie_studio.crypto import CryptoService
from ossie_studio.drafts.publications import BRANCH_PREFIX, PENDING
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import MAX_BRANCH_TIPS, BranchTip, ForgeError, PullRequest
from ossie_studio.forges.links import forge_branch_url
from ossie_studio.forges.registry import get_strategy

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
    status = {"connection_token_invalid": 403, "forge_permission_denied": 403}.get(exc.code, 502)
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
