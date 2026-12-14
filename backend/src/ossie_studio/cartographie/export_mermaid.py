"""Export d'un modèle de cartographie en Mermaid (epic fcb186f5 « Export des diagrammes »,
ticket db06b8e6). Gael, 04/12/2026 : « dans les Modèles je voudrais une procédure d'export
en Mermaid en premier » ; type d'export = genre de diagramme, version = version de la
syntaxe ; un modèle ArchiMate en Mermaid = **flowchart stylé**.

Ce qui est exporté : ce que montre **une vue** du modèle (ses nœuds et ses connexions), pas
tous les objets retenus. Mermaid place lui-même les nœuds : les positions du dessin ne sont
pas reprises.

- un nœud par élément : nom de l'objet, **type Ossie** en sous-titre (Gael, 08/12/2026 :
  « il ne faut pas mettre le type ArchiMate "Application Component" mais le nom de l'objet
  "Application ») ; le type ArchiMate en repli, quand l'espace ne nomme pas le type ;
- les couleurs du thème d'Ossie ou celles réglées (`export_theme.py`) : une directive
  `init` (police, fond, filets, étiquettes, cadres) et une classe par couche ArchiMate, le
  bloc bordé de la couleur de sa couche, comme dans l'écran ;
- une flèche par connexion, avec les étiquettes que le dessin montre sur son trait
  (`labels.relation_label_texts` : celles du type de relation, sinon le nom de la
  relation ; aucune : flèche sans libellé) ; pointillée pour les
  relations dépendantes « faibles » (accès, influence, association, réalisation,
  spécialisation), pleine sinon ;
- un cadre → `subgraph` (ses enfants dedans) ; une note → non exportée, comptée ;
- un élément générique (maquette, ticket 4a43e2d2) → un nœud de son type, son nom (à
  défaut, le titre du type), sous-titre « type · maquette », bordure pointillée ; un lien
  dessiné seulement → une flèche de son type, son nom suivi de « «maquette» » (comme
  l'export du composant). Ils sont comptés à part (`generics`) ;
- un nœud ou une connexion qui ne se résout pas (objet disparu, relation inconnue) : sauté et
  compté — le modèle s'exporte avec ce qui se lit.

Versions : Mermaid 11 donne à chaque nœud une forme selon son genre (`@{ shape: … }`, depuis
11.3) ; Mermaid 10 n'a que les formes classiques (rectangle, rectangle arrondi).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from ossie_studio.cartographie.catalog import Catalog
from ossie_studio.cartographie.diagram import Diagram, Node, View
from ossie_studio.cartographie.export_theme import FONT, OSSIE_THEME
from ossie_studio.cartographie.labels import TypeLabel, relation_label_texts
from ossie_studio.cartographie.model import CartoObject

MERMAID_VERSIONS: tuple[str, ...] = ("11", "10")
GENRE_FLOWCHART = "flowchart"

# Relations dessinées en pointillé (dépendances et liens « faibles » de la notation).
_DOTTED = {"Access", "Influence", "Association", "Realization", "Specialization"}
# La mention d'un élément ou d'un lien de maquette (ticket 4a43e2d2), celle du composant.
MOCKUP = "maquette"
# Forme Mermaid 11 selon la fin du nom du type ArchiMate (comportement, événement…).
_SHAPES: tuple[tuple[str, str], ...] = (
    ("Event", "stadium"),
    ("Process", "rounded"),
    ("Function", "rounded"),
    ("Interaction", "rounded"),
    ("Service", "rounded"),
    ("Junction", "circle"),
)
_ID_CHARS = re.compile(r"[^A-Za-z0-9_]")


class ExportError(Exception):
    """Refus nommé d'un export : vue inconnue, version non prise en charge."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass
class ExportResult:
    text: str
    view: str
    nodes: int = 0
    connections: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    # Éléments génériques et liens dessinés seulement exportés (déjà comptés dans
    # `nodes` et `connections`), ticket 4a43e2d2.
    generics: int = 0


