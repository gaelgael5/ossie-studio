"""Brouillon de la personne connectée sur une branche : résumé, signal « a
changé côté publié » objet par objet, sauvegarde et restauration en archive, et
préparation de la publication (fusion, impacts, journal de validation). La règle
métier vit dans `drafts/preparation.py`, partagée avec la publication et l'agent, et
dans `drafts/archive.py` pour l'archive."""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import IO, Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import SpacesRead, require_capability
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.doc_index.labels import file_labels, labelled_state
from ossie_studio.doc_index.queue import PUBLICATION_PAGE, queue_state, request_pass
from ossie_studio.doc_index.state import DEFAULT_LIMIT, FILTERS, MAX_LIMIT
from ossie_studio.doc_index.store import ViewKey, db_view_summary
from ossie_studio.drafts import preparation
from ossie_studio.drafts.archive import (
    archive_filename,
    read_draft_archive,
    restore_draft_archive,
    write_draft_archive,
)
from ossie_studio.drafts.preparation import changed_upstream
from ossie_studio.drafts.store import (
    COMMIT_MESSAGE_MAX,
    clean_commit_message,
    db_get_draft,
    db_list_object_states,
    db_list_objects,
    db_set_commit_message,
)
from ossie_studio.drafts.validation import blocking
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.service import db_get_space
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
DraftWorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]

__all__ = ["changed_upstream", "router"]


