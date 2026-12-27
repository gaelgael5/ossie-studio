"""Outils de test du modèle « brouillon » : une copie de travail vue par un
utilisateur (DraftWorkdir) branchée sur une base de test, et un collecteur qui
l'utilise par défaut."""

from __future__ import annotations

import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI

from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.sources.collect import CollectReport, SourceCollector
from ossie_studio.sources.download import SourceDownloader
from ossie_studio.sources.raw_store import db_load_raw_files
from ossie_studio.spaces.views import DraftViewManager
from ossie_studio.spaces.workdir import WorkdirManager
from tests.space_connection_helpers import insert_space


async def draft_workdir(
    app: FastAPI, tmp_path: Path, space_url: str, branch_slug: str = "principale"
) -> tuple[WorkdirManager, DraftWorkdir, GitSpace]:
    """Espace + branche + utilisateur en base, et la copie de travail de cet
    utilisateur sur cette branche (volume de travail sous `tmp_path/work`)."""
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval(
            "INSERT INTO users (email, role) VALUES ($1, 'user') RETURNING id",
            f"u-{uuid.uuid4().hex[:8]}@x.org",
        )
        slug = f"s-{uuid.uuid4().hex[:8]}"
        await conn.execute(
            "INSERT INTO secrets (slug, label, category, value_encrypted) "
            "VALUES ($1, 's', 'github', '\\x00')",
            slug,
        )
        connection_id = await conn.fetchval(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, last_status) "
            "VALUES ($1, $1, 'github', 'https://g', $1, 'i', 'valid') RETURNING id",
            slug,
        )
        space_id = await insert_space(conn, name=slug, like=connection_id, repo_url=space_url)
        # La connexion du dépôt est la copie rangée dans l'espace (ticket fd8c350e).
        connection_id = await conn.fetchval(
            "SELECT connection_id FROM git_spaces WHERE id = $1", space_id
        )
        branch_id = await conn.fetchval(
            "INSERT INTO space_branches (space_id, label, slug, kind, git_ref) "
            "VALUES ($1, 'Principale', $2, 'base', $3) RETURNING id",
            space_id,
            branch_slug,
            f"work/{branch_slug}",
        )
    manager = WorkdirManager(tmp_path / "work")
    workdir = DraftWorkdir(manager, DraftViewManager(manager), app.state.pool, user_id, branch_id)
    space = GitSpace(
        id=space_id,
        name=slug,
        connection_id=connection_id,
        repo_url=space_url,
        last_probe_status="valid",
        last_probe_at=None,
        created_at=datetime.now(UTC),
    )
    return manager, workdir, space


def view_dir(tmp_path: Path, space: GitSpace, branch_slug: str = "principale") -> Path:
    """Vue éphémère (la seule) de la branche : là où l'utilisateur voit son brouillon."""
    views = sorted((tmp_path / "work" / str(space.id) / f".work~{branch_slug}.views").glob("*"))
    dirs = [v for v in views if v.is_dir()]
    assert dirs, "aucune vue de brouillon"
    return dirs[0]


def raw_copy_dir(root: Path, slug: str) -> Path:
    """Où `DraftCollector` pose la copie de lecture du raw en base d'une source."""
    return root / "sources" / slug / "raw"


class DraftCollector(SourceCollector):
    """Collecteur de test : la personne de `workdir` collecte (sa vue sert au contrôle
    de la source déclarée quand `require_manifest` est posé).

    La collecte n'écrit que dans la base (ticket 1e5b3664). Pour que les tests des
    parseurs lisent ce qu'elle a produit comme des fichiers, chaque collecte recopie le
    raw de la source **lu en base** sous `raw_copy` (`raw_copy_dir`) : une copie de
    lecture, hors du dépôt de travail, que l'application ne lit jamais."""

    def __init__(
        self,
        downloader: SourceDownloader,
        manager: WorkdirManager,
        workdir: DraftWorkdir,
        raw_copy: Path,
    ) -> None:
        super().__init__(downloader, workdir._pool)
        self._workdir = manager
        self.dw = workdir
        self.raw_copy = raw_copy

    async def _copy_raw(self, space: GitSpace, slug: str) -> None:
        async with self._pool.acquire() as conn:
            files = await db_load_raw_files(conn, space.id, slug)
        target = raw_copy_dir(self.raw_copy, slug)
        if target.is_dir():
            shutil.rmtree(target)
        for path, content in files.items():
            (target / path).parent.mkdir(parents=True, exist_ok=True)
            (target / path).write_text(content, encoding="utf-8")

    async def collect(self, **kwargs: object) -> CollectReport:  # type: ignore[override]
        kwargs.setdefault("workdir", self.dw)
        report = await super().collect(**kwargs)  # type: ignore[arg-type]
        await self._copy_raw(kwargs["space"], str(kwargs["source_slug"]))  # type: ignore[arg-type]
        return report

    async def collect_sql(self, **kwargs: object) -> CollectReport:  # type: ignore[override]
        kwargs.setdefault("workdir", self.dw)
        report = await super().collect_sql(**kwargs)  # type: ignore[arg-type]
        await self._copy_raw(kwargs["space"], str(kwargs["source_slug"]))  # type: ignore[arg-type]
        return report

    async def collect_salesforce(self, **kwargs: object) -> CollectReport:  # type: ignore[override]
        kwargs.setdefault("workdir", self.dw)
        report = await super().collect_salesforce(**kwargs)  # type: ignore[arg-type]
        await self._copy_raw(kwargs["space"], str(kwargs["source_slug"]))  # type: ignore[arg-type]
        return report
