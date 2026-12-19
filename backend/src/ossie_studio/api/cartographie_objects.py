"""Objets de la cartographie : liste en vignettes, fiche, créer, modifier,
supprimer à la main (epic « Cartographie — types et objets », ticket 6f71bcba).

Un objet = un fichier, `cartographie/objets/<type>/<clé>.yaml`, écrit dans le
brouillon de la personne (comme les types). Ses dates et auteurs viennent de
l'historique Git de la branche ; un objet du seul brouillon n'en a pas encore.
Une relation est un objet comme les autres : elle a sa fiche ; elle se crée avec
le ticket « Relations » (b58a0a13), elle se lit ici sur la fiche de ses extrémités.

Un objet est désigné par son type et sa clé (ticket 421832ee) : sa fiche est
`/objets/<type>/<CLÉ>`, et la réponse porte son identifiant `ref` (`type/CLÉ`), celui
qu'utilisent les extrémités d'une relation.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import asyncpg
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.branches import WorkdirDep, space_credentials
from ossie_studio.api.cartographie import (
    ComputedBody,
    api_error,
    cartographie_target,
    draft_states,
)
from ossie_studio.api.common import CartographieAccess, CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.api.list_index import ListIndex
from ossie_studio.authz.kind_rights import CARTO_OBJECT, CREATE, DELETE, UPDATE, KindRights
from ossie_studio.cartographie.bulk import LOCKED, BulkResult, delete_where_possible
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.categories import TypeCategories, cleaned
from ossie_studio.cartographie.computed import BASE_FIELDS, Computed, rule_origins, rules_for
from ossie_studio.cartographie.decision import decisions_detailing_described
from ossie_studio.cartographie.diagram import delete_object, models_retaining_described
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.history import FileDates, file_dates
from ossie_studio.cartographie.import_target import IMPORTS_DIR
from ossie_studio.cartographie.imported import imported_by_on_disk, resolve_imported_by
from ossie_studio.cartographie.indexed import IndexedCartographie, IndexedObject, users_from_index
from ossie_studio.cartographie.indexed import load as indexed_load
from ossie_studio.cartographie.key_counters import loop_counters
from ossie_studio.cartographie.key_generation import generation_scope
from ossie_studio.cartographie.model import (
    CARTO_DIR,
    OBJECTS_DIR,
    CartoObject,
    object_ref,
    properties_schema,
    split_ref,
)
from ossie_studio.cartographie.presentation_tree import (
    build_tree,
    color_scales,
    node_color_scale,
)
from ossie_studio.cartographie.presentations import (
    BUILT_FORMATS,
    CAPABILITIES,
    SIZE_COUNT,
    TABLE,
    TREE_FORMATS,
    TREEMAP,
    Presentation,
)
from ossie_studio.cartographie.process import processes_detailing_described
from ossie_studio.cartographie.referentiel_links import object_links
from ossie_studio.cartographie.rights import carto_kinds, refusal, require_carto_action
from ossie_studio.cartographie.sequence import (
    sequences_citing_described,
    sequences_detailing_described,
)
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.cartographie.space import (
    Cartographie,
    read_cartographie,
    save_object,
    save_object_rules,
)
from ossie_studio.cartographie.type_lock_rules import (
    BY_END,
    BY_OBJECT,
    BY_TYPE,
    ObjectLock,
    locked_ends,
    object_lock,
    refuse_creation,
    refuse_locked,
    refuse_locked_ends,
    split_locked,
)
from ossie_studio.cartographie.value_history import history_page, uncommitted_entry
from ossie_studio.cartographie.view_data import object_views
from ossie_studio.cartographie.visibility import (
    CartoVisibility,
    items_lookup,
    mark_detail,
    space_lookup,
    visible_items,
)
from ossie_studio.definitions.format import fold
from ossie_studio.deps import ConnDep
from ossie_studio.doc_index import search
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.errors import ApiError
from ossie_studio.global_search.boolean_query import parse
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.property_conditions import conditions_payload, record_of
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError, WorkdirManager

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/objets")

# Assez pour dater tous les objets d'un espace ordinaire ; au-delà, la date de
# création d'un très vieil objet peut être celle du plus ancien commit lu.
HISTORY_LIMIT = 2000

_OBJECTS_INDEX: ListIndex[list[dict[str, Any]]] = ListIndex()


# Un lot de l'onglet Résumé : tous les objets d'un type (quelques centaines au plus).
MAX_BULK_DELETE = 5000
# Raison d'un objet gardé par la suppression en masse : pas le droit sur son type.
FORBIDDEN = "forbidden"


class ObjectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = ""
    type: str = ""
    name: str = ""
    documentation: str = ""
    properties: dict[str, Any] = {}
    source: str | None = None
    target: str | None = None
    # Plus de `trigram` (ticket cbd86bc0) : `extra="forbid"` refuse un corps qui en donne
    # encore un (Gael 11/12/2026 : refus plutôt que perte silencieuse).


class ObjectChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    documentation: str = ""
    properties: dict[str, Any] = {}


def dates_payload(found: FileDates | None) -> dict[str, str] | None:
    if found is None:
        return None
    return {
        "created_at": found.created_at,
        "created_by": found.created_by,
        "updated_at": found.updated_at,
        "updated_by": found.updated_by,
    }


async def carto_history(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirManager,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    prefix: str = OBJECTS_DIR,
) -> dict[str, FileDates]:
    """Dates et auteurs des fichiers sous `prefix` (les objets par défaut), d'après
    les commits publiés."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        commits = await manager.path_log(
            space.id, branch.git_ref, space.repo_url, username, token, prefix, HISTORY_LIMIT
        )
    except WorkdirError as exc:
        if exc.code == "branch_not_found":
            return {}
        raise ApiError(exc.code, status_code=502) from None
    return file_dates(commits)