@router.get("")
async def my_draft(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    limits = {"commit_message": COMMIT_MESSAGE_MAX}
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None or draft.space_id != space_id:
        return {
            "count": 0,
            "revision": 0,
            "changed_upstream_count": 0,
            "objects": [],
            "commit_message": "",
            "limits": limits,
        }
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    objects = await db_list_objects(conn, draft.id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        current = await workdir.published_blobs(
            space_id, branch.git_ref, space.repo_url, username, token, [o.path for o in objects]
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    items = [
        {
            "path": o.path,
            "state": o.state,
            "changed_upstream": changed_upstream(o, current.get(o.path)),
        }
        for o in objects
    ]
    return {
        "count": len(items),
        "revision": draft.revision,
        "changed_upstream_count": sum(1 for i in items if i["changed_upstream"]),
        "objects": items,
        "commit_message": draft.commit_message,
        "limits": limits,
    }


@router.get("/labels")
async def get_draft_labels(
    conn: ConnDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Le nom, le genre et le type de chaque fichier du brouillon (page Publier, ticket
    7027bd01), lus dans l'index. À part du résumé du brouillon : l'en-tête le relit à chaque
    page et n'a pas besoin des noms."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None or draft.space_id != space_id:
        return {"labels": {}}
    paths = [path for path, _state in await db_list_object_states(conn, draft.id)]
    labels = await file_labels(conn, ViewKey(space_id, branch_id, workdir.user_id), paths)
    return {"labels": {path: label.payload() for path, label in labels.items()}}


class CommitMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # La borne est vérifiée plus bas, pour un refus nommé et traduit.
    message: str = ""


@router.put("/commit-message")
async def set_commit_message(
    conn: ConnDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CommitMessageBody,
) -> dict[str, object]:
    """Commentaire du commit de la prochaine publication, gardé avec le brouillon : la
    page l'enregistre au fil de la saisie, l'agent le lit et l'écrit (même texte)."""
    message = clean_commit_message(body.message)
    if len(message) > COMMIT_MESSAGE_MAX:
        raise ApiError("invalid_request", status_code=400, fields=["comment_too_long"])
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None or draft.space_id != space_id:
        raise ApiError("draft_empty", status_code=404)
    saved = await db_set_commit_message(conn, workdir.user_id, branch_id, message)
    if saved is None:
        raise ApiError("draft_empty", status_code=404)
    return {"commit_message": saved.commit_message}


# Au-delà, l'archive en cours d'écriture passe de la mémoire à un fichier temporaire.
_ARCHIVE_SPOOL_BYTES = 16 * 1024 * 1024
_ARCHIVE_CHUNK_BYTES = 256 * 1024


def _stream_file(handle: IO[bytes]) -> Iterator[bytes]:
    try:
        while chunk := handle.read(_ARCHIVE_CHUNK_BYTES):
            yield chunk
    finally:
        handle.close()


@router.get("/archive")
async def download_draft_archive(
    request: Request, space_id: uuid.UUID, branch_id: uuid.UUID
) -> StreamingResponse:
    """Sauvegarde de MON brouillon sur la branche, en zip : les fichiers créés ou
    modifiés sous `fichiers/`, et `brouillon.json` (objets et états, suppressions
    comprises). Rien de la branche publiée ; le brouillon n'est pas touché.

    Aucune dépendance sur la connexion de la requête (ticket 32193f83) : FastAPI ne la
    rend qu'une fois la réponse envoyée, et l'envoi d'une grosse archive dure ce que dure
    le client (lent, en pause). Dix téléchargements suspendus vidaient le pool. La
    connexion est prise ici le temps des lectures et de l'écriture du fichier temporaire,
    puis rendue avant le premier octet — même règle que les flux du compagnon (924b77ee).
    La garde `spaces:read` est appelée telle quelle sur cette connexion."""
    async with request.app.state.pool.acquire() as conn:
        user = await require_capability("spaces:read")(request, conn)
        draft = await db_get_draft(conn, user.id, branch_id)
        if draft is None or draft.space_id != space_id:
            raise ApiError("draft_empty", status_code=404)
        branch = await db_get_branch(conn, branch_id)
        space = await db_get_space(conn, space_id)
        if branch is None or branch.space_id != space_id or space is None:
            raise ApiError("branch_not_found", status_code=404)
        at = datetime.now(UTC)
        handle = tempfile.SpooledTemporaryFile(max_size=_ARCHIVE_SPOOL_BYTES)
        try:
            count = await write_draft_archive(conn, draft, space, branch, handle, at=at)
            if count == 0:
                raise ApiError("draft_empty", status_code=404)
            size = handle.tell()
            handle.seek(0)
        except BaseException:
            handle.close()
            raise
    log.info("draft_archive", space_id=str(space_id), branch_id=str(branch_id), objects=count)
    filename = archive_filename(space, branch, at)
    return StreamingResponse(
        _stream_file(handle),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(size),
        },
    )


def _workdir_status(code: str) -> int:
    if code == "worktree_busy":
        return 409
    # Objet refusé par le brouillon (chemin, taille) : la faute est dans l'archive.
    return 400 if code.startswith("draft_") else 502


@router.post("/archive")
async def restore_draft_archive_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    file: UploadFile,
) -> dict[str, object]:
    """Restaure une sauvegarde : ses objets sont redéposés dans MON brouillon, puis
    suivent le circuit ordinaire. Refusée si elle touche un domaine où je n'ai pas le
    droit d'écrire. Pour un même fichier, la version de l'archive
    remplace celle du brouillon ; le reste du brouillon est gardé. Un objet dont la
    base a changé depuis est signalé, à régler dans la fusion."""
    objects = await asyncio.to_thread(read_draft_archive, file.file)
    try:
        result = await restore_draft_archive(
            conn, crypto, workdir, user, space_id, branch_id, objects
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=_workdir_status(exc.code)) from None
    return result.payload()


# --- Fusion ------------------------------------------------------------------


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    # Pointeur JSON → "theirs" | "mine" | {"value": …} ; « "" » = l'objet entier
    # (repli texte).
    resolutions: dict[str, Any] = {}
    # Objet supprimé d'un côté : True = accepter la suppression, False = garder
    # l'objet (version du brouillon, ou version publiée).
    delete: bool | None = None
    # Fenêtre graphique (feature fcf32f4a) : le texte final du milieu, enregistré
    # tel quel une fois vérifié (lisible, sans conflit restant).
    content: str | None = None


@router.get("/merge")
async def get_merge(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    path: str,
) -> dict[str, object]:
    """Les trois versions d'un objet du brouillon et la fusion proposée."""
    _draft, objects, versions = await preparation.merge_context(
        conn, crypto, workdir, space_id, branch_id
    )
    return preparation.merge_detail(preparation.find_object(objects, path), versions[path])


@router.post("/merge")
async def post_merge(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: MergeBody,
) -> dict[str, object]:
    """Enregistre la version réconciliée dans le brouillon ; sa base devient la
    version publiée actuelle (l'objet n'est plus en conflit)."""
    draft, merged = await preparation.resolve_merge(
        conn,
        crypto,
        workdir,
        space_id,
        branch_id,
        body.path,
        body.resolutions,
        body.delete,
        content=body.content,
    )
    log.info("draft_object_merged", draft_id=str(draft.id), kind=merged.kind)
    return {"path": body.path, "merged": True}


@router.post("/automerge")
async def post_automerge(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Fusionne d'office tout objet changé côté publié sans conflit ; rend les
    chemins fusionnés et ceux qui demandent l'utilisateur."""
    return dict(await preparation.auto_merge_locked(conn, crypto, workdir, space_id, branch_id))


# --- Impacts -----------------------------------------------------------------


class VerifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str


@router.get("/impacts")
async def get_impacts(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    _draft, _objects, impacts = await preparation.draft_impacts(
        conn, crypto, workdir, space_id, branch_id
    )
    return {
        "impacts": [i.payload() for i in impacts],
        "pending": sum(1 for i in impacts if not i.verified),
    }


@router.post("/impacts/verify")
async def verify_impact(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: VerifyBody,
) -> dict[str, object]:
    """« Vérifié, rien à corriger » : vaut tant que les objets lus ne changent
    plus ; part dans le message du commit."""
    await preparation.verify_impact(conn, crypto, workdir, space_id, branch_id, body.path)
    return {"path": body.path, "verified": True}


# --- Journal de validation -----------------------------------------------------


@router.get("/validation")
async def get_validation(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Le journal de validation de la branche vue par la personne, lu dans l'index
    après une passe à jour sur sa vue (la page de publication la demande, enabler
    6b171b74). Règle d'or (ticket d7139b17) : toute erreur bloque."""
    _draft, log_entries = await preparation.draft_validation(
        conn, crypto, workdir, request.app.state.validation, space_id, branch_id
    )
    return {
        "entries": [e.payload() for e in log_entries],
        "blocking": len(blocking(log_entries)),
    }


@router.get("/validation/state")
async def get_validation_state(
    conn: ConnDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    filter_name: Annotated[str, Query(alias="filter")] = "problems",
    q: str = "",
    limit: Annotated[int, Query(ge=0, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """L'état de validation de la vue de la personne, lu dans l'index sans attendre de
    passe (page de publication, ticket 48618517) : comptes par filtre, comparaison
    disque / index, dernière passe, place dans la file, et les fichiers du filtre
    choisi (au plus `limit`) avec leurs problèmes et leur libellé (ticket 7027bd01)."""
    if filter_name not in FILTERS:
        raise ApiError("invalid_request", status_code=400, fields=["filter"])
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    state = await preparation.draft_state(conn, workdir.user_id, space_id, branch_id)
    return await labelled_state(conn, state, filter_name, q.strip(), limit)


@router.post("/validation/passes")
async def request_validation_pass(
    conn: ConnDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Demande une passe de validation de la vue de la personne, sans l'attendre :
    l'ouverture de la page de publication (ticket 48618517). Une demande déjà en
    attente pour la vue n'est pas doublée."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    queued = await request_pass(
        conn, ViewKey(space_id, branch_id, workdir.user_id), PUBLICATION_PAGE
    )
    return {"queued": queued}


@router.get("/validation/file")
async def get_validation_queue(
    conn: ConnDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """L'état de la file de validation (enabler 6b171b74) : la passe en cours (quelle
    vue, combien de fichiers faits sur combien), le nombre de demandes en attente, la
    position du brouillon de la personne et de la branche publiée, et l'état de
    validation de ces deux vues dans l'index."""
    draft = ViewKey(space_id, branch_id, workdir.user_id)
    published = draft.published
    state = await queue_state(conn)
    out = state.payload({"draft": draft, "published": published})
    for name, key in (("draft", draft), ("published", published)):
        summary = await db_view_summary(conn, key)
        view = out[name]
        assert isinstance(view, dict)
        view["index"] = summary.payload() if summary else None
    return out
