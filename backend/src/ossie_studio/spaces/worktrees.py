"""Espaces de travail temporaires (epic « Publication par branche personnelle et pull
requests », enabler 7111d6f7).

Publier sur une branche personnelle et traiter une pull request demandent de descendre
une branche, d'y appliquer des fichiers, de commiter et de pousser. Gael : « étudier la
possibilité d'ouvrir un espace disque pour faire le traitement dedans ». Option retenue
(« très bonne idée ») : jamais de nouveau clone, mais un **`git worktree` temporaire**
créé à partir du dépôt local que l'application garde déjà pour la branche de base de
l'espace (`WorkdirManager`).

- **Volume dédié** (`WORKTREES_VOLUME_PATH`, monté par `docker-compose.yml`) : un
  répertoire par espace de travail ouvert, jamais à côté des copies de lecture.
- **Ouvrir** : le dépôt local est mis à jour (`fetch`) ; l'espace part de la tête
  distante de la branche demandée, ou de celle de la base pour une branche nouvelle (ou
  recréée). Il est détaché : la branche n'existe que sur la forge, et la poussée la crée
  ou la remplace.
- **Appliquer, commiter, pousser** : sous l'identité de la personne et avec son jeton,
  comme la publication (`git_username` de la forge).
- **Fermer** : le worktree est supprimé et `git worktree prune` appelé, dans tous les
  cas, y compris sur erreur.
- **Quota** : nombre d'espaces ouverts en même temps et taille du volume ; au-delà,
  refus explicite (`worktree_quota_open`, `worktree_quota_disk`).
- **Nettoyage au démarrage** : ce qu'un arrêt brutal a laissé est supprimé.
- **Sérialisation** : deux opérations sur une même branche de base ne tournent jamais
  en même temps (verrou consultatif PostgreSQL, comme la publication) ; deux espaces
  différents travaillent en parallèle.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import asyncpg
import structlog

from ossie_studio.spaces.gitcli import classify, link_entries, run_git, tree_blobs
from ossie_studio.spaces.workdir import (
    PublishObject,
    WorkdirError,
    WorkdirManager,
    access_code,
    remote_head_exists,
    write_objects,
)

log = structlog.get_logger(__name__)

# Valeurs par défaut du quota (réglables dans la configuration).
DEFAULT_MAX_OPEN = 4
DEFAULT_MAX_BYTES = 2 * 1024 * 1024 * 1024
# Attente maximale du verrou d'une branche de base occupée par une autre opération.
DEFAULT_LOCK_WAIT_SECONDS = 120


class BaseLock(Protocol):
    """Le verrou d'une branche de base, par sa clé. `conn` : la connexion que l'appelant
    tient déjà (celle de sa requête), sur laquelle le verrou peut se prendre."""

    def __call__(
        self, key: str, conn: asyncpg.Connection | None = None
    ) -> AbstractAsyncContextManager[None]: ...


def base_lock_key(space_id: uuid.UUID, base: str) -> str:
    return f"worktree:{space_id}:{base}"


def pg_base_lock(pool: asyncpg.Pool, wait_seconds: int = DEFAULT_LOCK_WAIT_SECONDS) -> BaseLock:
    """Le verrou d'une branche de base : verrou consultatif PostgreSQL (vaut entre
    plusieurs processus), attendu au plus `wait_seconds`, puis `worktree_busy`."""

    @asynccontextmanager
    async def held(conn: asyncpg.Connection, key: str) -> AsyncIterator[None]:
        await conn.execute(f"SET lock_timeout = '{int(wait_seconds)}s'")
        try:
            await conn.execute("SELECT pg_advisory_lock(hashtextextended($1, 0))", key)
        except asyncpg.exceptions.LockNotAvailableError:
            raise WorkdirError("worktree_busy") from None
        finally:
            # La connexion peut être celle de la requête : elle retrouve son délai.
            await conn.execute("RESET lock_timeout")
        try:
            yield
        finally:
            await conn.execute("SELECT pg_advisory_unlock(hashtextextended($1, 0))", key)

    @asynccontextmanager
    async def lock(key: str, conn: asyncpg.Connection | None = None) -> AsyncIterator[None]:
        # Ticket 91befa23 : le verrou se prend sur la connexion de l'appelant quand il en
        # tient une. En prendre une seconde au pool, gardée tout le temps de l'opération
        # (attente du verrou puis commandes git), figeait l'application dès que toutes
        # les connexions étaient tenues par des requêtes qui en attendaient une de plus.
        # Verrou de session : il ne dépend d'aucune transaction, et le rendu de la
        # connexion au pool le relâche de toute façon (`pg_advisory_unlock_all`). Une
        # connexion en pleine transaction n'est PAS utilisée : un refus du verrou
        # ferait échouer la transaction de l'appelant.
        if conn is not None and not conn.is_in_transaction():
            async with held(conn, key):
                yield
            return
        async with pool.acquire() as own, held(own, key):
            yield

    return lock


def _size(path: Path) -> int:
    total = 0
    for current, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(current) / name).lstat().st_size
            except OSError:
                continue
    return total


@dataclass
class TempWorkspace:
    """Un espace de travail ouvert : un worktree détaché, parti de `start` (la tête
    distante de la branche, ou celle de la base pour une branche nouvelle)."""

    path: Path
    branch: str
    base: str
    start: str
    env: dict[str, str] = field(repr=False)
    created: bool = False  # la branche n'existait pas sur la forge, ou a été recréée

    async def write(self, objects: list[PublishObject]) -> None:
        """Écrit les objets dans l'espace ; refus `draft_path_invalid` pour un chemin qui
        passe par un lien du dépôt. Depuis `core.symlinks=false` (ticket 15e80eea), git
        extrait un lien poussé sur la forge en fichier texte, que `git add -A` garde comme
        lien : écrire dedans changerait la cible du lien publié. Les liens sont donc lus
        dans l'arbre de l'espace (`link_entries`), comme pour la publication par la vue."""
        links = await link_entries(self.path, self.env, "HEAD", [o.path for o in objects])
        write_objects(self.path, objects, links)

    async def moved(self, objects: list[PublishObject]) -> bool:
        """Un objet a-t-il changé dans l'espace (sa tête de départ) depuis la base que le
        brouillon a vue (`base_blob`, None : absent) ? Alors le publier écraserait le
        travail d'un autre."""
        # Par lots bornés (ticket b74745bf) : tous les chemins d'un gros brouillon en
        # arguments d'un seul processus dépassaient `ARG_MAX`.
        current = await tree_blobs(self.path, self.env, "HEAD", [o.path for o in objects])
        return any(current.get(o.path) != o.base_blob for o in objects)

    async def commit(self, message: str, author_name: str, author_email: str) -> str | None:
        """Un commit de tout ce qui a changé, sous l'identité de la personne ; None si
        rien n'a changé (jamais de commit vide)."""
        env = {
            **self.env,
            "GIT_AUTHOR_NAME": author_name,
            "GIT_AUTHOR_EMAIL": author_email,
            "GIT_COMMITTER_NAME": author_name,
            "GIT_COMMITTER_EMAIL": author_email,
        }
        # `-f` : un objet écrit par Ossie entre dans le commit même si le `.gitignore` du
        # dépôt l'ignore, comme à la capture du brouillon (ticket C4).
        await run_git(["add", "-A", "-f"], self.path, env)
        code, out, _ = await run_git(["status", "--porcelain"], self.path, env)
        if code == 0 and not out.strip():
            return None
        code, _, _ = await run_git(["commit", "-q", "-m", message], self.path, env)
        if code != 0:
            raise WorkdirError("git_failed")
        code, sha, _ = await run_git(["rev-parse", "HEAD"], self.path, env)
        return sha.strip() if code == 0 else None

    async def push(self, push_env: dict[str, str], *, force: bool = False) -> None:
        """Pousse l'espace sur sa branche, avec le jeton de la personne. `force` :
        remplace la version précédente de la branche (branche personnelle recréée)."""
        refspec = f"{'+' if force else ''}HEAD:refs/heads/{self.branch}"
        code, _, err = await run_git(["push", "-q", "origin", refspec], self.path, push_env)
        if code == 0:
            return
        cause = classify(err)
        if cause in ("auth_failed", "write_denied"):
            raise WorkdirError("publish_credential_rejected")
        if cause == "branch_protected":
            raise WorkdirError("worktree_push_refused")
        raise WorkdirError(access_code(cause))