def label_text(value: str) -> str:
    """Un libellé sûr dans une chaîne Mermaid entre guillemets : entités pour `"`, `<`,
    `>`, `#`, `\\` et l'accent grave ; retours à la ligne aplatis."""
    flat = " ".join(value.split())
    # Ticket e19129ab : `\` ouvre un échappement dans la chaîne YAML du bloc `@{ … }` de la
    # 11, et `"` suivi d'un accent grave une chaîne Markdown dans la 10. L'entité garde le
    # nom tel quel au dessin, là où `/` (choix de `diagram_text.quoted`) le changerait.
    # `#` passe en premier : sinon le `#` des entités ajoutées serait échappé à son tour.
    return (
        flat.replace("#", "#35;")
        .replace('"', "#quot;")
        .replace("<", "#lt;")
        .replace(">", "#gt;")
        .replace("\\", "#92;")
        .replace("`", "#96;")
    )


def _shape(archimate: str) -> str:
    return next((shape for end, shape in _SHAPES if archimate.endswith(end)), "rect")


class _Writer:
    """Accumule les lignes ; donne un identifiant Mermaid sûr et unique à chaque nœud."""

    def __init__(self, version: str) -> None:
        self.version = version
        self.lines: list[str] = []
        self.ids: dict[str, str] = {}
        self.used: set[str] = set()
        self.titles: dict[str, str] = {}
        self.mockups: list[str] = []  # nœuds des éléments génériques

    def node_id(self, node_id: str) -> str:
        if node_id in self.ids:
            return self.ids[node_id]
        base = "n_" + (_ID_CHARS.sub("_", node_id) or "x")
        candidate, rank = base, 2
        while candidate in self.used:
            candidate, rank = f"{base}_{rank}", rank + 1
        self.used.add(candidate)
        self.ids[node_id] = candidate
        return candidate

    def element(self, indent: str, mid: str, name: str, type_label: str, archimate: str) -> None:
        text = f"{label_text(name)}<br/><small>{label_text(type_label)}</small>"
        if self.version == "11":
            self.lines.append(f'{indent}{mid}@{{ shape: {_shape(archimate)}, label: "{text}" }}')
        elif _shape(archimate) == "rect":
            self.lines.append(f'{indent}{mid}["{text}"]')
        else:
            self.lines.append(f'{indent}{mid}("{text}")')


def model_to_mermaid(
    diagram: Diagram,
    objects: dict[str, CartoObject],
    archimate_of: dict[str, str],
    cat: Catalog,
    view_id: str | None = None,
    version: str = "11",
    *,
    titles: dict[str, str] | None = None,
    theme: dict[str, str] | None = None,
    labels: dict[str, list[TypeLabel]] | None = None,
) -> ExportResult:
    """Le texte Mermaid d'une vue du modèle. `objects` : clé → objet (éléments et
    relations retenus) ; `archimate_of` : slug d'un type de l'espace → type ArchiMate ;
    `titles` : slug → titre du type dans l'espace ; `theme` : couleurs (thème d'Ossie
    par défaut) ; `labels` : slug d'un type de relation → ses étiquettes."""
    if version not in MERMAID_VERSIONS:
        raise ExportError("export_version_unknown", version)
    view = _view(diagram, view_id)
    out = _Writer(version)
    out.titles = titles or {}
    colors = {**OSSIE_THEME, **(theme or {})}
    result = ExportResult(text="", view=view.id)
    out.lines.append(_init(colors))
    out.lines.append("flowchart LR")
    layers: set[str] = set()
    placed: set[str] = set()
    for node in view.nodes:
        _node(node, "  ", out, objects, archimate_of, cat, result, layers, placed)
    for connection in view.connections:
        generic = connection.generic
        relation = objects.get(connection.relationship or "")
        if generic is not None:
            archimate = generic.archimate
        else:
            archimate = archimate_of.get(relation.type, "") if relation else ""
        rtype = cat.get(archimate)
        if rtype is None or connection.source not in placed or connection.target not in placed:
            _count(result, "connections")
            continue
        arrow = "-.->" if archimate in _DOTTED else "-->"
        source, target = out.node_id(connection.source), out.node_id(connection.target)
        if generic is not None:
            texts = [*([generic.name] if generic.name else []), f"«{MOCKUP}»"]
            result.generics += 1
        else:
            assert relation is not None
            texts = relation_label_texts(relation, (labels or {}).get(relation.type, []))
        if texts:
            text = "<br/>".join(label_text(t) for t in texts)
            out.lines.append(f'  {source} {arrow}|"{text}"| {target}')
        else:
            out.lines.append(f"  {source} {arrow} {target}")
        result.connections += 1
    for layer in _ordered(layers, cat.layers):
        stroke = colors.get(f"layer_{layer}", colors["layer_other"])
        out.lines.append(
            f"  classDef {layer} fill:{colors['node_fill']},stroke:{stroke},"
            f"stroke-width:2px,color:{colors['node_text']}"
        )
    if result.connections:
        out.lines.append(
            f"  linkStyle default stroke:{colors['line']},color:{colors['label_text']}"
        )
    if out.mockups:
        out.lines.append("  classDef maquette stroke-dasharray:6 3")
        out.lines.append(f"  class {','.join(out.mockups)} maquette")
    result.text = "\n".join(out.lines) + "\n"
    return result


