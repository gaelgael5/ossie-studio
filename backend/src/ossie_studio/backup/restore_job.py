"""La restauration dans l'application (ticket 2f779193) : envoi, contrôle, confirmation,
tâche de fond, reprise après un arrêt brutal. Le travail lui-même est dans `restore.py`.

**Pas dans la requête d'envoi** (piège 5) : l'envoi rend la main dès le fichier reçu ; le
contrôle puis la restauration tournent en tâches de fond, et l'écran lit l'avancement dans
le fichier d'état (`etat.json`), lisible de tout processus.

**Indicateur « restauration en cours »** (piège 7) : il ne peut pas vivre dans la base
qu'on remplace. C'est le fichier témoin du volume de travail, vu de tout processus qui
monte le volume, doublé d'un drapeau en mémoire pour le processus qui restaure, et du
verrou consultatif PostgreSQL `RESTORE_LOCK_KEY`. Le garde (`RestoreGuard`) refuse toute
requête tant qu'il est là, sauf la lecture de l'avancement.

**Sessions** (piège 12) : la restauration révoque toutes les sessions, y compris celle de
la personne qui restaure. L'avancement se lit donc aussi avec le jeton de la restauration
(en-tête `X-Restore-Token`, rendu à l'envoi), sans session.

**Portée** : la pause des tâches de fond et des caches vaut pour le processus qui restaure.
Aujourd'hui uvicorn n'en lance qu'un (`CMD` du Dockerfile) ; d'autres processus verraient
le témoin et refuseraient les requêtes, mais leurs tâches de fond continueraient, et leurs
caches devraient être rechargés par un redémarrage.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg
import structlog
from starlette.types import ASGIApp, Receive, Scope, Send

from ossie_studio.backup.archive import BACKUP_LOCK_KEY
from ossie_studio.backup.restore import (
    RESTORE_LOCK_KEY,
    RestoreRefused,
    check_disk,
    db_inspect,
    db_restore,
    db_restore_committed,
    discard_staging,
    empty_dir,
    extract_volume,
    git_repositories,
    marker_path,
    open_archive,
    plan_archive,
    read_json,
    read_manifest,
    remove_tree,
    restore_dir,
    scan_volume,
    swap_volume,
    verify_table_parts,
    volumes,
    worktrees_root,
    write_json,
)
from ossie_studio.config import Settings
from ossie_studio.db import _init_connection
from ossie_studio.models import User
from ossie_studio.spaces.gitcli import git_argv, git_env

log = structlog.get_logger(__name__)

STATUS_PATH = "/api/admin/restore/status"
TOKEN_HEADER = "x-restore-token"  # noqa: S105 — nom d'en-tête, pas un secret

# États lus par l'écran.
NONE = "none"
INSPECTING = "inspecting"
READY = "ready"
REFUSED = "refused"
RUNNING = "running"
DONE = "done"
FAILED = "failed"

# Attente des requêtes en cours avant d'arrêter l'application (piège 6).
DRAIN_SECONDS = 60.0
# Une archive envoyée mais jamais confirmée, ou un envoi arrêté, est supprimée au bout de
# ce délai (piège 21 : l'archive ne reste pas sur le disque).
STALE_SECONDS = 3600.0


@dataclass
class Runtime:
    """Arrêt et relance de ce que le démarrage lance (pool, tâches de fond, caches),
    fournis par `app.py`. `start(fresh=True)` recrée aussi les services en mémoire."""

    stop: Callable[[], Awaitable[None]]
    start: Callable[[bool], Awaitable[None]]


class RestoreState:
    """`app.state.restore` : où sont les fichiers, et si une restauration tourne ici."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.running = False
        self.inflight = 0
        self.task: asyncio.Task[None] | None = None
        self._write = threading.Lock()
        self._last_progress = 0.0

    @property
    def directory(self) -> Path:
        return restore_dir(self.settings)

    @property
    def marker(self) -> Path:
        return marker_path(self.settings)

    @property
    def upload(self) -> Path:
        return self.directory / "envoi.zip"

    @property
    def partial(self) -> Path:
        return self.directory / "envoi.zip.partiel"

    @property
    def status_file(self) -> Path:
        return self.directory / "etat.json"

    def blocked(self) -> bool:
        return self.running or self.marker.exists()

    def status(self) -> dict[str, Any]:
        return read_json(self.status_file) or {"state": NONE}

    def set_status(self, **fields: Any) -> dict[str, Any]:
        with self._write:
            data = {**fields, "updated_at": datetime.now(UTC).isoformat()}
            write_json(self.status_file, data)
            return data

    def progress(self, base: dict[str, Any], step: str, done: int, total: int) -> None:
        # Au plus une écriture par demi-seconde : l'écran interroge toutes les secondes.
        now = time.monotonic()
        if done < total and now - self._last_progress < 0.5:
            return
        self._last_progress = now
        self.set_status(**{**base, "step": step, "done": done, "total": total})

    async def drain(self, seconds: float) -> None:
        """Attend la fin des requêtes en cours (aucune nouvelle n'entre)."""
        deadline = time.monotonic() + seconds
        while self.inflight > 0 and time.monotonic() < deadline:  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        if self.inflight > 0:
            # Une requête en flux (surface MCP) peut ne jamais finir : la restauration
            # passe outre ; le délai d'attente des verrous de la base la protège.
            log.warning("restore_drain_timeout", inflight=self.inflight)

    def discard_upload(self) -> None:
        for path in (self.upload, self.partial):
            path.unlink(missing_ok=True)


