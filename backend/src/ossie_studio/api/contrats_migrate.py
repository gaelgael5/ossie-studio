"""« Migrer dans l'espace Contrats » (ticket 8557af9d) : une version ou un document
marqué depuis raw devient une version déposée ou un document rédigé. La règle vit dans
`contrats/migrate.py` ; l'écriture va dans le brouillon, comme les autres gestes de
l'espace Contrats (même droit `contrats:write`).

Le contenu copié est celui de l'objet en base (epic « Raw hors du dépôt de travail »,
ticket fe9b62bd) : raw n'est plus versionné, il n'y a plus de tête publiée où le
chercher. La vue dit quel objet migrer ; il est lu en base, puis l'écriture le dépose."""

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
    document_object,
    migrate_document,
    migrate_version,
    version_object,
)
from ossie_studio.contrats.raw import RawContracts, RawKey, db_with_contents
from ossie_studio.deps import ConnDep
from ossie_studio.models import User

router = APIRouter(prefix=contrats_router.prefix)


async def _with_content(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    key: str,
    locate: Callable[[RawContracts, Contract], RawKey | None],
) -> RawContracts:
    """Le raw de l'espace avec le contenu de l'objet à migrer, lu en base (absent : la
    migration le refusera, `contract_migrate_content_missing`)."""

    def in_view(root: Path, raw: RawContracts) -> tuple[RawContracts, RawKey | None]:
        return raw, locate(raw, _require(root, key))

    raw, found = await _read(conn, crypto, workdir, space_id, branch_id, user, in_view)
    return await db_with_contents(conn, space_id, raw, [found] if found is not None else [])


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

    def locate(raw: RawContracts, contract: Contract) -> RawKey | None:
        version = contract.version(name)
        return version_object(raw, contract, version) if version is not None else None

    raw = await _with_content(conn, crypto, workdir, space_id, branch_id, user, key, locate)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"migre la version {name} du contrat {key} dans l'espace Contrats", key,
        lambda root, loaded: migrate_version(root, loaded, key, name), raw,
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

    def locate(_raw: RawContracts, contract: Contract) -> RawKey | None:
        document = contract.document(document_key)
        return document_object(document) if document is not None else None

    raw = await _with_content(conn, crypto, workdir, space_id, branch_id, user, key, locate)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"migre le document {document_key} du contrat {key} dans l'espace Contrats", key,
        lambda root, loaded: migrate_document(root, loaded, key, document_key), raw,
    )  # fmt: skip


__all__ = ["router"]
