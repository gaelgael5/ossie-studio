"""Ce que l'éditeur DMN demande à Ossie (ticket 370d1409, epic « Cartographie — décisions
DMN ») : la boîte à outils, et ce que devient un objet posé. Même règle souple que le BPMN
(`process_tools.py`, Gael) : les outils « Liés à la décision » viennent des relations
ArchiMate de l'objet détaillé ; poser un objet non relié reste permis, avec un
avertissement qui nomme la relation qui manque. Rien n'est créé automatiquement.

Le composant urban-dmn n'a pas de boîte à outils : Ossie l'affiche à côté de l'éditeur, et
un clic pose l'objet (Gael, 30/11). Chaque outil porte donc ce qu'il faut pour la pose,
sans aller-retour : l'élément DMN à créer et, s'il n'est pas relié, la relation qui manque.

Ce que devient un objet posé (table `decision.ATTACHABLE`) : objet métier ou objet de
données → Input Data ; contrainte, principe ou représentation → Knowledge Source.

Relié à l'objet détaillé : un objet métier ou de données qu'il **accède** (Accès) ; une
contrainte, un principe ou une représentation qui lui est relié par une **Influence** ou
une **Association** (dans un sens ou dans l'autre). La relation proposée quand elle
manque : Accès (l'objet détaillé accède à l'objet) pour une Input Data ; **Association**
(l'objet détaillé est associé à l'objet) pour une Knowledge Source. Le ticket prévoyait une
Influence de l'objet vers la décision, mais ArchiMate ne la permet pas : d'un principe,
d'une contrainte ou d'une représentation vers un processus métier, seule l'Association
est permise (`rules.allowed_relations`), et la cartographie refuserait la relation créée."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.decision import ATTACHABLE
from ossie_studio.cartographie.process_tools import admitted_types, related
from ossie_studio.cartographie.space import Cartographie

INPUT_DATA = "inputData"
KNOWLEDGE_SOURCE = "knowledgeSource"

# L'élément DMN que crée la pose d'un objet, par type ArchiMate.
ELEMENTS: dict[str, str] = {
    **{archimate: INPUT_DATA for archimate in ATTACHABLE["input_data"]},
    **{archimate: KNOWLEDGE_SOURCE for archimate in ATTACHABLE["knowledge_source"]},
}
# Ordre des outils dans un groupe : données d'entrée, puis sources de connaissance.
_ORDER = (*ATTACHABLE["input_data"], *ATTACHABLE["knowledge_source"])

LINKED_GROUP = "lies"
OTHERS_GROUP = "autres"
SPACE_GROUP = "objets"


@dataclass(frozen=True)
class Link:
    """Une relation qui relie l'objet posé à l'objet détaillé : son type ArchiMate et le
    sens (l'objet posé est-il la source ?)."""

    archimate: str
    object_is_source: bool


# Les relations qui relient, par élément DMN ; la première est proposée quand aucune
# n'existe.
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


def is_linked(space: Cartographie, detail: str, ref: str) -> bool:
    """L'objet `ref` est-il relié à l'objet détaillé `detail` (tous deux `type/CLÉ`) par
    l'une des relations de son élément DMN ?"""
    element = ELEMENTS.get(space.archimate(ref) or "")
    if element is None:
        return False
    return any(
        related(space, *_ends(link, detail, ref), (link.archimate,)) for link in LINKS[element]
    )


def _name(space: Cartographie, ref: str) -> str:
    found = space.find(ref)
    return (found[1].name or found[1].key) if found else ref


def missing_relation(space: Cartographie, detail: str, ref: str) -> dict[str, Any] | None:
    """La relation qui manque entre l'objet posé et l'objet détaillé, nommée (l'écran en
    fait la phrase et « Créer la relation ») ; None s'il est relié."""
    element = ELEMENTS.get(space.archimate(ref) or "")
    if element is None or is_linked(space, detail, ref):
        return None
    link = LINKS[element][0]
    source, target = _ends(link, detail, ref)
    return {
        "relation": link.archimate,
        "source": source,
        "source_name": _name(space, source),
        "target": target,
        "target_name": _name(space, target),
    }


def _tool(space: Cartographie, ref: str, detail: str | None, cat: Catalog) -> dict[str, Any]:
    obj = space.objects[ref][1]
    archimate = str(space.archimate(ref))
    ctype = space.types.get(obj.type)
    base = cat.get(archimate)
    tool: dict[str, Any] = {
        "cle": obj.key,
        "nom": obj.name or obj.key,
        "type": obj.type,
        "ref": obj.ref,
        "element": ELEMENTS[archimate],
        "icone": base.icon() if base else "",
        "description": f"{obj.key} · {ctype.title if ctype else obj.type}",
    }
    gap = missing_relation(space, detail, ref) if detail is not None else None
    if gap is not None:
        tool["relation_manquante"] = gap
    return tool


def _sorted(space: Cartographie, refs: list[str]) -> list[str]:
    def rank(ref: str) -> tuple[int, str, str]:
        obj = space.objects[ref][1]
        return (_ORDER.index(str(space.archimate(ref))), (obj.name or obj.key).casefold(), ref)

    return sorted(refs, key=rank)


def decision_toolbox(
    space: Cartographie, detail_of: str | None, cat: Catalog | None = None
) -> list[dict[str, Any]]:
    """La boîte à outils de l'éditeur DMN : « Liés à la décision » d'abord, puis les autres
    objets de l'espace des mêmes types. Sans objet détaillé (ou s'il n'existe plus) : un
    seul groupe, tout l'espace, sans avertissement. Les libellés des groupes sont traduits
    par l'écran."""
    cat = cat or catalog()
    refs = _sorted(space, [r for r in space.objects if (space.archimate(r) or "") in ELEMENTS])
    detail = space.resolve(detail_of)
    if detail is None:
        tools = [_tool(space, r, None, cat) for r in refs]
        return [{"id": SPACE_GROUP, "outils": tools}] if tools else []
    groups = []
    linked = [r for r in refs if is_linked(space, detail, r)]
    others = [r for r in refs if r not in linked]
    for group, chosen in ((LINKED_GROUP, linked), (OTHERS_GROUP, others)):
        if chosen:
            groups.append({"id": group, "outils": [_tool(space, r, detail, cat) for r in chosen]})
    return groups


# Ce qu'un élément du dessin peut désigner, par élément DMN (table `decision.ATTACHABLE`).
_ATTACHABLE_BY_ELEMENT: dict[str, tuple[str, ...]] = {
    INPUT_DATA: ATTACHABLE["input_data"],
    KNOWLEDGE_SOURCE: ATTACHABLE["knowledge_source"],
}


def decision_attach_types(
    space: Cartographie, element: str, cat: Catalog | None = None
) -> dict[str, list[dict[str, str]]]:
    """Les types admis par un élément du dessin DMN (ticket 3a4044cb), pour que la
    fenêtre « Rattacher » montre aussi les types sans objet."""
    return admitted_types(space, _ATTACHABLE_BY_ELEMENT.get(element, ()), cat)


def decision_attach_choices(
    space: Cartographie, detail_of: str | None, element: str, cat: Catalog | None = None
) -> list[dict[str, Any]]:
    """Les objets qu'un élément existant du dessin peut désigner (rattachement après coup,
    délégué « attach » d'urban-dmn, ticket 1112c0c0) : objets métier et objets de données
    pour une Input Data ; contraintes, principes et représentations pour une Knowledge
    Source. Triés par nom. Chacun a la forme d'un outil : s'il n'est pas relié à l'objet
    détaillé, la relation qui manque (même règle qu'à la pose). Élément inconnu : aucun."""
    allowed = _ATTACHABLE_BY_ELEMENT.get(element)
    if allowed is None:
        return []
    cat = cat or catalog()
    detail = space.resolve(detail_of)
    refs = [r for r in space.objects if (space.archimate(r) or "") in allowed]

    def name(ref: str) -> tuple[str, str]:
        obj = space.objects[ref][1]
        return ((obj.name or obj.key).casefold(), obj.key)

    return [_tool(space, r, detail, cat) for r in sorted(refs, key=name)]
