"""Les publications par branche personnelle (epic « Publication par branche personnelle
et pull requests », ticket ee6b9813) : ce qui a été publié, comment (fusion immédiate,
pull request, « prête pour la fusion ») et la file des publications en attente d'une
branche, dans l'ordre."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from ossie_studio.drafts.store import DraftObject
from ossie_studio.models import User

PENDING = "pending"
MERGED = "merged"
CLOSED = "closed"
WITHDRAWN = "withdrawn"
OUTCOME_MERGED = "merged"
OUTCOME_PR = "pr"
OUTCOME_READY = "ready"
BRANCH_PREFIX = "ossie/"
_NOT_REF = re.compile(r"[^a-z0-9]+")


def personal_branch(user: User, target_ref: str) -> str:
    """La branche personnelle d'une personne pour une branche de l'espace :
    `ossie/<identifiant>/<branche>`. L'identifiant tient le début du courriel et le
    début de l'identifiant du compte (deux personnes ne partagent jamais une branche) ;
    la branche visée y figure, chaque branche de l'espace ayant ses brouillons."""
    local = _NOT_REF.sub("-", user.email.split("@", 1)[0].lower()).strip("-") or "compte"
    return f"{BRANCH_PREFIX}{local[:32]}-{user.id.hex[:8]}/{target_ref}"


@dataclass(frozen=True)
class Publication:
    id: uuid.UUID
    space_id: uuid.UUID
    branch_id: uuid.UUID
    user_id: uuid.UUID
    personal_branch: str
    target_ref: str
    outcome: str
    status: str
    pr_id: str | None
    pr_url: str | None
    comment: str
    commit_sha: str
    created_at: datetime

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Publication:
        return cls(
            id=row["id"],
            space_id=row["space_id"],
            branch_id=row["branch_id"],
            user_id=row["user_id"],
            personal_branch=row["personal_branch"],
            target_ref=row["target_ref"],
            outcome=row["outcome"],
            status=row["status"],
            pr_id=row["pr_id"],
            pr_url=row["pr_url"],
            comment=row["comment"],
            commit_sha=row["commit_sha"],
            created_at=row["created_at"],
        )

    def payload(self) -> dict[str, object]:
        return {
            "id": str(self.id),
            "branch": self.personal_branch,
            "target": self.target_ref,
            "outcome": self.outcome,
            "status": self.status,
            "pr_id": self.pr_id,
            "pr_url": self.pr_url,
            "comment": self.comment,
            "commit": self.commit_sha,
            "created_at": self.created_at.isoformat(),
        }


async def db_create_publication(
    conn: asyncpg.Connection,
    *,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user_id: uuid.UUID,
    personal_branch: str,
    target_ref: str,
    outcome: str,
    pr_id: str | None,
    pr_url: str | None,
    comment: str,
    commit_sha: str,
) -> Publication:
    status = MERGED if outcome == OUTCOME_MERGED else PENDING
    row = await conn.fetchrow(
        "INSERT INTO publications (space_id, branch_id, user_id, personal_branch, target_ref, "
        "outcome, status, pr_id, pr_url, comment, commit_sha) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) RETURNING *",
        space_id,
        branch_id,
        user_id,
        personal_branch,
        target_ref,
        outcome,
        status,
        pr_id,
        pr_url,
        comment,
        commit_sha,
    )
    assert row is not None
    if status == MERGED:
        await _mark_space_published(conn, space_id)
    return Publication.from_row(row)


async def db_pending_for_user(
    conn: asyncpg.Connection, branch_id: uuid.UUID, user_id: uuid.UUID
) -> Publication | None:
    """La publication en attente de la personne sur cette branche (une au plus)."""
    row = await conn.fetchrow(
        "SELECT * FROM publications WHERE branch_id = $1 AND user_id = $2 AND status = $3",
        branch_id,
        user_id,
        PENDING,
    )
    return Publication.from_row(row) if row else None


async def db_pending_queue(conn: asyncpg.Connection, branch_id: uuid.UUID) -> list[Publication]:
    """La file des publications en attente d'une branche, dans l'ordre de création."""
    rows = await conn.fetch(
        "SELECT * FROM publications WHERE branch_id = $1 AND status = $2 ORDER BY created_at, id",
        branch_id,
        PENDING,
    )
    return [Publication.from_row(r) for r in rows]


async def db_get_publication(
    conn: asyncpg.Connection, publication_id: uuid.UUID
) -> Publication | None:
    row = await conn.fetchrow("SELECT * FROM publications WHERE id = $1", publication_id)
    return Publication.from_row(row) if row else None


