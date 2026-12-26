from __future__ import annotations

import asyncio
import hashlib
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg
import structlog

from ossie_studio.databases.base import (
    CATALOG_QUERY_TIMEOUT_SECONDS,
    DatabaseEngine,
    DbEngineError,
)
from ossie_studio.databases.dbt_cloud import DbtAccess
from ossie_studio.databases.salesforce import QUOTA_EXHAUSTED, SalesforceSession
from ossie_studio.db.text import is_storable, storable_text
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.parsers.application import is_view_name
from ossie_studio.parsers.avro import inspect_contract as inspect_avro
from ossie_studio.parsers.base import (
    CIBLE_RAW,
    STATUT_EN_ATTENTE,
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
from ossie_studio.parsers.markdown import PARAM_MAX_KB
from ossie_studio.parsers.openapi import FoundContract, inspect_contract
from ossie_studio.parsers.registry import (
    code_plugins,
    contract_plugins,
    diagram_plugins,
    select_code_plugins,
)
from ossie_studio.parsers.salesforce_format import object_to_source as object_to_sf_source
from ossie_studio.parsers.wsdl import inspect_contract as inspect_wsdl
from ossie_studio.sources.code_contracts import sync_code_contracts
from ossie_studio.sources.collect_core import (
    checksum,
    crash_detail,
    log_crash,
    parse_tech_manifest,
    schema_index_name,
)
from ossie_studio.sources.contract_links import sync_contract_links
from ossie_studio.sources.csharp_modules import ModuleStep, csharp_module_actions
from ossie_studio.sources.dbt_cloud_env import EnvironmentReader
from ossie_studio.sources.dbt_extract import DbtCloudExtractor, node_to_source
from ossie_studio.sources.download import SourceDownloader, SourceDownloadError
from ossie_studio.sources.jvm_modules import (
    GRADLE_BUILDS,
    POM,
    jvm_module_actions,
    read_jvm_projects,
)
from ossie_studio.sources.module_functions import sync_module_functions
from ossie_studio.sources.npm_modules import PACKAGE, npm_module_actions, read_npm_projects
from ossie_studio.sources.org_links import (
    NOTE_SOURCE,
    LinkCount,
    OrgPlan,
    db_org_plan,
    db_relink_space,
    declared_org,
    has_linked_code,
    link_org_refs,
    plan_note,
)
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR
from ossie_studio.sources.progress import CollectProgress
from ossie_studio.sources.python_modules import (
    PROJECT_FILES,
    python_module_actions,
    read_python_projects,
)
from ossie_studio.sources.raw_index import db_refresh_raw_facts
from ossie_studio.sources.raw_store import (
    CollectionInfo,
    RawRemovedError,
    db_delete_raw,
    db_get_raw_collection,
    db_load_raw_files,
    db_store_collection,
)
from ossie_studio.sources.salesforce_extract import EXTRACTOR_ID, SalesforceExtractor
from ossie_studio.sources.salesforce_org import DESCRIBE_REFUSED, QUOTA_RESERVED, OrgReader
from ossie_studio.sources.scan_service import db_replace_scan_files
from ossie_studio.sources.schema_resolve import (
    ProjectMap,
    SchemaIndex,
    is_schema_path,
    read_project_map,
    resolve_source_schemas,
)
from ossie_studio.sources.sql_extract import catalog_sources, sql_extractor
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.tree_guard import crosses_link

log = structlog.get_logger(__name__)

# Cause, dans le compte rendu, d'un parseur entier arrêté par une exception inattendue
# (ticket d9de1dd8). Distincte de `PARSER_CRASHED` (un groupe de fichiers, les autres
# fichiers du parseur sont lus) : ici aucun fichier du parseur n'a été lu cette fois.
PLUGIN_CRASHED = "plugin_crashed"
# Cause d'une étape qui suit les parseurs (modules, résolution, liens) arrêtée par une
# exception inattendue (ticket 80ff1256) : la ligne du compte rendu nomme l'étape, ce
# qu'elle aurait produit garde l'état de la collecte précédente.
STEP_CRASHED = "step_crashed"
# Le raw de la source a quitté la base pendant la collecte (décision de Gael, 4e64ba7b).
RAW_REMOVED = "raw_removed"
# Un fichier du code descendu, listé, a disparu avant sa lecture (ticket 96ac63ca) :
# l'inventaire serait tronqué et ses objets retirés du raw comme s'il avait quitté le dépôt.
SOURCE_CHANGED = "source_changed"
# Borne d'un fichier de dépôt analysé (ticket e4b892f0, epic sécurité 2008f734 ; décision
# de Gael du 19/12/2026) : un fichier poussé dans un dépôt collecté est un contenu tiers.
# Au-delà de 5 Mo, il n'est remis à aucun parseur ni à aucune étape : il est mis en erreur
# nommée et la collecte continue. Un parseur qui a son propre réglage de taille (Markdown,
# `taille_max_ko`) garde le sien.
MAX_ANALYSED_FILE_BYTES = 5 * 1024 * 1024
FILE_TOO_LARGE = "file_too_large"
# Nom de fichier qui n'est pas de l'UTF-8 (ticket D6) : la base ne peut pas le ranger.
# Le fichier est écarté avant toute lecture et nommé sous son nom affichable.
FILE_NAME_UNREADABLE = "file_name_unreadable"
# Fichiers de projet lus par les étapes des modules, en plus des motifs des parseurs.
_PROJECT_FILE_NAMES = frozenset((*GRADLE_BUILDS, POM, PACKAGE, *PROJECT_FILES))


async def _guarded_step[T](
    agg: _Aggregate,
    step: str,
    fallback: T,
    fn: Callable[..., T],
    *args: object,
    space_id: str,
    slug: str,
) -> T:
    """Lance, hors de la boucle d'événements, une étape qui suit les parseurs (ticket
    80ff1256). Une exception inattendue n'arrête pas la collecte : l'étape est nommée dans
    le compte rendu, sa pile va au journal, et `fallback` (les actions reçues, sans ce que
    l'étape y aurait ajouté) laisse ses sorties de la collecte précédente telles quelles.
    Chaque étape repart de l'état complet de raw : la collecte suivante la rejoue.
    `Exception` et non `BaseException` : une collecte annulée s'arrête."""
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception as exc:
        log_crash("collect_step_crashed", exc, step=step, space_id=space_id, slug=slug)
        agg.errors.append(PluginError(step, STEP_CRASHED, crash_detail(exc)))
        return fallback


async def _link_orgs(
    agg: _Aggregate, after: dict[str, str], plan: OrgPlan, where: dict[str, str]
) -> dict[str, str]:
    """L'état raw final avec ses liens vers l'org choisie (`org_links`), étape gardée."""
    unchanged: tuple[dict[str, str], LinkCount] = ({}, LinkCount())
    rewritten, _ = await _guarded_step(
        agg, "org-links", unchanged, link_org_refs, after, plan.targets, **where
    )
    return {**after, **rewritten}


def _passed(step: ModuleStep) -> ModuleStep:
    """Les actions d'une étape de modules transmises telles quelles, sans compte rendu."""
    return ModuleStep(list(step.writes), list(step.deletes))


def _language_modules(
    read: Callable[[Mapping[str, bytes]], Mapping[str, Any]],
    actions: Callable[..., ModuleStep],
    existing: Mapping[str, str],
    previous: ModuleStep,
    source_files: Mapping[str, bytes],
    wanted: bool,
) -> ModuleStep:
    """Projets d'un langage (Gradle et Maven, npm, Python) puis leurs objets module, en une
    étape : une lecture des projets qui échoue ne doit pas passer pour « aucun projet »,
    qui retirerait les modules. Sans le parseur du langage, l'étape tourne sans projet."""
    projects = read(source_files) if wanted else {}
    return actions(existing, previous.writes, previous.deletes, projects)


class CollectionError(Exception):
    """Collecte refusée ou impossible, portée par un code stable (branch_behind,
    branch_not_found, repo_not_found, auth_failed, forge_unreachable, git_failed)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SourceMeta:
    """Ce que la collecte inscrit du manifeste collecté, avec son raw : libellé et type,
    montrés à qui ne voit pas ce manifeste (ticket 490a4b3c) ; connexion et paramètres,
    auxquels une déclaration sur une autre branche doit se conformer (décision de Gael,
    ticket e59f8a26). `parameters` None : non inscrits (collecteur appelé sans manifeste)."""

    label: str = ""
    type: str = ""
    connection: str = ""
    parameters: dict[str, Any] | None = None


NO_SOURCE_META = SourceMeta()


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
    """Le compte rendu d'une collecte. Plus de commit local depuis la bascule (ticket
    1e5b3664) : la collecte n'écrit que dans la base, le brouillon ne change pas."""

    source_commit: str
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
    # Org Salesforce : appels d'API consommés et quota restant (`OrgRead.usage`).
    api_usage: dict[str, object] | None = None


