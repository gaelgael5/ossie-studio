"""Écran « Icônes des séquences » (feature 2299a04a, epic 35d47731) : le catalogue résolu
(jeu de base d'Ossie + SVG de l'espace), et l'ajout, le remplacement et le retrait d'un SVG de
l'espace, par le service de l'enabler 45ff9e2d (`cartographie/sequence_icons.py`) dont il
reprend les refus `sequence_icon_*` sans les réécrire.

Droits (critère 6 du ticket) : lire demande « Cartographie : lire », écrire « Cartographie :
modifier ». Lecture : la vue de la personne ; écriture : son brouillon seulement (interdit
d'écrire ailleurs). Retirer une icône ne touche jamais l'annexe des séquences qui la citent.

L'association d'une icône à un type ne passe pas par ici : elle s'enregistre avec le type
(`x-sequence-icon`, route des types), comme ses autres réglages. Le catalogue rend seulement,
pour l'écran, quels types emploient chaque icône."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.cartographie import api_error, cartographie_target, draft_states
from ossie_studio.api.common import CartographieRead, CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.sequence_icons import (
    ICON_MAX_BYTES,
    ICONS_DIR,
    delete_icon,
    read_icon_catalog,
    read_type_icons,
    save_icon,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/icones-sequences"
)


class NewIconBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    svg: str


class IconBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    svg: str


def _payload(root: Path, states: dict[str, str]) -> dict[str, Any]:
    found = read_icon_catalog(root)
    used: dict[str, list[str]] = {}
    for slug, name in read_type_icons(root).items():
        used.setdefault(name, []).append(slug)
    icons = []
    for icon in found.icons.values():
        state = states.get(icon.path or "")
        icons.append(
            {
                **icon.payload(),
                # Les types qui proposent cette icône : la confirmation de retrait le dit.
                "types": used.get(icon.name, []),
                "state": state if state in ("created", "modified") else None,
            }
        )
    return {
        "path": ICONS_DIR,
        "max_bytes": ICON_MAX_BYTES,
        "icons": icons,
        "problems": [problem_payload(p) for p in found.problems],
    }


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: Any,
    message: str,
    gesture: Any,
) -> dict[str, object]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result, revision = await target.write(message, gesture)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    states = await draft_states(conn, workdir, branch_id)
    payload = await target.read(lambda root: _payload(root, states))
    return {**payload, **result, "revision": revision}


@router.get("")
async def get_sequence_icons(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    states = await draft_states(conn, workdir, branch_id)
    try:
        result: dict[str, object] = await target.read(lambda root: _payload(root, states))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


@router.post("", status_code=201)
async def add_sequence_icon(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: NewIconBody,
) -> dict[str, object]:
    """Ajoute un SVG de l'espace. Refus nommés, rien d'écrit : `carto_sequence_icon_*`."""

    def write(root: Path) -> dict[str, Any]:
        icon = save_icon(root, body.name, body.svg, create=True)
        return {"icon": icon.name, "overrides": icon.overrides}

    result = await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"icône de séquence {body.name}", write
    )
    log.info("sequence_icon_added", name=body.name, overrides=result["overrides"])
    return result


@router.put("/{name}")
async def replace_sequence_icon(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: IconBody,
) -> dict[str, object]:
    """Remplace le SVG d'une icône de l'espace, sous le même nom."""

    def write(root: Path) -> dict[str, Any]:
        icon = save_icon(root, name, body.svg, create=False)
        return {"icon": icon.name, "overrides": icon.overrides}

    result = await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"icône de séquence {name}", write
    )
    log.info("sequence_icon_replaced", name=name)
    return result


@router.delete("/{name}")
async def delete_sequence_icon(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """Retire une icône de l'espace. `restored` : l'icône d'Ossie de même nom revient. Les
    annexes des séquences qui la citent ne sont pas modifiées."""

    def write(root: Path) -> dict[str, Any]:
        return {"icon": name, "restored": delete_icon(root, name)}

    result = await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"icône de séquence {name}", write
    )
    log.info("sequence_icon_deleted", name=name, restored=result["restored"])
    return result
