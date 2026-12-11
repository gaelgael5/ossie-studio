"""Les fiches des producteurs de contenu calculées dans l'arbre d'une branche (epic
bc81f597) : à la publication (ticket cae6084d), au commit des corrections d'un relecteur,
et avant « Accepter et fusionner », où la base est d'abord fusionnée dans la branche.

Décisions de Gael du 11 décembre 2026 (« 1.oui 2.oui ») :
1. « Enregistrer les corrections » recalcule les fiches de la branche en attente au commit
   des corrections, avec le même calcul que la publication, la même écriture minimale et
   le même refus `publish_fiche_failed` ;
2. « Accepter et fusionner » fusionne la base dans la branche et recalcule les fiches
   avant la fusion ; un conflit sur un fichier qui n'est pas une fiche reste traité comme
   avant (la forge en décide)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from ossie_studio.cartographie.fiches import Linker
from ossie_studio.cartographie.gabarits import GENERATED_DIR, fiche_of_path
from ossie_studio.cartographie.production import (
    Change,
    FicheFailed,
    Production,
    is_relevant,
    produce,
)
from ossie_studio.drafts.publish_progress import STEP_FICHES, ProgressKey, PublishProgress
from ossie_studio.errors import ApiError
from ossie_studio.spaces.gitcli import read_blobs, run_git, tree_blobs
from ossie_studio.spaces.workdir import PublishObject, WorkdirError
from ossie_studio.spaces.worktrees import TempWorkspace


def fiche_failed_error(exc: FicheFailed) -> ApiError:
    """Le refus d'une fiche qui ne se calcule pas : rien n'est poussé, rien n'est
    enregistré (comme la règle d'or)."""
    return ApiError(
        "publish_fiche_failed",
        status_code=409,
        objet=exc.name,
        ref=exc.ref,
        gabarit=exc.gabarit,
        cause=exc.cause,
    )


async def produce_fiches(
    ws: TempWorkspace,
    objects: list[PublishObject],
    link: Linker,
    progress: PublishProgress | None = None,
    key: ProgressKey | None = None,
) -> Production:
    """Les fiches d'un lot, calculées dans l'arbre de travail de `ws`, qui porte déjà les
    `objects` écrits. Ce que le lot change se lit contre la tête de la branche ; les
    fiches de la branche aussi, pour n'écrire que celles qui diffèrent. Le calcul tourne
    hors de la boucle des requêtes et, avec `progress`, rend compte de son avancement.
    Lève `FicheFailed` sur la première fiche qui ne se calcule pas."""
    relevant = [o for o in objects if is_relevant(o.path)]
    if not relevant:
        # Rien de ce qui fait une fiche : la cartographie n'est même pas lue.
        return Production()
    if progress is not None and key is not None:
        progress.set(key, STEP_FICHES)
    blobs = await tree_blobs(ws.path, ws.env, "HEAD", [o.path for o in relevant])
    contents = await read_blobs(ws.path, ws.env, list(blobs.values()))
    changes = [
        Change(o.path, contents.get(blobs[o.path]) if o.path in blobs else None, o.content)
        for o in relevant
    ]
    head = await tree_blobs(ws.path, ws.env, "HEAD", [GENERATED_DIR])

    def report(done: int, total: int) -> None:
        if progress is not None and key is not None:
            progress.set(key, STEP_FICHES, done, total)

    return await asyncio.to_thread(produce, ws.path, changes, head, link, report)


@dataclass
class BaseMerge:
    """La base fusionnée dans l'arbre de travail, pas encore commitée."""

    production: Production
    # Les fiches en conflit entre la base et la branche, résolues par le calcul.
    conflicts: list[str] = field(default_factory=list)

    @property
    def needed(self) -> bool:
        """Faut-il pousser la fusion ? Sans conflit ni fiche à corriger, la forge
        fusionne la branche telle quelle au même résultat : rien à ajouter."""
        return bool(self.conflicts or self.production.writes)


async def merge_base(
    ws: TempWorkspace, link: Linker, author_name: str, author_email: str
) -> BaseMerge | None:
    """Fusionne la base (`origin/<base>`) dans la branche ouverte dans `ws`, sans commit,
    puis recalcule les fiches sur l'état fusionné ; l'appelant commite et pousse si
    `needed`. None : la branche contient déjà la base, ou un fichier qui n'est pas une
    fiche est en conflit (fusion abandonnée, rien n'a changé dans l'arbre).

    Les fiches en conflit sont d'abord prises dans la base, puis toujours recalculées.
    Ce que la fusion apporte à la branche (les publications acceptées depuis son départ)
    passe par la même production qu'une publication : toutes les fiches qu'il touche sont
    recalculées, y compris celles que la seule branche connaît.
    Lève `FicheFailed` sur la première fiche qui ne se calcule pas."""
    base_ref = f"refs/remotes/origin/{ws.base}"
    env = {
        **ws.env,
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
    }
    code, _, _ = await run_git(["merge-base", "--is-ancestor", base_ref, "HEAD"], ws.path, env)
    if code == 0:
        return None
    code, _, _ = await run_git(["merge", "--no-commit", "--no-ff", "-q", base_ref], ws.path, env)
    conflicts: list[str] = []
    if code != 0:
        listed, out, _ = await run_git(
            ["diff", "--name-only", "-z", "--diff-filter=U"], ws.path, env
        )
        conflicts = sorted(p for p in out.split("\0") if p)
        if listed != 0 or not conflicts:
            raise WorkdirError("git_failed")
        if any(fiche_of_path(path) is None for path in conflicts):
            await run_git(["merge", "--abort"], ws.path, env)
            return None
        for path in conflicts:
            await _take_base(ws, env, base_ref, path)
    code, tree, _ = await run_git(["write-tree"], ws.path, env)
    if code != 0 or not tree.strip():
        raise WorkdirError("git_failed")
    code, out, _ = await run_git(
        ["diff", "--name-only", "-z", "--no-renames", "HEAD", tree.strip()], ws.path, env
    )
    if code != 0:
        raise WorkdirError("git_failed")
    paths = sorted({p for p in out.split("\0") if p} | set(conflicts))
    blobs = await tree_blobs(ws.path, env, tree.strip(), paths)
    contents = await read_blobs(ws.path, env, list(blobs.values()))
    merged = [PublishObject(p, None, contents.get(blobs[p]) if p in blobs else None) for p in paths]
    production = await produce_fiches(ws, merged, link)
    await ws.write([PublishObject(w.path, None, w.content) for w in production.writes])
    return BaseMerge(production, conflicts)


async def _take_base(ws: TempWorkspace, env: dict[str, str], base_ref: str, path: str) -> None:
    """Résout le conflit d'une fiche par sa version de la base (ou son absence) ; le
    calcul la remplace ensuite."""
    exists, _, _ = await run_git(["cat-file", "-e", f"{base_ref}:{path}"], ws.path, env)
    if exists == 0:
        args = ["checkout", base_ref, "--", path]
    else:
        args = ["rm", "-q", "-f", "--ignore-unmatch", "--", path]
    code, _, _ = await run_git(args, ws.path, env)
    if code != 0:
        raise WorkdirError("git_failed")