async def db_statuses(conn: asyncpg.Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = await conn.fetch("SELECT id, status FROM publications WHERE id = ANY($1::uuid[])", ids)
    return {r["id"]: r["status"] for r in rows}


async def db_save_snapshot(
    conn: asyncpg.Connection, publication_id: uuid.UUID, objects: list[DraftObject]
) -> None:
    """Ce que la publication a publié (ticket e1825225) : base de départ et contenu."""
    await conn.executemany(
        "INSERT INTO publication_objects (publication_id, path, base_blob, content) "
        "VALUES ($1, $2, $3, $4)",
        [(publication_id, o.path, o.base_blob, o.content) for o in objects],
    )


async def db_snapshot(conn: asyncpg.Connection, publication_id: uuid.UUID) -> list[DraftObject]:
    rows = await conn.fetch(
        "SELECT path, base_blob, content FROM publication_objects WHERE publication_id = $1 "
        "ORDER BY path",
        publication_id,
    )
    return [
        DraftObject(
            path=r["path"],
            base_blob=r["base_blob"],
            content=bytes(r["content"]) if r["content"] is not None else None,
        )
        for r in rows
    ]


async def db_settle(conn: asyncpg.Connection, publication_id: uuid.UUID, status: str) -> bool:
    """Règle une publication en attente (fusionnée, refusée, retirée) et oublie ce
    qu'elle avait publié. Rend False si elle n'était plus en attente (déjà réglée par
    une autre requête)."""
    space_id = await conn.fetchval(
        "UPDATE publications SET status = $2, updated_at = now() WHERE id = $1 AND status = $3 "
        "RETURNING space_id",
        publication_id,
        status,
        PENDING,
    )
    if space_id is None:
        return False
    if status == MERGED:
        await _mark_space_published(conn, space_id)
    await conn.execute("DELETE FROM publication_objects WHERE publication_id = $1", publication_id)
    return True


async def _mark_space_published(conn: asyncpg.Connection, space_id: uuid.UUID) -> None:
    """La première publication fusionnée d'un espace, retenue une fois pour toutes sur
    l'espace : la ligne de la publication part avec le compte de son auteur."""
    await conn.execute(
        "UPDATE git_spaces SET first_published_at = now() "
        "WHERE id = $1 AND first_published_at IS NULL",
        space_id,
    )


async def db_space_published(conn: asyncpg.Connection, space_id: uuid.UUID) -> bool:
    """Une publication a déjà été fusionnée dans cet espace, par n'importe qui."""
    return bool(
        await conn.fetchval(
            "SELECT first_published_at IS NOT NULL FROM git_spaces WHERE id = $1", space_id
        )
    )


async def db_branches_with_pending_pr(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> list[uuid.UUID]:
    """Les branches de l'espace dont une PR attend sa fusion sur la forge."""
    rows = await conn.fetch(
        "SELECT DISTINCT branch_id FROM publications "
        "WHERE space_id = $1 AND status = $2 AND outcome = $3",
        space_id,
        PENDING,
        OUTCOME_PR,
    )
    return [r["branch_id"] for r in rows]


async def db_mark_merged_at_once(
    conn: asyncpg.Connection, publication_id: uuid.UUID
) -> Publication | None:
    """La publication a été fusionnée par la forge dans la foulée de sa publication : son
    issue le dit (`merged`). Elle est d'abord enregistrée en attente avec sa PR (ticket
    c0e5d9c0) ; sans cette écriture, la réponse de « Publier » et l'historique diraient
    `pr` là où ils disaient `merged`. Rend la ligne, ou None si elle n'est pas réglée
    comme fusionnée."""
    row = await conn.fetchrow(
        "UPDATE publications SET outcome = $2, updated_at = now() "
        "WHERE id = $1 AND status = $3 RETURNING *",
        publication_id,
        OUTCOME_MERGED,
        MERGED,
    )
    return Publication.from_row(row) if row else None


async def db_due_for_check(
    conn: asyncpg.Connection, branch_id: uuid.UUID, every_seconds: int
) -> list[Publication]:
    """Les PR en attente d'une branche dont l'état n'a pas été relu sur la forge depuis
    `every_seconds` ; marquées relues."""
    rows = await conn.fetch(
        "UPDATE publications SET checked_at = now() "
        "WHERE branch_id = $1 AND status = $2 AND outcome = 'pr' AND pr_id IS NOT NULL "
        "AND (checked_at IS NULL OR checked_at < now() - make_interval(secs => $3)) "
        "RETURNING *",
        branch_id,
        PENDING,
        every_seconds,
    )
    return [Publication.from_row(r) for r in rows]


async def db_set_pull_request(
    conn: asyncpg.Connection, publication_id: uuid.UUID, pr_id: str, pr_url: str
) -> None:
    """Une branche « prête pour la fusion » devient une PR, ouverte par le relecteur."""
    await conn.execute(
        "UPDATE publications SET outcome = 'pr', pr_id = $2, pr_url = $3, updated_at = now() "
        "WHERE id = $1",
        publication_id,
        pr_id,
        pr_url,
    )


async def db_file_counts(conn: asyncpg.Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    rows = await conn.fetch(
        "SELECT publication_id, count(*) AS n FROM publication_objects "
        "WHERE publication_id = ANY($1::uuid[]) GROUP BY publication_id",
        ids,
    )
    return {r["publication_id"]: r["n"] for r in rows}