def _summary(
    space: IndexedCartographie, obj: IndexedObject, dates: dict[str, FileDates]
) -> dict[str, Any]:
    """Un objet dans la liste, lu dans l'index des documents (ticket 06171fd3) : sans
    relire la cartographie."""
    ctype = space.types.get(obj.type)
    return {
        "key": obj.key,
        "type": obj.type,
        "ref": obj.ref,
        "type_title": str(ctype.get("title") or "") if ctype is not None else obj.type,
        "archimate": str(ctype.get("archimate") or "") if ctype is not None else "",
        "details": list(space.details_of(obj.type)),
        "name": obj.name,
        "excerpt": obj.excerpt,
        "properties": list(obj.properties),
        # Tags gouvernés (ticket 77a27410) : badges de la vignette et filtre par tag.
        "tags": list(obj.tags),
        "relations": len(space.users(obj.ref)),
        "is_relation": obj.is_relation,
        "source": space.resolve(obj.source) or obj.source,
        "target": space.resolve(obj.target) or obj.target,
        "path": obj.path,
        "dates": dates_payload(dates.get(obj.path)),
    }


def _with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    state = states.get(str(item["path"]))
    return {**item, "state": state if state in ("created", "modified") else None}


def _canonical(space: Cartographie, value: str | None) -> str | None:
    """Une extrémité telle qu'elle désigne l'objet : `type/CLÉ` si on le trouve, sinon
    telle qu'écrite."""
    return space.resolve(value) or value


def _key_of(space: Cartographie, value: str | None) -> str | None:
    found = space.find(value)
    return found[1].key if found else (split_ref(value)[1] if value else value)


def _side(space: Cartographie, relation_ref: str, other_value: str | None) -> dict[str, Any]:
    """Une ligne du panneau Relations : la relation et l'objet à l'autre bout."""
    _path, relation = space.objects[relation_ref]
    rtype = space.types.get(relation.type)
    other = space.find(other_value)
    other_type = space.types.get(other[1].type) if other else None
    return {
        "key": relation.key,
        "ref": relation.ref,
        "name": relation.name,
        "type": relation.type,
        "type_title": rtype.title if rtype else relation.type,
        "archimate": rtype.archimate if rtype else "",
        "properties": relation.properties,
        # Ticket 710c0d8c (correction du 30/11) : l'œil de la ligne montre la description
        # de la relation elle-même, pas celle de l'objet lié.
        "documentation": relation.documentation or "",
        "other": {
            "key": _key_of(space, other_value),
            "ref": _canonical(space, other_value),
            "name": other[1].name if other else None,
            "type_title": other_type.title if other_type else None,
            "exists": other is not None,
            # Ticket 710c0d8c : l'œil de la ligne déplie cette description sans
            # appel de plus (une fiche a rarement plus de quelques dizaines de relations).
            "documentation": (other[1].documentation or "") if other else "",
            # Son type et ses propriétés : présentation en chevrons filtrée par type
            # d'objet et rangée par une propriété de l'objet relié (tickets f827943f,
            # 2db5c355 ; Gael : « j'ai ajouté une propriété sortValue dans l'objet
            # target »).
            "type": other[1].type if other else None,
            "properties": other[1].properties if other else {},
        },
    }


def _end(space: Cartographie, value: str | None) -> dict[str, Any]:
    """Une extrémité d'une relation : l'objet (ou la relation) et son type."""
    found = space.find(value)
    ctype = space.types.get(found[1].type) if found else None
    return {
        "key": _key_of(space, value),
        "ref": _canonical(space, value),
        "name": found[1].name if found else None,
        "type_title": ctype.title if ctype else None,
        "archimate": ctype.archimate if ctype else None,
        "details": list(space.details_of(found[1].type)) if found else [],
        "is_relation": found[1].is_relation if found else False,
        "exists": found is not None,
    }


def _relation_parts(space: Cartographie, obj: CartoObject) -> dict[str, Any]:
    """Pour la fiche d'une relation : ses deux extrémités et la règle ArchiMate
    entre leurs types (les types de relation permis)."""
    ends = {"source": _end(space, obj.source), "target": _end(space, obj.target)}
    try:
        allowed = space.allowed(obj.source or "", obj.target or "")
    except CartographieError:
        allowed = []
    return {"ends": ends, "rule": allowed}


def _with_hidden(schema: dict[str, Any], hidden: list[str]) -> dict[str, Any]:
    """Le schéma des propriétés, une propriété masquée marquée `x-masquee` (ticket
    cfb749d4) : les grilles ne la montrent pas, mais elle reste dans le schéma, donc
    validée, et sa valeur reste dans l'objet (rien n'est retiré ni réécrit)."""
    if not hidden:
        return schema
    props = dict(schema.get("properties") or {})
    for name in hidden:
        if name in props:
            props[name] = {**props[name], "x-masquee": True}
    return {**schema, "properties": props}