def public_status(data: dict[str, Any]) -> dict[str, Any]:
    """Ce que l'écran reçoit : tout l'état, sans l'auteur de l'envoi."""
    return {k: v for k, v in data.items() if k != "actor_id"}


def token_matches(data: dict[str, Any], token: str | None) -> bool:
    expected = data.get("id")
    if not token or not isinstance(expected, str):
        return False
    return secrets.compare_digest(expected.encode(), token.encode())


# --- Garde ------------------------------------------------------------------------------


class RestoreGuard:
    """Refuse toute requête pendant une restauration (« restauration en cours »), et
    compte celles qui tournent pour les laisser finir avant l'arrêt."""

    def __init__(self, app: ASGIApp, state: RestoreState) -> None:
        self.app = app
        self.state = state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") == STATUS_PATH:
            await self.app(scope, receive, send)
            return
        if self.state.blocked():
            body = b'{"error":"restore_in_progress","error_args":{}}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"retry-after", b"10"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        self.state.inflight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.state.inflight -= 1


# --- Contrôle de l'archive envoyée ------------------------------------------------------


async def _connect(settings: Settings) -> asyncpg.Connection:
    conn = await asyncpg.connect(settings.asyncpg_dsn())
    # Même codec jsonb que le pool : la ligne d'audit en dépend.
    await _init_connection(conn)
    return conn


async def inspect(state: RestoreState, token: str, actor: User | None) -> None:
    """Tous les contrôles bloquants, avant tout changement. L'archive refusée est
    supprimée (piège 21)."""
    settings = state.settings
    base = {"id": token, "state": INSPECTING, "actor_id": str(actor.id) if actor else ""}
    try:
        archive = await asyncio.to_thread(open_archive, state.upload)
        with archive:
            manifest = await asyncio.to_thread(read_manifest, archive)
            plan = plan_archive(archive, manifest, settings.master_key_bytes())
            check_disk(plan, volumes(settings))
            total = sum(p.size for _c, p in plan.tables.values()) + sum(
                p.size for p in plan.volumes.values()
            )
            done = 0

            def advance(size: int) -> None:
                nonlocal done
                done += size
                state.progress(base, "checking", done, total)

            await asyncio.to_thread(verify_table_parts, archive, plan, advance)
            for name, part in plan.volumes.items():
                await asyncio.to_thread(scan_volume, archive, name, part)
                advance(part.size)
            conn = await _connect(settings)
            try:
                summary = await db_inspect(conn, archive, plan, actor, state.upload.stat().st_size)
            finally:
                await conn.close()
    except RestoreRefused as exc:
        log.info("restore_refused", code=exc.code)
        state.discard_upload()
        state.set_status(id=token, state=REFUSED, error={"code": exc.code, "args": exc.args_dict})
        return
    except Exception:
        log.exception("restore_inspection_failed")
        state.discard_upload()
        state.set_status(id=token, state=REFUSED, error={"code": "restore_failed", "args": {}})
        return
    state.set_status(**{**base, "state": READY, "summary": summary.payload()})


