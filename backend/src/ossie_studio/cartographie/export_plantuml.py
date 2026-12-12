"""Export d'un modèle de cartographie en PlantUML (epic fcb186f5, ticket 410c205e). Gael,
04/12/2026 : « en premier Mermaid et plus tard un export en PlantUML ».

Le texte s'appuie sur la **bibliothèque standard ArchiMate de PlantUML**
(`!include <archimate/Archimate>`) : chaque élément est dessiné avec l'icône et la couleur
de son type ArchiMate, chaque relation avec le trait de son type. Comme en Mermaid, ce qui
est exporté est ce que montre **une vue** (`export_mermaid._view`) :

- un élément → la macro de son type (`Application_Component(id, "nom")`) ; le nom de la
  macro se déduit du type ArchiMate : couche + nom sans le préfixe de la couche
  (`TechnologyService` → `Technology_Service`, `Node` → `Technology_Node`) ;
- une relation → `Rel_<Type>(source, cible, "libellé")` : les étiquettes que le dessin
  montre sur son trait (`labels.relation_label_texts` : celles du type de relation, sinon
  le nom de la relation), une par ligne (le trait dit déjà le type) ; un accès précise son
  sens (`Rel_Access_r`, `_w`, `_rw`) ;
- une jonction → `Junction_And` ou `Junction_Or`, libellé d'une espace (un cercle au
  libellé vide est refusé) ;
- un cadre → `Grouping(id, "nom") { … }` ; une note → non exportée, comptée ;
- un type sans macro connue → élément générique (`Grouping`), compté comme `generic`.
"""

from __future__ import annotations

import re

from ossie_studio.cartographie.catalog import Catalog
from ossie_studio.cartographie.diagram import Diagram, Node
from ossie_studio.cartographie.export_mermaid import ExportError, ExportResult, _view
from ossie_studio.cartographie.labels import TypeLabel, relation_label_texts
from ossie_studio.cartographie.model import CartoObject

# Version de la bibliothèque ArchiMate visée (stable depuis PlantUML 1.2020).
PLANTUML_VERSIONS: tuple[str, ...] = ("1.2023+",)
GENRE_ARCHIMATE = "archimate"

_LAYER_PREFIX: dict[str, str] = {
    "strategy": "Strategy",
    "business": "Business",
    "application": "Application",
    "technology": "Technology",
    "physical": "Physical",
    "motivation": "Motivation",
    "implementation": "Implementation",
    "other": "Other",
}
# Ce que la bibliothèque nomme autrement que la règle « couche + nom ».
_MACRO_OVERRIDES: dict[str, str] = {"Grouping": "Grouping"}
_ACCESS_SUFFIX = {"Read": "_r", "Write": "_w", "ReadWrite": "_rw"}
_ID_CHARS = re.compile(r"[^A-Za-z0-9_]")


def macro_of(archimate: str, layer: str) -> str | None:
    """La macro de la bibliothèque pour un type ArchiMate ; None si la couche est inconnue."""
    if archimate in _MACRO_OVERRIDES:
        return _MACRO_OVERRIDES[archimate]
    prefix = _LAYER_PREFIX.get(layer)
    if prefix is None:
        return None
    rest = archimate.removeprefix(prefix) or archimate
    return f"{prefix}_{rest}"


def label_text(value: str) -> str:
    """Un libellé sûr entre guillemets PlantUML : guillemets doubles remplacés par des
    simples (PlantUML n'a pas d'échappement dans un argument de macro), lignes aplaties."""
    return " ".join(value.split()).replace('"', "'")


class _Ids:
    def __init__(self) -> None:
        self.ids: dict[str, str] = {}
        self.used: set[str] = set()

    def of(self, node_id: str) -> str:
        if node_id not in self.ids:
            base = "n_" + (_ID_CHARS.sub("_", node_id) or "x")
            candidate, rank = base, 2
            while candidate in self.used:
                candidate, rank = f"{base}_{rank}", rank + 1
            self.used.add(candidate)
            self.ids[node_id] = candidate
        return self.ids[node_id]


def model_to_plantuml(
    diagram: Diagram,
    objects: dict[str, CartoObject],
    archimate_of: dict[str, str],
    cat: Catalog,
    view_id: str | None = None,
    version: str = PLANTUML_VERSIONS[0],
    *,
    labels: dict[str, list[TypeLabel]] | None = None,
) -> ExportResult:
    """Le texte PlantUML d'une vue du modèle (mêmes entrées que `model_to_mermaid`)."""
    if version not in PLANTUML_VERSIONS:
        raise ExportError("export_version_unknown", version)
    view = _view(diagram, view_id)
    result = ExportResult(text="", view=view.id)
    ids = _Ids()
    lines = ["@startuml", "!include <archimate/Archimate>", ""]
    placed: set[str] = set()
    for node in view.nodes:
        _node(node, "", lines, ids, objects, archimate_of, cat, result, placed)
    lines.append("")
    for connection in view.connections:
        relation = objects.get(connection.relationship)
        archimate = archimate_of.get(relation.type, "") if relation else ""
        if (
            relation is None
            or cat.get(archimate) is None
            or connection.source not in placed
            or connection.target not in placed
        ):
            _count(result, "connections")
            continue
        macro = f"Rel_{archimate}"
        if archimate == "Access":
            macro += _ACCESS_SUFFIX.get(str(relation.properties.get("acces", "")), "")
        source, target = ids.of(connection.source), ids.of(connection.target)
        texts = relation_label_texts(relation, (labels or {}).get(relation.type, []))
        # Une étiquette par ligne : `\n` dans une chaîne PlantUML est un retour à la ligne.
        text = "\\n".join(label_text(t) for t in texts)
        lines.append(f'{macro}({source}, {target}, "{text}")')
        result.connections += 1
    lines.append("@enduml")
    result.text = "\n".join(lines) + "\n"
    return result


def _node(
    node: Node,
    indent: str,
    lines: list[str],
    ids: _Ids,
    objects: dict[str, CartoObject],
    archimate_of: dict[str, str],
    cat: Catalog,
    result: ExportResult,
    placed: set[str],
) -> None:
    if node.note is not None:
        _count(result, "notes")
        return
    if node.frame is not None:
        lines.append(f'{indent}Grouping({ids.of(node.id)}, "{label_text(node.frame)}") {{')
        for child in node.children:
            _node(child, indent + "  ", lines, ids, objects, archimate_of, cat, result, placed)
        lines.append(f"{indent}}}")
        return
    obj = objects.get(node.element or "")
    archimate = archimate_of.get(obj.type, "") if obj else ""
    etype = cat.get(archimate)
    if obj is None or etype is None:
        _count(result, "elements")
        return
    if archimate == "Junction":
        kind = "Or" if obj.properties.get("jonction") == "Or" else "And"
        # La bibliothèque attend un libellé, et PlantUML refuse un cercle au libellé vide
        # (« Syntax Error », vérifié sur plantuml.com) : une espace.
        lines.append(f'{indent}Junction_{kind}({ids.of(node.id)}, " ")')
    else:
        macro = macro_of(archimate, etype.layer)
        if macro is None:
            _count(result, "generic")
            macro = "Grouping"
        lines.append(f'{indent}{macro}({ids.of(node.id)}, "{label_text(obj.name or obj.key)}")')
    placed.add(node.id)
    result.nodes += 1
    for child in node.children:
        _node(child, indent, lines, ids, objects, archimate_of, cat, result, placed)


def _count(result: ExportResult, what: str) -> None:
    result.skipped[what] = result.skipped.get(what, 0) + 1