def _detail(
    space: Cartographie,
    ref: str,
    dates: dict[str, FileDates],
    states: dict[str, str],
    models: list[tuple[str, str, str]],
    processes: list[tuple[str, str]] | None = None,
    decisions: list[tuple[str, str]] | None = None,
    sequences: list[tuple[str, str]] | None = None,
    citing: list[tuple[str, str, str]] | None = None,
) -> dict[str, Any]:
    found = space.objects.get(ref)
    if found is None:
        raise ApiError("carto_object_not_found", status_code=404, key=ref)
    path, obj = found
    ctype = space.types.get(obj.type)
    base = catalog().get(ctype.archimate) if ctype else None
    users = space.users(ref)
    outgoing = [k for k in users if space.ends(space.objects[k][1])[0] == ref]
    incoming = [k for k in users if space.ends(space.objects[k][1])[1] == ref]
    state = states.get(path)
    return {
        **(_relation_parts(space, obj) if obj.is_relation else {}),
        "key": obj.key,
        "type": obj.type,
        "ref": obj.ref,
        "type_title": ctype.title if ctype else obj.type,
        "archimate": ctype.archimate if ctype else "",
        # Les standards de détail effectifs de son type (tickets 2b16e67b et 2e089666) :
        # la fiche montre une section par standard.
        "details": list(space.details_of(obj.type)),
        "name": obj.name,
        "documentation": obj.documentation,
        "properties": obj.properties,
        "source": _canonical(space, obj.source),
        "target": _canonical(space, obj.target),
        "path": path,
        "schema": _with_hidden(properties_schema(ctype, base), space.hidden.get(obj.type, []))
        if ctype
        else None,
        "relations": {
            "outgoing": [_side(space, k, space.objects[k][1].target) for k in outgoing],
            "incoming": [_side(space, k, space.objects[k][1].source) for k in incoming],
        },
        "dates": dates_payload(dates.get(path)),
        "state": state if state in ("created", "modified") else None,
        "problems": [problem_payload(p) for p in space.problems if p.path == path],
        # Les modèles qui le retiennent (epic « Cartographie — modèles et vues »).
        "models": [
            {"slug": slug, "name": name, "description": description}
            for slug, name, description in models
        ],
        # Les processus BPMN qui le détaillent (epic « Cartographie — processus BPMN »).
        "processes": [key for key, _description in processes or []],
        # Les décisions DMN qui le détaillent (epic « Cartographie — décisions DMN »).
        "decisions": [key for key, _description in decisions or []],
        # Les diagrammes de séquence qui le détaillent (epic « Cartographie — diagrammes
        # de séquence »).
        "sequences": [key for key, _description in sequences or []],
        # La description de chacun de ces documents, par clé, quand elle n'est pas vide
        # (ticket 000d3a27). À côté des listes de clés, qui gardent leur forme : un écran
        # qui ne lit que la clé ne change pas.
        "detail_descriptions": {
            name: {key: text for key, text in found or [] if text}
            for name, found in (
                ("processes", processes),
                ("decisions", decisions),
                ("sequences", sequences),
            )
        },
        # Les diagrammes de séquence qui le citent parmi leurs objets liés
        # (`diagram.references`, ticket d5c307a2) ou par le lien d'un participant ou d'un
        # message (`reference`, ticket 481c0dc1), distincts de ceux qui le détaillent.
        "sequences_citing": [
            {"key": key, "name": name, "description": description}
            for key, name, description in citing or []
        ],
        # Ses valeurs dans les référentiels liés à son type (ticket 43478978).
        "referentiel_links": object_links(
            obj, path, space.links.get(obj.type, []), space.referentiels, space.problems
        ),
        # Les catégories des propriétés de son type (ticket fc3d76ee) : les sections
        # de la fiche (ticket 83c2cf15). Entrées inconnues ignorées.
        "categories": cleaned(
            space.categories.get(obj.type, TypeCategories()), ctype.properties if ctype else {}
        ).payload(),
        # Les réglages d'affichage des propriétés de son type (contrôle, ticket
        # 3d47f578) : les grilles et les listes les rendent selon le registre.
        "proprietes": space.effective_settings(obj.type),
        # Les icônes qu'emploient ses affichages par valeur (ticket 1341837e).
        "icones": space.display_icons(obj.type),
        # Les propriétés cachées par leur condition d'affichage (ticket b808461a) :
        # leur valeur reste dans `properties`, la grille ne les montre pas.
        "conditions": conditions_payload(
            space.effective_settings(obj.type),
            record_of(
                obj.properties,
                {"cle": obj.key, "nom": obj.name, "documentation": obj.documentation},
            ),
        ),
        # Ses champs calculés (ticket 3846b80d) : « chaque_enregistrement » est en
        # lecture seule sur la fiche, « une_fois » se modifie après la création.
        # Pour une relation, celles de son couple de types l'emportent (ticket 692dcd89).
        "computed": [{"property": c.property, "mode": c.mode} for c in rules_for(space, obj)],
        # Présentation des objets reliés réglée dans son type (ticket 2db5c355) ; une
        # relation qui n'existe plus est ignorée. L'écran range les objets lui-même :
        # les relations ci-dessus portent leurs propriétés.
        "presentations": [
            _presentation_payload(space, ref, p)
            for p in space.presentations.get(obj.type, [])
            if p.relation in space.types
        ],
        # Vues des relations réglées dans son type (ticket 9dcdab3d), formats livrés
        # seulement ; les relations qu'elles montrent restent dans la liste.
        "vues": object_views(space, ref, obj.type),
    }


