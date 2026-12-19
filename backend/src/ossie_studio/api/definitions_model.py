"""Le modèle des définitions : la section « Définitions » de la page Réglages (ticket docflow
9e8b6b9c, epic « Définitions d'entreprise » b4ec4298).

Gael, 15/12/2026 : « Dans réglage on va ajouter une section pour configurer les
définitions. On veut la possibilité d'ajouter des propriétés dans les définitions. »
Le modèle et ses réglages vivent dans le brouillon de la personne (`definitions.model`) ;
rien n'est écrit en base.

Droits (décision de Gael) : lire le modèle suit `definitions:read` ; le modifier demande
le même droit que les types de la cartographie, `cartographie:write`.

Le segment `-` n'est jamais une clé de définition (minuscules, chiffres, tirets, sans
tiret seul) : `/definitions/-/modele` ne se confond pas avec `/definitions/{key}`.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import CartographieWrite, DefinitionsRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.definitions.columns import definition_columns
from ossie_studio.definitions.model import ModelError, model_detail, save_model
from ossie_studio.definitions.values import MODEL_PATH
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/definitions/-/modele")


class ModelBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    # Le JSON Schema du modèle, tel que l'éditeur le tient.
    schema_: dict[str, Any] = Field(alias="schema")
    # Les réglages par propriété (fichier d'extension) ; absents : ceux du fichier,
    # qui suivent renommages et retraits.
    proprietes: dict[str, dict[str, Any]] | None = None
    # Ticket 193337c5 : vrai, une propriété retirée perd ses valeurs dans les définitions
    # (confirmé à l'écran) ; absent, le refus « property_in_use » reste.
    drop_removed: bool = False


async def _state(conn: ConnDep, workdir: DraftWorkdirDep, branch_id: uuid.UUID) -> str | None:
    """« created » ou « modified » : le modèle n'est encore que dans le brouillon."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return None
    states = dict(await db_list_object_states(conn, draft.id))
    state = states.get(MODEL_PATH)
    return state if state in ("created", "modified") else None


def _error(exc: ModelError) -> ApiError:
    return ApiError(exc.code, status_code=exc.status, **exc.args_dict)


@router.get("")
async def get_definitions_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Le modèle des définitions dans la vue de la personne (vide s'il n'y en a pas),
    ses réglages par propriété et le nombre de définitions qui renseignent chacune."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        detail = await target.read(model_detail)
    except ModelError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**detail, "state": await _state(conn, workdir, branch_id)}


@router.get("/colonnes")
async def get_definition_columns(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Colonnes et filtres de la liste du glossaire (ticket ab5251cb) : les propriétés du
    modèle et, par définition, ses valeurs ; même forme que `objets-colonnes` de la
    cartographie, dont l'écran reprend les fenêtres. Lue à part de la liste : la liste et
    sa recherche restent celles d'avant le ticket."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(definition_columns)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.put("")
async def save_definitions_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ModelBody,
) -> dict[str, object]:
    """Enregistre le modèle dans le brouillon. Refusé : un nom de propriété égal à un
    champ fixe, retirer une propriété renseignée (les définitions sont nommées), une
    modification qui rend une définition non conforme. Une propriété renommée garde ses
    valeurs et ses réglages ; une propriété retirée perd les siennes avec `drop_removed`."""
    # `cartographie:write` (décision de Gael) ne suffit pas seul : le refus nomme des
    # définitions et la réponse compte leurs valeurs, ce que seul `definitions:read` lit.
    if "definitions:read" not in await load_capabilities(conn, user, space_id):
        raise ApiError("forbidden", status_code=403)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    scoped = replace(target, scope="definitions")

    def write(root: Path) -> dict[str, Any]:
        save_model(root, body.schema_, body.proprietes, drop_removed=body.drop_removed)
        return model_detail(root)

    try:
        detail, revision = await scoped.write("modifie le modèle des définitions", write)
    except ModelError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**detail, "state": await _state(conn, workdir, branch_id), "revision": revision}
