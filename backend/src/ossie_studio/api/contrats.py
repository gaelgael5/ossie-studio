"""L'espace Contrats : liste, fiche, création, dépôt d'une version, documents (ticket
docflow 872a2cd7, epic « Contrats — espace Contrats et formats GraphQL / WSDL »).

Gael : « l'upload des contrats doit se faire dans ce nouvel espace Contrats » ; « dans
contrat on peut uploader des contrats et les documenter ». Le format des fichiers est
celui de `contrats.format` (ticket c6725ef9). Les écritures vont dans le brouillon de
la personne, sur toute branche ; **un fichier déposé ne produit rien dans raw** (aucune
collecte). Capacités : `contrats:read` pour lire, `contrats:write` pour écrire (ticket
68127c0e).

Une version ou un document marqué depuis raw se lit en base (epic « Raw hors du dépôt de
travail », ticket fe9b62bd) : la cible (`cartographie_target`) porte le raw de l'espace
(`contrats/raw.py`), chaque lecture et écriture le reçoit ; un contenu à montrer est lu
en base après la lecture de la vue (`_raw_bytes`), sans tenir la vue pendant ce temps.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Form, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import ContratsRead, ContratsWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.contrats.code_origin import CodeOrigin, read_code_origin, version_from_code
from ossie_studio.contrats.compare import (
    MAX_COMPARED,
    STATUS_NO_VERSION,
    STATUS_OK,
    STATUS_UNAVAILABLE,
    STATUS_UNREADABLE,
    Compared,
    comparison_payload,
)
from ossie_studio.contrats.compare_read import COMPARABLE_FORMATS, read_methods
from ossie_studio.contrats.domains import (
    delete_empty_domain,
    domain_label,
    ensure_domain_file,
    list_domains,
    resolve_create_domain,
    save_domain_links,
)
from ossie_studio.contrats.exposure_naming import db_exposure_naming, recognized_by_key
from ossie_studio.contrats.format import (
    ATTACHMENT_MAX_BYTES,
    CONTRATS_DIR,
    FORMAT_AVRO,
    FORMAT_GRAPHQL,
    FORMAT_OPENAPI,
    FORMAT_WSDL,
    FORMATS,
    Contract,
    ContractDocument,
    ContractError,
    Exposure,
    add_document,
    attach_document,
    attachment_name,
    check_contract,
    check_deposit,
    converted_deposit,
    delete_contract,
    deposit_version,
    document_content_path,
    domain_slug,
    expose_version,
    exposed_version,
    exposures,
    is_valid_document_key,
    is_valid_version_ref,
    manifest_path,
    move_contract,
    next_version_name,
    propose_version,
    raw_contract_format,
    read_content,
    read_contract,
    read_contracts,
    received_format,
    remove_document,
    remove_version,
    replace_attachment,
    require_view,
    save_contract,
    save_document_text,
    source_exists,
    source_manifest_path,
    suggest_exposed_name,
    utc_now,
    version_content_path,
    version_label,
)
from ossie_studio.contrats.messages import latest_technology
from ossie_studio.contrats.operations import (
    ContractIndex,
    FlowUse,
    contract_data_files,
    contract_reading,
    flow_uses,
)
from ossie_studio.contrats.owner import resolve_owner, resolve_owner_unread
from ossie_studio.contrats.pdf import pdf_renderer
from ossie_studio.contrats.pdf.avro import AvroView, avro_view
from ossie_studio.contrats.pdf.graphql import GraphqlView, graphql_view
from ossie_studio.contrats.pdf.wsdl import WsdlView, wsdl_view
from ossie_studio.contrats.raw import RawContracts, db_with_contents, split_raw_path
from ossie_studio.contrats.schema_model import SCHEMA_FORMATS
from ossie_studio.contrats.schemas import flow_payload, schemas_payload
from ossie_studio.contrats.source_owner_sync import (
    apply_source_owner,
    owner_resolver,
    source_contracts,
)
from ossie_studio.contrats.tags import inherited_tags, resolve_tags, tags_payload, vocabulary
from ossie_studio.contrats.url_fetch import masked_url
from ossie_studio.contrats.views import ContractView, find_view, read_views
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.forges.source_links import source_forge_linker
from ossie_studio.models import User
from ossie_studio.parsers import avro, graphql, openapi, wsdl
from ossie_studio.parsers.base import ParserError
from ossie_studio.parsers.openapi_full import readable_contract
from ossie_studio.problems import Problem
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources.explorer_service import ensure_index
from ossie_studio.sources.source_owner import (
    owner_for_existing_contract,
    owner_for_new_contract,
    source_contract_domain,
    valid_source_owner,
)
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/contrats")

# Un contrat d'API pèse quelques centaines de Ko ; au-delà, c'est une erreur.
MAX_VERSION_BYTES = 5_000_000
MAX_DOCUMENT_BYTES = 1_000_000
# Tags posés sur un contrat : une poignée en pratique ; au-delà, une erreur.
MAX_TAGS = 100

# Code d'erreur → statut HTTP (les autres : 422).
_STATUS = {
    "contract_not_found": 404,
    "contract_version_not_found": 404,
    "contract_document_not_found": 404,
    "contract_attachment_too_large": 413,
    "contract_document_not_attached": 409,
    "contract_key_duplicate": 409,
    "contract_document_duplicate": 409,
    "contract_domain_taken": 409,
    "contract_domain_not_found": 404,
    "contract_domain_not_empty": 409,
    "contract_domain_link_invalid": 422,
    "contract_version_taken": 409,
    "contract_version_already_exposed": 409,
    # Propriétaire choisi sans lire la cartographie (ticket 518727da).
    "forbidden": 403,
    "contract_version_frozen": 409,
    "contract_files_item_not_found": 404,
    # Vues des contrats (ticket 9cfc2116).
    "contract_view_not_found": 404,
    "contract_view_duplicate": 409,
}


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    name: str
    format: str
    # Domaine du contrat (Gael, 07/12/2026) : libellé libre, slugifié ; obligatoire.
    domain: str


class DomainBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str


class NewDomainBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le libellé saisi (Gael, 07/12/2026) ; le domaine est son slug.
    label: str


class DomainLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(default="", max_length=200)
    url: str = Field(max_length=2000)


class DomainLinksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Toute la liste, dans l'ordre (Gael, 07/12/2026 : liens d'un domaine) ; vide : aucun.
    links: list[DomainLinkBody] = Field(default_factory=list, max_length=100)


class RenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


class FileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = ""
    content: str = ""


class DepositBody(FileBody):
    replace: bool = False
    # Version par URL protégée par un portail SSO (ticket 88b24cc4) : le fichier déposé
    # après « Ouvrir » garde l'URL ; vide = celle de la version remplacée, s'il y en a.
    url: str = ""


class DocumentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    subject: str
    version: str = ""
    # Document marqué depuis raw (ticket 072448de) : la source et le chemin du
    # markdown collecté ; vides pour un document rédigé.
    source: str = ""
    path: str = ""


class ExposeBody(BaseModel):
    """Exposer un contrat collecté : comme version d'un contrat existant, ou d'un
    contrat créé du même coup (`create`, avec son nom ; le format est celui du contrat
    collecté)."""

    model_config = ConfigDict(extra="forbid")
    key: str
    version: str
    source: str
    path: str
    create: bool = False
    # Domaine du contrat créé du même coup (`create`), obligatoire alors ; ignoré sinon.
    domain: str = ""
    name: str = ""
    # La vue de la version (ticket 9cfc2116), clé d'une vue du format ; vide : aucune.
    view: str = ""
    # Propriétaire du contrat créé (`create`, ticket 83d5fc46) : celui de la source prérempli
    # par la fenêtre, modifiable ou vidé ; absent, celui de la source. Ignoré vers un contrat
    # existant, qui prend celui de la source seulement s'il n'en a pas.
    owner: str | None = None


class DocumentUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str
    version: str = ""


class TagsBody(BaseModel):
    """Les tags gouvernés du contrat, liste entière (ticket c4377242)."""

    model_config = ConfigDict(extra="forbid")
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS)


class OwnerBody(BaseModel):
    """Le propriétaire du contrat (ticket 1ec36a9e) : « type/CLÉ », ou None pour le retirer."""

    model_config = ConfigDict(extra="forbid")
    owner: str | None = Field(default=None, max_length=300)


class SourceOwnerBody(BaseModel):
    """Le nouveau propriétaire d'une source reporté sur les contrats cochés (ticket a7e882d1) :
    « type/CLÉ », ou vide pour le retirer."""

    model_config = ConfigDict(extra="forbid")
    source: str = Field(max_length=200)
    owner: str = Field(default="", max_length=300)
    # Les contrats exposés depuis la source se comptent par dizaines au plus.
    keys: list[str] = Field(default_factory=list, max_length=1000)


class DescriptionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Markdown libre ; vide retire la description. Borne large : un texte, pas un document.
    description: str = Field(default="", max_length=20000)


class DocumentTextBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


def _error(exc: ContractError) -> ApiError:
    extra: dict[str, object] = {"detail": exc.detail} if exc.detail else {}
    if exc.code == "contract_version_taken":
        extra["version"] = exc.detail  # message partagé avec l'onglet d'une source
    return ApiError(exc.code, status_code=_STATUS.get(exc.code, 422), **extra)


def _problems_error(problems: list[Problem]) -> ApiError:
    first = problems[0]
    return ApiError(
        first.code,
        status_code=_STATUS.get(first.code, 422),
        detail=first.detail,
        problems=[p.payload() for p in problems],
    )


async def _target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> CartographieTarget:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return replace(target, scope="contrats")


async def _states(conn: ConnDep, workdir: DraftWorkdirDep, branch_id: uuid.UUID) -> dict[str, str]:
    """État dans le brouillon (« created », « modified », « deleted ») des fichiers de
    l'espace Contrats, par chemin."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return {}
    prefix = f"{CONTRATS_DIR}/"
    return {
        path: state
        for path, state in await db_list_object_states(conn, draft.id)
        if path.startswith(prefix)
    }


