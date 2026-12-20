"""Sauvegarder son brouillon en archive zip, et la restaurer (boutons de la page Publier).

L'archive ne contient que le brouillon, jamais le reste de la branche :

- `brouillon.json` : l'espace, la branche, le commit de base, la révision, la date de
  sauvegarde et la liste des objets (chemin, état, empreinte de base) ;
- `fichiers/<chemin>` : le contenu de chaque objet créé ou modifié, tel quel.

Un objet supprimé par le brouillon n'a pas de fichier : il n'est que dans le
manifeste (état `deleted`). Le manifeste suffit ainsi à rejouer le brouillon,
suppressions comprises.

**Restaurer** redépose simplement les objets de l'archive dans le brouillon de la
personne qui restaure (décision de Gael, 2 décembre 2026) ; le reste suit le circuit
ordinaire du brouillon :
- si l'archive touche un domaine où la personne n'a pas le droit d'écrire (le droit de
  l'écran qui écrit ce fichier, `authz/paths.py`, référentiel interne compris), la
  restauration est refusée en entier ;
- de même si elle apporte une source dont la personne ne voit pas la connexion, avec une
  autre cible que celle qui est publiée (ticket 3bd09538) : l'écran des sources ne
  l'aurait pas laissée l'écrire ;
- de même (ticket M5) si un objet est d'un type que son profil ne lui laisse pas créer,
  modifier ou supprimer (droits par type, `authz/kind_rights.py`), ou s'il pose un niveau
  de certification restreint sans « Gouvernance : certifier » : les mêmes refus que
  l'écran et l'agent, objet par objet ;
- un objet identique à la tête du moment n'a rien à faire au brouillon (il en sort
  s'il y était), comme pour toute écriture ;
- sinon il y entre avec sa base d'origine : une base qui a changé depuis le signale
  « changé côté publié », et la fenêtre de fusion le règle ;
- pour un même fichier, la version de l'archive **remplace** celle du brouillon ; les
  autres modifications du brouillon restent ;
- la validation, les impacts et la règle d'or s'appliquent ensuite comme à toute
  modification, avant de publier.
"""

from __future__ import annotations

import asyncio
import json
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Literal, cast

import asyncpg
import structlog
import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from ossie_studio.authz.kind_rights import ASSET, CREATE, DELETE, RULES, UPDATE, KindRights
from ossie_studio.authz.paths import (
    REFERENTIEL_INTERNAL_WRITE,
    referentiel_name,
    write_capabilities,
)
from ossie_studio.crypto import CryptoService
from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.queue import WRITE_BATCH, request_pass
from ossie_studio.doc_index.service import tree_listing
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.settle import branch_access
from ossie_studio.drafts.shelf import blob_of
from ossie_studio.drafts.store import (
    DRAFT_OBJECT_MAX_BYTES,
    Draft,
    DraftObject,
    DraftPathError,
    validate_draft_path,
)
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.governance.repo import read_certs
from ossie_studio.governance.tags import normalize_tag_id
from ossie_studio.mcp_surface.document_type_base import DocumentError
from ossie_studio.mcp_surface.document_types import get_document_type
from ossie_studio.models import GitSpace, SpaceBranch, User
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import load_model, model_internal
from ossie_studio.referentiels.repo import is_internal, model_path
from ossie_studio.sources.connection_use import manifests_outside_space
from ossie_studio.sources.manifest import ManifestError, SourceManifest, parse_manifest
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR
from ossie_studio.spaces.views import DraftState, ViewContext
from ossie_studio.tree_guard import crosses_link_to

log = structlog.get_logger(__name__)

ARCHIVE_FORMAT = 1
MANIFEST_NAME = "brouillon.json"
FILES_DIR = "fichiers"

# Ce qu'une restauration accepte : l'archive envoyée, son contenu décompressé, son
# nombre d'entrées et son manifeste. Au-delà, refus nommé avant toute décompression.
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 50_000
MAX_MANIFEST_BYTES = 32 * 1024 * 1024

State = Literal["created", "modified", "deleted"]


# --- Manifeste ------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArchivedObject(_Strict):
    path: str
    state: State
    base_blob: str | None


class ArchivedSpace(_Strict):
    id: uuid.UUID
    name: str
    slug: str


class ArchivedBranch(_Strict):
    id: uuid.UUID
    label: str
    slug: str
    git_ref: str


class ArchiveManifest(_Strict):
    format: int
    saved_at: str
    space: ArchivedSpace
    branch: ArchivedBranch
    base_commit: str
    revision: int
    updated_at: str
    files_dir: str
    objects: list[ArchivedObject]


