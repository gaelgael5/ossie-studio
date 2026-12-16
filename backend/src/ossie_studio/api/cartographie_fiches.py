"""Le contrôle des fiches des producteurs de contenu et « Tout régénérer » (epic bc81f597,
ticket 79eb7c44), lancés depuis l'onglet « Producteurs de contenu » d'un type (portée : ses
gabarits) ou depuis la fiche de l'espace (portée : tout).

Le contrôle lit la branche publiée, sans le brouillon, et n'écrit rien : il se lance avec le
droit de lire la cartographie. « Tout régénérer » écrit dans le brouillon de la personne,
par l'écrivain du brouillon, avec le droit de modifier la cartographie (le même que pour
enregistrer les gabarits) et, par type, le droit « modifier » des objets dont les fiches sont
réécrites (ticket 7c2b2a5e) ; rien n'est publié à sa place. Le calcul et la comparaison sont
ceux de `cartographie.fiche_check`, jamais refaits ici.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.cartographie_gabarits import object_linker
from ossie_studio.api.common import CartographieRead, CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.authz.kind_rights import CARTO_OBJECT, CARTO_RELATION, UPDATE, KindRights
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.fiche_check import (
    FicheCheck,
    Regeneration,
    check_fiches,
    present_fiches,
    regenerate,
)
from ossie_studio.cartographie.gabarits import fiche_of_path
from ossie_studio.cartographie.production import FicheFailed
from ossie_studio.cartographie.rights import kinds_of, require_carto_action
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/fiches")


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


async def _checked(target: CartographieTarget, slug: str | None) -> FicheCheck:
    """Le contrôle sur la branche publiée ; un type inconnu est refusé (404)."""
    link = object_linker()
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
        return (await _checked(target, type_slug)).payload()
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
    rights = await load_kind_rights(conn, user, space_id)
    if body.type is not None:
        # Un seul type demandé (son onglet) : refus net, avant tout calcul, comme la fiche
        # d'un objet du type (ticket 7c2b2a5e).
        await require_carto_action(target, rights, body.type, UPDATE)
    types = None if body.type is None else {body.type}
    # Sans réglage par type sur la cartographie, rien n'est filtré : le geste coûte et
    # fait ce qu'il faisait avant (la clé non nommée suit `cartographie:write`).
    filtered = body.type is None and (
        rights.restricts(CARTO_OBJECT) or rights.restricts(CARTO_RELATION)
    )
    refused: list[str] = []

    def write(root: Path) -> Regeneration:
        if not filtered:
            return regenerate(root, checked.expected, types)
        allowed, skipped = _allowed_types(root, checked.expected, rights)
        refused.extend(skipped)
        expected = {
            path: content for path, content in checked.expected.items() if _type_of(path) in allowed
        }
        return regenerate(root, expected, allowed)

    try:
        checked = await _checked(target, body.type)
        done, revision = await target.write(
            f"fiches des producteurs de contenu régénérées ({body.type or 'tous les types'})",
            write,
            offload=True,
        )
    except FicheFailed as exc:
        raise _failed(exc) from None
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    # Les types dont des fiches auraient changé mais que le profil ne permet pas de
    # modifier : laissés tels quels et signalés plutôt que de refuser tout l'espace.
    return {
        "ecrites": done.written,
        "supprimees": done.removed,
        "types_refuses": refused,
        "revision": revision,
    }


def _type_of(path: str) -> str:
    return (fiche_of_path(path) or ("", "", ""))[0]


def _allowed_types(
    root: Path, expected: Mapping[str, bytes], rights: KindRights
) -> tuple[set[str], list[str]]:
    """« Tout régénérer » sur l'espace, quand un profil règle des types (ticket 7c2b2a5e) :
    les types dont la personne peut modifier les objets (droit « modifier » par type, la
    clé objet ou relation selon le type), et ceux qu'elle ne peut pas modifier et dont des
    fiches seraient réécrites ou retirées.

    Décision : un type refusé est **ignoré et signalé**, pas toute la demande refusée. Le
    geste vaut pour tout l'espace et se lance depuis sa fiche : une personne qui ne règle
    qu'une partie des types doit pouvoir remettre à jour ce qui est à elle, comme la
    suppression en masse garde les objets qu'elle ne peut pas supprimer au lieu de refuser
    le lot. Le type demandé seul, lui, est refusé net (`require_carto_action`).

    Lu dans le brouillon : une fiche en trop dont le type a disparu se décide par la clé
    objet de ce type (qui suit la capacité quand le profil ne la nomme pas)."""
    present = present_fiches(root)
    touched = {
        _type_of(path)
        for path in expected.keys() | present.keys()
        if present.get(path) != expected.get(path)
    }
    every = {_type_of(path) for path in expected.keys() | present.keys()}
    kinds = kinds_of(root, every)
    allowed = {slug for slug in every if rights.allows(kinds[slug], UPDATE)}
    return allowed, sorted(touched - allowed)
