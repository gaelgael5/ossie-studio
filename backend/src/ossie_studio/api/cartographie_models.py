"""Modèles de la cartographie : liste en vignettes, créer, supprimer (epic
« Cartographie — modèles et vues », ticket 5a05c7bb) ; ouvrir dans le composant
`urban-archimate` : modèle hydraté, boîte à outils, délégué de pose (ticket f5421cc7).

Un modèle, c'est trois fichiers (voir `cartographie.diagram`) : le modèle et son
graphique, créés et supprimés ensemble, et un fichier de règles, partagé entre
modèles, jamais supprimé avec eux. Tout s'écrit dans le brouillon de la personne,
sur toute branche, comme les types et les objets. Les dates viennent de l'historique
Git de la branche ; un modèle du seul brouillon n'en a pas encore.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.branches import WorkdirDep
from ossie_studio.api.cartographie import api_error, cartographie_target, draft_states
from ossie_studio.api.cartographie_domains import create_in_domain, placing_domain
from ossie_studio.api.cartographie_objects import carto_history, dates_payload, relation_choices
from ossie_studio.api.common import CartographieAccess, CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.api.list_index import ListIndex
from ossie_studio.authz.diagram_types import ARCHIMATE
from ossie_studio.authz.kind_rights import CREATE, DELETE, UPDATE, diagram_kind
from ossie_studio.cartographie.diagram import (
    MODELS_DIR,
    RULES_SUFFIX,
    STANDARD_RULES,
    Diagram,
    DiagramRead,
    Graphic,
    ObjectChange,
    View,
    attach_choices,
    connect_choices,
    delete_diagram,
    drop,
    generic_link_types,
    graphic_path,
    hydrate,
    list_diagrams,
    list_rules,
    paste,
    preview,
    read_diagram,
    rules_path,
    save_diagram,
    save_drawing,
    toolbox,
)
from ossie_studio.cartographie.domains import unplace, with_domains
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.history import FileDates
from ossie_studio.cartographie.key_counters import loop_counters
from ossie_studio.cartographie.key_generation import generation_scope
from ossie_studio.cartographie.model import CARTO_DIR, CartoObject
from ossie_studio.cartographie.rights import require_drawing_rights
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.cartographie.type_lock_rules import (
    locked_ends,
    refuse_locked,
    refuse_screen_creation,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.kind_guard import require_kind
from ossie_studio.read_guard import each_readable
from ossie_studio.slugs import slugify
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.themes.format import CARTO_MODEL

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/modeles")

# Liste des modèles : lue une fois par empreinte de `cartographie/` (les aperçus
# portent les noms des objets).
_MODELS_INDEX: ListIndex[dict[str, Any]] = ListIndex()
FIRST_VIEW = "Vue principale"


class ModelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""
    description: str = ""
    rules: str = STANDARD_RULES  # slug du fichier de règles
    view: str = ""  # nom de la première vue
    viewpoint: str = ""  # son point de vue ArchiMate (vide : aucun)
    domain: str | None = None  # le domaine où le ranger, dans la même écriture (facultatif)


class ObjectChangeBody(BaseModel):
    """Un objet modifié dans l'inspecteur du diagramme (ticket 5468fbed), désigné par
    `type/CLÉ` : son nom, sa documentation et ses propriétés."""

    model_config = ConfigDict(extra="forbid")
    ref: str
    name: str = ""
    documentation: str = ""
    properties: dict[str, Any] = {}


class PasteBody(BaseModel):
    """Le collage d'une sélection copiée dans une vue (ticket 5c7290d2) : le point de vue
    de la vue cible et les objets copiés (`type/CLÉ`, ou clé seule)."""

    model_config = ConfigDict(extra="forbid")
    point_de_vue: str = ""
    objets: list[str] = Field(default_factory=list, max_length=10_000)


class DrawingBody(BaseModel):
    """Ce que rend `save()` du composant : le modèle sans les `data`, le graphique, les
    nouvelles relations (contrat d'urban-archimate) ; et les objets modifiés dans
    l'inspecteur, enregistrés avec le modèle (ticket 5468fbed)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    modele: dict[str, Any]
    graphique: dict[str, Any]
    nouvelles_relations: list[Any] = Field(default=[], alias="nouvellesRelations")
    objets: list[ObjectChangeBody] = []
    # « Retirer les éléments disparus » (ticket c152f66b) : retirés avant l'écriture.
    retirer_disparus: bool = False
    # Ticket 51f4a51c : les clés de `nouvellesRelations` que l'écran a posées en attendant
    # celle de la règle d'identifiant du type (le contrat du composant exige une clé). À
    # part, pour ne pas changer le contrat d'urban-archimate.
    cles_provisoires: list[str] = Field(default_factory=list, max_length=10_000)


def _rules_name(path: str) -> str:
    """`cartographie/regles/standard.rules.yaml` → `standard`."""
    return path.rsplit("/", 1)[-1].removesuffix(RULES_SUFFIX)


def _retained_refs(diagram: Diagram, space: Cartographie) -> list[str]:
    """Les objets et relations retenus par un modèle, en `type/CLÉ`, dans l'ordre de ses
    `documents` (bug 3b52c6c7). Le fichier du modèle n'écrit que des clés nues (format du
    composant, inchangé) : seul le document chargé dit le type. Une clé sans document
    lisible dans la vue n'y figure pas ; la lecture du modèle la signale déjà."""
    retained = {*diagram.elements, *diagram.relationships}
    by_path = {path: obj for path, obj in space.objects.values()}
    found = (by_path[d] for d in diagram.documents if d in by_path)
    return list(dict.fromkeys(obj.ref for obj in found if obj.key in retained))


def _summary(read: DiagramRead, space: Cartographie) -> dict[str, Any]:
    """Ce que montre la vignette d'un modèle (sans dates ni état du brouillon)."""
    diagram = read.diagram
    base: dict[str, Any] = {
        "slug": read.slug,
        "path": read.path,
        "graphic": graphic_path(read.slug),
        "errors": len(read.errors),
    }
    if diagram is None:  # document illisible : la vignette le dit
        return {
            **base,
            "id": "",
            "name": read.slug,
            "description": "",
            "rules": "",
            "rules_name": "",
            "views": [],
            "elements": 0,
            "relationships": 0,
            "generics": {"elements": 0, "links": 0},
            "keys": [],
            "refs": [],
            "unused_documents": 0,
            "preview": {"boxes": [], "links": []},
        }
    return {
        **base,
        "id": diagram.id,
        "name": diagram.name or diagram.id,
        "description": diagram.description,
        "rules": diagram.rules,
        "rules_name": _rules_name(diagram.rules),
        "views": [{"id": v.id, "name": v.name, "viewpoint": v.viewpoint} for v in diagram.views],
        "elements": len(diagram.elements),
        "relationships": len(diagram.relationships),
        # La maquette (ticket 4a43e2d2) : éléments génériques et liens dessinés seulement.
        "generics": dict(zip(("elements", "links"), diagram.generics(), strict=True)),
        "keys": [*diagram.elements, *diagram.relationships],
        "refs": _retained_refs(diagram, space),
        "unused_documents": sum(1 for p in read.problems if p.code == "model_document_unused"),
        "preview": preview(diagram, read.graphic, space),
    }


def _read_models(root: Path) -> dict[str, Any]:
    space = read_cartographie(root)
    # Un fichier qui fait lever sa lecture est écarté et journalisé (enabler 95c13cb5) ;
    # la validation le nomme.
    models = each_readable(
        list_diagrams(root),
        lambda slug: _summary(read_diagram(root, slug, space), space),
        event="carto_list_item_failed",
        kind="model",
    )
    return {"models": models, "rules": list_rules(root)}


def _dates(item: dict[str, Any], dates: dict[str, FileDates]) -> dict[str, str] | None:
    """La création est celle du modèle ; la dernière modification, celle du modèle ou
    de son graphique (déplacer un nœud ne touche que le graphique)."""
    model, graphic = dates.get(str(item["path"])), dates.get(str(item["graphic"]))
    if model is None:
        return dates_payload(graphic)
    if graphic is not None and graphic.updated_at > model.updated_at:
        model = FileDates(
            model.created_at, model.created_by, graphic.updated_at, graphic.updated_by
        )
    return dates_payload(model)


def _state(item: dict[str, Any], states: dict[str, str]) -> str | None:
    """« created » si le modèle est créé dans le brouillon, « modified » si lui ou son
    graphique y est modifié."""
    model, graphic = states.get(str(item["path"])), states.get(str(item["graphic"]))
    if model == "created":
        return "created"
    return "modified" if "modified" in (model, graphic) or graphic == "created" else None


def _decorate(
    item: dict[str, Any], dates: dict[str, FileDates], states: dict[str, str]
) -> dict[str, Any]:
    return {**item, "dates": _dates(item, dates), "state": _state(item, states)}


@router.get("")
async def list_models(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les modèles de l'espace (vue de la personne), avec leur aperçu, leurs dates de
    publication et leur état dans le brouillon ; et les fichiers de règles."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        signature, _paths = await target.signature(f"{CARTO_DIR}/")
        key = (space_id, branch_id, workdir.user_id, workdir.published_only)
        found = _MODELS_INDEX.get(key, signature)
        if found is None:
            # Le domaine de chaque modèle (enabler c3d55735) : la signature couvre
            # `cartographie/domaines/`, un rangement renouvelle donc la liste.
            found = await target.read(
                lambda root: {
                    **(read := _read_models(root)),
                    "models": with_domains(root, read["models"], CARTO_MODEL, "slug"),
                }
            )
            _MODELS_INDEX.put(key, signature, found)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, MODELS_DIR)
    states = await draft_states(conn, workdir, branch_id)
    return {
        "readonly": False,
        "models": [_decorate(item, dates, states) for item in found["models"]],
        "rules": found["rules"],
    }


def _first_view(name: str, viewpoint: str) -> View:
    """La première vue : son identifiant se déduit de son nom (« Vue principale » →
    `VUE-PRINCIPALE`)."""
    stem = slugify(name, fallback="principale").removeprefix("vue-")
    return View(f"VUE-{(stem if stem != 'vue' else 'principale').upper()}", name, viewpoint)


@router.post("", status_code=201)
async def create_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ModelBody,
) -> dict[str, object]:
    """Crée un modèle et son graphique dans le brouillon, avec une première vue (son
    point de vue est facultatif). Un fichier de règles absent est créé vide : la
    règle par défaut suffit."""
    await require_kind(conn, user, space_id, diagram_kind(ARCHIMATE), CREATE)
    slug, name = body.slug.strip(), body.label.strip()
    if not name:
        raise api_error(CartographieError("model_name_missing"))
    diagram = Diagram(
        id=f"MOD-{slug.upper()}",
        rules=rules_path(body.rules.strip() or STANDARD_RULES),
        graphic=graphic_path(slug),
        name=name,
        description=body.description.strip(),
        views=[_first_view(body.view.strip() or FIRST_VIEW, body.viewpoint.strip())],
    )

    domain = await placing_domain(conn, user, space_id, CARTO_MODEL, body.domain)

    def write(root: Path) -> dict[str, Any]:
        create_in_domain(
            root, CARTO_MODEL, slug, domain,
            lambda: save_diagram(root, slug, diagram, Graphic(), create=True),
        )  # fmt: skip
        space = read_cartographie(root)
        return _summary(read_diagram(root, slug, space), space)

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item, revision = await target.write(f"crée le modèle {slug}", write)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, MODELS_DIR)
    states = await draft_states(conn, workdir, branch_id)
    return {**_decorate(item, dates, states), "revision": revision}