class ManifestToRestore(BaseModel):
    """Ce que la restauration lit du manifeste : le reste (espace, branche, dates) ne
    sert qu'à la personne qui ouvre l'archive."""

    model_config = ConfigDict(extra="ignore")
    format: int
    files_dir: str
    objects: list[ArchivedObject]


# --- Sauvegarder ----------------------------------------------------------------------


def archive_filename(space: GitSpace, branch: SpaceBranch, at: datetime) -> str:
    """`brouillon-<espace>-<branche>-<AAAAMMJJ-HHMMSS>.zip` (heure UTC)."""
    space_part = space.slug or str(space.id)
    return f"brouillon-{space_part}-{branch.slug}-{at.strftime('%Y%m%d-%H%M%S')}.zip"


def _write_object(archive: zipfile.ZipFile, obj: DraftObject) -> None:
    if obj.content is not None:
        archive.writestr(f"{FILES_DIR}/{obj.path}", obj.content)


async def write_draft_archive(
    conn: asyncpg.Connection,
    draft: Draft,
    space: GitSpace,
    branch: SpaceBranch,
    out: IO[bytes],
    *,
    at: datetime | None = None,
) -> int:
    """Écrit l'archive du brouillon dans `out` ; rend le nombre d'objets.

    Les objets sont lus un à un (curseur) : un brouillon issu d'une collecte peut
    compter des milliers de fichiers, jamais tous chargés en mémoire. La
    compression tourne hors de la boucle d'événements.
    """
    at = at or datetime.now(UTC)
    objects: list[ArchivedObject] = []
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        async with conn.transaction():
            cursor = conn.cursor(
                "SELECT path, base_blob, content FROM draft_objects "
                "WHERE draft_id = $1 ORDER BY path",
                draft.id,
                prefetch=16,
            )
            async for row in cursor:
                obj = DraftObject(
                    path=row["path"],
                    base_blob=row["base_blob"],
                    content=bytes(row["content"]) if row["content"] is not None else None,
                )
                await asyncio.to_thread(_write_object, archive, obj)
                objects.append(
                    ArchivedObject(
                        path=obj.path, state=cast(State, obj.state), base_blob=obj.base_blob
                    )
                )
        manifest = ArchiveManifest(
            format=ARCHIVE_FORMAT,
            saved_at=at.isoformat(),
            space=ArchivedSpace(id=space.id, name=space.name, slug=space.slug),
            branch=ArchivedBranch(
                id=branch.id, label=branch.label, slug=branch.slug, git_ref=branch.git_ref
            ),
            base_commit=draft.base_commit,
            revision=draft.revision,
            updated_at=draft.updated_at.isoformat(),
            files_dir=FILES_DIR,
            objects=objects,
        )
        text = json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2)
        archive.writestr(MANIFEST_NAME, text.encode("utf-8"))
    return len(objects)


# --- Lire une archive à restaurer -----------------------------------------------------


def _invalid() -> ApiError:
    return ApiError("draft_archive_invalid", status_code=400)


def _too_large() -> ApiError:
    return ApiError("draft_archive_too_large", status_code=413, limit=MAX_UPLOAD_BYTES)


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise _too_large()
    return data


def read_draft_archive(source: IO[bytes]) -> list[DraftObject]:
    """Les objets d'une archive de brouillon ; sinon `ApiError` qui dit pourquoi
    (illisible, incohérente, trop volumineuse)."""
    source.seek(0, 2)
    if source.tell() > MAX_UPLOAD_BYTES:
        raise _too_large()
    source.seek(0)
    try:
        archive = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError):
        raise _invalid() from None
    with archive:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise _too_large()
        by_name = {i.filename: i for i in infos}
        if MANIFEST_NAME not in by_name:
            raise _invalid()
        try:
            raw = _read(archive, by_name[MANIFEST_NAME], MAX_MANIFEST_BYTES)
            manifest = ManifestToRestore.model_validate_json(raw)
        except (ValidationError, zipfile.BadZipFile, OSError, ValueError):
            raise _invalid() from None
        if manifest.format != ARCHIVE_FORMAT or manifest.files_dir != FILES_DIR:
            raise _invalid()
        return _objects(archive, by_name, manifest.objects)


