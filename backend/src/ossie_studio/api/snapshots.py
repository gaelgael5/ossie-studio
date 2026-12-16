"""Exposer un diagramme sur un site tiers : clichés cadrés et liens par GUID (epic
be2785a7, ticket 713ea657).

Trois routeurs :

- `router`, sous la branche d'un espace : la liste des clichés d'un document (ce que
  l'écran du cadre doit savoir), la création d'un cliché, son recadrage et sa suppression
  (ticket 9ad67d49). Créer, recadrer et supprimer demandent le droit à part « Diagrammes :
  exposer » (`diagrammes:expose`, sur le modèle de « Contrats : diffuser ») en plus de
  celui de lire le document, et celui d'écrire le fichier qui tient le pointeur (diagramme
  de datasets : `curation:write`, ticket d3278ec4 ; modèle, séquence, processus et décision :
  `cartographie:write`, ticket 61baa446) ; la liste ne demande que la lecture. L'image d'un
  cliché s'y
  relit aussi, avec un compte (aperçu, sans toucher à la date du dernier chargement).
- `draft_router`, sous le brouillon (ticket 417b9411) : les clichés que la publication du
  brouillon demande de resynchroniser, et le dépôt d'une image recalculée, qui attend la
  fusion (`snapshots.sync`).
- `public_router`, sans compte : `/public/cliches/<guid>.<format>` rend l'image telle
  quelle, avec le bon type, et note la date du dernier chargement sans retarder la
  réponse. Un GUID inconnu ou une image absente : 404 nu, qui ne dit rien.

Le cliché montre la version **publiée** du document sur la branche : un lecteur extérieur ne
voit jamais l'image d'une version non fusionnée (epic). L'écran calcule l'image depuis cette
version et envoie l'empreinte qu'il a lue ; le serveur la recalcule et refuse l'image si le
document a changé entre-temps. L'image est rendue dans le navigateur, depuis le composant du
diagramme : le serveur ne dessine rien, mais ne fait pas confiance à ce qu'il reçoit
(`snapshots.image`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from collections.abc import Callable
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Form, Query, Request, Response, UploadFile

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CurrentUser, SpacesRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.authz.kind_rights import UPDATE, KindRights, diagram_kind
from ossie_studio.cartographie.diagram import parse_diagram
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.deps import ConnDep
from ossie_studio.domains.documents import DomainError
from ossie_studio.errors import ERROR_CODES, ApiError
from ossie_studio.models import User
from ossie_studio.profiles.kind_guard import kind_refusal
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.snapshots.frame import IMAGE_SCALE, Frame, FrameError, settings_payload
from ossie_studio.snapshots.genres import FINGERPRINT_VERSION, Genre, fingerprint, genre_of
from ossie_studio.snapshots.image import (
    CONTENT_TYPES,
    FORMATS,
    PNG_MAX_BYTES,
    SVG,
    SVG_MAX_BYTES,
    ImageRefused,
    ImageTooLarge,
    check_image,
)
from ossie_studio.snapshots.pointers import add_pointer, read_pointers, remove_pointer
from ossie_studio.snapshots.store import (
    Snapshot,
    SnapshotStore,
    audit_id,
    is_fingerprint,
    new_snapshot_id,
    now_iso,
)
from ossie_studio.snapshots.sync import STALE, SYNCED, SyncItem, current_key, draft_sync
from ossie_studio.spaces.workdir import WorkdirError

PUBLIC_PREFIX = "/public/cliches"
EXPOSE = "diagrammes:expose"
AUDIT_TYPE = "diagram_snapshot"
_VIEW_MAX = 200

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cliches")
draft_router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft/cliches")
public_router = APIRouter(prefix=PUBLIC_PREFIX)
# Qui publie ou relit resynchronise : le recalcul ne crée pas d'exposition nouvelle, il
# reprend celle qui existe avec ses paramètres (ticket 417b9411).
_RESYNC = frozenset({"spaces:publish", "spaces:pr_merge"})


def public_path(snapshot: Snapshot) -> str:
    """L'adresse du lien, sans l'origine (l'écran la préfixe, comme pour un contrat)."""
    return f"{PUBLIC_PREFIX}/{snapshot.id}.{snapshot.format}"


def snapshot_store(request: Request) -> SnapshotStore:
    store: SnapshotStore = request.app.state.snapshots
    return store


# --- Garde et lecture du document --------------------------------------------------------


def _genre(slug: str, key: str) -> tuple[Genre, str]:
    """Le genre et la clé sous laquelle ses clichés sont rangés : une séquence arrive de
    l'écran en majuscules ou en minuscules, la publication la retrouve en majuscules
    (ticket f67dbc4b). 404 pour un genre inconnu ou une clé invalide."""
    genre = genre_of(slug)
    if genre is None or not genre.valid_key(key):
        raise ApiError("not_found", status_code=404)
    return genre, genre.canonical(key)


async def _capabilities(conn: ConnDep, user: User, space_id: uuid.UUID, genre: Genre) -> set[str]:
    """Les capacités de la personne dans l'espace ; 403 sans le droit de lire le document."""
    held = await load_capabilities(conn, user, space_id)
    if genre.read_capability not in held:
        raise ApiError("forbidden", status_code=403)
    return held


def _diagram_allows(kind: Genre, rights: KindRights) -> bool:
    """Le droit par genre « modifier » sur le type du diagramme (ticket 7c2b2a5e) : le
    pointeur écrit dans le brouillon modifie le diagramme. Sans réglage par type, le repli
    du genre est la capacité `write_capability` déjà exigée : rien ne change."""
    return kind.diagram_type is None or rights.allows(diagram_kind(kind.diagram_type), UPDATE)


def _may_expose(kind: Genre, held: set[str], rights: KindRights) -> bool:
    """Prendre, recadrer ou supprimer un cliché : le droit d'exposer, celui d'écrire le
    fichier de son pointeur quand le genre en demande un (ticket d3278ec4), et le droit
    par genre de modifier le diagramme (ticket 7c2b2a5e). Le même calcul rend `can_expose`
    à l'écran : il ne propose jamais un geste que le serveur refuserait. Les capacités
    restent exigées en plus du droit par genre (pas à la place) : un réglage par type
    qui donnerait « modifier » ne dispense ni d'« exposer » ni de l'écriture du fichier."""
    return (
        EXPOSE in held
        and (kind.write_capability is None or kind.write_capability in held)
        and _diagram_allows(kind, rights)
    )


def _require_expose(kind: Genre, held: set[str], rights: KindRights) -> None:
    if _may_expose(kind, held, rights):
        return
    if EXPOSE in held and kind.diagram_type is not None and not _diagram_allows(kind, rights):
        # Refus nommé (`kind_forbidden`) quand c'est le réglage du type qui manque.
        raise kind_refusal(rights, diagram_kind(kind.diagram_type), UPDATE)
    raise ApiError("forbidden", status_code=403)


async def _read(target: CartographieTarget, fn: Callable[[Path], Any], *, published: bool) -> Any:
    try:
        return await target.read(fn, published=published)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write_pointers(
    target: CartographieTarget, intent: str, fn: Callable[[Path], None]
) -> str | None:
    """Écrit les pointeurs dans le brouillon ; rend sa révision. Le fichier de mise en page
    d'un diagramme de datasets écrit à la main invalide (ticket 91a40b5e) est refusé
    comme par ses écrans, sans rien écrire."""
    try:
        _none, revision = await target.write(intent, fn)
    except DomainError as exc:
        code = exc.code if exc.code in ERROR_CODES else "domain_invalid"
        raise ApiError(code, status_code=400, detail=exc.detail) from None
    return revision


def _pointed(root: Path, kind: Genre, snapshot: Snapshot) -> bool:
    """Le GUID est-il dans le fichier de pointeurs de son document (renommé compris) ?"""
    home = current_key(root, kind, snapshot)
    return snapshot.id in read_pointers(root, kind.pointers(home))


def _view_names(root: Path, kind: Genre, key: str) -> dict[str, str]:
    """Les noms des vues du document sous `root` (ticket f77ca91b) : la liste montre une
    vue par son nom plutôt que par sa clé. Une vue sans nom n'y est pas ; un document sans
    vues, absent ou illisible n'en donne aucun (l'écran montre alors la clé)."""
    if not kind.has_views:
        return {}
    rel = kind.document(key)
    path = root / rel
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        diagram = parse_diagram(path.read_text(encoding="utf-8"), rel)
    except (CartographieError, OSError, UnicodeDecodeError):
        return {}
    return {view.id: view.name for view in diagram.views if view.name}


def _item(
    store: SnapshotStore, snapshot: Snapshot, pointed: bool, names: dict[str, str] | None = None
) -> dict[str, Any]:
    return {
        "id": snapshot.id,
        "state": "ok",
        "path": public_path(snapshot),
        "format": snapshot.format,
        "view": snapshot.view,
        # Le nom de la vue dans la version publiée ; None si elle n'en a pas ou n'y est plus.
        "view_name": (names or {}).get(snapshot.view) if snapshot.view else None,
        "frame": snapshot.frame.as_dict(),
        "created_at": snapshot.created_at,
        "computed_at": snapshot.computed_at,
        "last_loaded_at": store.last_loaded(snapshot.id),
        "pointed": pointed,
    }


# --- Liste et création -------------------------------------------------------------------


@router.get("")
async def list_snapshots(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    genre: Annotated[str, Query()],
    key: Annotated[str, Query(alias="cle")],
) -> dict[str, object]:
    """Les clichés d'un document et ce que l'écran du cadre doit savoir : l'empreinte de
    la version publiée (celle que montrera le cliché), si le brouillon la modifie, le droit
    d'exposer, les tailles du cadre. Un pointeur sans entrée d'index est rendu « lost » ;
    une entrée sans pointeur (pointeur pas encore publié, ou brouillon abandonné) reste
    listée."""
    kind, key = _genre(genre, key)
    held = await _capabilities(conn, user, space_id, kind)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    published: str | None
    names: dict[str, str]
    published, names = await _read(
        target,
        lambda root: (fingerprint(root, kind, key), _view_names(root, kind, key)),
        published=True,
    )

    def merged(root: Path) -> tuple[str | None, list[str]]:
        return fingerprint(root, kind, key), read_pointers(root, kind.pointers(key))

    draft, pointers = await _read(target, merged, published=False)
    store = snapshot_store(request)
    found = await asyncio.to_thread(
        store.for_document, str(space_id), str(branch_id), kind.slug, key
    )
    known = {s.id for s in found}
    items = [_item(store, s, s.id in pointers, names) for s in found]
    for i in pointers:
        if i in known:
            continue
        # Un document renommé (ticket 91a40b5e) : son pointeur l'a suivi, l'index prendra
        # la nouvelle clé à la fusion. C'est le même cliché, pas un pointeur perdu.
        moved = await asyncio.to_thread(store.get, i) if kind.relocate is not None else None
        same = moved is not None and (moved.space_id, moved.branch_id, moved.genre) == (
            str(space_id),
            str(branch_id),
            kind.slug,
        )
        if moved is not None and same:
            items.append(_item(store, moved, True, names))
        else:
            items.append({"id": i, "state": "lost", "pointed": True})
    return {
        "genre": kind.slug,
        "key": key,
        "published": published is not None,
        "fingerprint": published,
        "draft_changed": draft != published,
        "can_expose": _may_expose(kind, held, await load_kind_rights(conn, user, space_id)),
        "frame": settings_payload(),
        "formats": list(FORMATS),
        "items": items,
    }


def _frame(raw: str) -> Frame:
    try:
        return Frame.from_dict(json.loads(raw))
    except (ValueError, FrameError) as exc:
        reason = str(exc) if isinstance(exc, FrameError) else "frame"
        raise ApiError(
            "invalid_request", status_code=422, problems=[{"field": "cadre", "type": reason}]
        ) from None


def _view(kind: Genre, view: str) -> str | None:
    if (kind.has_views and not view.strip()) or len(view) > _VIEW_MAX:
        raise ApiError(
            "invalid_request", status_code=422, problems=[{"field": "vue", "type": "missing"}]
        )
    return (view.strip() or None) if kind.has_views else None


async def _image(upload: UploadFile, fmt: str, frame: Frame) -> bytes:
    limit = SVG_MAX_BYTES if fmt == SVG else PNG_MAX_BYTES
    data = await upload.read(limit + 1)
    try:
        if len(data) > limit:
            raise ImageTooLarge(limit)
        check_image(data, fmt, frame.image_size)
    except ImageTooLarge as exc:
        raise ApiError("snapshot_image_too_large", status_code=413, limit=exc.limit) from None
    except ImageRefused as exc:
        raise ApiError("snapshot_image_invalid", status_code=422, reason=exc.reason) from None
    return data


@router.post("", status_code=201)
async def create_snapshot(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    genre: Annotated[str, Form()],
    key: Annotated[str, Form(alias="cle")],
    fmt: Annotated[str, Form(alias="format")],
    frame_raw: Annotated[str, Form(alias="cadre")],
    expected: Annotated[str, Form(alias="empreinte")],
    image: UploadFile,
    view: Annotated[str, Form(alias="vue")] = "",
) -> dict[str, object]:
    """Prend un cliché : l'image de la zone cadrée, calculée par l'écran depuis la version
    publiée du document. Elle est contrôlée, rangée sur le volume des clichés avec son
    entrée d'index, et son GUID est ajouté au `<document>.extend.yaml` dans le brouillon
    de la personne. Rend le cliché et l'adresse de son lien."""
    kind, key = _genre(genre, key)
    held = await _capabilities(conn, user, space_id, kind)
    _require_expose(kind, held, await load_kind_rights(conn, user, space_id))
    if fmt not in FORMATS:
        raise ApiError(
            "invalid_request", status_code=422, problems=[{"field": "format", "type": "enum"}]
        )
    shown = _view(kind, view)
    frame = _frame(frame_raw)
    data = await _image(image, fmt, frame)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    current: str | None = await _read(
        target, lambda root: fingerprint(root, kind, key), published=True
    )
    if current is None:
        raise ApiError("snapshot_document_unpublished", status_code=409, genre=genre, key=key)
    if current != expected:
        raise ApiError("snapshot_document_changed", status_code=409, genre=genre, key=key)
    stamp = now_iso()
    snapshot = Snapshot(
        id=new_snapshot_id(),
        space_id=str(space_id),
        branch_id=str(branch_id),
        genre=kind.slug,
        key=key,
        document=kind.document(key),
        view=shown,
        format=fmt,
        frame=frame,
        fingerprint=current,
        created_at=stamp,
        created_by=str(user.id),
        computed_at=stamp,
    )
    store = snapshot_store(request)
    await asyncio.to_thread(store.save, snapshot, data)
    try:
        revision = await _write_pointers(
            target,
            f"expose le diagramme {snapshot.document}",
            lambda root: add_pointer(root, kind.pointers(key), snapshot.id, kind.write_pointers),
        )
    except BaseException:
        # Le pointeur n'a pas pu être écrit : rien ne reste du cliché.
        await asyncio.to_thread(store.delete, snapshot.id)
        raise
    async with audited(
        conn, user, CREATED, AUDIT_TYPE, audit_id(snapshot.id), label=snapshot.document,
        detail={"genre": kind.slug, "key": key, "format": fmt},
    ):  # fmt: skip
        pass
    return {**_item(store, snapshot, True), "revision": revision}


# --- Un cliché de la branche, avec un compte ---------------------------------------------


async def _snapshot_of(
    request: Request, conn: ConnDep, user: User, space_id: uuid.UUID, branch_id: uuid.UUID,
    snapshot_id: str,
) -> tuple[Snapshot, Genre, set[str]]:  # fmt: skip
    """Le cliché de cette branche (404 s'il est d'ailleurs ou inconnu) et les capacités de
    la personne ; 403 sans le droit de lire son document."""
    snapshot = await asyncio.to_thread(snapshot_store(request).get, snapshot_id)
    if snapshot is None or (snapshot.space_id, snapshot.branch_id) != (
        str(space_id),
        str(branch_id),
    ):
        raise ApiError("not_found", status_code=404)
    kind = genre_of(snapshot.genre)
    if kind is None:
        raise ApiError("not_found", status_code=404)
    return snapshot, kind, await _capabilities(conn, user, space_id, kind)


# L'aperçu, sur l'origine d'Ossie : mêmes protections que le lien public, jamais gardé
# par un cache partagé.
_PREVIEW_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; sandbox"
    ),
    "Cache-Control": "private, no-cache",
}


