"""« Migrer dans l'espace Contrats » (ticket 8557af9d) : une version ou un document
marqué depuis raw devient une version déposée ou un document rédigé. La règle vit dans
`contrats/migrate.py` ; l'écriture va dans le brouillon, comme les autres gestes de
l'espace Contrats (même droit `contrats:write`)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter

from ossie_studio.api.common import ContratsWrite
from ossie_studio.api.contrats import _read, _require, _write
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.format import Contract
from ossie_studio.contrats.migrate import (
    Content,
    document_content,
    migrate_document,
    migrate_version,
    version_content,
)
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.settle import branch_access
from ossie_studio.models import User

router = APIRouter(prefix=contrats_router.prefix)


async def _published(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    key: str,
    locate: Callable[[Path, Contract], Content | None],
) -> Content | None:
    """Le contenu à migrer pris à la tête publiée, seulement s'il manque dans la vue
    (source supprimée dans le brouillon, pas encore publiée)."""

    def in_view(root: Path) -> tuple[Contract, bool]:
        contract = _require(root, key)
        return contract, locate(root, contract) is not None

    contract, present = await _read(conn, crypto, workdir, space_id, branch_id, user, in_view)
    if present:
        return None
    access = await branch_access(conn, crypto, space_id, branch_id)
    async with workdir.manager.read_copy(
        space_id, access.slug, access.repo_url, access.read_username, access.read_token
    ) as (copy, _env, _head):
        return locate(copy, contract)


@router.post("/{key}/versions/{name}/migrate")
async def migrate_version_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> dict[str, object]:
    """La version marquée depuis raw devient une version déposée, au contenu actuel."""

    def locate(root: Path, contract: Contract) -> Content | None:
        version = contract.version(name)
        if version is None or version.deposited:
            return None
        return version_content(root, contract, version)

    fallback = await _published(conn, crypto, workdir, space_id, branch_id, user, key, locate)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"migre la version {name} du contrat {key} dans l'espace Contrats", key,
        lambda root: migrate_version(root, key, name, fallback),
    )  # fmt: skip


@router.post("/{key}/documents/{document_key}/migrate")
async def migrate_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    document_key: str,
) -> dict[str, object]:
    """Le document marqué depuis raw devient un document rédigé, au contenu actuel."""

    def locate(root: Path, contract: Contract) -> Content | None:
        document = contract.document(document_key)
        if document is None or document.written:
            return None
        return document_content(root, document)

    fallback = await _published(conn, crypto, workdir, space_id, branch_id, user, key, locate)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"migre le document {document_key} du contrat {key} dans l'espace Contrats", key,
        lambda root: migrate_document(root, key, document_key, fallback),
    )  # fmt: skip


__all__ = ["router"]
