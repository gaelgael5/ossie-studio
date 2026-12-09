"""Télécharger le PDF d'une version de contrat (ticket docflow 93a2df79, epic « Diffuser un
contrat — PDF et lien public »).

Toute personne qui peut lire le contrat (`contrats:read`) télécharge le PDF de chaque
version depuis la fiche. Le PDF est produit ici, sur le serveur, à partir de la vue de la
personne : lu dans un brouillon non publié, il porte « Brouillon » sur chaque page. Le
mécanisme ne dépend pas du format (`contrats/pdf/`) ; un format sans rendu de contenu (un
contrat d'API, aujourd'hui) est refusé : « contract_pdf_unsupported »."""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import asyncpg
from fastapi import APIRouter, Response

from ossie_studio.api.common import ContratsRead
from ossie_studio.api.contrats import _error, _raw_bytes, _read, _require, _states
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.format import (
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    contract_path,
    document_content_path,
    manifest_path,
    read_content,
)
from ossie_studio.contrats.pdf import (
    PdfContent,
    PdfDocument,
    PdfSource,
    pdf_documents,
    pdf_renderer,
    render_pdf,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.deps import ConnDep

router = APIRouter(prefix=contrats_router.prefix)

_CHANGED = ("created", "modified")


@dataclass(frozen=True)
class PdfRead:
    """Ce que la vue donne, avant de charger les documents raw et de mettre en pages."""

    contract: Contract
    version: ContractVersion
    content: PdfContent
    raw: RawContracts
    documents: tuple[tuple[ContractDocument, str | None, bytes | None], ...]


def read_pdf(root: Path, raw: RawContracts, key: str, name: str) -> PdfRead:
    contract = _require(root, key)
    renderer = pdf_renderer(contract)
    if renderer is None:
        raise _error(ContractError("contract_pdf_unsupported", contract.format))
    version = contract.version(name)
    if version is None:
        raise _error(ContractError("contract_version_not_found", name))
    try:
        content = renderer(root, contract, name)
    except ContractError as exc:
        raise _error(exc) from None
    documents = []
    for document in pdf_documents(contract, name):
        rel = document_content_path(root, raw, contract, document)
        documents.append((document, rel, read_content(root, raw, rel) if rel else None))
    return PdfRead(contract, version, content, raw, tuple(documents))


def _is_draft(states: dict[str, str], found: PdfRead) -> bool:
    """Le PDF est tiré d'un brouillon quand ce qu'il montre y est créé ou modifié : le
    contenu de la version, un de ses documents, ou le manifeste — qui porte la note et la
    date de la dernière version, et qui est créé avec un contrat neuf. Le manifeste modifié
    ne touche pas une version figée : sa note et sa date ne changent plus."""
    contract, version = found.contract, found.version
    changed = {path for path, state in states.items() if state in _CHANGED}
    manifest = manifest_path(contract.domain, contract.key)
    if states.get(manifest) == "created":
        return True
    if contract.versions[-1].name == version.name and manifest in changed:
        return True
    if version.content and contract_path(contract, version.content) in changed:
        return True
    return any(rel in changed for _d, rel, _data in found.documents if rel)


def pdf_filename(key: str, name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", f"{key.lower()}-{name}") + ".pdf"


async def pdf_source(
    conn: asyncpg.Connection, space_id: uuid.UUID, found: PdfRead, *, draft: bool
) -> PdfSource:
    """Tout ce que le PDF montre : la lecture de la vue, et le texte des documents (une
    copie raw est lue en base après la lecture de la vue)."""
    documents = []
    for document, rel, data in found.documents:
        loaded = await _raw_bytes(conn, space_id, found.raw, rel, data) if rel else None
        text = loaded.decode("utf-8", errors="replace") if loaded is not None else None
        documents.append(PdfDocument(document.subject, text))
    return PdfSource(
        contract=found.contract,
        version=found.version,
        content=found.content,
        documents=tuple(documents),
        draft=draft,
    )


@router.get("/{key}/versions/{name}/pdf")
async def download_version_pdf(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> Response:
    """Le PDF de la version `name`, en pièce jointe."""
    found = await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, raw: read_pdf(root, raw, key, name),
    )  # fmt: skip
    draft = _is_draft(await _states(conn, workdir, branch_id), found)
    source = await pdf_source(conn, space_id, found, draft=draft)
    # La mise en pages prend du calcul : hors de la boucle des requêtes.
    pdf = await asyncio.to_thread(render_pdf, source)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{pdf_filename(key, name)}"'},
    )