class TempWorkspaces:
    """Le service des espaces de travail temporaires."""

    def __init__(
        self,
        manager: WorkdirManager,
        root: Path,
        lock: BaseLock,
        *,
        max_open: int = DEFAULT_MAX_OPEN,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self._manager = manager
        self._root = root
        self._lock = lock
        self._max_open = max_open
        self._max_bytes = max_bytes

    @property
    def root(self) -> Path:
        return self._root

    def open_paths(self) -> list[Path]:
        return sorted(p for p in self._root.iterdir() if p.is_dir())

    def clean(self) -> int:
        """Supprime ce que des opérations interrompues ont laissé (au démarrage) ; les
        copies locales l'oublient au prochain `git worktree prune`. Rend le nombre
        d'espaces supprimés."""
        removed = 0
        for path in self.open_paths():
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
        if removed:
            log.info("worktrees_cleaned", removed=removed)
        return removed

    def _check_quota(self) -> None:
        if len(self.open_paths()) >= self._max_open:
            raise WorkdirError("worktree_quota_open")
        if _size(self._root) >= self._max_bytes:
            raise WorkdirError("worktree_quota_disk")

    @asynccontextmanager
    async def open(
        self,
        space_id: uuid.UUID,
        base: str,
        repo_url: str,
        username: str,
        token: str | None,
        *,
        branch: str,
        from_base: bool = False,
        conn: asyncpg.Connection | None = None,
    ) -> AsyncIterator[TempWorkspace]:
        """Ouvre un espace de travail sur `branch` : sa tête distante si elle existe,
        sinon (ou avec `from_base`, branche recréée) la tête distante de `base`, la
        branche de base de l'espace. Fermé quoi qu'il arrive.

        `conn` : la connexion de la requête, pour le verrou de la base (ticket 91befa23) ;
        l'appelant ne s'en sert pas tant que l'espace est ouvert."""
        async with self._lock(base_lock_key(space_id, base), conn):
            self._check_quota()
            manager = self._manager
            env = manager.env_for(username, token)
            path = self._root / f"{space_id}-{uuid.uuid4().hex[:12]}"
            async with manager.copy_lock(space_id, base):
                copy = await manager.refresh_copy(space_id, base, repo_url, username, token)
                start, created = await self._start(copy, base, branch, from_base, env)
                await run_git(["worktree", "prune"], copy, env)
                code, _, _ = await run_git(
                    ["worktree", "add", "-q", "--detach", str(path), start], copy, env
                )
                if code != 0:
                    shutil.rmtree(path, ignore_errors=True)
                    raise WorkdirError("git_failed")
            log.info("worktree_opened", space_id=str(space_id), base=base, branch=branch)
            try:
                yield TempWorkspace(path, branch, base, start, env, created)
            finally:
                async with manager.copy_lock(space_id, base):
                    await run_git(["worktree", "remove", "--force", str(path)], copy, env)
                    shutil.rmtree(path, ignore_errors=True)
                    await run_git(["worktree", "prune"], copy, env)
                log.info("worktree_closed", space_id=str(space_id), base=base, branch=branch)

    async def _start(
        self, copy: Path, base: str, branch: str, from_base: bool, env: dict[str, str]
    ) -> tuple[str, bool]:
        """Le point de départ : `origin/<branch>`, ou `origin/<base>` pour une branche
        absente de la forge ou recréée."""
        if not from_base and branch != base:
            # Nom exact, pas une fin de nom (ticket 983e89f0) : `ossie/alice` ne doit pas
            # partir de `work/ossie/alice`.
            if await remote_head_exists(copy, branch, env):
                code, _, err = await run_git(
                    ["fetch", "-q", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"],
                    copy,
                    env,
                )
                if code != 0:
                    raise WorkdirError(access_code(classify(err)))
                return f"refs/remotes/origin/{branch}", False
        if not await remote_head_exists(copy, base, env):
            raise WorkdirError("branch_not_found")
        return f"refs/remotes/origin/{base}", branch != base