def _objects(
    archive: zipfile.ZipFile,
    by_name: dict[str, zipfile.ZipInfo],
    archived: list[ArchivedObject],
) -> list[DraftObject]:
    """Les objets du manifeste et leur contenu. Le manifeste fait foi : un fichier
    annoncé qui manque, ou un fichier qu'il n'annonce pas, rend l'archive incohérente."""
    expected = {MANIFEST_NAME}
    out: list[DraftObject] = []
    seen: set[str] = set()
    for item in archived:
        try:
            validate_draft_path(item.path)
        except DraftPathError:
            raise ApiError("draft_path_invalid", status_code=400) from None
        if item.path in seen:
            raise _invalid()
        seen.add(item.path)
        if (item.state == "created") != (item.base_blob is None):
            raise _invalid()
        if item.state == "deleted":
            out.append(DraftObject(item.path, item.base_blob, None))
            continue
        name = f"{FILES_DIR}/{item.path}"
        info = by_name.get(name)
        if info is None:
            raise _invalid()
        if info.file_size > DRAFT_OBJECT_MAX_BYTES:
            raise ApiError("draft_object_too_large", status_code=413)
        try:
            content = _read(archive, info, DRAFT_OBJECT_MAX_BYTES)
        except (zipfile.BadZipFile, OSError):
            raise _invalid() from None
        expected.add(name)
        out.append(DraftObject(item.path, item.base_blob, content))
    if set(by_name) - expected:
        raise _invalid()
    if not out:
        raise _invalid()
    return out


# --- Restaurer ------------------------------------------------------------------------


@dataclass
class RestorePlan:
    draft: list[DraftObject]
    restored: list[str] = field(default_factory=list)
    identical: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    changed_upstream: list[str] = field(default_factory=list)

    def payload(self) -> dict[str, object]:
        return {
            "restored": self.restored,
            "identical": self.identical,
            "replaced": self.replaced,
            "changed_upstream": self.changed_upstream,
        }


def plan_restore(
    archived: list[DraftObject], draft: list[DraftObject], head_blobs: dict[str, str]
) -> RestorePlan:
    """L'archive par-dessus le brouillon, recomparée à la tête du moment (`head_blobs` :
    blob de chaque chemin à la tête de la branche, absent = n'y existe pas)."""
    current = {o.path: o for o in draft}
    plan = RestorePlan(draft=[])
    for obj in archived:
        mine = current.get(obj.path)
        head = head_blobs.get(obj.path)
        if blob_of(obj.content) == head:
            # Déjà sur la branche : rien à faire au brouillon, il en sort s'il y était.
            plan.identical.append(obj.path)
            if mine is not None:
                if mine.content != obj.content:
                    plan.replaced.append(obj.path)
                del current[obj.path]
            continue
        if mine is not None and mine.content == obj.content:
            kept = mine  # déjà au brouillon, avec sa base (peut-être plus récente)
        else:
            if mine is not None:
                plan.replaced.append(obj.path)
            kept = obj
            current[obj.path] = obj
        plan.restored.append(obj.path)
        if kept.base_blob != head:
            plan.changed_upstream.append(obj.path)
    plan.draft = sorted(current.values(), key=lambda o: o.path)
    return plan


def _refuse(paths: list[str]) -> None:
    if paths:
        raise ApiError("draft_restore_forbidden", status_code=403, path=paths[0], count=len(paths))


def forbidden_paths(archived: list[DraftObject], capabilities: set[str]) -> list[str]:
    """Les chemins de l'archive que la personne n'a pas le droit d'écrire (domaine sans
    écran compris) : aucune des capacités qui permettent de l'écrire."""
    return [
        o.path
        for o in archived
        if not any(capability in capabilities for capability in write_capabilities(o.path))
    ]


def _internal_in_archive(archived: list[DraftObject], name: str) -> bool:
    try:
        target = model_path(name)
    except ReferentielError:
        return False
    for obj in archived:
        if obj.path == target and obj.content is not None:
            try:
                model = load_model(obj.content)
            except ReferentielError:
                return False
            return isinstance(model, dict) and model_internal(model)
    return False


def internal_referentiel_paths(root: Path, archived: list[DraftObject]) -> list[str]:
    """Les chemins de l'archive qui touchent un référentiel interne : interne dans la
    vue de la personne, ou par le modèle que l'archive apporte."""
    names = {name for o in archived if (name := referentiel_name(o.path))}
    internal = {n for n in names if is_internal(root, n) or _internal_in_archive(archived, n)}
    return [o.path for o in archived if referentiel_name(o.path) in internal]


def linked_paths(root: Path, archived: list[DraftObject]) -> list[str]:
    """Les chemins de l'archive qui passent par un lien symbolique de la vue (le fichier
    lui-même, ou un dossier parent). Supprimer le lien lui-même est permis : seuls ses
    dossiers parents comptent (ticket 15e80eea)."""
    return [
        o.path
        for o in archived
        if crosses_link_to(root, root / o.path, itself=o.content is not None)
    ]