def _presentation_payload(space: Cartographie, ref: str, p: Presentation) -> dict[str, Any]:
    """Une présentation réglée dans le type, avec ce que la fiche en montre."""
    out: dict[str, Any] = {**p.payload(), "relation_title": space.types[p.relation].title}
    # En-têtes des colonnes d'un tableau (ticket af5d4f3e).
    if p.format == TABLE:
        out["column_titles"] = _column_titles(space, p)
    if p.format in BUILT_FORMATS:
        # L'arbre, niveau par niveau, depuis l'objet (ticket 1b8195c5). Arbre, carte de
        # capacités (ticket 92014f4f) et treemap (ticket faf9d73f) : la même construction.
        out["arbre"] = build_tree(space, ref, p)
    # Le critère de taille d'un treemap, en clair (ticket faf9d73f).
    if p.format == TREEMAP and p.size is not None:
        out["size_title"] = (
            _type_title(space, p.size.relation)
            if p.size.by == SIZE_COUNT
            else _object_property_title(space, p.objects, p.size.property)
        )
    # Les couleurs des blocs d'un treemap (ticket 9c0553e1).
    if p.format == TREEMAP and p.color_by:
        out["node_colors"] = node_color_scale(space, p, out["arbre"])
    if p.format in TREE_FORMATS:
        # Le titre de chaque relation d'étiquettes, pour les distinguer (1fb8fac3).
        if p.tree_labels:
            out["tree_label_titles"] = [_type_title(space, e.relation) for e in p.tree_labels]
        # Les couleurs des étiquettes d'une carte de capacités (ticket 91a0bb9c).
        if p.format == CAPABILITIES and any(e.color_by for e in p.tree_labels):
            out["tree_label_colors"] = color_scales(space, p, out["arbre"])
    return out


def _type_title(space: Cartographie, slug: str) -> str:
    ctype = space.types.get(slug)
    return ctype.title if ctype else slug


def _object_property_title(space: Cartographie, types: tuple[str, ...], name: str) -> str:
    """Le titre d'une propriété dans le premier type d'objet qui la porte (ceux donnés,
    sinon tous) ; à défaut, son nom."""
    for slug in types or tuple(space.types):
        ctype = space.types.get(slug)
        schema = ctype.properties.get(name) if ctype else None
        title = schema.get("title") if isinstance(schema, dict) else None
        if isinstance(title, str) and title:
            return title
    return name


def _column_titles(space: Cartographie, presentation: Presentation) -> list[str]:
    """Les en-têtes des colonnes d'un tableau (ticket af5d4f3e) : le titre de la propriété
    dans le type de relation, ou dans le premier type d'objet montré qui la porte (tous
    les types s'il n'y a pas de filtre) ; à défaut, son nom."""

    def title_in(type_slug: str, name: str) -> str | None:
        ctype = space.types.get(type_slug)
        schema = ctype.properties.get(name) if ctype else None
        title = schema.get("title") if isinstance(schema, dict) else None
        return title if isinstance(title, str) and title else None

    titles = []
    for column in presentation.columns:
        if column.on == "relation":
            titles.append(title_in(presentation.relation, column.property) or column.property)
        else:
            titles.append(_object_property_title(space, presentation.objects, column.property))
    return titles