# --- Ce que l'écran reçoit -------------------------------------------------------------------


def _version_payload(
    root: Path,
    raw: RawContracts,
    contract: Contract,
    rank: int,
    problems: list[Problem],
    views: tuple[ContractView, ...] = (),
) -> dict[str, Any]:
    version = contract.versions[rank]
    own = [p.payload() for p in problems if p.field == f"versions[{rank}]"]
    found = find_view(views, contract.format, version.view) if version.view else None
    return {
        # La référence (ticket 9cfc2116) : ce qui désigne la version dans les adresses de
        # l'API ; le nom seul pour une version sans vue, comme avant.
        "name": version.ref,
        "version": version.name,
        "view": version.view,
        # Vue retirée des Réglages : sa clé, la version la signale en problème.
        "view_label": found.label if found is not None else version.view,
        # Contrat de fichiers (ticket dd1813f8) : une version écrite dans Ossie.
        "origin": "written" if version.written else "deposited" if version.deposited else "raw",
        "file": version.file,
        "source": version.source,
        "path": version.path,
        # Version par URL (ticket 88b24cc4) : une version déposée qui garde son URL. Une
        # URL à identifiant écrite à la main n'arrive pas telle quelle (ticket 3ca21178).
        "url": masked_url(version.url),
        "fetched_at": version.fetched_at,
        # Swagger 2.0 converti (ticket 88b24cc4) : le fichier reçu, gardé à côté.
        "original": version.original,
        # Note de version et date de mise à jour (contrat de fichiers, ticket dd1813f8).
        "note": version.note,
        "updated_at": version.updated_at,
        "available": version_content_path(root, raw, contract, version) is not None,
        # Reconstruite depuis le code (ticket 17e78b64) : la fiche propose de générer la
        # description du contrat par le compagnon.
        "from_code": version_from_code(root, raw, contract, version),
        "problems": own,
    }


def _document_payload(
    root: Path, raw: RawContracts, contract: Contract, rank: int, problems: list[Problem]
) -> dict[str, Any]:
    document = contract.documents[rank]
    own = [p.payload() for p in problems if p.field == f"documents[{rank}]"]
    return {
        "key": document.key,
        "subject": document.subject,
        "version": document.version,
        "origin": document.origin,
        "source": document.source,
        "path": document.path,
        # Fichier joint (Gael, 24/12/2026) : son nom d'origine ; vide pour un autre document.
        "file": document.file,
        "available": document_content_path(root, raw, contract, document) is not None,
        "problems": own,
    }


def _flow_payload(use: FlowUse) -> dict[str, object]:
    # Avec le schéma et la version cités (ticket 3d6e0c06).
    return flow_payload(use)


def _flows(root: Path, raw: RawContracts) -> list[FlowUse]:
    """Les références des relations Flux vers des contrats (ticket 38b57b11), vérifiées
    sur le contenu en base des versions marquées depuis raw."""
    return flow_uses(read_cartographie(root), ContractIndex(root, raw))


def _summary(
    root: Path, raw: RawContracts, contract: Contract, problems: list[Problem]
) -> dict[str, Any]:
    versions = [
        _version_payload(root, raw, contract, i, problems) for i in range(len(contract.versions))
    ]
    return {
        "key": contract.key,
        "name": contract.name,
        "format": contract.format,
        "domain": contract.domain,
        # Le libellé du domaine (son fichier `contrats/<domaine>.yaml`, sinon le slug).
        "domain_label": domain_label(root, contract.domain),
        "path": manifest_path(contract.domain, contract.key),
        "versions_deposited": sum(1 for v in versions if v["origin"] == "deposited"),
        "versions_raw": sum(1 for v in versions if v["origin"] == "raw"),
        # Contrat de fichiers (ticket c568a195) : les versions écrites dans Ossie.
        "versions_written": sum(1 for v in versions if v["origin"] == "written"),
        "versions_signaled": sum(1 for v in versions if v["problems"]),
        # La dernière version, sur la vignette (Gael, 08/12/2026) : la dernière ajoutée au
        # manifeste, dépôt, raw ou URL confondus.
        "latest_version": version_label(contract.versions[-1]) if contract.versions else None,
        # Ce qui la désigne (nom, vue comprise) : « Afficher la dernière version » du menu de
        # la vignette ouvre la fiche sur elle (`?version=`, Gael, 17/12/2026).
        "latest_version_ref": contract.versions[-1].ref if contract.versions else None,
        "documents": len(contract.documents),
        # Contrat de messages (ticket 49e90b62) : la technologie de la dernière version,
        # visible sur la vignette ; None pour les autres formats.
        "technology": latest_technology(root, contract),
        "tags": list(contract.tags),
        # Propriétaire (ticket 1ec36a9e), « type/CLÉ » : l'écran le nomme et signale un
        # objet disparu d'après la liste des objets de la cartographie.
        "owner": contract.owner or None,
        "description": contract.description,
        "problems": [p.payload() for p in problems],
    }


