"""Les cultures gérées par l'application : la section « Cultures » de la page Réglages
(ticket docflow 01e335eb, epic b4ec4298, `definitions.managed_cultures`).

La liste vit dans le brouillon de la personne (`definitions/_modele/cultures.yaml`) ; rien
n'est écrit en base. Lire suit `definitions:read` : toute personne qui écrit une définition
a besoin de la liste pour ses menus. La modifier demande le droit du modèle des
définitions, `cartographie:write` (même dossier, même règle dans `authz/paths.py`), avec
`definitions:read` comme lui.

Le segment `-` n'est jamais une clé de définition : `/definitions/-/cultures` ne se
confond pas avec `/definitions/{key}`.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import CartographieWrite, DefinitionsRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.definitions.managed_cultures import (
    CULTURES_PATH,
    ManagedCulturesError,
    managed_cultures_detail,
    save_managed_cultures,
)
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/definitions/-/cultures")


class CulturesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Les codes gérés, dans l'ordre choisi ; vide : toutes les cultures sont proposées.
    cultures: list[str] = Field(max_length=500)


async def _state(conn: ConnDep, workdir: DraftWorkdirDep, branch_id: uuid.UUID) -> str | None:
    """« created », « modified » ou « deleted » : le réglage n'est encore que dans le
    brouillon."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return None
    return dict(await db_list_object_states(conn, draft.id)).get(CULTURES_PATH)


@router.get("")
async def get_managed_cultures(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les cultures gérées dans la vue de la personne (aucune : toutes sont proposées) et
    les entrées que la lecture a ignorées."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        detail = await target.read(managed_cultures_detail)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**detail, "state": await _state(conn, workdir, branch_id)}


@router.put("")
async def save_managed_cultures_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CulturesBody,
) -> dict[str, object]:
    """Enregistre la liste dans le brouillon. Refusé : un code invalide ou en double. Une
    liste vide retire le réglage."""
    # Comme le modèle des définitions : la section se lit avec `definitions:read`, qu'un
    # droit d'écriture sur la cartographie ne donne pas.
    if "definitions:read" not in await load_capabilities(conn, user, space_id):
        raise ApiError("forbidden", status_code=403)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    scoped = replace(target, scope="definitions")

    def write(root: Path) -> dict[str, object]:
        save_managed_cultures(root, body.cultures)
        return managed_cultures_detail(root)

    try:
        detail, revision = await scoped.write("modifie les cultures gérées", write)
    except ManagedCulturesError as exc:
        raise ApiError(exc.code, status_code=422, **exc.args_dict) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**detail, "state": await _state(conn, workdir, branch_id), "revision": revision}
