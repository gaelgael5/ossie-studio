"""Le voisinage d'un objet en modèle ArchiMate passager (ticket 3109d5f0).

Gael, 14/12/2026, sur la fenêtre « Relations … de <objet> » de la fiche : « En haut on
propose un bouton exporter, pour avoir la même fonction que sur les DSL (modèle ArchiMate,
séquence…) ». L'export d'un modèle part d'un modèle enregistré (`read_diagram`) ; plutôt que
d'écrire un second exporteur pour ce dessin, on en fait un modèle qui n'est jamais écrit : une
vue, l'objet au centre, les objets liés en colonnes, une connexion par relation cochée. Les
générateurs Mermaid et PlantUML, `hydrate` et le composant `urban-archimate` le lisent alors
comme n'importe quel modèle : mêmes formats, mêmes contrôles.

Le graphique reprend la mise en page de la fenêtre : sources à gauche, cibles à droite,
l'objet au centre étiré sur toute la hauteur pour que chaque flèche soit droite (ancrée à la
même hauteur aux deux bouts)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.diagram import (
    STANDARD_RULES,
    Connection,
    Diagram,
    DiagramRead,
    Graphic,
    Node,
    Rules,
    View,
    ViewGraphic,
    check_diagram,
    diagram_path,
    graphic_path,
    is_warning,
    parse_rules,
    rules_path,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.space import Cartographie

# Un slug qu'aucun fichier ne porte : le modèle n'est jamais écrit, mais ses contrôles
# demandent un graphique à son nom.
SLUG = "voisinage"
VIEW_ID = "VUE-VOISINAGE"
CENTER = "N-CENTRE"

# Les mêmes mesures que la fenêtre (`RelationTypeDiagram.tsx`) : l'export ressemble au dessin.
NODE_W = 200
NODE_H = 46
COL_GAP = 180
ROW_GAP = 22
PAD = 24
# Écart entre deux flèches d'un même objet lié : au moins la hauteur d'un libellé, pour
# qu'ils ne se chevauchent pas ; la boîte grandit plutôt que de les serrer.
PARALLEL_GAP = 16


@dataclass
class _Row:
    """Un objet lié, dans sa colonne, avec ses relations vers (ou depuis) le centre."""

    node: str
    obj: CartoObject
    relations: list[CartoObject] = field(default_factory=list)


def row_height(count: int) -> float:
    """La hauteur d'une boîte qui porte `count` flèches écartées de `PARALLEL_GAP`."""
    return float(max(NODE_H, count * PARALLEL_GAP + 14))


def _rows(
    space: Cartographie, center: CartoObject, refs: list[str]
) -> tuple[list[_Row], list[_Row], int]:
    """Les colonnes (sources, cibles) des relations demandées, et le nombre de celles qui
    ne se dessinent pas : inconnue, pas une relation, sans lien avec l'objet, autre bout
    absent de l'espace."""
    columns: dict[str, dict[str, _Row]] = {"in": {}, "out": {}}
    skipped = 0
    for ref in dict.fromkeys(refs):
        found = space.objects.get(ref)
        rel = found[1] if found else None
        if rel is None or not rel.is_relation:
            skipped += 1
            continue
        source, target = space.find(rel.source), space.find(rel.target)
        if source is not None and source[1].ref == center.ref and target is not None:
            direction, other = "out", target[1]
        elif target is not None and target[1].ref == center.ref and source is not None:
            direction, other = "in", source[1]
        else:
            skipped += 1
            continue
        column = columns[direction]
        row = column.get(other.ref)
        if row is None:
            row = column[other.ref] = _Row(node="", obj=other)
        row.relations.append(rel)
    ordered: list[list[_Row]] = []
    for direction in ("in", "out"):
        # L'ordre de la fenêtre : par nom, la clé départageant deux homonymes.
        rows = sorted(
            columns[direction].values(), key=lambda r: (r.obj.name or r.obj.key, r.obj.ref)
        )
        for i, row in enumerate(rows):
            row.node = f"N-{'SOURCE' if direction == 'in' else 'CIBLE'}-{i + 1}"
        ordered.append(rows)
    return ordered[0], ordered[1], skipped


def _column_height(rows: list[_Row]) -> float:
    if not rows:
        return 0.0
    return sum(row_height(len(r.relations)) for r in rows) + ROW_GAP * (len(rows) - 1)