def _detail(root: Path, raw: RawContracts, key: str) -> dict[str, Any]:
    contract = _require(root, key)
    problems = check_contract(root, contract, raw=raw)
    operations, unreadable = contract_reading(root, raw, contract)
    problems += _unreadable_problems(contract, problems, unreadable)
    flows = [u for u in _flows(root, raw) if u.contract == contract.key]
    views = read_views(root)
    return {
        **_summary(root, raw, contract, problems),
        # Relation Flux → contrats (ticket 38b57b11) : les opérations du contrat, toutes
        # versions confondues (ce qu'une relation peut citer), et les flux qui le citent.
        "operations": operations,
        # Pour un contrat de fichiers (ticket 9d0054a7), ses fichiers, toutes versions
        # confondues : ce qu'une relation Flux cite à la place d'une opération.
        "files": contract_data_files(root, contract),
        "flows": [_flow_payload(u) for u in flows],
        "flow_count": len({u.ref for u in flows}),
        # Tags gouvernés (ticket c4377242) : posés, chacun signalé s'il a quitté le
        # vocabulaire, et le vocabulaire de la vue pour en ajouter.
        "tags": tags_payload(root, contract),
        "tag_vocabulary": vocabulary(root),
        "versions": [
            _version_payload(root, raw, contract, i, problems, views)
            for i in range(len(contract.versions))
        ],
        # Les vues du format du contrat (ticket 9cfc2116), proposées par l'édition.
        "views": [v.payload() for v in views if v.format == contract.format],
        "document_list": [
            _document_payload(root, raw, contract, i, problems)
            for i in range(len(contract.documents))
        ],
        # Schémas complémentaires des opérations (tickets 937bfcea, 91d29a37), avec les
        # flux qui citent chacun (ticket 3d6e0c06), et les formats déclarables.
        "schemas": schemas_payload(root, contract, problems, flows),
        "schema_formats": list(SCHEMA_FORMATS),
        # Le nom proposé pour la prochaine version (la suite de la dernière), modifiable :
        # une nouvelle version d'un contrat de fichiers (ticket c568a195).
        "next_version": next_version_name(contract),
        # Diffusion (tickets a5207031, 4fe25600) : un format qui a son rendu (PDF et page
        # publique) se diffuse par un lien public ; les contrats de fichiers et OpenAPI.
        "shareable": pdf_renderer(contract) is not None,
    }


def _unreadable_problems(
    contract: Contract, problems: list[Problem], unreadable: tuple[str, ...]
) -> list[Problem]:
    """Une version déposée dont le fichier ne se lit pas (modifié hors d'Ossie : un dépôt
    est vérifié), signalée sur la fiche seulement — la lire demande de charger tout le
    fichier, ce que la liste des contrats ne fait pas. Une version déjà signalée garde son
    problème."""
    path = manifest_path(contract.domain, contract.key)
    out = []
    for rank, version in enumerate(contract.versions):
        field = f"versions[{rank}]"
        if version.name in unreadable and not any(p.field == field for p in problems):
            code = "contract_version_content_unreadable"
            out.append(Problem(path, code, version.name, index=rank, field=field))
    return out


def _domain(label: str) -> str:
    """Le domaine saisi, slugifié ; refusé s'il est vide (obligatoire, 07/12/2026)."""
    domain = domain_slug(label)
    if not domain:
        raise _error(ContractError("contract_domain_invalid", label))
    return domain


def _require(root: Path, key: str) -> Contract:
    try:
        contract = read_contract(root, key)
    except ContractError as exc:
        raise _error(exc) from None
    if contract is None:
        raise _error(ContractError("contract_not_found", key))
    return contract


def _with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    state = states.get(str(item["path"]))
    return {**item, "state": state if state in ("created", "modified") else None}


def _raw(target: CartographieTarget) -> RawContracts:
    """Le raw de l'espace que porte la cible (`cartographie_target` le charge toujours)."""
    return target.contracts_raw or RawContracts()


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    key: str,
    fn: Callable[[Path, RawContracts], object],
    raw: RawContracts | None = None,
) -> dict[str, object]:
    """Écrit dans le brouillon, puis rend la fiche relue et la révision du brouillon.
    `raw` : le raw de l'espace avec des contenus déjà chargés (migration) ; celui de la
    cible sinon."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    used = raw or _raw(target)

    def write(root: Path) -> dict[str, Any]:
        fn(root, used)
        return _detail(root, used, key)

    try:
        # Hors de la boucle d'événements (ticket cec00d29) : un dépôt de quelques Mo et la
        # fiche relue qui le suit (conversion, analyse, opérations) figeaient tout le
        # serveur. Le verrou de la vue reste tenu pendant l'écriture.
        detail, revision = await target.write(intent, write, offload=True)
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**_with_state(detail, await _states(conn, workdir, branch_id)), "revision": revision}


async def _read[T](
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    fn: Callable[[Path, RawContracts], T],
    *,
    published: bool = False,
) -> T:
    """Lit la vue de la personne ; `fn` reçoit aussi le raw de l'espace (sans contenus).
    `published` : l'état publié, sans le brouillon de la personne."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    raw = _raw(target)
    try:
        # Hors de la boucle d'événements, comme les écritures (ticket cec00d29).
        return await target.read(lambda root: fn(root, raw), offload=True, published=published)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _raw_bytes(
    conn: ConnDep, space_id: uuid.UUID, raw: RawContracts, rel: str, found: bytes | None
) -> bytes | None:
    """Le contenu désigné par `rel` : celui lu dans la vue (`found`), ou, pour une copie
    raw, l'objet en base — lu après la lecture de la vue."""
    where = split_raw_path(rel)
    if found is not None or where is None:
        return found
    loaded = await db_with_contents(conn, space_id, raw, [where])
    return loaded.content(*where)


def now_utc() -> str:
    """L'instant d'une récupération par URL (ticket 88b24cc4), à la seconde, en UTC."""
    return utc_now()


def _checked(content: str, limit: int) -> bytes:
    raw = content.encode("utf-8")
    if len(raw) > limit:
        raise _error(ContractError("contract_file_too_large", str(limit)))
    return raw


# --- Contrats --------------------------------------------------------------------------------


@router.get("")
async def list_contracts(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les contrats de l'espace (vue de la personne), en vignettes, avec les problèmes
    vus à la lecture (dont ceux qui ne tiennent à aucun contrat lisible)."""

    def read(root: Path, raw: RawContracts) -> dict[str, Any]:
        found = read_contracts(root, raw)
        uses = _flows(root, raw)
        items = [
            {
                **_summary(
                    root, raw, c, [p for p in found.problems if p.path == found.paths[c.key]]
                ),
                "flow_count": len({u.ref for u in uses if u.contract == c.key}),
            }
            for c in found.contracts
        ]
        known = set(found.paths.values())
        orphans = [p.payload() for p in found.problems if p.path not in known]
        domains = [d.payload() for d in list_domains(root, found.contracts)]
        return {"contracts": items, "problems": orphans, "domains": domains}

    payload = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    states = await _states(conn, workdir, branch_id)
    return {
        "contracts": [_with_state(i, states) for i in payload["contracts"]],
        "problems": payload["problems"],
        "formats": list(FORMATS),
        # Les domaines (Gael, 07/12/2026) : décrits par un fichier ou utilisés par un
        # contrat, avec leur libellé et leur nombre de contrats ; l'écran les montre.
        "domains": payload["domains"],
    }


@router.get("/expositions")
async def list_exposures(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source: str | None = None,
) -> dict[str, object]:
    """Ce que l'espace Contrats expose de raw (d'une source, ou de toutes) : les badges
    « Exposé · <clé> » de l'explorateur raw (ticket 072448de)."""
    found = await read_exposures(conn, crypto, workdir, space_id, branch_id, user, source)
    return {"exposures": [e.payload() for e in found]}


