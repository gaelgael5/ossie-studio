"""Table `branch_watches` : réglage et état des flux surveillés (ticket ccb505f1)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

KIND_SOURCE = "source"
KIND_SPACE = "space"

# Une vérification toutes les 4 heures par défaut, jamais plus souvent que toutes les
# 15 minutes (la forge n'est pas un service à interroger en boucle).
DEFAULT_INTERVAL_MINUTES = 240
MIN_INTERVAL_MINUTES = 15

STATUS_NEVER = "never_checked"
STATUS_OK = "ok"
STATUS_ERROR = "error"


def same_address(entrusted: str | None, current: str) -> bool:
    """Le jeton de flux confié à `entrusted` peut-il partir vers `current` ? Même adresse
    à la barre finale près, comme 381fa462 pour le secret d'une connexion. Ticket
    e88b2f7b : un flux sans adresse retenue (connexion introuvable à la migration) ne
    l'envoie nulle part, plutôt que de le supposer confié à l'adresse du moment."""
    if entrusted is None:
        return False
    return entrusted.strip().rstrip("/") == current.strip().rstrip("/")


@dataclass(frozen=True)
class BranchWatch:
    id: uuid.UUID
    space_id: uuid.UUID
    kind: str
    source_slug: str
    label: str
    enabled: bool
    interval_minutes: int
    feed_secret_slug: str | None
    # Adresse à laquelle le jeton de flux a été confié (ticket e88b2f7b, `same_address`).
    feed_url: str | None
    connection_slug: str
    repository: str
    branch: str
    known_commit: str | None
    remote_commit: str | None
    behind_by: int | None
    last_status: str
    last_error_code: str | None
    last_checked_at: datetime | None
    next_check_at: datetime | None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> BranchWatch:
        return cls(
            id=row["id"],
            space_id=row["space_id"],
            kind=row["kind"],
            source_slug=row["source_slug"],
            label=row["label"],
            enabled=row["enabled"],
            interval_minutes=row["interval_minutes"],
            feed_secret_slug=row["feed_secret_slug"],
            feed_url=row["feed_url"],
            connection_slug=row["connection_slug"],
            repository=row["repository"],
            branch=row["branch"],
            known_commit=row["known_commit"],
            remote_commit=row["remote_commit"],
            behind_by=row["behind_by"],
            last_status=row["last_status"],
            last_error_code=row["last_error_code"],
            last_checked_at=row["last_checked_at"],
            next_check_at=row["next_check_at"],
        )

    @property
    def outdated(self) -> bool:
        """« À mettre à jour » : la forge a une tête que la copie connue n'a pas. Le
        signalement tient tant que la copie n'a pas rejoint cette tête (collecte, mise
        à jour de l'espace), même si une vérification suivante échoue."""
        return bool(
            self.enabled
            and self.remote_commit
            and self.known_commit
            and self.remote_commit != self.known_commit
        )


async def db_get_watch(
    conn: asyncpg.Connection, space_id: uuid.UUID, kind: str, source_slug: str = ""
) -> BranchWatch | None:
    row = await conn.fetchrow(
        "SELECT * FROM branch_watches WHERE space_id = $1 AND kind = $2 AND source_slug = $3",
        space_id,
        kind,
        source_slug,
    )
    return BranchWatch.from_row(row) if row is not None else None


async def db_get_watch_by_id(conn: asyncpg.Connection, watch_id: uuid.UUID) -> BranchWatch | None:
    row = await conn.fetchrow("SELECT * FROM branch_watches WHERE id = $1", watch_id)
    return BranchWatch.from_row(row) if row is not None else None


async def db_list_watches(
    conn: asyncpg.Connection, *, kind: str, space_id: uuid.UUID | None = None
) -> list[BranchWatch]:
    """Les flux d'une sorte, pour un espace ou pour tous (badges des listes)."""
    if space_id is None:
        rows = await conn.fetch("SELECT * FROM branch_watches WHERE kind = $1", kind)
    else:
        rows = await conn.fetch(
            "SELECT * FROM branch_watches WHERE kind = $1 AND space_id = $2", kind, space_id
        )
    return [BranchWatch.from_row(row) for row in rows]


