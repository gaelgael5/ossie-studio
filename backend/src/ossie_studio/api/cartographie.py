"""Écran « Cartographie » : les types de l'espace en vignettes, ajouter un type
(epic « Cartographie — types et objets », ticket e7521e80), personnaliser un type
(ticket 5c39d4df). Les objets : `api/cartographie_objects.py`.

Comme les Référentiels : les lectures voient la vue de la personne (publié + son
brouillon), les écritures vont dans son **brouillon**, sur toute branche, racine
comprise (bug e7deb2b9) ; rien n'atteint la branche avant la publication. Le
format et ses contrôles sont ceux de `cartographie/` (enablers f8167ae1 et
0e088eaa), jamais refaits ici.
"""

from __future__ import annotations

import uuid
from functools import cache
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import CartographieRead, CartographieWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.catalog import ArchimateType, catalog
from ossie_studio.cartographie.categories import Category, TypeCategories, cleaned
from ossie_studio.cartographie.computed import Computed, RelationComputed
from ossie_studio.cartographie.detail_documents import attached_documents
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.format import effective_details
from ossie_studio.cartographie.indexed import IndexedCartographie
from ossie_studio.cartographie.indexed import load as indexed_load
from ossie_studio.cartographie.key_rule_setting import KeyRule
from ossie_studio.cartographie.model import (
    ARCHIMATE_KEY,
    AS_OBJECT_KEY,
    BASE_PROPERTIES,
    CARTO_DIR,
    DETAILS_KEY,
    RELATIONS_KEY,
    SEQUENCE_ICON_KEY,
    SOURCE_OWNER_BASES,
    SOURCE_OWNER_KEY,
    STYLE_KEY,
    TYPE_TRIGRAM_KEY,
    CartoType,
    check_type,
    details_allowed,
    dump_type,
    is_source_owner,
    normalized_trigram,
    ordered_details,
    parse_relations,
    properties_schema,
    relation_style,
    seen_as_object,
    type_keyword_problems,
    type_path,
)
from ossie_studio.cartographie.object_links import allowed_payload
from ossie_studio.cartographie.referentiel_links import extend_path
from ossie_studio.cartographie.renames import follow_type_renames
from ossie_studio.cartographie.rules import involved_relations
from ossie_studio.cartographie.sequence_icons import type_icon
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.cartographie.space import (
    Cartographie,
    delete_type,
    read_cartographie,
    repair_relations,
    save_type,
)
from ossie_studio.cartographie.type_locks import TypeLocks
from ossie_studio.cartographie.type_overview import type_overview
from ossie_studio.contrats.raw import db_raw_contracts
from ossie_studio.definitions.properties import check_property_definitions
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.slugs import is_valid_slug
from ossie_studio.sources.pending import db_pending_sources
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

# Assets du composant de diagramme `urban-archimate` (sous /api : seul préfixe relayé
# par le nginx du front ; jamais par un CDN).
ARCHIMATE_EDITOR_PATH = "/api/archimate"
# Et ceux de l'éditeur de processus BPMN `urban-bpmn` (ticket 48335b93).
BPMN_EDITOR_PATH = "/api/bpmn"
# L'éditeur des décisions DMN (urban-dmn, ticket 370d1409), même principe.
DMN_EDITOR_PATH = "/api/dmn"
# L'éditeur des diagrammes de séquence (urban-sequence), même principe.
SEQUENCE_EDITOR_PATH = "/api/sequence"

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")


class TypeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""
    archimate: str = ""
    # Documents de détail (`x-details`, tickets 2b16e67b, 53812186 et 2e089666) : `bpmn`,
    # `dmn` ou `sequence`, selon le type ArchiMate (`DETAIL_BASES`) ; une valeur seule ou
    # une liste ; « » ou vide : aucun.
    details: str | list[str] = ""
    # Trigramme du type (`x-trigram`, ticket 68e9dbd1) : obligatoire à l'ajout (refus
    # « carto_type_invalid », problème « type_trigram_required ») ; mis en majuscules.
    trigram: str = ""
    # Sa description (Gael, 13/12/2026), facultative.
    description: str = Field(default="", max_length=10_000)


class CategoryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str
    label: str


class CategoriesBody(BaseModel):
    """Les catégories d'un type (ticket fc3d76ee) : dans l'ordre, et la catégorie
    de chaque propriété rangée."""

    model_config = ConfigDict(extra="forbid")
    categories: list[CategoryBody] = Field(default_factory=list)
    properties: dict[str, str] = Field(default_factory=dict)

    def value(self) -> TypeCategories:
        return TypeCategories(
            [Category(c.slug, c.label.strip()) for c in self.categories], dict(self.properties)
        )


class ConstraintBody(BaseModel):
    """Une contrainte réglée dans l'Inspecteur (ticket 1a0b1abb) : la propriété, le
    genre de cible (`referentiel`, `type` de la cartographie, `domaine`) et la cible."""

    model_config = ConfigDict(extra="forbid")
    property: str = Field(min_length=1, max_length=200)
    kind: Literal["referentiel", "type", "domaine"]
    target: str = Field(min_length=1, max_length=200)


class ComputedBody(BaseModel):
    """Un champ calculé réglé dans l'Inspecteur (ticket 3846b80d) : la propriété (de
    base comprise), le template JSLT et le mode de recalcul."""

    model_config = ConfigDict(extra="forbid")
    property: str = Field(min_length=1, max_length=200)
    template: str = Field(min_length=1, max_length=20_000)
    mode: Literal["chaque_enregistrement", "une_fois"] = "chaque_enregistrement"


class RelationComputedBody(ComputedBody):
    """Une règle par couple de la page Relations (ticket 692dcd89) : type de relation,
    type cible, propriété du type de relation, template et mode."""

    relation: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=200)


class KeyRuleBody(BaseModel):
    """L'identifiant généré du type (ticket 7734ac1c) : la règle est-elle active, et sa
    formule (gardée quand la règle est désactivée). La longueur est vérifiée par le refus
    nommé `key_rule_too_long` ; la borne ici ne fait que limiter la requête."""

    model_config = ConfigDict(extra="forbid")
    actif: bool = False
    formule: str = Field(default="", max_length=20_000)

    def value(self) -> KeyRule:
        return KeyRule(active=self.actif, formula=self.formule)


class SchemaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_: dict[str, Any] = Field(alias="schema")
    # Absent : les catégories du fichier d'extension sont gardées (agents, anciens écrans).
    categories: CategoriesBody | None = None
    # Absent : contraintes et liens vers les référentiels gardés (suivent les renommages).
    # Présent : ils remplacent ceux du fichier, sauf un lien à clé composée, gardé.
    constraints: list[ConstraintBody] | None = Field(default=None, max_length=500)
    # Absent : les champs calculés du fichier sont gardés ; présent : ils le remplacent.
    computed: list[ComputedBody] | None = Field(default=None, max_length=500)
    # Absent : les règles par couple du fichier sont gardées ; présent : elles le remplacent.
    relation_computed: list[RelationComputedBody] | None = Field(default=None, max_length=2000)
    # Bug dbbb3d31 : vrai, une propriété retirée perd ses valeurs dans les objets
    # (confirmé à l'écran) ; faux (défaut), elle est refusée tant qu'un objet l'utilise.
    drop_removed: bool = False
    # Ticket cfb749d4 : absentes, les propriétés masquées du fichier sont gardées.
    hidden: list[str] | None = Field(default=None, max_length=500)
    # Ticket 2cdb871a : les réglages par propriété (section `proprietes` du fichier
    # d'extension : contrôle…), qui remplacent ceux du fichier ; absents, ils sont gardés
    # (et suivent les renommages). La catégorie se règle par `categories`.
    proprietes: dict[str, dict[str, Any]] | None = Field(default=None, max_length=500)
    # Ticket 7734ac1c : l'identifiant généré ; absent, celui du fichier est gardé.
    identifiant: KeyRuleBody | None = None