async def read_exposures(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    source: str | None = None,
) -> list[Exposure]:
    """Les expositions lues dans la vue de la personne. Partagé avec la page
    « Exploration des contrats » (ticket 5f34499f), qui les joint à sa liste en un seul
    appel ; l'appelant vérifie lui-même `contrats:read`."""
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user, lambda r, _raw: exposures(r, source)
    )


@router.get("/proprietaire")
async def list_owned_contracts(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    ref: str = Query(max_length=300),
) -> dict[str, object]:
    """Les contrats dont l'objet `ref` (« type/CLÉ ») est le propriétaire (ticket 1ec36a9e) :
    l'onglet « Références » de la fiche de l'objet les liste (Gael, 15/12/2026). Triés par
    nom ; un contrat illisible n'y paraît pas."""

    def read(root: Path, raw: RawContracts) -> list[dict[str, object]]:
        owned = [c for c in read_contracts(root, raw).contracts if c.owner and c.owner == ref]
        return [
            {
                "key": c.key,
                "name": c.name,
                "format": c.format,
                "domain": c.domain,
                "domain_label": domain_label(root, c.domain),
            }
            for c in sorted(owned, key=lambda c: (c.name.casefold(), c.key))
        ]

    return {"contracts": await _read(conn, crypto, workdir, space_id, branch_id, user, read)}


@router.get("/source-proprietaire")
async def list_source_contracts(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source: str = Query(max_length=200),
    previous: str = Query(default="", max_length=300),
) -> dict[str, object]:
    """Les contrats qui ont au moins une version exposée depuis `source` (ticket a7e882d1),
    avec la case proposée quand le propriétaire de la source passe de `previous` à un autre :
    la fenêtre de la source les liste avant d'enregistrer."""
    contracts = await _read(
        conn,
        crypto,
        workdir,
        space_id,
        branch_id,
        user,
        lambda root, _raw: source_contracts(root, source, previous.strip()),
    )
    return {"contracts": contracts}


@router.put("/source-proprietaire")
async def save_source_contracts_owner(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: SourceOwnerBody,
) -> dict[str, object]:
    """Pose le propriétaire de la source sur les contrats cochés (ticket a7e882d1), contrat
    par contrat : mêmes contrôles que `PUT {clé}/proprietaire`, un refus rapporté pour ce
    contrat seul (`error`), les autres écrits dans la même révision du brouillon. Appelée
    après l'écriture de la source, qui reste enregistrée quoi qu'il arrive ici."""
    reads_cartographie = "cartographie:read" in await load_capabilities(conn, user, space_id)
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> list[dict[str, object]]:
        source = body.source.strip()
        resolve = owner_resolver(root, source, body.owner, reads_cartographie=reads_cartographie)
        return apply_source_owner(root, source, body.keys, resolve)

    try:
        results, revision = await target.write(
            f"propriétaire de la source {body.source.strip()}", write, offload=True
        )
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"contracts": results, "revision": revision}


@router.get("/exposer/nom-propose")
async def suggest_exposed_version_name(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source: str,
    path: str,
    key: str = "",
    view: str = "",
) -> dict[str, object]:
    """Le nom de version proposé pour exposer un contrat collecté, dans le contrat
    `key` (ou un contrat à créer) avec la vue `view` : la règle du dépôt. Rend aussi les
    vues du format, que la fenêtre propose."""

    def read(root: Path, raw: RawContracts) -> dict[str, object]:
        fmt = raw_contract_format(root, raw, source, path)
        if fmt is None:
            raise _error(ContractError("contract_version_raw_missing", path))
        contract = _require(root, key) if key else Contract(key="", name="", format=fmt)
        return {
            "name": suggest_exposed_name(root, raw, contract, source, path, view),
            "format": fmt,
            "views": [v.payload() for v in read_views(root) if v.format == fmt],
        }

    return await _read(conn, crypto, workdir, space_id, branch_id, user, read)


@router.get("/exposer/proposition")
async def propose_exposure_naming(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source: str = Query(max_length=200),
    path: str = Query(max_length=2000),
) -> dict[str, object]:
    """Nom et clé proposés par la règle de nommage de la source pour exposer ce contrat
    collecté, et le contrat existant du même format qui porte cette clé (ticket
    1ffc4aab). `by_rule` faux : la source n'a pas de règle ; la fenêtre garde alors sa
    proposition et sa reconnaissance par le nom. Lue une fois à l'ouverture de la
    fenêtre, à part de `nom-propose` qui se relit à chaque changement de contrat ou de
    vue : le catalogue de la source y serait relu à chaque fois."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        naming = await db_exposure_naming(
            conn, workdir, space, branch.git_ref, username, token, source, path
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None

    def read(root: Path, _raw: RawContracts) -> tuple[dict[str, str] | None, str, str]:
        # Le propriétaire de la source (ticket 83d5fc46), seulement s'il désigne encore un
        # objet associable : la fenêtre le préremplit (nouveau contrat) ou l'annonce
        # (contrat existant sans propriétaire). Lu dans la même lecture de la vue, comme
        # le domaine de la source, que la fenêtre présélectionne (Gael, 19/12/2026).
        owner = valid_source_owner(root, source)
        domain = source_contract_domain(root, source)
        found = recognized_by_key(root, naming.format, naming.proposal) if naming else None
        if found is None:
            return None, owner, domain
        return {"key": found.key, "name": found.name, "domain": found.domain}, owner, domain

    existing, source_owner, source_domain = await _read(
        conn, crypto, workdir, space_id, branch_id, user, read
    )
    if naming is None:
        # Hors du catalogue de la vue (source hors de la vue, contrat disparu) : pas de
        # règle à appliquer, la fenêtre garde sa proposition.
        return {
            "name": "", "key": "", "by_rule": False, "existing": None,
            "source_owner": source_owner, "source_domain": source_domain,
        }  # fmt: skip
    proposal = naming.proposal
    return {
        "name": proposal.name,
        "key": proposal.key,
        "by_rule": proposal.by_rule,
        "existing": existing,
        "source_owner": source_owner,
        "source_domain": source_domain,
    }


@router.post("/exposer", status_code=201)
async def expose_contract_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ExposeBody,
) -> dict[str, object]:
    """Expose un contrat collecté (source Git, chemin) comme version d'un contrat :
    une entrée `source` + `chemin` dans le manifeste, rien n'est copié. Un contrat d'un
    autre format est refusé. Le propriétaire de la source est reporté sur le contrat
    (ticket 83d5fc46) : choisi dans la fenêtre pour un contrat créé, posé sur un contrat
    existant qui n'en a pas."""
    key = body.key.strip()
    reads_cartographie = "cartographie:read" in await load_capabilities(conn, user, space_id)

    def write(root: Path, raw: RawContracts) -> None:
        if body.create:
            # Refusé avant de créer le contrat : sinon un contrat vide resterait.
            exposed = exposed_version(root, body.source, body.path)
            if exposed is not None:
                raise ContractError("contract_version_already_exposed", exposed.contract_key)
            fmt = raw_contract_format(root, raw, body.source, body.path)
            if fmt is None:
                raise ContractError("contract_version_raw_missing", body.path)
            owner = owner_for_new_contract(
                root, body.source, body.owner, reads_cartographie=reads_cartographie
            )
            created = Contract(
                key=key,
                name=body.name.strip(),
                format=fmt,
                domain=_domain(body.domain),
                owner=owner,
            )
            require_view(root, created, body.view.strip())
            problems = save_contract(root, created, create=True)
            if problems:
                raise _problems_error(problems)
            ensure_domain_file(root, created.domain, body.domain)
        contract = _require(root, key)
        updated = expose_version(
            root, raw, contract, body.version.strip(), body.source, body.path, body.view.strip()
        )
        # Un contrat créé à l'instant a déjà le propriétaire de la fenêtre, vidé compris : la
        # source ne le remplit pas derrière la personne.
        inherited = (
            "" if body.create else owner_for_existing_contract(root, body.source, updated.owner)
        )
        if inherited:
            # Le propriétaire de la source n'est pas un choix de la personne : posé même sans
            # lecture de la cartographie (critère 4), et jamais à la place d'un autre.
            problems = save_contract(root, replace(updated, owner=inherited), create=False)
            if problems:
                raise _problems_error(problems)

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"expose {body.path} ({body.source}) dans le contrat {key}", key, write,
    )  # fmt: skip