def archived_manifests(archived: list[DraftObject]) -> dict[str, SourceManifest]:
    """Les manifestes de source qu'une archive apporte, par slug de leur répertoire. Un
    manifeste illisible n'y figure pas : la collecte ne le lit pas non plus
    (`sources.service.read_sources_tree`), il ne fait donc rien lire à aucune connexion."""
    out: dict[str, SourceManifest] = {}
    for obj in archived:
        parts = obj.path.split("/")
        if obj.content is None or len(parts) != 3:
            continue
        if parts[0] != SOURCES_DIR or parts[2] != MANIFEST_FILENAME:
            continue
        try:
            out[parts[1]] = parse_manifest(obj.content.decode("utf-8"))
        except (ManifestError, UnicodeDecodeError):
            continue
    return out


def _before(root: Path, path: str) -> bytes | None:
    """Le contenu de `path` dans la vue de la personne (tête et brouillon), None s'il n'y
    est pas. Les chemins passant par un lien sont refusés avant (`linked_paths`)."""
    file = root / path
    try:
        return file.read_bytes() if file.is_file() and not file.is_symlink() else None
    except OSError:
        return None


def _gesture(before: bytes | None, after: bytes | None) -> str:
    if after is None:
        return DELETE
    return UPDATE if before is not None else CREATE


def _triage(data: bytes | None) -> object:
    try:
        return parse_manifest(data.decode("utf-8")).triage if data is not None else []
    except (ManifestError, UnicodeDecodeError):
        return None


# Les types de document qui ne sont qu'une **partie** d'un fichier qu'un autre écran écrit
# aussi : les règles de tri vivent dans le manifeste de la source. Réécrire le fichier ne
# les touche pas forcément ; elles sont comparées à part (`_triage`).
_PART_OF_FILE = frozenset({"regles_tri"})


def _document_kinds(root: Path, path: str, data: bytes, gesture: str) -> list[tuple[str, str]]:
    """Les (clé de genre, action) que réglerait l'écriture des documents du fichier, par le
    registre des types de document (celui des primitives d'écriture de l'agent)."""
    out: list[tuple[str, str]] = []
    for doc in index_file(path, data).documents:
        if doc.document_type in _PART_OF_FILE:
            continue
        try:
            doc_type = get_document_type(doc.document_type)
        except DocumentError:
            continue
        if doc_type.kind_of is not None:
            out.append((doc_type.kind_of(root, doc.identity), doc_type.kind_action(gesture)))
    return out


def object_kinds(root: Path, obj: DraftObject) -> list[tuple[str, str]]:
    """Les (clé de genre, action) qu'exige la restauration de `obj` dans la vue `root` :
    celles des écritures ordinaires du même fichier.

    - un document du registre qui a un genre (objet ou relation de la cartographie,
      diagramme, domaine, dataset…) : son genre, avec l'action du geste (créer, modifier,
      supprimer, selon la vue et l'archive) ;
    - un asset retenu ou un enrichissement (fichiers de la curation sous `sources/`) : le
      genre « asset », comme les routes de la curation ;
    - un manifeste de source dont les règles de tri changent : « gérer les règles »."""
    before = _before(root, obj.path)
    gesture = _gesture(before, obj.content)
    kinds: list[tuple[str, str]] = []
    for data in (before, obj.content):
        if data is not None:
            kinds += _document_kinds(root, obj.path, data, gesture)
    top, _, rest = obj.path.partition("/")
    if top == SOURCES_DIR:
        if write_capabilities(obj.path) == ("curation:write",):
            kinds.append((ASSET, gesture))
        if rest.endswith(f"/{MANIFEST_FILENAME}") and _triage(before) != _triage(obj.content):
            kinds.append((ASSET, RULES))
    return list(dict.fromkeys(kinds))


def kind_forbidden_paths(root: Path, archived: list[DraftObject], rights: KindRights) -> list[str]:
    """Les chemins de l'archive dont une action est refusée par les droits par type de la
    personne (ticket M5) : `KindRights.allows`, la fonction de contrôle des routes et des
    primitives. Sans réglage par type, le repli est la capacité : rien de plus n'est refusé
    que par `forbidden_paths`."""
    return [
        o.path
        for o in archived
        if any(not rights.allows(kind, action) for kind, action in object_kinds(root, o))
    ]


def _cert_tags_of(data: bytes | None) -> set[str]:
    if data is None:
        return set()
    try:
        loaded = yaml.safe_load(data)
    except (yaml.YAMLError, UnicodeDecodeError):
        return set()
    tags = loaded.get("x-tags") if isinstance(loaded, dict) else None
    return {normalize_tag_id(str(t)) for t in tags} if isinstance(tags, list) else set()


