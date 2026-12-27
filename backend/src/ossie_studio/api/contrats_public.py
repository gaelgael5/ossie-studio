"""Lien public d'un contrat (ticket docflow a5207031, epic « Diffuser un contrat — PDF et lien
public »).

Deux faces :

- **la diffusion, sur la fiche** (`…/contrats/{clé}/diffusion`) : qui lit le contrat voit si
  un lien est actif, par qui et quand il a été créé ; avec « Contrats : diffuser »
  (`contrats:share`), on crée le lien, on le recopie, on le désactive. Réactiver crée un
  nouveau lien (Gael) : l'ancien reste mort ;
- **la page publique** (`/public/contrats/{secret}`), lue **sans compte** : aucune session
  n'y est lue ni exigée. Elle montre le contrat **tel qu'il est publié** (la branche de base
  de l'espace, jamais un brouillon) : la dernière version publiée par défaut, une autre au
  choix, et le PDF de la version affichée. Une version qui ne se lit pas (fichier
  invalide, copie raw disparue) : la page le dit pour cette version, sans PDF.

Un lien désactivé, un secret inventé ou modifié, un contrat retiré de l'espace ou devenu
non diffusable : la même page « lien inactif », même statut, mêmes en-têtes, rien qui laisse
deviner qu'un contrat existe. Le contrat est retrouvé par sa clé, quel que soit son domaine :
un changement de domaine ne casse pas le lien.

Le secret n'est écrit que dans la base (`contrats/public_links.py`) et masqué dans les
journaux (`logging.py`, `frontend/nginx.conf`) ; la page interdit tout envoi de l'adresse à
un autre site (`Referrer-Policy`), toute ressource extérieure et toute indexation.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import asyncpg
from fastapi import APIRouter, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from ossie_studio.api.branches import WorkdirDep
from ossie_studio.api.common import ContratsRead, ContratsShare
from ossie_studio.api.contrats import attachment_headers
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.contrats_pdf import (
    PdfCacheDep,
    PdfRead,
    pdf_filename,
    pdf_load,
    read_pdf,
)
from ossie_studio.api.governance_common import CryptoDep
from ossie_studio.audit.service import CREATED, DELETED, audited
from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    document_content_path,
    read_content,
    read_contract,
    replacing_contract,
)
from ossie_studio.contrats.pdf import pdf_documents, pdf_renderer
from ossie_studio.contrats.public_links import (
    PUBLIC_PREFIX,
    PublicLink,
    db_active_link,
    db_create_link,
    db_link_by_secret,
    db_link_secret,
    db_revoke_link,
    public_path,
)
from ossie_studio.contrats.public_page import (
    UNREADABLE,
    PublicPage,
    inactive_page_html,
    public_page_html,
    unavailable_page_html,
    version_href,
)
from ossie_studio.contrats.raw import RawContracts, db_raw_contracts, raw_scope
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.referentiels.published import read_published
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError, WorkdirManager

router = APIRouter(prefix=contrats_router.prefix)
public_router = APIRouter(prefix=PUBLIC_PREFIX)

SHARE = "contrats:share"
AUDIT_TYPE = "contract_public_link"


# --- Lecture de l'état publié ------------------------------------------------------------

type _Reader[T] = Callable[[Path, RawContracts], T | None]


async def _published[T](
    conn: asyncpg.Connection,
    crypto: CryptoService,
    manager: WorkdirManager,
    space_id: uuid.UUID,
    fn: _Reader[T],
) -> T | None:
    """`fn` appliquée à l'état publié de l'espace (branche de base), avec son raw ; None
    quand rien n'est publié."""
    raw = await db_raw_contracts(conn, space_id)

    def read(root: Path) -> T | None:
        with raw_scope(raw):
            return fn(root, raw)

    found: T | None = (await read_published(conn, crypto, manager, space_id, read, None)).data
    return found


def _published_contract(root: Path, key: str) -> Contract | None:
    """Le contrat publié de cette clé ; None s'il n'est pas là ou ne se lit pas."""
    try:
        return read_contract(root, key)
    except ContractError:
        return None


# --- Diffusion, sur la fiche -------------------------------------------------------------


async def _check_branch(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID
) -> None:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)


async def _state(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    contract: Contract | None,
    key: str,
) -> dict[str, object]:
    """L'état de la diffusion : publié ou non, lien actif (par qui, quand) ; l'adresse
    seulement pour qui a le droit de diffuser."""
    can_share = SHARE in await load_capabilities(conn, user, space_id)
    link = await db_active_link(conn, space_id, contract.key if contract else key)
    link_payload: dict[str, object] | None = None
    if link is not None:
        link_payload = {
            "created_at": link.created_at.isoformat(),
            "created_by": link.created_by_label,
            "path": public_path(await db_link_secret(conn, crypto, link.id)) if can_share else None,
        }
    return {
        "published": contract is not None,
        "can_share": can_share,
        "link": link_payload,
    }