@router.post("", status_code=201)
async def create_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateBody,
) -> dict[str, object]:
    """Crée un contrat (clé, nom, format, domaine), sans version ni document."""
    contract = Contract(
        key=body.key.strip(),
        name=body.name.strip(),
        format=body.format,
        domain=_domain(body.domain),
    )

    def write(root: Path, _raw: RawContracts) -> None:
        problems = save_contract(root, contract, create=True)
        if problems:
            raise _problems_error(problems)
        ensure_domain_file(root, contract.domain, body.domain)

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"crée le contrat {contract.key}", contract.key, write,
    )  # fmt: skip


@router.post("/domaines", status_code=201)
async def create_domain(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: NewDomainBody,
) -> dict[str, object]:
    """Crée un domaine vide (Gael, 07/12/2026 : bouton « Nouveau domaine ») : son fichier
    `contrats/<domaine>.yaml` porte le libellé saisi."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    slug = domain_slug(body.label)
    try:
        created, revision = await target.write(
            f"crée le domaine de contrats {slug or body.label}",
            lambda root: resolve_create_domain(root, body.label),
        )
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"domain": created.payload(), "revision": revision}


@router.put("/domaines/{slug}/liens")
async def save_domain_links_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: DomainLinksBody,
) -> dict[str, object]:
    """Remplace les liens d'un domaine (portail développeur, wiki…) : libellé et adresse
    http(s), rangés dans `contrats/<domaine>.yaml`."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        saved, revision = await target.write(
            f"liens du domaine de contrats {slug}",
            lambda root: save_domain_links(root, slug, [(lk.label, lk.url) for lk in body.links]),
        )
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"domain": saved.payload(), "revision": revision}


@router.delete("/domaines/{slug}", status_code=204)
async def delete_domain_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> None:
    """Supprime un domaine vide (Gael, 15/12/2026) : son fichier `contrats/<domaine>.yaml`.
    Refusé (409) tant qu'un contrat y est rangé."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        await target.write(
            f"supprime le domaine de contrats {slug}",
            lambda root: delete_empty_domain(root, slug),
        )
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.get("/comparer")
async def compare_contracts_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    cles: Annotated[list[str] | None, Query()] = None,
    reference: str = "",
    methode: str = "",
) -> dict[str, object]:
    """Comparer les méthodes de contrats cochés avant de les associer (ticket e4e7018f) :
    la version la plus haute de chacun (la dernière du manifeste), face à la référence
    (`reference`, la première clé sinon). `methode` : le détail de cette méthode, champ
    par champ. Lecture seule ; les contrats sont de même format (seuls ceux-là
    s'associent)."""
    keys = list(dict.fromkeys(cles or []))
    if not 2 <= len(keys) <= MAX_COMPARED:
        raise _error(ContractError("contract_compare_count", str(MAX_COMPARED)))

    def read(root: Path, raw: RawContracts) -> tuple[RawContracts, list[_Pending]]:
        contracts = [_require(root, k) for k in keys]
        if len({c.format for c in contracts}) > 1:
            raise _error(ContractError("contract_compare_formats", ", ".join(keys)))
        views = read_views(root)
        out: list[_Pending] = []
        for contract in contracts:
            version = contract.versions[-1] if contract.versions else None
            rel = version_content_path(root, raw, contract, version) if version else None
            data = read_content(root, raw, rel) if rel else None
            found = (
                find_view(views, contract.format, version.view)
                if version and version.view
                else None
            )
            head = Compared(
                contract.key,
                contract.name,
                domain_label(root, contract.domain),
                version.name if version else "",
                version.view if version else "",
                found.label if found else (version.view if version else ""),
                STATUS_OK if version else STATUS_NO_VERSION,
            )
            source = version.source if version else ""
            out.append(_Pending(contract.format, head, rel, data, source))
        return raw, out

    raw, pending = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    # Les copies raw se lisent en base, d'un coup, après la lecture de la vue.
    wanted = [w for p in pending if p.data is None and p.rel for w in [split_raw_path(p.rel)] if w]
    loaded = await db_with_contents(conn, space_id, raw, wanted) if wanted else raw
    fmt = pending[0].format
    supported = fmt in COMPARABLE_FORMATS

    def compute() -> dict[str, Any]:
        compared = [_compared(p, loaded, supported) for p in pending]
        return comparison_payload(fmt, compared, reference, methode, supported=supported)

    # Hors de la boucle d'événements : lire plusieurs contrats de quelques Mo prend du temps.
    result = await asyncio.to_thread(compute)
    detail = result.get("detail")
    if isinstance(detail, dict) and fmt == FORMAT_OPENAPI:
        # Une méthode d'un contrat reconstruit depuis le code (ticket 9ec29768) : sa
        # méthode dans le code, son fichier à la ligne et sa classe, en tête de colonne.
        origins = await asyncio.to_thread(_code_origins, pending, loaded)
        detail["code"] = await _method_code(
            conn, crypto, workdir, space_id, branch_id, user, origins, methode
        )
    return result


@dataclass(frozen=True)
class _Pending:
    format: str
    head: Compared
    rel: str | None
    data: bytes | None
    # La source d'une version marquée depuis raw (vide pour une version déposée).
    source: str = ""


def _pending_bytes(pending: _Pending, raw: RawContracts) -> bytes | None:
    if pending.data is not None or not pending.rel:
        return pending.data
    where = split_raw_path(pending.rel)
    return raw.content(*where) if where else None


def _code_origins(pending: list[_Pending], raw: RawContracts) -> dict[str, CodeOrigin]:
    """Les contrats comparés qui sont reconstruits depuis le code, par clé. Le document
    est relu ici : seul le détail d'une méthode en a besoin, pas le tableau."""
    out: dict[str, CodeOrigin] = {}
    for p in pending:
        data = _pending_bytes(p, raw) if p.head.status == STATUS_OK else None
        if data is None:
            continue
        try:
            origin = read_code_origin(openapi.load_document(data), p.source)
        except openapi.OpenApiError:
            continue
        if origin is not None:
            out[p.head.key] = origin
    return out


async def _method_code(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    origins: dict[str, CodeOrigin],
    method: str,
) -> dict[str, dict[str, Any]]:
    """La méthode `method` de chaque contrat reconstruit qui l'a, avec ses liens."""
    sources = {o.source for o in origins.values() if o.source}
    manifests = await _source_manifests(conn, crypto, workdir, space_id, branch_id, user, sources)
    linkers = {s: await source_forge_linker(conn, space_id, text) for s, text in manifests.items()}
    out: dict[str, dict[str, Any]] = {}
    for key, origin in origins.items():
        known = origin if origin.source in manifests else replace(origin, source="")
        found = known.method_payload(method, linkers.get(known.source))
        if found is not None:
            out[key] = found
    return out


def _compared(pending: _Pending, raw: RawContracts, supported: bool) -> Compared:
    head = pending.head
    if head.status != STATUS_OK or not supported:
        return head
    data = _pending_bytes(pending, raw)
    if data is None or pending.rel is None:
        return replace(head, status=STATUS_UNAVAILABLE)
    reading = read_methods(pending.format, pending.rel, data)
    if reading.error:
        return replace(head, status=STATUS_UNREADABLE, error=reading.error)
    return replace(head, methods=reading.methods, traits=reading.traits)


@router.get("/{key}")
async def get_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """La fiche d'un contrat : ses versions et ses documents, chacun avec son origine,
    sa disponibilité et ses problèmes (une cible de raw disparue est signalée)."""
    detail = await _read(
        conn, crypto, workdir, space_id, branch_id, user, lambda r, raw: _detail(r, raw, key)
    )
    return _with_state(detail, await _states(conn, workdir, branch_id))


@router.put("/{key}/tags")
async def save_contract_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: TagsBody,
) -> dict[str, object]:
    """Remplace les tags gouvernés du contrat (ticket c4377242) : chacun doit être dans
    le vocabulaire de la Gouvernance de la vue."""

    def write(root: Path, _raw: RawContracts) -> None:
        contract = replace(_require(root, key), tags=resolve_tags(root, body.tags))
        problems = save_contract(root, contract, create=False)
        if problems:
            raise _problems_error(problems)

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"tags du contrat {key}", key, write
    )


