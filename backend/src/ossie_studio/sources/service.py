from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import structlog

from ossie_studio.domains.documents import read_domain, write_domain
from ossie_studio.domains.manual import detach_dataset
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace
from ossie_studio.repo_files import DiskFiles
from ossie_studio.roundtrip import write_document
from ossie_studio.sources.contract_naming import preset_of
from ossie_studio.sources.exclusion_prune import db_prune_excluded_raw
from ossie_studio.sources.manifest import (
    GIT_TYPE,
    SALESFORCE_TYPE,
    ManifestError,
    SourceManifest,
    dump_manifest,
    parse_manifest,
)
from ossie_studio.sources.naming_presets import presets_from
from ossie_studio.sources.org_links import declared_org
from ossie_studio.sources.paths import (
    ASSETS_DIR,
    MANIFEST_FILENAME,
    SOURCES_DIR,
    safe_source_path,
)
from ossie_studio.sources.raw_store import db_delete_raw
from ossie_studio.sources.source_error import SourceError
from ossie_studio.sources.source_impacts import source_datasets
from ossie_studio.sources.source_owner import check_source_owner

log = structlog.get_logger(__name__)


class SourceExistsError(Exception):
    """Une source du même slug existe déjà dans la branche."""

    def __init__(self, slug: str) -> None:
        super().__init__(slug)
        self.slug = slug


class SourceNotFoundError(Exception):
    """Aucune source de ce slug dans la branche."""

    def __init__(self, slug: str) -> None:
        super().__init__(slug)
        self.slug = slug


class SourceAssetUnknownError(Exception):
    """Un asset à convertir qui n'est pas un asset de la source (ticket f131a8a5)."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


@dataclass(frozen=True)
class SourceEntry:
    """Une entrée de la liste : soit un manifeste valide, soit une erreur (un
    répertoire `sources/<slug>/` sans manifeste valide n'est jamais ignoré en
    silence — critère de la feature)."""

    slug: str
    manifest: SourceManifest | None
    error: str | None


def entry_of(slug: str, manifest: SourceManifest | None, reason: str | None) -> SourceEntry:
    """La règle unique d'une entrée de la liste des sources (ticket 29e685a2), que le
    manifeste soit lu dans les fichiers ou dans l'index des documents : sans manifeste
    conforme, l'entrée est en erreur avec son motif ; un manifeste qui nomme une autre
    source que son répertoire est refusé (`slug_mismatch`)."""
    if manifest is None:
        return SourceEntry(slug, None, reason or "manifest_invalid")
    if manifest.slug != slug:
        return SourceEntry(slug, None, "slug_mismatch")
    return SourceEntry(slug, manifest, None)


def read_sources_tree(workdir: Path) -> list[SourceEntry]:
    """Scanne `sources/*/` de la copie de travail. Chaque sous-répertoire est une
    source ; sans manifeste valide, il est listé en erreur."""
    base = workdir / SOURCES_DIR
    if not base.is_dir():
        return []
    entries: list[SourceEntry] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        slug = child.name
        manifest_file = child / MANIFEST_FILENAME
        if is_assets_only(child):
            continue  # source supprimée : seuls ses assets orphelins restent (Curation)
        if not manifest_file.is_file():
            entries.append(entry_of(slug, None, "manifest_missing"))
            continue
        try:
            manifest = parse_manifest(manifest_file.read_text(encoding="utf-8"))
        except ManifestError as exc:
            entries.append(entry_of(slug, None, exc.fields[0] if exc.fields else None))
            continue
        entries.append(entry_of(slug, manifest, None))
    return entries


def check_declared_org(workdir: Path, manifest: SourceManifest) -> None:
    """La source `salesforce` que nomme une source Git (ticket 590c6db9, critère 7) doit
    exister dans la vue et être une org : sinon l'enregistrement est refusé, avec un message
    qui nomme la source. Lue dans la même écriture que le manifeste."""
    org = declared_org(manifest.parameters) if manifest.type == GIT_TYPE else ""
    if not org:
        return
    path = safe_source_path(workdir, org) / MANIFEST_FILENAME
    try:
        declared = parse_manifest(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (ManifestError, OSError, UnicodeDecodeError):
        declared = None
    if declared is None:
        raise SourceError("invalid_request", 400, fields=["salesforce_org_unknown"], org=org)
    if declared.type != SALESFORCE_TYPE:
        raise SourceError("invalid_request", 400, fields=["salesforce_org_not_salesforce"], org=org)


def check_naming_preset(workdir: Path, manifest: SourceManifest) -> None:
    """Le préréglage de nommage que référence le manifeste (ticket 369cfbd2) doit exister
    dans la vue et être lisible : sinon refus qui le nomme. Lu dans la même écriture que
    le manifeste, sous le verrou de la vue. Une référence déjà écrite est gardée même si
    son préréglage a disparu (fichier supprimé à la main) : modifier le libellé de la
    source ne doit pas exiger de réparer d'abord son nommage — l'écran signale l'absence."""
    preset = preset_of(manifest.contract_naming)
    if preset is None or preset in presets_from(DiskFiles(workdir)):
        return
    current = safe_source_path(workdir, manifest.slug) / MANIFEST_FILENAME
    try:
        before = parse_manifest(current.read_text(encoding="utf-8")) if current.is_file() else None
    except (ManifestError, OSError, UnicodeDecodeError):
        before = None
    if before is None or preset_of(before.contract_naming) != preset:
        raise SourceError("contract_naming_preset_unknown", 400, preset=preset)


