"""Vérification des flux surveillés (ticket ccb505f1).

La forge n'est jamais appelée ici en direct : la lecture de la tête d'une branche est une
capacité du contrat des forges (`ForgeStrategy.branch_head`), une implémentation par
forge. Aucun jeton ne sort de ce module : ni dans les journaux (une ligne par échec, avec
son code), ni dans les réponses.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import asyncpg
import httpx
import structlog

from ossie_studio.branch_watch.store import (
    DEFAULT_INTERVAL_MINUTES,
    KIND_SOURCE,
    KIND_SPACE,
    MIN_INTERVAL_MINUTES,
    BranchWatch,
    db_align_known,
    db_drop_feed_token,
    db_list_outdated,
    db_record_failure,
    db_record_success,
    same_address,
)
from ossie_studio.connections.service import db_get_connection
from ossie_studio.connections.space_connections import db_space_connection_by_slug
from ossie_studio.crypto import CryptoService, DecryptionFailedError
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import ForgeError, commits_behind
from ossie_studio.forges.registry import get_strategy, is_known_forge
from ossie_studio.models import Connection, User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.secretstore.access import db_application_choices, db_application_secret
from ossie_studio.secretstore.service import SecretNotFoundError, resolve_secret_value
from ossie_studio.secretstore.targets import SecretTargetRefusedError, http_target
from ossie_studio.sources.download import SourceDownloader, SourceDownloadError
from ossie_studio.spaces.branch_service import db_get_base
from ossie_studio.spaces.gitcli import git_env, run_git
from ossie_studio.spaces.service import db_get_space, list_visible_spaces
from ossie_studio.spaces.workdir import WorkdirManager

log = structlog.get_logger(__name__)

# Borne haute d'un intervalle : une semaine (au-delà, la surveillance n'a plus de sens).
MAX_INTERVAL_MINUTES = 7 * 24 * 60
# Cause d'échec d'un flux dont le secret partagé n'a pas la forge pour cible (faille H4) :
# la fiche le dit, l'administrateur des secrets ajoute la cible.
TARGET_REFUSED = "watch_secret_target_not_allowed"

HttpFactory = Callable[[], httpx.AsyncClient]


# --- Le commit que connaît Ossie-studio ----------------------------------------------------


async def local_head(directory: Path) -> str | None:
    """Commit de tête d'une copie Git locale, sans contacter la forge ; None sans copie."""
    if not (directory / ".git").exists():
        return None
    code, out, _ = await run_git(
        ["rev-parse", "--verify", "--quiet", "HEAD"], directory, git_env(directory, None, "", None)
    )
    sha = out.strip()
    return sha if code == 0 and sha else None


class KnownCommits:
    """Le commit que connaît Ossie-studio pour un flux : la copie de la base de l'espace
    sur le volume de travail, ou le commit collecté de la source (à défaut, la copie
    descendue sur le volume des sources)."""

    def __init__(self, manager: WorkdirManager, downloader: SourceDownloader) -> None:
        self._manager = manager
        self._downloader = downloader

    async def read(self, conn: asyncpg.Connection, watch: BranchWatch) -> str | None:
        if watch.kind == KIND_SPACE:
            base = await db_get_base(conn, watch.space_id)
            if base is None:
                return None
            return await local_head(self._manager.copy_dir(watch.space_id, base.git_ref))
        if watch.known_commit:
            return watch.known_commit
        try:
            directory = self._downloader.source_path(watch.space_id, watch.source_slug)
        except SourceDownloadError:
            return None
        return await local_head(directory)

    async def refresh(self, conn: asyncpg.Connection, watch: BranchWatch) -> bool:
        """Base d'un espace réalignée sur la forge depuis la dernière lecture (publication,
        mise à jour, redémarrage) : son commit est aussi la tête distante à cet instant,
        le signalement tombe sans attendre la vérification suivante. Rend True si le
        flux a changé."""
        if watch.kind != KIND_SPACE or not watch.known_commit:
            return False
        head = await self.read(conn, watch)
        if head is None or head == watch.known_commit:
            return False
        return await db_align_known(conn, watch.id, head)


