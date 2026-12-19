"""Stockage du brouillon personnel : seulement les objets modifiés.

Règles (feature « Brouillon personnel ») :
- l'empreinte de base d'un objet est figée à sa **première** modification ;
- un objet revenu à son contenu de base sort du brouillon (géré par l'appelant,
  qui ne remonte que les objets qui diffèrent de la tête publiée) ;
- un brouillon vide disparaît.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath

import asyncpg
import structlog

from ossie_studio.tree_guard import names_git_dir

log = structlog.get_logger(__name__)

# Au-delà, un objet n'est pas stocké : refus nommé plutôt qu'une base qui enfle.
DRAFT_OBJECT_MAX_BYTES = 20 * 1024 * 1024

# Longueur maximale du commentaire du commit (contrainte ck_draft_commit_message).
COMMIT_MESSAGE_MAX = 5000


class DraftPathError(Exception):
    """Chemin hors du dépôt (absolu, `..`) ou qui passe par un dossier `.git`."""


class DraftObjectTooLargeError(Exception):
    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


@dataclass(frozen=True)
class DraftObject:
    path: str
    base_blob: str | None  # None = créé par le brouillon
    content: bytes | None  # None = supprimé par le brouillon

    @property
    def state(self) -> str:
        if self.content is None:
            return "deleted"
        return "created" if self.base_blob is None else "modified"


@dataclass(frozen=True)
class DraftChange:
    """Un objet qui diffère de la tête publiée, tel que vu dans la vue de
    l'utilisateur après une écriture. `current_blob` : blob du même chemin à la
    tête publiée (None s'il n'y existe pas)."""

    path: str
    current_blob: str | None
    content: bytes | None


@dataclass(frozen=True)
class Draft:
    id: uuid.UUID
    user_id: uuid.UUID
    space_id: uuid.UUID
    branch_id: uuid.UUID
    base_commit: str
    revision: int
    updated_at: datetime
    # Commentaire du commit de la prochaine publication (page de publication ou agent).
    commit_message: str = ""

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Draft:
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            space_id=row["space_id"],
            branch_id=row["branch_id"],
            base_commit=row["base_commit"],
            revision=row["revision"],
            updated_at=row["updated_at"],
            commit_message=row["commit_message"],
        )


def validate_draft_path(path: str) -> str:
    """Un chemin relatif au dépôt, sans remontée ni dossier `.git` à aucun niveau ;
    sinon DraftPathError. Un `.git` plus bas que la racine est un dépôt imbriqué, que git
    examine et dont il exécute la configuration à la publication (`names_git_dir`)."""
    if not path or path.startswith("/") or "\\" in path or "//" in path:
        raise DraftPathError(path)
    parts = PurePosixPath(path).parts
    if any(part in ("..", ".", "") for part in parts) or names_git_dir(path):
        raise DraftPathError(path)
    return path


async def db_get_draft(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID
) -> Draft | None:
    row = await conn.fetchrow(
        "SELECT * FROM drafts WHERE user_id = $1 AND branch_id = $2", user_id, branch_id
    )
    return Draft.from_row(row) if row is not None else None


async def db_get_draft_with_objects(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID
) -> Draft | None:
    """Le brouillon s'il a au moins un objet. Ticket a89957b6 : une fusion d'avant la
    correction a pu laisser en base un brouillon sans objet ; les lecteurs qui en
    déduisent « la personne a des modifications » le tiennent pour absent plutôt que
    d'attendre une écriture qui le nettoie (aucun geste de l'écran n'en fait)."""
    row = await conn.fetchrow(
        "SELECT * FROM drafts d WHERE d.user_id = $1 AND d.branch_id = $2 "
        "AND EXISTS (SELECT 1 FROM draft_objects o WHERE o.draft_id = d.id)",
        user_id,
        branch_id,
    )
    return Draft.from_row(row) if row is not None else None


async def db_list_objects(conn: asyncpg.Connection, draft_id: uuid.UUID) -> list[DraftObject]:
    rows = await conn.fetch(
        "SELECT path, base_blob, content FROM draft_objects WHERE draft_id = $1 ORDER BY path",
        draft_id,
    )
    return [
        DraftObject(
            path=r["path"],
            base_blob=r["base_blob"],
            content=bytes(r["content"]) if r["content"] is not None else None,
        )
        for r in rows
    ]


