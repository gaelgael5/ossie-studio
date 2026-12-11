"""Le contrôle des fiches des producteurs de contenu et « Tout régénérer » (epic bc81f597,
ticket 79eb7c44), lancés depuis l'onglet « Producteurs de contenu » d'un type (portée : ses
gabarits) ou depuis la fiche de l'espace (portée : tout).

Le contrôle lit la branche publiée, sans le brouillon, et n'écrit rien : il se lance avec le
droit de lire la cartographie. « Tout régénérer » écrit dans le brouillon de la personne,
par l'écrivain du brouillon, avec le droit de modifier la cartographie (le même que pour
enregistrer les gabarits) ; rien n'est publié à sa place. Le calcul et la comparaison sont
ceux de `cartographie.fiche_check`, jamais refaits ici.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.cartographie_gabarits import object_linker
from ossie_studio.api.common import CartographieRead, CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.fiche_check import FicheCheck, check_fiches, regenerate
from ossie_studio.cartographie.production import FicheFailed
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.config import Settings
from ossie_studio.deps import ConnDep, get_settings
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/fiches")

SettingsDep = Annotated[Settings, Depends(get_settings)]

_MAX_TEXT = 200


class ScopeBody(BaseModel):
    """La portée : un type (son onglet), ou tout l'espace (absent)."""

    model_config = ConfigDict(extra="forbid")
    type: str | None = Field(default=None, max_length=_MAX_TEXT)


def _failed(exc: FicheFailed) -> ApiError:
    return ApiError(
        "carto_fiche_failed",
        status_code=409,
        objet=exc.name,
        ref=exc.ref,
        gabarit=exc.gabarit,
        cause=exc.cause,
    )


async def _checked(target: CartographieTarget, settings: Settings, slug: str | None) -> FicheCheck:
    """Le contrôle sur la branche publiée ; un type inconnu est refusé (404)."""
    link = object_linker(settings, target.space.slug)
    types = None if slug is None else {slug}

    def run(root: Any) -> FicheCheck:
        if slug is not None and slug not in read_cartographie(root).types:
            raise CartographieError("type_not_found", status=404, slug=slug)
        return check_fiches(root, link, types)

    result: FicheCheck = await target.read(run, offload=True, published=True)
    return result


@router.get("/controle")
async def check_route(
    conn: ConnDep,
    crypto: CryptoDep,
    settings: SettingsDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: Annotated[str | None, Query(alias="type", max_length=_MAX_TEXT)] = None,
) -> dict[str, Any]:
    """Par gabarit : les fiches à jour, différentes, manquantes et en trop sur la branche
    publiée. Rien n'est écrit."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return (await _checked(target, settings, type_slug)).payload()
    except FicheFailed as exc:
        raise _failed(exc) from None
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.post("/regeneration")
async def regenerate_route(
    conn: ConnDep,
    crypto: CryptoDep,
    settings: SettingsDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ScopeBody,
) -> dict[str, Any]:
    """« Tout régénérer » : les fiches qui diffèrent des fiches recalculées sur la branche
    publiée sont corrigées dans le brouillon. Rend ce qui a été écrit et supprimé, et la
    révision du brouillon (None : rien n'a changé)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    types = None if body.type is None else {body.type}
    try:
        checked = await _checked(target, settings, body.type)
        done, revision = await target.write(
            f"fiches des producteurs de contenu régénérées ({body.type or 'tous les types'})",
            lambda root: regenerate(root, checked.expected, types),
            offload=True,
        )
    except FicheFailed as exc:
        raise _failed(exc) from None
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"ecrites": done.written, "supprimees": done.removed, "revision": revision}
