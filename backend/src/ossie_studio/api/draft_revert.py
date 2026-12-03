"""Annuler des modifications de son brouillon (ticket 0016cb80) : un objet, des dossiers,
ou tout le brouillon. Route utilisable par un agent ; la règle vit dans
`drafts/revert.py`. Seul le brouillon de la personne connectée est touché."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SpacesRead
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.drafts.revert import Selection, revert
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/draft")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
DraftWorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]
MAX_ITEMS = 5000
MAX_PATH = 1024


class RevertBody(BaseModel):
    """`paths` : objets exacts ; `prefixes` : dossiers (finissant par « / ») ; `all` :
    tout le brouillon. Au moins un des trois."""

    model_config = ConfigDict(extra="forbid")
    paths: list[Annotated[str, Field(max_length=MAX_PATH)]] = Field(
        default_factory=list, max_length=MAX_ITEMS
    )
    prefixes: list[Annotated[str, Field(max_length=MAX_PATH)]] = Field(
        default_factory=list, max_length=MAX_ITEMS
    )
    all: bool = False


@router.post("/revert")
async def post_revert(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpacesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: RevertBody,
) -> dict[str, object]:
    """Les objets choisis sortent du brouillon : ils redeviennent la version publiée
    actuelle. Rend les chemins annulés et, parmi eux, les objets créés (perdus)."""
    selection = Selection(frozenset(body.paths), tuple(body.prefixes), body.all)
    try:
        result = await revert(conn, crypto, workdir, space_id, branch_id, selection)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result.payload()