async def db_list_due(conn: asyncpg.Connection, now: datetime) -> list[BranchWatch]:
    """Flux actifs dont l'heure de vérification est passée (ou jamais posée)."""
    rows = await conn.fetch(
        "SELECT * FROM branch_watches WHERE enabled "
        "AND (next_check_at IS NULL OR next_check_at <= $1) ORDER BY next_check_at NULLS FIRST",
        now,
    )
    return [BranchWatch.from_row(row) for row in rows]


async def db_list_outdated(conn: asyncpg.Connection) -> list[tuple[BranchWatch, str]]:
    """Flux à mettre à jour, avec le nom de leur espace (indicateur global)."""
    rows = await conn.fetch(
        "SELECT w.*, s.name AS space_name FROM branch_watches w "
        "JOIN git_spaces s ON s.id = w.space_id "
        "WHERE w.enabled AND w.remote_commit IS NOT NULL AND w.known_commit IS NOT NULL "
        "AND w.remote_commit <> w.known_commit ORDER BY s.name, w.kind DESC, w.label"
    )
    return [(BranchWatch.from_row(row), str(row["space_name"])) for row in rows]


async def db_save_settings(
    conn: asyncpg.Connection,
    *,
    space_id: uuid.UUID,
    kind: str,
    source_slug: str,
    label: str,
    enabled: bool,
    interval_minutes: int,
    feed_secret_slug: str | None,
    feed_url: str | None,
    connection_slug: str,
    repository: str,
    branch: str,
    next_check_at: datetime | None,
) -> BranchWatch:
    """Crée ou modifie le réglage d'un flux ; son état (commits, dernier résultat) est
    gardé. `feed_url` : l'adresse de la connexion à laquelle le jeton est confié par ce
    réglage (None sans jeton)."""
    row = await conn.fetchrow(
        "INSERT INTO branch_watches (space_id, kind, source_slug, label, enabled, "
        "interval_minutes, feed_secret_slug, feed_url, connection_slug, repository, branch, "
        "next_check_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12) "
        "ON CONFLICT (space_id, kind, source_slug) DO UPDATE SET label = EXCLUDED.label, "
        "enabled = EXCLUDED.enabled, interval_minutes = EXCLUDED.interval_minutes, "
        "feed_secret_slug = EXCLUDED.feed_secret_slug, feed_url = EXCLUDED.feed_url, "
        "connection_slug = EXCLUDED.connection_slug, repository = EXCLUDED.repository, "
        "branch = EXCLUDED.branch, next_check_at = EXCLUDED.next_check_at, updated_at = now() "
        "RETURNING *",
        space_id,
        kind,
        source_slug,
        label,
        enabled,
        interval_minutes,
        feed_secret_slug,
        feed_url if feed_secret_slug else None,
        connection_slug,
        repository,
        branch,
        next_check_at,
    )
    return BranchWatch.from_row(row)


async def db_drop_feed_token(
    conn: asyncpg.Connection, watch_id: uuid.UUID, entrusted: str | None
) -> None:
    """Retire le jeton de flux (et son adresse) : il est à ressaisir. Ticket e88b2f7b :
    l'adresse de la connexion a changé depuis qu'il a été confié à `entrusted`. Seulement
    si le flux porte encore cette adresse : un jeton ressaisi entre la lecture du flux
    et ce retrait, pour la nouvelle adresse, n'est pas effacé."""
    await conn.execute(
        "UPDATE branch_watches SET feed_secret_slug = NULL, feed_url = NULL, "
        "updated_at = now() WHERE id = $1 AND feed_url IS NOT DISTINCT FROM $2",
        watch_id,
        entrusted,
    )