@router.get("/{slug}")
async def get_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Un modèle : ce que montre sa vignette, et les problèmes trouvés à la lecture."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        found = read_diagram(root, slug, space)
        problems = [problem_payload(p) for p in found.problems]
        return {**_summary(found, space), "problems": problems}

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        item = await target.read(read)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, MODELS_DIR)
    return _decorate(item, dates, await draft_states(conn, workdir, branch_id))


def _refuse_locked_relation(root: Path, relation: CartoObject) -> None:
    """Une relation tracée dans le diagramme est une création : mêmes refus que sur la fiche
    (`refuse_screen_creation`), type à création bloquée (ticket F4) et objet verrouillé à
    une extrémité (ticket fb3e6ee5). Poser, déplacer ou retirer l'objet d'une vue reste
    libre (Gael, 06/12/2026 : « le diagram ne permet que de le pointer »)."""
    refuse_screen_creation(root, relation)


def _refuse_locked_object(root: Path, obj: CartoObject) -> None:
    """Un objet verrouillé modifié dans l'inspecteur du diagramme (bug 8e3d90ce) : refusé
    comme sur sa fiche, par la même règle (`refuse_locked` : verrou de fiche, verrou du type
    sur un objet importé, relation dont une extrémité est verrouillée). L'inspecteur ne
    passe pas par la route de la fiche : sans ce refus, il contournait le verrou."""
    refuse_locked(root, obj.type, obj.key)


