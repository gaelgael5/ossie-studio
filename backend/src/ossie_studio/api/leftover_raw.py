"""Raw resté dans le dépôt de travail (ticket 1e5b3664, epic « Raw hors du dépôt de
travail ») : l'avis de la page Publier et son geste « Retirer sources/*/raw/ du dépôt ».

Lire demande `sources:read` ; retirer, `sources:declare`, le droit qui ajoute ou supprime
des dossiers de sources dans le brouillon (comme les assets orphelins d'une source
supprimée). La règle vit dans `sources/leftover_raw.py`."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import SourcesDeclare, SourcesRead
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.sources.leftover_raw import list_leftover_raw, remove_leftover_raw
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
DraftWorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]


async def _branch_slug(conn: ConnDep, space_id: uuid.UUID, branch_id: uuid.UUID) -> str:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    return branch.git_ref


def _workdir_error(exc: WorkdirError) -> ApiError:
    return ApiError(exc.code, status_code=404 if exc.code == "branch_not_found" else 502)


@router.get("/leftover-raw")
async def get_leftover_raw(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SourcesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les sources dont la vue de la personne garde des fichiers sous `raw/`, avec leur
    nombre, et le total (0 : pas d'avis)."""
    slug = await _branch_slug(conn, space_id, branch_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        found = await list_leftover_raw(workdir, space, slug, username, token)
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return {
        "files": sum(f.files for f in found),
        "sources": [{"source": f.source, "files": f.files} for f in found],
    }


@router.delete("/leftover-raw")
async def delete_leftover_raw(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Écrit la suppression de tous les `sources/*/raw/` de la vue dans le brouillon de
    la personne (un seul enregistrement). Rend le nombre de fichiers retirés et la
    révision du brouillon (None : rien à retirer)."""
    slug = await _branch_slug(conn, space_id, branch_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        found = await list_leftover_raw(workdir, space, slug, username, token)
        revision = (
            await remove_leftover_raw(workdir, space, slug, username, token, user.email, user.email)
            if found
            else None
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return {"removed": sum(f.files for f in found) if revision else 0, "revision": revision}
