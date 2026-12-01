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

Chemins acceptés : `$.nom`, `$.cle` et `$.proprietes.<propriété ajoutée du type>`.
Les autres chemins `$.…` sont refusés plutôt que transmis : le composant ne saurait
pas les résoudre et l'étiquette resterait vide sans qu'on comprenne pourquoi.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ossie_studio.cartographie.errors import CartographieError

LABELS_KEY = "etiquettes"
COMPONENT_KEY = "x-etiquettes"
# Au-delà, les étiquettes s'empilent sur le trait et ne se lisent plus.
MAX_LABELS = 10
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
BASE_PATHS = ("$.nom", "$.cle")
PROPERTY_PATH = re.compile(r"^\$\.proprietes\.([A-Za-z0-9_]+)$")


@dataclass(frozen=True)
class TypeLabel:
    value: str
    color: str = ""

    def payload(self) -> dict[str, str]:
        """La forme du composant (et de l'API) : `couleur` absente si non réglée."""
        out = {"valeur": self.value}
        if self.color:
            out["couleur"] = self.color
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
        value = entry.get("valeur") if isinstance(entry, dict) else None
        color = entry.get("couleur", "") if isinstance(entry, dict) else None
        if not isinstance(value, str) or not isinstance(color, str):
            raise CartographieError(
                "type_extend_unreadable", detail=f"{LABELS_KEY}[{index}] illisible"
            )
        out.append(TypeLabel(value, color))
    return out


def labels_section(labels: Iterable[TypeLabel]) -> list[dict[str, str]] | None:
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
            out.append(TypeLabel(f"$.proprietes.{prop}", label.color))
    return out
