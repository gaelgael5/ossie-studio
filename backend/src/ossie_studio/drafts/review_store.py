"""Le traitement d'une publication en attente, côté stockage (ticket 64a91c1c) : qui
traite, depuis quand, et ce qui a été chargé dans son brouillon. Le bail expire sans
activité (`REVIEW_LEASE_SECONDS`) : un autre relecteur peut alors reprendre."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

# Un traitement sans activité (page fermée, backend tombé) se relâche au bout de ce
# délai ; la page de traitement le renouvelle tant qu'elle est ouverte, et chaque
# enregistrement du relecteur dans son brouillon de la branche aussi (ticket 0e6d9c61).
REVIEW_LEASE_SECONDS = 600

_SELECT = (
    "SELECT r.*, coalesce(nullif(u.display_name, ''), u.email) AS reviewer_name, "
    "r.heartbeat_at > now() - make_interval(secs => $2) AS fresh "
    "FROM publication_reviews r JOIN users u ON u.id = r.reviewer_id "
)


@dataclass(frozen=True)
class Review:
    publication_id: uuid.UUID
    reviewer_id: uuid.UUID
    reviewer_name: str
    draft_id: uuid.UUID | None
    loaded: dict[str, str | None]
    head: str
    started_at: datetime
    fresh: bool

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Review:
        loaded = row["loaded"]
        return cls(
            publication_id=row["publication_id"],
            reviewer_id=row["reviewer_id"],
            reviewer_name=row["reviewer_name"],
            draft_id=row["draft_id"],
            loaded=json.loads(loaded) if isinstance(loaded, str) else dict(loaded or {}),
            head=row["head"],
            started_at=row["started_at"],
            fresh=bool(row["fresh"]),
        )


async def db_get_review(conn: asyncpg.Connection, publication_id: uuid.UUID) -> Review | None:
    row = await conn.fetchrow(
        _SELECT + "WHERE r.publication_id = $1", publication_id, REVIEW_LEASE_SECONDS
    )
    return Review.from_row(row) if row else None


async def db_reviews(conn: asyncpg.Connection, ids: list[uuid.UUID]) -> dict[uuid.UUID, Review]:
    rows = await conn.fetch(
        _SELECT + "WHERE r.publication_id = ANY($1::uuid[])", ids, REVIEW_LEASE_SECONDS
    )
    return {r["publication_id"]: Review.from_row(r) for r in rows}


async def db_review_of(
    conn: asyncpg.Connection, reviewer_id: uuid.UUID, branch_id: uuid.UUID
) -> Review | None:
    """Le traitement que la personne tient sur cette branche (bail expiré compris :
    elle le reprend tant que personne d'autre ne l'a pris)."""
    row = await conn.fetchrow(
        _SELECT + "JOIN publications p ON p.id = r.publication_id "
        "WHERE r.reviewer_id = $1 AND p.branch_id = $3 AND p.status = 'pending'",
        reviewer_id,
        REVIEW_LEASE_SECONDS,
        branch_id,
    )
    return Review.from_row(row) if row else None


async def db_claim(
    conn: asyncpg.Connection, publication_id: uuid.UUID, reviewer_id: uuid.UUID
) -> tuple[bool, Review | None]:
    """Prend le traitement : (pris ?, traitement précédent). Refus si quelqu'un d'autre
    le tient avec un bail en cours ; un bail expiré se reprend."""
    async with conn.transaction():
        await conn.execute("SELECT 1 FROM publications WHERE id = $1 FOR UPDATE", publication_id)
        previous = await db_get_review(conn, publication_id)
        if previous is not None and previous.reviewer_id != reviewer_id and previous.fresh:
            return False, previous
        await conn.execute(
            "INSERT INTO publication_reviews (publication_id, reviewer_id) VALUES ($1, $2) "
            "ON CONFLICT (publication_id) DO UPDATE SET reviewer_id = EXCLUDED.reviewer_id, "
            "draft_id = NULL, loaded = '{}'::jsonb, head = '', started_at = now(), "
            "heartbeat_at = now()",
            publication_id,
            reviewer_id,
        )
    return True, previous


async def db_save_loaded(
    conn: asyncpg.Connection,
    publication_id: uuid.UUID,
    draft_id: uuid.UUID | None,
    loaded: dict[str, str | None],
    head: str,
) -> None:
    await conn.execute(
        "UPDATE publication_reviews SET draft_id = $2, loaded = $3::jsonb, head = $4, "
        "heartbeat_at = now() WHERE publication_id = $1",
        publication_id,
        draft_id,
        json.dumps(loaded),
        head,
    )


async def db_save_corrected(
    conn: asyncpg.Connection, publication_id: uuid.UUID, loaded: dict[str, str | None], head: str
) -> None:
    """Après des corrections poussées : le contenu chargé et la tête, sans toucher au
    brouillon de traitement retenu (ticket 45250f63 : il a pu être recréé, et repris par
    `drafts.store._claim_for_review`, pendant que les corrections partaient)."""
    await conn.execute(
        "UPDATE publication_reviews SET loaded = $2::jsonb, head = $3, heartbeat_at = now() "
        "WHERE publication_id = $1",
        publication_id,
        json.dumps(loaded),
        head,
    )


async def db_touch(
    conn: asyncpg.Connection, publication_id: uuid.UUID, reviewer_id: uuid.UUID
) -> bool:
    """Renouvelle le bail ; False si la personne ne tient plus le traitement."""
    done: str = await conn.execute(
        "UPDATE publication_reviews SET heartbeat_at = now() "
        "WHERE publication_id = $1 AND reviewer_id = $2",
        publication_id,
        reviewer_id,
    )
    return done != "UPDATE 0"


async def db_renew_reviews_of(
    conn: asyncpg.Connection, reviewer_id: uuid.UUID, branch_id: uuid.UUID
) -> int:
    """Renouvelle le bail des traitements que la personne tient sur cette branche ; rend
    leur nombre (0 le plus souvent : elle ne traite rien)."""
    done: str = await conn.execute(
        "UPDATE publication_reviews r SET heartbeat_at = now() FROM publications p "
        "WHERE r.reviewer_id = $1 AND p.id = r.publication_id AND p.branch_id = $2 "
        "AND p.status = 'pending'",
        reviewer_id,
        branch_id,
    )
    return int(done.split()[-1])


async def db_delete_review(conn: asyncpg.Connection, publication_id: uuid.UUID) -> None:
    await conn.execute("DELETE FROM publication_reviews WHERE publication_id = $1", publication_id)
