"""Étiquettes des liens d'un type de relation dans les diagrammes ArchiMate (ticket
159bdc09, Gael : « dans la construction d'un type de relation je puisse définir les
labels qui doivent s'afficher dans les diagrammes archimate »).

urban-archimate 0.2.1 lit `x-etiquettes` dans le schéma du type de relation qu'il
reçoit : une liste ordonnée `{valeur, couleur?}` qui remplace le nom de la relation sur
le trait. `valeur` est un chemin dans l'objet relation ou un texte fixe ; une étiquette
dont la valeur se résout à vide n'est pas dessinée (son rang est gardé, les positions
enregistrées restent attachées à la bonne étiquette).

Stockage : section `etiquettes` du fichier d'extension du type, pas son JSON Schema
(règle de Gael pour les réglages d'Ossie, ticket 43478978). `x-etiquettes` n'existe que
dans ce qu'Ossie envoie au composant (`Cartographie.component_type`).

Fond et marges (ticket bc74019b, Gael : « je veux pouvoir choisir une couleur de fond.
Je veux pouvoir mettre une marge en pixel soit sur le top soit sur le bas ») : `fond`
(#rrggbb), `marge_haute` et `marge_basse` (pixels entiers, 0 à MAX_MARGIN), lus tels
quels par urban-archimate 0.2.3. Une marge nulle n'est pas écrite : le fichier d'un
type réglé avant ce ticket reste identique.

Largeur (ticket 4500481f, Gael : « j'aimerais bien pouvoir allonger les étiquettes ») :
`largeur`, en pixels (MIN_WIDTH à MAX_WIDTH, les bornes d'urban-archimate 0.2.4), remplace
les 90 px par défaut du composant pour ce rang. Une largeur posée à la souris dans le
diagramme l'emporte ; elle est rangée dans le graphique, pas ici.

Chemins acceptés : `$.nom`, `$.cle` et `$.proprietes.<propriété ajoutée du type>`.
Les autres chemins `$.…` sont refusés plutôt que transmis : le composant ne saurait
pas les résoudre et l'étiquette resterait vide sans qu'on comprenne pourquoi.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ossie_studio.cartographie.errors import CartographieError

if TYPE_CHECKING:
    from ossie_studio.cartographie.model import CartoObject

LABELS_KEY = "etiquettes"
COMPONENT_KEY = "x-etiquettes"
# Au-delà, les étiquettes s'empilent sur le trait et ne se lisent plus.
MAX_LABELS = 10
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
BASE_PATHS = ("$.nom", "$.cle")
# Au-delà, l'étiquette quitte le voisinage du trait et ne se rattache plus à lui.
MAX_MARGIN = 200
# Les bornes du composant (urban-archimate 0.2.4 ramène toute largeur dans [40, 600]) :
# refusées ici plutôt que corrigées en silence.
MIN_WIDTH = 40
MAX_WIDTH = 600
PROPERTY_PATH = re.compile(r"^\$\.proprietes\.([A-Za-z0-9_]+)$")


@dataclass(frozen=True)
class TypeLabel:
    value: str
    color: str = ""
    background: str = ""
    margin_top: int = 0
    margin_bottom: int = 0
    width: int = 0  # 0 : la largeur par défaut du composant

    def payload(self) -> dict[str, str | int]:
        """La forme du composant (et de l'API) : chaque réglage absent s'il n'est pas
        fait (couleur, fond vides ; marge nulle)."""
        out: dict[str, str | int] = {"valeur": self.value}
        if self.color:
            out["couleur"] = self.color
        if self.background:
            out["fond"] = self.background
        if self.margin_top:
            out["marge_haute"] = self.margin_top
        if self.margin_bottom:
            out["marge_basse"] = self.margin_bottom
        if self.width:
            out["largeur"] = self.width
        return out


def property_of(value: str) -> str | None:
    """La propriété ajoutée que désigne un chemin `$.proprietes.<nom>` ; None sinon."""
    found = PROPERTY_PATH.fullmatch(value)
    return found.group(1) if found else None


def parse_labels(data: Mapping[str, Any]) -> list[TypeLabel]:
    """La section `etiquettes` du fichier d'extension (déjà lu). Illisible :
    CartographieError « type_extend_unreadable »."""
    raw = data.get(LABELS_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CartographieError("type_extend_unreadable", detail=f"{LABELS_KEY} : liste attendue")
    out: list[TypeLabel] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            entry = {}
        value = entry.get("valeur")
        color = entry.get("couleur", "")
        background = entry.get("fond", "")
        top = entry.get("marge_haute", 0)
        bottom = entry.get("marge_basse", 0)
        width = entry.get("largeur", 0)
        # bool est un int pour Python : `marge_haute: true` serait lu 1, on le refuse.
        margins_ok = all(
            isinstance(m, int) and not isinstance(m, bool) for m in (top, bottom, width)
        )
        texts_ok = isinstance(value, str) and isinstance(color, str) and isinstance(background, str)
        if not isinstance(value, str) or not texts_ok or not margins_ok:
            raise CartographieError(
                "type_extend_unreadable", detail=f"{LABELS_KEY}[{index}] illisible"
            )
        out.append(TypeLabel(value, color, background, top, bottom, width))
    return out


def relation_label_texts(relation: CartoObject, labels: Sequence[TypeLabel]) -> list[str]:
    """Le texte des étiquettes d'une relation, tel que le dessin l'écrit sur son trait : les
    étiquettes du type de relation (`etiquettes`), dans l'ordre, sans celles qui se résolvent
    à vide ; sans étiquette réglée, le nom de la relation. Gael (12/12/2026) : l'export d'un
    modèle « ne reflète pas les labels qu'il y a dans le document » ; les exports Mermaid et
    PlantUML passent par ici pour écrire ce que montre le dessin. Écarté : nommer la flèche
    par le type de la relation (« Flux »), ce que faisait l'export Mermaid."""
    if not labels:
        return [relation.name] if relation.name.strip() else []
    texts = (_label_value(relation, label.value) for label in labels)
    return [text for text in texts if text.strip()]


def _label_value(relation: CartoObject, value: str) -> str:
    """Un chemin résolu dans la relation (`$.nom`, `$.cle`, `$.proprietes.<nom>`), ou le
    texte fixe tel quel. Une liste se lit séparée par des virgules ; un booléen en `true` /
    `false`, comme en JSON."""
    if value == "$.nom":
        return relation.name
    if value == "$.cle":
        return relation.key
    prop = property_of(value)
    if prop is None:
        return value
    found = relation.properties.get(prop)
    if found is None:
        return ""
    if isinstance(found, bool):
        return "true" if found else "false"
    if isinstance(found, list):
        return ", ".join(str(item) for item in found if item is not None and item != "")
    return str(found)


def labels_section(labels: Iterable[TypeLabel]) -> list[dict[str, str | int]] | None:
    """La section à écrire, dans l'ordre (None : retirée)."""
    return [label.payload() for label in labels] or None


def check_labels(labels: list[TypeLabel], properties: Iterable[str]) -> None:
    """Refus nommés, sur la première étiquette fautive."""
    if len(labels) > MAX_LABELS:
        raise CartographieError("label_too_many", status=400, max=MAX_LABELS)
    known = set(properties)
    for rank, label in enumerate(labels, start=1):
        if not label.value.strip():
            raise CartographieError("label_value_empty", status=400, rank=rank)
        if label.color and not COLOR.fullmatch(label.color):
            raise CartographieError("label_color_invalid", status=400, rank=rank, color=label.color)
        if label.background and not COLOR.fullmatch(label.background):
            raise CartographieError(
                "label_background_invalid", status=400, rank=rank, color=label.background
            )
        for margin in (label.margin_top, label.margin_bottom):
            if not 0 <= margin <= MAX_MARGIN:
                raise CartographieError(
                    "label_margin_invalid", status=400, rank=rank, max=MAX_MARGIN
                )
        if label.width and not MIN_WIDTH <= label.width <= MAX_WIDTH:
            raise CartographieError(
                "label_width_invalid", status=400, rank=rank, min=MIN_WIDTH, max=MAX_WIDTH
            )
        if not label.value.startswith("$") or label.value in BASE_PATHS:
            continue
        prop = property_of(label.value)
        if prop is None:
            raise CartographieError("label_path_invalid", status=400, rank=rank, path=label.value)
        if prop not in known:
            raise CartographieError("label_property_unknown", status=400, rank=rank, property=prop)


def kept_labels(
    labels: list[TypeLabel], renames: Mapping[str, str], properties: Iterable[str]
) -> list[TypeLabel]:
    """Après l'enregistrement du type : une étiquette suit sa propriété renommée et
    disparaît avec sa propriété retirée."""
    known = set(properties)
    out: list[TypeLabel] = []
    for label in labels:
        prop = property_of(label.value)
        if prop is None:
            out.append(label)
            continue
        prop = renames.get(prop, prop)
        if prop in known:
            out.append(replace(label, value=f"$.proprietes.{prop}"))
    return out
