"""Écran « Personnalisation des diagrammes DMN » (ticket 78636c31) : types admis par
élément DMN et style des formes, rangés dans `cartographie/personnalisation/dmn.yaml`
(`cartographie/dmn_settings.py`). Lecture : la branche vue ; écriture : le brouillon.

Réservé à qui administre la configuration de la cartographie : `cartographie:write`, comme
l'écran des types, **en lecture aussi** — l'écran n'a pas d'usage pour qui ne peut rien y
changer, et l'éditeur de décision reçoit ce dont il a besoin par ses propres routes
(boîte à outils, `rattachables`, styles dans `contenu`)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.dmn_settings import DMN_SETTINGS_PATH, write_dmn_settings
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/personnalisation/dmn"
)


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    admis: dict[str, list[str]] = {}
    styles: dict[str, dict[str, str]] = {}


def _payload(space: Cartographie) -> dict[str, Any]:
    """Les réglages, les types ArchiMate d'objet sur lesquels l'espace a bâti des types (les
    lignes de l'écran), et ceux réglés sans plus aucun type de l'espace dessus (critère 9 :
    signalés, à retirer ; sans effet dans l'éditeur)."""
    cat = catalog()
    used: dict[str, list[dict[str, str]]] = {}
    for slug, ctype in sorted(space.types.items(), key=lambda kv: kv[1].title.casefold()):
        base = cat.get(ctype.archimate)
        if base is not None and base.is_relation:
            continue
        used.setdefault(ctype.archimate, []).append({"slug": slug, "title": ctype.title})
    order = {t.name: i for i, t in enumerate(cat.elements())}
    rows = [
        {
            "archimate": name,
            "label": base.label if (base := cat.get(name)) else name,
            "types": types,
        }
        for name, types in sorted(
            used.items(), key=lambda kv: (order.get(kv[0], len(order)), kv[0])
        )
    ]
    configured = {n for names in space.dmn.admitted.values() for n in names} | set(space.dmn.styles)
    return {
        "path": DMN_SETTINGS_PATH,
        "reglages": space.dmn.payload(),
        "types": rows,
        "absents": sorted(configured - set(used)),
        "problems": [problem_payload(p) for p in space.dmn.problems],
    }


@router.get("")
async def get_dmn_settings(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result: dict[str, object] = await target.read(
            lambda root: _payload(read_cartographie(root))
        )
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


@router.put("")
async def save_dmn_settings(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: SettingsBody,
) -> dict[str, object]:
    """Remplace les réglages (le brouillon les garde jusqu'à publication). Refus nommé,
    rien d'écrit : élément inconnu, couleur hors `#rrggbb`, motif inconnu."""

    def write(root: Path) -> dict[str, Any]:
        write_dmn_settings(root, body.model_dump())
        return _payload(read_cartographie(root))

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result, revision = await target.write("personnalisation des diagrammes DMN", write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    log.info(
        "dmn_settings_saved",
        admitted=sorted(body.admis),
        styles=len(body.styles),
    )
    return {**result, "revision": revision}
