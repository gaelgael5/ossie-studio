"""Vue éphémère d'un brouillon : la branche publiée avec le brouillon par-dessus.

Décision d'architecture (plan de l'epic « Brouillon personnel ») : les lectures
et écritures existantes travaillent sur un répertoire (`read_fn(Path)`,
`write_fn(Path)`, parseurs qui lisent des fichiers). Pour un utilisateur qui a un
brouillon, on matérialise donc un `git worktree` **détaché** posé sur la copie de
lecture (historique partagé : seul le checkout coûte), où le brouillon est
appliqué. La vue n'est **jamais une source de vérité** : elle se reconstruit à
l'identique depuis la base. Elle est supprimée après inactivité et à la
publication, si bien que l'espace occupé est borné par le nombre d'utilisateurs
**en train de travailler**, pas par le nombre de brouillons.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import structlog

from ossie_studio import read_timing
from ossie_studio.drafts.store import DraftChange, DraftObject
from ossie_studio.read_timing import DRAFT_LOAD, VIEW_LOCK_WAIT, WORKTREE, locked, step
from ossie_studio.spaces.gitcli import LINK_MODE, crosses_link_entry, link_entries, run_git
from ossie_studio.spaces.workdir import WorkdirError, WorkdirManager
from ossie_studio.tree_guard import (
    LinkedPathError,
    crosses_link_to,
    names_git_dir,
    read_plain_bytes,
)

log = structlog.get_logger(__name__)

_T = TypeVar("_T")

VIEWS_SUFFIX = ".views"
DEFAULT_MAX_IDLE_SECONDS = 1800


@dataclass(frozen=True)
class DraftState:
    """Ce que la vue doit refléter : identité et révision du brouillon (None =
    pas de brouillon, la vue égale la tête publiée) et ses objets."""

    draft_id: uuid.UUID | None
    revision: int
    objects: list[DraftObject]

    def stamp(self, head: str) -> str:
        return f"{head} {self.draft_id or '-'} {self.revision}"


@dataclass(frozen=True)
class ViewContext:
    """Remis à la fonction exécutée dans la vue."""

    path: Path
    env: dict[str, str]
    head: str


class DraftViewManager:
    """Vues éphémères, une par (espace, branche, utilisateur), sous un verrou par
    vue : deux gestes du même utilisateur sur la même branche se sérialisent."""

    def __init__(self, workdir: WorkdirManager) -> None:
        self._workdir = workdir
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def _view_dir(self, space_id: uuid.UUID, slug: str, user_id: uuid.UUID) -> Path:
        copy = self._workdir.copy_dir(space_id, slug)
        return copy.parent / _views_name(copy.name) / str(user_id)

    @staticmethod
    def _stamp_file(view: Path) -> Path:
        return view.parent / f"{view.name}.stamp"

    async def run(
        self,
        *,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        user_id: uuid.UUID,
        load: Callable[[], Awaitable[DraftState]],
        fn: Callable[[ViewContext], Awaitable[tuple[_T, DraftState | None]]],
    ) -> _T:
        """Prépare la vue de l'utilisateur (alignée sur la tête publiée, brouillon
        appliqué), puis exécute `fn` dedans. `load` est appelé **sous le verrou de
        la vue** (pas de mise à jour perdue entre deux onglets). `fn` rend son
        résultat et, s'il a modifié le brouillon, le nouvel état (la vue le
        reflète alors déjà : seul le témoin est mis à jour)."""
        view = self._view_dir(space_id, slug, user_id)
        stamp = self._stamp_file(view)
        # Verrou de la vue, partagé avec les écritures de la personne : attente mesurée.
        async with locked(self._lock(str(view)), VIEW_LOCK_WAIT):
            with step(DRAFT_LOAD):
                state = await load()
            read_timing.note(draft_objects=len(state.objects))
            async with self._workdir.read_copy(space_id, slug, repo_url, username, token) as (
                copy,
                env,
                head,
            ):
                with step(WORKTREE):
                    created = await self._ensure_worktree(copy, view, head, env)
                    current = stamp.read_text(encoding="utf-8") if stamp.exists() else ""
                    wanted = state.stamp(head)
                    read_timing.note(
                        worktree_reason=read_timing.worktree_reason(created, current, wanted)
                    )
                    if current != wanted:
                        await self._reset_to(view, head, env)
                        links = await link_entries(view, env, head, [o.path for o in state.objects])
                        _apply(view, state.objects, links)
                        stamp.write_text(wanted, encoding="utf-8")
            try:
                result, new_state = await fn(ViewContext(path=view, env=env, head=head))
            except BaseException:
                # Une écriture a pu laisser des fichiers dans la vue avant d'échouer :
                # sans témoin, la vue sera reconstruite depuis la base au prochain usage
                # (rien de non enregistré ne doit être vu ni capté plus tard).
                stamp.unlink(missing_ok=True)
                # Sans témoin, l'âge de la vue est celui de son dossier (`purge_idle`) :
                # il part de cet échec (ticket D24).
                _touch(view)
                raise
            if new_state is not None:
                stamp.write_text(new_state.stamp(head), encoding="utf-8")
            else:
                stamp.touch()
            return result

    async def _ensure_worktree(
        self, copy: Path, view: Path, head: str, env: dict[str, str]
    ) -> bool:
        """Crée le worktree s'il manque ; True s'il vient d'être créé."""
        if not _prepare_view_dir(view):
            return False
        await run_git(["worktree", "prune"], copy, env)
        code, _, err = await run_git(
            ["worktree", "add", "-q", "--detach", str(view), head], copy, env
        )
        if code != 0:
            log.warning("draft_view_create_failed", view=str(view), err=err[:200])
            raise WorkdirError("git_failed")
        self._stamp_file(view).unlink(missing_ok=True)
        return True

    @staticmethod
    async def _reset_to(view: Path, head: str, env: dict[str, str]) -> None:
        code, _, _ = await run_git(["checkout", "-q", "--detach", "-f", head], view, env)
        if code != 0:
            raise WorkdirError("git_failed")
        # `-ff` : un seul `-f` laisse en place un dépôt imbriqué (un dossier `.git` sous la
        # racine), qu'une vue écrite avant la règle de la faille C1 peut garder, et que le
        # `git add -A` suivant examinerait.
        await run_git(["clean", "-q", "-ffdx"], view, env)

    def lock_for(self, space_id: uuid.UUID, slug: str, user_id: uuid.UUID) -> asyncio.Lock:
        """Verrou de la vue d'un utilisateur : toute modification de son brouillon
        (écriture, fusion, retrait après publication) le prend, pour qu'aucune ne
        s'intercale entre la lecture d'un état et son enregistrement."""
        return self._lock(str(self._view_dir(space_id, slug, user_id)))

    async def discard(self, space_id: uuid.UUID, slug: str, user_id: uuid.UUID) -> None:
        """Supprime la vue (publication, abandon du brouillon)."""
        view = self._view_dir(space_id, slug, user_id)
        async with self._lock(str(view)):
            await self._remove(view)

    async def _remove(self, view: Path) -> None:
        copy = view.parent.parent / _copy_name(view.parent.name)
        if (copy / ".git").exists():
            await run_git(["worktree", "remove", "--force", str(view)], copy, {})
            await run_git(["worktree", "prune"], copy, {})
        shutil.rmtree(view, ignore_errors=True)
        self._stamp_file(view).unlink(missing_ok=True)

    async def discard_user(self, user_id: uuid.UUID) -> int:
        """Supprime toutes les vues d'une personne (compte supprimé, ticket 5f912462) : sans
        attendre leur purge, elles portaient son brouillon. Rend leur nombre."""
        removed = 0
        for view in self._workdir.root.glob(f"*/.*{VIEWS_SUFFIX}/{user_id}"):
            async with self._lock(str(view)):
                await self._remove(view)
            removed += 1
        for legacy in _legacy_views(self._workdir.root):
            view = legacy / str(user_id)
            if view.exists():
                shutil.rmtree(view, ignore_errors=True)
                (legacy / f"{user_id}.stamp").unlink(missing_ok=True)
                removed += 1
        return removed

    def _last_used(self, view: Path) -> float | None:
        """Dernier usage d'une vue : son témoin, mis à jour à chaque usage ; sans témoin
        (supprimé après un échec, ou jamais écrit), son dossier (ticket D24). None si la
        vue n'existe plus."""
        for path in (self._stamp_file(view), view):
            try:
                return path.stat().st_mtime
            except FileNotFoundError:
                continue
        return None

    async def purge_idle(self, max_idle_seconds: int = DEFAULT_MAX_IDLE_SECONDS) -> int:
        """Supprime les vues inutilisées depuis `max_idle_seconds` ; rend leur nombre."""
        root = self._workdir.root
        now = time.time()
        removed = 0
        # Une vue a deux entrées, son dossier et son témoin, dans un ordre quelconque : elle
        # est examinée et comptée une seule fois. L'une des deux peut manquer.
        entries = root.glob(f"*/.*{VIEWS_SUFFIX}/*")
        for view in {e.with_name(e.name.removesuffix(".stamp")) for e in entries}:
            lock = self._lock(str(view))
            if lock.locked():
                continue
            # L'âge se lit sous le verrou : une vue réutilisée ou supprimée pendant
            # l'attente n'est plus à purger.
            async with lock:
                last_used = self._last_used(view)
                if last_used is None or now - last_used < max_idle_seconds:
                    continue
                await self._remove(view)
            removed += 1
        removed += await _purge_legacy(root, now, max_idle_seconds)
        if removed:
            log.info("draft_views_purged", count=removed)
        return removed