@router.get("/{snapshot_id}/image")
async def snapshot_image(
    request: Request,
    conn: ConnDep,
    user: CurrentUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    snapshot_id: str,
    fp: Annotated[str | None, Query(alias="empreinte")] = None,
) -> Response:
    """L'image exposée d'un cliché, ou celle recalculée pour le contenu `empreinte` qui
    attend la fusion (ticket 417b9411). Ne note pas de chargement : ce n'est pas un lecteur
    du site tiers."""
    snapshot, _kind, _held = await _snapshot_of(
        request, conn, user, space_id, branch_id, snapshot_id
    )
    store = snapshot_store(request)
    if fp is None:
        data = await asyncio.to_thread(store.read_image, snapshot)
    else:
        data = await asyncio.to_thread(store.read_pending, snapshot, fp)
    if data is None:
        raise ApiError("not_found", status_code=404)
    return Response(
        content=data, media_type=CONTENT_TYPES[snapshot.format], headers=_PREVIEW_HEADERS
    )


# --- Gérer un cliché : recadrer, supprimer (ticket 9ad67d49) -----------------------------


@router.put("/{snapshot_id}")
async def reframe_snapshot(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    snapshot_id: str,
    frame_raw: Annotated[str, Form(alias="cadre")],
    expected: Annotated[str, Form(alias="empreinte")],
    image: UploadFile,
    view: Annotated[str, Form(alias="vue")] = "",
) -> dict[str, object]:
    """Recadre un cliché : nouveau cadre (et vue), même GUID, même lien, donc même format.
    L'image se recalcule dans l'écran sur la version publiée, comme à la prise. Une image
    recalculée pour une publication en cours (ticket 417b9411) l'a été avec l'ancien cadre :
    elle est retirée, et la publication redemande le recalcul avec le nouveau."""
    snapshot, kind, held = await _snapshot_of(request, conn, user, space_id, branch_id, snapshot_id)
    _require_expose(kind, held, await load_kind_rights(conn, user, space_id))
    shown = _view(kind, view)
    frame = _frame(frame_raw)
    data = await _image(image, snapshot.format, frame)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    current: str | None = await _read(
        target, lambda root: fingerprint(root, kind, snapshot.key), published=True
    )
    if current is None:
        raise ApiError(
            "snapshot_document_unpublished", status_code=409, genre=snapshot.genre, key=snapshot.key
        )
    if current != expected:
        raise ApiError(
            "snapshot_document_changed", status_code=409, genre=snapshot.genre, key=snapshot.key
        )
    updated = snapshot.recomputed(frame, current, shown)
    store = snapshot_store(request)
    await asyncio.to_thread(store.save, updated, data)
    await asyncio.to_thread(store.drop_pending, snapshot.id)
    async with audited(
        conn, user, UPDATED, AUDIT_TYPE, audit_id(snapshot.id), label=snapshot.document,
        detail={"genre": kind.slug, "key": snapshot.key, "format": snapshot.format},
    ):  # fmt: skip
        pass
    pointed: bool = await _read(
        target, lambda root: _pointed(root, kind, snapshot), published=False
    )
    return _item(store, updated, pointed)


