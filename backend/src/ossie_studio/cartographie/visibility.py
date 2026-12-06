"""« Peut-on consulter cet objet ? » (ticket 11e4a372), à partir du droit « voir » par type
que fournit le ticket e33f145d (`authz/kind_rights.py`, aucune règle refaite ici).

Décisions de Gael (06/12/2026) :
- « ce qui est interdit c'est de consulter la fiche, pas de le voir dans une liste » : un
  objet non visible reste dans les listes, recherches, diagrammes et thèmes ; seule sa
  fiche (et ce qui en rend le contenu) est refusée ;
- une relation est visible « pour peu qu'il a les droits de visu sur l'un des deux
  objets » : elle n'a pas de « voir » propre, sa visibilité découle de ses extrémités.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ossie_studio.authz.kind_rights import CARTO_OBJECT, VIEW, KindRights, carto_kind
from ossie_studio.errors import ApiError

# Une relation peut avoir une relation pour extrémité (ArchiMate le permet) : la remontée
# est bornée pour qu'une chaîne circulaire ou démesurée rende « non visible » plutôt que
# de déborder la pile.
_MAX_DEPTH = 8


class _Item(Protocol):
    @property
    def type(self) -> str: ...
    @property
    def is_relation(self) -> bool: ...
    @property
    def source(self) -> str | None: ...
    @property
    def target(self) -> str | None: ...


# Trouve l'objet (ou la relation) que désigne une valeur (`type/CLÉ`, ou une clé seule).
Lookup = Callable[[str | None], _Item | None]


class CartoVisibility:
    """La visibilité des objets d'une cartographie pour une personne."""

    def __init__(self, rights: KindRights, lookup: Lookup) -> None:
        self._rights = rights
        self._lookup = lookup
        # Sans réglage par type d'objet, « voir » suit `cartographie:read`, que la route a
        # déjà exigé : tout est visible, sans rien lire (critère « aucun changement »).
        self.active = rights.restricts(CARTO_OBJECT)

    def ref(self, value: str | None) -> bool:
        if not self.active:
            return True
        return self._visible(value, 0, frozenset())

    def _visible(self, value: str | None, depth: int, seen: frozenset[str]) -> bool:
        item = self._lookup(value)
        # Extrémité absente (référence pendante) : rien à montrer, donc rien qui rende la
        # relation visible. Refus par défaut plutôt que passe-droit.
        if item is None or value is None or value in seen or depth > _MAX_DEPTH:
            return False
        if not item.is_relation:
            return self._rights.allows(carto_kind(item.type, False), VIEW)
        seen = seen | {value}
        return any(self._visible(end, depth + 1, seen) for end in (item.source, item.target))

    def require(self, ref: str) -> None:
        """403 `kind_forbidden` (action `view`) si la fiche ne peut pas être consultée.
        Le serveur fait foi : le toast de l'écran n'est jamais la protection."""
        if self.ref(ref):
            return
        item = self._lookup(ref)
        kind = carto_kind(item.type, item.is_relation) if item else CARTO_OBJECT
        # Toujours le code nommé : un refus de « voir » n'arrive que si un profil règle un
        # type d'objet (sinon `active` est faux), et l'écran s'y fie pour son toast.
        raise ApiError("kind_forbidden", status_code=403, kind=kind, action=VIEW)


class _Space(Protocol):
    # `Cartographie` comme `IndexedCartographie` : (chemin, objet) que désigne une valeur.
    def find(self, value: str | None) -> tuple[str, Any] | None: ...


def space_lookup(space: _Space) -> Lookup:
    def lookup(value: str | None) -> _Item | None:
        found = space.find(value)
        return found[1] if found else None

    return lookup


@dataclass(frozen=True)
class _Summary:
    type: str
    is_relation: bool
    source: str | None
    target: str | None


def items_lookup(items: Iterable[Mapping[str, Any]]) -> Lookup:
    """Sur les lignes de la liste des objets (mises en cache, extrémités déjà résolues en
    `type/CLÉ`) : pas besoin de relire la cartographie pour décider."""
    by_ref = {
        str(i["ref"]): _Summary(
            str(i["type"]), bool(i["is_relation"]), i.get("source"), i.get("target")
        )
        for i in items
    }

    def lookup(value: str | None) -> _Item | None:
        return by_ref.get(value) if value else None

    return lookup


def visible_items(items: list[dict[str, Any]], visibility: CartoVisibility) -> list[dict[str, Any]]:
    """La liste des objets : chaque objet reste (marqué `viewable` pour que l'écran
    refuse l'entrée dans sa fiche par un toast) ; une relation dont aucune extrémité n'est
    visible disparaît, puisqu'elle n'est visible que par elles."""
    out = []
    for item in items:
        viewable = visibility.ref(str(item["ref"]))
        if item["is_relation"] and not viewable:
            continue
        out.append({**item, "viewable": viewable})
    return out


def mark_detail(detail: dict[str, Any], visibility: CartoVisibility) -> dict[str, Any]:
    """La fiche : l'objet d'en face de chaque relation, et les deux extrémités d'une
    relation, marqués `viewable`. La fiche consultée étant visible, toutes ses relations le
    sont (elle en est une extrémité) : rien n'est retiré, seul l'accès à l'autre bout
    déclenche le toast."""
    relations = detail["relations"]
    marked = {
        side: [
            {**r, "other": {**r["other"], "viewable": visibility.ref(r["other"]["ref"])}}
            for r in relations[side]
        ]
        for side in ("outgoing", "incoming")
    }
    out = {**detail, "relations": marked}
    if "ends" in detail:
        out["ends"] = {
            end: {**e, "viewable": visibility.ref(e["ref"])} for end, e in detail["ends"].items()
        }
    return out
