"""Export d'un diagramme de séquence (epic fcb186f5, ticket d4cf683f) : Mermaid et
PlantUML ; le SVG est rendu par l'écran (composant `urban-sequence`, `exportSvg`).

- **Mermaid** (genre `sequenceDiagram`) : la séquence est déjà rangée en Mermaid pur
  (`<clé>.mmd`) ; l'export rend ce texte, sans l'annexe `.extend.yaml` propre à Ossie. En
  Mermaid 10, la configuration d'un participant (`participant A@{ "type": … }`, apparue en
  Mermaid 11) est retirée : le participant reste, dessiné en boîte ordinaire.
- **PlantUML** (genre `sequence`) : traduction du modèle lu par le parseur du composant
  (`urban_sequence.parse`, celui qu'Ossie emploie déjà) — participants, messages, blocs,
  notes, numérotation. Ce que PlantUML n'a pas ou que le modèle ne porte pas est rendu au
  plus proche et compté (`skipped`) : la fenêtre le signale.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.cartographie.export_mermaid import ExportError
from ossie_studio.cartographie.export_plantuml import PLANTUML_VERSIONS
from ossie_studio.cartographie.sequence import read_model

SEQUENCE_MERMAID_VERSIONS: tuple[str, ...] = ("11", "10")
GENRE_SEQUENCE_DIAGRAM = "sequenceDiagram"
GENRE_SEQUENCE = "sequence"

# Configuration Mermaid 11 d'un participant, entre l'alias et `as`.
_PARTICIPANT_CONFIG = re.compile(r"^(\s*(?:participant|actor)\s+\S+?)@\{[^}]*\}")
# Ce que le modèle du parseur ne garde pas : compté depuis le texte, pour le dire.
_ACTIVATION = re.compile(r"^\s*(?:activate|deactivate)\s+\S", re.IGNORECASE)
_MESSAGE_ACTIVATION = re.compile(r"(?:->>|-->>|->|-->|-x|--x|-\)|--\))\s*[+-]")
_BOX = re.compile(r"^\s*box(\s|$)", re.IGNORECASE)

# Flèches Mermaid → PlantUML. Mermaid `->` et `-->` (trait sans pointe) n'ont pas
# d'équivalent : rendus avec une pointe, et comptés.
_ARROWS: dict[str, str] = {
    "solid-arrow": "->",
    "dotted-arrow": "-->",
    "solid": "->",
    "dotted": "-->",
    "solid-cross": "->x",
    "dotted-cross": "-->x",
    "solid-async": "->>",
    "dotted-async": "-->>",
}
_ARROWS_WITHOUT_HEAD = frozenset({"solid", "dotted"})
# Blocs : mot PlantUML d'ouverture ; les branches suivantes s'écrivent `else`. `rect` (zone
# colorée de Mermaid) n'existe pas en PlantUML : rendu en `group`, et compté.
_BLOCKS: dict[str, str] = {
    "alt": "alt",
    "opt": "opt",
    "loop": "loop",
    "par": "par",
    "critical": "critical",
    "break": "break",
    "rect": "group",
}
_NOTE_POSITIONS = {"left": "left of", "right": "right of", "over": "over"}


@dataclass
class SequenceExport:
    text: str
    participants: int = 0
    messages: int = 0
    skipped: dict[str, int] = field(default_factory=dict)

    def count(self, what: str, n: int = 1) -> None:
        if n:
            self.skipped[what] = self.skipped.get(what, 0) + n


def sequence_to_mermaid(mermaid: str, version: str) -> SequenceExport:
    """Le texte Mermaid de la séquence, adapté à la version de la syntaxe demandée."""
    if version not in SEQUENCE_MERMAID_VERSIONS:
        raise ExportError("export_version_unknown", version)
    model = read_model(mermaid)
    result = SequenceExport(text="", participants=len(model["participants"]))
    result.messages = sum(1 for i in model["items"] if i["kind"] == "message")
    lines = mermaid.splitlines()
    if version == "10":
        adapted = [_PARTICIPANT_CONFIG.sub(r"\1", line) for line in lines]
        result.count("mermaid11", sum(1 for a, b in zip(adapted, lines, strict=True) if a != b))
        lines = adapted
    result.text = "\n".join(lines).rstrip("\n") + "\n"
    return result


def _plantuml_text(value: str) -> str:
    """Un libellé sur une seule ligne (PlantUML lit `\\n` comme un saut de ligne)."""
    return value.replace("\r", "").replace("\n", "\\n")


def _alias(value: str) -> str:
    """Un identifiant PlantUML : l'alias Mermaid s'il en a la forme, sinon entre
    guillemets (un alias Mermaid peut contenir des espaces ou des accents)."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        return value
    return f'"{_quoted_text(value)}"'


