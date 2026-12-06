"""Verrou de fiche d'un objet de la cartographie (epic 0cbf1a62, ticket fb3e6ee5) : le
poser ou le lever. À part de `cartographie_objects` (déjà long), comme les tags."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.object_lock import file_set_object_lock
from ossie_studio.cartographie.type_lock_rules import object_lock
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/objets")


async def require_object_lock_right(user: CartographieWrite, type_slug: str) -> User:
    """Qui pose ou lève le verrou : toute personne qui peut modifier l'objet. Aujourd'hui
    `cartographie:write` sur tout l'espace ; demain le droit « modification » du type
    (ticket 2 de l'epic 0cbf1a62, droits par type dans les profils d'équipe) : c'est ce
    seul point à raccorder, `type_slug` (pris dans le chemin) y est déjà."""
    del type_slug  # réservé au droit par type ; inutilisé tant qu'il n'existe pas
    return user


ObjectLockWrite = Annotated[User, Depends(require_object_lock_right)]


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