@router.put("/{slug}")
async def save_model(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: DrawingBody,
) -> dict[str, object]:
    """Enregistre un modèle depuis le composant, dans un seul commit local du
    brouillon : les nouvelles relations (fichiers créés et validés comme tout objet),
    le modèle et son graphique, et les objets modifiés dans l'inspecteur (mêmes
    contrôles que leur fiche). Une relation refusée (clé prise, propriété invalide,
    relation non permise) : rien n'est écrit, l'erreur nomme sa clé
    (« carto_model_relation_refused ») ; un objet modifié refusé de même
    (« carto_model_object_refused »)."""
    # Le modèle est gardé par « modifier » sur Modèle ArchiMate (ticket 6aee9bd6, repli
    # `cartographie:write`) ; les objets qu'il modifie et les relations qu'il crée suivent
    # en plus le droit sur leur type (ticket e33f145d).
    rights = await require_kind(conn, user, space_id, diagram_kind(ARCHIMATE), UPDATE)
    changes = [ObjectChange(o.ref, o.name, o.documentation, o.properties) for o in body.objets]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    await require_drawing_rights(
        target,
        rights,
        [c.ref for c in changes],
        [str(r.get("type") or "") for r in body.nouvelles_relations if isinstance(r, dict)],
    )

    def write(root: Path) -> dict[str, Any]:
        created, warnings = save_drawing(
            root,
            slug,
            body.modele,
            body.graphique,
            body.nouvelles_relations,
            changes=changes,
            prune=body.retirer_disparus,
            refuse_relation=_refuse_locked_relation,
            refuse_object=_refuse_locked_object,
            provisional=body.cles_provisoires,
        )
        space = read_cartographie(root)
        return {
            **_summary(read_diagram(root, slug, space), space),
            "created_relations": created,
            "warnings": [problem_payload(p) for p in warnings],
        }

    # Ticket 51f4a51c : une nouvelle relation d'un type à règle active reçoit la clé de la
    # règle, comme depuis la fiche (`create_object`) : les compteurs de `sequence` et ce que
    # `object()` peut lire avec les droits de la personne, pour l'écriture qui suit (un fil).
    pool: asyncpg.Pool = request.app.state.pool
    try:
        # Ticket ccbb8cdc : les objets modifiés depuis le diagramme passent par leurs
        # champs calculés (processus isolé) ; l'attente se fait dans un fil.
        with generation_scope(loop_counters(pool, space_id), rights):
            item, revision = await target.write(f"enregistre le modèle {slug}", write, offload=True)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id, MODELS_DIR)
    states = await draft_states(conn, workdir, branch_id)
    return {**_decorate(item, dates, states), "revision": revision}