def neighbourhood(
    root: Path,
    space: Cartographie,
    center_ref: str,
    relation_refs: list[str],
    name: str = "",
    cat: Catalog | None = None,
) -> tuple[DiagramRead, int]:
    """Le modèle passager du voisinage de `center_ref`, restreint aux relations
    `relation_refs` (celles que la fenêtre affiche), et le nombre de relations écartées.
    Refus nommés : « object_not_found » (objet central inconnu), « model_invalid » (ce que
    les contrôles d'un modèle refuseraient, deux objets de même clé par exemple)."""
    cat = cat or catalog()
    found = space.objects.get(center_ref)
    if found is None:
        raise CartographieError("object_not_found", status=404, key=center_ref)
    center = found[1]
    sources, targets, skipped = _rows(space, center, relation_refs)

    inner = max(_column_height(sources), _column_height(targets), float(NODE_H))
    x = {"in": PAD, "center": PAD + NODE_W + COL_GAP, "out": PAD + 2 * (NODE_W + COL_GAP)}
    view = View(VIEW_ID, name or center.name or center.key)
    drawn = ViewGraphic()
    view.nodes.append(Node(CENTER, element=center.key))
    drawn.nodes[CENTER] = {"x": x["center"], "y": PAD, "l": NODE_W, "h": inner}
    for direction, rows in (("in", sources), ("out", targets)):
        # Une colonne plus courte que le centre est centrée en hauteur : ses flèches restent
        # droites, puisque le centre couvre toute la hauteur.
        y = PAD + (inner - _column_height(rows)) / 2
        for row in rows:
            height = row_height(len(row.relations))
            view.nodes.append(Node(row.node, element=row.obj.key))
            drawn.nodes[row.node] = {"x": x[direction], "y": y, "l": NODE_W, "h": height}
            count = len(row.relations)
            for rank, rel in enumerate(row.relations):
                # La hauteur de la flèche, puis sa place (0 à 1) sur le côté de chaque bloc.
                at = y + height / 2 + (rank - (count - 1) / 2) * PARALLEL_GAP
                on_row = (at - y) / height
                on_center = (at - PAD) / inner
                connection = f"C-{row.node}-{rank + 1}"
                if direction == "in":
                    view.connections.append(Connection(connection, rel.key, row.node, CENTER))
                    places = (on_row, on_center)
                else:
                    view.connections.append(Connection(connection, rel.key, CENTER, row.node))
                    places = (on_center, on_row)
                drawn.connections[connection] = {
                    "ancre_source": "droite",
                    "ancre_cible": "gauche",
                    "place_source": places[0],
                    "place_cible": places[1],
                }
            y += height + ROW_GAP

    objects = [center] + [r.obj for r in sources + targets]
    relations = [rel for r in sources + targets for rel in r.relations]
    paths = {obj.ref: space.objects[obj.ref][0] for obj in objects + relations}
    diagram = Diagram(
        id="MOD-VOISINAGE",
        rules=rules_path(STANDARD_RULES),
        graphic=graphic_path(SLUG),
        name=view.name,
        documents=list(dict.fromkeys(paths.values())),
        elements=list(dict.fromkeys(obj.key for obj in objects)),
        relationships=list(dict.fromkeys(rel.key for rel in relations)),
        views=[view],
    )
    path = diagram_path(SLUG)
    problems = [p for p in check_diagram(diagram, path, SLUG, space, cat) if not is_warning(p)]
    if problems:
        raise CartographieError("model_invalid", status=409, problems=problems, slug=SLUG)
    graphic = Graphic(views={VIEW_ID: drawn})
    return DiagramRead(SLUG, path, diagram, _rules(root), graphic, []), skipped


def _rules(root: Path) -> Rules:
    """Les règles proposées à la création d'un modèle, si la branche les a ; sinon aucune
    règle propre (la règle par défaut d'Ossie s'applique, comme pour un fichier vide)."""
    file = root / rules_path(STANDARD_RULES)
    if not file.is_file():
        return Rules()
    try:
        return parse_rules(file.read_text(encoding="utf-8"), rules_path(STANDARD_RULES))
    except (CartographieError, UnicodeDecodeError):
        return Rules()