# --- La restauration --------------------------------------------------------------------


async def acquire_locks(settings: Settings) -> asyncpg.Connection:
    """Les verrous des restaurations et des sauvegardes, sur une connexion à part qui vit
    le temps de la restauration (ni le pool, fermé pendant ce temps, ni la requête)."""
    conn = await asyncpg.connect(settings.asyncpg_dsn())
    try:
        if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", RESTORE_LOCK_KEY):
            raise RestoreRefused("restore_in_progress")
        if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", BACKUP_LOCK_KEY):
            raise RestoreRefused("backup_in_progress")
    except BaseException:
        await conn.close()
        raise
    return conn


def begin(
    app: Any, state: RestoreState, token: str, actor: User | None, locks: asyncpg.Connection
) -> None:
    """Pose le témoin et lance la tâche. Dès le retour, toute nouvelle requête est
    refusée ; la requête qui a demandé la restauration finit, puis la tâche continue."""
    state.running = True
    write_json(state.marker, {"id": token, "step": "preparing"})
    state.set_status(id=token, state=RUNNING, step="preparing", done=0, total=0)
    state.task = asyncio.create_task(run(app, state, token, actor, locks))


async def finish_volumes(
    settings: Settings, marker: dict[str, Any], save: Callable[[], None]
) -> None:
    """Après la bascule de la base : échange des volumes, puis ménage. Rejouable (reprise
    après un arrêt brutal, piège 9)."""
    for volume in volumes(settings):
        swap_volume(volume, marker, save)
        discard_staging(volume)
    # Piège 15 : les copies de travail temporaires référencent l'ancien `work` par chemins
    # absolus ; vidées, et leurs références pendantes oubliées par chaque dépôt.
    worktrees = worktrees_root(settings)
    empty_dir(worktrees)
    # Piège 16 : le code descendu des sources ne correspond plus aux données brutes
    # restaurées ; il est redescendu à la prochaine collecte.
    empty_dir(settings.sources_volume_path)
    # Aucune copie liée n'est dans l'archive (vues des brouillons, copies temporaires :
    # ticket 4bd30611) : toutes les références d'un dépôt restauré sont pendantes. Elles
    # sont retirées sans demander à git, qui garderait celles dont le chemin existe encore
    # sur cette machine (une ancienne instance au même endroit).
    for repo in git_repositories(settings.work_volume_path):
        remove_tree(repo / ".git" / "worktrees")
        await _prune_worktrees(repo, settings.work_volume_path)


