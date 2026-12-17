"""Préréglages de nommage des contrats d'un espace (ticket docflow 369cfbd2).

Rangés dans le dépôt de l'espace (`sources/<slug>.naming.yaml`, voir
`sources/naming_presets.py`) : lecture dans la vue de la personne, écriture dans son
brouillon. Droits : ceux des sources (ticket : « créer, modifier, supprimer un
préréglage suit le droit de modifier les sources de l'espace »), lire au droit de lire
les sources.

Une source référence un préréglage par son manifeste (`contract_naming: {preset: …}`),
par les routes des sources ; ces routes-ci ne touchent qu'aux préréglages.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import SourcesDeclare, SourcesRead
from ossie_studio.api.sources import CryptoDep, WorkdirDep, _branch_slug, _workdir_http_error
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.sources import source_actions as actions
from ossie_studio.sources.naming_presets import (
    NamingPreset,
    PresetFile,
    delete_preset,
    parse_preset,
    preset_path,
    preset_users,
    write_preset,
)
from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/contract-naming-presets")


class PresetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    template: str = ""
    remove_words: list[str] = []
    # Facultatif (ticket 9b83d39f) : vide, la clé est tirée du nom.
    key_template: str = ""


def _parse_body(slug: str, body: PresetBody) -> NamingPreset:
    # Le refus qui nomme la variable fautive, comme pour la règle d'une source.
    actions.check_contract_naming({"template": body.template, "key_template": body.key_template})
    preset, errors = parse_preset(slug, body.model_dump())
    if preset is None:
        raise ApiError("contract_naming_preset_invalid", status_code=400, fields=errors)
    return preset


def _not_found(slug: str) -> ApiError:
    return ApiError("contract_naming_preset_not_found", status_code=404, preset=slug)


async def _read[T](
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    fn: Callable[[Path], T],
) -> T:
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        return await workdir.read_branch(space.id, branch_slug, space.repo_url, username, token, fn)
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    author: str,
    message: str,
    fn: Callable[[Path], None],
) -> None:
    branch_slug = await _branch_slug(conn, space_id, branch_id)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        await workdir.commit_to_branch(
            space.id, branch_slug, space.repo_url, username, token, author, author, message, fn
        )
    except WorkdirError as exc:
        raise _workdir_http_error(exc) from None


@router.get("")
async def list_contract_naming_presets(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SourcesRead,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les préréglages de la vue, triés par slug, chacun avec les sources qui le
    référencent. Un fichier illisible est listé avec ses motifs (`errors`), jamais tu."""
    return {
        "presets": await _read(
            conn, crypto, workdir, space_id, branch_id, actions.naming_presets_listing
        )
    }


@router.put("/{slug}")
async def save_contract_naming_preset(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: PresetBody,
    create: bool = False,
) -> dict[str, object]:
    """Crée (`create=true` : un slug déjà pris est refusé, 409) ou modifie (absent : 404)
    un préréglage. Le dire évite qu'une création réécrive en silence le préréglage d'une
    autre personne publié entre-temps (même règle que les profils de relations)."""
    if not is_valid_source_slug(slug):
        raise ApiError("contract_naming_preset_invalid", status_code=400, fields=["slug_invalid"])
    preset = _parse_body(slug, body)
    used: list[str] = []

    def write(root: Path) -> None:
        # Sous le verrou de la vue : la liste de l'écran peut être périmée, pas ce contrôle.
        exists = (root / preset_path(slug)).exists()
        if create and exists:
            raise ApiError("contract_naming_preset_taken", status_code=409, preset=slug)
        if not create and not exists:
            raise _not_found(slug)
        write_preset(root, preset)
        used.extend(preset_users(actions.naming_by_source(root), slug))

    action = "crée" if create else "modifie"
    await _write(
        conn,
        crypto,
        workdir,
        space_id,
        branch_id,
        user.email,
        f"{action} le préréglage de nommage {slug}",
        write,
    )
    log.info("contract_naming_preset_saved", preset=slug, created=create, used_by=len(used))
    return actions.preset_payload(PresetFile(slug, preset_path(slug), preset, ()), used)


@router.delete("/{slug}", status_code=204)
async def remove_contract_naming_preset(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SourcesDeclare,
    workdir: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> None:
    """Supprime un préréglage qu'aucune source ne référence. Utilisé : refus qui liste
    les sources (ticket 369cfbd2) — les détacher d'abord ; le retirer en silence aurait
    changé leur nommage sans que personne ne l'ait choisi."""
    if not is_valid_source_slug(slug):
        raise _not_found(slug)

    def write(root: Path) -> None:
        users = preset_users(actions.naming_by_source(root), slug)
        if users:
            raise ApiError(
                "contract_naming_preset_in_use",
                status_code=409,
                preset=slug,
                sources=", ".join(users),
                count=len(users),
            )
        if not delete_preset(root, slug):
            raise _not_found(slug)

    await _write(
        conn,
        crypto,
        workdir,
        space_id,
        branch_id,
        user.email,
        f"supprime le préréglage de nommage {slug}",
        write,
    )
    log.info("contract_naming_preset_deleted", preset=slug)
