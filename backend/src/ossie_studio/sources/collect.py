from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import asyncpg
import structlog

from ossie_studio.databases.base import DatabaseEngine, DbEngineError
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.parsers.application import is_view_name
from ossie_studio.parsers.avro import inspect_contract as inspect_avro
from ossie_studio.parsers.base import (
    CIBLE_RAW,
    STATUT_ERREUR,
    STATUT_IGNORE,
    FileRow,
    OutputAction,
    ParseNote,
    Plugin,
    PluginContext,
    PluginError,
    PluginResult,
    RawAccess,
    matches_globs,
)
from ossie_studio.parsers.diagrams import FoundDiagram
from ossie_studio.parsers.graphql import inspect_contract as inspect_graphql
from ossie_studio.parsers.openapi import FoundContract, inspect_contract
from ossie_studio.parsers.registry import contract_plugins, diagram_plugins, select_code_plugins
from ossie_studio.parsers.wsdl import inspect_contract as inspect_wsdl
from ossie_studio.sources.collect_core import RAW_DIR, checksum
from ossie_studio.sources.contract_links import sync_contract_links
from ossie_studio.sources.csharp_modules import csharp_module_actions
from ossie_studio.sources.download import SourceDownloader, SourceDownloadError
from ossie_studio.sources.jvm_modules import jvm_module_actions, read_jvm_projects
from ossie_studio.sources.module_functions import sync_module_functions
from ossie_studio.sources.module_views import sync_module_views
from ossie_studio.sources.npm_modules import npm_module_actions, read_npm_projects
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR
from ossie_studio.sources.progress import CollectProgress
from ossie_studio.sources.python_modules import python_module_actions, read_python_projects
from ossie_studio.sources.raw_index import db_refresh_raw_facts
from ossie_studio.sources.raw_store import CollectionInfo, db_load_raw_files, db_store_collection
from ossie_studio.sources.schema_resolve import (
    ProjectMap,
    SchemaIndex,
    is_schema_path,
    read_project_map,
    resolve_source_schemas,
)
from ossie_studio.sources.sql_extract import object_to_source, source_key, sql_extractor
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)