@router.put("/{key}/proprietaire")
async def save_contract_owner(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: OwnerBody,
) -> dict[str, object]:
    """Choisit, change ou retire le propriétaire du contrat (ticket 1ec36a9e) : un objet
    existant de la cartographie de la vue, désigné « type/CLÉ ». Sans `cartographie:read`,
    seulement le retirer ou garder celui en place (ticket 518727da) : 403 sinon."""
    reads_cartographie = "cartographie:read" in await load_capabilities(conn, user, space_id)

    def write(root: Path, _raw: RawContracts) -> None:
        contract = _require(root, key)
        if reads_cartographie:
            owner = resolve_owner(read_cartographie(root), body.owner)
        else:
            owner = resolve_owner_unread(contract.owner, body.owner)
        problems = save_contract(root, replace(contract, owner=owner), create=False)
        if problems:
            raise _problems_error(problems)

    return await _write(
        conn,
        crypto,
        workdir,
        space_id,
        branch_id,
        user,
        f"propriétaire du contrat {key}",
        key,
        write,
    )


@router.put("/{key}/description")
async def save_contract_description(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DescriptionBody,
) -> dict[str, object]:
    """Écrit, change ou retire (texte vide) la description du contrat, en Markdown."""

    def write(root: Path, _raw: RawContracts) -> None:
        contract = replace(_require(root, key), description=body.description.strip())
        problems = save_contract(root, contract, create=False)
        if problems:
            raise _problems_error(problems)

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"description du contrat {key}", key, write,
    )  # fmt: skip


@router.put("/{key}/domaine")
async def move_contract_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DomainBody,
) -> dict[str, object]:
    """Range le contrat dans un autre domaine (Gael, 07/12/2026) : ses fichiers sont
    renommés, son contenu ne change pas."""
    domain = _domain(body.domain)

    def write(root: Path, _raw: RawContracts) -> None:
        move_contract(root, key, domain)
        ensure_domain_file(root, domain, body.domain)

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"range le contrat {key} dans le domaine {domain}", key, write,
    )  # fmt: skip


@router.get("/{key}/tags-herites")
async def get_inherited_tags(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """Les tags que les règles posent sur le fichier raw des versions « depuis raw »
    (ticket c4377242), en lecture. À part de la fiche : ils demandent l'index de
    l'Explorateur, que les écritures du contrat n'ont pas à recalculer."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        contract = await target.read(lambda root: _require(root, key))
        explorer = await ensure_index(
            conn, workdir, target.space, target.branch_ref, target.username, target.token
        )
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    sources = {s.slug: s for s in explorer.sources}
    return {"tags": inherited_tags(contract, sources)}


@router.patch("/{key}")
async def rename_contract(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: RenameBody,
) -> dict[str, object]:
    """Change le nom (la clé est figée)."""

    def write(root: Path, _raw: RawContracts) -> None:
        contract = replace(_require(root, key), name=body.name.strip())
        problems = save_contract(root, contract, create=False)
        if problems:
            raise _problems_error(problems)

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user, f"renomme le contrat {key}", key, write
    )


@router.delete("/{key}", status_code=204)
async def delete_contract_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> None:
    """Supprime le répertoire du contrat, jamais ce qui est dans raw."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        await target.write(f"supprime le contrat {key}", lambda root: delete_contract(root, key))
    except ContractError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


# --- Versions --------------------------------------------------------------------------------


@router.post("/{key}/versions/analyser")
async def analyze_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: FileBody,
) -> dict[str, object]:
    """L'analyse d'un fichier avant dépôt, sans rien écrire : format reconnu, accepté
    ou non (et pourquoi), nom de version proposé et s'il remplacerait une version."""
    raw = _checked(body.content, MAX_VERSION_BYTES)
    contract = await _read(
        conn, crypto, workdir, space_id, branch_id, user, lambda r, _raw: _require(r, key)
    )
    # Conversion et analyse d'un fichier jusqu'à 5 Mo : dans un fil (ticket cec00d29).
    return await asyncio.to_thread(analysis_payload, contract, body.filename, raw)