@router.delete("/{snapshot_id}")
async def delete_snapshot(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CurrentUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    snapshot_id: str,
    genre: Annotated[str | None, Query()] = None,
    key: Annotated[str | None, Query(alias="cle")] = None,
) -> dict[str, object]:
    """Supprime un cliché : le pointeur quitte le `<document>.extend.yaml` dans le brouillon
    de la personne, puis l'entrée d'index et l'image quittent le volume ; le lien rend 404
    dès la réponse, sur tous les sites qui l'affichent. Le pointeur d'abord : si son
    écriture échoue, rien n'a changé. Un pointeur sans entrée d'index (index perdu) se
    supprime de même ; `genre` et `cle` disent alors dans quel document il est."""
    store = snapshot_store(request)
    snapshot = await asyncio.to_thread(store.get, snapshot_id)
    if snapshot is not None:
        found = genre_of(snapshot.genre)
        same_place = (snapshot.space_id, snapshot.branch_id) == (str(space_id), str(branch_id))
        place = (genre, found.canonical(key or "")) if found is not None else None
        # Un document renommé (ticket 91a40b5e) : l'écran le demande sous sa nouvelle clé
        # tant que l'index garde l'ancienne ; le fichier qui tient le pointeur le dit.
        followed = found is not None and found.relocate is not None and genre == snapshot.genre
        asked = genre is None or place == (snapshot.genre, snapshot.key) or followed
        if found is None or not same_place or not asked:
            raise ApiError("not_found", status_code=404)
        kind, doc_key = found, snapshot.key
    elif genre is None or key is None:
        raise ApiError("not_found", status_code=404)
    else:
        kind, doc_key = _genre(genre, key)
    held = await _capabilities(conn, user, space_id, kind)
    _require_expose(kind, held, await load_kind_rights(conn, user, space_id))
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    if snapshot is not None and kind.relocate is not None:
        found_snapshot = snapshot
        doc_key = await _read(
            target, lambda root: current_key(root, kind, found_snapshot), published=False
        )
    rel = kind.pointers(doc_key)
    if snapshot is None:
        pointers: list[str] = await _read(
            target, lambda root: read_pointers(root, rel), published=False
        )
        if snapshot_id not in pointers:
            raise ApiError("not_found", status_code=404)
    document = kind.document(doc_key)
    revision = await _write_pointers(
        target,
        f"retire un cliché du diagramme {document}",
        lambda root: remove_pointer(root, rel, snapshot_id, kind.write_pointers),
    )
    await asyncio.to_thread(store.delete, snapshot_id)
    async with audited(
        conn, user, DELETED, AUDIT_TYPE, audit_id(snapshot_id), label=document,
        detail={"genre": kind.slug, "key": doc_key},
    ):  # fmt: skip
        pass
    return {"id": snapshot_id, "deleted": True, "revision": revision}


