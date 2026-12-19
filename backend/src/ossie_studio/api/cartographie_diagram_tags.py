"""Tags gouvernés d'un modèle ArchiMate et d'une séquence (epic 6f1f8d13, ticket ee5256c9),
d'un processus BPMN et d'une décision DMN (ticket 7658c23f) :
lire et remplacer, depuis la fenêtre « Propriétés » du diagramme. Mêmes formes que la route
des tags d'un objet (`cartographie_object_tags`). Droits : lire avec `cartographie:read`,
poser ou retirer avec « modifier » sur le genre du diagramme (comme l'enregistrer)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieAccess, CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.authz.diagram_types import ARCHIMATE, BPMN, DMN, SEQUENCE
from ossie_studio.authz.kind_rights import UPDATE, diagram_kind
from ossie_studio.cartographie.diagram_tags import (
    file_decision_tags,
    file_model_tags,
    file_process_tags,
    file_save_decision_tags,
    file_save_model_tags,
    file_save_process_tags,
    file_save_sequence_tags,
    file_sequence_tags,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.kind_guard import require_kind
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")

# Bien au-delà d'un usage réel : borne une requête mal formée (même borne que les objets).
MAX_TAGS = 200


class DiagramTagsBody(BaseModel):
    """Les tags du diagramme, liste entière (vide : tous retirés)."""

    model_config = ConfigDict(extra="forbid")
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS)


async def _read(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(fn)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        saved, revision = await target.write(intent, fn)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**saved, "revision": revision}


@router.get("/modeles/{slug}/tags")
async def get_model_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, Any]:
    """Les tags posés sur le modèle (chacun `known`) et le vocabulaire."""
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root: file_model_tags(root, slug),
    )  # fmt: skip


@router.put("/modeles/{slug}/tags")
async def save_model_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: DiagramTagsBody,
) -> dict[str, Any]:
    """Remplace les tags du modèle dans le brouillon (refus nommé d'un tag inconnu)."""
    await require_kind(conn, user, space_id, diagram_kind(ARCHIMATE), UPDATE)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"tags du modèle {slug}",
        lambda root: file_save_model_tags(root, slug, body.tags),
    )  # fmt: skip


@router.get("/sequences/{key}/tags")
async def get_sequence_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, Any]:
    """Les tags posés sur la séquence (chacun `known`) et le vocabulaire."""
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root: file_sequence_tags(root, key),
    )  # fmt: skip


@router.put("/sequences/{key}/tags")
async def save_sequence_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DiagramTagsBody,
) -> dict[str, Any]:
    """Remplace les tags de la séquence dans le brouillon (refus nommé d'un tag inconnu)."""
    await require_kind(conn, user, space_id, diagram_kind(SEQUENCE), UPDATE)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"tags de la séquence {key}",
        lambda root: file_save_sequence_tags(root, key, body.tags),
    )  # fmt: skip


@router.get("/processus/{key}/tags")
async def get_process_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, Any]:
    """Les tags posés sur le processus BPMN (chacun `known`) et le vocabulaire."""
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root: file_process_tags(root, key),
    )  # fmt: skip


@router.put("/processus/{key}/tags")
async def save_process_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DiagramTagsBody,
) -> dict[str, Any]:
    """Remplace les tags du processus dans le brouillon (refus nommé d'un tag inconnu)."""
    await require_kind(conn, user, space_id, diagram_kind(BPMN), UPDATE)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"tags du processus {key}",
        lambda root: file_save_process_tags(root, key, body.tags),
    )  # fmt: skip


@router.get("/decisions/{key}/tags")
async def get_decision_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, Any]:
    """Les tags posés sur la décision DMN (chacun `known`) et le vocabulaire."""
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root: file_decision_tags(root, key),
    )  # fmt: skip


@router.put("/decisions/{key}/tags")
async def save_decision_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DiagramTagsBody,
) -> dict[str, Any]:
    """Remplace les tags de la décision dans le brouillon (refus nommé d'un tag inconnu)."""
    await require_kind(conn, user, space_id, diagram_kind(DMN), UPDATE)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"tags de la décision {key}",
        lambda root: file_save_decision_tags(root, key, body.tags),
    )  # fmt: skip
