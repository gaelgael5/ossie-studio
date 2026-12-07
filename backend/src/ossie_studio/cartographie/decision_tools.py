"""Ce que l'éditeur DMN demande à Ossie (ticket 370d1409, epic « Cartographie — décisions
DMN ») : la boîte à outils, et ce que devient un objet posé. Même règle souple que le BPMN
(`process_tools.py`, Gael) : les outils « Liés à la décision » viennent des relations
ArchiMate de l'objet détaillé ; poser un objet non relié reste permis, avec un
avertissement qui nomme la relation qui manque. Rien n'est créé automatiquement.

Le composant urban-dmn n'a pas de boîte à outils : Ossie l'affiche à côté de l'éditeur, et
un clic pose l'objet (Gael, 30/11). Chaque outil porte donc ce qu'il faut pour la pose,
sans aller-retour : l'élément DMN à créer et, s'il n'est pas relié, la relation qui manque.

Quels objets : tous ceux de la cartographie, sauf les relations (ticket 43d5f5f4, Gael le
05/12 : « par défaut tu mets tous les objets ») — via `decision.admitted_archimate`, seul
point qu'une configuration future restreindra. Ce que devient un objet posé : une
contrainte, un principe ou une représentation → Knowledge Source ; tout autre objet →
Input Data (correspondance d'avant gardée pour ses types, Input Data par défaut pour les
autres). L'autre nature reste possible par la fenêtre « Rattacher » d'un élément existant.

Relié à l'objet détaillé : un objet métier ou de données qu'il **accède** (Accès) ; une
contrainte, un principe ou une représentation qui lui est relié par une **Influence** ou
une **Association** (dans un sens ou dans l'autre). La relation proposée quand elle
manque : Accès (l'objet détaillé accède à l'objet) pour une Input Data ; **Association**
(l'objet détaillé est associé à l'objet) pour une Knowledge Source. Le ticket prévoyait une
Influence de l'objet vers la décision, mais ArchiMate ne la permet pas : d'un principe,
d'une contrainte ou d'une représentation vers un processus métier, seule l'Association
est permise (`rules.allowed_relations`), et la cartographie refuserait la relation créée.

Pour les autres types (ticket 43d5f5f4) : relié par n'importe quelle relation, dans un sens
ou dans l'autre ; la relation proposée est l'Association si l'espace la permet, sinon la
première relation permise, sinon aucune — l'Accès d'un processus vers, par exemple, une
application n'est pas permis par ArchiMate : le proposer mènerait à un refus."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.decision import admitted_archimate, is_admitted
from ossie_studio.cartographie.process_tools import admitted_types, related
from ossie_studio.cartographie.space import Cartographie

INPUT_DATA = "inputData"
KNOWLEDGE_SOURCE = "knowledgeSource"

# Nature de la référence (`decision.Reference.kind`) par élément DMN, tel que le nomme le
# délégué « attach » d'urban-dmn (`AttachContext.kind`). Décision et BKM depuis le ticket
# 99d61588 : le composant (1.0.0) leur offre « Rattacher ». Il dit `bkm` ; le nom DMN
# `businessKnowledgeModel` est accepté aussi, pour un appel qui suivrait le fichier.
_KINDS: dict[str, str] = {
    INPUT_DATA: "input_data",
    KNOWLEDGE_SOURCE: "knowledge_source",
    "decision": "decision",
    "bkm": "business_knowledge_model",
    "businessKnowledgeModel": "business_knowledge_model",
}

# La correspondance d'avant le ticket 43d5f5f4, gardée pour ses types (critère 4) : elle
# ne décide plus de ce qui est proposé, seulement de la nature par défaut et de la relation
# qui relie.
_INPUT_DATA_TYPES = ("BusinessObject", "DataObject")
_KNOWLEDGE_SOURCE_TYPES = ("Constraint", "Principle", "Representation")
# Ordre des types dans un groupe : ceux de l'ancienne table d'abord (données d'entrée,
# puis sources de connaissance), puis les autres par titre du type de l'espace.
_ORDER = (*_INPUT_DATA_TYPES, *_KNOWLEDGE_SOURCE_TYPES)

LINKED_GROUP = "lies"
OTHERS_GROUP = "autres"
SPACE_GROUP = "objets"


def element_of(archimate: str | None) -> str:
    """L'élément DMN que crée la pose d'un objet de ce type ArchiMate : Input Data par
    défaut (ticket 43d5f5f4), Knowledge Source pour une contrainte, un principe ou une
    représentation."""
    return KNOWLEDGE_SOURCE if archimate in _KNOWLEDGE_SOURCE_TYPES else INPUT_DATA


# L'ordre dans lequel la boîte à outils cherche un élément qui admet l'objet, après sa
# nature par défaut (`element_of`). Nommés comme le contrat d'urban-dmn (`kind`).
_TOOL_ORDER = (INPUT_DATA, KNOWLEDGE_SOURCE, "decision", "bkm")


def tool_element(space: Cartographie, ref: str, cat: Catalog | None = None) -> str | None:
    """L'élément DMN que crée la pose de l'objet depuis la boîte à outils (ticket
    78636c31, critère 5) : sa nature par défaut si la personnalisation l'y admet, sinon le
    premier élément qui l'admet dans l'ordre Input Data, Knowledge Source, décision, BKM ;
    None si aucun ne l'admet (l'objet n'est pas proposé). Règle écrite dans l'aide de
    l'écran de personnalisation. Écarté : demander la nature à chaque pose, un clic de plus
    pour le cas courant ; « Rattacher » sur un élément déjà posé reste le moyen de choisir
    une autre nature."""
    conventional = element_of(space.archimate(ref))
    for element in (conventional, *(e for e in _TOOL_ORDER if e != conventional)):
        if is_admitted(space, _KINDS[element], ref, cat):
            return element
    return None


@dataclass(frozen=True)
class Link:
    """Une relation qui relie l'objet posé à l'objet détaillé : son type ArchiMate et le
    sens (l'objet posé est-il la source ?)."""

    archimate: str
    object_is_source: bool


# Les relations qui relient, par élément DMN, pour les types de l'ancienne table ; la
# première est proposée quand aucune n'existe.
LINKS: dict[str, tuple[Link, ...]] = {
    INPUT_DATA: (Link("Access", False),),
    KNOWLEDGE_SOURCE: (
        Link("Association", False),
        Link("Association", True),
        Link("Influence", False),
        Link("Influence", True),
    ),
}


def _ends(link: Link, detail: str, ref: str) -> tuple[str, str]:
    return (ref, detail) if link.object_is_source else (detail, ref)


def _links(space: Cartographie, ref: str) -> tuple[Link, ...] | None:
    """Les relations qui relient, selon le type de l'objet ; None pour un type hors de
    l'ancienne table (toute relation relie alors)."""
    archimate = space.archimate(ref)
    if archimate not in _ORDER:
        return None
    return LINKS[element_of(archimate)]


def is_linked(space: Cartographie, detail: str, ref: str) -> bool:
    """L'objet `ref` est-il relié à l'objet détaillé `detail` (tous deux `type/CLÉ`) ?"""
    links = _links(space, ref)
    if links is None:
        # Par l'index des relations de l'espace plutôt qu'en parcourant tous les objets :
        # la boîte à outils pose la question pour chaque objet (plusieurs centaines).
        pair = {detail, ref}
        return any(set(space.ends(space.objects[u][1])) == pair for u in space.users(ref))
    return any(related(space, *_ends(link, detail, ref), (link.archimate,)) for link in links)


def _name(space: Cartographie, ref: str) -> str:
    found = space.find(ref)
    return (found[1].name or found[1].key) if found else ref


def _proposed(space: Cartographie, detail: str, ref: str) -> Link | None:
    """La relation à proposer quand elle manque ; None si ArchiMate n'en permet aucune."""
    links = _links(space, ref)
    if links is not None:
        return links[0]
    allowed = space.allowed(detail, ref)
    if not allowed:
        return None
    return Link("Association" if "Association" in allowed else allowed[0], False)


def missing_relation(space: Cartographie, detail: str, ref: str) -> dict[str, Any] | None:
    """La relation qui manque entre l'objet posé et l'objet détaillé, nommée (l'écran en
    fait la phrase et « Créer la relation ») ; None s'il est relié, ou s'il n'y a rien à
    proposer."""
    if is_linked(space, detail, ref):
        return None
    link = _proposed(space, detail, ref)
    if link is None:
        return None
    source, target = _ends(link, detail, ref)
    return {
        "relation": link.archimate,
        "source": source,
        "source_name": _name(space, source),
        "target": target,
        "target_name": _name(space, target),
    }


def _tool(
    space: Cartographie, ref: str, detail: str | None, cat: Catalog, element: str | None = None
) -> dict[str, Any]:
    obj = space.objects[ref][1]
    archimate = space.archimate(ref)
    ctype = space.types.get(obj.type)
    base = cat.get(archimate or "")
    tool: dict[str, Any] = {
        "cle": obj.key,
        "nom": obj.name or obj.key,
        "type": obj.type,
        "ref": obj.ref,
        "element": element or element_of(archimate),
        "icone": base.icon() if base else "",
        "description": f"{obj.key} · {ctype.title if ctype else obj.type}",
    }
    gap = missing_relation(space, detail, ref) if detail is not None else None
    if gap is not None:
        tool["relation_manquante"] = gap
    return tool


def _sorted(space: Cartographie, refs: list[str]) -> list[str]:
    """Rangés par type (critère 1) : ceux de l'ancienne table d'abord, puis par titre du
    type de l'espace, puis par nom."""

    def rank(ref: str) -> tuple[int, str, str, str]:
        obj = space.objects[ref][1]
        archimate = space.archimate(ref)
        order = _ORDER.index(archimate) if archimate in _ORDER else len(_ORDER)
        ctype = space.types.get(obj.type)
        title = (ctype.title if ctype else obj.type).casefold()
        return (order, title, (obj.name or obj.key).casefold(), ref)

    return sorted(refs, key=rank)


def decision_toolbox(
    space: Cartographie, detail_of: str | None, cat: Catalog | None = None
) -> list[dict[str, Any]]:
    """La boîte à outils de l'éditeur DMN : « Liés à la décision » d'abord, puis les autres
    objets de l'espace. Chaque objet y est proposé pour la nature que lui donne
    `tool_element` (sa nature par défaut, sinon le premier élément qui l'admet). Sans
    objet détaillé (ou s'il n'existe plus) : un seul groupe, tout l'espace, sans
    avertissement. Les libellés des groupes sont
    traduits par l'écran."""
    cat = cat or catalog()
    elements = {r: tool_element(space, r, cat) for r in space.objects}
    candidates = [r for r, element in elements.items() if element is not None]
    detail = space.resolve(detail_of)
    # L'objet détaillé lui-même n'est pas une donnée de sa propre décision : tous les objets
    # étant admis, il serait sinon proposé en tête des « autres ».
    refs = _sorted(space, [r for r in candidates if r != detail])
    if detail is None:
        tools = [_tool(space, r, None, cat, elements[r]) for r in refs]
        return [{"id": SPACE_GROUP, "outils": tools}] if tools else []
    groups = []
    linked = [r for r in refs if is_linked(space, detail, r)]
    others = [r for r in refs if r not in linked]
    for group, chosen in ((LINKED_GROUP, linked), (OTHERS_GROUP, others)):
        if chosen:
            groups.append(
                {"id": group, "outils": [_tool(space, r, detail, cat, elements[r]) for r in chosen]}
            )
    return groups


def _rank_archimate(name: str) -> tuple[int, str]:
    return (_ORDER.index(name) if name in _ORDER else len(_ORDER), name)


def decision_attach_types(
    space: Cartographie, element: str, cat: Catalog | None = None
) -> dict[str, Any]:
    """Les types admis par un élément du dessin DMN (ticket 3a4044cb), pour que la
    fenêtre « Rattacher » montre aussi les types sans objet. Sans restriction (ticket
    43d5f5f4) : tous les types d'objet de l'espace (pas les relations), et `tous` pour que
    l'écran ne fasse pas une phrase de la liste de tous les types ArchiMate."""
    cat = cat or catalog()
    kind = _KINDS.get(element)
    if kind is None:
        return admitted_types(space, (), cat)
    admitted = admitted_archimate(kind, space)
    if admitted is not None:
        return admitted_types(space, tuple(sorted(admitted, key=_rank_archimate)), cat)
    names = {
        t.archimate
        for t in space.types.values()
        if (base := cat.get(t.archimate)) is None or not base.is_relation
    }
    kinds = tuple(sorted(names, key=_rank_archimate))
    return {**admitted_types(space, kinds, cat), "tous": True}


def decision_attach_choices(
    space: Cartographie, detail_of: str | None, element: str, cat: Catalog | None = None
) -> list[dict[str, Any]]:
    """Les objets qu'un élément existant du dessin peut désigner (rattachement après coup,
    délégué « attach » d'urban-dmn, ticket 1112c0c0) : tous les objets de l'espace pour
    une Input Data, une Knowledge Source, une décision ou un BKM (tickets 43d5f5f4 et
    99d61588), tant qu'aucune configuration ne restreint. Triés par nom. Chacun a la forme
    d'un outil : s'il n'est pas relié à l'objet détaillé, la relation qui manque (même
    règle qu'à la pose).
    Élément inconnu : aucun."""
    kind = _KINDS.get(element)
    if kind is None:
        return []
    cat = cat or catalog()
    detail = space.resolve(detail_of)
    # Comme la boîte à outils : jamais l'objet détaillé lui-même.
    refs = [r for r in space.objects if r != detail and is_admitted(space, kind, r, cat)]

    def name(ref: str) -> tuple[str, str]:
        obj = space.objects[ref][1]
        return ((obj.name or obj.key).casefold(), obj.key)

    return [_tool(space, r, detail, cat) for r in sorted(refs, key=name)]


def dmn_type_styles(space: Cartographie) -> dict[str, dict[str, str]]:
    """Le style des formes par slug de type de l'espace (ticket 78636c31) : celui réglé pour
    son type ArchiMate. Rendu à l'éditeur, qui le passe au composant par `resolveNodeStyle`
    à la pose et réapplique le motif de trait (non enregistré dans le fichier) à
    l'ouverture."""
    out: dict[str, dict[str, str]] = {}
    for slug, ctype in space.types.items():
        style = space.dmn.styles.get(ctype.archimate)
        if style is not None:
            out[slug] = style.payload()
    return out
