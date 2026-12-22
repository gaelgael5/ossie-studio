"""Liens d'un objet de la cartographie vers un contrat, un dataset ou une page de
documentation (ticket 0318d40d) : lire et remplacer, sur la fiche ; retrouver les objets
qui citent un dataset ou une page.

Droits : lire avec `cartographie:read` ; poser ou retirer avec le droit de modifier le type
de l'objet (comme ses tags), **sans** le refus du verrou : les liens sont rangés hors du
fichier de l'objet (`cartographie/object_link_writes.py`)."""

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
from ossie_studio.cartographie.object_link_uses import file_citing_objects
from ossie_studio.cartographie.object_link_writes import (
    file_save_object_links,
    links_payload,
    wanted_from,
)
from ossie_studio.cartographie.object_links import MAX_LINKS
from ossie_studio.cartographie.rights import require_carto_action
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")


class ObjectLinksBody(BaseModel):
    """Les liens de l'objet, chaque liste entière (absente ou vide : tous retirés). La
    forme de chaque entrée est vérifiée par le service, avec le même schéma que l'annexe."""

    model_config = ConfigDict(extra="forbid")
    contrats: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_LINKS)
    datasets: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_LINKS)
    documentation: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_LINKS)


@router.get("/objets/{type_slug}/{key}/liens")
async def get_object_links(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
) -> dict[str, Any]:
    """Les liens posés (chacun avec `broken`) et les sortes permises par le type."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        # La cartographie gardée par vue (`CartographieTarget.cartographie`) : la fiche
        # ne la relit pas à chaque route.
        space = await target.cartographie()
        return await target.read(lambda root: links_payload(root, space, type_slug, key))
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.put("/objets/{type_slug}/{key}/liens")
async def save_object_links(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
    body: ObjectLinksBody,
) -> dict[str, Any]:
    """Remplace les liens de l'objet dans le brouillon, même verrouillé ; une entrée
    ajoutée d'une sorte que le type ne permet pas est refusée."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    # Lier, c'est modifier ce que montre l'objet : droit « modifier » sur son type, comme
    # ses tags (ticket e33f145d).
    await require_carto_action(
        target, await load_kind_rights(conn, user, space_id), type_slug, UPDATE
    )
    wanted = wanted_from(body.model_dump())
    try:
        saved, revision = await target.write(
            f"liens de l'objet {type_slug}/{key}",
            lambda root: file_save_object_links(root, type_slug, key, wanted),
        )
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**saved, "revision": revision}


@router.get("/liens/citations/domaines/{domaine}")
async def get_objects_citing_domain_datasets(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    domaine: str,
) -> dict[str, Any]:
    """Les objets de la cartographie qui citent un dataset du domaine, chacun avec les
    datasets cités (`datasets`) : la page du domaine les range sous chaque dataset."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return await _citing(target, lambda root: file_citing_objects(root, domain=domaine))


@router.get("/liens/citations/documents/{doc_id:path}")
async def get_objects_citing_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    doc_id: str,
) -> dict[str, Any]:
    """Les objets de la cartographie qui citent cette page de l'espace Documentation."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return await _citing(target, lambda root: file_citing_objects(root, document=doc_id))


async def _citing(target: Any, read: Any) -> dict[str, Any]:
    try:
        objects = await target.read(read)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"objects": objects}
