"""Télécharger le PDF d'une version de contrat (ticket docflow 93a2df79, epic « Diffuser un
contrat — PDF et lien public » ; contrats d'API : ticket 4fe25600).

Toute personne qui peut lire le contrat (`contrats:read`) télécharge le PDF de chaque
version depuis la fiche. Le PDF est produit ici, sur le serveur, à partir de la vue de la
personne : lu dans un brouillon non publié, il porte « Brouillon » sur chaque page. Le
mécanisme ne dépend pas du format (`contrats/pdf/`) ; un format sans rendu de contenu est
refusé : « contract_pdf_unsupported ».

La lecture se fait en deux temps : la vue donne le contrat, la version et ce qui s'y lit
(`read_pdf`) ; puis ce qui est en base est chargé (`pdf_load`) — la copie raw d'une version
marquée depuis raw, les documents marqués depuis raw, et la date à laquelle la collecte a
changé chaque copie raw (« mise à jour le » d'une version marquée depuis raw). Une version
dont le contenu ne se lit pas lève ContractError en finissant (`PdfLoaded.source`)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import asyncpg
from fastapi import APIRouter, Depends, Request, Response

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import ContratsRead
from ossie_studio.api.contrats import _error, _raw_bytes, _read, _require, _states
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    contract_path,
    document_content_path,
    manifest_path,
    read_content,
    read_contract,
    version_content_path,
)
from ossie_studio.contrats.pdf import (
    DocumentPdfSource,
    PdfContent,
    PdfDocument,
    PdfSource,
    PendingContent,
    pdf_documents,
    pdf_renderer,
)
from ossie_studio.contrats.pdf.cache import PdfCache
from ossie_studio.contrats.raw import RawContracts, RawKey, split_raw_path
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.sources.raw_store import db_get_raw_objects
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix=contrats_router.prefix)


def get_pdf_cache(request: Request) -> PdfCache:
    """Les PDF déjà produits (ticket 8fd811ef), partagés par la fiche et le lien public."""
    cache: PdfCache = request.app.state.pdf_cache
    return cache


PdfCacheDep = Annotated[PdfCache, Depends(get_pdf_cache)]

_CHANGED = ("created", "modified")


@dataclass(frozen=True)
class PdfRead:
    """Ce que la vue donne, avant de charger ce qui est en base et de mettre en pages."""

    contract: Contract
    version: ContractVersion
    content: PendingContent
    raw: RawContracts
    documents: tuple[tuple[ContractDocument, str | None, bytes | None], ...]
    # Les versions marquées depuis raw et leur copie : leur « mise à jour le » est la date
    # à laquelle la collecte a changé cette copie pour la dernière fois.
    raw_versions: tuple[tuple[str, RawKey], ...] = ()


def read_pdf(root: Path, raw: RawContracts, key: str, name: str) -> PdfRead:
    """La lecture dans la vue. Ne lève que pour un format sans PDF ou une version
    inconnue : une version qui ne se lit pas lève en finissant (`PdfLoaded.source`)."""
    contract = _require(root, key)
    reader = pdf_renderer(contract)
    if reader is None:
        raise _error(ContractError("contract_pdf_unsupported", contract.format))
    version = contract.version(name)
    if version is None:
        raise _error(ContractError("contract_version_not_found", name))
    documents = []
    for document in pdf_documents(contract, name):
        rel = document_content_path(root, raw, contract, document)
        # Un fichier joint n'est pas lu : le PDF le cite par son nom.
        data = read_content(root, raw, rel) if rel and not document.attached else None
        documents.append((document, rel, data))
    return PdfRead(
        contract,
        version,
        reader(root, raw, contract, name),
        raw,
        tuple(documents),
        _raw_versions(root, raw, contract),
    )


def _raw_versions(
    root: Path, raw: RawContracts, contract: Contract
) -> tuple[tuple[str, RawKey], ...]:
    found = []
    for version in contract.versions:
        if version.deposited or version.written:
            continue
        rel = version_content_path(root, raw, contract, version)
        where = split_raw_path(rel) if rel else None
        if where is not None:
            found.append((version.name, where))
    return tuple(found)


def _is_draft(states: dict[str, str], found: PdfRead) -> bool:
    """Le PDF est tiré d'un brouillon quand ce qu'il montre y est créé ou modifié : le
    contenu de la version (fichier écrit ou déposé, Swagger 2.0 d'origine), un de ses
    documents, ou le manifeste — créé avec un contrat neuf. Pour un contrat de fichiers, le
    manifeste modifié ne touche que la dernière version (sa note et sa date) : une version
    figée ne change plus. Pour un contrat d'API, il porte aussi ce que montre chaque version
    (les schémas complémentaires, la date de chaque dépôt) : modifié, il marque le PDF."""
    contract, version = found.contract, found.version
    changed = {path for path, state in states.items() if state in _CHANGED}
    manifest = manifest_path(contract.domain, contract.key)
    if states.get(manifest) == "created":
        return True
    if manifest in changed and (
        contract.versions[-1].name == version.name or contract.format != FORMAT_FILES
    ):
        return True
    for inner in (version.content, version.file, version.original):
        if inner and contract_path(contract, inner) in changed:
            return True
    return any(rel in changed for _d, rel, _data in found.documents if rel)


def _description_may_differ(states: dict[str, str], found: PdfRead) -> bool:
    """Le manifeste modifié dans le brouillon : sa description a pu changer (ticket
    2a5ac812). Elle est celle du contrat, montrée par le PDF de chaque version ; une version
    figée d'un contrat de fichiers, que `_is_draft` ne marque pas pour un manifeste modifié,
    porte donc « Brouillon » si la description diffère de celle publiée."""
    contract = found.contract
    return states.get(manifest_path(contract.domain, contract.key)) == "modified"


def _published_description(root: Path, _raw: RawContracts, key: str) -> str | None:
    """La description du contrat dans l'état publié ; None s'il ne s'y lit pas."""
    try:
        contract = read_contract(root, key)
    except ContractError:
        return None
    return contract.description if contract is not None else None


def pdf_filename(key: str, name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", f"{key.lower()}-{name}") + ".pdf"


@dataclass(frozen=True)
class PdfLoaded:
    """Tout ce que le PDF montre, chargé : il ne reste qu'à finir le contenu."""

    contract: Contract  # versions marquées depuis raw datées de leur collecte
    version: ContractVersion
    documents: tuple[PdfDocument, ...]
    content: PendingContent
    data: bytes | None

    def source(self, *, draft: bool, content: PdfContent | None = None) -> PdfSource:
        """La source du PDF. Lève ContractError si le contenu de la version ne se lit pas,
        sauf si un autre contenu est donné à sa place (`content`)."""
        return PdfSource(
            contract=self.contract,
            version=self.version,
            content=content if content is not None else self.content.finish(self.data),
            documents=self.documents,
            draft=draft,
        )


async def pdf_load(conn: asyncpg.Connection, space_id: uuid.UUID, found: PdfRead) -> PdfLoaded:
    """Charge ce que la vue ne porte pas : le texte des documents et le contenu de la
    version lus en base (copies raw), les dates des versions marquées depuis raw."""
    documents = []
    for document, rel, data in found.documents:
        if document.attached:
            documents.append(
                PdfDocument(document.subject, None, key=document.key, file=document.file)
            )
            continue
        loaded = await _raw_bytes(conn, space_id, found.raw, rel, data) if rel else None
        text = loaded.decode("utf-8", errors="replace") if loaded is not None else None
        documents.append(PdfDocument(document.subject, text, key=document.key))
    pending = found.content
    data = (
        await _raw_bytes(conn, space_id, found.raw, pending.rel, pending.found)
        if pending.rel
        else None
    )
    contract = await _dated(conn, space_id, found)
    version = contract.version(found.version.ref) or found.version
    return PdfLoaded(contract, version, tuple(documents), pending, data)


async def pdf_source(
    conn: asyncpg.Connection, space_id: uuid.UUID, found: PdfRead, *, draft: bool
) -> PdfSource:
    """La source du PDF. Lève ContractError si le contenu de la version ne se lit pas."""
    return (await pdf_load(conn, space_id, found)).source(draft=draft)


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _dated(conn: asyncpg.Connection, space_id: uuid.UUID, found: PdfRead) -> Contract:
    """Le contrat, ses versions marquées depuis raw datées du jour où la collecte a changé
    leur copie (la collecte ne touche pas la date d'une copie inchangée)."""
    if not found.raw_versions:
        return found.contract
    paths: dict[str, list[str]] = {}
    for _name, (source, path) in found.raw_versions:
        paths.setdefault(source, []).append(path)
    collected: dict[RawKey, str] = {}
    for source, wanted in paths.items():
        for path, obj in (await db_get_raw_objects(conn, space_id, source, wanted)).items():
            collected[(source, path)] = _utc(obj.current.collected_at)
    dates = {name: collected[key] for name, key in found.raw_versions if key in collected}
    versions = tuple(
        replace(v, updated_at=dates[v.name]) if v.name in dates else v
        for v in found.contract.versions
    )
    return replace(found.contract, versions=versions)


@router.get("/{key}/versions/{name}/pdf")
async def download_version_pdf(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    cache: PdfCacheDep,
    key: str,
    name: str,
) -> Response:
    """Le PDF de la version `name`, en pièce jointe."""
    found = await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, raw: read_pdf(root, raw, key, name),
    )  # fmt: skip
    states = await _states(conn, workdir, branch_id)
    draft = _is_draft(states, found)
    if not draft and _description_may_differ(states, found):
        published = await _read(
            conn, crypto, workdir, space_id, branch_id, user,
            lambda root, raw: _published_description(root, raw, key), published=True,
        )  # fmt: skip
        draft = published != found.contract.description
    try:
        source = await pdf_source(conn, space_id, found, draft=draft)
    except ContractError as exc:
        raise _error(exc) from None
    # Déjà produit pour le même contenu : resservi (ticket 8fd811ef) ; sinon mis en pages
    # hors de la boucle des requêtes.
    pdf = await cache.pdf(source)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{pdf_filename(key, name)}"'},
    )


