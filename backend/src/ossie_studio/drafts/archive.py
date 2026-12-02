"""Sauvegarder son brouillon en archive zip, et la restaurer (boutons de la page Publier).

L'archive ne contient que le brouillon, jamais le reste de la branche :

- `brouillon.json` : l'espace, la branche, le compte, le commit de base, la révision,
  la date de sauvegarde et la liste des objets (chemin, état, empreinte de base,
  empreinte du contenu), plus une **signature** ;
- `fichiers/<chemin>` : le contenu de chaque objet créé ou modifié, tel quel.

Un objet supprimé par le brouillon n'a pas de fichier : il n'est que dans le
manifeste (état `deleted`). Le manifeste suffit ainsi à rejouer le brouillon,
suppressions comprises.

**Restaurer** n'accepte qu'une archive produite par Ossie, pour la même personne et la
même branche, non retouchée : la signature (HMAC de la clef du serveur) couvre le
compte, l'espace, la branche et chaque objet, et chaque fichier doit avoir l'empreinte
annoncée. Toute écriture du brouillon passe sinon par l'éditeur de son domaine, avec le
droit de ce domaine : une archive retouchée ou venue d'un autre compte contournerait
ces droits.

Règles de la restauration (comme le rappel d'une mise de côté) :
- chaque objet est recomparé à la tête du moment : identique, il n'a rien à faire au
  brouillon (il en sort s'il y était) ;
- sinon il revient au brouillon avec sa base d'origine : une base qui a changé depuis
  le signale « changé côté publié », et la fenêtre de fusion existante le règle ;
- pour un même fichier, la version sauvegardée **remplace** celle du brouillon ; les
  autres modifications du brouillon restent ;
- pas pendant le traitement d'une publication : le brouillon est alors celui de la
  publication traitée.
"""

from __future__ import annotations

import asyncio
import json
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import IO, Literal, cast

import asyncpg
import structlog
from pydantic import BaseModel, ConfigDict, ValidationError

from ossie_studio.crypto import CryptoService
from ossie_studio.doc_index.queue import WRITE_BATCH, request_pass
from ossie_studio.doc_index.service import tree_listing
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.review_store import db_review_of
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
from ossie_studio.models import GitSpace, SpaceBranch
from ossie_studio.spaces.views import DraftState, ViewContext

log = structlog.get_logger(__name__)

ARCHIVE_FORMAT = 1
MANIFEST_NAME = "brouillon.json"
FILES_DIR = "fichiers"
SIGNATURE_PURPOSE = "draft-archive"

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
    blob: str | None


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
    user_id: uuid.UUID
    space: ArchivedSpace
    branch: ArchivedBranch
    base_commit: str
    revision: int
    updated_at: str
    files_dir: str
    objects: list[ArchivedObject]
    signature: str


