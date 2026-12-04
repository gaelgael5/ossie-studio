"""Raw resté dans un dépôt de travail d'avant l'epic « Raw hors du dépôt de travail »
(ticket 1e5b3664) : le repérer, et en écrire la suppression dans le brouillon.

Raw vit en base, par espace : la collecte n'écrit plus rien sous `sources/<slug>/raw/`
du dépôt. Un dépôt peut pourtant en garder (collectes d'avant la bascule) : rien ne le
lit plus (index, validation, publication, explorateur — `paths.is_raw_path`). La page
Publier le signale et propose de le retirer : « Retirer sources/*/raw/ du dépôt »
supprime ces dossiers dans la vue de la personne, en **un seul** enregistrement du
brouillon, publié ensuite comme le reste. La base n'est pas touchée : le raw de chaque
source reste celui de sa dernière collecte.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

import structlog

from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.sources.paths import LEFTOVER_RAW_DIR, SOURCES_DIR

log = structlog.get_logger(__name__)

REMOVE_MESSAGE = "retire sources/*/raw/ du dépôt (raw vit en base)"


@dataclass(frozen=True)
class LeftoverRaw:
    """Le `raw/` resté sous une source : son slug et son nombre de fichiers."""

    source: str
    files: int


def _raw_dirs(workdir: Path) -> list[Path]:
    """Les dossiers `sources/<slug>/raw/` de la copie, triés (un lien symbolique n'est
    jamais suivi : la copie ne doit rien toucher hors d'elle)."""
    base = workdir / SOURCES_DIR
    if not base.is_dir() or base.is_symlink():
        return []
    out = []
    for child in sorted(base.iterdir()):
        raw = child / LEFTOVER_RAW_DIR
        if child.is_dir() and not child.is_symlink() and raw.is_dir() and not raw.is_symlink():
            out.append(raw)
    return out


def read_leftover_raw(workdir: Path) -> list[LeftoverRaw]:
    """Les sources de la copie qui gardent des fichiers sous `raw/`, avec leur nombre."""
    out = []
    for raw in _raw_dirs(workdir):
        count = sum(1 for p in raw.rglob("*") if p.is_file() or p.is_symlink())
        if count:
            out.append(LeftoverRaw(raw.parent.name, count))
    return out


def remove_leftover_raw_fn(workdir: Path) -> None:
    """Supprime tous les `sources/<slug>/raw/` de la copie (écriture du brouillon)."""
    for raw in _raw_dirs(workdir):
        shutil.rmtree(raw)


async def list_leftover_raw(
    workdir: DraftWorkdir, space: GitSpace, branch_slug: str, username: str, token: str | None
) -> list[LeftoverRaw]:
    """Le raw resté dans la vue de la personne (branche publiée et son brouillon)."""
    return await workdir.read_branch(
        space.id, branch_slug, space.repo_url, username, token, read_leftover_raw
    )


async def remove_leftover_raw(
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    author_name: str,
    author_email: str,
) -> str | None:
    """Écrit la suppression de tous les `sources/*/raw/` dans le brouillon de la
    personne, en un seul enregistrement. Rend le repère de révision du brouillon, None
    s'il n'y avait rien à retirer."""
    revision = await workdir.commit_to_branch(
        space.id,
        branch_slug,
        space.repo_url,
        username,
        token,
        author_name,
        author_email,
        REMOVE_MESSAGE,
        remove_leftover_raw_fn,
    )
    log.info("leftover_raw_removed", space_id=str(space.id), revision=revision)
    return revision
