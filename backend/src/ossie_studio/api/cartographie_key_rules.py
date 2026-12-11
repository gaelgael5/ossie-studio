"""Identifiants générés (epic d7de066e) : l'aperçu d'une règle de clé (ticket 02199190).

L'aperçu évalue une formule (celle qu'on saisit, ou celle enregistrée sur le type) sur un
objet du type (existant, ou en cours de saisie) et rend la clé qu'elle donnerait, ou le
refus. Rien n'est consommé : `sequence` y rend le numéro fictif (`key_rules.PREVIEW_NUMBER`)
sans tirer de numéro. Il sert le bouton « Tester » de la fiche du type (ticket 7734ac1c) et
le champ de la clé, en lecture seule, du dialogue de création (ticket bf0709ed).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.key_rule_setting import KeyRule
from ossie_studio.cartographie.key_rules import MAX_RULE_LENGTH, preview_rule
from ossie_studio.cartographie.model import CartoObject, object_ref
from ossie_studio.cartographie.visibility import CartoVisibility, space_lookup
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")


class DraftObject(BaseModel):
    """L'objet en cours de saisie, tel que le dialogue de création l'enverra."""

    model_config = ConfigDict(extra="forbid")
    name: str = ""
    documentation: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)
    source: str | None = None
    target: str | None = None


class KeyPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # La formule en cours de saisie ; absente : celle enregistrée sur le type. Trop longue :
    # le refus nommé `key_rule_too_long` (la borne ici ne fait que limiter la requête).
    formula: str | None = Field(default=None, max_length=5 * MAX_RULE_LENGTH)
    # Un objet existant du type (sa clé), ou l'objet en cours de saisie ; ni l'un ni
    # l'autre : un objet vide du type.
    key: str | None = Field(default=None, max_length=200)
    object: DraftObject | None = None


@router.post("/types/{slug}/identifiant/apercu")
async def preview_key_rule(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: KeyPreviewBody,
) -> dict[str, object]:
    """La clé que donnerait la règle pour cet objet (`key`, avec le numéro fictif), si elle
    a la forme d'une clé d'objet (`key_valid`), ou le refus (`error` : code, détail,
    message). Aucun numéro n'est tiré."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await load_kind_rights(conn, user, space_id)
    try:
        space = await target.cartographie()
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    ctype = space.types.get(slug)
    if ctype is None:
        raise ApiError("carto_type_not_found", status_code=404, slug=slug)
    # Sans formule envoyée : celle enregistrée sur le type (ticket 7734ac1c), active ou non ;
    # aucune : le refus `key_rule_formula_required` dans `error`.
    formula = body.formula
    if formula is None:
        formula = space.key_rules.get(slug, KeyRule()).formula
    visibility = CartoVisibility(rights, space_lookup(space))
    if body.key is not None:
        ref = object_ref(slug, body.key.strip())
        found = space.objects.get(ref)
        if found is None:
            raise ApiError("carto_object_not_found", status_code=404, key=ref)
        visibility.require(ref)
        obj = found[1]
    else:
        draft = body.object or DraftObject()
        obj = CartoObject(
            key="",
            type=slug,
            name=draft.name.strip(),
            documentation=draft.documentation,
            properties=dict(draft.properties),
            source=draft.source,
            target=draft.target,
        )
    # Dans un fil : l'évaluation attend le processus d'évaluation (ticket f285aac7).
    preview = await asyncio.to_thread(
        preview_rule, space, ctype, formula, obj, visible=visibility.ref
    )
    return preview.payload()