@router.get("")
async def list_objects(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Tous les objets de l'espace (relations comprises, marquées), vue de la
    personne, avec leurs dates de publication et leur état dans le brouillon."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        # Les objets se lisent dans l'index (ticket 06171fd3) ; le cache par empreinte
        # garde surtout les dates de publication (historique Git, coûteux à relire).
        signature, _paths = await target.signature(f"{CARTO_DIR}/")
        key = (space_id, branch_id, workdir.user_id, workdir.published_only)
        items = _OBJECTS_INDEX.get(key, signature)
        if items is None:
            view = await target.indexed_view()
            space = await indexed_load(conn, view)
            dates = await carto_history(conn, crypto, manager, space_id, branch_id)
            # Marque « importé » (ticket 3a6ab906) : la provenance des imports, sous
            # `cartographie/` donc couverte par l'empreinte du cache.
            imported = await _imported(conn, target, view)
            items = sorted(
                (
                    {**_summary(space, o, dates), "imported_by": imported.get(o.ref, [])}
                    for o in space.objects.values()
                ),
                key=lambda i: (str(i["name"]).casefold(), str(i["key"])),
            )
            _OBJECTS_INDEX.put(key, signature, items)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    states = await draft_states(conn, workdir, branch_id)
    # Après le cache, partagé quels que soient les droits (ticket 11e4a372) : un profil
    # modifié prend effet sans attendre que la cartographie change.
    rights = await load_kind_rights(conn, user, space_id)
    shown = visible_items(items, CartoVisibility(rights, items_lookup(items)))
    return {"readonly": False, "objects": [_with_state(i, states) for i in shown]}


# La recherche dans le contenu, bornée comme celle de la recherche globale.
CONTENT_QUERY_MAX = 200


@router.get("/contenu")
async def search_object_content(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    q: Annotated[str, Query(max_length=CONTENT_QUERY_MAX)] = "",
) -> dict[str, object]:
    """Les objets dont le texte intégral (documentation, propriétés que leur type fait
    chercher : `summary.is_indexed`) répond à `q`, sans casse ni accents, opérateurs de la
    recherche globale compris (Gael, 18/12/2026). La liste des objets, qui cherche elle-même
    dans les noms et les clés, y ajoute ceux-ci : seules les références sont rendues, pas le
    texte, qui ferait de la liste un transfert de toute la cartographie.

    Un objet que la personne ne peut pas voir n'est jamais trouvé par son contenu : son
    nom reste dans la liste, sa documentation ne doit rien en dire."""
    query = parse(fold(q))
    if query is None or not query.positive_words():
        return {"refs": []}
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space = await indexed_load(conn, await target.indexed_view())
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    found = [o for o in space.objects.values() if query.holds(fold(space.text_of(o)))]
    rows = [
        {
            "ref": o.ref,
            "type": o.type,
            "is_relation": o.is_relation,
            "source": space.resolve(o.source) or o.source,
            "target": space.resolve(o.target) or o.target,
        }
        for o in space.objects.values()
    ]
    rights = await load_kind_rights(conn, user, space_id)
    viewable = {
        str(r["ref"])
        for r in visible_items(rows, CartoVisibility(rights, items_lookup(rows)))
        if r["viewable"]
    }
    return {"refs": sorted(o.ref for o in found if o.ref in viewable)}


async def _imported(
    conn: ConnDep, target: CartographieTarget, view: ViewKey
) -> dict[str, list[dict[str, Any]]]:
    snap = await search.snapshot(conn, view, (), facts_prefix=f"{IMPORTS_DIR}/")

    async def read(rel: str) -> str | None:
        return await target.workdir.read_file(
            target.space.id, target.branch_ref, target.space.repo_url, target.username,
            target.token, rel,
        )  # fmt: skip

    return await resolve_imported_by(snap.files.keys(), read)


@router.get("/{type_slug}/{key}")
async def get_object(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
) -> dict[str, object]:
    """La fiche d'un objet (désigné par son type et sa clé) : ses champs, le schéma
    de ses propriétés (attributs du type ArchiMate et propriétés ajoutées), ses
    relations sortantes et entrantes, ses dates."""
    ref = object_ref(type_slug, key)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await load_kind_rights(conn, user, space_id)
    try:
        space = await target.cartographie()
        visibility = CartoVisibility(rights, space_lookup(space))
        # Refusée avant toute autre lecture : rien du contenu de la fiche ne sort (un objet
        # inconnu garde son 404, rendu plus bas).
        if ref in space.objects:
            visibility.require(ref)
        found = space.objects.get(ref)
        # Une seule lecture de la branche pour tout ce que la fiche cherche autour de
        # l'objet : chaque lecture ouvre la vue du brouillon (git rev-parse, brouillon relu
        # en base), et les diagrammes relisaient chacun la cartographie. Mesuré sur test1 le
        # 19/12/2026 : neuf lectures et quatre relectures faisaient 1,5 s de la fiche.
        around = await target.read(
            lambda root: _around(root, ref, type_slug, key, found[0] if found else None)
        )
    except CartographieError as exc:
        # Ticket fdcd642c : le verrou relit le fichier d'extension du type hors du chargeur
        # protégé ; illisible, il lève `type_extend_unreadable`. Refus nommé plutôt qu'un
        # 500, et pas « non verrouillé » : la fiche se croirait modifiable.
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id)
    states = await draft_states(conn, workdir, branch_id)
    # Dans un fil : la fiche évalue les conditions d'affichage dans un processus
    # d'évaluation qu'elle attend (ticket f285aac7) ; la boucle du serveur continue.
    lock = around.lock
    detail = await asyncio.to_thread(
        _detail,
        space,
        ref,
        dates,
        states,
        around.models,
        around.processes,
        around.decisions,
        around.sequences,
        around.citing,
    )
    return {
        **mark_detail(detail, visibility),
        "yaml": around.text,
        "imported_by": around.imported,
        # Objet verrouillé (ticket 77515264 : importé, par son type ; ticket fb3e6ee5 : par
        # sa fiche, ou par une extrémité pour une relation) : la fiche est en lecture.
        "locked": lock.locked,
        # Ce qui le verrouille, pour le message au survol des boutons désactivés.
        "lock": {**lock.payload(), "by": lock.by},
    }


@dataclass(frozen=True)
class _Around:
    """Ce que la fiche d'un objet lit autour de lui, en une lecture de la branche."""

    models: list[tuple[str, str, str]]
    processes: list[tuple[str, str]]
    decisions: list[tuple[str, str]]
    sequences: list[tuple[str, str]]
    citing: list[tuple[str, str, str]]
    imported: list[dict[str, Any]]
    lock: ObjectLock
    text: str | None


def _around(root: Path, ref: str, type_slug: str, key: str, path: str | None) -> _Around:
    carto = read_cartographie(root)
    return _Around(
        models=models_retaining_described(root, ref),
        processes=processes_detailing_described(root, ref, carto),
        decisions=decisions_detailing_described(root, ref, carto),
        sequences=sequences_detailing_described(root, ref, carto),
        citing=sequences_citing_described(root, ref, carto),
        imported=imported_by_on_disk(root, type_slug, key),
        lock=object_lock(root, type_slug, key),
        # Le fichier tel qu'il est stocké (ticket 7dc220a4 : l'onglet Résumé d'un type
        # affiche « pour le moment l'objet yaml »), pas une resérialisation.
        text=_stored_text(root, path) if path is not None else None,
    )


def _stored_text(root: Path, path: str) -> str | None:
    file = root / path
    return file.read_text(encoding="utf-8") if file.is_file() else None


