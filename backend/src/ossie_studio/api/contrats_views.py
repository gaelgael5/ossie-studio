"""Les vues des contrats (ticket docflow 9cfc2116, epic e2ce2a30) : la section « Vues des
contrats » des Réglages, et la correction de la vue d'une version.

Gael, 15/12/2026 : « Il faut dans l'application, dans Réglages, la possibilité d'ajouter
une vue […] Et dans l'exposition du contrat on dit spécifier la vue. Note que si on se
trompe on a le droit de corriger ça dans l'édition du contrat. »

- Le catalogue (`contrats/_reglages/vues.yaml`, `contrats/views.py`) se lit et s'écrit
  par un **administrateur** seulement (décision de Gael) : la section des Réglages est
  la seule à le montrer en entier, avec les versions qui portent chaque vue. La fenêtre
  d'exposition et la fiche d'un contrat reçoivent les vues de leur format avec leurs
  propres lectures (`contrats.py`), sous `contrats:read`.
- Le catalogue s'écrit dans le brouillon de l'administrateur et se publie avec les
  contrats, puisque la validation des contrats le lit.
- Changer la vue d'une version suit le droit d'écrire les contrats.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import AdminUser, ContratsWrite
from ossie_studio.api.contrats import _error, _read, _states, _target, _write
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.format import ContractError, set_version_view
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.contrats.views import (
    LABEL_MAX,
    VIEWS_PATH,
    add_view,
    read_views,
    remove_view,
    rename_view,
    view_uses,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/contrats-vues")
# La correction de la vue d'une version, sous les adresses d'un contrat.
version_router = APIRouter(prefix=contrats_router.prefix)


class ViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str
    label: str = Field(max_length=LABEL_MAX * 2)


class RenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(max_length=LABEL_MAX * 2)


class VersionViewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Vide : la version n'a plus de vue.
    view: str = ""


def _catalog(root: Path) -> dict[str, object]:
    return {
        "views": [
            {**v.payload(), "uses": [u.payload() for u in view_uses(root, v.format, v.key)]}
            for v in read_views(root)
        ]
    }


async def _write_catalog(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    fn: Callable[[Path], object],
) -> dict[str, object]:
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> dict[str, object]:
        fn(root)
        return _catalog(root)

    try:
        detail, revision = await target.write(intent, write)
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    states = await _states(conn, workdir, branch_id)
    return {**detail, "state": states.get(VIEWS_PATH), "revision": revision}


@router.get("")
async def list_views(
    conn: ConnDep,
    crypto: CryptoDep,
    user: AdminUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les vues déclarées, chacune avec les versions qui la portent (la fenêtre de
    retrait les nomme), et l'état du réglage dans le brouillon."""

    def read(root: Path, _raw: RawContracts) -> dict[str, object]:
        return _catalog(root)

    detail = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    return {**detail, "state": (await _states(conn, workdir, branch_id)).get(VIEWS_PATH)}


@router.post("", status_code=201)
async def create_view(
    conn: ConnDep,
    crypto: CryptoDep,
    user: AdminUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ViewBody,
) -> dict[str, object]:
    return await _write_catalog(
        conn, crypto, workdir, space_id, branch_id, user,
        f"ajoute la vue « {body.label.strip()} » ({body.format})",
        lambda root: add_view(root, body.format, body.label),
    )  # fmt: skip


@router.patch("/{fmt}/{key}")
async def rename_view_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: AdminUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    fmt: str,
    key: str,
    body: RenameBody,
) -> dict[str, object]:
    return await _write_catalog(
        conn, crypto, workdir, space_id, branch_id, user,
        f"renomme la vue {key} ({fmt})",
        lambda root: rename_view(root, fmt, key, body.label),
    )  # fmt: skip


@router.delete("/{fmt}/{key}")
async def remove_view_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: AdminUser,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    fmt: str,
    key: str,
) -> dict[str, object]:
    """Retire une vue, même portée par des versions : la publication les signalera."""
    return await _write_catalog(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire la vue {key} ({fmt})",
        lambda root: remove_view(root, fmt, key),
    )  # fmt: skip


@version_router.put("/{key}/versions/{name}/vue")
async def set_version_view_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: VersionViewBody,
) -> dict[str, object]:
    """Change la vue de la version `name` (sa référence), ou la retire ; la fiche relue
    porte la nouvelle référence."""
    view = body.view.strip()
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"change la vue de la version {name} du contrat {key}", key,
        lambda root, _raw: set_version_view(root, key, name, view),
    )  # fmt: skip