async def db_record_success(
    conn: asyncpg.Connection,
    watch_id: uuid.UUID,
    *,
    known: str | None,
    remote: str,
    behind_by: int | None,
    checked_at: datetime,
    next_check_at: datetime,
) -> None:
    await conn.execute(
        "UPDATE branch_watches SET known_commit = $2, remote_commit = $3, behind_by = $4, "
        "last_status = 'ok', last_error_code = NULL, last_checked_at = $5, "
        "next_check_at = $6, updated_at = now() WHERE id = $1",
        watch_id,
        known,
        remote,
        behind_by,
        checked_at,
        next_check_at,
    )


async def db_record_failure(
    conn: asyncpg.Connection,
    watch_id: uuid.UUID,
    *,
    known: str | None,
    code: str,
    checked_at: datetime,
    next_check_at: datetime,
) -> None:
    """Échec d'une vérification : la cause est gardée, la tête distante déjà lue aussi
    (un signalement acquis ne se perd pas sur une panne de la forge), et le flux attend
    l'intervalle suivant avant toute nouvelle tentative."""
    await conn.execute(
        "UPDATE branch_watches SET known_commit = COALESCE($2, known_commit), "
        "last_status = 'error', last_error_code = $3, last_checked_at = $4, "
        "next_check_at = $5, updated_at = now() WHERE id = $1",
        watch_id,
        known,
        code,
        checked_at,
        next_check_at,
    )


async def db_align_known(conn: asyncpg.Connection, watch_id: uuid.UUID, commit: str) -> bool:
    """La copie locale a rejoint la forge au commit `commit` (collecte, mise à jour de
    l'espace, publication) : c'est aussi la tête distante à cet instant. Le signalement
    tombe. Rend True si quelque chose a changé."""
    result: str = await conn.execute(
        "UPDATE branch_watches SET known_commit = $2, remote_commit = $2, behind_by = 0, "
        "updated_at = now() WHERE id = $1 AND known_commit IS DISTINCT FROM $2",
        watch_id,
        commit,
    )
    return result != "UPDATE 0"


async def db_record_collect(
    conn: asyncpg.Connection,
    *,
    space_id: uuid.UUID,
    source_slug: str,
    commit: str,
    connection_slug: str,
    repository: str,
    branch: str,
) -> None:
    """Après la collecte d'une source Git : la copie est au commit collecté, qui est la
    tête de la branche à cet instant ; la cible suit le manifeste collecté. Sans flux
    réglé pour cette source, rien n'est écrit."""
    # Ticket ef4ca39b : le jeton de flux ne suit la nouvelle connexion que vers la même
    # adresse (barre finale près, comme 381fa462). Vers un autre hôte il est retiré, à
    # ressaisir (la vérification rend `watch_feed_token_missing`) : le garder l'enverrait
    # chez l'opérateur de l'autre connexion, sans que personne l'ait choisi pour elle.
    # Ticket e88b2f7b : la comparaison se fait avec l'adresse à laquelle le jeton a été
    # confié (`feed_url`), pas avec l'adresse actuelle de l'ancienne connexion, qui a pu
    # être modifiée entre-temps (même connexion, autre adresse).
    await conn.execute(
        "UPDATE branch_watches SET known_commit = $3, remote_commit = $3, behind_by = 0, "
        "feed_secret_slug = CASE WHEN rtrim(feed_url, '/') = "
        "(SELECT rtrim(url, '/') FROM connections WHERE slug = $4 AND space_id IS NULL) "
        "THEN feed_secret_slug END, "
        "feed_url = CASE WHEN rtrim(feed_url, '/') = "
        "(SELECT rtrim(url, '/') FROM connections WHERE slug = $4 AND space_id IS NULL) "
        "THEN feed_url END, "
        "connection_slug = $4, repository = $5, branch = $6, updated_at = now() "
        "WHERE space_id = $1 AND kind = 'source' AND source_slug = $2",
        space_id,
        source_slug,
        commit,
        connection_slug,
        repository,
        branch,
    )


async def db_delete_source_watch(
    conn: asyncpg.Connection, space_id: uuid.UUID, source_slug: str
) -> None:
    await conn.execute(
        "DELETE FROM branch_watches WHERE space_id = $1 AND kind = 'source' AND source_slug = $2",
        space_id,
        source_slug,
    )