async def _write_and_read(
    conn: ConnDep,
    crypto: CryptoDep,
    target: CartographieTarget,
    manager: WorkdirManager,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    intent: str,
    ref: str,
    fn: Callable[[Path], CartoObject],
) -> dict[str, Any]:
    """Écrit dans le brouillon, puis rend la fiche relue (dates, état, relations)."""
    try:
        # `offload` : l'écriture calcule les champs calculés dans un processus d'évaluation
        # qu'elle attend (ticket f285aac7) ; dans un fil, la boucle du serveur continue.
        result, revision = await target.write(intent, fn, offload=True)
        # La clé d'un objet créé peut être calculée (ticket 3846b80d) : la fiche relue
        # est celle de l'objet écrit, pas forcément celle de la clé envoyée.
        ref = result.ref
        space = await target.cartographie()
        models = await target.read(lambda root: models_retaining_described(root, ref))
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    dates = await carto_history(conn, crypto, manager, space_id, branch_id)
    states = await draft_states(conn, target.workdir, branch_id)
    detail = await asyncio.to_thread(_detail, space, ref, dates, states, models)
    return {**detail, "revision": revision}


@router.post("", status_code=201)
async def create_object(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: ObjectBody,
) -> dict[str, object]:
    """Crée un objet dans le brouillon : clé unique dans son type et figée, type de
    l'espace figé, nom obligatoire, propriétés valides pour le schéma du type. Les
    extrémités d'une relation : `type/CLÉ` (ou une clé seule non ambiguë).

    Sans clé, pour un type à règle active (ticket bf0709ed) : la clé est calculée par la
    formule du type à l'enregistrement, libre dans le type ; la fiche rendue la porte."""
    obj = CartoObject(
        key=body.key.strip(),
        type=body.type.strip(),
        name=body.name.strip(),
        documentation=body.documentation,
        properties=body.properties,
        source=body.source,
        target=body.target,
    )
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    # Droit « créer » sur le type de l'objet ou de la relation (ticket e33f145d).
    rights = await load_kind_rights(conn, user, space_id)
    await require_carto_action(target, rights, obj.type, CREATE)
    intent = f"crée l'objet {obj.ref}" if obj.key else f"crée un objet du type {obj.type}"
    # Les compteurs de `sequence` et ce que `object()` peut lire, pour l'écriture qui suit
    # (dans un fil) : utilisés seulement par une création sans clé d'un type à règle active.
    pool: asyncpg.Pool = request.app.state.pool
    with generation_scope(loop_counters(pool, space_id), rights):
        return await _write_and_read(
            conn,
            crypto,
            target,
            manager,
            space_id,
            branch_id,
            intent,
            obj.ref,
            lambda root: _created(root, obj),
        )


def _created(root: Path, obj: CartoObject) -> CartoObject:
    # Création bloquée par le type (ticket 77515264) : refusée ici, pas pour un import.
    refuse_creation(root, obj.type)
    # Une relation vers un objet verrouillé (ticket fb3e6ee5) : refusée, l'import excepté.
    refuse_locked_ends(root, obj.ref, obj.source, obj.target)
    return save_object(root, obj, create=True)


class ObjectRulesBody(BaseModel):
    """La règle propre d'une relation (ticket 12892431) : ses champs calculés."""

    model_config = ConfigDict(extra="forbid")
    computed: list[ComputedBody] = Field(default_factory=list, max_length=500)


@router.get("/{type_slug}/{key}/historique")
async def get_object_history(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
    propriete: str | None = None,
    curseur: int = 0,
) -> dict[str, object]:
    """L'historique des valeurs d'un objet (ticket 173425d1) : ses changements par
    commit publié, du plus récent au plus ancien (renommages du fichier suivis), et en
    tête, sur la première page, ce que le brouillon change encore (`non_commitee`).
    `propriete` : seulement les commits qui touchent ce chemin, et ses changements.
    50 commits par page ; `suivant` : le curseur de la page suivante (null : fin)."""
    ref = object_ref(type_slug, key)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space = await target.cartographie()
        found = space.objects.get(ref)
        if found is None:
            raise ApiError("carto_object_not_found", status_code=404, key=ref)
        # L'historique rend les valeurs de la fiche : même refus qu'elle (ticket 11e4a372).
        rights = await load_kind_rights(conn, user, space_id)
        CartoVisibility(rights, space_lookup(space)).require(ref)
        path = found[0]
        current = await target.read(lambda root: _stored_text(root, path))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    repo, username, token = await space_credentials(conn, crypto, space_id)
    try:
        versions = await manager.file_versions(
            repo.id, branch.git_ref, repo.repo_url, username, token, path
        )
    except WorkdirError as exc:
        if exc.code != "branch_not_found":
            raise ApiError(exc.code, status_code=502) from None
        versions = []

    async def load(specs: list[tuple[str, str]]) -> dict[tuple[str, str], str | None]:
        return await manager.files_at(repo.id, branch.git_ref, specs)

    entries, following = await history_page(versions, load, max(curseur, 0), propriete or None)
    if curseur <= 0:
        pending = await uncommitted_entry(current, versions, load, propriete or None)
        if pending is not None:
            entries = [pending, *entries]
    return {"ref": ref, "entrees": entries, "suivant": following}