def _views_name(copy_name: str) -> str:
    """Dossier des vues d'une copie, à côté d'elle. Il commence par un point, qu'un nom
    de branche ne peut pas porter en tête (`is_valid_git_ref`, règle de git) : aucune
    branche n'a ce dossier pour copie (ticket D24 : la branche `main.views` partageait
    le dossier des vues de `main`)."""
    return f".{copy_name}{VIEWS_SUFFIX}"


def _copy_name(views_name: str) -> str:
    return views_name.removeprefix(".").removesuffix(VIEWS_SUFFIX)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return 0.0


def _touch(path: Path) -> None:
    try:
        os.utime(path)
    except OSError:
        pass


def _legacy_views(root: Path) -> list[Path]:
    """Dossiers de vues de l'ancienne disposition (`<copie>.views`, avant le ticket
    D24). Une copie de branche dont le nom finit par `.views` a son `.git` : elle
    n'en est pas un."""
    return [
        path
        for path in root.glob(f"*/*{VIEWS_SUFFIX}")
        if not path.name.startswith(".") and path.is_dir() and not (path / ".git").exists()
    ]


async def _purge_legacy(root: Path, now: float, max_idle_seconds: int) -> int:
    """Retire les vues de l'ancienne disposition, que plus rien n'utilise, une fois le
    délai passé ; leur copie oublie ensuite leurs worktrees. Rend leur nombre."""
    removed = 0
    for legacy in _legacy_views(root):
        if now - _mtime(legacy) < max_idle_seconds:
            continue
        removed += sum(1 for p in legacy.iterdir() if p.is_dir())
        shutil.rmtree(legacy, ignore_errors=True)
        copy = legacy.parent / legacy.name.removesuffix(VIEWS_SUFFIX)
        if (copy / ".git").exists():
            await run_git(["worktree", "prune"], copy, {})
    return removed


