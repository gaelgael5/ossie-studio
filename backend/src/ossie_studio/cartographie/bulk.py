"""Suppression en masse d'objets de la cartographie (ticket b37d0fbe, onglet Résumé
d'un type : cases à cocher et « Supprimer »).

Contrairement à `space.delete_objects` (tout ou rien, pour un import), le lot est
**partiel** : ce qui peut partir part, en un seul enregistrement ; ce qui est retenu
reste et est rendu avec sa raison. Mêmes règles que la suppression d'un objet : refus
tant qu'un modèle le retient ou qu'une relation qui reste l'utilise — vu sur l'état
final, une relation supprimée dans le même lot ne retient rien.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.computed import forget_object_rules
from ossie_studio.cartographie.diagram import Diagram, diagram_path, list_diagrams, parse_diagram
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import object_path, split_ref
from ossie_studio.cartographie.space import read_cartographie

NOT_FOUND = "not_found"
IN_MODEL = "in_model"
IN_USE = "in_use"
# Objet importé verrouillé par son type (ticket 77515264).
LOCKED = "locked"


@dataclass
class BulkResult:
    deleted: list[str] = field(default_factory=list)
    # ref → (raison, ce qui retient : relations ou noms de modèles)
    kept: dict[str, tuple[str, list[str]]] = field(default_factory=dict)


def _diagrams(root: Path) -> list[Diagram]:
    """Les modèles lisibles, lus une seule fois pour tout le lot (et non une fois par
    objet, comme le ferait `models_retaining`)."""
    out: list[Diagram] = []
    for slug in list_diagrams(root):
        try:
            out.append(parse_diagram((root / diagram_path(slug)).read_text(encoding="utf-8")))
        except (CartographieError, UnicodeDecodeError):
            continue
    return out


def _models_for(diagrams: list[Diagram], ref: str) -> list[str]:
    """Les modèles qui retiennent l'objet : son document chargé ET sa clé retenue
    (règle de `diagram.models_retaining`)."""
    type_slug, key = split_ref(ref)
    document = object_path(type_slug or "", key)
    return [
        d.name or d.id
        for d in diagrams
        if (key in d.elements or key in d.relationships) and document in d.documents
    ]


def delete_where_possible(root: Path, refs: list[str], cat: Catalog | None = None) -> BulkResult:
    """Supprime les objets `type/CLÉ` de `refs` qui peuvent l'être ; rend les supprimés
    et les gardés (introuvable, retenu par un modèle, utilisé par une relation qui
    reste). Ne lève pas pour un objet retenu : c'est le propre d'un lot partiel."""
    space = read_cartographie(root, cat or catalog())
    result = BulkResult()
    wanted = list(dict.fromkeys(refs))
    going: set[str] = set()
    for ref in wanted:
        if ref in space.objects:
            going.add(ref)
        else:
            result.kept[ref] = (NOT_FOUND, [])
    diagrams = _diagrams(root) if going else []
    if diagrams:
        for ref in sorted(going):
            models = _models_for(diagrams, ref)
            if models:
                going.discard(ref)
                result.kept[ref] = (IN_MODEL, models)
    # Point fixe : un objet gardé peut retenir une relation du lot qui le visait… et
    # inversement une relation gardée retient ses extrémités.
    changed = True
    while changed:
        changed = False
        for ref in sorted(going):
            users = [u for u in space.users(ref) if u not in going]
            if users:
                going.discard(ref)
                result.kept[ref] = (IN_USE, users)
                changed = True
    for ref in wanted:
        if ref in going:
            (root / space.objects[ref][0]).unlink()
            # Sa règle propre de champ calculé part avec elle (ticket 12892431).
            obj = space.objects[ref][1]
            forget_object_rules(root, obj.type, obj.key)
            result.deleted.append(ref)
    return result