# Dossiers exclus du scan par défaut (surchargeables dans le manifeste).
DEFAULT_EXCLUSIONS = ("node_modules", "vendor", ".git")


def _own_size_setting(plugin: Plugin) -> bool:
    """Le parseur borne-t-il lui-même la taille de ses fichiers (`taille_max_ko`) ?"""
    return any(param.slug == PARAM_MAX_KB for param in plugin.parameters())


def _analysed(files: dict[str, bytes], max_bytes: int | None) -> dict[str, bytes]:
    """Les fichiers sous la borne (`MAX_ANALYSED_FILE_BYTES`), tous sans borne."""
    if max_bytes is None:
        return files
    return {path: data for path, data in files.items() if len(data) <= max_bytes}


@dataclass(frozen=True)
class OversizedFile:
    """Un fichier de dépôt au-delà de la borne (ticket B7) : sa taille et son empreinte,
    lues sur le disque sans que son contenu soit jamais gardé en entier. L'empreinte est
    celle de `checksum` sur tout le contenu : elle ne change pas tant que le fichier ne
    change pas, et reste celle d'avant cette borne."""

    path: Path
    size: int
    crc: str

    def read(self) -> bytes:
        """Le contenu, pour un parseur dont le propre réglage de taille l'accepte."""
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            raise CollectionError(SOURCE_CHANGED) from None


@dataclass
class SourceScan:
    """Les fichiers lus d'un dépôt : chemin → octets, et à part ceux qui dépassent la
    borne, jamais chargés (`OversizedFile`)."""

    files: dict[str, bytes] = field(default_factory=dict)
    oversized: dict[str, OversizedFile] = field(default_factory=dict)
    # Les fichiers au nom illisible (ticket D6), jamais lus : (nom affichable, octets
    # du nom d'origine écrits en ASCII). Deux noms que le nom affichable confond
    # restent deux entrées.
    unreadable: list[tuple[str, str]] = field(default_factory=list)

    def unreadable_names(self) -> dict[str, str]:
        """Nom affichable → noms d'origine qu'il couvre (séparés par une virgule) : une
        entrée par nom affichable, l'inventaire n'en range qu'une par chemin. Un nom
        affichable qu'un vrai fichier porte déjà n'a pas d'entrée à part."""
        names: dict[str, list[str]] = {}
        for shown, original in self.unreadable:
            names.setdefault(shown, []).append(original)
        return {
            shown: ", ".join(sorted(originals))
            for shown, originals in sorted(names.items())
            if shown not in self.files and shown not in self.oversized
        }


# Lecture d'un fichier trop gros, pour son empreinte : par morceaux de cette taille.
_CHUNK_BYTES = 1024 * 1024


def _read_bounded(path: Path, max_bytes: int | None) -> bytes | OversizedFile:
    """Le contenu du fichier, ou, au-delà de `max_bytes`, sa taille et son empreinte,
    lue par morceaux. La taille est lue sur le disque avant le contenu ; un fichier qui
    a grossi entre les deux est écarté de même, une fois lu."""
    if max_bytes is None or path.stat().st_size <= max_bytes:
        data = path.read_bytes()
        if max_bytes is None or len(data) <= max_bytes:
            return data
        return OversizedFile(path=path, size=len(data), crc=checksum(data))
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return OversizedFile(path=path, size=size, crc=digest.hexdigest())


def _size_limit(plugin: Plugin, params: dict[str, str]) -> int | None:
    """La taille au-delà de laquelle un parseur qui a son propre réglage refuse un
    fichier (`size_limit`) ; None s'il ne la dit pas (il reçoit alors tout)."""
    limit = getattr(plugin, "size_limit", None)
    return None if limit is None else int(limit(params))