async def _contract(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    manager: WorkdirManager,
    space_id: uuid.UUID,
    key: str,
) -> Contract | None:
    try:
        return await _published(
            conn, crypto, manager, space_id, lambda root, _raw: _published_contract(root, key)
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.get("/{key}/diffusion")
async def contract_diffusion(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirDep,
    user: ContratsRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """L'état de la diffusion du contrat."""
    await _check_branch(conn, space_id, branch_id)
    contract = await _contract(conn, crypto, manager, space_id, key)
    return await _state(conn, crypto, user, space_id, contract, key)


@router.post("/{key}/diffusion")
async def share_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirDep,
    user: ContratsShare,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    response: Response,
) -> dict[str, object]:
    """Crée le lien public du contrat publié ; un lien déjà actif est rendu tel quel."""
    await _check_branch(conn, space_id, branch_id)
    contract = await _contract(conn, crypto, manager, space_id, key)
    if contract is None:
        raise ApiError("contract_not_published", status_code=409, detail=key)
    if pdf_renderer(contract) is None:
        raise ApiError("contract_share_unsupported", status_code=422, detail=contract.format)
    if await db_active_link(conn, space_id, contract.key) is None:
        try:
            async with audited(
                conn, user, CREATED, AUDIT_TYPE, label=contract.key,
                detail={"contract": contract.key},
            ) as entry:  # fmt: skip
                link = await db_create_link(conn, crypto, space_id, contract.key, user)
                entry.target(link.id, contract.key)
            response.status_code = 201
        except asyncpg.UniqueViolationError:
            pass  # créé au même instant par une autre requête : c'est celui-là
    return await _state(conn, crypto, user, space_id, contract, key)


@router.delete("/{key}/diffusion")
async def unshare_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirDep,
    user: ContratsShare,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Désactive le lien public : son adresse ne montre plus rien du contrat, et ne revit
    pas (réactiver crée une autre adresse)."""
    await _check_branch(conn, space_id, branch_id)
    contract = await _contract(conn, crypto, manager, space_id, key)
    link = await db_active_link(conn, space_id, contract.key if contract else key)
    if link is not None:
        async with audited(
            conn, user, DELETED, AUDIT_TYPE, link.id, label=link.contract_key,
            detail={"contract": link.contract_key},
        ):  # fmt: skip
            await db_revoke_link(conn, link.id, user)
    return await _state(conn, crypto, user, space_id, contract, key)


# --- Page publique, sans compte ----------------------------------------------------------

# Aucune ressource extérieure, aucun script, aucun formulaire, jamais dans un cadre ;
# l'adresse (qui porte le secret) n'est envoyée à aucun autre site ; pas de cache ni
# d'indexation.
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; base-uri 'none';"
        " form-action 'none'; frame-ancestors 'none'"
    ),
}


def _inactive() -> HTMLResponse:
    return HTMLResponse(inactive_page_html(), status_code=404, headers=_HEADERS)


def _unavailable() -> HTMLResponse:
    return HTMLResponse(unavailable_page_html(), status_code=503, headers=_HEADERS)


@dataclass(frozen=True)
class _Shown:
    """La version publiée à montrer (`found`), ou le contrat seul quand la version demandée
    n'est pas publiée (`found` None)."""

    contract: Contract
    found: PdfRead | None


def _shown(root: Path, raw: RawContracts, key: str, version: str) -> _Shown | None:
    # Contrat associé à un autre (ticket 551113b9, décision de Gael du 18/12/2026) : le lien,
    # rangé en base sous la clé absorbée, sert le contrat publié qui déclare la remplacer.
    # Seulement ici, sur la page publique : la diffusion d'une fiche reste celle de sa clé.
    contract = _published_contract(root, key) or replacing_contract(root, key)
    if contract is None or pdf_renderer(contract) is None or not contract.versions:
        return None
    # La version se désigne par sa référence (nom et vue, `1.0@partenaires`) : son nom seul
    # ne la retrouve pas quand elle a une vue (ticket D3).
    ref = version or contract.versions[-1].ref
    if contract.version(ref) is None:
        return _Shown(contract, None)
    return _Shown(contract, read_pdf(root, raw, contract.key, ref))


async def _public_read(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    manager: WorkdirManager,
    link: PublicLink,
    version: str,
) -> _Shown | None:
    return await _published(
        conn, crypto, manager, link.space_id,
        lambda root, raw: _shown(root, raw, link.contract_key, version),
    )  # fmt: skip


type _Then = Callable[[PublicLink, Contract, PdfRead], Awaitable[Response]]


async def _serve(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    manager: WorkdirManager,
    secret: str,
    version: str,
    then: _Then,
) -> Response:
    link = await db_link_by_secret(conn, secret)
    if link is None:
        return _inactive()
    try:
        shown = await _public_read(conn, crypto, manager, link, version)
    except (WorkdirError, ApiError):
        # Forge injoignable, version illisible : rien du contrat, rien de l'erreur.
        return _unavailable()
    if shown is None:
        return _inactive()
    if shown.found is None:
        if not version:
            # La page sans version est la cible de la redirection : n'y renvoyer jamais.
            return _inactive()
        # Version non publiée (retirée, adresse modifiée) : la dernière publiée.
        return RedirectResponse(public_path(secret), status_code=303, headers=_HEADERS)
    return await then(link, shown.contract, shown.found)


@public_router.get("/{secret}")
async def public_contract(
    conn: ConnDep, crypto: CryptoDep, manager: WorkdirDep, secret: str, version: str = ""
) -> Response:
    """La page publique du contrat."""

    async def page(link: PublicLink, contract: Contract, found: PdfRead) -> Response:
        loaded = await pdf_load(conn, link.space_id, found)
        try:
            source, readable = loaded.source(draft=False), True
        except ContractError:
            # Version illisible ou copie disparue : la page le dit pour cette version, sans
            # détail technique et sans PDF ; les autres versions restent au choix.
            source, readable = loaded.source(draft=False, content=UNREADABLE), False
        html = public_page_html(
            PublicPage(
                source=source,
                description=contract.description,
                versions=contract.versions,
                base=public_path(secret),
                pdf=readable,
            )
        )
        return HTMLResponse(html, headers=_HEADERS)

    return await _serve(conn, crypto, manager, secret, version, page)


@public_router.get("/{secret}/pdf")
async def public_contract_pdf(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirDep,
    cache: PdfCacheDep,
    secret: str,
    version: str = "",
) -> Response:
    """Le PDF de la version affichée, tel que publié (jamais « Brouillon »)."""

    async def pdf(link: PublicLink, contract: Contract, found: PdfRead) -> Response:
        loaded = await pdf_load(conn, link.space_id, found)
        try:
            source = loaded.source(draft=False)
        except ContractError:
            # Pas de PDF pour une version illisible : sa page le dit.
            base = public_path(secret)
            where = version_href(base, found.version.ref)
            return RedirectResponse(where, status_code=303, headers=_HEADERS)
        # Le même PDF que la fiche d'une vue sans modification : partagé (ticket 8fd811ef).
        content = await cache.pdf(source)
        filename = pdf_filename(contract.key, found.version.ref)
        return Response(
            content=content,
            media_type="application/pdf",
            headers={**_HEADERS, "Content-Disposition": f'attachment; filename="{filename}"'},
        )

    return await _serve(conn, crypto, manager, secret, version, pdf)


def _attachment(
    root: Path, raw: RawContracts, key: str, version: str, document: str
) -> tuple[str, bytes] | None:
    """Un fichier joint que la page publique de la version montre, tel que publié : un
    document du contrat entier ou de cette version, rien d'autre ; None sinon."""
    contract = _published_contract(root, key) or replacing_contract(root, key)
    if contract is None or pdf_renderer(contract) is None or not contract.versions:
        return None
    ref = version or contract.versions[-1].ref
    if contract.version(ref) is None:
        return None
    found = next(
        (d for d in pdf_documents(contract, ref) if d.key == document and d.attached), None
    )
    rel = document_content_path(root, raw, contract, found) if found is not None else None
    data = read_content(root, raw, rel) if rel else None
    return (found.file, data) if found is not None and data is not None else None


@public_router.get("/{secret}/fichier")
async def public_contract_attachment(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirDep,
    secret: str,
    document: str,
    version: str = "",
) -> Response:
    """Un fichier joint de la version affichée (Gael, 24/12/2026), tel que publié, en pièce
    jointe : la page publique le propose au téléchargement. Un fichier que la page ne montre
    pas : la page « lien inactif », comme pour tout ce qui n'est pas diffusé."""
    link = await db_link_by_secret(conn, secret)
    if link is None:
        return _inactive()
    try:
        found = await _published(
            conn, crypto, manager, link.space_id,
            lambda root, raw: _attachment(root, raw, link.contract_key, version, document),
        )  # fmt: skip
    except (WorkdirError, ApiError):
        return _unavailable()
    if found is None:
        return _inactive()
    name, data = found
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={**_HEADERS, **attachment_headers(name)},
    )