def _signed_payload(
    user_id: uuid.UUID,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    objects: list[ArchivedObject],
) -> bytes:
    """Ce que couvre la signature : le compte, l'espace, la branche et chaque objet."""
    body = {
        "format": ARCHIVE_FORMAT,
        "user_id": str(user_id),
        "space_id": str(space_id),
        "branch_id": str(branch_id),
        "objects": [o.model_dump() for o in objects],
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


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
    crypto: CryptoService,
    draft: Draft,
    space: GitSpace,
    branch: SpaceBranch,
    out: IO[bytes],
    *,
    at: datetime | None = None,
) -> int:
    """Écrit l'archive signée du brouillon dans `out` ; rend le nombre d'objets.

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
                        path=obj.path,
                        state=cast(State, obj.state),
                        base_blob=obj.base_blob,
                        blob=blob_of(obj.content),
                    )
                )
        payload = _signed_payload(draft.user_id, space.id, branch.id, objects)
        manifest = ArchiveManifest(
            format=ARCHIVE_FORMAT,
            saved_at=at.isoformat(),
            user_id=draft.user_id,
            space=ArchivedSpace(id=space.id, name=space.name, slug=space.slug),
            branch=ArchivedBranch(
                id=branch.id, label=branch.label, slug=branch.slug, git_ref=branch.git_ref
            ),
            base_commit=draft.base_commit,
            revision=draft.revision,
            updated_at=draft.updated_at.isoformat(),
            files_dir=FILES_DIR,
            objects=objects,
            signature=crypto.sign(SIGNATURE_PURPOSE, payload),
        )
        text = json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2)
        archive.writestr(MANIFEST_NAME, text.encode("utf-8"))
    return len(objects)


# --- Lire une archive à restaurer -----------------------------------------------------


def _invalid() -> ApiError:
    return ApiError("draft_archive_invalid", status_code=400)


def _tampered() -> ApiError:
    return ApiError("draft_archive_tampered", status_code=400)


def _too_large() -> ApiError:
    return ApiError("draft_archive_too_large", status_code=413, limit=MAX_UPLOAD_BYTES)


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise _too_large()
    return data


def read_draft_archive(
    source: IO[bytes],
    crypto: CryptoService,
    *,
    user_id: uuid.UUID,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> list[DraftObject]:
    """Les objets d'une archive de brouillon, vérifiée de bout en bout ; sinon
    `ApiError` qui dit pourquoi (illisible, autre branche, autre compte, retouchée,
    trop volumineuse)."""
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
            manifest = ArchiveManifest.model_validate_json(raw)
        except (ValidationError, zipfile.BadZipFile, OSError, ValueError):
            raise _invalid() from None
        if manifest.format != ARCHIVE_FORMAT or manifest.files_dir != FILES_DIR:
            raise _invalid()
        if manifest.space.id != space_id or manifest.branch.id != branch_id:
            raise ApiError(
                "draft_archive_other_branch",
                status_code=409,
                branch=manifest.branch.label,
                space=manifest.space.name,
            )
        if manifest.user_id != user_id:
            raise ApiError("draft_archive_other_user", status_code=403)
        payload = _signed_payload(user_id, space_id, branch_id, manifest.objects)
        if not crypto.verify(SIGNATURE_PURPOSE, payload, manifest.signature):
            raise _tampered()
        return _objects(archive, by_name, manifest.objects)


def _objects(
    archive: zipfile.ZipFile,
    by_name: dict[str, zipfile.ZipInfo],
    archived: list[ArchivedObject],
) -> list[DraftObject]:
    """Les objets du manifeste, chaque fichier contrôlé contre son empreinte. Un
    fichier en trop, manquant ou différent : l'archive a été retouchée."""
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
            if item.blob is not None:
                raise _invalid()
            out.append(DraftObject(item.path, item.base_blob, None))
            continue
        name = f"{FILES_DIR}/{item.path}"
        info = by_name.get(name)
        if info is None or item.blob is None:
            raise _tampered()
        if info.file_size > DRAFT_OBJECT_MAX_BYTES:
            raise ApiError("draft_object_too_large", status_code=413)
        try:
            content = _read(archive, info, DRAFT_OBJECT_MAX_BYTES)
        except (zipfile.BadZipFile, OSError):
            raise _tampered() from None
        if blob_of(content) != item.blob:
            raise _tampered()
        expected.add(name)
        out.append(DraftObject(item.path, item.base_blob, content))
    if set(by_name) - expected:
        raise _tampered()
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


async def restore_draft_archive(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    archived: list[DraftObject],
) -> RestorePlan:
    """Restaure des objets lus par `read_draft_archive` dans le brouillon de la
    personne (`workdir.user_id`) ; une passe de validation est demandée ensuite."""
    user_id = workdir.user_id
    if await db_review_of(conn, user_id, branch_id) is not None:
        raise ApiError("draft_restore_reviewing", status_code=409)
    access = await branch_access(conn, crypto, space_id, branch_id)

    async def plan(
        ctx: ViewContext, before: DraftState, _tx: asyncpg.Connection
    ) -> tuple[RestorePlan, list[DraftObject] | None]:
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