def _too_large_errors(
    oversized: Mapping[str, int], plugins: list[Plugin], max_bytes: int
) -> list[PluginError]:
    """`oversized` : chemin → taille des fichiers écartés par la borne. Une erreur nommée
    par fichier écarté qu'un parseur ou une étape aurait lu ; un
    fichier que rien ne lit (une image, une archive) reste simplement ignoré. Un fichier
    d'un parseur qui a son propre réglage de taille (un `.md`) est signalé par lui : les
    autres parseurs qui le lisent (les diagrammes Mermaid d'un `.md`) le sautent sans
    seconde erreur."""
    own = [plugin for plugin in plugins if _own_size_setting(plugin)]
    bounded = [plugin for plugin in plugins if not _own_size_setting(plugin)]
    errors = []
    for path, size in sorted(oversized.items()):
        if any(matches_globs(plugin.globs(), path) for plugin in own):
            continue
        name = path.rsplit("/", 1)[-1]
        if not (
            name in _PROJECT_FILE_NAMES
            or name.lower().endswith(".csproj")
            or any(matches_globs(plugin.globs(), path) for plugin in bounded)
        ):
            continue
        size_kb = (size + 1023) // 1024
        detail = f"{size_kb} KB > {max_bytes // 1024} KB"
        errors.append(PluginError(source=path, cause=FILE_TOO_LARGE, detail=detail))
    return errors


def normalize_exclusion(entry: str) -> str:
    """Une exclusion saisie : sans espaces ni barres de bord, chemin POSIX."""
    return entry.strip().replace("\\", "/").strip("/")