async def db_list_object_states(
    conn: asyncpg.Connection, draft_id: uuid.UUID
) -> list[tuple[str, str]]:
    """(chemin, état) des objets d'un brouillon, sans charger leur contenu : la
    vue « Modifications » liste des milliers de fichiers après une collecte."""
    rows = await conn.fetch(
        "SELECT path, base_blob IS NULL AS created, content IS NULL AS deleted "
        "FROM draft_objects WHERE draft_id = $1 ORDER BY path",
        draft_id,
    )
    return [
        (r["path"], "deleted" if r["deleted"] else "created" if r["created"] else "modified")
        for r in rows
    ]


async def _claim_for_review(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID, draft_id: uuid.UUID
) -> None:
    """Ticket 45250f63 : un brouillon créé pendant que la personne traite une publication
    de la branche est son brouillon de traitement, si celui qui avait été chargé a disparu
    (fusion « publié » ou correction qui ramène tout au publié) ou n'a jamais existé.
    `end_review` le reconnaît alors et le vide à la fin du traitement. Un brouillon d'une
    autre personne, ou d'une autre branche, n'est jamais pris ; le brouillon chargé, tant
    qu'il existe, reste le seul brouillon de la personne sur la branche (ticket 64a91c1c)."""
    await conn.execute(
        "UPDATE publication_reviews r SET draft_id = $3 FROM publications p "
        "WHERE r.publication_id = p.id AND r.reviewer_id = $1 AND p.branch_id = $2 "
        "AND (r.draft_id IS NULL OR NOT EXISTS (SELECT 1 FROM drafts d WHERE d.id = r.draft_id))",
        user_id,
        branch_id,
        draft_id,
    )


async def db_replace_draft(
    conn: asyncpg.Connection,
    *,
    user_id: uuid.UUID,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    head_commit: str,
    changes: list[DraftChange],
) -> Draft | None:
    """Remplace le contenu du brouillon par `changes` (tous les objets qui
    diffèrent de la tête publiée après l'écriture). Garde l'empreinte de base
    d'un objet déjà présent ; fige celle d'un nouvel objet sur la tête publiée.
    Rend le brouillon, ou None s'il est désormais vide (et supprimé)."""
    for change in changes:
        validate_draft_path(change.path)
        if change.content is not None and len(change.content) > DRAFT_OBJECT_MAX_BYTES:
            raise DraftObjectTooLargeError(change.path)
    async with conn.transaction():
        draft = await db_get_draft(conn, user_id, branch_id)
        if not changes:
            if draft is not None:
                await conn.execute("DELETE FROM drafts WHERE id = $1", draft.id)
            return None
        if draft is None:
            row = await conn.fetchrow(
                "INSERT INTO drafts (user_id, space_id, branch_id, base_commit) "
                "VALUES ($1, $2, $3, $4) RETURNING *",
                user_id,
                space_id,
                branch_id,
                head_commit,
            )
            draft = Draft.from_row(row)
            await _claim_for_review(conn, user_id, branch_id, draft.id)
            known: dict[str, str | None] = {}
        else:
            rows = await conn.fetch(
                "SELECT path, base_blob FROM draft_objects WHERE draft_id = $1", draft.id
            )
            known = {r["path"]: r["base_blob"] for r in rows}
        wanted = {c.path for c in changes}
        gone = [path for path in known if path not in wanted]
        if gone:
            await conn.execute(
                "DELETE FROM draft_objects WHERE draft_id = $1 AND path = ANY($2::text[])",
                draft.id,
                gone,
            )
        for change in changes:
            base = known[change.path] if change.path in known else change.current_blob
            if change.content is None and base is None:
                # Créé puis supprimé dans le brouillon : rien à garder.
                await conn.execute(
                    "DELETE FROM draft_objects WHERE draft_id = $1 AND path = $2",
                    draft.id,
                    change.path,
                )
                continue
            await conn.execute(
                "INSERT INTO draft_objects (draft_id, path, base_blob, content) "
                "VALUES ($1, $2, $3, $4) ON CONFLICT (draft_id, path) "
                "DO UPDATE SET content = EXCLUDED.content",
                draft.id,
                change.path,
                base,
                change.content,
            )
        if not await conn.fetchval("SELECT 1 FROM draft_objects WHERE draft_id = $1", draft.id):
            await conn.execute("DELETE FROM drafts WHERE id = $1", draft.id)
            return None
        row = await conn.fetchrow(
            "UPDATE drafts SET revision = revision + 1, updated_at = now() WHERE id = $1 "
            "RETURNING *",
            draft.id,
        )
    log.info("draft_updated", draft_id=str(draft.id), objects=len(changes))
    return Draft.from_row(row)