# --- La cible d'un flux --------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """Ce qu'on demande à la forge : une branche d'un dépôt, et le secret qui l'ouvre."""

    forge: str
    url: str
    repository: str
    branch: str
    secret_slug: str

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        # Deux flux de même clé (une source et un espace sur la même branche) : la forge
        # n'est interrogée qu'une fois par passage.
        return (
            self.forge,
            self.url.rstrip("/").lower(),
            self.repository,
            self.branch,
            self.secret_slug,
        )


class TargetError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class FeedAddressChangedError(TargetError):
    """Le jeton de flux a été confié à une autre adresse que celle de la connexion
    actuelle : il est retiré et la vérification rend `watch_feed_token_missing`."""

    def __init__(self) -> None:
        super().__init__("watch_feed_token_missing")


def _repository(forge: str, base_url: str, repo_url: str) -> str:
    # Le nom du dépôt pour l'API, selon la forge (Azure DevOps : « projet/dépôt »).
    return get_strategy(forge).repo_name(base_url, repo_url)


async def space_target(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> tuple[Connection, str, str]:
    """La cible d'un espace, relue sur l'espace : sa connexion, son dépôt et sa branche
    de base."""
    space = await db_get_space(conn, space_id)
    connection = await db_get_connection(conn, space.connection_id) if space else None
    if space is None or connection is None:
        raise TargetError("watch_connection_missing")
    base = await db_get_base(conn, space_id)
    if base is None:
        raise TargetError("watch_target_missing")
    return connection, _repository(connection.forge, connection.url, space.repo_url), base.git_ref


async def resolve_target(conn: asyncpg.Connection, watch: BranchWatch) -> Target:
    if watch.kind == KIND_SPACE:
        connection, repository, branch = await space_target(conn, watch.space_id)
    else:
        # Ticket d6c0e8f2 : la forge d'une source surveillée est une connexion de l'espace
        # de la source, cherchée là et nulle part ailleurs, avant de lire son jeton. Une
        # connexion personnelle ou d'un autre espace n'est pas trouvée.
        found = await db_space_connection_by_slug(conn, watch.space_id, watch.connection_slug)
        if found is None:
            raise TargetError("watch_connection_not_in_space")
        connection = found
        repository, branch = watch.repository, watch.branch
        if not repository or not branch:
            raise TargetError("watch_target_missing")
    if not is_known_forge(connection.forge):
        raise TargetError("watch_connection_missing")
    if get_strategy(connection.forge).watch_secret_category():
        if not watch.feed_secret_slug:
            raise TargetError("watch_feed_token_missing")
        # Ticket e88b2f7b : la connexion (de la source, ou de l'espace) peut avoir changé
        # d'adresse depuis que le jeton a été confié (`PUT /api/connections/{id}`). Contrôlé
        # ici, au moment d'envoyer, parce que c'est la seule voie commune à tous ces
        # changements ; le jeton ne part jamais vers une adresse qu'on ne lui a pas choisie.
        if not same_address(watch.feed_url, connection.url):
            raise FeedAddressChangedError()
        secret = watch.feed_secret_slug
    else:
        secret = connection.secret_slug
    return Target(connection.forge, connection.url, repository, branch, secret)


# --- Vérifier -----------------------------------------------------------------------------


def _log_failure(watch: BranchWatch, code: str, forge: str = "") -> None:
    # Une seule ligne par échec, sans adresse ni jeton : de quoi retrouver le flux.
    log.warning(
        "branch_watch_failed",
        space_id=str(watch.space_id),
        kind=watch.kind,
        source=watch.source_slug or None,
        forge=forge or None,
        code=code,
    )


async def check_watches(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http_factory: HttpFactory,
    known: KnownCommits,
    watches: list[BranchWatch],
    now: datetime,
) -> None:
    """Vérifie des flux : une lecture de la forge par cible, puis le résultat (ou la
    cause de l'échec) sur chaque flux. L'échec d'un flux n'arrête pas les autres ; un
    flux en échec attend son intervalle suivant avant toute nouvelle tentative."""
    groups: dict[tuple[str, str, str, str, str], list[tuple[BranchWatch, str | None]]] = {}
    targets: dict[tuple[str, str, str, str, str], Target] = {}
    for watch in watches:
        commit = await known.read(conn, watch)
        try:
            target = await resolve_target(conn, watch)
        except TargetError as exc:
            if isinstance(exc, FeedAddressChangedError):
                # Retiré pour de bon (pas seulement ignoré) : la fiche le montre absent
                # et un réenregistrement tel quel ne peut pas le reconfier sans ressaisie.
                await db_drop_feed_token(conn, watch.id, watch.feed_url)
            await _fail(conn, watch, commit, exc.code, now)
            continue
        targets[target.key] = target
        groups.setdefault(target.key, []).append((watch, commit))
    if not groups:
        return
    async with http_factory() as client:
        for key, members in groups.items():
            target = targets[key]
            try:
                # Un secret partagé ne part que vers ses cibles (faille H4) : la forge de la
                # connexion, relue à chaque vérification.
                token = (
                    await resolve_secret_value(
                        conn, crypto, target.secret_slug, target=http_target(target.url)
                    )
                ).reveal()
                head = await get_strategy(target.forge).branch_head(
                    client, target.url, token, target.repository, target.branch
                )
            except ForgeError as exc:
                for watch, commit in members:
                    await _fail(conn, watch, commit, exc.code, now, target.forge)
                continue
            except SecretTargetRefusedError:
                for watch, commit in members:
                    await _fail(conn, watch, commit, TARGET_REFUSED, now, target.forge)
                continue
            except (SecretNotFoundError, DecryptionFailedError):
                for watch, commit in members:
                    await _fail(conn, watch, commit, "watch_secret_missing", now, target.forge)
                continue
            except Exception:
                # Une réponse inattendue d'une forge n'arrête pas les autres flux.
                for watch, commit in members:
                    await _fail(conn, watch, commit, "watch_check_failed", now, target.forge)
                continue
            for watch, commit in members:
                behind = commits_behind(head, commit)
                if commit and head.sha != commit and head.sha != watch.remote_commit:
                    log.info(
                        "branch_watch_outdated",
                        space_id=str(watch.space_id),
                        kind=watch.kind,
                        source=watch.source_slug or None,
                        behind_by=behind,
                    )
                await db_record_success(
                    conn,
                    watch.id,
                    known=commit,
                    remote=head.sha,
                    behind_by=behind,
                    checked_at=now,
                    next_check_at=now + timedelta(minutes=watch.interval_minutes),
                )


async def _fail(
    conn: asyncpg.Connection,
    watch: BranchWatch,
    commit: str | None,
    code: str,
    now: datetime,
    forge: str = "",
) -> None:
    _log_failure(watch, code, forge)
    await db_record_failure(
        conn,
        watch.id,
        known=commit,
        code=code,
        checked_at=now,
        next_check_at=now + timedelta(minutes=watch.interval_minutes),
    )


# --- Réglage ------------------------------------------------------------------------------


def next_check(
    *, enabled: bool, interval_minutes: int, last_checked_at: datetime | None, now: datetime
) -> datetime | None:
    """Heure de la prochaine vérification d'un flux qu'on vient de régler : un intervalle
    après la dernière vérification, et tout de suite si elle n'a jamais eu lieu ou si le
    nouvel intervalle est déjà écoulé."""
    if not enabled:
        return None
    if last_checked_at is None:
        return now
    return max(now, last_checked_at + timedelta(minutes=interval_minutes))


async def validate_settings(
    conn: asyncpg.Connection,
    user: User,
    *,
    enabled: bool,
    interval_minutes: int,
    feed_secret_slug: str | None,
    saved_feed_secret_slug: str | None,
    forge: str | None,
    url: str | None,
) -> str | None:
    """Valide le réglage d'un flux AVANT d'écrire ; rend le jeton de flux à garder (None
    pour une forge qui lit avec la connexion). Le jeton déjà enregistré reste accepté ;
    un autre doit pouvoir être choisi par `user` (ticket 8b109524), sinon il est refusé
    comme un slug inconnu. `url` : l'adresse de la forge où le jeton partira ; partagé, il
    ne part que vers ses cibles (faille H4), refus nommé sinon."""
    if interval_minutes < MIN_INTERVAL_MINUTES:
        raise ApiError("watch_interval_too_short", status_code=400, minimum=MIN_INTERVAL_MINUTES)
    if interval_minutes > MAX_INTERVAL_MINUTES:
        raise ApiError("invalid_request", status_code=400, fields=["watch_interval_invalid"])
    category = (
        get_strategy(forge).watch_secret_category() if forge and is_known_forge(forge) else None
    )
    if category is None:
        return None
    slug = (feed_secret_slug or "").strip() or None
    if slug is None:
        if enabled:
            raise ApiError(
                "invalid_request", status_code=400, fields=["watch_feed_secret_required"]
            )
        return None
    secret = await db_application_secret(
        conn, user, slug, saved=saved_feed_secret_slug, target=http_target(url)
    )
    if secret is None or secret.category != category:
        raise ApiError("invalid_request", status_code=400, fields=["watch_feed_secret_invalid"])
    return slug


# --- Ce que voient les écrans ------------------------------------------------------------


def badge_payload(watch: BranchWatch | None) -> dict[str, object] | None:
    """Le badge d'une source ou d'un espace dans sa liste."""
    if watch is None or not watch.enabled:
        return None
    return {
        "enabled": watch.enabled,
        "outdated": watch.outdated,
        "behind_by": watch.behind_by if watch.outdated else None,
        "status": watch.last_status,
        "error_code": watch.last_error_code,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def watch_payload(
    conn: asyncpg.Connection,
    watch: BranchWatch | None,
    *,
    forge: str | None,
    can_edit: bool,
    user: User,
) -> dict[str, object]:
    """Le bloc « Surveillance » d'une fiche : réglage, dernière vérification, et pour
    GitLab les jetons de flux au choix (slug et libellé, jamais de valeur) : ceux que
    `user` a le droit de choisir (ticket 8b109524), et celui déjà en place."""
    category = (
        get_strategy(forge).watch_secret_category() if forge and is_known_forge(forge) else None
    )
    feed_secrets = (
        await db_application_choices(
            conn, user, category, saved=[watch.feed_secret_slug if watch else None]
        )
        if category and can_edit
        else []
    )
    return {
        "forge": forge,
        "enabled": watch.enabled if watch else False,
        "interval_minutes": watch.interval_minutes if watch else DEFAULT_INTERVAL_MINUTES,
        "min_interval_minutes": MIN_INTERVAL_MINUTES,
        "default_interval_minutes": DEFAULT_INTERVAL_MINUTES,
        "needs_feed_token": category is not None,
        "feed_secret_slug": watch.feed_secret_slug if watch else None,
        "feed_secrets": feed_secrets,
        "repository": watch.repository if watch else "",
        "branch": watch.branch if watch else "",
        "status": watch.last_status if watch else "never_checked",
        "error_code": watch.last_error_code if watch else None,
        "last_checked_at": _iso(watch.last_checked_at) if watch else None,
        "next_check_at": _iso(watch.next_check_at) if watch and watch.enabled else None,
        "known_commit": watch.known_commit if watch else None,
        "remote_commit": watch.remote_commit if watch else None,
        "behind_by": watch.behind_by if watch and watch.outdated else None,
        "outdated": watch.outdated if watch else False,
        "can_edit": can_edit,
    }


async def visible_outdated(
    conn: asyncpg.Connection, user: User, known: KnownCommits
) -> list[dict[str, object]]:
    """Les flux à mettre à jour que la personne a le droit de voir (indicateur global) :
    l'espace qu'elle voit, et pour une source le droit de lire les sources de l'espace."""
    rows = await db_list_outdated(conn)
    if not rows:
        return []
    visible = {space.id for space in await list_visible_spaces(conn, user)}
    capabilities: dict[uuid.UUID, set[str]] = {}
    found: list[dict[str, object]] = []
    for watch, space_name in rows:
        if watch.space_id not in visible:
            continue
        if watch.kind == KIND_SOURCE:
            if watch.space_id not in capabilities:
                capabilities[watch.space_id] = await load_capabilities(conn, user, watch.space_id)
            if "sources:read" not in capabilities[watch.space_id]:
                continue
        elif await known.refresh(conn, watch):
            continue  # la base a rejoint la forge depuis la vérification
        found.append(
            {
                "kind": watch.kind,
                "space_id": str(watch.space_id),
                "space_name": space_name,
                "source_slug": watch.source_slug or None,
                "label": watch.label or space_name,
                "repository": watch.repository,
                "branch": watch.branch,
                "behind_by": watch.behind_by,
                "last_checked_at": _iso(watch.last_checked_at),
            }
        )
    return found