async def _prune_worktrees(repo: Path, home: Path) -> None:
    proc = await asyncio.create_subprocess_exec(
        *git_argv("worktree", "prune"),
        cwd=str(repo),
        # `HOME` : la racine du volume de travail, comme pour les autres commandes des
        # espaces, et jamais le dépôt restauré. Git lit ses réglages personnels dans
        # `HOME` : un fichier venu de l'archive y serait pris pour tel.
        env=git_env(home, None, "", None),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _out, err = await proc.communicate()
    if proc.returncode:
        # Une référence pendante bloque la création des copies de cet espace seulement :
        # signalée, la restauration ne s'arrête pas pour elle.
        log.warning("restore_worktree_prune_failed", repo=repo.name, error=err.decode()[:200])


async def review(pool: asyncpg.Pool) -> dict[str, Any]:
    """Ce qu'il faut revoir sur une nouvelle machine (pièges 13, 14, 16) : l'adresse publique
    et les connexions d'entreprise restaurées, montrées telles quelles, jamais changées."""
    async with pool.acquire() as conn:
        public_url = await conn.fetchval("SELECT public_url FROM signup_settings WHERE id = 1")
        connectors = await conn.fetch("SELECT label, issuer FROM oidc_connectors ORDER BY label")
    return {
        "public_url": public_url or "",
        "oidc_connectors": [{"label": r["label"], "issuer": r["issuer"]} for r in connectors],
        "sources_cleared": True,
    }


async def run(
    app: Any, state: RestoreState, token: str, actor: User | None, locks: asyncpg.Connection
) -> None:
    settings = state.settings
    marker: dict[str, Any] = {"id": token, "step": "preparing"}
    base: dict[str, Any] = {"id": token, "state": RUNNING}

    def save() -> None:
        write_json(state.marker, marker)

    async def progress(step: str, done: int, total: int) -> None:
        state.progress(base, step, done, total)

    runtime: Runtime = app.state.runtime
    stopped = committed = False
    outcome: dict[str, Any] = {}
    try:
        await state.drain(DRAIN_SECONDS)
        # Piège 6 : tâches de fond arrêtées et pool fermé ; plus rien n'écrit dans la base
        # ni dans les volumes.
        await runtime.stop()
        stopped = True
        archive = await asyncio.to_thread(open_archive, state.upload)
        with archive:
            # Revus : la clé ou le disque ont pu changer depuis le contrôle.
            manifest = await asyncio.to_thread(read_manifest, archive)
            plan = plan_archive(archive, manifest, settings.master_key_bytes())
            vols = volumes(settings)
            check_disk(plan, vols)
            for index, volume in enumerate(vols):
                await progress("volumes_extract", index, len(vols))
                discard_staging(volume)
                volume.staging.mkdir(parents=True)
                await asyncio.to_thread(
                    extract_volume, archive, volume.name, plan.volumes[volume.name], volume.new
                )
            marker["step"] = "extracted"
            save()
            conn = await _connect(settings)
            try:
                await db_restore(conn, archive, plan, actor, token, progress)
            finally:
                await conn.close()
        committed = True
        marker["step"] = "committed"
        save()
        await progress("volumes_swap", 0, 1)
        await finish_volumes(settings, marker, save)
        state.marker.unlink(missing_ok=True)
        outcome = {"state": DONE}
    except BaseException as exc:
        committed = committed or await _committed(settings, token)
        code = exc.code if isinstance(exc, RestoreRefused) else "restore_failed"
        args = exc.args_dict if isinstance(exc, RestoreRefused) else {}
        log.error(
            "restore_failed",
            code=code,
            committed=committed,
            error=type(exc).__name__,
            exc_info=True,
        )
        if not committed:
            # Piège 8 : la transaction annulée a laissé la base d'avant ; les volumes n'ont
            # pas été touchés (seule l'extraction, jetée ici).
            for volume in volumes(settings):
                discard_staging(volume)
            state.marker.unlink(missing_ok=True)
            outcome = {"state": FAILED, "changed": False, "error": {"code": code, "args": args}}
        else:
            # La base a basculé : les volumes doivent suivre. Un second essai ; s'il échoue,
            # le témoin reste et l'instance refuse de servir un état mélangé, jusqu'à la
            # reprise du prochain démarrage.
            try:
                marker["step"] = "committed"
                await finish_volumes(settings, marker, save)
                state.marker.unlink(missing_ok=True)
                outcome = {"state": DONE}
            except Exception:
                log.exception("restore_volumes_failed")
                outcome = {
                    "state": FAILED,
                    "changed": True,
                    "error": {"code": "restore_volumes_failed", "args": {}},
                }
        if not isinstance(exc, Exception):
            # Arrêt du processus pendant la restauration : la reprise du prochain démarrage
            # s'en charge ; rien n'est relancé ici.
            stopped = False
            raise
    finally:
        state.discard_upload()
        try:
            await _restart(app, state, token, stopped, outcome)
        finally:
            state.running = False
            with contextlib.suppress(Exception):
                await locks.close()


async def _committed(settings: Settings, token: str) -> bool:
    """Après une erreur : la transaction a-t-elle pu valider quand même (connexion perdue
    pendant la validation) ? Seule la base le sait."""
    try:
        conn = await asyncpg.connect(settings.asyncpg_dsn())
    except Exception:
        return False
    try:
        return await db_restore_committed(conn, token)
    except Exception:
        return False
    finally:
        await conn.close()


async def _restart(
    app: Any, state: RestoreState, token: str, stopped: bool, outcome: dict[str, Any]
) -> None:
    """Relance ce que l'arrêt a arrêté, avec des services neufs (piège 11 : caches en
    mémoire rechargés ; écarté, le redémarrage du processus, qui laisserait l'instance
    arrêtée sur une machine où Docker ne relance pas un conteneur arrêté)."""
    result: dict[str, Any] = {"id": token, **outcome}
    if stopped and not state.marker.exists():
        try:
            await app.state.runtime.start(True)
        except Exception:
            log.exception("restore_restart_failed")
            result = {
                "id": token,
                "state": FAILED,
                "changed": outcome.get("state") == DONE or outcome.get("changed", False),
                "error": {"code": "restore_restart_failed", "args": {}},
            }
    if result.get("state") == DONE:
        # Piège 10 : la santé est relue (schéma à jour, volumes inscriptibles).
        from ossie_studio.health import resolve_health

        try:
            result["review"] = await review(app.state.pool)
            report = await resolve_health(app.state.pool, state.settings)
            result["health_ok"] = report.ok
        except Exception:
            log.exception("restore_review_failed")
            result["health_ok"] = False
        log.info("restore_done", health_ok=result["health_ok"])
    state.set_status(**result)


# --- Reprise au démarrage, ménage -------------------------------------------------------


async def recover(settings: Settings, pool: asyncpg.Pool, state: RestoreState) -> None:
    """Au démarrage, avant les migrations (piège 9). Une restauration interrompue par
    l'arrêt du processus est menée au bout si la base a basculé, abandonnée sinon (rien
    n'avait changé). Si la reprise échoue, le démarrage échoue : l'instance ne sert pas un
    état mélangé."""
    marker = read_json(state.marker)
    if marker is None:
        if state.marker.exists():
            raise RuntimeError("restore_marker_unreadable")
        _forget_interrupted(state)
        return
    token = str(marker.get("id") or "")
    async with pool.acquire() as conn:
        if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", RESTORE_LOCK_KEY):
            # Un autre processus restaure ou reprend : le témoin garde ce processus fermé.
            return
        try:
            committed = await db_restore_committed(conn, token)
            if committed:
                marker["step"] = "committed"
                await finish_volumes(settings, marker, lambda: write_json(state.marker, marker))
            else:
                for volume in volumes(settings):
                    discard_staging(volume)
            state.marker.unlink(missing_ok=True)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", RESTORE_LOCK_KEY)
    state.discard_upload()
    log.warning("restore_recovered", committed=committed)
    if committed:
        state.set_status(id=token, state=DONE, recovered=True, review=await review(pool))
    else:
        state.set_status(
            id=token,
            state=FAILED,
            changed=False,
            error={"code": "restore_interrupted", "args": {}},
        )


def _forget_interrupted(state: RestoreState) -> None:
    """Un contrôle interrompu par l'arrêt du processus ne finira jamais : l'écran le dit, et
    l'archive part (piège 21)."""
    current = state.status()
    if current.get("state") in (INSPECTING, RUNNING):
        state.discard_upload()
        state.set_status(
            id=current.get("id", ""),
            state=REFUSED,
            error={"code": "restore_interrupted", "args": {}},
        )


def purge_stale(state: RestoreState, now: float | None = None) -> bool:
    """Piège 21 : une archive envoyée puis laissée sans confirmation, ou un envoi arrêté
    net, ne reste pas sur le disque. Rend vrai si quelque chose est parti."""
    if state.running:
        return False
    now = time.time() if now is None else now
    removed = False
    for path in (state.upload, state.partial):
        with contextlib.suppress(FileNotFoundError):
            if now - path.stat().st_mtime > STALE_SECONDS:
                path.unlink()
                removed = True
    if removed and state.status().get("state") in (INSPECTING, READY):
        state.set_status(
            id=state.status().get("id", ""),
            state=REFUSED,
            error={"code": "restore_expired", "args": {}},
        )
    return removed


def new_token() -> str:
    return secrets.token_urlsafe(32)
