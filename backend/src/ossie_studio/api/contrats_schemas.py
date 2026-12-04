"""Schémas complémentaires d'une opération, sur la fiche du contrat (ticket docflow
91d29a37 ; format : ticket 937bfcea, `contrats/schema_model.py`).

Ajouter un schéma (opération choisie parmi celles du contrat), le renommer, le retirer ;
ses versions : déposer, par URL (même lecture protégée que la version d'un contrat par
URL, ticket 88b24cc4, sans la page Swagger UI qui ne concerne que les contrats),
afficher, télécharger, retirer. Écritures dans le brouillon ; `contrats:write` pour
écrire, `contrats:read` pour lire.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path, PurePosixPath

import yaml
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ContratsRead, ContratsWrite
from ossie_studio.api.contrats import (
    MAX_VERSION_BYTES,
    _checked,
    _error,
    _read,
    _require,
    _write,
    now_utc,
)
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.contrats_url import url_error
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.format import ContractError, verifiable_operations
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.contrats.schema_model import (
    SCHEMA_FORMATS,
    SCHEMA_JSON,
    OperationSchema,
    schema_extension,
)
from ossie_studio.contrats.schemas import (
    add_schema,
    check_schema_file,
    deposit_schema_version,
    remove_schema,
    remove_schema_version,
    schema_version_path,
    update_schema,
)
from ossie_studio.contrats.url_contract import guess_filename, is_html
from ossie_studio.contrats.url_fetch import UrlFetchError, fetch
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User

router = APIRouter(prefix=contrats_router.prefix)

# Un schéma de message pèse quelques Ko ; la borne d'une version de contrat suffit.
MAX_SCHEMA_BYTES = MAX_VERSION_BYTES


class SchemaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    name: str
    operation: str
    format: str = SCHEMA_JSON
    recognition: str = ""


class SchemaUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    recognition: str = ""


class SchemaFileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str
    content: str
    replace: bool = False
    # Fichier récupéré après « Ouvrir » sur un schéma protégé : la version garde l'URL.
    url: str = ""


class SchemaUrlBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str
    replace: bool = False


def _taken(root: Path, key: str, schema: str, name: str, replace: bool) -> None:
    found = _require(root, key).schema(schema)
    if found is not None and found.version(name) is not None and not replace:
        raise ApiError("contract_schema_version_taken", status_code=409, detail=name)


@router.post("/{key}/schemas", status_code=201)
async def add_schema_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: SchemaBody,
) -> dict[str, object]:
    """Ajoute un schéma à une opération du contrat (seules ses opérations sont
    acceptées), sans version."""
    schema = OperationSchema(
        key=body.key.strip(),
        name=body.name.strip(),
        operation=body.operation.strip(),
        format=body.format.strip(),
        recognition=body.recognition.strip(),
    )

    def write(root: Path, raw: RawContracts) -> None:
        add_schema(root, key, schema, verifiable_operations(root, raw, _require(root, key)))

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"ajoute le schéma {schema.key} au contrat {key}", key, write,
    )  # fmt: skip


@router.patch("/{key}/schemas/{schema}")
async def update_schema_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    schema: str,
    body: SchemaUpdateBody,
) -> dict[str, object]:
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"modifie le schéma {schema} du contrat {key}", key,
        lambda root, _raw: update_schema(root, key, schema, body.name, body.recognition),
    )  # fmt: skip


@router.delete("/{key}/schemas/{schema}")
async def remove_schema_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    schema: str,
) -> dict[str, object]:
    """Retire le schéma : son répertoire est supprimé, rien d'autre."""
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire le schéma {schema} du contrat {key}", key,
        lambda root, _raw: remove_schema(root, key, schema),
    )  # fmt: skip


@router.put("/{key}/schemas/{schema}/versions/{name}")
async def deposit_schema_version_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    schema: str,
    name: str,
    body: SchemaFileBody,
) -> dict[str, object]:
    """Dépose un fichier comme version du schéma ; un fichier qui n'est pas du format
    déclaré (JSON Schema invalide) est refusé avec le message."""
    raw = _checked(body.content, MAX_SCHEMA_BYTES)

    def write(root: Path, _raw: RawContracts) -> None:
        _taken(root, key, schema, name, body.replace)
        deposit_schema_version(
            root, key, schema, name, body.filename, raw,
            url=body.url.strip() or None, fetched_at=now_utc(),
        )  # fmt: skip

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"dépose la version {name} du schéma {schema} du contrat {key}", key, write,
    )  # fmt: skip