class CollectionError(Exception):
    """Collecte refusée ou impossible, portée par un code stable (branch_behind,
    branch_not_found, repo_not_found, auth_failed, forge_unreachable, git_failed)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class FileStatus:
    """Une ligne de la table de travail à l'issue d'une collecte."""

    path: str
    crc: str
    cible: str
    statut: str
    message: str = ""


@dataclass
class CollectReport:
    source_commit: str
    local_commit: str | None
    added: int
    modified: int
    deleted: int
    unchanged: int
    read: int
    retained: int
    errors: list[PluginError]
    duration_ms: int
    resolved: int = 0
    files: list[FileStatus] = field(default_factory=list)
    # Avertissements : fichiers traités, avec un import ou un type non suivi.
    notes: list[ParseNote] = field(default_factory=list)


# Dossiers exclus du scan par défaut (surchargeables dans le manifeste).
DEFAULT_EXCLUSIONS = ("node_modules", "vendor", ".git")


def normalize_exclusion(entry: str) -> str:
    """Une exclusion saisie : sans espaces ni barres de bord, chemin POSIX."""
    return entry.strip().replace("\\", "/").strip("/")


def is_excluded(rel: str, exclusions: list[str] | None) -> bool:
    """Le fichier (chemin relatif POSIX) tombe-t-il sous une exclusion ?

    - une exclusion **sans** `/` est un nom de dossier, exclu où qu'il soit
      (`tests`, `node_modules`) ;
    - une exclusion **avec** `/` est un chemin depuis la racine du dépôt,
      exclu avec tout ce qu'il contient (`src/Pssa.Colis21.Tests`) ;
    - une exclusion avec `*` est un motif sur le chemin (`**/test/**`).

    Les défauts (`node_modules`, `vendor`, `.git`) s'appliquent toujours : une
    exclusion saisie s'y ajoute, elle ne les remplace pas (sinon déclarer une
    exclusion faisait réapparaître les dépendances embarquées)."""
    parts = rel.split("/")
    names = set(DEFAULT_EXCLUSIONS)
    paths: list[str] = []
    patterns: list[str] = []
    for raw in exclusions or []:
        entry = normalize_exclusion(raw)
        if not entry:
            continue
        if "*" in entry or "?" in entry:
            patterns.append(entry)
        elif "/" in entry:
            paths.append(entry)
        else:
            names.add(entry)
    if any(part in names for part in parts[:-1]):
        return True
    if any(rel == p or rel.startswith(f"{p}/") for p in paths):
        return True
    return any(matches_globs([p], rel) for p in patterns)


def _read_source_files(
    root: Path,
    *,
    directories: list[str] | None = None,
    exclusions: list[str] | None = None,
    progress: CollectProgress | None = None,
    patterns: list[str] | None = None,
) -> dict[str, bytes]:
    """Lit les fichiers du code descendu, chemin relatif POSIX → octets. Le
    processus maître applique les sous-répertoires du manifeste (si donnés) et les
    exclusions (`is_excluded`). Un fichier exclu n'est pas lu : à la collecte
    suivante, les schémas qu'il avait produits sont retirés de raw/."""
    files: dict[str, bytes] = {}
    if not root.is_dir():
        return files
    roots = [r.strip("/") for r in (directories or []) if r.strip("/")]
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if is_excluded(rel, exclusions):
            continue
        if roots and not any(rel == r or rel.startswith(f"{r}/") for r in roots):
            continue
        # Lecture limitée à certains motifs (recherche des contrats : inutile de
        # lire tout le code pour n'en regarder que les YAML / JSON).
        if patterns is not None and not matches_globs(patterns, rel.lower()):
            continue
        files[rel] = path.read_bytes()
        if progress is not None:
            progress.scanned = len(files)  # compteur affiché pendant le scan
    return files


def _raw_dir(work_copy: Path, source_slug: str) -> Path:
    return work_copy / SOURCES_DIR / source_slug / RAW_DIR


def _read_view_files(work_copy: Path, source_slug: str) -> dict[str, str]:
    """Les `.view.yaml` des modules dans `raw/` de la vue (chemin relatif → texte) :
    les ancres déplacées à l'écran (ticket a1fd0663) y sont du travail humain, écrit
    dans le brouillon de la personne. Tant qu'elles vivent sous `raw/`, la vue de la
    personne fait foi sur la base pour ces fichiers."""
    raw = _raw_dir(work_copy, source_slug)
    if not raw.is_dir():
        return {}
    return {
        path.relative_to(raw).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(raw.rglob("*"))
        if path.is_file() and is_view_name(path.name)
    }


class _RawSnapshot(RawAccess):
    """Accès lecture seule à `raw/` depuis un instantané en mémoire."""

    def __init__(self, files: dict[str, str]) -> None:
        self._files = files
        self._index: SchemaIndex | None = None

    def read_index(self, name: str) -> str | None:
        return self._files.get(name)

    def read_output(self, path: str) -> str | None:
        return self._files.get(path)

    def list_outputs(self) -> dict[str, str]:
        return dict(self._files)

    def find_schema(self, name: str) -> str | None:
        if self._index is None:
            self._index = SchemaIndex({p: c for p, c in self._files.items() if is_schema_path(p)})
        return self._index.resolve(name)


def _next_raw_state(
    before: dict[str, str], writes: list[OutputAction], deletes: list[str]
) -> dict[str, str]:
    """État raw d'une source après une collecte : les actions de tous les plugins
    appliquées à l'état d'avant (écritures puis suppressions, comme sur le disque)."""
    after = dict(before)
    for action in writes:
        after[action.path] = action.content
    for dest in deletes:
        after.pop(dest, None)
    return after


