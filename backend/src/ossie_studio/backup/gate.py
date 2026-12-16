"""Pause des commandes git pendant la copie des volumes (ticket 4bd30611, pièges 5 et 6).

Copier un dépôt pendant un `commit`, un `fetch` ou un `gc --auto` donne un pack à moitié
écrit ou des objets perdus. Toute écriture dans un dépôt du volume de travail passe par
`gitcli.run_git` : requêtes, publication, vues des brouillons, espaces temporaires,
surveillant de branches, collectes, validation et tours des compagnons. C'est donc là, et
non tâche de fond par tâche de fond, que la sauvegarde les met en pause : une tâche
oubliée dans une liste écrirait pendant la copie, un passage unique n'oublie personne.

Seules les commandes lancées sous un dossier sauvegardé attendent : la descente du code
des sources (volume `sources`, hors archive) continue.

Une commande déjà lancée va au bout (la sauvegarde l'attend) : un git tué en plein commit
laisserait une copie à réparer. Une commande demandée pendant la copie attend sa fin, sans
échouer : une requête qui aurait déjà poussé ne doit pas tomber entre deux commandes.

Portée : le processus. Aujourd'hui uvicorn n'en lance qu'un (`CMD` du Dockerfile). Avec
plusieurs processus, le verrou des sauvegardes resterait partagé (verrou consultatif
PostgreSQL, `archive.BACKUP_LOCK_KEY`) mais la pause de git ne vaudrait que pour celui qui
sauvegarde : il faudrait alors un verrou de fichier sur le volume.
"""

from __future__ import annotations

import asyncio
import os
import weakref
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path


class GitBusyError(Exception):
    """Des commandes git tournaient encore au bout du délai : la sauvegarde renonce."""


def _under(path: Path, roots: Sequence[Path]) -> bool:
    # Dans les deux sens : `git clone` se lance depuis la racine du volume de travail et
    # écrit dans le dossier de l'espace, qui est SOUS son dossier courant.
    return any(path.is_relative_to(root) or root.is_relative_to(path) for root in roots)


def _real(path: Path) -> Path:
    # Chemin réel, liens résolus : une même copie atteinte par deux chemins est reconnue.
    return Path(os.path.realpath(path))


class GitGate:
    def __init__(self) -> None:
        self._roots: tuple[Path, ...] = ()
        self._running: list[Path] = []
        self._changed = asyncio.Condition()

    def _blocked(self, cwd: Path) -> bool:
        return bool(self._roots) and _under(cwd, self._roots)

    @asynccontextmanager
    async def command(self, cwd: Path) -> AsyncIterator[None]:
        """Le temps d'une commande git lancée dans `cwd`."""
        where = _real(cwd)
        async with self._changed:
            await self._changed.wait_for(lambda: not self._blocked(where))
            self._running.append(where)
        try:
            yield
        finally:
            async with self._changed:
                self._running.remove(where)
                self._changed.notify_all()

    @asynccontextmanager
    async def paused(self, roots: Sequence[Path], wait_seconds: float) -> AsyncIterator[None]:
        """Retient toute nouvelle commande sous `roots`, attend la fin de celles qui
        tournent (au plus `wait_seconds`, sinon `GitBusyError`), et relâche à la sortie."""
        resolved = tuple(_real(r) for r in roots)
        async with self._changed:
            self._roots = resolved
        try:
            try:
                async with asyncio.timeout(wait_seconds), self._changed:
                    await self._changed.wait_for(
                        lambda: not any(_under(p, resolved) for p in self._running)
                    )
            except TimeoutError:
                raise GitBusyError from None
            yield
        finally:
            async with self._changed:
                self._roots = ()
                self._changed.notify_all()


# Une barrière par boucle d'événements : la condition d'asyncio appartient à la boucle où
# elle a servi, et les tests en ouvrent une par test dans le même processus.
_GATES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, GitGate] = weakref.WeakKeyDictionary()


def git_gate() -> GitGate:
    loop = asyncio.get_running_loop()
    gate = _GATES.get(loop)
    if gate is None:
        gate = _GATES[loop] = GitGate()
    return gate
