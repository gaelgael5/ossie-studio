"""Contrats d'import : la page « Connecteurs Imports » (menu Réglages) et la fenêtre de dépôt
de l'onglet Imports (ticket docflow 7b164d3f, epic « Imports par API »).

Liste des contrats d'import (nom, clé, format, versions, imports qui l'utilisent),
ajout par dépôt d'un fichier, remplacement, téléchargement, suppression (refusée pour
un contrat qu'un import utilise, avec ces imports). Le dépôt reprend celui d'une version
dans l'espace Contrats : analyse avant enregistrement, refus d'un format non reconnu,
nom de version proposé. Le format des fichiers est celui de `imports.contracts`.

Les écritures vont dans le brouillon de la personne, comme le reste de l'espace (même
chemin que l'espace Contrats). Droits : la capacité qui protège les imports, celle des
référentiels ou celle de la cartographie (`read` pour lire, `write` pour écrire).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import require_any_capability
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.contrats.format import (
    FORMAT_GRAPHQL,
    MAX_VERSION_BYTES,
    Contract,
    ContractError,
    is_valid_version_name,
)
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.imports.contracts import (
    FORMATS,
    IMPORT_CONTRACTS_DIR,
    ContractInUse,
    ContractUse,
    analyze_file,
    check_contract,
    contract_uses,
    create_contract,
    delete_contract,
    deposit_version,
    manifest_path,
    read_contracts,
    require_contract,
    suggest_version,
    version_content_path,
)
from ossie_studio.imports.graphql_api import contract_fields
from ossie_studio.imports.rest import RestError, contract_operations
from ossie_studio.models import User
from ossie_studio.problems import Problem
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/contrats-imports")

# La capacité qui protège les imports : référentiels ou cartographie.
ImportsRead = Annotated[
    User, Depends(require_any_capability("referentiels:read", "cartographie:read"))
]
ImportsWrite = Annotated[
    User, Depends(require_any_capability("referentiels:write", "cartographie:write"))
]

# La borne d'une version de contrat déposée à l'écran.
MAX_FILE_BYTES = MAX_VERSION_BYTES

# Code d'erreur → statut HTTP (les autres : 422).
_STATUS = {
    "import_contract_not_found": 404,
    "contract_version_not_found": 404,
    "contract_key_duplicate": 409,
    "contract_version_taken": 409,
    "import_contract_in_use": 409,
}


class FileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = ""
    content: str = ""


class AnalyzeBody(FileBody):
    # Le contrat à compléter ou remplacer ; vide : un nouveau contrat.
    key: str = ""


class CreateBody(FileBody):
    key: str
    name: str
    version: str


class DepositBody(FileBody):
    replace: bool = False


def _error(exc: ContractError) -> ApiError:
    extra: dict[str, object] = {"detail": exc.detail} if exc.detail else {}
    if exc.code == "contract_version_taken":
        extra["version"] = exc.detail
    if isinstance(exc, ContractInUse):
        extra.update(
            count=len(exc.uses),
            names=", ".join(u.label for u in exc.uses),
            uses=[u.payload() for u in exc.uses],
        )
    return ApiError(exc.code, status_code=_STATUS.get(exc.code, 422), **extra)


async def _target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> CartographieTarget:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return replace(target, scope="contrats d'import")


async def _states(conn: ConnDep, workdir: DraftWorkdirDep, branch_id: uuid.UUID) -> dict[str, str]:
    """État dans le brouillon (« created », « modified ») des manifestes, par chemin."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return {}
    prefix = f"{IMPORT_CONTRACTS_DIR}/"
    return {
        path: state
        for path, state in await db_list_object_states(conn, draft.id)
        if path.startswith(prefix)
    }


def _with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    state = states.get(str(item["path"]))
    return {**item, "state": state if state in ("created", "modified") else None}


# --- Ce que l'écran reçoit -------------------------------------------------------------------


def _item(
    root: Path, contract: Contract, problems: list[Problem], uses: list[ContractUse]
) -> dict[str, Any]:
    return {
        "key": contract.key,
        "name": contract.name,
        "format": contract.format,
        "path": manifest_path(contract.key),
        "versions": [
            {
                "name": v.name,
                "file": v.file,
                "available": version_content_path(root, contract, v) is not None,
            }
            for v in contract.versions
        ],
        # Les imports qui l'utilisent (référence `contract` de leur déclaration).
        "uses": [u.payload() for u in uses],
        "use_count": len(uses),
        "problems": [p.payload() for p in problems],
    }


def _item_of(root: Path, key: str) -> dict[str, Any]:
    contract = require_contract(root, key)
    return _item(
        root, contract, check_contract(root, contract), contract_uses(root).get(contract.key, [])
    )


async def _read[T](
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    fn: Callable[[Path], T],
) -> T:
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(fn)
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    key: str,
    fn: Callable[[Path], object],
) -> dict[str, object]:
    """Écrit dans le brouillon, puis rend le contrat relu et la révision du brouillon."""

    def write(root: Path) -> dict[str, Any]:
        fn(root)
        return _item_of(root, key)

    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item, revision = await target.write(intent, write)
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**_with_state(item, await _states(conn, workdir, branch_id)), "revision": revision}


def _checked(content: str) -> bytes:
    raw = content.encode("utf-8")
    if len(raw) > MAX_FILE_BYTES:
        raise _error(ContractError("contract_file_too_large", str(MAX_FILE_BYTES)))
    return raw


# --- Routes ----------------------------------------------------------------------------------