def _write_manifest_fn(
    manifest: SourceManifest, *, must_be_new: bool, reads_cartographie: bool = False
) -> Callable[[Path], None]:
    def write(workdir: Path) -> None:
        check_declared_org(workdir, manifest)
        # Propriétaire (ticket 83d5fc46) : contrôlé avec la cartographie de la même vue.
        check_source_owner(workdir, manifest, reads_cartographie=reads_cartographie)
        target = safe_source_path(workdir, manifest.slug)
        # Le manifeste, et non le dossier : des assets orphelins d'une source
        # supprimée avant le ticket 74367161 sont retrouvés en la redéclarant.
        if must_be_new and (target / MANIFEST_FILENAME).exists():
            raise SourceExistsError(manifest.slug)
        if not must_be_new and not (target / MANIFEST_FILENAME).is_file():
            raise SourceNotFoundError(manifest.slug)
        check_naming_preset(workdir, manifest)
        target.mkdir(parents=True, exist_ok=True)
        # Aller-retour (14bb8eb8) : un manifeste modifié garde commentaires et forme.
        write_document(
            target / MANIFEST_FILENAME, manifest.to_mapping(), lambda _m: dump_manifest(manifest)
        )

    return write


def _exclusions(manifest: SourceManifest) -> list[str]:
    value = manifest.parameters.get("exclusions")
    return [str(v) for v in value] if isinstance(value, list) else []


async def _prune_excluded_in_db(
    workdir: DraftWorkdir, space: GitSpace, manifest: SourceManifest
) -> None:
    """Un objet venu d'un répertoire exclu sort aussitôt du raw de l'espace, en base
    (tickets 64e7b42f et 8e38a05e) : tout de suite, comme la suppression d'une source,
    sans attendre la collecte suivante ni la publication. Après l'écriture du
    manifeste : un manifeste refusé ne retire rien. Le raw étant celui de l'espace,
    toutes ses branches perdent ces objets. Raw n'est plus dans le brouillon (ticket
    1e5b3664) : il n'y a rien à y retirer."""
    if manifest.type != GIT_TYPE:
        return
    async with workdir.db() as conn:
        removed = await db_prune_excluded_raw(conn, space.id, manifest.slug, _exclusions(manifest))
    if removed:
        log.info(
            "raw_excluded_pruned", space_id=str(space.id), slug=manifest.slug, count=len(removed)
        )