def _quoted_text(value: str) -> str:
    """Un texte placé entre guillemets doubles PlantUML (libellé ou alias d'un participant).
    Ticket 8b848f61 : PlantUML n'a pas d'échappement dans une chaîne entre guillemets, un
    `"` du texte la fermait trop tôt ; remplacé par `'`, comme `label_text` de l'export
    d'un modèle. Les messages et notes, hors guillemets, gardent les leurs."""
    return value.replace('"', "'")


class _PlantUmlWriter:
    def __init__(self, model: dict[str, Any], result: SequenceExport) -> None:
        self.items = {item["id"]: item for item in model["items"]}
        self.result = result
        self.lines: list[str] = []

    def item(self, item: dict[str, Any], depth: int) -> None:
        pad = "  " * depth
        kind = item["kind"]
        if kind == "message":
            arrow = item.get("arrow", "solid-arrow")
            if arrow in _ARROWS_WITHOUT_HEAD:
                self.result.count("arrows")
            label = _plantuml_text(str(item.get("label") or ""))
            line = f"{pad}{_alias(item['from'])} {_ARROWS.get(arrow, '->')} {_alias(item['to'])}"
            self.lines.append(f"{line} : {label}" if label else line)
        elif kind == "note":
            where = _NOTE_POSITIONS.get(item.get("position", "over"), "over")
            who = ", ".join(_alias(p) for p in item.get("participants", []))
            self.lines.append(
                f"{pad}note {where} {who} : {_plantuml_text(str(item.get('text') or ''))}"
            )
        elif kind == "block":
            self.block(item, depth)

    def block(self, block: dict[str, Any], depth: int) -> None:
        pad = "  " * depth
        if block["type"] == "rect":
            self.result.count("rect")
        for index, branch in enumerate(block.get("branches", [])):
            label = _plantuml_text(str(branch.get("label") or ""))
            # Une zone `rect` porte sa couleur en libellé : sans valeur pour un `group`.
            if block["type"] == "rect":
                label = ""
            head = _BLOCKS.get(block["type"], "group") if index == 0 else "else"
            self.lines.append(f"{pad}{head} {label}".rstrip())
            for child in branch.get("children", []):
                found = self.items.get(child)
                if found is not None:
                    self.item(found, depth + 1)
        self.lines.append(f"{pad}end")


def sequence_to_plantuml(mermaid: str, name: str, version: str) -> SequenceExport:
    """Le diagramme de séquence PlantUML équivalent (mêmes participants, mêmes messages,
    dans le même ordre)."""
    if version not in PLANTUML_VERSIONS:
        raise ExportError("export_version_unknown", version)
    model = read_model(mermaid)
    result = SequenceExport(text="", participants=len(model["participants"]))
    writer = _PlantUmlWriter(model, result)
    out = writer.lines
    out.append("@startuml")
    if name:
        out.append(f"title {_plantuml_text(name)}")
    if model.get("autonumber"):
        out.append("autonumber")
    for p in model["participants"]:
        keyword = "actor" if p.get("type") == "actor" else "participant"
        label = _quoted_text(_plantuml_text(str(p.get("label") or p["id"])))
        out.append(f'{keyword} "{label}" as {_alias(p["id"])}')
    children = {
        c
        for i in model["items"]
        if i["kind"] == "block"
        for b in i["branches"]
        for c in b["children"]
    }
    for item in model["items"]:
        if item["id"] not in children:
            writer.item(item, 0)
    out.append("@enduml")
    result.messages = sum(1 for i in model["items"] if i["kind"] == "message")
    _count_lost(mermaid, result)
    result.text = "\n".join(out) + "\n"
    return result


def _count_lost(mermaid: str, result: SequenceExport) -> None:
    """Ce que le modèle ne porte pas (activations, groupes de participants) : absent du
    PlantUML, compté pour la fenêtre."""
    lines = mermaid.splitlines()
    result.count("activations", sum(1 for line in lines if _ACTIVATION.match(line)))
    result.count("activations", sum(1 for line in lines if _MESSAGE_ACTIVATION.search(line)))
    result.count("boxes", sum(1 for line in lines if _BOX.match(line)))