@router.get("")
async def list_import_contracts(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ImportsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les contrats d'import de la vue de la personne, avec les imports qui utilisent
    chacun et les problèmes vus à la lecture (dont ceux d'aucun contrat lisible)."""

    def read(root: Path) -> dict[str, Any]:
        found = read_contracts(root)
        uses = contract_uses(root)
        items = [
            _item(
                root,
                c,
                [p for p in found.problems if p.path == found.paths[c.key]],
                uses.get(c.key, []),
            )
            for c in found.contracts
        ]
        known = set(found.paths.values())
        orphans = [p.payload() for p in found.problems if p.path not in known]
        return {"contracts": items, "problems": orphans}

    payload = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    states = await _states(conn, workdir, branch_id)
    return {
        "contracts": [_with_state(i, states) for i in payload["contracts"]],
        "problems": payload["problems"],
        "formats": list(FORMATS),
    }


@router.post("/analyser")
async def analyze_import_contract_file(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ImportsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: AnalyzeBody,
) -> dict[str, object]:
    """L'analyse d'un fichier avant dépôt, sans rien écrire : format reconnu, accepté ou
    non (et pourquoi), nom de version proposé et, pour un contrat existant (`key`), s'il
    remplacerait une version."""
    raw = _checked(body.content)
    key = body.key.strip()
    contract = (
        await _read(
            conn, crypto, workdir, space_id, branch_id, user, lambda r: require_contract(r, key)
        )
        if key
        else None
    )
    error: dict[str, str] | None = None
    info: dict[str, object] = {}
    suggested = ""
    try:
        # Hors de la boucle d'événements (ticket 6b54d76f) : un contrat de quelques Mo
        # demande un chargement et des parcours complets ; le reste du serveur répond.
        analysis = await asyncio.to_thread(analyze_file, body.filename, raw)
    except ContractError as exc:
        error = {"code": exc.code, "detail": exc.detail}
    else:
        info = analysis.payload()
        suggested = suggest_version(contract, analysis)
        if contract is not None and analysis.format != contract.format:
            error = {"code": "contract_version_format_mismatch", "detail": analysis.format}
    existing = contract.version(suggested) if contract is not None and suggested else None
    return {
        "format": None,
        **info,
        "valid": error is None,
        "error": error,
        "contract_format": contract.format if contract is not None else None,
        "suggested_name": suggested,
        "replaces": existing is not None,
    }


@router.post("", status_code=201)
async def create_import_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ImportsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateBody,
) -> dict[str, object]:
    """Ajoute un contrat d'import par dépôt d'un fichier : clé, nom, nom de la première
    version ; le format est celui du fichier. Un fichier ni OpenAPI ni GraphQL est
    refusé et rien n'est écrit."""
    raw = _checked(body.content)
    key = body.key.strip()
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"ajoute le contrat d'import {key}", key,
        lambda root: create_contract(
            root, key, body.name.strip(), body.version.strip(), body.filename, raw
        ),
    )  # fmt: skip


@router.put("/{key}/versions/{name}")
async def deposit_import_contract_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ImportsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: DepositBody,
) -> dict[str, object]:
    """Dépose un fichier comme version `name` du contrat (du format du contrat) ;
    remplacer une version existante demande `replace`."""
    raw = _checked(body.content)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"dépose la version {name} du contrat d'import {key}", key,
        lambda root: deposit_version(
            root, key, name, body.filename or name, raw, replace_existing=body.replace
        ),
    )  # fmt: skip


@router.get("/{key}/versions/{name}/telecharger")
async def download_import_contract_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ImportsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> Response:
    """Le fichier d'une version, tel quel, nommé `<clé>-<version>.<ext>`."""

    def read(root: Path) -> tuple[str, bytes]:
        contract = require_contract(root, key)
        version = contract.version(name) if is_valid_version_name(name) else None
        rel = version_content_path(root, contract, version) if version is not None else None
        if rel is None:
            raise ContractError("contract_version_not_found", name)
        return rel, (root / rel).read_bytes()

    rel, raw = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    suffix = PurePosixPath(rel).suffix or ".txt"
    return Response(
        content=raw,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{key.lower()}-{name}{suffix}"'},
    )


@router.get("/{key}/operations")
async def import_contract_operations(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ImportsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Les opérations d'un contrat d'import (dernière version déposée), chacune avec sa
    requête préremplie :

    - OpenAPI, pour le format « API REST » (ticket cca4fc61) : méthode + chemin, la requête
      JSON préremplie par urban-http d'après les paramètres d'exemple du contrat ;
    - GraphQL, pour le format « GraphQL » (ticket 28032759) : les champs racine de
      `Query`, lus par l'analyseur des contrats GraphQL, chacun avec sa requête GraphQL
      (champs scalaires lus) et ses variables (arguments requis, valeurs d'exemple)."""

    def read(root: Path) -> list[dict[str, Any]]:
        try:
            contract = require_contract(root, key)
            if contract.format == FORMAT_GRAPHQL:
                return contract_fields(root, contract)
            return contract_operations(root, contract)
        except RestError as exc:
            raise ApiError(exc.code, status_code=exc.status, **exc.detail) from None

    operations = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    return {"key": key, "operations": operations}


@router.delete("/{key}", status_code=204)
async def delete_import_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ImportsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> None:
    """Supprime le contrat et ses fichiers ; refusé (409, les imports nommés) si un
    import l'utilise."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        await target.write(
            f"supprime le contrat d'import {key}", lambda root: delete_contract(root, key)
        )
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