def _init(colors: dict[str, str]) -> str:
    """La directive `init` de Mermaid (10 et 11) : thème « base » recoloré, pour que le
    rendu ne dépende pas du thème par défaut de l'outil qui l'affiche."""
    variables = {
        "fontFamily": FONT,
        "primaryColor": colors["node_fill"],
        "primaryTextColor": colors["node_text"],
        "primaryBorderColor": colors["layer_other"],
        "lineColor": colors["line"],
        "textColor": colors["node_text"],
        "edgeLabelBackground": colors["label_background"],
        "clusterBkg": colors["frame_fill"],
        "clusterBorder": colors["frame_border"],
        "titleColor": colors["node_text"],
    }
    return "%%{init: " + json.dumps({"theme": "base", "themeVariables": variables}) + "}%%"


def _view(diagram: Diagram, view_id: str | None) -> View:
    if not diagram.views:
        raise ExportError("export_view_missing", diagram.id)
    if view_id is None or view_id == "":
        return diagram.views[0]
    found = next((v for v in diagram.views if v.id == view_id), None)
    if found is None:
        raise ExportError("export_view_unknown", view_id)
    return found


def _node(
    node: Node,
    indent: str,
    out: _Writer,
    objects: dict[str, CartoObject],
    archimate_of: dict[str, str],
    cat: Catalog,
    result: ExportResult,
    layers: set[str],
    placed: set[str],
) -> None:
    if node.note is not None:
        _count(result, "notes")
        return
    if node.frame is not None:
        mid = out.node_id(node.id)
        # Ticket e19129ab : `[""]` est une erreur d'analyse Mermaid ; le repli vient après
        # `label_text`, qui aplatit les espaces (un repli `" "` passé avant y disparaît).
        out.lines.append(f'{indent}subgraph {mid}["{label_text(node.frame) or " "}"]')
        for child in node.children:
            _node(child, indent + "  ", out, objects, archimate_of, cat, result, layers, placed)
        out.lines.append(f"{indent}end")
        return
    generic = node.generic
    obj = objects.get(node.element or "")
    if generic is not None:
        archimate = generic.archimate
    else:
        archimate = archimate_of.get(obj.type, "") if obj else ""
    etype = cat.get(archimate)
    if etype is None or (generic is None and obj is None):
        _count(result, "elements")
        return
    mid = out.node_id(node.id)
    if generic is not None:  # maquette (ticket 4a43e2d2) : marquée comme telle
        title = out.titles.get(generic.type) or etype.label
        out.element(indent, mid, generic.name or title, f"{title} · {MOCKUP}", archimate)
        out.mockups.append(mid)
        result.generics += 1
    else:
        assert obj is not None
        out.element(
            indent, mid, obj.name or obj.key, out.titles.get(obj.type) or etype.label, archimate
        )
    layer = etype.layer or "other"
    out.lines.append(f"{indent}class {mid} {layer}")
    layers.add(layer)
    placed.add(node.id)
    result.nodes += 1
    # Un élément peut contenir d'autres nœuds (imbrication) : ils suivent, au même niveau.
    for child in node.children:
        _node(child, indent, out, objects, archimate_of, cat, result, layers, placed)


def _count(result: ExportResult, what: str) -> None:
    result.skipped[what] = result.skipped.get(what, 0) + 1


def _ordered(layers: set[str], order: Iterable[str]) -> list[str]:
    known = [layer for layer in order if layer in layers]
    return known + sorted(layers - set(known))
