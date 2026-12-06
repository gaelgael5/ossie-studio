"""Verrou de fiche d'un objet de la cartographie (epic 0cbf1a62, ticket fb3e6ee5) : le
poser ou le lever. À part de `cartographie_objects` (déjà long), comme les tags."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieAccess
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.authz.kind_rights import UPDATE
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.object_lock import file_set_object_lock
from ossie_studio.cartographie.rights import require_carto_action
from ossie_studio.cartographie.type_lock_rules import object_lock
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/objets")


# Qui pose ou lève le verrou : toute personne qui peut modifier l'objet, c'est-à-dire le
# droit « modifier » sur son type (ticket e33f145d) — contrôlé dans la route, qui lit le
# type (objet ou relation). L'entrée demande l'une des capacités de la cartographie : un
# réglage par type peut donner « modifier » sans `cartographie:write`.
ObjectLockWrite = CartographieAccess


class ObjectLockBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locked: bool


@router.put("/{type_slug}/{key}/verrou")
async def save_object_lock(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ObjectLockWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
    body: ObjectLockBody,
) -> dict[str, object]:
    """Pose (`locked: true`) ou lève le verrou de fiche, dans le brouillon. Permis sur un
    objet verrouillé : c'est le seul geste qui l'est. Lever le verrou de fiche ne lève pas
    celui du type (rendu dans `lock`). Idempotent."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    await require_carto_action(
        target, await load_kind_rights(conn, user, space_id), type_slug, UPDATE
    )
    verb = "verrouille" if body.locked else "déverrouille"

    def write(root: Path) -> dict[str, object]:
        file_set_object_lock(root, type_slug, key, body.locked)
        lock = object_lock(root, type_slug, key)
        return {"locked": lock.locked, "lock": {**lock.payload(), "by": lock.by}}

    try:
        saved, revision = await target.write(f"{verb} l'objet {type_slug}/{key}", write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**saved, "revision": revision}