@router.put("/{key}/schemas/{schema}/versions/{name}/url")
async def add_schema_url_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    schema: str,
    name: str,
    body: SchemaUrlBody,
) -> dict[str, object]:
    """Ajoute la version par la copie lue à l'URL (lecture protégée de `url_fetch`) ; une
    page HTML (portail SSO) est un schéma protégé : la personne l'ouvre et dépose le
    fichier. Rien n'est écrit en cas de refus."""
    contract = await _read(
        conn, crypto, workdir, space_id, branch_id, user, lambda r, _raw: _require(r, key)
    )
    found = contract.schema(schema)
    if found is None:
        raise _error(ContractError("contract_schema_not_found", schema))
    try:
        answer = await fetch(body.url, MAX_SCHEMA_BYTES)
    except UrlFetchError as exc:
        raise url_error(exc) from None
    if is_html(answer):
        raise url_error(UrlFetchError("contract_url_protected", answer.url))
    filename = _schema_filename(found, answer.url)
    try:
        check_schema_file(found, name, filename, answer.body)
    except ContractError as exc:
        raise _error(exc) from None

    def write(root: Path, _raw: RawContracts) -> None:
        _taken(root, key, schema, name, body.replace)
        deposit_schema_version(
            root, key, schema, name, filename, answer.body, url=answer.url, fetched_at=now_utc()
        )

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"ajoute la version {name} du schéma {schema} du contrat {key} par URL", key, write,
    )  # fmt: skip


def _schema_filename(schema: OperationSchema, url: str) -> str:
    """Un nom de fichier dont l'extension est celle du format : celui de l'URL s'il en a
    une acceptée, sinon la première extension du format (`.json` pour JSON Schema)."""
    name = guess_filename(url, b"")
    if schema_extension(schema.format, name) is not None:
        return name
    first = next(iter(SCHEMA_FORMATS[schema.format]), ".txt")
    return f"schema{first}"


@router.delete("/{key}/schemas/{schema}/versions/{name}")
async def remove_schema_version_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    schema: str,
    name: str,
) -> dict[str, object]:
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire la version {name} du schéma {schema} du contrat {key}", key,
        lambda root, _raw: remove_schema_version(root, key, schema, name),
    )  # fmt: skip


async def _content(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    key: str,
    schema: str,
    name: str,
) -> tuple[OperationSchema, str, bytes]:
    def read(root: Path, _raw: RawContracts) -> tuple[OperationSchema, str, bytes]:
        contract = _require(root, key)
        found = contract.schema(schema)
        if found is None:
            raise _error(ContractError("contract_schema_not_found", schema))
        version = found.version(name)
        rel = schema_version_path(root, contract, found, version) if version else None
        if rel is None:
            raise _error(ContractError("contract_schema_version_not_found", f"{schema} · {name}"))
        return found, rel, (root / rel).read_bytes()

    return await _read(conn, crypto, workdir, space_id, branch_id, user, read)


def _document(fmt: str, rel: str, raw: bytes) -> object:
    """Le JSON Schema lu (pour la lecture facile de l'écran) ; None pour un autre format
    ou un contenu illisible (le texte brut reste montré)."""
    if fmt != SCHEMA_JSON:
        return None
    try:
        text = raw.decode("utf-8-sig")
        if PurePosixPath(rel).suffix in (".yaml", ".yml"):
            return yaml.safe_load(text)
        return json.loads(text)
    except (UnicodeDecodeError, ValueError, yaml.YAMLError):
        return None


@router.get("/{key}/schemas/{schema}/versions/{name}")
async def get_schema_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    schema: str,
    name: str,
) -> dict[str, object]:
    found, rel, raw = await _content(
        conn, crypto, workdir, space_id, branch_id, user, key, schema, name
    )
    return {
        "schema": schema,
        "name": name,
        "format": found.format,
        "file": rel,
        "text": raw.decode("utf-8-sig", errors="replace"),
        "document": _document(found.format, rel, raw),
    }


@router.get("/{key}/schemas/{schema}/versions/{name}/telecharger")
async def download_schema_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    schema: str,
    name: str,
) -> Response:
    _found, rel, raw = await _content(
        conn, crypto, workdir, space_id, branch_id, user, key, schema, name
    )
    filename = f"{key.lower()}-{schema}-{name}{PurePosixPath(rel).suffix}"
    return Response(
        content=raw,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