def _prepare_view_dir(view: Path) -> bool:
    """True s'il faut créer le worktree (absent) ; nettoie un reste éventuel."""
    if (view / ".git").exists():
        return False
    if view.exists():
        shutil.rmtree(view, ignore_errors=True)
    view.parent.mkdir(parents=True, exist_ok=True)
    return True


def _apply(view: Path, objects: list[DraftObject], links: AbstractSet[str] = frozenset()) -> None:
    """Applique le brouillon à la vue. `links` : les entrées de la tête que git connaît
    comme des liens (`link_entries`)."""
    for obj in objects:
        target = view / obj.path
        # Règle de sécurité (ticket 280c9dc9) : git recrée dans la vue les liens
        # symboliques poussés sur la forge ; écrire ou supprimer à travers l'un d'eux
        # touche un fichier du serveur, jusqu'à `askpass.sh` que git exécute avec les
        # jetons. L'objet est ignoré, volontairement, plutôt que refusé : tout geste
        # sur le brouillon reconstruit la vue, « Annuler » compris, et un refus ici
        # enfermerait la personne avec un objet qu'elle ne pourrait plus retirer. La
        # restauration d'une archive et la publication, elles, refusent.
        # Depuis `core.symlinks=false` (décision de Gael, ticket 15e80eea), le lien est
        # extrait en fichier texte : seul git le sait encore (`links`), et écrire dans ce
        # fichier changerait la cible du lien. Supprimer le lien lui-même reste permis.
        # Faille C1 du 17/12/2026 : un objet sous un dossier `.git` poserait un dépôt
        # imbriqué, dont git exécute la configuration. Ignoré pour la même raison qu'un
        # lien (brouillon enregistré avant la règle de `validate_draft_path`).
        if names_git_dir(obj.path):
            log.warning("draft_object_skipped_git_dir", path=obj.path)
            continue
        writing = obj.content is not None
        if crosses_link_to(view, target, itself=writing) or crosses_link_entry(
            obj.path, links, itself=writing
        ):
            log.warning("draft_object_skipped_link", path=obj.path)
            continue
        try:
            if obj.content is None:
                target.unlink(missing_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(obj.content)
        except (NotADirectoryError, IsADirectoryError, FileExistsError):
            # Un fichier occupe la place d'un dossier du chemin, ou un dossier celle du
            # fichier : un fichier poussé sur la forge, ou, depuis la décision du ticket
            # 15e80eea (`core.symlinks=false`), le fichier texte qui remplace un lien vers
            # un dossier. Ignoré pour la même raison qu'un lien, au lieu d'une erreur qui
            # empêcherait toute reconstruction de la vue.
            log.warning("draft_object_skipped_blocked", path=obj.path)


async def capture_changes(ctx: ViewContext) -> list[DraftChange]:
    """Tous les objets de la vue qui diffèrent de la tête publiée, avec le blob
    du même chemin à la tête (None s'il n'y existe pas). C'est l'état complet du
    brouillon après une écriture.

    `-f` (ticket C4) : un fichier écrit par Ossie entre dans le brouillon même si le
    `.gitignore` du dépôt l'ignore ; sans lui, l'objet que la personne a demandé était
    perdu sans un mot. La vue ne contient rien d'autre que la tête et le brouillon :
    `_reset_to` en retire tout fichier non suivi, ignoré compris."""
    await run_git(["add", "-A", "-f"], ctx.path, ctx.env)
    code, out, _ = await run_git(
        ["diff", "--cached", "--name-status", "--no-renames", "-z", "HEAD"], ctx.path, ctx.env
    )
    if code != 0:
        raise WorkdirError("git_failed")
    fields = [f for f in out.split("\0") if f]
    entries = list(zip(fields[0::2], fields[1::2], strict=False))
    if not entries:
        return []
    code, tree, _ = await run_git(["ls-tree", "-r", "-z", "HEAD"], ctx.path, ctx.env)
    blobs: dict[str, str] = {}
    links: set[str] = set()
    for line in tree.split("\0"):
        if not line:
            continue
        meta, path = line.split("\t", 1)
        mode, _kind, blobs[path] = meta.split()
        if mode == LINK_MODE:
            links.add(path)
    changes: list[DraftChange] = []
    for status, path in entries:
        content = None
        if not status.startswith("D") and path in links:
            # Le fichier texte qui remplace un lien depuis `core.symlinks=false` (ticket
            # 15e80eea) : git garde son mode, l'écrire changerait la cible du lien que la
            # publication pousserait. Refusé comme une écriture à travers un lien.
            log.warning("draft_capture_refused_link", path=path)
            raise WorkdirError("draft_path_invalid")
        if not status.startswith("D"):
            # Un lien n'entre jamais dans le brouillon (ticket 280c9dc9) : une écriture
            # qui déplace ou crée un lien le ferait capter comme un fichier, avec pour
            # contenu celui de sa cible — un fichier du serveur, que la personne
            # relirait ensuite dans son brouillon. L'écriture entière est refusée.
            try:
                content = read_plain_bytes(ctx.path, ctx.path / path)
            except LinkedPathError:
                log.warning("draft_capture_refused_link", path=path)
                raise WorkdirError("draft_path_invalid") from None
        changes.append(DraftChange(path=path, current_blob=blobs.get(path), content=content))
    return changes
