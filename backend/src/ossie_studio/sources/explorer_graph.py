"""Explorateur raw : vue graphe des références d'un objet.

Couche raw : les liens sont les **références lues dans les schémas** (code ou
catalogue), jamais des relations validées de la couche sémantique. Les
références sortantes viennent de l'index (calculées à sa construction) ; les
entrantes d'un index inverse bâti une fois par état de l'index (critère 8 : on
ne relit pas tous les schémas de l'espace à chaque affichage).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ossie_studio.sources.explorer import (
    BADGE_RETAINED,
    ExplorerObject,
    SchemaRef,
    SourceEntries,
    object_folder,
)
from ossie_studio.sources.explorer_detail import SpaceObjects, Target

MAX_DEPTH = 3
# Au-delà, le graphe est tronqué et l'écran propose de filtrer (critère 7).
MAX_NODES = 40

NodeKey = tuple[str, str]  # (slug, fichier) ; ("", "ext:Nom") pour un type externe


@dataclass(frozen=True)
class _Located:
    entries: SourceEntries
    obj: ExplorerObject
    folder: str


class ReferenceGraph:
    """Objets de l'espace et index inverse de leurs références."""

    def __init__(self, sources: Iterable[SourceEntries], mode: str) -> None:
        source_list = list(sources)
        self.sources = source_list
        self.space = SpaceObjects(source_list, mode)
        self._objects: dict[NodeKey, _Located] = {}
        for entries in source_list:
            for obj in entries.objects:
                self._objects[(entries.slug, obj.file)] = _Located(
                    entries, obj, object_folder(mode, entries, obj)
                )
        self._incoming: dict[NodeKey, list[tuple[NodeKey, SchemaRef]]] = {}
        for key, located in self._objects.items():
            for ref in located.obj.refs:
                target = self._resolve(ref, key[0])
                if target is not None:
                    self._incoming.setdefault(target, []).append((key, ref))

    def resolve(self, ref: SchemaRef, slug: str) -> NodeKey | None:
        """Objet de l'espace visé par une référence que porte un objet de la source
        `slug` (None : externe ou introuvable). La source de l'objet est exigée
        (ticket d12754d7) : sans elle, deux sources homonymes se croisaient."""
        return self._resolve(ref, slug)

    def located(self, key: NodeKey) -> tuple[SourceEntries, ExplorerObject] | None:
        """Source et entrée d'index d'un objet de l'espace."""
        found = self._objects.get(key)
        return (found.entries, found.obj) if found else None

    def _resolve(self, ref: SchemaRef, slug: str) -> NodeKey | None:
        if ref.external:
            return None
        found: Target | None = (
            self.space.by_table(ref.target, slug)
            if ref.kind in self._TABLE_KINDS
            else self.space.by_ref(ref.target, slug, ref.source)
        )
        return (found.slug, found.file) if found else None

    def target(self, key: NodeKey) -> dict[str, str] | None:
        """Cible ouvrable (source, fichier, titre, dossier) d'un objet de l'espace."""
        located = self._objects.get(key)
        if located is None:
            return None
        return {
            "slug": key[0],
            "file": key[1],
            "title": located.obj.title,
            "folder": located.folder,
        }

    # Références vers une table SQL, résolues par son nom « SCHÉMA.TABLE ».
    _TABLE_KINDS = frozenset({"foreign_key", "depends_on"})
    # Liens suivis pour « ajouter avec ses enfants » : un champ, une liste ou un
    # dictionnaire d'objets ; pour une base de données, la table visée par une clé
    # étrangère et les objets dont une vue dépend (Gael, 08/12/2026 : sur Snowflake,
    # « il n'a pas trouvé les dépendances pour les ajouter ensemble » — elles étaient
    # exclues). L'héritage et les types externes restent non suivis.
    _CHILD_KINDS = frozenset({"field", "list", "map", "foreign_key", "depends_on"})

    def descendants(self, key: NodeKey) -> list[dict[str, Any]]:
        """Objets atteints depuis `key` par ses propriétés, puis par celles de
        ses enfants, récursivement (parcours en largeur ; `seen` coupe les
        boucles A → B → A et l'auto-référence). `key` lui-même n'y est pas."""
        seen = {key}
        queue = deque([key])
        out: list[dict[str, Any]] = []
        while queue:
            current = queue.popleft()
            located = self._objects.get(current)
            if located is None:
                continue
            for ref in located.obj.refs:
                if ref.kind not in self._CHILD_KINDS:
                    continue
                # La source de l'objet parcouru, pas celle de la racine : un `$ref`
                # replié vers une bibliothèque commune se poursuit dans celle-ci.
                child = self._resolve(ref, current[0])
                if child is None or child in seen or child not in self._objects:
                    continue
                seen.add(child)
                queue.append(child)
                obj = self._objects[child].obj
                out.append(
                    {
                        "slug": child[0],
                        "file": child[1],
                        "title": obj.title,
                        "retained": BADGE_RETAINED in obj.badges,
                    }
                )
        return out

    def incoming_count(self, key: NodeKey) -> int:
        """Nombre de références entrantes (compteur des vignettes)."""
        return len(self._incoming.get(key, []))

    def incoming(self, key: NodeKey) -> list[dict[str, Any]]:
        """Références entrantes d'un objet : qui le référence, par quel champ,
        avec la cardinalité du champ dans l'objet d'origine."""
        out = []
        for source, ref in self._incoming.get(key, []):
            located = self._objects[source]
            out.append(
                {
                    "field": ref.field,
                    "kind": ref.kind,
                    "cardinality": ref.cardinality,
                    "virtual": ref.virtual,
                    "target": {
                        "slug": source[0],
                        "file": source[1],
                        "title": located.obj.title,
                        "folder": located.folder,
                    },
                }
            )
        return sorted(out, key=lambda r: (r["target"]["title"], r["field"]))

    def _node(self, key: NodeKey, level: int) -> dict[str, Any]:
        located = self._objects.get(key)
        if located is None:  # type externe ou référence absente de l'espace
            return {
                "id": f"{key[0]}/{key[1]}",
                "slug": key[0],
                "file": "",
                "title": key[1].removeprefix("ext:"),
                "kind": "",
                "visibility": "",
                "folder": "",
                "description": "",
                "fields": [],
                "external": True,
                "level": level,
            }
        obj = located.obj
        return {
            "id": f"{key[0]}/{key[1]}",
            "slug": key[0],
            "file": obj.file,
            "title": obj.title,
            "kind": obj.kind,
            "visibility": obj.visibility,
            "folder": located.folder,
            "description": obj.description,
            "fields": list(obj.top_fields),
            "external": False,
            "level": level,
        }

    def build(
        self, center: NodeKey, depth: int = 1, direction: str = "both"
    ) -> dict[str, Any] | None:
        """Graphe centré sur `center` jusqu'à `depth` (1 à 3). Les sortantes
        s'étendent vers la droite (niveaux positifs), les entrantes vers la
        gauche ; un objet déjà placé ne l'est pas deux fois, un lien (cycle
        compris) n'est dessiné qu'une fois. `direction` : `both`, `outgoing`
        (seulement ce que l'objet référence) ou `incoming` (qui le référence)."""
        if center not in self._objects:
            return None
        depth = max(1, min(MAX_DEPTH, depth))
        levels: dict[NodeKey, int] = {center: 0}
        edges: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        truncated = False
        queue: deque[NodeKey] = deque([center])

        def place(key: NodeKey, level: int) -> bool:
            nonlocal truncated
            if key in levels:
                return True
            if len(levels) >= MAX_NODES:
                truncated = True
                return False
            levels[key] = level
            if abs(level) < depth and not key[1].startswith("ext:"):
                queue.append(key)
            return True

        def link(source: NodeKey, target: NodeKey, ref: SchemaRef, direction: str) -> None:
            ids = (f"{source[0]}/{source[1]}", f"{target[0]}/{target[1]}")
            edge_key = (*ids, ref.field, ref.kind)
            edges.setdefault(
                edge_key,
                {
                    "from": ids[0],
                    "to": ids[1],
                    "field": ref.field,
                    "kind": ref.kind,
                    "cardinality": ref.cardinality,
                    "direction": direction,
                    "virtual": ref.virtual,
                },
            )

        while queue:
            key = queue.popleft()
            level = levels[key]
            out_level = level + 1 if level >= 0 else level - 1
            in_level = level - 1 if level <= 0 else level + 1
            for ref in self._objects[key].obj.refs if direction != "incoming" else ():
                target = self._resolve(ref, key[0])
                if target is None:
                    target = ("", f"ext:{ref.target.rsplit('/', 1)[-1]}")
                if place(target, out_level):
                    link(key, target, ref, "outgoing")
            for source, ref in self._incoming.get(key, []) if direction != "outgoing" else []:
                if place(source, in_level):
                    link(source, key, ref, "incoming")

        return {
            "center": f"{center[0]}/{center[1]}",
            "depth": depth,
            "truncated": truncated,
            "nodes": [self._node(k, lvl) for k, lvl in levels.items()],
            "edges": list(edges.values()),
        }