# --- Le PDF d'un document seul (Gael, 24/12/2026) --------------------------------------------
#
# « Je voudrais pouvoir le télécharger en pdf » : un document du contrat (rédigé ou marqué
# depuis raw) se télécharge aussi seul, en PDF, depuis la fiche et l'espace Documentation.
# Décision de Gael : un en-tête (le sujet du document, le contrat, la version qu'il désigne
# et sa date), et « Brouillon » sur chaque page quand il est lu dans un brouillon non
# publié, comme le PDF d'une version. Il ne dépend pas du format du contrat : un document
# est du markdown, quel que soit le format.


@dataclass(frozen=True)
class DocumentPdfRead:
    """Ce que la vue donne du document : son contrat, son fichier et ce qui s'y lit (une
    copie raw n'est pas chargée dans la vue, elle est lue en base ensuite)."""

    contract: Contract
    document: ContractDocument
    raw: RawContracts
    rel: str | None
    data: bytes | None


def read_document_pdf(
    root: Path, raw: RawContracts, key: str, document_key: str
) -> DocumentPdfRead:
    contract = _require(root, key)
    document = contract.document(document_key)
    if document is None:
        raise _error(ContractError("contract_document_not_found", document_key))
    rel = document_content_path(root, raw, contract, document)
    data = read_content(root, raw, rel) if rel and not document.attached else None
    return DocumentPdfRead(contract, document, raw, rel, data)


