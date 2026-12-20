from __future__ import annotations

import asyncio
import shutil
import uuid
from pathlib import Path

import structlog

from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.spaces.gitcli import (
    GitTimeoutError,
    classify,
    git_env,
    run_git,
    write_askpass,
)
from ossie_studio.tree_guard import remove_tree

log = structlog.get_logger(__name__)


class SourceDownloadError(Exception):
    """Échec de descente du code d'une source, porté par un code stable
    (branch_not_found, repo_not_found, auth_failed, forge_unreachable,
    git_failed, slug_invalid). Jamais de jeton ni de corps d'erreur dedans."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _ref_error(err: str) -> str:
    s = err.lower()
    if "remote branch" in s or "couldn't find remote ref" in s:
        return "branch_not_found"
    cause = classify(err)
    if cause in ("forge_unreachable", "auth_failed", "repo_not_found"):
        return cause
    return "git_failed"


# Bornes d'une descente (ticket 3abe7ca7), par défaut (réglables : `Settings`) : une heure
# au plus par commande git, deux minutes au plus sans aucun octet reçu.
DEFAULT_GIT_TIMEOUT_SECONDS = 3600.0
DEFAULT_GIT_STALL_SECONDS = 120


class SourceDownloader:
    """Descend le code des sources Git sur le **volume des sources** (non
    versionné) : un répertoire par (espace, slug de source), aligné sur la tête
    de la branche suivie. Lecture seule vis-à-vis du dépôt source ; la copie est
    jetable (corrompue → supprimée et reclonée) ; un verrou par répertoire évite
    deux descentes concurrentes."""

    def __init__(
        self,
        root: Path,
        *,
        git_timeout: float = DEFAULT_GIT_TIMEOUT_SECONDS,
        git_stall_seconds: int = DEFAULT_GIT_STALL_SECONDS,
    ) -> None:
        root.mkdir(parents=True, exist_ok=True)
        self._root = root
        self._askpass = write_askpass(root)
        self._locks: dict[str, asyncio.Lock] = {}
        self._git_timeout = git_timeout
        self._stall = git_stall_seconds

    async def _remote_git(
        self, args: list[str], cwd: Path, env: dict[str, str]
    ) -> tuple[int, str, str]:
        """git vers la forge de la source, à durée bornée (ticket 3abe7ca7). Deux bornes :
        un transfert HTTP sans progrès pendant `git_stall_seconds` est arrêté par git
        lui-même (`http.lowSpeedTime`), ce qui laisse vivre un gros dépôt lent mais
        actif ; le délai global tue le processus dans tous les autres cas (SSH,
        négociation figée). Une forge muette est rendue `forge_unreachable`."""
        stall = ["-c", "http.lowSpeedLimit=1", "-c", f"http.lowSpeedTime={self._stall}"]
        try:
            return await run_git([*stall, *args], cwd, env, time_limit=self._git_timeout)
        except GitTimeoutError:
            log.warning("source_git_timeout", step=args[0], time_limit=self._git_timeout)
            raise SourceDownloadError("forge_unreachable") from None

    async def _local_git(
        self, args: list[str], cwd: Path, env: dict[str, str]
    ) -> tuple[int, str, str]:
        """git sur la copie descendue, sans forge. Borné lui aussi, pour être tué si la
        collecte est arrêtée (ticket 3abe7ca7) : `run_git` ne tue git à l'annulation qu'en
        mode borné, et un `reset` orphelin écrirait dans la copie après la libération du
        verrou. Le délai, large, ne sert qu'à cela."""
        return await run_git(args, cwd, env, time_limit=self._git_timeout)

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    async def remove_space(self, space_id: uuid.UUID) -> list[str]:
        """Retire du volume le code descendu de toutes les sources d'un espace supprimé
        (ticket d26bd25a) ; rend ce qui n'a pas pu être retiré (`remove_tree`)."""
        return await asyncio.to_thread(remove_tree, self._root / str(space_id))

    def _safe_dir(self, space_id: uuid.UUID, slug: str) -> Path:
        # L'espace sépare deux sources de même slug ; la garde empêche toute
        # sortie du volume depuis une saisie.
        if not is_valid_source_slug(slug):
            raise SourceDownloadError("slug_invalid")
        base = (self._root / str(space_id)).resolve()
        target = (self._root / str(space_id) / slug).resolve()
        if base != target.parent:
            raise SourceDownloadError("slug_invalid")
        return self._root / str(space_id) / slug

    async def download(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        branch: str,
        username: str,
        token: str | None,
    ) -> str:
        """Clone (premier passage) ou met à jour (passages suivants) le code à la
        tête de `branch`, et rend l'identifiant du commit descendu."""
        workdir = self._safe_dir(space_id, slug)
        async with self._lock(str(workdir)):
            env = git_env(self._root, self._askpass, username, token)
            if (workdir / ".git").is_dir():
                # Santé locale : une copie corrompue est supprimée et reclonée,
                # sans la confondre avec une erreur distante (jeton, réseau).
                code, _, _ = await self._local_git(["rev-parse", "--git-dir"], workdir, env)
                if code != 0:
                    shutil.rmtree(workdir, ignore_errors=True)
            if (workdir / ".git").is_dir() and not await self._same_origin(workdir, repo_url, env):
                # Dépôt ou connexion changés (ticket fc2a3ea0) : la copie suit le manifeste.
                # Reclonage plutôt que `remote set-url` + `fetch` : un échec vers le
                # nouveau dépôt laisserait une copie de l'ancien sous une adresse qui dit
                # le nouveau. Et aucun `fetch` vers l'ancien hôte, qui recevrait le jeton
                # de la nouvelle connexion (le script askpass le rend à toute demande).
                log.info("source_repo_changed", slug=slug)
                # Décision de Gael du 11/12/2026 (ticket 1cd69f74) : la collecte suivante
                # repart de zéro (`repo_changed`). Marque posée avant de retirer la copie,
                # hors d'elle : un clone du nouveau dépôt en échec, ou une recherche de
                # contrats qui descend avant la collecte, ne la perdent pas.
                self._reclone_mark(workdir).touch()
                shutil.rmtree(workdir, ignore_errors=True)
            if (workdir / ".git").is_dir():
                return await self._update(workdir, branch, env)
            return await self._clone(workdir, repo_url, branch, env)

    async def _same_origin(self, workdir: Path, repo_url: str, env: dict[str, str]) -> bool:
        """La copie a-t-elle été descendue depuis `repo_url` ? Comparaison directe : ni
        l'une ni l'autre adresse ne porte d'identifiant (le jeton ne passe que par
        l'environnement de git). Une adresse illisible compte pour différente."""
        code, out, _ = await self._local_git(["config", "--get", "remote.origin.url"], workdir, env)
        return code == 0 and out.strip() == repo_url

    async def _clone(self, workdir: Path, repo_url: str, branch: str, env: dict[str, str]) -> str:
        # Reste d'un clone interrompu : on repart propre (no-op si absent).
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.parent.mkdir(parents=True, exist_ok=True)
        try:
            code, _, err = await self._remote_git(
                [
                    "clone",
                    "-q",
                    "--single-branch",
                    "--branch",
                    branch,
                    "--",
                    repo_url,
                    str(workdir),
                ],
                self._root,
                env,
            )
        except (SourceDownloadError, asyncio.CancelledError):
            # Forge muette ou collecte arrêtée (ticket 3abe7ca7) : pas de clone partiel, que
            # la descente suivante prendrait pour une copie.
            shutil.rmtree(workdir, ignore_errors=True)
            raise
        if code != 0:
            shutil.rmtree(workdir, ignore_errors=True)
            raise SourceDownloadError(_ref_error(err))
        return await self._head(workdir, env)

    async def _update(self, workdir: Path, branch: str, env: dict[str, str]) -> str:
        # Fetch explicite de la branche suivie (gère aussi un changement de
        # branche dans le manifeste). La copie existante n'est pas touchée si la
        # forge refuse.
        try:
            # `--` avant le dépôt (ticket 65931471) : git lit des options après un
            # argument ; sans lui, une branche `--upload-pack=…` serait une option.
            code, _, err = await self._remote_git(
                ["fetch", "-q", "--", "origin", branch], workdir, env
            )
            if code != 0:
                raise SourceDownloadError(_ref_error(err))
            code, _, err = await self._local_git(
                ["reset", "-q", "--hard", "FETCH_HEAD"], workdir, env
            )
        except asyncio.CancelledError:
            # Collecte arrêtée (ticket 3abe7ca7) : git tué en plein `fetch` ou `reset` peut
            # laisser un verrou (`index.lock`, référence) que la santé locale (`rev-parse`)
            # ne voit pas ; chaque collecte suivante échouerait. La copie part, la suivante
            # reclone.
            shutil.rmtree(workdir, ignore_errors=True)
            raise
        if code != 0:
            raise SourceDownloadError("git_failed")
        return await self._head(workdir, env)

    async def _head(self, workdir: Path, env: dict[str, str]) -> str:
        code, out, _ = await self._local_git(["rev-parse", "HEAD"], workdir, env)
        if code != 0:
            raise SourceDownloadError("git_failed")
        return out.strip()

    @staticmethod
    def _reclone_mark(workdir: Path) -> Path:
        # À côté de la copie : un nom de source n'a jamais de point, aucune source ne
        # peut s'appeler ainsi.
        return workdir.with_name(f"{workdir.name}.repo-changed")

    def repo_changed(self, space_id: uuid.UUID, slug: str) -> bool:
        """La copie a été reclonée depuis un autre dépôt (ou une connexion à une autre
        adresse) et aucune collecte n'a encore été inscrite depuis (ticket 1cd69f74)."""
        return self._reclone_mark(self._safe_dir(space_id, slug)).exists()

    def acknowledge_repo_change(self, space_id: uuid.UUID, slug: str) -> None:
        """Une collecte du nouveau dépôt est inscrite : les suivantes redeviennent
        incrémentales."""
        self._reclone_mark(self._safe_dir(space_id, slug)).unlink(missing_ok=True)

    def source_path(self, space_id: uuid.UUID, slug: str) -> Path:
        """Répertoire du code descendu d'une source sur le volume (chemin validé)."""
        return self._safe_dir(space_id, slug)

    async def remove(self, space_id: uuid.UUID, slug: str) -> None:
        """Supprime le code descendu d'une source du volume (à la suppression de
        la source)."""
        workdir = self._safe_dir(space_id, slug)
        async with self._lock(str(workdir)):
            shutil.rmtree(workdir, ignore_errors=True)
            self._reclone_mark(workdir).unlink(missing_ok=True)
            log.info("source_code_removed", space_id=str(space_id), slug=slug)