@router.get("/{type_slug}/{key}/calculs")
async def get_object_rules(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
) -> dict[str, object]:
    """Ce que montre le panneau d'une relation (ticket 12892431) : ses propriétés
    calculables (base comprise) et, par propriété, la règle qui s'applique avec son
    origine (`type` de relation, `couple` de types, `relation` elle-même)."""
    ref = object_ref(type_slug, key)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space = await target.cartographie()
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    found = space.objects.get(ref)
    if found is None:
        raise ApiError("carto_object_not_found", status_code=404, key=ref)
    # Le panneau d'une relation, lu depuis la fiche : même refus qu'elle (ticket 11e4a372).
    rights = await load_kind_rights(conn, user, space_id)
    CartoVisibility(rights, space_lookup(space)).require(ref)
    obj = found[1]
    props = [p for p in space.type_properties(obj.type) if p not in BASE_FIELDS]
    return {
        "ref": ref,
        "properties": [*BASE_FIELDS, *props],
        "rules": [
            {**rule.payload(), "origin": origin}
            for origin, rule in sorted(rule_origins(space, obj).values(), key=lambda x: x[1])
        ],
    }


@router.put("/{type_slug}/{key}/calculs")
async def save_object_rules_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
    body: ObjectRulesBody,
) -> dict[str, object]:
    """Remplace la règle propre d'une relation et la réécrit aussitôt (ses valeurs
    suivent) ; rend sa fiche relue."""
    ref = object_ref(type_slug, key)
    rules = [Computed(c.property, c.template, c.mode) for c in body.computed]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    await require_carto_action(
        target, await load_kind_rights(conn, user, space_id), type_slug, UPDATE
    )
    return await _write_and_read(
        conn,
        crypto,
        target,
        manager,
        space_id,
        branch_id,
        f"règle des champs calculés de {ref}",
        ref,
        lambda root: _rules_saved(root, type_slug, key, ref, rules),
    )


@router.put("/{type_slug}/{key}")
async def save_object_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    manager: WorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
    body: ObjectChange,
) -> dict[str, object]:
    """Modifie le nom, la documentation et les propriétés d'un objet ; la clé, le
    type et, pour une relation, sa source et sa cible ne changent pas (une extrémité
    écrite en clé seule est réécrite en `type/CLÉ`)."""
    ref = object_ref(type_slug, key)

    def write(root: Path) -> CartoObject:
        current = read_cartographie(root).objects.get(ref)
        if current is None:
            raise CartographieError("object_not_found", status=404, key=ref)
        # Objet verrouillé (par son type, ticket 77515264 ; par sa fiche ou, pour une
        # relation, par une extrémité, ticket fb3e6ee5) : lecture seule.
        refuse_locked(root, type_slug, key)
        existing = current[1]
        obj = CartoObject(
            key=key,
            type=existing.type,
            name=body.name.strip(),
            documentation=body.documentation,
            properties=body.properties,
            source=existing.source,
            target=existing.target,
        )
        return save_object(root, obj, create=False)

    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    await require_carto_action(
        target, await load_kind_rights(conn, user, space_id), type_slug, UPDATE
    )
    return await _write_and_read(
        conn, crypto, target, manager, space_id, branch_id, f"modifie l'objet {ref}", ref, write
    )


@router.delete("/{type_slug}/{key}")
async def delete_object_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
) -> dict[str, object]:
    """Supprime le fichier d'un objet dans le brouillon ; refusé tant qu'un modèle le
    retient (« carto_object_in_model », avec les modèles) ou qu'une relation l'utilise
    (« carto_object_in_use », avec les relations)."""
    ref = object_ref(type_slug, key)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    await require_carto_action(
        target, await load_kind_rights(conn, user, space_id), type_slug, DELETE
    )
    try:
        # Qui l'utilise : recherche inverse dans l'index (ticket 06171fd3), sans lire
        # toute la cartographie. La suppression revérifie sur les fichiers.
        users = await users_from_index(conn, await target.indexed_view(), ref)
        if users:
            raise CartographieError("object_in_use", status=409, key=ref, relations=users)
        _none, revision = await target.write(
            f"supprime l'objet {ref}",
            lambda root: _deleted(root, type_slug, key, ref),
        )
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"deleted": ref, "revision": revision}


class BulkDeleteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refs: list[str] = Field(min_length=1, max_length=MAX_BULK_DELETE)