def analysis_payload(contract: Contract, filename: str, raw: bytes) -> dict[str, object]:
    """L'analyse d'un fichier avant dépôt (partagée avec la version par URL, ticket
    88b24cc4) : format reconnu, accepté ou non, nom proposé, remplacement. Un Swagger 2.0
    est analysé **après** conversion, comme il sera rangé ; `converted_from` dit la
    version de Swagger reçue."""
    detected = received_format(filename, raw)
    error: dict[str, str] | None = None
    content, converted_from, to_yaml = raw, None, False
    try:
        received = converted_deposit(contract.format, filename, raw)
        content = received.content
        if received.original is not None:
            converted_from = "swagger-2.0"
        # Un JSON est rangé en YAML (08/12/2026) : l'écran le dit avant le dépôt.
        to_yaml = received.filename != filename
        check_deposit(contract.format, received.filename, content)
    except ContractError as exc:
        error = {"code": exc.code, "detail": exc.detail}
    suggested, suggested_from = propose_version(contract, content)
    existing = contract.version(suggested)
    info: dict[str, object] = {}
    if detected == FORMAT_OPENAPI and error is None:
        analysis = openapi.analyze(content)
        info = {
            "title": analysis.title,
            "declared_version": analysis.declared_version,
            "openapi": analysis.openapi,
            "operations": analysis.operation_count,
            "schemas": analysis.schema_count,
        }
    return {
        "valid": error is None,
        "error": error,
        "format": contract.format,
        "detected_format": detected,
        "suggested_name": suggested,
        "suggested_from": suggested_from,
        "replaces": existing is not None and existing.deposited,
        "taken_by_raw": existing is not None and not existing.deposited,
        "converted_from": converted_from,
        "converted_to_yaml": to_yaml,
        **info,
    }


@router.put("/{key}/versions/{name}")
async def deposit_version_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: DepositBody,
) -> dict[str, object]:
    """Dépose un fichier comme version `name` (le format doit être celui du contrat).
    Remplacer une version existante demande `replace` ; rien n'est écrit dans raw."""
    raw = _checked(body.content, MAX_VERSION_BYTES)

    def write(root: Path, _raw: RawContracts) -> None:
        contract = _require(root, key)
        if contract.version(name) is not None and not body.replace:
            raise ApiError("contract_version_taken", status_code=409, version=name)
        deposit_version(
            root, key, name, body.filename or f"{name}", raw,
            url=body.url.strip() or None, fetched_at=now_utc(),
        )  # fmt: skip

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"dépose la version {name} du contrat {key}", key, write,
    )  # fmt: skip


@router.delete("/{key}/versions/{name}")
async def remove_version_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> dict[str, object]:
    """Retire une version : le fichier d'une version déposée est supprimé, jamais ce
    qui est dans raw."""
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire la version {name} du contrat {key}", key,
        lambda root, _raw: remove_version(root, key, name),
    )  # fmt: skip


async def _version_content(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    key: str,
    name: str,
) -> tuple[Contract, str, bytes]:
    """Le contrat, le fichier et le contenu d'une version : le fichier déposé lu dans la
    vue, ou la copie raw lue en base (celle de la dernière collecte)."""

    def read(root: Path, raw: RawContracts) -> tuple[Contract, RawContracts, str, bytes | None]:
        contract = _require(root, key)
        version = contract.version(name) if is_valid_version_ref(name) else None
        if version is None:
            raise _error(ContractError("contract_version_not_found", name))
        rel = version_content_path(root, raw, contract, version)
        if rel is None:
            raise _error(ContractError("contract_version_unavailable", name))
        return contract, raw, rel, read_content(root, raw, rel)

    contract, raw, rel, found = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    data = await _raw_bytes(conn, space_id, raw, rel, found)
    if data is None:
        raise _error(ContractError("contract_version_unavailable", name))
    return contract, rel, data


async def _source_manifests(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    sources: set[str],
) -> dict[str, str]:
    """Le manifeste de chaque source de `sources` présente dans la vue ; une source
    absente (copie déposée venue d'un autre espace, source retirée) n'y est pas."""

    def read(root: Path, _raw: RawContracts) -> dict[str, str]:
        return {
            s: (root / source_manifest_path(s)).read_text(encoding="utf-8", errors="replace")
            for s in sorted(sources)
            if source_exists(root, s)
        }

    if not sources:
        return {}
    return await _read(conn, crypto, workdir, space_id, branch_id, user, read)


async def _code_origin_payload(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    origin: CodeOrigin,
) -> dict[str, Any]:
    """L'origine d'une version reconstruite depuis le code, liens vers la forge calculés
    ici (ticket 9ec29768 : l'écran n'en fabrique pas). Une source hors de la vue ne donne
    ni lien vers la forge ni lien vers l'explorateur raw : `source` est vidé."""
    wanted = {origin.source} if origin.source else set()
    manifests = await _source_manifests(conn, crypto, workdir, space_id, branch_id, user, wanted)
    manifest = manifests.get(origin.source)
    if manifest is None:
        origin = replace(origin, source="")
    return origin.payload(await source_forge_linker(conn, space_id, manifest))


@router.get("/{key}/versions/{name}")
async def get_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> dict[str, object]:
    """Le contenu d'une version : le texte brut et sa « lecture facile » — celle de
    l'explorateur raw pour OpenAPI (`readable`), celle de la page publique et du PDF pour
    GraphQL, WSDL et Avro (`view`, tickets 9a218c2b, 48c488ed et c25b606e). Un fichier qui
    ne se lit pas : `readable_error` dit pourquoi, la fiche l'affiche à la place de la
    lecture facile. Une version marquée depuis raw se lit dans la copie que la collecte
    tient à jour, en base."""
    contract, rel, raw = await _version_content(
        conn, crypto, workdir, space_id, branch_id, user, key, name
    )
    readable = None
    view: GraphqlView | WsdlView | AvroView | None = None
    error: str | None = None
    code: dict[str, Any] | None = None
    if contract.format == FORMAT_OPENAPI:
        try:
            document = openapi.load_document(raw)
            readable = readable_contract(document, {})
        except openapi.OpenApiError as exc:
            error = str(exc)
        else:
            version = contract.version(name)
            origin = read_code_origin(document, version.source if version else "")
            if origin is not None:
                code = await _code_origin_payload(
                    conn, crypto, workdir, space_id, branch_id, user, origin
                )
    elif contract.format == FORMAT_GRAPHQL:
        try:
            view = graphql_view(graphql.read_contract(rel, raw))
        except ParserError as exc:
            error = exc.detail or exc.code
    elif contract.format == FORMAT_WSDL:
        try:
            view = wsdl_view(wsdl.read_wsdl(raw))
        except ParserError as exc:
            error = exc.detail or exc.code
    elif contract.format == FORMAT_AVRO:
        try:
            view = avro_view(avro.read_contract(rel, raw))
        except ParserError as exc:
            error = exc.detail or exc.code
    return {
        "name": name,
        "format": contract.format,
        "file": rel,
        "text": raw.decode("utf-8-sig", errors="replace"),
        "readable": readable,
        "view": view,
        "readable_error": error,
        # Contrat reconstruit depuis le code (ticket 9ec29768) : d'où vient chaque
        # opération, avec ses liens vers la forge ; None pour un autre contrat.
        "code": code,
    }


@router.get("/{key}/versions/{name}/telecharger")
async def download_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> Response:
    """Le fichier d'une version, tel quel, nommé `<clé>-<version>.<ext>`."""
    _contract, rel, raw = await _version_content(
        conn, crypto, workdir, space_id, branch_id, user, key, name
    )
    suffix = PurePosixPath(rel).suffix or ".txt"
    filename = f"{key.lower()}-{name}{suffix}"
    return Response(
        content=raw,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --- Documents -------------------------------------------------------------------------------


@router.post("/{key}/documents", status_code=201)
async def add_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DocumentBody,
) -> dict[str, object]:
    """Ajoute un document rédigé (clé, sujet, version facultative) : son fichier est
    créé vide, à rédiger ensuite. Sans limite de nombre."""
    document = ContractDocument(
        key=body.key.strip(),
        subject=body.subject.strip(),
        version=body.version.strip(),
        source=body.source.strip(),
        path=body.path.strip(),
    )
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"ajoute le document {document.key} au contrat {key}", key,
        lambda root, raw: add_document(root, raw, key, document),
    )  # fmt: skip