@router.delete("/{slug}")
async def delete_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Supprime le modèle et son graphique dans le brouillon ; jamais les objets, ni le
    fichier de règles."""
    await require_kind(conn, user, space_id, diagram_kind(ARCHIMATE), DELETE)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)

    def remove(root: Path) -> None:
        # Même écriture : le domaine ne garde pas un modèle supprimé.
        delete_diagram(root, slug)
        unplace(root, CARTO_MODEL, slug)

    try:
        _none, revision = await target.write(f"supprime le modèle {slug}", remove)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"deleted": slug, "revision": revision}


@router.get("/{slug}/hydrate")
async def hydrated_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, Any]:
    """Le modèle hydraté que reçoit le composant : le document du modèle, chaque
    référence complétée par son contenu (règles avec le bloc `defaut`, graphique,
    schémas des types présents, objets). Un modèle incohérent est refusé
    (« carto_model_invalid », avec les problèmes)."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        return hydrate(read_diagram(root, slug, space), space)

    return await _read(conn, crypto, workdir, space_id, branch_id, user, read)


@router.get("/{slug}/outils")
async def model_toolbox(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    point_de_vue: str = "",
    elements: Annotated[list[str] | None, Query()] = None,
    posees: Annotated[list[str] | None, Query()] = None,
) -> dict[str, Any]:
    """La boîte à outils de la vue courante (délégué `toolbox`) : les objets existants de
    l'espace, filtrés par le point de vue de la vue, puis les relations existantes entre
    les éléments du modèle (`elements`), moins celles déjà posées dans la vue (`posees`)
    — ticket da6d73de."""

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        read_diagram(root, slug, space)  # le modèle doit exister
        groups = toolbox(space, point_de_vue, elements=elements or [], placed=posees or [])
        return {"groupes": groups}

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)