def restricted_certifications(root: Path, archived: list[DraftObject]) -> list[tuple[str, str]]:
    """(chemin, niveau) pour chaque niveau de certification **restreint** que l'archive pose
    sur un fichier qui ne le portait pas dans la vue (ticket M5) : à l'écran, poser un
    niveau restreint demande « Gouvernance : certifier » (`curation_actions.certify`) ; le
    retirer ou poser un niveau ouvert, non. Les niveaux sont ceux de la vue."""
    restricted = {normalize_tag_id(c.tag): c.id for c in read_certs(root) if c.tag and c.restricted}
    if not restricted:
        return []
    out: list[tuple[str, str]] = []
    for obj in archived:
        if obj.content is None or not obj.path.endswith((".yaml", ".yml")):
            continue
        added = _cert_tags_of(obj.content) - _cert_tags_of(_before(root, obj.path))
        out += [(obj.path, restricted[t]) for t in sorted(added) if t in restricted]
    return out


def _refuse_connections(slugs: list[str]) -> None:
    if slugs:
        path = f"{SOURCES_DIR}/{slugs[0]}/{MANIFEST_FILENAME}"
        raise ApiError("draft_restore_connection", status_code=400, path=path, count=len(slugs))


async def restore_draft_archive(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    archived: list[DraftObject],
) -> RestorePlan:
    """Restaure des objets lus par `read_draft_archive` dans le brouillon de `user`
    (`workdir` est sa vue) ; une passe de validation est demandée ensuite. Refusé en
    entier si un objet touche un domaine où la personne n'a pas le droit d'écrire, un type
    que son profil lui refuse, pose un niveau de certification restreint sans le droit de
    certifier, ou apporte une source qui ne cite pas une connexion de l'espace."""
    user_id = workdir.user_id
    capabilities = await load_capabilities(conn, user, space_id)
    _refuse(forbidden_paths(archived, capabilities))
    rights = await load_kind_rights(conn, user, space_id)
    can_certify = "governance:certify" in capabilities
    # Ticket d6c0e8f2 : le droit d'écrire le chemin (`sources:declare`) ne dit rien du
    # contenu du manifeste. Une source ne cite qu'une connexion de son espace, comme à
    # l'écran : une archive qui en apporte une autre (connexion personnelle, d'un autre
    # espace, ou absente) est refusée en entier, comme pour un chemin interdit.
    _refuse_connections(await manifests_outside_space(conn, space_id, archived_manifests(archived)))
    access = await branch_access(conn, crypto, space_id, branch_id)

    async def plan(
        ctx: ViewContext, before: DraftState, _tx: asyncpg.Connection
    ) -> tuple[RestorePlan, list[DraftObject] | None]:
        # Règle de sécurité (ticket 280c9dc9) : l'archive choisit ses chemins et leur
        # contenu ; un chemin qui est, dans le dépôt, un lien symbolique poussé sur la
        # forge ferait écrire ce contenu dans un fichier du serveur. Refusé ici, par un
        # code nommé, plutôt que laissé à la vue qui ignorerait l'objet en silence
        # (`views._apply`) : la personne sait que son archive n'est pas restaurée.
        if linked_paths(ctx.path, archived):
            raise ApiError("draft_path_invalid", status_code=400)
        if REFERENTIEL_INTERNAL_WRITE not in capabilities:
            _refuse(internal_referentiel_paths(ctx.path, archived))
        # Ticket M5 : les droits par type et la certification restreinte, objet par objet,
        # comme les écritures ordinaires ; l'archive entière est refusée, rien n'est écrit.
        _refuse(kind_forbidden_paths(ctx.path, archived, rights))
        if not can_certify:
            certified = restricted_certifications(ctx.path, archived)
            if certified:
                path, level = certified[0]
                raise ApiError(
                    "certification_restricted", status_code=403, certification=level, path=path
                )
        heads = await tree_listing(ctx.path, ctx.env, ctx.head)
        result = plan_restore(archived, before.objects, heads)
        if not result.restored and not result.replaced:
            return result, None
        return result, result.draft

    result = await workdir.replace_objects(
        space_id, access.slug, access.repo_url, access.read_username, access.read_token, plan
    )
    await request_pass(conn, ViewKey(space_id, branch_id, user_id), WRITE_BATCH)
    log.info(
        "draft_archive_restored",
        space_id=str(space_id),
        branch_id=str(branch_id),
        restored=len(result.restored),
        identical=len(result.identical),
        replaced=len(result.replaced),
        changed_upstream=len(result.changed_upstream),
    )
    return result
