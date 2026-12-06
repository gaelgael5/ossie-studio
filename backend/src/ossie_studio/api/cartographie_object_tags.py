"""Tags gouvernés d'un objet de la cartographie (epic 34d2d753, ticket 77a27410) : lire
et remplacer, sur la fiche. À part de `cartographie_objects` (déjà long). Droits : lire
avec `cartographie:read`, poser ou retirer avec `cartographie:write`."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieAccess, CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.authz.kind_rights import UPDATE
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.object_tags import file_object_tags, file_save_object_tags
from ossie_studio.cartographie.rights import require_carto_action
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/objets")

# Bien au-delà d'un usage réel : borne une requête mal formée.
MAX_TAGS = 200


class ObjectTagsBody(BaseModel):
    """Les tags de l'objet, liste entière (vide : tous retirés)."""

    model_config = ConfigDict(extra="forbid")
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS)


@router.get("/{type_slug}/{key}/tags")
async def get_object_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
) -> dict[str, Any]:
    """Les tags posés (chacun `known` : encore dans le vocabulaire ?) et le vocabulaire."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(lambda root: file_object_tags(root, type_slug, key))
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.put("/{type_slug}/{key}/tags")
async def save_object_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
    body: ObjectTagsBody,
) -> dict[str, Any]:
    """Remplace les tags de l'objet dans le brouillon : chacun doit être dans le
    vocabulaire de la Gouvernance (refus nommé, valeur citée)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    # Poser des tags, c'est modifier l'objet : droit « modifier » sur son type (e33f145d).
    await require_carto_action(
        target, await load_kind_rights(conn, user, space_id), type_slug, UPDATE
    )
    intent = f"tags de l'objet {type_slug}/{key}"
    try:
        saved, revision = await target.write(
            intent, lambda root: file_save_object_tags(root, type_slug, key, body.tags)
        )
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**saved, "revision": revision}