def _heading(contract: Contract | None, document_key: str) -> tuple[str, str, str] | None:
    """Ce que l'en-tête du PDF d'un document lit dans le manifeste : le nom du contrat, le
    sujet du document et la version qu'il désigne ; None sans ce document."""
    document = contract.document(document_key) if contract is not None else None
    if contract is None or document is None:
        return None
    return contract.name, document.subject, document.version


def _published_heading(
    root: Path, _raw: RawContracts, key: str, document_key: str
) -> tuple[str, str, str] | None:
    try:
        return _heading(read_contract(root, key), document_key)
    except ContractError:
        return None


async def _document_updated_at(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    found: DocumentPdfRead,
) -> str:
    """L'instant (UTC) de la dernière modification publiée du document : pour un document
    marqué depuis raw, celui où la collecte a changé sa copie ; pour un document rédigé,
    celui du dernier commit publié qui touche son fichier (lu dans la copie locale de la
    branche, sans contacter la forge d'ordinaire). Vide s'il ne se lit pas : le PDF se
    produit sans date plutôt que de ne pas se produire."""
    if found.rel is None:
        return ""
    where = split_raw_path(found.rel)
    if where is not None:
        source, path = where
        obj = (await db_get_raw_objects(conn, space_id, source, [path])).get(path)
        return _utc(obj.current.collected_at) if obj is not None else ""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        return ""
    try:
        space, username, token = await space_credentials(conn, crypto, space_id)
        commits = await workdir.file_history(
            space.id, branch.git_ref, space.repo_url, username, token, found.rel, 1
        )
        return _utc(datetime.fromisoformat(commits[0].date)) if commits else ""
    except (ApiError, WorkdirError, ValueError):
        return ""


@router.get("/{key}/documents/{document_key}/pdf")
async def download_document_pdf(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    cache: PdfCacheDep,
    key: str,
    document_key: str,
) -> Response:
    """Le PDF d'un document du contrat, en pièce jointe. Un document dont le texte ne se
    lit pas (fichier rédigé manquant, copie raw disparue) est refusé :
    « contract_document_unavailable »."""
    found = await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, raw: read_document_pdf(root, raw, key, document_key),
    )  # fmt: skip
    if found.document.attached:
        # Un fichier joint se télécharge tel quel (`…/fichier`), sans PDF.
        raise ApiError("contract_document_attached", status_code=409, detail=document_key)
    data = await _raw_bytes(conn, space_id, found.raw, found.rel, found.data) if found.rel else None
    if data is None:
        raise ApiError("contract_document_unavailable", status_code=409, detail=document_key)
    states = await _states(conn, workdir, branch_id)
    contract = found.contract
    manifest = manifest_path(contract.domain, contract.key)
    changed = {path for path, state in states.items() if state in _CHANGED}
    # Lu dans un brouillon : un contrat créé, le fichier du document créé ou modifié, ou
    # un en-tête (nom du contrat, sujet, version désignée) qui diffère de l'état publié.
    draft = states.get(manifest) == "created" or found.rel in changed
    if not draft and states.get(manifest) == "modified":
        published = await _read(
            conn, crypto, workdir, space_id, branch_id, user,
            lambda root, raw: _published_heading(root, raw, key, document_key), published=True,
        )  # fmt: skip
        draft = published != _heading(contract, document_key)
    updated_at = (
        ""
        if draft
        else await _document_updated_at(conn, crypto, workdir, space_id, branch_id, found)
    )
    source = DocumentPdfSource(
        contract=contract,
        document=found.document,
        text=data.decode("utf-8", errors="replace"),
        updated_at=updated_at,
        draft=draft,
    )
    pdf = await cache.document_pdf(source)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{pdf_filename(key, document_key)}"'
        },
    )