def _mirror_raw(
    work_copy: Path,
    source_slug: str,
    files: dict[str, str],
    *,
    require_manifest: bool = False,
) -> None:
    """Recopie l'état raw de la source (celui de la base) dans `raw/` de la vue : un
    fichier écrit s'il diffère, retiré s'il n'est plus produit. `raw/` reste ainsi le
    reflet de la dernière collecte de l'espace, quelle que soit la branche qui l'a
    lancée — jusqu'à la bascule où la collecte n'écrira plus dans le dépôt (ticket
    1e5b3664). Les plugins ne touchent jamais au disque eux-mêmes."""
    # Source supprimée dans le brouillon pendant la collecte (ticket 8d1c07a3) : rien
    # n'est écrit, sinon le raw recréerait un dossier de source sans manifeste. Le
    # contrôle a lieu ici, dans l'écriture même, où la vue est celle du moment.
    # `require_manifest` : posé par la collecte de l'application ; le collecteur seul
    # (tests, outils) écrit dans une copie qui n'a pas toujours de manifeste.
    manifest = work_copy / SOURCES_DIR / source_slug / MANIFEST_FILENAME
    if require_manifest and not manifest.is_file():
        raise CollectionError("source_not_found")
    raw = _raw_dir(work_copy, source_slug)
    present = (
        {p.relative_to(raw).as_posix() for p in raw.rglob("*") if p.is_file()}
        if raw.is_dir()
        else set()
    )
    for path, content in sorted(files.items()):
        target = raw / path
        if path in present and target.read_text(encoding="utf-8") == content:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for path in sorted(present - files.keys()):
        (raw / path).unlink(missing_ok=True)


@dataclass
class _Aggregate:
    writes: list[OutputAction] = field(default_factory=list)
    deletes: list[str] = field(default_factory=list)
    errors: list[PluginError] = field(default_factory=list)
    notes: list[ParseNote] = field(default_factory=list)
    added: int = 0
    modified: int = 0
    deleted: int = 0
    unchanged: int = 0
    read: int = 0
    retained: int = 0

    def merge(self, result: PluginResult) -> None:
        self.writes += result.writes
        self.deletes += result.deletes
        self.errors += result.errors
        self.notes += result.notes
        self.added += result.added
        self.modified += result.modified
        self.deleted += result.deleted
        self.unchanged += result.unchanged
        self.read += result.read
        self.retained += result.retained