@router.post("/suppression")
async def delete_objects_route(
    body: BulkDeleteBody,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieAccess,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Suppression en masse (ticket b37d0fbe, onglet Résumé d'un type) : en un seul
    enregistrement, les objets `type/CLÉ` qui peuvent partir ; ceux retenus par un
    modèle (`in_model`), utilisés par une relation qui reste (`in_use`) ou
    introuvables (`not_found`) restent et sont rendus avec ce qui les retient (`by`).
    Une relation supprimée dans le même lot ne retient rien."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    rights = await load_kind_rights(conn, user, space_id)
    allowed, forbidden = await _deletable(target, rights, body.refs)
    result, revision = BulkResult(), None
    if allowed:
        try:
            result, revision = await target.write(
                f"supprime {len(allowed)} objet(s)", lambda root: _bulk_delete(root, allowed)
            )
        except CartographieError as exc:
            raise api_error(exc) from None
        except WorkdirError as exc:
            raise ApiError(exc.code, status_code=502) from None
    # Sans droit « supprimer » sur leur type (ticket e33f145d) : gardés, comme un objet
    # retenu par un modèle, plutôt que de refuser tout le lot pour quelques-uns.
    for ref in forbidden:
        result.kept[ref] = (FORBIDDEN, [])
    return {
        "deleted": result.deleted,
        "kept": [
            {"ref": ref, "reason": reason, "by": by} for ref, (reason, by) in result.kept.items()
        ],
        "revision": revision,
    }


async def _deletable(
    target: CartographieTarget, rights: KindRights, refs: list[str]
) -> tuple[list[str], list[str]]:
    """Les refs que la personne peut supprimer, et les autres (droit par type)."""
    types = {ref: split_ref(ref)[0] or "" for ref in refs}
    kinds = await carto_kinds(target, rights, {t for t in types.values() if t})
    allowed: list[str] = []
    forbidden: list[str] = []
    # Une ref sans type (clé seule, forme d'avant) : le genre « objet » sans type, qui suit
    # les capacités ; la suppression la dira introuvable si elle n'existe pas.
    kind_of = {ref: kinds.get(types[ref]) or CARTO_OBJECT for ref in refs}
    for ref in refs:
        (allowed if rights.allows(kind_of[ref], DELETE) else forbidden).append(ref)
    if forbidden and not allowed and not any(rights.names(k) for k in kind_of.values()):
        # Aucun réglage par type en jeu : le refus d'avant, en bloc (profil sans droit
        # d'écrire), plutôt qu'une liste d'objets « gardés ».
        raise refusal(rights, "", DELETE)
    return allowed, forbidden


def _deleted(root: Path, type_slug: str, key: str, ref: str) -> None:
    # Objet verrouillé (tickets 77515264 et fb3e6ee5) : ne se supprime pas ici ; une
    # relation dont une extrémité est verrouillée non plus.
    refuse_locked(root, type_slug, key)
    delete_object(root, ref)


def _rules_saved(
    root: Path, type_slug: str, key: str, ref: str, rules: list[Computed]
) -> CartoObject:
    refuse_locked(root, type_slug, key)
    return save_object_rules(root, ref, rules)


# Ce qui verrouille un objet gardé : « locked » seul ne disait pas quoi lever (Gael,
# 13/12/2026 : « tu peux me dire pourquoi les 60 objets sont gardés »). Le verrou du type
# d'abord, que la fiche ne lève pas ; puis celui de la fiche ; puis, pour une relation, ses
# extrémités verrouillées, nommées dans `by`.
_LOCK_REASONS = {BY_TYPE: f"{LOCKED}_type", BY_OBJECT: f"{LOCKED}_object", BY_END: f"{LOCKED}_end"}


def _bulk_delete(root: Path, refs: list[str]) -> BulkResult:
    # Les objets verrouillés (ticket 77515264) restent, avec ce qui les verrouille.
    free, locked = split_locked(root, refs)
    result = delete_where_possible(root, free)
    for ref in locked:
        type_slug, _, key = ref.partition("/")
        lock = object_lock(root, type_slug, key)
        reason = _LOCK_REASONS.get(lock.by or BY_OBJECT, LOCKED)
        result.kept[ref] = (reason, list(lock.ends) if lock.by == BY_END else [])
    return result


@router.get("/{type_slug}/{key}/cibles-permises")
async def allowed_target_types(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
) -> dict[str, object]:
    """Les types vers lesquels l'objet `type_slug/key` peut être relié (règle effective :
    ArchiMate, moins les couples désactivés du type, plus ceux qu'il ajoute). « + Relier… »
    ne propose que les objets de ces types comme cibles, et la création d'une cible à la
    volée que ces types (Gael, 01/12)."""
    source = object_ref(type_slug, key)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space = await target.cartographie()
        found = space.find(source)
        if found is None:
            raise CartographieError("object_not_found", status=404, key=source)
        types = space.target_types(found[1].type)
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"types": types}


@router.get("/{type_slug}/{key}/relations-permises")
async def allowed_relation_types(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    type_slug: str,
    key: str,
    cible: str,
) -> dict[str, object]:
    """Ce que « + Relier… » propose de l'objet `type_slug/key` vers `cible` (objet
    ou relation, `type/CLÉ`) : les types de relation ArchiMate permis, et les types
    de relation de l'espace qui reposent sur eux, avec le schéma des propriétés d'une
    relation de ce type."""
    source = object_ref(type_slug, key)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        choices = relation_choices(await target.cartographie(), source, cible)
        # Extrémités verrouillées (ticket fb3e6ee5) : « + Relier… » grise la création, avec
        # la raison au survol, plutôt que de laisser le serveur la refuser après saisie.
        ends = await target.read(lambda root: locked_ends(root, (source, cible)))
        return {**choices, "verrouillees": list(ends)}
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


def relation_choices(space: Cartographie, source: str, cible: str) -> dict[str, object]:
    """Les types de relation ArchiMate permis de `source` vers `cible`, et les types de
    relation de l'espace qui reposent sur eux. Partagé avec la fenêtre « Relier » du
    diagramme, qui les reçoit dans sa propre réponse (ticket 520e0dd8) : un seul appel,
    une seule lecture de la cartographie, au lieu de deux."""
    archimate = space.allowed(source, cible)
    types = space.relation_types(source, cible)
    cat = catalog()
    return {
        "archimate": archimate,
        "types": [
            {
                "slug": t.slug,
                "title": t.title,
                "archimate": t.archimate,
                # Définition propre au type (ticket 46a0d9b1) ; vide : la fenêtre
                # montre celle du concept ArchiMate.
                "definition": space.definitions.get(t.slug, ""),
                "object_schema": properties_schema(t, cat.get(t.archimate)),
                # Réglages d'affichage de ses propriétés (contrôle, ticket 3d47f578).
                "proprietes": space.effective_settings(t.slug),
                "icones": space.display_icons(t.slug),
                # Le schéma du type, tel que le reçoit le composant de diagramme
                # (délégué `allowedRelations` : grille de propriétés d'une relation).
                "type_schema": space.component_type(t.slug),
            }
            for t in types
        ],
    }
