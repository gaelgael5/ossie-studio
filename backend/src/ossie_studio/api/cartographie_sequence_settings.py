"""Réglage de l'écart entre participants pour l'espace (feature 150a1bcb, epic 35d47731) :
la clé `participant_gap` de `cartographie/personnalisation/sequence.yaml`, lue et écrite par
le service de l'enabler 45ff9e2d (`cartographie/sequence_icons.py`), dont la route reprend le
refus `sequence_gap_invalid` sans le réécrire.

Gael, 02/12/2026 : « la possibilité de paramétrer l'espace par défaut que l'on veut entre les
participants ». Une séquence peut avoir sa propre valeur, qui prime : elle se règle dans
l'éditeur et s'enregistre dans son annexe, pas ici.

Droits : lire demande « Cartographie : lire » (l'écran des icônes, où se trouve le champ, se
consulte avec ce droit) ; écrire demande « Cartographie : modifier », dans le brouillon de la
personne (« Git source de vérité » : rien en base)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StrictInt

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieRead, CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.sequence_icons import (
    DEFAULT_GAP,
    GAP_MAX,
    SETTINGS_PATH,
    read_space_gap,
    write_space_gap,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/personnalisation/sequence"
)


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # None : le réglage est retiré, les séquences reprennent 42. Strict : `true` ou `"60"`
    # sont refusés, pas convertis (le service refuse aussi un booléen dans le fichier).
    participant_gap: StrictInt | None = None


def _payload(root: Path) -> dict[str, Any]:
    gap, problems = read_space_gap(root)
    return {
        "path": SETTINGS_PATH,
        "participant_gap": gap,
        "default": DEFAULT_GAP,
        "max": GAP_MAX,
        "problems": [problem_payload(p) for p in problems],
    }


@router.get("")
async def get_sequence_settings(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result: dict[str, object] = await target.read(_payload)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result


@router.put("")
async def save_sequence_settings(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: SettingsBody,
) -> dict[str, object]:
    """Règle l'écart de l'espace (None : le retire). Refus nommé, rien d'écrit :
    `carto_sequence_gap_invalid` (hors de 0 à 400), `carto_sequence_settings_unreadable` (le
    fichier existant n'est pas lisible : il est à corriger dans le dépôt)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> dict[str, Any]:
        write_space_gap(root, body.participant_gap)
        return _payload(root)

    try:
        result, revision = await target.write("écart entre participants des séquences", write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    log.info("sequence_gap_saved", participant_gap=body.participant_gap)
    return {**result, "revision": revision}