def is_excluded(rel: str, exclusions: list[str] | None) -> bool:
    """Le fichier (chemin relatif POSIX) tombe-t-il sous une exclusion ?

    - une exclusion **sans** `/` est un nom de dossier, exclu où qu'il soit
      (`tests`, `node_modules`) ;
    - une exclusion **avec** `/` est un chemin depuis la racine du dépôt,
      exclu avec tout ce qu'il contient (`src/Acme.ShopBackend.Tests`) ;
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
    # Sensible à la casse, comme avant le ticket ae2183f4 : seuls les motifs des
    # parseurs ignorent la casse, une exclusion saisie garde son sens exact.
    return any(matches_globs([p], rel, case_sensitive=True) for p in patterns)


def _read_source_files(
    root: Path,
    *,
    directories: list[str] | None = None,
    exclusions: list[str] | None = None,
    progress: CollectProgress | None = None,
    patterns: list[str] | None = None,
) -> dict[str, bytes]:
    """`_scan_source_files` sans borne : tous les fichiers, chargés."""
    return _scan_source_files(
        root, directories=directories, exclusions=exclusions, progress=progress, patterns=patterns
    ).files


def _scan_source_files(
    root: Path,
    *,
    directories: list[str] | None = None,
    exclusions: list[str] | None = None,
    progress: CollectProgress | None = None,
    patterns: list[str] | None = None,
    max_bytes: int | None = None,
) -> SourceScan:
    """Lit les fichiers du code descendu, chemin relatif POSIX → octets. Un fichier
    au-delà de `max_bytes` n'est pas chargé (ticket B7) : seules sa taille et son
    empreinte sont gardées (`SourceScan.oversized`). Le
    processus maître applique les sous-répertoires du manifeste (si donnés) et les
    exclusions (`is_excluded`). Un fichier exclu n'est pas lu : à la collecte
    suivante, les schémas qu'il avait produits sont retirés de raw/.

    Un chemin listé puis disparu avant sa lecture (copie modifiée par une autre opération)
    arrête la lecture en `SOURCE_CHANGED` (ticket 96ac63ca) : sauté, il passerait pour un
    fichier retiré du dépôt et ses objets quitteraient le raw."""
    scan = SourceScan()
    if not root.is_dir():
        return scan
    roots = [r.strip("/") for r in (directories or []) if r.strip("/")]
    for path in sorted(root.rglob("*")):
        # Règle de sécurité (ticket dc80d3d8) : le dépôt d'une source est un contenu
        # tiers et git y recrée les liens symboliques ; en suivre un copierait dans le
        # raw un fichier du serveur. Tout chemin qui passe par un lien est ignoré, même
        # celui dont la cible reste dans le clone (`tree_guard`, même règle que la vue).
        if crosses_link(root, path):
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
        if not path.is_file():
            # Un dossier (ses fichiers sont listés à part) ou un fichier spécial reste
            # ignoré ; un chemin qui n'existe plus a disparu depuis le parcours.
            if not os.path.lexists(path):
                raise CollectionError(SOURCE_CHANGED)
            continue
        if not is_storable(rel):
            # Un nom qui n'est pas de l'UTF-8 (`surrogateescape`) : la base refusait de
            # l'inscrire, et toute la collecte avec lui (ticket D6). Écarté avant tout
            # calcul, il est nommé au compte rendu ; le dépôt n'est pas touché.
            original = os.fsencode(rel).decode("ascii", "backslashreplace")
            scan.unreadable.append((storable_text(rel), original))
            continue
        try:
            read = _read_bounded(path, max_bytes)
        except FileNotFoundError:
            raise CollectionError(SOURCE_CHANGED) from None
        if isinstance(read, OversizedFile):
            scan.oversized[rel] = read
        else:
            scan.files[rel] = read
        if progress is not None:
            # Compteur affiché pendant le scan.
            progress.scanned = len(scan.files) + len(scan.oversized)
    return scan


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


async def _source_declared(
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    space_username: str,
    space_token: str | None,
    source_slug: str,
) -> bool:
    """La vue de la personne qui collecte déclare-t-elle encore la source (son
    manifeste) ? Lève CollectionError si la vue ne se lit pas."""
    manifest = f"{SOURCES_DIR}/{source_slug}/{MANIFEST_FILENAME}"
    try:
        return bool(
            await workdir.read_branch(
                space.id,
                branch_slug,
                space.repo_url,
                space_username,
                space_token,
                lambda wc: (wc / manifest).is_file(),
            )
        )
    except WorkdirError as exc:
        raise CollectionError(exc.code) from None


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


def _run_plugin(plugin: Plugin, context: PluginContext, **log_context: str) -> PluginResult:
    """Lance le parseur, dans son fil. Le journal y connaît la source et le parseur :
    une exception rattrapée au plus près (un groupe de fichiers, dans `run_collection`)
    est journalisée là-bas, où la source n'est pas connue (ticket d9de1dd8). Le fil
    travaille sur une copie du contexte : rien ne déborde sur la tâche de collecte."""
    with structlog.contextvars.bound_contextvars(plugin=plugin.id, **log_context):
        return plugin.run(context)


def _own_files(plugin: Plugin, matching: dict[str, bytes]) -> list[str]:
    """Parmi les fichiers de ses motifs, ceux que le parseur aurait pris. Un parseur qui
    reconnaît ses fichiers par leur contenu (`claims`) partage ses motifs avec d'autres
    (`**/*.json`) : sans ce tri, son échec serait porté par des fichiers qui ne sont pas
    à lui. Une reconnaissance qui lève compte pour un oui : c'est peut-être le fichier
    fautif."""
    recognize = getattr(plugin, "claims", None)
    if recognize is None:
        return list(matching)
    own: list[str] = []
    for path, data in matching.items():
        try:
            mine = bool(recognize(path, data))
        except Exception:
            mine = True
        if mine:
            own.append(path)
    return own


class SourceCollector:
    """Orchestre une collecte : état raw de la source en base → inventaire des
    fichiers → exécution des plugins **en série** → nouvel état raw, inscrit en base.
    Raw est par espace (ticket 8f46251b) : un verrou par (espace, source) garantit une
    seule collecte à la fois sur une même source, quelle que soit la branche qui la
    lance. La collecte n'écrit rien dans le dépôt de travail ni dans le brouillon
    (ticket 1e5b3664) : c'est une action partagée, dont le résultat se lit en base."""

    def __init__(
        self,
        downloader: SourceDownloader,
        pool: asyncpg.Pool,
        *,
        catalog_timeout: float = CATALOG_QUERY_TIMEOUT_SECONDS,
    ) -> None:
        # La copie de travail n'est plus fixée ici : chaque collecte reçoit celle de la
        # personne qui la lance (DraftWorkdir), pour vérifier que sa vue déclare encore
        # la source (`require_manifest`) ; elle n'y écrit rien.
        self._downloader = downloader
        self._pool = pool
        # Délai d'une requête de lecture du catalogue d'une base (ticket 098123c3,
        # réglage `collect_catalog_timeout_seconds`).
        self.catalog_timeout = catalog_timeout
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
        workdir: DraftWorkdir | None,
        space: GitSpace,
        branch_slug: str,
        branch_label: str,
        space_username: str,
        space_token: str | None,
        source_slug: str,
        source_files: dict[str, bytes],
        plugins: list[Plugin],
        author_email: str,
        force: bool,
        source_commit: str,
        start: float,
        plugin_params: dict[str, dict[str, str]],
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        source_meta: SourceMeta = NO_SOURCE_META,
        conn: asyncpg.Connection | None = None,
        extra_files: list[FileStatus] | None = None,
        had_collection: bool = False,
        retired: list[Plugin] | None = None,
        fresh: bool = False,
        max_file_bytes: int | None = None,
        oversized: Mapping[str, OversizedFile] | None = None,
    ) -> CollectReport:
        """`oversized` : les fichiers du dépôt au-delà de la borne, jamais chargés
        (ticket B7) ; ils ne sont pas dans `source_files`."""
        oversized = oversized or {}
        progress = progress or CollectProgress()
        progress.scanned = len(source_files) + len(oversized)
        # Fichiers remis aux parseurs et aux étapes : ceux d'un dépôt passent sous la
        # borne (`max_file_bytes`, ticket e4b892f0) ; une source construite par Ossie
        # (SQL, Salesforce) n'en a pas.
        analysed = _analysed(source_files, max_file_bytes)
        too_large: dict[str, int] = {p: o.size for p, o in oversized.items()}
        too_large |= {p: len(d) for p, d in source_files.items() if p not in analysed}
        # 1. État raw de la source en base (index et sorties des plugins) : celui de sa
        # dernière collecte dans l'espace, accès lecture seule pour les plugins.
        # `fresh` (décision de Gael du 11/12/2026, ticket 1cd69f74) : le dépôt de la source
        # a changé, l'état d'avant est celui d'un autre dépôt. La collecte part de rien,
        # comme une première : tout est relu, le raw est remplacé d'un coup, et rien de
        # l'ancien dépôt n'est compté « supprimé » par le nouveau.
        async with self._db(conn) as db:
            raw_files = {} if fresh else await db_load_raw_files(db, space.id, source_slug)
        raw = _RawSnapshot(raw_files)

        # 2. Inventaire des fichiers source (la table de travail), avec leur crc.
        working = {path: checksum(data) for path, data in source_files.items()}
        working |= {path: file.crc for path, file in oversized.items()}
        statuts: dict[str, str] = {path: STATUT_IGNORE for path in working}
        messages: dict[str, str] = {}

        # 3. Plugins en série ; chacun décide (index + crc), rend des actions.
        # La barre avance par parseur, au prorata de ses fichiers (un parseur
        # traite les siens en un seul lot : classes partielles, références).
        agg = _Aggregate()
        # Un parseur qui a son propre réglage de taille reçoit aussi les fichiers écartés
        # par la borne : il les juge lui-même. Un fichier trop gros n'est chargé que si
        # ce réglage l'accepte, au moment de son tour (ticket B7).
        batches = [
            (
                plugin,
                [p for p in analysed if matches_globs(plugin.globs(), p)],
                [p for p in too_large if matches_globs(plugin.globs(), p)]
                if _own_size_setting(plugin)
                else [],
            )
            for plugin in plugins
        ]
        progress.enter("process")
        progress.total = sum(len(small) + len(big) for _, small, big in batches)
        progress.processed = 0
        for plugin, small, big in batches:
            progress.current = plugin.label
            stored = plugin_params.get(plugin.id, {})
            params = {p.slug: stored.get(p.slug, p.default) for p in plugin.parameters()}
            matching = {p: analysed[p] for p in small}
            sizes: dict[str, int] = {}
            limit = _size_limit(plugin, params) if big else None
            for path in big:
                if limit is not None and too_large[path] > limit:
                    sizes[path] = too_large[path]  # refusé par le parseur sur sa taille
                elif path in oversized:
                    matching[path] = oversized[path].read()
                else:
                    matching[path] = source_files[path]
            context = PluginContext(
                files=[
                    FileRow(path=p, crc=working[p], size=sizes.get(p))
                    for p in sorted([*matching, *sizes])
                ],
                contents=matching,
                raw=raw,
                params=params,
                force=force,
                branch=branch_label,
            )
            # Hors de la boucle d'événements : un parseur peut prendre des minutes,
            # et le serveur doit continuer de répondre (dont l'état de la collecte).
            try:
                result = await asyncio.to_thread(
                    _run_plugin, plugin, context, space_id=str(space.id), slug=source_slug
                )
            except Exception as exc:
                # Garde commune (ticket d9de1dd8) : une source est faite de fichiers tiers,
                # le défaut d'un parseur sur l'un d'eux ne doit pas priver la personne des
                # autres parseurs. Parseurs de code compris : décision de Gael (ticket
                # 5a768c0b), ne pas rétablir d'exception par parseur. Rien de ce parseur
                # n'est appliqué : ses sorties de la collecte précédente (schémas, index,
                # copies) restent telles quelles.
                # `Exception` et non `BaseException` : une collecte annulée s'arrête.
                log_crash(
                    "collect_plugin_crashed",
                    exc,
                    plugin=plugin.id,
                    space_id=str(space.id),
                    slug=source_slug,
                )
                progress.processed += len(small) + len(big)
                detail = crash_detail(exc)
                agg.errors.append(PluginError(plugin.id, PLUGIN_CRASHED, detail))
                # « En attente » et non « erreur » : ces fichiers ne sont pas fautifs (on
                # ignore lequel l'est), ils gardent leur dernier schéma et seront relus.
                # « Erreur » marquerait dans l'explorateur tous les objets du parseur.
                for path in [*_own_files(plugin, matching), *sorted(sizes)]:
                    statuts[path] = STATUT_EN_ATTENTE
                    messages[path] = f"{PLUGIN_CRASHED}\n{plugin.id}: {detail}"
                continue
            progress.processed += len(small) + len(big)
            agg.merge(result)
            for src, statut in result.statuses.items():
                statuts[src] = statut
            for err in result.errors:
                statuts[err.source] = STATUT_ERREUR
                # scan_files n'a qu'une colonne de message : le code d'abord, la
                # précision sur la ligne suivante (l'interface sépare les deux).
                messages[err.source] = f"{err.cause}\n{err.detail}" if err.detail else err.cause
        if max_file_bytes is not None:
            # Fichiers écartés par la borne : jamais remis, ils sont nommés ici. Un fichier
            # qui avait des objets les perd, comme un fichier retiré du dépôt.
            for err in _too_large_errors(too_large, plugins, max_file_bytes):
                agg.errors.append(err)
                statuts[err.source] = STATUT_ERREUR
                messages[err.source] = f"{err.cause}\n{err.detail}"

        # 3 bis. Parseurs retirés du choix de la source (ticket 752b7d0e) : plus lancés,
        # ce qu'ils avaient écrit (objets, index) restait dans le raw, l'état partant du
        # précédent. Chacun est lancé sans aucun fichier, comme si tous les siens avaient
        # quitté le dépôt : ses propres règles disent ce qu'il retire. Rien n'en est écrit
        # (pas d'index vide pour un parseur jamais lancé) et ses index existants partent,
        # pour qu'un parseur remis relise ses fichiers. Un chemin écrit par un parseur
        # choisi n'est jamais retiré.
        written = {action.path for action in agg.writes}
        for plugin in retired or []:
            stored = plugin_params.get(plugin.id, {})
            context = PluginContext(
                files=[],
                contents={},
                raw=raw,
                params={p.slug: stored.get(p.slug, p.default) for p in plugin.parameters()},
                force=force,
                branch=branch_label,
            )
            try:
                result = await asyncio.to_thread(
                    _run_plugin, plugin, context, space_id=str(space.id), slug=source_slug
                )
            except Exception as exc:
                # Ses sorties restent, comme pour un parseur choisi en échec ; le compte
                # rendu le nomme.
                log_crash(
                    "collect_retired_plugin_crashed",
                    exc,
                    plugin=plugin.id,
                    space_id=str(space.id),
                    slug=source_slug,
                )
                agg.errors.append(PluginError(plugin.id, PLUGIN_CRASHED, crash_detail(exc)))
                continue
            left = dict.fromkeys([*result.deletes, *(w.path for w in result.writes)])
            gone = [path for path in left if path in raw_files and path not in written]
            agg.deletes += gone
            agg.deleted += sum(1 for path in gone if is_schema_path(path))

        # 4. Service de recherche commun : le socle résout les références croisées
        # (x-unresolved-type → $ref) sur l'ensemble des schémas de la source.
        progress.enter("resolve")
        # Chaque étape est gardée (ticket 80ff1256) : voir `_guarded_step`.
        where = {"space_id": str(space.id), "slug": source_slug}
        # Les fichiers du dépôt donnent la carte des projets (.csproj), lue une
        # seule fois : elle départage les homonymes entre projets d'une solution
        # et décrit chaque projet, qui devient un objet module (cartographie).
        # Illisible : ni les modules C# ni la résolution ne tournent sans elle (une carte
        # vide retirerait les modules et changerait la résolution des homonymes).
        projects: ProjectMap | None = await _guarded_step(
            agg, "csharp-projects", None, read_project_map, analysed, **where
        )
        # Un module de langage n'est produit que si le parseur de ce langage est
        # choisi pour la source ; retiré du choix, ses modules partent (l'étape
        # tourne sans projet).
        selected = {plugin.id for plugin in plugins}
        parsed = ModuleStep(list(agg.writes), list(agg.deletes))
        modules = (
            await _guarded_step(
                agg,
                "csharp-modules",
                _passed(parsed),
                csharp_module_actions,
                raw_files,
                parsed.writes,
                parsed.deletes,
                projects if "csharp" in selected else ProjectMap(),
                **where,
            )
            if projects is not None
            else _passed(parsed)
        )
        # Projets Gradle et Maven (Kotlin / Java), paquets npm (`package.json`,
        # TypeScript / JavaScript), projets Python (`pyproject.toml`, `setup.cfg`,
        # `setup.py`) : un objet module chacun.
        previous = modules
        steps = [modules]
        for step, read, actions, parser in (
            ("jvm-modules", read_jvm_projects, jvm_module_actions, "kotlin-java"),
            ("npm-modules", read_npm_projects, npm_module_actions, "typescript"),
            ("python-modules", read_python_projects, python_module_actions, "python"),
        ):
            previous = await _guarded_step(
                agg,
                step,
                _passed(previous),
                _language_modules,
                read,
                actions,
                raw_files,
                previous,
                analysed,
                parser in selected,
                **where,
            )
            steps.append(previous)
        for done in steps:
            statuts.update(done.statuses)
            messages.update(done.errors)
            agg.added += done.added
            agg.modified += done.modified
            agg.deleted += done.deleted
        # Les fonctions libres (minimal API…) vont dans le `.extend.yaml` de leur module.
        writes, deletes = await _guarded_step(
            agg,
            "module-functions",
            (list(previous.writes), list(previous.deletes)),
            sync_module_functions,
            raw_files,
            previous.writes,
            previous.deletes,
            **where,
        )
        resolved = 0
        if projects is not None:
            writes, resolved = await _guarded_step(
                agg,
                "schema-resolution",
                (writes, 0),
                resolve_source_schemas,
                raw_files,
                writes,
                deletes,
                analysed,
                projects,
                **where,
            )
        # Points d'entrée HTTP ↔ opérations des contrats OpenAPI de la source :
        # l'état au contrat va dans les `.extend.yaml` (le contrat n'est pas touché).
        # Les liens des modules ne s'écrivent pas : ils se calculent à la lecture depuis
        # les modules, et leurs ancres choisies vivent hors de raw (`module_views`).
        writes = await _guarded_step(
            agg,
            "contract-links",
            writes,
            sync_contract_links,
            raw_files,
            writes,
            deletes,
            **where,
        )
        # Contrat OpenAPI reconstruit depuis le code (ticket a3be8bb0), un par contrôleur
        # ayant des points d'entrée HTTP (ticket 15b74980) ; jamais listé dans
        # `contracts-index.yaml`, donc ignoré du rapprochement ci-dessus.
        writes, deletes = await _guarded_step(
            agg,
            "code-contracts",
            (writes, deletes),
            sync_code_contracts,
            raw_files,
            writes,
            deletes,
            source_slug,
            **where,
        )

        # 5. Nouvel état raw, inscrit en base : le brouillon n'est pas touché (ticket
        # 1e5b3664). Un `.view.yaml` laissé en base par une collecte d'avant la bascule
        # n'est pas repris.
        after = {
            path: content
            for path, content in _next_raw_state(raw_files, writes, deletes).items()
            if not is_view_name(path)
        }
        # 5 bis. Le code relié aux objets d'une org collectée à part (ticket 590c6db9), sur
        # l'état final. Les orgs sont relues sous le verrou de l'inscription, plus bas : une
        # org collectée ou retirée pendant cette collecte est vue.
        org_plan: OrgPlan | None = None
        linked_code = await asyncio.to_thread(has_linked_code, after)
        if linked_code or declared_org(source_meta.parameters):
            async with self._db(conn) as db:
                org_plan = await db_org_plan(db, space.id, source_meta.parameters)
            after = await _link_orgs(agg, after, org_plan, where)
            note = plan_note(org_plan.choice, linked_code)
            if note is not None:
                agg.notes.append(ParseNote(NOTE_SOURCE, *note))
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
        # Lignes que la source ajoute pour ce qu'elle n'a pas pu lire (Salesforce).
        files = sorted([*files, *(extra_files or [])], key=lambda row: row.path)
        progress.enter("write")
        async with self._db(conn) as db:
            try:
                # Raw et index de travail dans UNE transaction : une collecte n'en laisse
                # jamais un sans l'autre (abandon, arrêt, ticket 3abe7ca7), et la ligne de
                # la collecte, verrouillée, sérialise l'écriture de l'index (par espace).
                async with db.transaction():
                    if org_plan is not None:
                        # La ligne de la collecte d'abord (ordre des verrous), puis les orgs
                        # relues : un recalcul hors collecte (`db_relink_space`) attend la fin
                        # de cette inscription et relit, une org changée depuis le calcul
                        # le refait ici.
                        await db.execute(
                            "SELECT 1 FROM raw_collections "
                            "WHERE space_id = $1 AND source_slug = $2 FOR UPDATE",
                            space.id,
                            source_slug,
                        )
                        now = await db_org_plan(db, space.id, source_meta.parameters)
                        if now != org_plan:
                            after = await _link_orgs(agg, after, now, where)
                    await db_store_collection(
                        db,
                        space.id,
                        source_slug,
                        before=raw_files,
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
                            # Libellé et type du manifeste collecté (ticket 490a4b3c),
                            # inscrits avec le raw : l'Explorateur les montre à qui ne voit
                            # pas ce manifeste, sans jamais le lire pour elle. Connexion et
                            # paramètres : la règle de déclaration (ticket e59f8a26).
                            source_label=source_meta.label,
                            source_type=source_meta.type,
                            source_connection=source_meta.connection,
                            source_parameters=source_meta.parameters,
                        ),
                        require_existing=had_collection,
                    )
                    await db_replace_scan_files(
                        db, space_id=space.id, source_slug=source_slug, files=files
                    )
            except RawRemovedError:
                # Décision de Gael (ticket 4e64ba7b) : la collecte abandonne et le dit, au
                # lieu de réinscrire le raw d'une source retirée pour tout l'espace.
                log.info("collect_abandoned_raw_removed", space_id=str(space.id), slug=source_slug)
                raise CollectionError(RAW_REMOVED) from None
            # Faits des fichiers changés (Explorateur, curation, listes de l'agent) :
            # calculés ici, dans la tâche de collecte, plutôt qu'à la première lecture.
            await db_refresh_raw_facts(db, space.id, source_slug)
        # Source supprimée dans le brouillon pendant la collecte (ticket 8d1c07a3) : sa
        # suppression a retiré son raw de la base (ticket 1e5b3664), la collecte ne doit
        # pas l'y remettre. Le contrôle vient après l'inscription : une suppression
        # arrivée avant lui est vue ici, une suppression arrivée après retire elle-même
        # ce qui vient d'être inscrit. `require_manifest` : posé par la collecte de
        # l'application ; le collecteur seul (tests, outils) collecte sans vue.
        if require_manifest:
            assert workdir is not None, "require_manifest sans copie de travail"
            if not await _source_declared(
                workdir, space, branch_slug, space_username, space_token, source_slug
            ):
                async with self._db(conn) as db:
                    await db_delete_raw(db, space.id, source_slug)
                raise CollectionError("source_not_found")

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
        return CollectReport(
            source_commit=source_commit,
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

    async def _relink_space(
        self,
        space_id: uuid.UUID,
        source_slug: str,
        report: CollectReport,
        conn: asyncpg.Connection | None,
    ) -> None:
        """Après la collecte d'une org : les liens du code des sources de l'espace vers les
        objets des orgs se recalculent (ticket 590c6db9), sans attendre leur propre collecte.
        Des liens retirés faute de savoir quelle org viser sont dits dans le compte rendu de
        l'org, avec la source concernée. Un échec n'annule pas la collecte, déjà inscrite."""
        try:
            async with self._db(conn) as db:
                relinked = await db_relink_space(db, space_id, asyncio.to_thread)
        except Exception as exc:
            log_crash("collect_step_crashed", exc, step="org-links", space_id=str(space_id))
            report.errors.append(PluginError("org-links", STEP_CRASHED, crash_detail(exc)))
            return
        for item in relinked:
            note = plan_note(item.choice, True) if item.count.removed else None
            if note is not None:
                report.notes.append(ParseNote(item.source, *note))
        log.info(
            "org_links_recomputed",
            space_id=str(space_id),
            slug=source_slug,
            sources=[r.source for r in relinked],
            linked=sum(r.count.linked for r in relinked),
        )

    async def _had_collection(
        self, conn: asyncpg.Connection | None, space_id: uuid.UUID, source_slug: str
    ) -> bool:
        """Une collecte précédente existe au départ de celle-ci. Lu dès la prise du verrou,
        avant la descente du code ou la lecture du catalogue : un retrait du raw pendant
        n'importe quelle étape (source supprimée dans un brouillon, qui retire aussi le code
        descendu) fait abandonner l'inscription (décision de Gael, ticket 4e64ba7b)."""
        async with self._db(conn) as db:
            return await db_get_raw_collection(db, space_id, source_slug) is not None

    async def collect(
        self,
        *,
        workdir: DraftWorkdir | None,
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
        author_email: str,
        force: bool,
        parsers: list[str] | None = None,
        directories: list[str] | None = None,
        exclusions: list[str] | None = None,
        plugin_params: dict[str, dict[str, str]] | None = None,
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        source_meta: SourceMeta = NO_SOURCE_META,
        conn: asyncpg.Connection | None = None,
    ) -> CollectReport:
        progress = progress or CollectProgress()
        key = f"{space.id}/{source_slug}"
        async with self._lock(key):
            start = time.monotonic()
            had_collection = await self._had_collection(conn, space.id, source_slug)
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
            fresh = self._downloader.repo_changed(space.id, source_slug)
            if fresh:
                log.info(
                    "collect_fresh_after_repo_change", space_id=str(space.id), slug=source_slug
                )
            source_dir = self._downloader.source_path(space.id, source_slug)
            progress.enter("scan")
            scan = await asyncio.to_thread(
                _scan_source_files,
                source_dir,
                directories=directories,
                exclusions=exclusions,
                progress=progress,
                max_bytes=MAX_ANALYSED_FILE_BYTES,
            )
            report = await self._run(
                workdir=workdir,
                space=space,
                branch_slug=branch_slug,
                branch_label=branch_label,
                space_username=space_username,
                space_token=space_token,
                source_slug=source_slug,
                source_files=scan.files,
                oversized=scan.oversized,
                extra_files=[
                    FileStatus(
                        path=shown,
                        crc="",
                        cible=CIBLE_RAW,
                        statut=STATUT_ERREUR,
                        message=f"{FILE_NAME_UNREADABLE}\n{original}",
                    )
                    for shown, original in scan.unreadable_names().items()
                ],
                plugins=select_code_plugins(parsers),
                # Ticket 752b7d0e : les parseurs de code hors du choix de la source.
                retired=[
                    p
                    for p in code_plugins()
                    if p.id not in {c.id for c in select_code_plugins(parsers)}
                ],
                author_email=author_email,
                force=force,
                source_commit=source_commit,
                start=start,
                plugin_params=plugin_params or {},
                progress=progress,
                require_manifest=require_manifest,
                source_meta=source_meta,
                conn=conn,
                had_collection=had_collection,
                fresh=fresh,
                max_file_bytes=MAX_ANALYSED_FILE_BYTES,
            )
            report.errors += [
                PluginError(source=shown, cause=FILE_NAME_UNREADABLE, detail=original)
                for shown, original in scan.unreadable_names().items()
            ]
            # Inscrite : la marque ne vaut plus. Une collecte en échec la garde, la suivante
            # repart encore de rien.
            self._downloader.acknowledge_repo_change(space.id, source_slug)
            return report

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
        scan = await asyncio.to_thread(
            _scan_source_files,
            source_dir,
            directories=directories,
            exclusions=exclusions,
            patterns=patterns,
            max_bytes=MAX_ANALYSED_FILE_BYTES,
        )
        # Ce que la collecte prendrait : un fichier au-delà de la borne n'est ni analysé
        # ni chargé (ticket B7).
        return scan.files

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
        workdir: DraftWorkdir | None,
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
        author_email: str,
        force: bool,
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        source_meta: SourceMeta = NO_SOURCE_META,
        conn: asyncpg.Connection | None = None,
    ) -> CollectReport:
        """Collecte une source base : lit le catalogue (lecture seule, structure
        seulement), transforme chaque objet en schéma, inscrit en base comme la collecte
        d'une source Git. `source_commit` vide : il n'y a pas de dépôt descendu,
        l'original est la définition normalisée lue."""
        key = f"{space.id}/{source_slug}"
        async with self._lock(key):
            start = time.monotonic()
            progress = progress or CollectProgress()
            had_collection = await self._had_collection(conn, space.id, source_slug)
            progress.enter("download")
            try:
                read = await engine.read_catalog(
                    db_params,
                    secret_value,
                    schemas=schemas,
                    exclusions=exclusions,
                    query_timeout=self.catalog_timeout,
                )
            except DbEngineError as exc:
                raise CollectionError(exc.code) from None
            source_files = catalog_sources(read.objects)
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
                author_email=author_email,
                force=force,
                source_commit="",
                start=start,
                plugin_params={},
                progress=progress,
                require_manifest=require_manifest,
                source_meta=source_meta,
                conn=conn,
                had_collection=had_collection,
            )
            # Schémas inaccessibles (droits insuffisants) : signalés, sans bloquer.
            for schema_name, cause in read.errors:
                report.errors.append(PluginError(source=schema_name, cause=cause))
            return report

    async def collect_salesforce(
        self,
        *,
        workdir: DraftWorkdir | None,
        space: GitSpace,
        branch_slug: str,
        branch_label: str,
        space_username: str,
        space_token: str | None,
        source_slug: str,
        session: SalesforceSession,
        reserve_percent: int,
        record_type_values: bool,
        author_email: str,
        force: bool,
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        source_meta: SourceMeta = NO_SOURCE_META,
        conn: asyncpg.Connection | None = None,
    ) -> CollectReport:
        """Collecte une org Salesforce (ticket 8ee7db0e) : lit la description de tous
        ses objets (métadonnées seulement, jamais d'enregistrement), transforme chaque
        objet en schéma, inscrit en base comme les autres collectes. `session` : celle
        de la connexion de la source, pas encore ouverte.

        Un objet qui n'a pas pu être lu cette fois — quota d'API à ménager, description
        refusée à l'utilisateur de la connexion — garde son dernier schéma ; un objet
        qui n'est plus dans l'org perd le sien. Un refus de Salesforce qui empêche de
        lire l'org (jeton révoqué, quota épuisé d'emblée) arrête la collecte sans rien
        écrire."""
        key = f"{space.id}/{source_slug}"
        async with self._lock(key):
            start = time.monotonic()
            progress = progress or CollectProgress()
            had_collection = await self._had_collection(conn, space.id, source_slug)
            progress.enter("download")
            # Ce qui est déjà collecté : les objets jamais lus passent les premiers.
            async with self._db(conn) as db:
                raw_files = await db_load_raw_files(db, space.id, source_slug)
            index = raw_files.get(schema_index_name(EXTRACTOR_ID))
            known = parse_tech_manifest(index).entries if index else {}

            def advance(done: int, total: int, current: str) -> None:
                progress.scanned, progress.total, progress.current = done, total, current

            try:
                async with session:
                    read = await OrgReader(
                        session,
                        known=set(known),
                        reserve_percent=reserve_percent,
                        record_type_values=record_type_values,
                        progress=advance,
                    ).read()
            except DbEngineError as exc:
                raise CollectionError(exc.code) from None
            source_files = {name: object_to_sf_source(obj) for name, obj in read.objects.items()}
            unread = {*read.pending, *read.failed}
            # Ce qui n'a pas été lu : dans la table de travail, inscrite par `_run` avec le
            # raw (même transaction, ticket e59f8a26), donc donné avant l'inscription.
            unread_rows: list[FileStatus] = []
            for name in sorted(unread):
                failed = name in read.failed
                # En attente : la réserve de quota est atteinte, ou Salesforce a refusé
                # un appel (limite de requêtes).
                waiting = QUOTA_EXHAUSTED if read.refused else QUOTA_RESERVED
                cause = DESCRIBE_REFUSED if failed else waiting
                detail = read.failed.get(name, "")
                unread_rows.append(
                    FileStatus(
                        path=name,
                        crc=known[name].checksum if name in known else "",
                        cible=CIBLE_RAW,
                        statut=STATUT_ERREUR if failed else STATUT_EN_ATTENTE,
                        message=f"{cause}\n{detail}" if detail else cause,
                    )
                )
            report = await self._run(
                workdir=workdir,
                space=space,
                branch_slug=branch_slug,
                branch_label=branch_label,
                space_username=space_username,
                space_token=space_token,
                source_slug=source_slug,
                source_files=source_files,
                plugins=[SalesforceExtractor(read.api_version, keep=unread)],
                author_email=author_email,
                force=force,
                source_commit="",
                start=start,
                plugin_params={},
                progress=progress,
                require_manifest=require_manifest,
                source_meta=source_meta,
                conn=conn,
                extra_files=unread_rows,
                had_collection=had_collection,
            )
            # Ce qui n'a pas été lu : dit aussi dans le compte rendu.
            for name, detail in sorted(read.failed.items()):
                report.errors.append(
                    PluginError(source=name, cause=DESCRIBE_REFUSED, detail=detail)
                )
            report.notes += [ParseNote(n.source, n.cause, n.detail) for n in read.notes]
            report.api_usage = read.usage()
            await self._relink_space(space.id, source_slug, report, conn)
            return report

    async def collect_dbt_cloud(
        self,
        *,
        workdir: DraftWorkdir | None,
        space: GitSpace,
        branch_slug: str,
        branch_label: str,
        space_username: str,
        space_token: str | None,
        source_slug: str,
        access: DbtAccess,
        environment_id: str,
        author_email: str,
        force: bool,
        progress: CollectProgress | None = None,
        require_manifest: bool = False,
        source_meta: SourceMeta = NO_SOURCE_META,
        conn: asyncpg.Connection | None = None,
    ) -> CollectReport:
        """Collecte un environnement de déploiement dbt Cloud (ticket 8871061f) : lit tous
        ses nœuds par la Discovery API (structure seulement), transforme chaque nœud en
        schéma, inscrit en base comme les autres collectes.

        L'environnement est lu en entier **avant** toute écriture : un refus de dbt (jeton
        refusé, quota dépassé), une coupure ou un environnement sans run réussi arrêtent la
        collecte sans rien écrire, raw garde l'état précédent. Un nœud qui n'est plus dans
        l'environnement perd son schéma."""
        key = f"{space.id}/{source_slug}"
        async with self._lock(key):
            start = time.monotonic()
            progress = progress or CollectProgress()
            had_collection = await self._had_collection(conn, space.id, source_slug)
            progress.enter("download")

            def advance(done: int, total: int, current: str) -> None:
                progress.scanned, progress.total, progress.current = done, total, current

            try:
                read = await EnvironmentReader(access, environment_id, progress=advance).read()
            except DbEngineError as exc:
                raise CollectionError(exc.code) from None
            source_files = {uid: node_to_source(node) for uid, node in read.nodes.items()}
            report = await self._run(
                workdir=workdir,
                space=space,
                branch_slug=branch_slug,
                branch_label=branch_label,
                space_username=space_username,
                space_token=space_token,
                source_slug=source_slug,
                source_files=source_files,
                plugins=[DbtCloudExtractor()],
                author_email=author_email,
                force=force,
                source_commit="",
                start=start,
                plugin_params={},
                progress=progress,
                require_manifest=require_manifest,
                source_meta=source_meta,
                conn=conn,
                had_collection=had_collection,
            )
            report.notes += [ParseNote(n.source, n.cause, n.detail) for n in read.notes]
            return report