# --- Resynchroniser à la publication (ticket 417b9411) -----------------------------------


def _sync_item(item: SyncItem) -> dict[str, Any]:
    snapshot = item.snapshot
    return {
        "id": snapshot.id,
        "state": item.state,
        "genre": snapshot.genre,
        # La clé du document qui va être publié : celle d'un document renommé (91a40b5e).
        "key": item.key,
        "document": snapshot.document,
        "view": snapshot.view,
        "format": snapshot.format,
        "frame": snapshot.frame.as_dict(),
        "path": public_path(snapshot),
        "computed_at": snapshot.computed_at,
        "fingerprint": item.fingerprint,
    }


@draft_router.get("")
async def draft_snapshots(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les clichés que la publication du brouillon concerne : à resynchroniser (elle est
    bloquée), resynchronisés (l'image attend la fusion), ou dont le lien va disparaître
    (document supprimé). Un cliché à jour n'y figure pas."""
    items = await draft_sync(conn, crypto, workdir, snapshot_store(request), space_id, branch_id)
    held = await load_capabilities(conn, user, space_id)
    readable = [
        i
        for i in items
        if (kind := genre_of(i.snapshot.genre)) is not None and kind.read_capability in held
    ]
    return {
        "items": [_sync_item(i) for i in readable],
        "stale": sum(1 for i in readable if i.state == STALE),
        "scale": IMAGE_SCALE,
    }


@draft_router.post("/{snapshot_id}/resync")
async def resync_snapshot(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    snapshot_id: str,
    expected: Annotated[str, Form(alias="empreinte")],
    image: UploadFile,
) -> dict[str, object]:
    """Dépose l'image d'un cliché recalculée par l'écran, avec les paramètres de l'index,
    sur le contenu qui va être publié (`empreinte`, relue ici dans le brouillon). Elle
    attend la fusion : le lien sert l'image d'avant jusque-là."""
    snapshot, kind, held = await _snapshot_of(request, conn, user, space_id, branch_id, snapshot_id)
    if not _RESYNC & held:
        raise ApiError("forbidden", status_code=403)
    if not is_fingerprint(expected):
        raise ApiError(
            "invalid_request", status_code=422, problems=[{"field": "empreinte", "type": "format"}]
        )
    target = await cartographie_target(conn, crypto, workdir.merged(), space_id, branch_id, user)

    # Sous la clé du document qui va être publié : un document renommé garde ses clichés
    # (ticket 91a40b5e). L'image exposée se compare avec le calcul qui a fait son empreinte
    # (un cliché pris avant 88dbc03a, décision de Gael du 11 décembre 2026).
    def prints(root: Path) -> tuple[str | None, str | None]:
        home = current_key(root, kind, snapshot)
        current = fingerprint(root, kind, home)
        if snapshot.fingerprint_version == FINGERPRINT_VERSION:
            return current, current
        return current, fingerprint(root, kind, home, snapshot.fingerprint_version)

    current, exposed = await _read(target, prints, published=False)
    if current != expected:
        raise ApiError(
            "snapshot_document_changed", status_code=409, genre=snapshot.genre, key=snapshot.key
        )
    if exposed == snapshot.fingerprint:
        # Le contenu à publier est celui de l'image exposée : rien à recalculer.
        return {"id": snapshot.id, "state": "ok", "fingerprint": current}
    data = await _image(image, snapshot.format, snapshot.frame)
    await asyncio.to_thread(snapshot_store(request).save_pending, snapshot, current, data)
    return {"id": snapshot.id, "state": SYNCED, "fingerprint": current}


# --- Lien public, sans compte ------------------------------------------------------------

_NAME = re.compile(
    r"(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})"
    r"(?:\.(?P<ext>png|svg))?"
)
# Ce que le lien dit au navigateur. Une image ouverte directement dans un onglet ne peut
# rien exécuter ni charger sur l'origine d'Ossie (`sandbox`, aucune source hors des données
# embarquées) ; le type n'est jamais deviné ; l'image se revalide à chaque affichage
# (`no-cache` avec ETag et Last-Modified) pour qu'un recadrage se voie aussitôt ; elle peut
# être affichée par un autre site (`<img>` d'une page Confluence) ; jamais indexée.
_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; sandbox"
    ),
    "Cache-Control": "no-cache",
    "Cross-Origin-Resource-Policy": "cross-origin",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}