def _remove_source_fn(slug: str) -> Callable[[Path], None]:
    """Supprime la source entière du brouillon — manifeste, ancres des modules **et
    assets** (ticket 74367161, Gael : « si les assets sont créés dans la source
    elle-même, c'est que je ne peux pas réellement supprimer la source »). Garder les
    assets (ticket ce21a9e8) laissait des orphelins sous une source qui n'existe plus.
    La perte qui avait motivé ce choix (bug 206d434c) ne se reproduit plus : la
    suppression vit dans le brouillon (rien ne quitte la branche avant publication),
    puis dans l'historique Git une fois publiée ; la fenêtre de suppression annonce les
    assets enrichis avant d'écrire. Un `raw/` resté d'avant l'epic part avec le reste."""

    def write(workdir: Path) -> None:
        target = safe_source_path(workdir, slug)
        if not (target / MANIFEST_FILENAME).is_file():
            raise SourceNotFoundError(slug)
        shutil.rmtree(target)

    return write


def _convert_datasets_fn(slug: str, assets: frozenset[str]) -> Callable[[Path], None]:
    """Les datasets de domaine tirés des `assets` cochés deviennent des datasets
    manuels (ticket f131a8a5, Gael : « on demande si on veut transformer les asset en
    dataset »). Appelée dans la même écriture que `_remove_source_fn`, avant elle : une
    conversion refusée n'enregistre rien, pas même la suppression (la vue est jetée,
    `spaces/views.py`). Un asset qui n'est pas de cette source est refusé plutôt
    qu'ignoré : la personne a coché une case qui ne correspond plus à rien.

    Les assets admis sont ceux que nomment les datasets convertibles, et non les
    fichiers présents sous `assets/` : un dataset dont l'asset a déjà disparu (« asset
    absent », `domains/rules.py`) a sa case comme les autres, et c'est justement lui
    que la conversion répare."""

    def write(workdir: Path) -> None:
        if not assets:
            return
        convertible = [d for d in source_datasets(workdir, slug) if d.convertible]
        unknown = sorted(assets - {d.asset for d in convertible})
        if unknown:
            raise SourceAssetUnknownError(unknown[0])
        wanted: dict[str, list[str]] = {}
        for d in convertible:
            if d.asset in assets:
                wanted.setdefault(d.domain, []).append(d.dataset)
        for name, datasets in wanted.items():
            domain = read_domain(workdir, name)
            if domain is None:  # listé à l'instant par `source_datasets`
                continue
            for dataset in datasets:
                detach_dataset(domain, dataset)
            write_domain(workdir, domain)

    return write


def _has_files(directory: Path) -> bool:
    return directory.is_dir() and any(p.is_file() for p in directory.rglob("*"))


def is_assets_only(directory: Path) -> bool:
    """Dossier d'une source supprimée qui ne garde que ses assets (orphelins)."""
    return (
        not (directory / MANIFEST_FILENAME).is_file()
        and all(child.name == ASSETS_DIR for child in directory.iterdir())
        and _has_files(directory / ASSETS_DIR)
    )


async def list_sources(
    workdir: DraftWorkdir, space: GitSpace, branch_slug: str, username: str, token: str | None
) -> list[SourceEntry]:
    return await workdir.read_branch(
        space.id, branch_slug, space.repo_url, username, token, read_sources_tree
    )


async def declare_source(
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    author_name: str,
    author_email: str,
    manifest: SourceManifest,
    *,
    reads_cartographie: bool = False,
) -> None:
    """`reads_cartographie` : la personne lit la cartographie de l'espace ; sans ce droit,
    le propriétaire de la source ne peut que rester ou être retiré (ticket 83d5fc46)."""
    await workdir.commit_to_branch(
        space.id,
        branch_slug,
        space.repo_url,
        username,
        token,
        author_name,
        author_email,
        f"déclare la source {manifest.slug}",
        _write_manifest_fn(manifest, must_be_new=True, reads_cartographie=reads_cartographie),
    )
    await _prune_excluded_in_db(workdir, space, manifest)
    log.info("source_declared", space_id=str(space.id), slug=manifest.slug, type=manifest.type)


