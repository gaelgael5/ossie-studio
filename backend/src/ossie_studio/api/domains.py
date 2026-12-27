"""Domaines d'une branche (tickets docflow a7baaaa3 et 36d35a88).

Gael, 23/11/2026 : un **domaine** = un modèle sémantique Ossie ; on y regroupe
des assets retenus, « un asset donne un dataset ». Le domaine prolonge la
Curation : lire demande `curation:read`, modifier `curation:write`. Toutes les
écritures vont dans le brouillon de la personne, par la seule brique
`domains/documents.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.cartographie import api_error as carto_api_error
from ossie_studio.api.common import CurationAccess, CurationRead
from ossie_studio.authz.diagram_types import CLASSES
from ossie_studio.authz.kind_rights import CREATE, DATASET, DELETE, DOMAIN, UPDATE, diagram_kind
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.rights import kinds_of
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.diagram_text import layout_extend, position_of
from ossie_studio.domains.citation_rights import CitationRights, RenameRefused, check_citations
from ossie_studio.domains.citations import Citations, file_find_citations, file_write_citations
from ossie_studio.domains.derive import AddPlan, Link, apply_plan, plan_add, remove_dataset
from ossie_studio.domains.diagram import (
    DomainDiagram,
    dataset_diagram,
    dataset_schema,
    domain_diagram,
    split_dataset_key,
)
from ossie_studio.domains.documents import (
    DATATYPES,
    AddedDiagram,
    Dataset,
    DiagramLink,
    DiagramObject,
    Domain,
    DomainError,
    DomainField,
    Layout,
    Reference,
    Relationship,
    assemble_ossie_document,
    delete_added_diagram,
    delete_domain,
    is_valid_domain_name,
    list_added_diagrams,
    list_domain_names,
    list_domains,
    ossie_document_name,
    read_added_diagram,
    read_domain,
    read_layout,
    write_added_diagram,
    write_added_layout,
    write_domain,
    write_layout,
)
from ossie_studio.domains.drawing import added_drawing, other_domains, stored_positions
from ossie_studio.domains.follow import (
    ASSET_MISSING,
    AssetState,
    add_fields,
    asset_states,
    read_asset,
)
from ossie_studio.domains.links import field_link_views, link_manual_field, unlink_manual_field
from ossie_studio.domains.manual import DatasetInput, FieldInput, Impact, save_manual_dataset
from ossie_studio.domains.metrics import MetricInput, delete_metric, save_metric
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.models import GitSpace
from ossie_studio.profiles.kind_guard import kind_refusal, require_kind
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources.curation_assets import read_assets
from ossie_studio.sources.explorer import DEFAULT_MODE
from ossie_studio.sources.explorer_graph import ReferenceGraph
from ossie_studio.sources.explorer_service import ExplorerIndex, ensure_index, reference_graph
from ossie_studio.sources.explorer_tags import raw_rule_tags
from ossie_studio.sources.raw_reads import db_raw_state
from ossie_studio.sources.referentiel_links import LinkRefusedError, LinkTarget, read_targets
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/domains")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
WorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]


class DomainCreate(BaseModel):
    """Libellé libre et slug (déduit du libellé à l'écran, corrigeable) : règle
    commune des écrans. Le slug nomme les fichiers et le modèle Ossie."""

    model_config = ConfigDict(extra="forbid")
    name: str = ""
    label: str = ""
    description: str = ""


class RelationshipBody(BaseModel):
    """Relation Ossie 0.1.1 : `from_dataset` porte la clé étrangère (côté
    plusieurs), `to_dataset` est le côté un ; deux listes de champs de même
    longueur, dans le même ordre (clé composée possible)."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    from_dataset: str
    to_dataset: str
    from_columns: list[str] = Field(min_length=1)
    to_columns: list[str] = Field(min_length=1)


class ReferenceBody(BaseModel):
    """Référence d'objet (hors norme Ossie, dans `<domaine>.domain.yaml`) : un champ de
    `from_dataset` qui pointe vers un objet de `to_dataset`."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    from_dataset: str
    field: str
    to_dataset: str
    kind: Literal["field", "list", "map"] = "field"
    cardinality: str = ""


class DomainEdit(BaseModel):
    """Libellé et description seulement (ticket 82fc14f6) : le slug nomme les
    fichiers et le modèle Ossie, il ne se modifie pas ici."""

    model_config = ConfigDict(extra="forbid")
    label: str = ""
    description: str = ""


class AssetRefBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    path: str


class AddBody(BaseModel):
    """Assets à regrouper. `with_references` : prendre aussi les assets retenus
    qu'ils référencent, récursivement. `links` : identifiants des liens
    acceptés (None : tous les liens proposés, montrés cochés)."""

    model_config = ConfigDict(extra="forbid")
    assets: list[AssetRefBody] = []
    with_references: bool = False
    links: list[str] | None = None
    # Domaine à créer s'il n'existe pas encore (avec cette description) : la
    # fenêtre « Regrouper dans un domaine » crée et remplit en un seul commit,
    # et l'aperçu ne crée rien.
    create: bool = False
    label: str = ""
    description: str = ""


class ManualFieldBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    expression: str = ""
    datatype: str = ""
    description: str = ""
    label: str = ""
    previous: str = ""  # nom avant modification : un renommage, pas un remplacement


class ManualDatasetBody(BaseModel):
    """Dataset manuel (ticket 1c68a20a). `confirm` : appliquer même si des liens
    du domaine sont touchés ; sans lui, la réponse les liste et rien n'est écrit."""

    model_config = ConfigDict(extra="forbid")
    name: str = ""
    consultable: bool = True
    source: str = ""
    description: str = ""
    fields: list[ManualFieldBody] = []
    primary_key: list[str] = []
    unique_keys: list[list[str]] = []
    confirm: bool = False

    def as_input(self) -> DatasetInput:
        return DatasetInput(
            name=self.name,
            consultable=self.consultable,
            source=self.source,
            description=self.description,
            fields=[FieldInput(**f.model_dump()) for f in self.fields],
            primary_key=self.primary_key,
            unique_keys=self.unique_keys,
        )


class MetricBody(BaseModel):
    """Métrique de modèle (ticket 68acadff) : nom, datasets sur lesquels elle porte
    (au moins un), expression SQL, type facultatif, description."""

    model_config = ConfigDict(extra="forbid")
    name: str = ""
    datasets: list[str] = []
    expression: str = ""
    datatype: str = ""
    description: str = ""

    def as_input(self) -> MetricInput:
        return MetricInput(**self.model_dump())


class FieldsBody(BaseModel):
    """Champs disponibles de l'asset à reprendre dans un dataset dérivé (ticket
    f4cf2f77)."""

    model_config = ConfigDict(extra="forbid")
    fields: list[str] = []


class FieldLinkBody(BaseModel):
    """Lier des champs d'un dataset manuel (ticket 80bb56af) : même forme que pour
    un asset (`{champ : propriété du référentiel}`, tout le groupe d'une clé
    composée en une fois ; `replace` : champ dont le groupe actuel est remplacé)."""

    model_config = ConfigDict(extra="forbid")
    referentiel: str = ""
    links: dict[str, str] = {}
    replace: str | None = None


class LayoutBody(BaseModel):
    """Mise en page du diagramme d'un domaine (ticket 05744921), sous l'une de ces deux
    formes, jamais les deux : `positions` — par nom de dataset, `{x, y}` — ou `extend` —
    l'annexe rendue par le composant `<urban-class>` (`getSource().extend`), dont seules
    les positions des boîtes du diagramme sont gardées. Les valeurs sont laissées libres
    ici : `write_layout` les vérifie, pour un refus au code stable."""

    model_config = ConfigDict(extra="forbid")
    positions: dict[str, Any] | None = None
    extend: dict[str, Any] | None = None


class DatasetLayoutBody(BaseModel):
    """Mise en page du diagramme consultable depuis un dataset : `positions`, par nom de
    dataset. L'annexe du composant n'est pas acceptée ici (voir la route)."""

    model_config = ConfigDict(extra="forbid")
    positions: dict[str, Any]


class AddedLayoutBody(BaseModel):
    """Mise en page d'un diagramme ajouté (ticket 2edcc93e) : `positions`, par clé de
    dataset (`<domaine>/<dataset>`). Rien d'autre du diagramme ne s'écrit par là."""

    model_config = ConfigDict(extra="forbid")
    positions: dict[str, Any]


class DiagramRefBody(BaseModel):
    """Un dataset d'un domaine, désigné par son domaine et son nom (ticket 579e0064)."""

    model_config = ConfigDict(extra="forbid")
    domain: str
    dataset: str


class DiagramObjectBody(DiagramRefBody):
    """Un dataset choisi dans un diagramme ajouté, avec sa position s'il en a une (laissée
    libre ici : `write_added_diagram` la vérifie, pour un refus au code stable)."""

    position: dict[str, Any] | None = None


class DiagramLinkBody(BaseModel):
    """Un lien propre au diagramme : purement graphique, un libellé facultatif."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    source: DiagramRefBody = Field(alias="from")
    target: DiagramRefBody = Field(alias="to")
    label: str = Field(default="", max_length=200)


class AddedDiagramBody(BaseModel):
    """Un diagramme ajouté à un domaine, en entier : son nom (le slug de son fichier en
    vient), les datasets choisis et ses liens propres. Rien d'autre ne s'y écrit."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    objects: list[DiagramObjectBody] = []
    links: list[DiagramLinkBody] = []

    def as_diagram(self) -> AddedDiagram:
        return AddedDiagram(
            slug="",
            name=self.name,
            objects=[DiagramObject(o.domain, o.dataset, o.position) for o in self.objects],
            links=[
                DiagramLink(
                    (lk.source.domain, lk.source.dataset),
                    (lk.target.domain, lk.target.dataset),
                    lk.label,
                )
                for lk in self.links
            ],
        )


class _Ctx:
    def __init__(
        self,
        workdir: DraftWorkdir,
        space: GitSpace,
        ref: str,
        username: str,
        token: str | None,
    ) -> None:
        self.workdir, self.space, self.ref = workdir, space, ref
        self.username, self.token = username, token

    async def read(self, fn: Any) -> Any:
        try:
            return await self.workdir.read_branch(
                self.space.id, self.ref, self.space.repo_url, self.username, self.token, fn
            )
        except WorkdirError as exc:
            raise _workdir_error(exc) from None

    async def write(
        self, author: str, message: str, fn: Any, *, offload: bool = False
    ) -> str | None:
        """`offload` : `fn` tourne dans un fil, sous le verrou de la vue (tickets
        cec00d29 et ccbb8cdc)."""
        try:
            return await self.workdir.commit_to_branch(
                self.space.id,
                self.ref,
                self.space.repo_url,
                self.username,
                self.token,
                author,
                author,
                message,
                fn,
                offload=offload,
            )
        except WorkdirError as exc:
            raise _workdir_error(exc) from None


def _workdir_error(exc: WorkdirError) -> ApiError:
    return ApiError(exc.code, status_code=404 if exc.code == "branch_not_found" else 502)


def domain_api_error(exc: DomainError) -> ApiError:
    """La réponse d'un domaine refusé ; sert aussi la suppression d'une source qui
    convertit des datasets (ticket f131a8a5)."""
    known = {
        "domain_name_invalid": 400,
        "dataset_name_taken": 409,
        "relationship_cross_document": 400,
        "relationship_columns_mismatch": 400,
        # Relations et références à la main (ticket 4e856094).
        "relationship_dataset_missing": 400,
        "relationship_column_unknown": 400,
        "relationship_name_taken": 409,
        "relationship_not_found": 404,
        "reference_dataset_missing": 400,
        "reference_name_taken": 409,
        "reference_not_found": 404,
        # Dataset manuel (ticket 1c68a20a).
        "dataset_name_invalid": 400,
        "dataset_source_required": 400,
        "field_name_required": 400,
        "field_name_taken": 400,
        "field_expression_required": 400,
        "field_datatype_invalid": 400,
        "key_field_missing": 400,
        "dataset_derived_readonly": 409,
        "dataset_not_found": 404,
        # Champs disponibles d'un dataset dérivé (ticket f4cf2f77).
        "dataset_not_derived": 409,
        "field_not_available": 409,
        # Métriques de modèle (ticket 68acadff).
        "metric_name_required": 400,
        "metric_name_taken": 409,
        "metric_expression_required": 400,
        "metric_datatype_invalid": 400,
        "metric_datasets_required": 400,
        "metric_dataset_missing": 400,
        "metric_cross_document": 400,
        "metric_not_found": 404,
        # Fichiers d'un domaine, un jeu par dataset (ticket 8962ed8d) : le slug du nom
        # d'un dataset nomme ses fichiers ; puis les règles d'un fichier de dataset
        # écrit à la main, refusé à la lecture.
        "dataset_slug_taken": 409,
        "dataset_slug_empty": 400,
        "dataset_file_duplicate": 400,
        "dataset_document_models": 400,
        "dataset_document_model_name": 400,
        "dataset_document_links": 400,
        "dataset_document_datasets": 400,
        "dataset_document_file_name": 400,
        # Mise en page des diagrammes (ticket 05744921) : une position qui n'est pas
        # `{x, y}` en nombres finis, une demande sans positions exploitables, un
        # fichier `.class.yaml` écrit à la main qui porte autre chose que des positions.
        "diagram_position_invalid": 400,
        "diagram_layout_invalid": 400,
        "class_document_invalid": 400,
        # Diagrammes ajoutés à un domaine (ticket 579e0064) : fichier écrit à la main
        # invalide, dataset choisi mal désigné, nom sans slug ou déjà pris.
        "class_diagram_invalid": 400,
        "class_diagram_object_invalid": 400,
        "class_diagram_name_invalid": 400,
        "class_diagram_name_taken": 409,
        # Document Ossie complet (ticket 02705240) : aucun dataset de la nature demandée.
        "domain_ossie_empty": 404,
    }
    code = exc.code if exc.code in known else "domain_invalid"
    return ApiError(code, status_code=known.get(exc.code, 400), detail=exc.detail)


class _NotFound(Exception):
    pass


class _Taken(Exception):
    pass


class _DomainCreateRefused(Exception):
    pass


class _NeedsConfirm(Exception):
    def __init__(self, impacts: list[Impact]) -> None:
        super().__init__("confirm")
        self.impacts = impacts


class _NotRetained(Exception):
    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


async def _ctx(
    conn: ConnDep,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> tuple[_Ctx, str]:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    return _Ctx(workdir, space, branch.git_ref, username, token), branch.git_ref


async def _graph(conn: ConnDep, ctx: _Ctx, branch_id: uuid.UUID) -> ReferenceGraph:
    try:
        explorer = await ensure_index(
            conn, ctx.workdir, ctx.space, ctx.ref, ctx.username, ctx.token
        )
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return reference_graph(explorer, DEFAULT_MODE)


def _dataset_payload(
    ds: Dataset,
    targets: Mapping[str, LinkTarget] | None = None,
    state: AssetState | None = None,
    raw_tags: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    """`targets` (référentiels de la vue) : donné, chaque champ lié porte l'état de
    son lien (tickets 65235f64, 80bb56af) ; sinon le lien brut seulement.
    `state` (dataset dérivé) : l'état de son asset et ses champs disponibles
    (ticket f4cf2f77) ; sinon `asset_state` vaut None."""
    views = field_link_views(ds, targets) if targets is not None else {}

    def field_payload(f: DomainField) -> dict[str, object]:
        out: dict[str, object] = asdict(f)
        view = views.get(f.name)
        out["referentiel"] = {**asdict(view), "inherited": ds.derived} if view is not None else None
        return out

    return {
        "name": ds.name,
        "source": ds.source,
        "consultable": ds.consultable,
        "derived": ds.derived,
        "asset": asdict(ds.asset) if ds.asset else None,
        "description": ds.description,
        "fields": [field_payload(f) for f in ds.fields],
        "primary_key": ds.primary_key,
        "unique_keys": ds.unique_keys,
        "asset_state": state.state if state else None,
        "available_fields": [asdict(a) for a in state.available] if state else [],
        # Tags du dataset dérivé (ticket c3439b15), en lecture et distingués : ceux de
        # son asset, et ceux que les règles posent sur l'objet raw de l'asset.
        "asset_tags": state.tags if state else [],
        "raw_tags": raw_tags or [],
        "enum_members": state.enum_members if state else [],
    }


def _summary(domain: Domain) -> dict[str, object]:
    return {
        "name": domain.name,
        "label": domain.label or domain.name,
        "description": domain.description,
        "consultable": sum(1 for d in domain.datasets if d.consultable),
        "virtual": sum(1 for d in domain.datasets if not d.consultable),
        "metric_count": len(domain.metrics),
        # Appartenance des assets, pour la Curation (« dans les domaines … »).
        # `dataset` : son nom dans ce domaine, pour le renommer depuis la Curation
        # (ticket a35376b9) ; deux domaines peuvent nommer différemment le même asset.
        "assets": [{**asdict(d.asset), "dataset": d.name} for d in domain.datasets if d.asset],
        "warnings": domain.warnings,
    }


def _detail(
    domain: Domain,
    targets: Mapping[str, LinkTarget] | None = None,
    states: Mapping[str, AssetState] | None = None,
    explorer: ExplorerIndex | None = None,
) -> dict[str, object]:
    found = states or {}

    def raw_tags(ds: Dataset) -> list[dict[str, str]]:
        # Un asset retiré (« missing ») ne donne rien au dataset : ni ses tags ni
        # ceux de son objet raw, comme pour ses champs disponibles.
        state = found.get(ds.name)
        if explorer is None or ds.asset is None or state is None or state.state == ASSET_MISSING:
            return []
        return raw_rule_tags(explorer.sources, ds.asset.source, ds.asset.path)

    return {
        **_summary(domain),
        "datasets": [
            _dataset_payload(d, targets, found.get(d.name), raw_tags(d)) for d in domain.datasets
        ],
        "relationships": [asdict(r) for r in domain.relationships],
        "references": [asdict(r) for r in domain.references],
        "metrics": [asdict(m) for m in domain.metrics],
        # Types proposés par le formulaire du dataset manuel : servis d'ici pour que
        # l'écran n'ait pas sa propre liste (ticket 9bfa21d7 : une liste unique).
        "datatypes": list(DATATYPES),
    }


def _plan_payload(plan: AddPlan) -> dict[str, object]:
    def link(item: Link) -> dict[str, object]:
        return asdict(item)

    return {
        "added": [_dataset_payload(d) for d in plan.added],
        "already": plan.already,
        "links": [link(lk) for lk in plan.links],
        "ignored": plan.ignored,
    }


def _read_or_raise(root: Path, name: str) -> Domain:
    domain = read_domain(root, name)  # DomainError : document invalide, à l'appelant
    if domain is None:
        raise _NotFound(name)
    return domain


@router.get("")
async def list_branch_domains(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    domains: list[Domain] = await ctx.read(list_domains)
    return {"domains": [_summary(d) for d in domains]}


@router.post("", status_code=201)
async def create_branch_domain(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: DomainCreate,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, CREATE)
    name = body.name.strip()
    if not is_valid_domain_name(name):
        raise ApiError("domain_name_invalid", status_code=400, detail=name)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    domain = Domain(name=name, label=body.label.strip(), description=body.description.strip())

    def write(root: Path) -> None:
        if name in list_domain_names(root):
            raise _Taken(name)
        write_domain(root, domain)

    try:
        await ctx.write(user.email, f"domaine {name} : créer", write)
    except _Taken:
        raise ApiError("domain_name_taken", status_code=409, name=name) from None
    log.info("domain_created", name=name, author=user.email)
    return _summary(domain)


async def _domain_for_diagram(
    conn: ConnDep,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> Domain:
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    try:
        domain: Domain = await ctx.read(lambda root: _read_or_raise(root, name))
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    return domain


async def _diagram_read[T](
    conn: ConnDep,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    read: Callable[[Path, Domain], T],
) -> T:
    """Lit le domaine `name` dans la copie de la branche et applique `read` à la copie et au
    domaine ; mêmes refus que la lecture du domaine."""
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    try:
        result: T = await ctx.read(lambda root: read(root, _read_or_raise(root, name)))
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    return result


@router.get("/{name}")
async def get_branch_domain(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    # Un asset orphelin : son objet n'est plus dans le raw de l'espace, en base.
    raw = await db_raw_state(conn, space_id)

    def read(root: Path) -> tuple[Domain, dict[str, LinkTarget], dict[str, AssetState]]:
        domain = _read_or_raise(root, name)
        return domain, read_targets(root), asset_states(root, domain, raw)

    try:
        domain, targets, states = await ctx.read(read)
        # L'index de l'Explorateur porte les tags posés par règles (ticket c3439b15) ;
        # relu, pas recalculé, quand rien n'a bougé.
        explorer = await ensure_index(
            conn, ctx.workdir, ctx.space, ctx.ref, ctx.username, ctx.token
        )
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    except WorkdirError as exc:
        raise _workdir_error(exc) from None
    return _detail(domain, targets, states, explorer)


@router.get("/{name}/ossie-document")
async def get_domain_ossie_document(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    kind: Literal["consultable", "virtual"] = "consultable",
) -> Response:
    """Le document Ossie 0.1.1 complet du domaine (ticket docflow 02705240) : ses datasets
    consultables (`kind=consultable`) ou virtuels (`kind=virtual`), leurs relations et leurs
    métriques, assemblé à la demande depuis les fichiers du domaine dans le brouillon, et
    jamais écrit. En pièce jointe, sous `<domaine>.ossie.yaml` ou
    `<domaine>.virtuel.ossie.yaml`. Refus : `domain_not_found`, `domain_ossie_empty` (aucun
    dataset de cette nature), ou la règle du domaine en cause (fichier écrit à la main)."""
    consultable = kind == "consultable"

    def read(root: Path, domain: Domain) -> str:
        return assemble_ossie_document(domain, consultable)

    text = await _diagram_read(conn, crypto, workdir, space_id, branch_id, name, read)
    filename = ossie_document_name(name, consultable)
    return Response(
        content=text.encode("utf-8"),
        media_type="application/yaml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{name}/diagram")
async def get_domain_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """Le diagramme entité-relation du domaine, pour le composant `<urban-class>` (tickets
    docflow ca36a0b8 et 5d908702) : son texte Mermaid, généré depuis le domaine tel qu'il
    est lu ici et jamais stocké ; son annexe, où chaque entité référence son dataset (le
    contenu vient de `/diagram/schema`) et porte la position rangée pour elle ; ce qui
    relie chaque boîte et chaque liaison au dataset, à la relationship ou à la référence
    qu'elles montrent ; et `revision`, l'empreinte de ce que le diagramme montre, que
    l'écran compare pour dire « le modèle a changé ». Mêmes droits que la lecture du
    domaine. La mise en page se range par `/diagram/layout` (ticket 05744921)."""

    def read(root: Path, domain: Domain) -> dict[str, object]:
        return domain_diagram(domain).payload(stored_positions(root, domain))

    return await _diagram_read(conn, crypto, workdir, space_id, branch_id, name, read)


@router.get("/{name}/diagram/schema")
async def get_domain_diagram_schema(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    cle: str,
) -> dict[str, object]:
    """Le JSON Schema du dataset de clé `cle` (`<domaine>/<dataset>`, la `reference.cle`
    d'une entité du diagramme) : ce que le délégué `schemaResolver` du composant rend pour
    une boîte « par référence » (ticket 5d908702). Un dataset qui n'est plus dans le domaine
    donne 404 : le composant affiche alors son avertissement, le reste du diagramme intact."""
    domain = await _domain_for_diagram(conn, crypto, workdir, space_id, branch_id, name)
    wanted = split_dataset_key(cle)
    dataset = (
        next((d for d in domain.datasets if d.name == wanted[1]), None)
        if wanted is not None and wanted[0] == domain.name
        else None
    )
    if dataset is None:
        raise ApiError("domain_dataset_not_found", status_code=404, name=cle)
    return dataset_schema(domain, dataset)


@router.get("/{name}/datasets/{dataset}/diagram")
async def get_dataset_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
) -> dict[str, object]:
    """Le diagramme consultable depuis un dataset (ticket 947f7416, décisions 7 et 8 de
    l'epic dfd37035) : le dataset et ses voisins directs, reliés à lui par une relation ou
    une référence, avec tous les liens du domaine entre ces boîtes. Même forme que le
    diagramme du domaine ; généré à chaque ouverture, jamais stocké. Sa mise en page se
    range par `/datasets/{dataset}/diagram/layout`. Un dataset qui n'est pas dans le
    domaine : `dataset_not_found`. Les positions rangées pour lui y sont, dans l'annexe."""

    def read(root: Path, domain: Domain) -> dict[str, object] | None:
        found = domain.dataset(dataset)
        if found is None:
            return None
        return dataset_diagram(domain, found).payload(stored_positions(root, domain, dataset))

    result = await _diagram_read(conn, crypto, workdir, space_id, branch_id, name, read)
    if result is None:
        raise ApiError("dataset_not_found", status_code=404, detail=dataset)
    return result


@router.patch("/{name}")
async def edit_branch_domain(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: DomainEdit,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    edited: list[Domain] = []

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        domain.label = body.label.strip()
        domain.description = body.description.strip()
        write_domain(root, domain)
        edited.append(domain)

    try:
        await ctx.write(user.email, f"domaine {name} : libellé et description", write)
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    log.info("domain_edited", name=name, author=user.email)
    return _summary(edited[0])


@router.delete("/{name}", status_code=204)
async def delete_branch_domain(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> None:
    await require_kind(conn, user, space_id, DOMAIN, DELETE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def write(root: Path) -> None:
        if not delete_domain(root, name):
            raise _NotFound(name)

    try:
        await ctx.write(user.email, f"domaine {name} : supprimer", write)
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    log.info("domain_deleted", name=name, author=user.email)


@router.delete("/{name}/datasets/{dataset}", status_code=204)
async def remove_domain_dataset(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
) -> None:
    """Retire un dataset du domaine (ses relations et références avec lui) ;
    l'asset reste retenu dans la Curation."""
    await require_kind(conn, user, space_id, DATASET, DELETE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        if not remove_dataset(domain, dataset):
            raise _NotFound(dataset)
        write_domain(root, domain)

    try:
        await ctx.write(user.email, f"domaine {name} : retirer {dataset}", write)
    except _NotFound:
        raise ApiError("domain_dataset_not_found", status_code=404, name=dataset) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None


def _impacts(impacts: list[Impact]) -> list[dict[str, object]]:
    # `count` n'est porté que par un impact anonymisé (citation que la personne ne
    # peut pas lire) : absent ailleurs, la forme des autres impacts ne change pas.
    return [{k: v for k, v in asdict(i).items() if k != "count" or v is not None} for i in impacts]


# Ce qu'un renommage seul envoie : tout autre champ présent porte une structure.
_RENAME_ONLY = frozenset({"name", "confirm"})


async def _save_manual(
    ctx: _Ctx,
    user_email: str,
    name: str,
    body: ManualDatasetBody,
    current: str | None,
    rights: CitationRights | None = None,
) -> dict[str, object]:
    """`rights` : ce que la personne peut lire et écrire hors du domaine (glossaire,
    cartographie), à fournir pour une modification, qui peut renommer le dataset."""
    result: dict[str, object] = {}
    # Champs présents dans la requête, pas leurs valeurs : `consultable` vaut vrai par
    # défaut, un renommage seul ne doit pas être lu comme une structure envoyée.
    structure = bool(body.model_fields_set - _RENAME_ONLY)

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        dataset, impacts = save_manual_dataset(
            domain, body.as_input(), current, structure=structure
        )
        # Hors du domaine (ticket a35376b9, critère 7) : définitions et objets de
        # cartographie qui citent le dataset suivent, listés dans la même confirmation,
        # si la personne a le droit de les écrire et qu'aucun n'est verrouillé :
        # sinon refus avant toute écriture, confirmé ou non (`check_citations`).
        citations = (
            file_find_citations(root, name, current, dataset.name)
            if current is not None
            else Citations()
        )
        outside: list[Impact] = []
        if citations:
            if rights is None:
                raise RuntimeError("droits hors du domaine non fournis pour une modification")
            # Ticket F3 : le droit sur chaque objet cité est celui de son type, objet ou
            # relation selon le type (lu ici, avant toute écriture).
            cited = [c.obj.type for c in citations.objects] + [c.type for c in citations.links]
            typed = rights.with_types(kinds_of(root, cited))
            outside = check_citations(citations, typed, impacts)
        if (impacts or outside) and not body.confirm:
            # Rien n'est écrit : l'écran montre ce qui sera touché (critère 7).
            raise _NeedsConfirm(impacts + outside)
        write_domain(root, domain)
        # Après le domaine : la contrainte de domaine d'un objet cité vérifie que le
        # nouveau nom y existe. Un refus annule tout l'enregistrement.
        file_write_citations(root, citations)
        result.update(dataset=_dataset_payload(dataset), impacts=_impacts(impacts + outside))

    verb = "créer" if current is None else "modifier"
    intent = f"domaine {name} : {verb} le dataset manuel {body.name}"
    if current is not None and not structure:
        intent = f"domaine {name} : renommer le dataset {current} en {body.name.strip()}"
    try:
        # Ticket ccbb8cdc : les objets de cartographie qui citent le dataset sont réécrits
        # avec leurs champs calculés (processus isolé) ; l'attente se fait dans un fil.
        await ctx.write(user_email, intent, write, offload=True)
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except _NeedsConfirm as exc:
        raise ApiError(
            "dataset_change_impacts", status_code=409, impacts=_impacts(exc.impacts)
        ) from None
    except RenameRefused as exc:
        log.info("domain_dataset_rename_refused", name=name, code=exc.code, author=user_email)
        status = 403 if exc.code == "dataset_rename_forbidden" else 409
        raise ApiError(
            exc.code, status_code=status, impacts=_impacts(exc.impacts), **exc.details
        ) from None
    except CartographieError as exc:
        # Un objet cité refusé par les règles de la fiche objet : rien n'est écrit.
        raise carto_api_error(exc) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    log.info("domain_manual_dataset_saved", name=name, dataset=body.name, author=user_email)
    return result


@router.post("/{name}/datasets", status_code=201)
async def create_manual_dataset(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: ManualDatasetBody,
) -> dict[str, object]:
    """Crée un dataset à la main, sans lien avec raw (ticket 1c68a20a)."""
    await require_kind(conn, user, space_id, DATASET, CREATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    return await _save_manual(ctx, user.email, name, body, None)


@router.put("/{name}/datasets/{dataset}")
async def edit_manual_dataset(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
    body: ManualDatasetBody,
) -> dict[str, object]:
    """Modifie un dataset manuel. Un dataset dérivé ne peut qu'être renommé (ticket
    a35376b9) : le corps ne porte alors que `name` (et `confirm`) ; toute structure
    envoyée pour lui est refusée (`dataset_derived_readonly`)."""
    # Renommer un dérivé est « modifier » sur Dataset (ticket 6aee9bd6) ; ce droit
    # s'ajoute aux contrôles des citations ci-dessous (`definitions:write`,
    # `cartographie:write`, objets verrouillés), il ne les remplace pas (critère 6).
    await require_kind(conn, user, space_id, DATASET, UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    # Droits relus dans l'espace, comme les gardes d'API : ceux du glossaire et, type par
    # type, de la cartographie (ticket F3) décident si les citations hors du domaine
    # peuvent suivre.
    rights = CitationRights.of(
        await load_capabilities(conn, user, space_id),
        await load_kind_rights(conn, user, space_id),
    )
    return await _save_manual(ctx, user.email, name, body, dataset, rights)


@router.post("/{name}/datasets/{dataset}/fields")
async def add_derived_dataset_fields(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
    body: FieldsBody,
) -> dict[str, object]:
    """Reprend dans un dataset dérivé des champs que son asset a gagnés (ticket
    f4cf2f77) : l'écran du domaine les propose, ils ne sont jamais ajoutés seuls."""
    await require_kind(conn, user, space_id, DATASET, UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    added: list[str] = []

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        ds = domain.dataset(dataset)
        if ds is None:
            raise DomainError("dataset_not_found", dataset)
        if not ds.derived or ds.asset is None:
            raise DomainError("dataset_not_derived", dataset)
        asset = read_asset(root, ds.asset)
        if asset is None:
            raise _NotRetained(ds.asset.path)
        added[:] = add_fields(domain, dataset, asset, body.fields)
        write_domain(root, domain)

    intent = f"domaine {name} : reprendre {', '.join(body.fields)} dans {dataset}"
    try:
        await ctx.write(user.email, intent, write)
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except _NotRetained as exc:
        raise ApiError("asset_not_retained", status_code=404, path=exc.path) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    log.info("domain_fields_added", name=name, dataset=dataset, fields=added, author=user.email)
    return {"ok": True, "fields": added}


def _keys(body: AddBody) -> list[tuple[str, str]]:
    return list(dict.fromkeys((a.source, a.path) for a in body.assets))


def _plan(root: Path, name: str, body: AddBody, graph: ReferenceGraph) -> tuple[Domain, AddPlan]:
    domain = read_domain(root, name)
    if domain is None:
        if not body.create:
            raise _NotFound(name)
        if not is_valid_domain_name(name):
            raise DomainError("domain_name_invalid", name)
        domain = Domain(name=name, label=body.label.strip(), description=body.description.strip())
    assets = read_assets(root)
    for key in _keys(body):
        if key not in assets:
            raise _NotRetained(key[1])
    return domain, plan_add(domain, _keys(body), assets, graph, body.with_references)


@router.post("/{name}/preview")
async def preview_domain_assets(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: AddBody,
) -> dict[str, object]:
    """Ce que l'ajout ferait (datasets, liens déduits, références ignorées),
    sans rien écrire : la fenêtre de confirmation l'affiche."""
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    graph = await _graph(conn, ctx, branch_id)
    try:
        _domain, plan = await ctx.read(lambda root: _plan(root, name, body, graph))
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except _NotRetained as exc:
        raise ApiError("asset_not_retained", status_code=404, path=exc.path) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    return _plan_payload(plan)


@router.post("/{name}/assets")
async def add_domain_assets(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: AddBody,
) -> dict[str, object]:
    """Regroupe des assets dans le domaine : un dataset par asset, et les liens
    acceptés. Un asset déjà présent n'est pas dupliqué."""
    rights = await require_kind(conn, user, space_id, DATASET, CREATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    graph = await _graph(conn, ctx, branch_id)
    result: dict[str, object] = {}

    def write(root: Path) -> None:
        # `create` fait naître le domaine s'il n'existe pas : c'est alors aussi « ajouter »
        # sur Domaine (ticket 6aee9bd6), sinon ce chemin contournerait ce droit. Contrôlé
        # dans l'écriture, seul endroit où l'on sait si le domaine existe.
        if body.create and read_domain(root, name) is None and not rights.allows(DOMAIN, CREATE):
            raise _DomainCreateRefused(name)
        domain, plan = _plan(root, name, body, graph)
        apply_plan(domain, plan, set(body.links) if body.links is not None else None)
        write_domain(root, domain)
        result.update(_plan_payload(plan))

    try:
        commit = await ctx.write(user.email, f"domaine {name} : regrouper des assets", write)
    except _DomainCreateRefused:
        raise kind_refusal(rights, DOMAIN, CREATE) from None
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except _NotRetained as exc:
        raise ApiError("asset_not_retained", status_code=404, path=exc.path) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    log.info("domain_assets_added", name=name, author=user.email, commit=commit)
    return {"commit": commit, **result}


async def _change_links(
    ctx: _Ctx, user_email: str, name: str, intent: str, change: Any
) -> list[str]:
    touched: list[str] = []

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        touched[:] = change(root, domain)
        write_domain(root, domain)

    try:
        await ctx.write(user_email, f"domaine {name} : {intent}", write)
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except LinkRefusedError as exc:
        raise ApiError(exc.code, status_code=exc.status, **exc.detail) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    return touched


@router.put("/{name}/datasets/{dataset}/referentiel-link")
async def link_manual_dataset_field(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
    body: FieldLinkBody,
) -> dict[str, object]:
    """Lier un champ d'un dataset manuel à une propriété de référentiel (ticket
    80bb56af), mêmes règles que dans la Curation ; refusé sur un dataset dérivé."""
    await require_kind(conn, user, space_id, DATASET, UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def change(root: Path, domain: Domain) -> list[str]:
        target = read_targets(root).get(body.referentiel)
        if target is None:
            raise LinkRefusedError("referentiel_not_found", 404, name=body.referentiel)
        return link_manual_field(domain, dataset, target, body.links, body.replace)

    fields = await _change_links(
        ctx, user.email, name, f"lier {dataset} à {body.referentiel}", change
    )
    log.info("domain_field_link", name=name, dataset=dataset, fields=fields, author=user.email)
    return {"ok": True, "fields": fields}


@router.delete("/{name}/datasets/{dataset}/referentiel-link")
async def unlink_manual_dataset_field(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
    field: str,
) -> dict[str, object]:
    """Délier un champ d'un dataset manuel : tout son groupe est délié avec lui."""
    await require_kind(conn, user, space_id, DATASET, UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    fields = await _change_links(
        ctx, user.email, name, f"délier {dataset}.{field}",
        lambda _root, domain: unlink_manual_field(domain, dataset, field),
    )  # fmt: skip
    log.info("domain_field_unlink", name=name, dataset=dataset, fields=fields, author=user.email)
    return {"ok": True, "fields": fields}


# --- Relations et références à la main (ticket 4e856094) -----------------------------------
# Gael (19/11) : les relations restent modifiables au niveau du modèle, y compris
# pour les datasets dérivés. La déduction automatique se fait au regroupement
# (ticket 36d35a88) ; ici, seulement ce que la personne demande. Supprimer une
# relation déduite la retire : elle n'est reproposée qu'au prochain regroupement.
# Droits par genre (ticket 6aee9bd6) : relations, références et métriques sont des parties
# du modèle, pas des objets réglables à part ; les ajouter, changer ou retirer est
# « modifier » sur Domaine.


async def _change_domain(
    conn: Any,
    crypto: Any,
    workdir: Any,
    user: Any,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    intent: str,
    change: Callable[[Domain], None],
) -> dict[str, object]:
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    changed: list[Domain] = []

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        change(domain)
        write_domain(root, domain)  # contrôle complet (check_domain, schéma 0.1.1)
        changed.append(domain)

    try:
        await ctx.write(user.email, f"domaine {name} : {intent}", write)
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None
    log.info("domain_links_edited", name=name, intent=intent, author=user.email)
    return _detail(changed[0])


def _relationship(body: RelationshipBody) -> Relationship:
    return Relationship(
        name=body.name.strip(),
        from_dataset=body.from_dataset,
        to_dataset=body.to_dataset,
        from_columns=list(body.from_columns),
        to_columns=list(body.to_columns),
    )


def _index(links: list[Any], name: str, missing: str) -> int:
    found = next((i for i, link in enumerate(links) if link.name == name), None)
    if found is None:
        raise DomainError(missing, name)
    return found


@router.post("/{name}/relationships", status_code=201)
async def create_relationship(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: RelationshipBody,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        domain.relationships.append(_relationship(body))

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"relation {body.name.strip()}", change,
    )  # fmt: skip


@router.put("/{name}/relationships/{relationship}")
async def save_relationship(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    relationship: str,
    body: RelationshipBody,
) -> dict[str, object]:
    """Modifier une relation (son nom compris)."""
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        index = _index(domain.relationships, relationship, "relationship_not_found")
        domain.relationships[index] = _relationship(body)

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"modifie la relation {relationship}", change,
    )  # fmt: skip


@router.delete("/{name}/relationships/{relationship}")
async def delete_relationship(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    relationship: str,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        domain.relationships.pop(
            _index(domain.relationships, relationship, "relationship_not_found")
        )

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"supprime la relation {relationship}", change,
    )  # fmt: skip


@router.post("/{name}/references", status_code=201)
async def create_reference(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: ReferenceBody,
) -> dict[str, object]:
    """Recréer une référence d'objet (après l'avoir supprimée)."""
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        domain.references.append(
            Reference(
                name=body.name.strip(),
                from_dataset=body.from_dataset,
                field=body.field,
                to_dataset=body.to_dataset,
                kind=body.kind,
                cardinality=body.cardinality,
            )
        )

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"référence {body.name.strip()}", change,
    )  # fmt: skip


@router.delete("/{name}/references/{reference}")
async def delete_reference(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    reference: str,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        domain.references.pop(_index(domain.references, reference, "reference_not_found"))

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"supprime la référence {reference}", change,
    )  # fmt: skip


# --- Métriques de modèle (ticket 68acadff) --------------------------------------------------
# Gael (29/11) : métriques de modèle seulement ; modifiables au niveau du modèle, y
# compris pour les datasets dérivés. Mêmes droits et même journal que les relations.


@router.post("/{name}/metrics", status_code=201)
async def create_metric(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: MetricBody,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        save_metric(domain, body.as_input())

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"ajoute la métrique {body.name.strip()}", change,
    )  # fmt: skip


@router.put("/{name}/metrics/{metric}")
async def save_domain_metric(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    metric: str,
    body: MetricBody,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        save_metric(domain, body.as_input(), metric)

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"modifie la métrique {metric}", change,
    )  # fmt: skip


@router.delete("/{name}/metrics/{metric}")
async def delete_domain_metric(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    metric: str,
) -> dict[str, object]:
    await require_kind(conn, user, space_id, DOMAIN, UPDATE)

    def change(domain: Domain) -> None:
        delete_metric(domain, metric)

    return await _change_domain(
        conn, crypto, workdir, user, space_id, branch_id, name,
        f"supprime la métrique {metric}", change,
    )  # fmt: skip


# --- Mise en page des diagrammes (ticket 05744921) ------------------------------
#
# Le texte d'un diagramme est généré à chaque ouverture et n'est jamais rangé ; seule sa
# mise en page l'est, dans `domaines/<domaine>.class.yaml` (domaine entier) et
# `domaines/<domaine>.<nom>.class.yaml` (diagramme consultable depuis un dataset), par
# `domains/documents.py`. Une écriture est une modification du brouillon comme une autre.
#
# Ticket 2edcc93e : avec le mode « host » d'urban-class 1.1.0, les écrans des diagrammes
# sortent de la lecture seule pour qui peut modifier les diagrammes de classes, et rangent
# ici la place des boîtes déplacées (sous la clé `place` de chaque entité servie).


async def _layout_result[T](call: Awaitable[T], name: str) -> T:
    try:
        return await call
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None


def _sent_positions(body: LayoutBody, diagram: DomainDiagram) -> Mapping[str, Any]:
    """Les positions par nom de dataset que porte la demande. De l'annexe du composant, on
    ne garde que la position des boîtes du diagramme (`layout_positions`) ; une position
    présente mais invalide y est refusée, pas ignorée, et une annexe sans `items` n'efface
    pas la mise en page."""
    if (body.positions is None) == (body.extend is None):
        raise DomainError("diagram_layout_invalid")
    if body.positions is not None:
        return body.positions
    items = (body.extend or {}).get("items")
    if not isinstance(items, Mapping):
        raise DomainError("diagram_layout_invalid")
    for dataset, box in diagram.ids().items():
        entry = items.get(box)
        if not isinstance(entry, Mapping) or "position" not in entry:
            continue
        if position_of(entry["position"]) is None:
            raise DomainError("diagram_position_invalid", dataset)
    return diagram.positions(body.extend)


def _domain_layout_payload(layout: Layout, diagram: DomainDiagram) -> dict[str, object]:
    """`positions` : par nom de dataset, telles qu'elles sont rangées. `extend` : les
    mêmes, dans l'annexe à donner au composant avec le texte du diagramme
    (`layout_extend`), par identifiant de boîte. `ignored` : les noms laissés de côté
    parce qu'ils ne sont pas des datasets du domaine."""
    return {
        "positions": layout.positions,
        "extend": layout_extend(layout.positions, diagram.ids()),
        "ignored": layout.ignored,
    }


@router.get("/{name}/diagram/layout")
async def get_domain_diagram_layout(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """La mise en page rangée pour le diagramme du domaine entier
    (`domaines/<domaine>.class.yaml`). Fichier absent : aucune position, sans erreur."""
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def read(root: Path) -> tuple[Domain, Layout]:
        domain = _read_or_raise(root, name)
        return domain, read_layout(root, domain)

    domain, layout = await _layout_result(ctx.read(read), name)
    return _domain_layout_payload(layout, domain_diagram(domain))


@router.put("/{name}/diagram/layout")
async def put_domain_diagram_layout(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: LayoutBody,
) -> dict[str, object]:
    """Range la mise en page du diagramme du domaine entier : elle remplace celle qui
    était rangée. Seul `domaines/<domaine>.class.yaml` change ; sans position, il est
    supprimé. Une valeur invalide est refusée (`diagram_position_invalid`) sans rien
    écrire."""
    # Le diagramme de classes est généré depuis le domaine (ni créé ni supprimé à part) :
    # sa mise en page est son seul geste d'écriture, « modifier » (ticket 6aee9bd6).
    await require_kind(conn, user, space_id, diagram_kind(CLASSES), UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    done: list[tuple[Domain, Layout]] = []

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        positions = _sent_positions(body, domain_diagram(domain))
        done.append((domain, write_layout(root, domain, positions)))

    message = f"domaine {name} : mise en page du diagramme"
    await _layout_result(ctx.write(user.email, message, write), name)
    domain, layout = done[0]
    log.info("domain_layout_written", name=name, boxes=len(layout.positions), author=user.email)
    return _domain_layout_payload(layout, domain_diagram(domain))


def _dataset_layout_payload(layout: Layout) -> dict[str, object]:
    return {"positions": layout.positions, "ignored": layout.ignored}


@router.get("/{name}/datasets/{dataset}/diagram/layout")
async def get_dataset_diagram_layout(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
) -> dict[str, object]:
    """La mise en page rangée pour le diagramme consultable depuis ce dataset
    (`domaines/<domaine>.<nom>.class.yaml`), par nom de dataset. Fichier absent : aucune
    position. Un dataset qui n'est pas dans le domaine : `dataset_not_found`.

    Pas d'annexe du composant ici : les identifiants de boîte appartiennent au texte d'un
    diagramme, et celui d'un dataset n'est pas encore généré (ticket 947f7416)."""
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def read(root: Path) -> Layout:
        return read_layout(root, _read_or_raise(root, name), dataset)

    return _dataset_layout_payload(await _layout_result(ctx.read(read), name))


@router.put("/{name}/datasets/{dataset}/diagram/layout")
async def put_dataset_diagram_layout(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    dataset: str,
    body: DatasetLayoutBody,
) -> dict[str, object]:
    """Range la mise en page du diagramme consultable depuis ce dataset. Seul
    `domaines/<domaine>.<nom>.class.yaml` change : la mise en page du domaine entier et
    celles des autres datasets ne sont pas touchées."""
    await require_kind(conn, user, space_id, diagram_kind(CLASSES), UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)
    done: list[Layout] = []

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        done.append(write_layout(root, domain, body.positions, dataset))

    message = f"domaine {name} : mise en page du diagramme de {dataset}"
    await _layout_result(ctx.write(user.email, message, write), name)
    log.info("dataset_layout_written", name=name, dataset=dataset, author=user.email)
    return _dataset_layout_payload(done[0])


# --- Diagrammes ajoutés à un domaine (ticket 579e0064) --------------------------
#
# Décisions de Gael du 6 décembre 2026 : un diagramme ajouté référence des datasets du
# domaine et d'autres domaines (domaine + nom) avec leur position ; les liens issus des
# relations et des références Ossie sont reconstruits à chaque ouverture, jamais stockés ;
# des liens propres au diagramme s'y ajoutent à la main, purement graphiques. Tout y est en
# lecture seule : rien ne s'écrit dans un domaine depuis ce diagramme. Fichier :
# `domaines/<domaine>.<nom>.diagram.class.yaml`. Droits : le genre « diagramme », type
# « classes » (ticket 6aee9bd6) ; sa seule action réglable, « modifier », garde la
# création, la modification et la suppression.


def _added_summary(slug: str, found: AddedDiagram | DomainError) -> dict[str, object]:
    if isinstance(found, DomainError):
        return {"slug": slug, "name": slug, "objects": 0, "links": 0, "error": found.code}
    return {
        "slug": slug,
        "name": found.name,
        "objects": len(found.objects),
        "links": len(found.links),
        "error": None,
    }


def _added_payload(
    home: str, diagram: AddedDiagram, domains: Mapping[str, Domain | None]
) -> dict[str, object]:
    """Le diagramme ajouté : ce qui est rangé (nom, datasets choisis, liens propres) et le
    diagramme à dessiner, positions comprises (par clé de dataset)."""
    drawn, positions = added_drawing(home, diagram, domains)
    return {
        "slug": diagram.slug,
        "name": diagram.name,
        "objects": [
            {"domain": o.domain, "dataset": o.dataset, "position": o.position}
            for o in diagram.objects
        ],
        "links": [
            {
                "from": {"domain": lk.source[0], "dataset": lk.source[1]},
                "to": {"domain": lk.target[0], "dataset": lk.target[1]},
                "label": lk.label,
            }
            for lk in diagram.links
        ],
        "diagram": drawn.payload(positions),
    }


async def _added_result[T](call: Awaitable[T], name: str, slug: str = "") -> T:
    try:
        return await call
    except _NotFound:
        raise ApiError("domain_not_found", status_code=404, name=name) from None
    except _AddedNotFound:
        raise ApiError("class_diagram_not_found", status_code=404, detail=slug) from None
    except DomainError as exc:
        raise domain_api_error(exc) from None


class _AddedNotFound(Exception):
    pass


@router.get("/{name}/class-diagrams")
async def list_class_diagrams(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
) -> dict[str, object]:
    """Les diagrammes ajoutés au domaine, et les datasets qu'on peut y choisir : ceux de
    tous les domaines de la branche, chacun avec son domaine."""
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def read(root: Path) -> tuple[list[tuple[str, AddedDiagram | DomainError]], list[Domain]]:
        domain = _read_or_raise(root, name)
        return list_added_diagrams(root, domain), list_domains(root)

    diagrams, domains = await _added_result(ctx.read(read), name)
    return {
        "diagrams": [_added_summary(slug, found) for slug, found in diagrams],
        "datasets": [
            {
                "domain": d.name,
                "domain_label": d.label or d.name,
                "dataset": ds.name,
                "consultable": ds.consultable,
            }
            for d in domains
            for ds in d.datasets
        ],
    }


@router.get("/{name}/class-diagrams/{slug}")
async def get_class_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    _: CurationRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    slug: str,
) -> dict[str, object]:
    """Un diagramme ajouté, à dessiner : ses datasets (introuvables compris), les liens
    Ossie reconstruits entre eux et ses liens propres."""
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def read(root: Path) -> dict[str, object]:
        domain = _read_or_raise(root, name)
        diagram = read_added_diagram(root, domain, slug)
        if diagram is None:
            raise _AddedNotFound(slug)
        return _added_payload(domain.name, diagram, other_domains(root, diagram))

    result: dict[str, object] = await _added_result(ctx.read(read), name, slug)
    return result


async def _write_added(
    ctx: _Ctx,
    user: Any,
    name: str,
    message: str,
    change: Callable[[Path, Domain], AddedDiagram],
    slug: str = "",
) -> dict[str, object]:
    done: list[dict[str, object]] = []

    def write(root: Path) -> None:
        domain = _read_or_raise(root, name)
        diagram = change(root, domain)
        done.append(_added_payload(domain.name, diagram, other_domains(root, diagram)))

    await _added_result(ctx.write(user.email, f"domaine {name} : {message}", write), name, slug)
    return done[0]


@router.post("/{name}/class-diagrams", status_code=201)
async def create_class_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    body: AddedDiagramBody,
) -> dict[str, object]:
    """Ajoute un diagramme au domaine (critère 1) : `<domaine>.<nom>.diagram.class.yaml`
    est créé dans le brouillon. Un nom dont le slug est déjà pris : 409."""
    await require_kind(conn, user, space_id, diagram_kind(CLASSES), UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def change(root: Path, domain: Domain) -> AddedDiagram:
        return write_added_diagram(root, domain, body.as_diagram())

    result = await _write_added(ctx, user, name, f"ajoute le diagramme {body.name}", change)
    log.info("class_diagram_created", name=name, slug=result["slug"], author=user.email)
    return result


@router.put("/{name}/class-diagrams/{slug}")
async def save_class_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    slug: str,
    body: AddedDiagramBody,
) -> dict[str, object]:
    """Range le diagramme ajouté en entier : nom (un nouveau nom renomme le fichier),
    datasets choisis et leurs positions, liens propres. Seul son fichier change : aucun
    fichier de domaine n'est touché (critère 4)."""
    await require_kind(conn, user, space_id, diagram_kind(CLASSES), UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def change(root: Path, domain: Domain) -> AddedDiagram:
        if read_added_diagram(root, domain, slug) is None:
            raise _AddedNotFound(slug)
        return write_added_diagram(root, domain, body.as_diagram(), previous=slug)

    result = await _write_added(ctx, user, name, f"diagramme {slug}", change, slug)
    log.info("class_diagram_saved", name=name, slug=slug, author=user.email)
    return result


@router.put("/{name}/class-diagrams/{slug}/layout")
async def save_class_diagram_layout(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    slug: str,
    body: AddedLayoutBody,
) -> dict[str, object]:
    """Range la place des boîtes d'un diagramme ajouté, déplacées dans l'écran (ticket
    2edcc93e) : seul son fichier change, et seulement ses positions ; ses datasets, ses
    liens propres et son nom restent tels quels (critère 3). Même droit que le reste du
    diagramme : « modifier » du type « classes »."""
    await require_kind(conn, user, space_id, diagram_kind(CLASSES), UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def change(root: Path, domain: Domain) -> AddedDiagram:
        placed = write_added_layout(root, domain, slug, body.positions)
        if placed is None:
            raise _AddedNotFound(slug)
        return placed

    message = f"mise en page du diagramme {slug}"
    result = await _write_added(ctx, user, name, message, change, slug)
    log.info("class_diagram_layout_saved", name=name, slug=slug, author=user.email)
    return result


@router.delete("/{name}/class-diagrams/{slug}", status_code=204)
async def delete_class_diagram(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: CurationAccess,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    name: str,
    slug: str,
) -> None:
    """Supprime le diagramme ajouté (son fichier seul : les datasets ne bougent pas)."""
    await require_kind(conn, user, space_id, diagram_kind(CLASSES), UPDATE)
    ctx, _ref = await _ctx(conn, crypto, workdir, space_id, branch_id)

    def write(root: Path) -> None:
        if not delete_added_diagram(root, _read_or_raise(root, name), slug):
            raise _AddedNotFound(slug)

    message = f"domaine {name} : supprime le diagramme {slug}"
    await _added_result(ctx.write(user.email, message, write), name, slug)
    log.info("class_diagram_deleted", name=name, slug=slug, author=user.email)