_NOT_FOUND_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
}


def _not_found() -> Response:
    return Response(status_code=404, headers=_NOT_FOUND_HEADERS)


def _not_modified(request: Request, etag: str, mtime: float) -> bool:
    match = request.headers.get("if-none-match")
    if match is not None:
        tags = {t.strip() for t in match.split(",")}
        return "*" in tags or etag in tags or f"W/{etag}" in tags
    since = request.headers.get("if-modified-since")
    if since is None:
        return False
    try:
        return int(mtime) <= int(parsedate_to_datetime(since).timestamp())
    except (TypeError, ValueError):
        return False


@public_router.api_route("/{name}", methods=["GET", "HEAD"])
async def public_snapshot(request: Request, name: str, background: BackgroundTasks) -> Response:
    """L'image d'un cliché, telle quelle. Le GUID est la seule clé : il ne dit rien de
    l'espace, du document ni de la personne."""
    found = _NAME.fullmatch(name)
    if found is None:
        return _not_found()
    store = snapshot_store(request)
    snapshot = await asyncio.to_thread(store.get, found["id"])
    if snapshot is None or found["ext"] not in (None, snapshot.format):
        return _not_found()
    data = await asyncio.to_thread(store.read_image, snapshot)
    mtime = store.image_mtime(snapshot)
    if data is None or mtime is None:
        return _not_found()
    etag = f'"{hashlib.sha256(data).hexdigest()}"'
    headers = {**_HEADERS, "ETag": etag, "Last-Modified": formatdate(mtime, usegmt=True)}
    if request.method == "GET":
        # Après l'envoi de la réponse : le chargement ne la retarde pas.
        background.add_task(store.touch_loaded, snapshot.id)
    if _not_modified(request, etag, mtime):
        return Response(status_code=304, headers=headers)
    media_type = CONTENT_TYPES[snapshot.format]
    if request.method == "HEAD":
        return Response(
            status_code=200,
            media_type=media_type,
            headers={**headers, "Content-Length": str(len(data))},
        )
    return Response(content=data, media_type=media_type, headers=headers)