async def db_set_objects(
    conn: asyncpg.Connection,
    *,
    user_id: uuid.UUID,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    head_commit: str,
    objects: list[DraftObject],
) -> Draft | None:
    """Remplace d'un bloc tous les objets du brouillon, **empreintes de base
    comprises** (mise de côté, rappel, publication fusionnée ou refusée, ticket
    e1825225). Rend le brouillon, ou None s'il est désormais vide (et supprimé)."""
    for obj in objects:
        validate_draft_path(obj.path)
        if obj.content is not None and len(obj.content) > DRAFT_OBJECT_MAX_BYTES:
            raise DraftObjectTooLargeError(obj.path)
    async with conn.transaction():
        draft = await db_get_draft(conn, user_id, branch_id)
        kept = [o for o in objects if not (o.content is None and o.base_blob is None)]
        if not kept:
            if draft is not None:
                await conn.execute("DELETE FROM drafts WHERE id = $1", draft.id)
            return None
        if draft is None:
            row = await conn.fetchrow(
                "INSERT INTO drafts (user_id, space_id, branch_id, base_commit) "
                "VALUES ($1, $2, $3, $4) RETURNING *",
                user_id,
                space_id,
                branch_id,
                head_commit,
            )
            draft = Draft.from_row(row)
            await _claim_for_review(conn, user_id, branch_id, draft.id)
        await conn.execute(
            "DELETE FROM draft_objects WHERE draft_id = $1 AND NOT (path = ANY($2::text[]))",
            draft.id,
            [o.path for o in kept],
        )
        await conn.executemany(
            "INSERT INTO draft_objects (draft_id, path, base_blob, content) "
            "VALUES ($1, $2, $3, $4) ON CONFLICT (draft_id, path) "
            "DO UPDATE SET base_blob = EXCLUDED.base_blob, content = EXCLUDED.content",
            [(draft.id, o.path, o.base_blob, o.content) for o in kept],
        )
        row = await conn.fetchrow(
            "UPDATE drafts SET revision = revision + 1, updated_at = now() WHERE id = $1 "
            "RETURNING *",
            draft.id,
        )
    log.info("draft_objects_set", draft_id=str(draft.id), objects=len(kept))
    return Draft.from_row(row)


async def db_rebase_object(
    conn: asyncpg.Connection,
    draft_id: uuid.UUID,
    path: str,
    new_base_blob: str | None,
    content: bytes | None,
) -> None:
    """Après une fusion : nouvelle base (version publiée actuelle) et contenu
    réconcilié. Contenu None + base None : l'objet sort du brouillon, et le brouillon
    avec lui s'il n'a plus d'objet."""
    async with conn.transaction():
        if content is None and new_base_blob is None:
            await conn.execute(
                "DELETE FROM draft_objects WHERE draft_id = $1 AND path = $2", draft_id, path
            )
            # Ticket a89957b6 : « un brouillon vide disparaît » vaut aussi après une
            # fusion. L'existence du brouillon dit partout « cette personne a des
            # modifications » ; laissé vide, il bloquait la file (`draft_not_empty`).
            if not await conn.fetchval("SELECT 1 FROM draft_objects WHERE draft_id = $1", draft_id):
                await conn.execute("DELETE FROM drafts WHERE id = $1", draft_id)
                return
        else:
            await conn.execute(
                "INSERT INTO draft_objects (draft_id, path, base_blob, content) "
                "VALUES ($1, $2, $3, $4) ON CONFLICT (draft_id, path) "
                "DO UPDATE SET base_blob = EXCLUDED.base_blob, content = EXCLUDED.content",
                draft_id,
                path,
                new_base_blob,
                content,
            )
        await conn.execute(
            "UPDATE drafts SET revision = revision + 1, updated_at = now() WHERE id = $1",
            draft_id,
        )