@router.patch("/{key}/documents/{document_key}")
async def update_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    document_key: str,
    body: DocumentUpdateBody,
) -> dict[str, object]:
    """Change le sujet et la version désignée d'un document (sa clé est figée)."""

    def write(root: Path, _raw: RawContracts) -> None:
        contract = _require(root, key)
        if contract.document(document_key) is None:
            raise ContractError("contract_document_not_found", document_key)
        documents = tuple(
            replace(d, subject=body.subject.strip(), version=body.version.strip())
            if d.key == document_key
            else d
            for d in contract.documents
        )
        problems = save_contract(root, replace(contract, documents=documents), create=False)
        if problems:
            raise _problems_error(problems)

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"modifie le document {document_key} du contrat {key}", key, write,
    )  # fmt: skip


@router.get("/{key}/documents/{document_key}")
async def get_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    document_key: str,
) -> dict[str, object]:
    """Le texte d'un document ; un document marqué depuis raw est rendu en lecture
    seule (`editable` faux), avec son origine, et son texte lu en base. Un fichier joint
    n'a pas de texte : son nom d'origine et sa taille (`file`, `size`), il se télécharge
    (`…/fichier`)."""

    def read(
        root: Path, raw: RawContracts
    ) -> tuple[ContractDocument, RawContracts, str | None, bytes | None, int | None]:
        contract = _require(root, key)
        document = contract.document(document_key)
        if document is None:
            raise _error(ContractError("contract_document_not_found", document_key))
        rel = document_content_path(root, raw, contract, document)
        if document.attached:
            return document, raw, rel, None, (root / rel).stat().st_size if rel else None
        return document, raw, rel, read_content(root, raw, rel) if rel else None, None

    document, raw, rel, found, size = await _read(
        conn, crypto, workdir, space_id, branch_id, user, read
    )
    data = await _raw_bytes(conn, space_id, raw, rel, found) if rel and size is None else None
    return {
        "key": document.key,
        "subject": document.subject,
        "version": document.version,
        "origin": document.origin,
        "source": document.source,
        "path": document.path,
        "file": document.file,
        "size": size,
        "editable": document.written and is_valid_document_key(document.key),
        "available": data is not None or size is not None,
        "text": data.decode("utf-8", errors="replace") if data is not None else None,
    }


@router.put("/{key}/documents/{document_key}/texte")
async def write_document_text(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    document_key: str,
    body: DocumentTextBody,
) -> dict[str, object]:
    """Enregistre le texte (markdown) d'un document rédigé."""
    _checked(body.text, MAX_DOCUMENT_BYTES)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"rédige le document {document_key} du contrat {key}", key,
        lambda root, _raw: save_document_text(root, key, document_key, body.text),
    )  # fmt: skip


# --- Fichiers joints (Gael, 24/12/2026) ------------------------------------------------------
#
# « Je voudrais pouvoir ajouter des documents à uploader dans les contrats » : un document du
# contrat peut être un fichier téléversé, de tout type, 10 Mo au plus (`ATTACHMENT_MAX_BYTES`).
# Décisions de Gael : il est rangé dans le dépôt de l'espace (brouillon, publication,
# historique, comme le reste du contrat) ; il se télécharge depuis la fiche et la page
# publique, et le PDF d'une version le cite en annexe, par son nom, sans recopier son
# contenu. Il est toujours servi en pièce jointe, jamais affiché par le navigateur : un
# fichier HTML ou SVG téléversé ne s'exécute pas dans la page d'Ossie.


def attachment_headers(file_name: str) -> dict[str, str]:
    """Les en-têtes d'un fichier joint téléchargé : en pièce jointe, sous son nom d'origine
    (RFC 6266 : un nom ASCII de repli, le nom exact en UTF-8), sans deviner son type."""
    # Le repli garde l'ASCII lisible (espaces compris) ; guillemets, barres obliques
    # inverses et tout le reste deviennent « _ », pour que l'en-tête reste bien formé.
    fallback = re.sub(r"[^A-Za-z0-9 ._()-]", "_", file_name) or "fichier"
    return {
        "Content-Disposition": (
            f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(file_name, safe='')}"
        ),
        "X-Content-Type-Options": "nosniff",
    }


async def _uploaded(file: UploadFile) -> tuple[str, bytes]:
    """Le nom d'origine et le contenu d'un fichier téléversé, refusé au-delà de 10 Mo sans
    tout lire."""
    data = await file.read(ATTACHMENT_MAX_BYTES + 1)
    if len(data) > ATTACHMENT_MAX_BYTES:
        raise ApiError("contract_attachment_too_large", status_code=413, limit=ATTACHMENT_MAX_BYTES)
    return attachment_name(file.filename), data


@router.post("/{key}/fichiers-joints", status_code=201)
async def attach_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    file: UploadFile,
    document: Annotated[str, Form()],
    subject: Annotated[str, Form()],
    version: Annotated[str, Form()] = "",
) -> dict[str, object]:
    """Ajoute un fichier joint (clé du document, sujet, version facultative, fichier)."""
    name, data = await _uploaded(file)
    attached = ContractDocument(
        key=document.strip(), subject=subject.strip(), version=version.strip(), file=name
    )
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"joint le fichier {attached.key} au contrat {key}", key,
        lambda root, raw: attach_document(root, raw, key, attached, data),
    )  # fmt: skip


@router.put("/{key}/documents/{document_key}/fichier")
async def replace_attachment_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    document_key: str,
    file: UploadFile,
) -> dict[str, object]:
    """Remplace le fichier d'un document joint ; il prend le nom du nouveau fichier."""
    name, data = await _uploaded(file)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"remplace le fichier {document_key} du contrat {key}", key,
        lambda root, _raw: replace_attachment(root, key, document_key, name, data),
    )  # fmt: skip


def read_attachment(
    root: Path, raw: RawContracts, key: str, document_key: str
) -> tuple[str, bytes]:
    """Le nom d'origine et le contenu d'un fichier joint, lus dans la vue."""
    contract = _require(root, key)
    document = contract.document(document_key)
    if document is None:
        raise _error(ContractError("contract_document_not_found", document_key))
    if not document.attached:
        raise _error(ContractError("contract_document_not_attached", document_key))
    rel = document_content_path(root, raw, contract, document)
    data = read_content(root, raw, rel) if rel else None
    if data is None:
        raise ApiError("contract_document_unavailable", status_code=409, detail=document_key)
    return document.file, data


@router.get("/{key}/documents/{document_key}/fichier")
async def download_attachment(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    document_key: str,
) -> Response:
    """Le fichier d'un document joint, tel quel, en pièce jointe sous son nom d'origine."""
    name, data = await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, raw: read_attachment(root, raw, key, document_key),
    )  # fmt: skip
    return Response(
        content=data, media_type="application/octet-stream", headers=attachment_headers(name)
    )


@router.delete("/{key}/documents/{document_key}")
async def remove_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    document_key: str,
) -> dict[str, object]:
    """Retire un document : le fichier d'un document rédigé est supprimé, jamais ce
    qui est dans raw."""
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire le document {document_key} du contrat {key}", key,
        lambda root, _raw: remove_document(root, key, document_key),
    )  # fmt: skip