def api_error(exc: CartographieError) -> ApiError:
    extra: dict[str, object] = dict(exc.detail)
    if exc.problems:
        extra["problems"] = [problem_payload(p) for p in exc.problems]
    return ApiError(f"carto_{exc.code}", status_code=exc.status, **extra)


async def cartographie_target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> CartographieTarget:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    # Le raw de l'espace en base (ticket fe9b62bd) : relations Flux → contrats marqués
    # depuis raw, et espace Contrats. Une empreinte par requête tant que raw ne change pas.
    # Les sources en attente de publication pour la personne (ticket 15183a72) s'y lisent
    # comme celles de sa vue : copier un document, lire un contrat, sans « disparue ».
    raw = (await db_raw_contracts(conn, space_id)).with_pending(
        await db_pending_sources(conn, space_id, branch_id, workdir.user_id)
    )
    return CartographieTarget(
        workdir, space, branch.git_ref, username, token, user.email, contracts_raw=raw
    )


async def draft_states(
    conn: ConnDep, workdir: DraftWorkdir, branch_id: uuid.UUID
) -> dict[str, str]:
    """État dans le brouillon (« created », « modified », « deleted ») des fichiers
    de la cartographie, par chemin — sur les seuls chemins, sans contenu."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return {}
    prefix = f"{CARTO_DIR}/"
    return {
        path: state
        for path, state in await db_list_object_states(conn, draft.id)
        if path.startswith(prefix)
    }


def _attribute(a: Any) -> dict[str, object]:
    return {
        "name": a.name,
        "label": a.label,
        "type": a.type,
        "values": [{"value": v, "label": label} for v, label in a.values.items()],
        "unset": a.unset,
    }


def _archimate_type(t: ArchimateType) -> dict[str, object]:
    return {
        "name": t.name,
        "kind": t.kind,
        "layer": t.layer,
        "label": t.label,
        "definition": t.definition,
        "icon": t.icon(),
        "attributes": [_attribute(a) for a in t.attributes],
        "relations": list(involved_relations(t.name)),
        "verbs": {"out": t.verbs[0], "in": t.verbs[1]},
        # Les standards de détail (`x-details`) permis sur ce type, dans l'ordre : la
        # fenêtre « Ajouter un type » les propose, le premier par défaut (ticket 53812186).
        "details": list(details_allowed(t.name)),
    }


@cache
def _catalog_payload() -> dict[str, object]:
    cat = catalog()
    return {
        "archimate": cat.archimate,
        "layers": [{"key": k, "label": label} for k, label in cat.layers.items()],
        "base": [{"name": n, "type": t, "required": r} for n, t, r in BASE_PROPERTIES],
        "types": [_archimate_type(t) for t in cat.types.values()],
        # La raison de chaque point de vue, montrée au survol (ticket 773a9504).
        "viewpoints": [
            {"id": k, "label": label, "purpose": cat.viewpoint_purposes.get(k, "")}
            for k, label in cat.viewpoints.items()
        ],
    }


def _summaries(space: IndexedCartographie) -> list[dict[str, Any]]:
    """Les types de l'espace, par libellé, avec le nombre de propriétés ajoutées et
    d'objets, lus dans l'index des documents (ticket 06171fd3) : sans parcourir la
    cartographie."""
    counts: dict[str, int] = {}
    for obj in space.objects.values():
        counts[obj.type] = counts.get(obj.type, 0) + 1
    types = sorted(
        space.types.items(), key=lambda t: (str(t[1].get("title") or "").casefold(), t[0])
    )
    return [
        {
            "slug": slug,
            "title": str(fields.get("title") or ""),
            "archimate": str(fields.get("archimate") or ""),
            "details": list(space.details_of(slug)),
            # Trigramme du type (ticket 68e9dbd1) ; "" : aucun.
            "trigram": str(fields.get("trigram") or ""),
            # Style du trait d'un type de relation (ticket 19e6b7fe), déjà filtré par
            # l'index : la table des styles des dessins se lit dans cette liste.
            "style": fields.get("style") or None,
            # Type de relation « vu comme un objet » (ticket 09a64d56) : l'onglet Objets le
            # lit dans cette liste, sans relire les schémas.
            "as_object": bool(fields.get("as_object")),
            # Type « associable aux sources » (ticket de0043eb) : le choix du propriétaire
            # d'un contrat ne propose que ses objets.
            "source_owner": bool(fields.get("source_owner")),
            "path": type_path(slug),
            "properties": int(fields.get("properties") or 0),
            "objects": counts.get(slug, 0),
        }
        for slug, fields in types
    ]


def _with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    state = states.get(str(item["path"]))
    return {**item, "state": state if state in ("created", "modified") else None}


@router.get("/catalogue")
async def get_catalogue(_: CartographieRead) -> dict[str, object]:
    """Le catalogue ArchiMate 3.2 livré avec l'application : couches, types
    (libellé, définition, pictogramme, attributs propres, relations auxquelles ils
    prennent part) et propriétés de base de tout objet."""
    return _catalog_payload()


@router.get("/types")
async def list_types(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les types de l'espace (vue de la personne), marqués « created » (créé dans
    son brouillon, pas encore publié) ou « modified »."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        items = _summaries(await indexed_load(conn, await target.indexed_view()))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    states = await draft_states(conn, workdir, branch_id)
    return {"readonly": False, "types": [_with_state(i, states) for i in items]}


def _candidate(body: TypeBody) -> CartoType:
    label, slug, archimate = body.label.strip(), body.slug.strip(), body.archimate.strip()
    fields = [
        f
        for f, bad in (
            ("label_required", not label),
            ("slug_invalid", not is_valid_slug(slug)),
            ("archimate_unknown", catalog().get(archimate) is None),
        )
        if bad
    ]
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    # Le trigramme n'est pas refusé ici : l'aperçu se montre avant qu'il soit saisi, et
    # l'ajout le contrôle dans `save_type` (même règle pour l'écran et l'agent).
    return CartoType(
        slug=slug,
        title=label,
        archimate=archimate,
        details=ordered_details(body.details) or None,
        trigram=normalized_trigram(body.trigram),
        description=body.description.strip(),
    )


@router.post("/types/apercu")
async def preview_type(_: CartographieRead, body: TypeBody) -> dict[str, object]:
    """Le fichier que créerait l'ajout de ce type (chemin et contenu exacts) ;
    rien n'est lu ni écrit. Un slug déjà pris est refusé à l'ajout."""
    ctype = _candidate(body)
    problems = check_type(ctype, catalog()) + type_keyword_problems(ctype)
    return {
        "path": type_path(ctype.slug),
        "yaml": dump_type(ctype),
        "problems": [problem_payload(p) for p in problems],
    }


@router.post("/types", status_code=201)
async def create_type(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: TypeBody,
) -> dict[str, object]:
    """Ajoute un type à l'espace, dans le brouillon de la personne : un type
    ArchiMate, un nom et un trigramme. Refus « carto_type_exists » si le slug est déjà
    pris ; « carto_type_invalid » si le trigramme manque, est mal formé ou déjà porté par
    un autre type (ticket 68e9dbd1)."""
    ctype = _candidate(body)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> CartoType:
        return save_type(root, ctype, create=True)

    try:
        created, revision = await target.write(f"crée le type {ctype.slug}", write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    item = {
        "slug": created.slug,
        "title": created.title,
        "archimate": created.archimate,
        # Un type créé suit toujours `x-details` (le repère est posé s'il le faut).
        "details": list(effective_details(created.archimate, created.details, migrated=True)),
        "trigram": created.trigram or "",
        # Un type ajouté n'a pas encore de style : il se règle sur sa fiche.
        "style": None,
        "as_object": False,
        "source_owner": False,
        "path": type_path(created.slug),
        "properties": len(created.properties),
        "objects": 0,
        "state": "created",
    }
    return {"type": item, "revision": revision}


# --- Personnaliser un type (ticket 5c39d4df) -------------------------------------------------

# Clés de premier niveau d'un type que l'on accepte : le reste serait perdu à
# l'écriture, il est refusé plutôt que d'être effacé en silence.
_TYPE_KEYS = {
    "$schema",
    "title",
    # La description du type (Gael, 13/12/2026).
    "description",
    ARCHIMATE_KEY,
    DETAILS_KEY,
    TYPE_TRIGRAM_KEY,
    # Le style du trait d'un type de relation (ticket 19e6b7fe), réglé sur la fiche.
    STYLE_KEY,
    # « Vu comme un objet » d'un type de relation (ticket 09a64d56), coché sur la fiche.
    AS_OBJECT_KEY,
    # « Associable aux sources » d'un composant ou service applicatif (ticket de0043eb).
    SOURCE_OWNER_KEY,
    # L'icône des objets du type dans les séquences (enabler 45ff9e2d), choisie sur la fiche.
    SEQUENCE_ICON_KEY,
    "type",
    "properties",
    "required",
    RELATIONS_KEY,
}


def _from_schema(slug: str, schema: dict[str, Any]) -> CartoType:
    unsupported = sorted(set(schema) - _TYPE_KEYS)
    if unsupported:
        raise ApiError("invalid_request", status_code=400, fields=["schema_keys"], keys=unsupported)
    if schema.get("type", "object") != "object":
        raise ApiError("invalid_request", status_code=400, fields=["schema_type"])
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise ApiError("invalid_request", status_code=400, fields=["schema_properties"])
    # Écarts aux relations d'ArchiMate (ticket 2643fd8f) : une forme illisible
    # est refusée en nommant l'endroit, jamais devinée.
    disabled, added, unreadable = parse_relations(schema.get(RELATIONS_KEY))
    if unreadable:
        raise ApiError(
            "invalid_request", status_code=400, fields=["schema_relations"], keys=unreadable
        )
    declared = schema.get(DETAILS_KEY)
    # Trigramme (ticket 68e9dbd1) : absent, celui du type est gardé ; `null` ou "" le vide
    # (refusé si le type en a un).
    trigram = schema.get(TYPE_TRIGRAM_KEY)
    return CartoType(
        slug=slug,
        title=str(schema.get("title") or "").strip(),
        archimate=str(schema.get(ARCHIMATE_KEY) or ""),
        properties=properties,
        required=[str(r) for r in required],
        disabled=disabled,
        added=added,
        # Absent : les standards actuels sont gardés ; une liste vide les retire tous
        # (ticket 2e089666).
        details=None if declared in (None, "") else ordered_details(declared),
        trigram=None if TYPE_TRIGRAM_KEY not in schema else str(trigram or ""),
        description=str(schema.get("description") or "").strip(),
        # Comme la description : l'écran envoie tout le document, une clé absente est un
        # style retiré (retour à la notation, critère 2 du ticket 19e6b7fe). Une valeur
        # invalide est refusée par `check_type`, sur son champ.
        style=schema.get(STYLE_KEY),
        # Comme le style : une clé absente est une case décochée ; une valeur qui n'est pas un
        # booléen est refusée par `check_type`.
        as_object=schema.get(AS_OBJECT_KEY),
        source_owner=schema.get(SOURCE_OWNER_KEY),
        # Comme le style : une clé absente retire l'icône ; une valeur mal formée est
        # refusée par `check_type`.
        sequence_icon=schema.get(SEQUENCE_ICON_KEY),
    )


def _constraints_payload(space: Cartographie, slug: str) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for link in space.links.get(slug, []):
        editable = len(link.properties) == 1
        for prop in link.properties:
            out.append(
                {
                    "property": prop,
                    "kind": "referentiel",
                    "target": link.referentiel,
                    "editable": editable,
                }
            )
    out.extend({**c.payload(), "editable": True} for c in space.constraints.get(slug, []))
    return sorted(out, key=lambda c: str(c["property"]))


def _read_type(root: Path, slug: str) -> tuple[Cartographie, list[dict[str, str]]]:
    """La cartographie de la vue et les documents de détail rattachés aux objets du type
    (ticket 2e089666), en une lecture."""
    space = read_cartographie(root)
    return space, [d.payload() for d in attached_documents(root, space, slug)]


def _detail(
    space: Cartographie,
    slug: str,
    states: dict[str, str],
    documents: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    ctype = space.types.get(slug)
    if ctype is None:
        raise ApiError("carto_type_not_found", status_code=404, slug=slug)
    path = type_path(slug)
    state = states.get(path)
    cat = catalog()
    extend = extend_path(slug)
    cats = space.categories.get(slug, TypeCategories())
    return {
        "slug": slug,
        "title": ctype.title,
        "description": ctype.description,
        "archimate": ctype.archimate,
        # Trigramme du type (ticket 68e9dbd1) ; "" : aucun (type d'avant le ticket).
        "trigram": ctype.trigram or "",
        # Le style du trait (ticket 19e6b7fe) : ses seuls champs valides, sur un type de
        # relation ; null sinon. Ce que les dessins transmettent au composant.
        "style": relation_style(ctype, cat.get(ctype.archimate)),
        "as_object": seen_as_object(ctype, cat.get(ctype.archimate)),
        # « Associable aux sources » (ticket de0043eb) : la valeur effective, et si la case se
        # propose sur ce type (composant ou service applicatif seulement, Gael 17/12/2026).
        "source_owner": is_source_owner(ctype),
        "source_owner_allowed": ctype.archimate in SOURCE_OWNER_BASES,
        # L'icône des objets du type dans les séquences (enabler 45ff9e2d) ; null : aucune.
        "sequence_icon": type_icon(ctype),
        # Les standards de détail effectifs (tickets 2b16e67b et 2e089666) : `bpmn`, `dmn`,
        # `sequence`, plusieurs ou aucun.
        "details": list(space.details_of(slug)),
        # Les documents de détail rattachés à ses objets (ticket 2e089666) : le bloc
        # « Diagrammes associables » en donne le nombre par standard et mène à chacun.
        "detail_documents": documents or [],
        "path": path,
        "document": ctype.document(),
        "yaml": dump_type(ctype),
        "objects": len(space.objects_of(slug)),
        "usage": space.property_usage(slug),
        # Le schéma des `proprietes` d'un objet de ce type (fiche d'un objet).
        "object_schema": properties_schema(ctype, cat.get(ctype.archimate)),
        "state": state if state in ("created", "modified") else None,
        "problems": [
            problem_payload(p)
            for p in space.problems
            if p.path == path or (p.path == extend and p.code.startswith("category_"))
        ],
        # Catégories des propriétés ajoutées (ticket fc3d76ee) : une entrée qui cite
        # une propriété ou une catégorie inexistante est ignorée ici (signalée dans
        # `problems`, retirée au prochain enregistrement).
        "categories": cleaned(cats, ctype.properties).payload(),
        "extend_path": extend,
        # Contraintes des propriétés (ticket 1a0b1abb), telles que l'Inspecteur les
        # règle ; `editable` faux : lien à clé composée, réglé par l'API des liens.
        "constraints": _constraints_payload(space, slug),
        # Étiquettes des liens dans les diagrammes (ticket 159bdc09) : types de relation.
        "labels": [label.payload() for label in space.labels.get(slug, [])],
        # Présentation des objets reliés dans la fiche des objets (ticket 2db5c355).
        "presentations": [p.payload() for p in space.presentations.get(slug, [])],
        # Vues des relations (ticket 9dcdab3d), formats inconnus compris : l'écran les
        # renvoie telles quelles pour les conserver.
        "vues": [v.payload() for v in space.views.get(slug, [])],
        # Propriétés masquées dans les grilles des objets (ticket cfb749d4).
        "hidden": space.hidden.get(slug, []),
        # Réglages d'affichage par propriété (ticket 2cdb871a) : contrôle, catégorie,
        # affichage par valeur (l'ancienne section `affichage` comprise, ticket 1341837e).
        "proprietes": space.effective_settings(slug),
        "icones": space.display_icons(slug),
        # Définition propre au type (ticket 46a0d9b1) ; vide : celle d'ArchiMate.
        "definition": space.definitions.get(slug, ""),
        # Verrous du type (ticket 77515264) : objets importés, création.
        "verrous": space.locks.get(slug, TypeLocks()).payload(),
        # Sortes de lien permises aux objets du type (ticket 0318d40d), aucune par défaut.
        "liens_permis": allowed_payload(space.allowed_links.get(slug, ())),
        # Champs calculés (ticket 3846b80d), tels que l'Inspecteur les règle.
        "computed": [c.payload() for c in space.computed.get(slug, [])],
        # Règles par couple de la page Relations (ticket 692dcd89).
        "relation_computed": [r.payload() for r in space.relation_computed.get(slug, [])],
        "computed_problems": [
            problem_payload(p)
            for p in space.problems
            if p.path == extend and p.code.startswith("computed_")
        ],
        # Identifiant généré (ticket 7734ac1c) : la règle, active ou non, et ce qui ne va
        # pas dans une formule écrite à la main.
        "identifiant": space.key_rules.get(slug, KeyRule()).payload(),
        "identifiant_problems": [
            problem_payload(p)
            for p in space.problems
            if p.path == extend and p.code.startswith("key_rule_")
        ],
        "constraint_problems": [
            problem_payload(p)
            for p in space.problems
            if p.path == extend and p.code.startswith(("constraint_", "referentiel_link_"))
        ],
        # Onglet « Relations » (ticket 2643fd8f) : pour chaque type de relation de
        # l'espace, les cibles qu'ArchiMate permet depuis ce type ; les écarts sont
        # dans `document` (`x-relations`). La règle effective reste calculée par le
        # service, l'écran ne fait qu'afficher et cocher.
        "relations": [
            {
                "relation": r,
                "title": space.types[r].title,
                "archimate": space.types[r].archimate,
                "archimate_targets": space.archimate_targets(slug, r, cat),
            }
            for r in space.relation_type_slugs(cat)
        ],
        # Le trigramme de chaque type (ticket 68e9dbd1) : la fiche prévient un doublon.
        "space_types": [
            {"slug": t.slug, "title": t.title, "archimate": t.archimate, "trigram": t.trigram or ""}
            for t in sorted(space.types.values(), key=lambda t: (t.title.casefold(), t.slug))
        ],
    }


# Le segment `-` n'est jamais le slug d'un type : `/types/-/survol` ne se confond pas avec
# `/types/{slug}`.
@router.get("/types/-/survol")
async def types_overview(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Ce que montre la vignette d'un type au survol (Gael, 13/12/2026) : par slug, sa
    description, ses sources et ses destinations possibles selon la règle effective
    (`cartographie.type_overview`). Ne lit que les fichiers de types."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        overview = await target.read(type_overview)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"types": overview}


@router.get("/types/{slug}")
async def get_type(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Un type de l'espace (vue de la personne) : son document, son YAML, le nombre
    de ses objets et, pour chaque propriété ajoutée, le nombre d'objets qui
    l'utilisent ; les documents de détail rattachés à ses objets."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space, documents = await target.read(lambda root: _read_type(root, slug))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return _detail(space, slug, await draft_states(conn, workdir, branch_id), documents)


def _save_type_following(
    root: Path,
    ctype: CartoType,
    categories: TypeCategories | None = None,
    constraints: list[tuple[str, str, str]] | None = None,
    computed: list[Computed] | None = None,
    relation_computed: list[RelationComputed] | None = None,
    drop_removed: bool = False,
    hidden: list[str] | None = None,
    settings: dict[str, dict[str, Any]] | None = None,
    key_rule: KeyRule | None = None,
) -> CartoType:
    """Enregistre le type ; une propriété renommée l'est aussi dans ses objets
    (save_type) et ses imports, dans le même commit du brouillon (ticket 859579bb)."""
    before = read_cartographie(root).types.get(ctype.slug)
    # Le renvoi d'une propriété à une définition du glossaire (ticket 0a62d480) : une clé
    # que l'enregistrement introduit doit désigner une définition du brouillon.
    check_property_definitions(root, ctype.slug, settings)
    saved = save_type(
        root,
        ctype,
        create=False,
        categories=categories,
        constraints=constraints,
        computed=computed,
        relation_computed=relation_computed,
        drop_removed=drop_removed,
        hidden=hidden,
        settings=settings,
        key_rule=key_rule,
    )
    if before is not None:
        follow_type_renames(root, before, saved)
    return saved


@router.put("/types/{slug}")
async def save_type_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: SchemaBody,
) -> dict[str, object]:
    """Enregistre un type dans le brouillon : libellé et propriétés ajoutées. Le
    slug et le type ArchiMate sont figés ; retirer une propriété utilisée par des
    objets, ou rendre des objets invalides, est refusé."""
    ctype = _from_schema(slug, body.schema_)
    categories = body.categories.value() if body.categories is not None else None
    constraints: list[tuple[str, str, str]] | None = (
        [(c.property, str(c.kind), c.target) for c in body.constraints]
        if body.constraints is not None
        else None
    )
    computed = (
        [Computed(c.property, c.template, c.mode) for c in body.computed]
        if body.computed is not None
        else None
    )
    relation_computed = (
        [
            RelationComputed(r.relation, r.target, r.property, r.template, r.mode)
            for r in body.relation_computed
        ]
        if body.relation_computed is not None
        else None
    )
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _saved, revision = await target.write(
            f"modifie le type {slug}",
            lambda root: _save_type_following(
                root,
                ctype,
                categories,
                constraints,
                computed,
                relation_computed,
                body.drop_removed,
                body.hidden,
                body.proprietes,
                body.identifiant.value() if body.identifiant is not None else None,
            ),
        )
        space, documents = await target.read(lambda root: _read_type(root, slug))
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    states = await draft_states(conn, workdir, branch_id)
    return {**_detail(space, slug, states, documents), "revision": revision}


@router.post("/types/{slug}/relations/correction")
async def repair_type_relations(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Retire du fichier du type les écarts `x-relations` devenus caducs (relation ou
    cible supprimée, cible sans effet — ticket 18f04aa8) ; rend le détail à jour et les
    problèmes corrigés."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        fixed, revision = await target.write(
            f"corrige les relations du type {slug}", lambda root: repair_relations(root, slug)
        )
        space, documents = await target.read(lambda root: _read_type(root, slug))
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    states = await draft_states(conn, workdir, branch_id)
    return {
        **_detail(space, slug, states, documents),
        "fixed": [problem_payload(p) for p in fixed],
        "revision": revision,
    }


@router.delete("/types/{slug}")
async def delete_type_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Supprime un type dans le brouillon ; refusé (« carto_type_in_use ») tant
    qu'il a des objets."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"supprime le type {slug}", lambda root: delete_type(root, slug)
        )
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"deleted": slug, "revision": revision}