async def db_delete_draft(conn: asyncpg.Connection, draft_id: uuid.UUID) -> None:
    await conn.execute("DELETE FROM drafts WHERE id = $1", draft_id)


def clean_commit_message(message: str) -> str:
    """Fins de ligne à la Unix ; le texte reste tel que saisi (la publication l'élague)."""
    return message.replace("\r\n", "\n").replace("\r", "\n")


async def db_set_commit_message(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID, message: str
) -> Draft | None:
    """Remplace le commentaire du commit du brouillon. None : pas de brouillon (rien à
    publier, donc pas de commentaire). Ni la révision ni la date ne bougent : le contenu
    à publier, lui, n'a pas changé."""
    row = await conn.fetchrow(
        "UPDATE drafts SET commit_message = $3 WHERE user_id = $1 AND branch_id = $2 RETURNING *",
        user_id,
        branch_id,
        message,
    )
    return Draft.from_row(row) if row is not None else None


async def db_clear_commit_message(conn: asyncpg.Connection, draft_id: uuid.UUID) -> None:
    """Après une publication : elle garde son commentaire, le brouillon repart à vide."""
    await conn.execute("UPDATE drafts SET commit_message = '' WHERE id = $1", draft_id)


async def db_restore_commit_message(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID, message: str
) -> None:
    """Le contenu d'une publication refusée, fermée ou retirée revient au brouillon : son
    commentaire aussi, sauf si la personne en a déjà écrit un autre depuis."""
    await conn.execute(
        "UPDATE drafts SET commit_message = $3 "
        "WHERE user_id = $1 AND branch_id = $2 AND commit_message = ''",
        user_id,
        branch_id,
        clean_commit_message(message)[:COMMIT_MESSAGE_MAX],
    )


async def db_decisions(conn: asyncpg.Connection, draft_id: uuid.UUID, kind: str) -> dict[str, str]:
    """Décisions d'un type sur le brouillon : clé → empreinte au moment de la décision."""
    rows = await conn.fetch(
        "SELECT key, fingerprint FROM draft_decisions WHERE draft_id = $1 AND kind = $2",
        draft_id,
        kind,
    )
    return {r["key"]: r["fingerprint"] for r in rows}


async def db_decision_agents(
    conn: asyncpg.Connection, draft_id: uuid.UUID, kind: str
) -> dict[str, str]:
    """Décisions d'un type prises par un agent pour la personne : clé → agent."""
    rows = await conn.fetch(
        "SELECT key, via FROM draft_decisions "
        "WHERE draft_id = $1 AND kind = $2 AND via IS NOT NULL",
        draft_id,
        kind,
    )
    return {r["key"]: r["via"] for r in rows}


async def db_set_decision(
    conn: asyncpg.Connection,
    draft_id: uuid.UUID,
    kind: str,
    key: str,
    fingerprint: str,
    *,
    via: str | None = None,
) -> None:
    """Pose (ou renouvelle) une décision. `via` : l'agent qui l'a prise pour la
    personne ; None quand c'est la personne (une décision reprise par elle
    efface la mention de l'agent)."""
    await conn.execute(
        "INSERT INTO draft_decisions (draft_id, kind, key, fingerprint, via) "
        "VALUES ($1, $2, $3, $4, $5) "
        "ON CONFLICT (draft_id, kind, key) DO UPDATE SET fingerprint = EXCLUDED.fingerprint, "
        "via = EXCLUDED.via, created_at = now()",
        draft_id,
        kind,
        key,
        fingerprint,
        via,
    )


def git_blob_sha(content: bytes) -> str:
    """Empreinte Git d'un contenu (blob), sans passer par git."""
    import hashlib

    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()