class SourceCollector:
    """Orchestre une collecte : état raw de la source en base → inventaire des
    fichiers → exécution des plugins **en série** → nouvel état raw, inscrit en base
    et recopié dans le brouillon. Raw est par espace (ticket 8f46251b) : un verrou
    par (espace, source) garantit une seule collecte à la fois sur une même source,
    quelle que soit la branche qui la lance."""

    def __init__(self, downloader: SourceDownloader, pool: asyncpg.Pool) -> None:
        # La copie de travail n'est plus fixée ici : chaque collecte reçoit celle
        # de la personne qui la lance (DraftWorkdir), et écrit dans SON brouillon.
        self._downloader = downloader
        self._pool = pool
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    @asynccontextmanager
    async def _db(self, conn: asyncpg.Connection | None) -> AsyncIterator[asyncpg.Connection]:
        """La connexion de l'appelant si elle est donnée (tâche de collecte : ne pas en
        prendre une seconde au pool), sinon une du pool (tests, outils)."""
        if conn is not None:
            yield conn
        else:
            async with self._pool.acquire() as acquired:
                yield acquired

    async def _run(
        self,
        *,
        workdir: DraftWorkdir,
        space: GitSpace,
        branch_slug: str,
        branch_label: str,
        space_username: str,
        space_token: str | None,
        source_slug: str,
        source_files: dict[str, bytes],
        plugins: list[Plugin],
        author_name: str,
        author_email: str,
        force: bool,
        source_commit: str,
        start: float,
        plugin_params: dict[str, dict[str, str]],
        commit_descriptor: str = "",
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        conn: asyncpg.Connection | None = None,
    ) -> CollectReport:
        progress = progress or CollectProgress()
        progress.scanned = len(source_files)
        # 1. État raw de la source en base (index et sorties des plugins) : celui de sa
        # dernière collecte dans l'espace, accès lecture seule pour les plugins. Les
        # ancres des vues de modules, travail humain, sont celles de la vue.
        async with self._db(conn) as db:
            raw_before = await db_load_raw_files(db, space.id, source_slug)
        try:
            view_files = await workdir.read_branch(
                space.id,
                branch_slug,
                space.repo_url,
                space_username,
                space_token,
                lambda wc: _read_view_files(wc, source_slug),
            )
        except WorkdirError as exc:
            raise CollectionError(exc.code) from None
        raw_files = {**raw_before, **view_files}
        raw = _RawSnapshot(raw_files)

        # 2. Inventaire des fichiers source (la table de travail), avec leur crc.
        working = {path: checksum(data) for path, data in source_files.items()}
        statuts: dict[str, str] = {path: STATUT_IGNORE for path in working}
        messages: dict[str, str] = {}

        # 3. Plugins en série ; chacun décide (index + crc), rend des actions.
        # La barre avance par parseur, au prorata de ses fichiers (un parseur
        # traite les siens en un seul lot : classes partielles, références).
        agg = _Aggregate()
        batches = [
            (plugin, {p: d for p, d in source_files.items() if matches_globs(plugin.globs(), p)})
            for plugin in plugins
        ]
        progress.enter("process")
        progress.total = sum(len(m) for _, m in batches)
        progress.processed = 0
        for plugin, matching in batches:
            progress.current = plugin.label
            stored = plugin_params.get(plugin.id, {})
            params = {p.slug: stored.get(p.slug, p.default) for p in plugin.parameters()}
            context = PluginContext(
                files=[FileRow(path=p, crc=working[p]) for p in sorted(matching)],
                contents=matching,
                raw=raw,
                params=params,
                force=force,
                branch=branch_label,
            )
            # Hors de la boucle d'événements : un parseur peut prendre des minutes,
            # et le serveur doit continuer de répondre (dont l'état de la collecte).
            result = await asyncio.to_thread(plugin.run, context)
            progress.processed += len(matching)
            agg.merge(result)
            for src, statut in result.statuses.items():
                statuts[src] = statut
            for err in result.errors:
                statuts[err.source] = STATUT_ERREUR
                # scan_files n'a qu'une colonne de message : le code d'abord, la
                # précision sur la ligne suivante (l'interface sépare les deux).
                messages[err.source] = f"{err.cause}\n{err.detail}" if err.detail else err.cause

        # 4. Service de recherche commun : le socle résout les références croisées
        # (x-unresolved-type → $ref) sur l'ensemble des schémas de la source.
        progress.enter("resolve")
        # Les fichiers du dépôt donnent la carte des projets (.csproj), lue une
        # seule fois : elle départage les homonymes entre projets d'une solution
        # et décrit chaque projet, qui devient un objet module (cartographie).
        projects = await asyncio.to_thread(read_project_map, source_files)
        # Un module de langage n'est produit que si le parseur de ce langage est
        # choisi pour la source ; retiré du choix, ses modules partent (l'étape
        # tourne sans projet).
        selected = {plugin.id for plugin in plugins}
        modules = await asyncio.to_thread(
            csharp_module_actions,
            raw_files,
            list(agg.writes),
            list(agg.deletes),
            projects if "csharp" in selected else ProjectMap(),
        )
        # Projets Gradle et Maven : un objet module chacun (Kotlin / Java).
        jvm_projects = (
            await asyncio.to_thread(read_jvm_projects, source_files)
            if "kotlin-java" in selected
            else {}
        )
        jvm = await asyncio.to_thread(
            jvm_module_actions, raw_files, modules.writes, modules.deletes, jvm_projects
        )
        # Paquets npm (`package.json`) : un objet module chacun (TypeScript / JavaScript).
        npm_projects = (
            await asyncio.to_thread(read_npm_projects, source_files)
            if "typescript" in selected
            else {}
        )
        npm = await asyncio.to_thread(
            npm_module_actions, raw_files, jvm.writes, jvm.deletes, npm_projects
        )
        # Projets Python (`pyproject.toml`, `setup.cfg`, `setup.py`).
        python_projects = (
            await asyncio.to_thread(read_python_projects, source_files)
            if "python" in selected
            else {}
        )
        python = await asyncio.to_thread(
            python_module_actions, raw_files, npm.writes, npm.deletes, python_projects
        )
        for step in (modules, jvm, npm, python):
            statuts.update(step.statuses)
            messages.update(step.errors)
            agg.added += step.added
            agg.modified += step.modified
            agg.deleted += step.deleted
        # Les fonctions libres (minimal API…) vont dans le `.extend.yaml` de leur module.
        writes, deletes = await asyncio.to_thread(
            sync_module_functions, raw_files, python.writes, python.deletes
        )
        writes, resolved = await asyncio.to_thread(
            resolve_source_schemas, raw_files, writes, deletes, source_files, projects
        )
        # Points d'entrée HTTP ↔ opérations des contrats OpenAPI de la source :
        # l'état au contrat va dans les `.extend.yaml` (le contrat n'est pas touché).
        writes = await asyncio.to_thread(sync_contract_links, raw_files, writes, deletes)
        # Cartographie applicative : les `.view` des modules suivent les modules et
        # leurs dépendances, par ajouts et suppressions (jamais réécrits en entier).
        writes, deletes = await asyncio.to_thread(sync_module_views, raw_files, writes, deletes)

        # 5. Nouvel état raw : recopié dans le brouillon (un commit local au plus),
        # puis inscrit en base. Dans cet ordre : une source supprimée du brouillon
        # pendant la collecte refuse l'écriture, et la base n'est pas touchée.
        after = _next_raw_state(raw_files, writes, deletes)
        descripteur = commit_descriptor or (f" {source_commit[:7]}" if source_commit else "")
        message = (
            f"collecte {source_slug}{descripteur} : +{agg.added} ~{agg.modified} -{agg.deleted}"
        )
        progress.enter("write")
        try:
            local_commit = await workdir.commit_to_branch(
                space.id,
                branch_slug,
                space.repo_url,
                space_username,
                space_token,
                author_name,
                author_email,
                message,
                lambda wc: _mirror_raw(wc, source_slug, after, require_manifest=require_manifest),
            )
        except WorkdirError as exc:
            raise CollectionError(exc.code) from None
        async with self._db(conn) as db:
            await db_store_collection(
                db,
                space.id,
                source_slug,
                before=raw_before,
                after=after,
                info=CollectionInfo(
                    source_head=source_commit,
                    branch_slug=branch_slug,
                    collected_by=author_email,
                    added=agg.added,
                    modified=agg.modified,
                    deleted=agg.deleted,
                    unchanged=agg.unchanged,
                    reevaluated=agg.read,
                ),
            )
            # Faits des fichiers changés (Explorateur, curation, listes de l'agent) :
            # calculés ici, dans la tâche de collecte, plutôt qu'à la première lecture.
            await db_refresh_raw_facts(db, space.id, source_slug)

        progress.finish()
        log.info(
            "source_collected",
            space_id=str(space.id),
            slug=source_slug,
            source_commit=source_commit,
            added=agg.added,
            modified=agg.modified,
            deleted=agg.deleted,
            resolved=resolved,
        )
        files = [
            FileStatus(
                path=path,
                crc=working[path],
                cible=CIBLE_RAW,
                statut=statuts[path],
                message=messages.get(path, ""),
            )
            for path in sorted(working)
        ]
        return CollectReport(
            source_commit=source_commit,
            local_commit=local_commit,
            added=agg.added,
            modified=agg.modified,
            deleted=agg.deleted,
            unchanged=agg.unchanged,
            read=agg.read,
            retained=agg.retained,
            errors=agg.errors,
            duration_ms=int((time.monotonic() - start) * 1000),
            resolved=resolved,
            files=files,
            notes=agg.notes,
        )

    async def collect(
        self,
        *,
        workdir: DraftWorkdir,
        space: GitSpace,
        branch_slug: str,
        branch_label: str,
        space_username: str,
        space_token: str | None,
        source_slug: str,
        source_clone_url: str,
        source_branch: str,
        source_username: str,
        source_token: str | None,
        author_name: str,
        author_email: str,
        force: bool,
        parsers: list[str] | None = None,
        directories: list[str] | None = None,
        exclusions: list[str] | None = None,
        plugin_params: dict[str, dict[str, str]] | None = None,
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        conn: asyncpg.Connection | None = None,
    ) -> CollectReport:
        progress = progress or CollectProgress()
        key = f"{space.id}/{source_slug}"
        async with self._lock(key):
            start = time.monotonic()
            progress.enter("download")
            try:
                source_commit = await self._downloader.download(
                    space.id,
                    source_slug,
                    source_clone_url,
                    source_branch,
                    source_username,
                    source_token,
                )
            except SourceDownloadError as exc:
                raise CollectionError(exc.code) from None
            source_dir = self._downloader.source_path(space.id, source_slug)
            progress.enter("scan")
            source_files = await asyncio.to_thread(
                _read_source_files,
                source_dir,
                directories=directories,
                exclusions=exclusions,
                progress=progress,
            )
            return await self._run(
                workdir=workdir,
                space=space,
                branch_slug=branch_slug,
                branch_label=branch_label,
                space_username=space_username,
                space_token=space_token,
                source_slug=source_slug,
                source_files=source_files,
                plugins=select_code_plugins(parsers),
                author_name=author_name,
                author_email=author_email,
                force=force,
                source_commit=source_commit,
                start=start,
                plugin_params=plugin_params or {},
                progress=progress,
                require_manifest=require_manifest,
                conn=conn,
            )

    async def _repo_files(
        self,
        *,
        space: GitSpace,
        source_slug: str,
        source_clone_url: str,
        source_branch: str,
        source_username: str,
        source_token: str | None,
        directories: list[str] | None,
        exclusions: list[str] | None,
        patterns: list[str],
    ) -> dict[str, bytes]:
        """Descend le dépôt comme la collecte et lit les fichiers de ces motifs, avec les
        mêmes sous-répertoires et exclusions : ce que la collecte prendrait. Rien n'est
        écrit dans le brouillon."""
        try:
            await self._downloader.download(
                space.id,
                source_slug,
                source_clone_url,
                source_branch,
                source_username,
                source_token,
            )
        except SourceDownloadError as exc:
            raise CollectionError(exc.code) from None
        source_dir = self._downloader.source_path(space.id, source_slug)
        return await asyncio.to_thread(
            _read_source_files,
            source_dir,
            directories=directories,
            exclusions=exclusions,
            patterns=patterns,
        )

    async def find_contracts(
        self,
        *,
        space: GitSpace,
        source_slug: str,
        source_clone_url: str,
        source_branch: str,
        source_username: str,
        source_token: str | None,
        directories: list[str] | None = None,
        exclusions: list[str] | None = None,
    ) -> list[FoundContract]:
        """« Rechercher les contrats » (ticket 56be38c6) : descend le dépôt comme
        la collecte, puis liste les contrats OpenAPI, GraphQL et WSDL trouvés (ticket
        e98c93a1), et Avro (ticket a4aa2865) — sans rien écrire
        dans le brouillon. Mêmes sous-répertoires et exclusions que la collecte,
        pour montrer exactement ce qu'elle prendrait."""
        # OpenAPI, GraphQL et WSDL (ticket e98c93a1) : tous les motifs des contrats.
        files = await self._repo_files(
            space=space,
            source_slug=source_slug,
            source_clone_url=source_clone_url,
            source_branch=source_branch,
            source_username=source_username,
            source_token=source_token,
            directories=directories,
            exclusions=exclusions,
            patterns=sorted({g for p in contract_plugins() for g in p.globs()}),
        )
        inspectors = (inspect_contract, inspect_graphql, inspect_wsdl, inspect_avro)

        def inspect_all() -> list[FoundContract]:
            found = (
                inspect(path, data)
                for path, data in sorted(files.items())
                for inspect in inspectors
            )
            return [c for c in found if c is not None]

        return await asyncio.to_thread(inspect_all)

    async def find_diagrams(
        self,
        *,
        space: GitSpace,
        source_slug: str,
        source_clone_url: str,
        source_branch: str,
        source_username: str,
        source_token: str | None,
        directories: list[str] | None = None,
        exclusions: list[str] | None = None,
    ) -> list[FoundDiagram]:
        """« Rechercher les diagrammes » (ticket ee2949c2), comme « Rechercher les
        contrats » : les diagrammes PlantUML et Mermaid que la collecte prendrait, un
        par diagramme (un fichier PlantUML peut en porter plusieurs), sans rien écrire."""
        parsers = diagram_plugins()
        files = await self._repo_files(
            space=space,
            source_slug=source_slug,
            source_clone_url=source_clone_url,
            source_branch=source_branch,
            source_username=source_username,
            source_token=source_token,
            directories=directories,
            exclusions=exclusions,
            patterns=sorted({g for p in parsers for g in p.globs()}),
        )

        def inspect_all() -> list[FoundDiagram]:
            return [
                found
                for path, data in sorted(files.items())
                for parser in parsers
                for found in parser.inspect(path, data)
            ]

        return await asyncio.to_thread(inspect_all)

    async def collect_sql(
        self,
        *,
        workdir: DraftWorkdir,
        space: GitSpace,
        branch_slug: str,
        branch_label: str,
        space_username: str,
        space_token: str | None,
        source_slug: str,
        engine: DatabaseEngine,
        dialect: str,
        db_params: dict[str, str],
        secret_value: str,
        schemas: list[str] | None,
        exclusions: list[str] | None,
        author_name: str,
        author_email: str,
        force: bool,
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        conn: asyncpg.Connection | None = None,
    ) -> CollectReport:
        """Collecte une source base : lit le catalogue (lecture seule, structure
        seulement), transforme chaque objet en schéma. `source_commit` vide : il
        n'y a pas de dépôt descendu, l'original est la définition normalisée lue."""
        key = f"{space.id}/{source_slug}"
        async with self._lock(key):
            start = time.monotonic()
            progress = progress or CollectProgress()
            progress.enter("download")
            try:
                read = await engine.read_catalog(
                    db_params, secret_value, schemas=schemas, exclusions=exclusions
                )
            except DbEngineError as exc:
                raise CollectionError(exc.code) from None
            source_files = {source_key(obj): object_to_source(obj) for obj in read.objects}
            report = await self._run(
                workdir=workdir,
                space=space,
                branch_slug=branch_slug,
                branch_label=branch_label,
                space_username=space_username,
                space_token=space_token,
                source_slug=source_slug,
                source_files=source_files,
                plugins=[sql_extractor(dialect)],
                author_name=author_name,
                author_email=author_email,
                force=force,
                source_commit="",
                start=start,
                plugin_params={},
                commit_descriptor=" (catalogue)",
                progress=progress,
                require_manifest=require_manifest,
                conn=conn,
            )
            # Schémas inaccessibles (droits insuffisants) : signalés, sans bloquer.
            for schema_name, cause in read.errors:
                report.errors.append(PluginError(source=schema_name, cause=cause))
            return report