@router.get("/{slug}/relier")
async def model_connect(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    source: str = "",
    cible: str = "",
) -> dict[str, Any]:
    """La fenêtre « Relier » (délégué `connect`, ticket b7e31e48) : les relations
    existantes de la source vers la cible (bug b064d1cb), et ce qu'il faut pour en
    créer une. Rien n'est écrit."""

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        choices = connect_choices(read_diagram(root, slug, space), space, source, cible)
        # Les types de relation permis viennent avec (ticket 520e0dd8) : la fenêtre ne
        # fait plus l'appel `relations-permises`, qui relisait toute la cartographie.
        src, dst = choices["source"]["ref"], choices["cible"]["ref"]
        return {
            **choices,
            "permises": relation_choices(space, src, dst),
            # Extrémités verrouillées (ticket fb3e6ee5) : la fenêtre grise la création
            # d'une nouvelle relation, avec la raison au survol ; reprendre une relation
            # existante (l'afficher dans la vue) reste permis.
            "verrouillees": list(locked_ends(root, (src, dst))),
        }

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)


@router.get("/{slug}/pose/{key:path}")
async def model_drop(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    key: str,
) -> dict[str, Any]:
    """Le délégué de pose (`key` : ce que porte l'outil, `type/CLÉ`) : l'objet posé, le
    schéma de son type et son bloc de règles."""

    def read(root: Path) -> dict[str, Any]:
        space = read_cartographie(root)
        return drop(read_diagram(root, slug, space), space, key)

    return await _read(conn, crypto, workdir, space_id, branch_id, user, read)


@router.get("/{slug}/liens-dessines")
async def model_generic_links(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    source: str = "",
    cible: str = "",
) -> dict[str, Any]:
    """Le délégué `allowedGenericRelations` (ticket 4a43e2d2) : les types de relation d'un
    lien dessiné seulement entre un élément générique et un autre élément, par le type de
    leurs extrémités (`source`, `cible` : types de l'espace). Rien n'est écrit."""

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        read_diagram(root, slug, space)  # le modèle doit exister
        return {"types": generic_link_types(space, source, cible)}

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)


@router.get("/{slug}/rattachables")
async def model_attachable(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    archimate: str = "",
    type: str = "",
) -> dict[str, Any]:
    """« Rattacher à un objet » d'un élément générique (délégué `attach`, ticket 4a43e2d2) :
    les objets des types qui reposent sur son type ArchiMate, son propre type en tête. Rien
    n'est écrit : l'objet choisi revient au composant par la pose."""

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        read_diagram(root, slug, space)  # le modèle doit exister
        return attach_choices(space, type, archimate)

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)


@router.post("/{slug}/coller")
async def model_paste(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: PasteBody,
) -> dict[str, Any]:
    """Le délégué de collage (ticket 5c7290d2), un seul appel par collage : les objets
    copiés que la vue cible admet, avec ce que rend la pose, et les refusés avec leur
    raison. Une lecture, comme la pose : rien n'est écrit. La cartographie vient du cache
    de la boîte à outils."""

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        return paste(read_diagram(root, slug, space), space, body.objets, body.point_de_vue)

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)


# La cartographie lue, par vue et par empreinte de `cartographie/` (ticket 520e0dd8,
# Gael : « la fenêtre qui affiche les flux existants est un peu longue à s'afficher »).
# Relire et valider tous les objets coûte près d'une seconde sur un millier d'objets, et
# la boîte à outils la relit à chaque objet posé. Seules les lectures du diagramme
# (`outils`, `relier`, `coller`) s'en servent, et ne la modifient pas ; les écritures relisent
# le dépôt. Peu d'entrées : un espace garde des milliers d'objets en mémoire.
_SPACES: ListIndex[Cartographie] = ListIndex(max_entries=16)


async def _read_with_space(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: CartographieRead,
    fn: Callable[[Path, Cartographie], dict[str, Any]],
) -> dict[str, Any]:
    """Comme `_read`, avec la cartographie de la vue, reprise du cache si l'empreinte
    de `cartographie/` n'a pas changé depuis sa lecture. L'empreinte est prise avant
    la lecture : une écriture survenue entre les deux change l'empreinte suivante, la
    lecture d'après relit donc le dépôt."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    key = (space_id, branch_id, workdir.user_id, workdir.published_only)
    try:
        signature, _paths = await target.signature(f"{CARTO_DIR}/")
        cached = _SPACES.get(key, signature)

        def read(root: Path) -> tuple[Cartographie, dict[str, Any]]:
            space = cached if cached is not None else read_cartographie(root)
            return space, fn(root, space)

        space, result = await target.read(read)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    if cached is None:
        _SPACES.put(key, signature, space)
    return result


async def _read(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: CartographieRead,
    fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    """Une lecture de la branche (vue de la personne), refus nommés compris."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        result: dict[str, Any] = await target.read(fn)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return result