async def update_source(
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    author_name: str,
    author_email: str,
    manifest: SourceManifest,
    *,
    reads_cartographie: bool = False,
) -> None:
    """`reads_cartographie` : la personne lit la cartographie de l'espace ; sans ce droit,
    le propriétaire de la source ne peut que rester ou être retiré (ticket 83d5fc46)."""
    await workdir.commit_to_branch(
        space.id,
        branch_slug,
        space.repo_url,
        username,
        token,
        author_name,
        author_email,
        f"modifie la source {manifest.slug}",
        _write_manifest_fn(manifest, must_be_new=False, reads_cartographie=reads_cartographie),
    )
    await _prune_excluded_in_db(workdir, space, manifest)
    log.info("source_updated", space_id=str(space.id), slug=manifest.slug)


async def delete_source(
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    author_name: str,
    author_email: str,
    slug: str,
    convert_assets: frozenset[str] = frozenset(),
) -> None:
    """`convert_assets` : assets (relatifs à `assets/`) dont les datasets de domaine
    deviennent manuels avant la suppression (ticket f131a8a5). Vide : rien ne change."""
    convert = _convert_datasets_fn(slug, convert_assets)
    remove = _remove_source_fn(slug)

    def write(root: Path) -> None:
        # La source d'abord vérifiée : une source introuvable ne convertit rien.
        if not (safe_source_path(root, slug) / MANIFEST_FILENAME).is_file():
            raise SourceNotFoundError(slug)
        convert(root)
        remove(root)

    await workdir.commit_to_branch(
        space.id,
        branch_slug,
        space.repo_url,
        username,
        token,
        author_name,
        author_email,
        f"supprime la source {slug}",
        write,
    )
    # Son raw quitte la base tout de suite, pour tout l'espace (ticket 1e5b3664, décision
    # de Gael) : annuler la suppression avant publication rend la source au brouillon,
    # mais il faut la recollecter pour retrouver ses objets. Après l'écriture : une
    # source introuvable ne retire rien.
    async with workdir.db() as conn:
        await db_delete_raw(conn, space.id, slug)
    log.info("source_deleted", space_id=str(space.id), slug=slug, converted=sorted(convert_assets))


# --- Assets orphelins d'une source supprimée (ticket 014d0d80) ------------------------------
#
# Avant le ticket 74367161, supprimer une source gardait ses assets : des dossiers
# `sources/<slug>/` sans manifeste, avec seulement `assets/`. Gael en a deux
# (une source Snowflake supprimée) et aucun geste pour les retirer. Seul ce cas est visé : un
# asset dont le raw manque sous une source qui existe encore n'est pas orphelin de sa
# source et peut retrouver son raw à la recollecte.


@dataclass(frozen=True)
class OrphanAssets:
    source: str
    files: tuple[str, ...]  # chemins relatifs à la copie de travail


def read_orphan_assets(workdir: Path) -> list[OrphanAssets]:
    base = workdir / SOURCES_DIR
    if not base.is_dir():
        return []
    out: list[OrphanAssets] = []
    for child in sorted(base.iterdir()):
        if child.is_dir() and is_assets_only(child):
            files = sorted(
                p.relative_to(workdir).as_posix() for p in child.rglob("*") if p.is_file()
            )
            out.append(OrphanAssets(child.name, tuple(files)))
    return out


def _remove_orphan_assets_fn(slug: str) -> Callable[[Path], None]:
    def write(workdir: Path) -> None:
        target = safe_source_path(workdir, slug)
        # Refus si la source existe (manifeste) : ce geste ne supprime jamais une
        # source vivante, la suppression d'une source a sa propre route.
        if not target.is_dir() or not is_assets_only(target):
            raise SourceNotFoundError(slug)
        shutil.rmtree(target)

    return write


async def list_orphan_assets(
    workdir: DraftWorkdir, space: GitSpace, branch_slug: str, username: str, token: str | None
) -> list[OrphanAssets]:
    return await workdir.read_branch(
        space.id, branch_slug, space.repo_url, username, token, read_orphan_assets
    )


async def remove_orphan_assets(
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    author_name: str,
    author_email: str,
    slug: str,
) -> None:
    await workdir.commit_to_branch(
        space.id,
        branch_slug,
        space.repo_url,
        username,
        token,
        author_name,
        author_email,
        f"supprime les assets orphelins de {slug}",
        _remove_orphan_assets_fn(slug),
    )
    log.info("orphan_assets_removed", space_id=str(space.id), slug=slug)
