"""Affichage personnalisé d'une propriété contrainte sur un référentiel (ticket 65cacaec).

Gael (30/11) : « si la propriété est contrainte sur un referentiel. je veux pouvoir en
fonction de la valeur ajouter une icone spécifique et en couleur. pour l'occasion tu
fais un referentiel d'icone. »

Décisions :

- l'affichage se range dans le fichier d'extension du type (section `affichage`),
  comme les contraintes et les calculs, jamais dans le JSON Schema :

      affichage:
        statut:                 # propriété du type
          actif: {icone: valide, couleur: "#2e7d32"}

- seule une propriété liée à un référentiel **à clé simple** peut en avoir un (la
  valeur se compare sur sa forme texte, comme les contraintes) ;
- les icônes viennent d'un **référentiel de l'espace**, `icones` (clé `code`,
  `libelle`, `svg` : le tracé d'une icône 24x24 dessinée au trait). On peut y ajouter
  ses propres icônes comme dans n'importe quel référentiel ; l'écran propose de le
  créer avec le jeu de départ ci-dessous s'il manque ;
- une icône disparue du référentiel n'est pas une erreur à la lecture : la valeur
  s'affiche simplement sans icône. Elle est refusée à l'écriture.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.repo import read_referentiel, write_referentiel

DISPLAY_KEY = "affichage"
ICONS_REFERENTIEL = "icones"
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_RULES = 500


@dataclass(frozen=True, order=True)
class DisplayRule:
    property: str
    value: str
    icon: str
    color: str

    def payload(self) -> dict[str, str]:
        return {
            "property": self.property,
            "value": self.value,
            "icon": self.icon,
            "color": self.color,
        }


def parse_display(data: Mapping[str, Any]) -> list[DisplayRule]:
    """La section `affichage` du fichier d'extension (déjà lu). Illisible :
    CartographieError « type_extend_unreadable »."""
    raw = data.get(DISPLAY_KEY) or {}

    def unreadable(where: str) -> CartographieError:
        return CartographieError("type_extend_unreadable", detail=f"{DISPLAY_KEY} : {where}")

    if not isinstance(raw, dict):
        raise unreadable("dictionnaire attendu")
    out: list[DisplayRule] = []
    for prop, values in raw.items():
        if not isinstance(prop, str) or not isinstance(values, dict):
            raise unreadable(f"{prop} illisible")
        for value, spec in values.items():
            icon = spec.get("icone") if isinstance(spec, dict) else None
            color = spec.get("couleur") if isinstance(spec, dict) else None
            if not isinstance(icon, str) or not isinstance(color, str):
                raise unreadable(f"{prop}.{value} illisible")
            out.append(DisplayRule(prop, str(value), icon, color))
    return sorted(out)


def display_section(rules: Iterable[DisplayRule]) -> dict[str, Any] | None:
    """La section à écrire (None : retirée), propriétés puis valeurs dans l'ordre."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for r in sorted(rules):
        out.setdefault(r.property, {})[r.value] = {"icone": r.icon, "couleur": r.color}
    return out or None


def kept_display(
    rules: list[DisplayRule], renames: Mapping[str, str], linked: set[str]
) -> list[DisplayRule]:
    """Après l'enregistrement du type : une propriété renommée garde son affichage ; une
    propriété retirée, ou qui n'est plus liée à un référentiel à clé simple, le perd."""
    moved = [
        DisplayRule(renames.get(r.property, r.property), r.value, r.icon, r.color) for r in rules
    ]
    return sorted(r for r in moved if r.property in linked)


# --- Référentiel d'icônes -----------------------------------------------------------------

ICONS_MODEL: dict[str, Any] = {
    "title": "Icônes",
    "description": (
        "Icônes de l'affichage personnalisé des types de la cartographie. `svg` : le "
        "tracé (attribut d d'un path SVG) d'une icône 24x24 dessinée au trait."
    ),
    "type": "object",
    "x-key": ["code"],
    "required": ["code", "libelle", "svg"],
    "properties": {
        "code": {"type": "string", "title": "Code"},
        "libelle": {"type": "string", "title": "Libellé"},
        "svg": {"type": "string", "title": "Tracé SVG (24x24)"},
    },
}

# Jeu de départ : des formes simples dessinées pour Ossie (aucune bibliothèque tierce).
_CIRCLE = "M12 2a10 10 0 1 0 0 20a10 10 0 1 0 0-20z"
ICONS_STARTER: list[tuple[str, str, str]] = [
    ("alerte", "Alerte", "M12 3l10 18H2zM12 10v5M12 18v.01"),
    ("archive", "Archive", "M3 4h18v4H3zM5 8v12h14V8M10 12h4"),
    (
        "base_de_donnees",
        "Base de données",
        "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z"
        "M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
    ),
    ("bouclier", "Bouclier", "M12 2l8 3v6c0 5-3.5 9-8 11-4.5-2-8-6-8-11V5z"),
    ("cadenas", "Cadenas", "M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4"),
    ("carre", "Carré", "M5 5h14v14H5z"),
    ("cercle", "Cercle", "M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16z"),
    ("coeur", "Cœur", "M12 21C5 15 2 11.5 2 8a5 5 0 0 1 10-1 5 5 0 0 1 10 1c0 3.5-3 7-10 13z"),
    ("drapeau", "Drapeau", "M5 21V4M5 4h12l-2 4 2 4H5"),
    ("eclair", "Éclair", "M13 2L4 14h7l-1 8 9-12h-7z"),
    ("etiquette", "Étiquette", "M3 3h8l10 10-8 8L3 11zM7 7v.01"),
    ("etoile", "Étoile", "M12 2l3 7h7l-5.5 4.5 2 7.5-6.5-4.5-6.5 4.5 2-7.5L2 9h7z"),
    ("feuille", "Feuille", "M5 19C5 9 11 4 20 4c0 9-5 15-15 15zM5 19l8-8"),
    ("flamme", "Flamme", "M12 2c1 4 6 6 6 12a6 6 0 0 1-12 0c0-3 2-5 3-6 0 2 1 3 2 3 0-3-1-6 1-9z"),
    ("fleche_bas", "Flèche vers le bas", "M12 4v16M5 13l7 7 7-7"),
    ("fleche_haut", "Flèche vers le haut", "M12 20V4M5 11l7-7 7 7"),
    ("fusee", "Fusée", "M12 2c4 3 5 8 3 13H9C7 10 8 5 12 2zM9 15l-3 4h4M15 15l3 4h-4M12 8v.01"),
    ("globe", "Globe", f"{_CIRCLE}M2 12h20M12 2c3 3 3 17 0 20M12 2c-3 3-3 17 0 20"),
    ("horloge", "Horloge", f"{_CIRCLE}M12 6v6l4 2"),
    ("info", "Information", f"{_CIRCLE}M12 11v6M12 7v.01"),
    (
        "insecte",
        "Anomalie",
        "M8 8h8v8a4 4 0 0 1-8 0zM9 4l1.5 3M15 4l-1.5 3M3 12h5M16 12h5M4 18l4-2M20 18l-4-2",
    ),
    ("interdit", "Interdit", f"{_CIRCLE}M5 5l14 14"),
    ("lecture", "Lecture", "M7 4l13 8-13 8z"),
    ("nuage", "Nuage", "M7 18a4 4 0 0 1 0-8 6 6 0 0 1 11.5 1.5A3.5 3.5 0 0 1 18 18z"),
    ("pause", "Pause", "M8 5v14M16 5v14"),
    ("personne", "Personne", "M12 3a4 4 0 1 0 0 8a4 4 0 1 0 0-8zM4 21c0-4 3.6-7 8-7s8 3 8 7"),
    ("pouce_bas", "Pouce vers le bas", "M7 14V3H3v11zM7 14l4 8a3 3 0 0 0 3-3v-4h6L18 3H7"),
    ("pouce_haut", "Pouce vers le haut", "M7 10v11H3V10zM7 10l4-8a3 3 0 0 1 3 3v4h6l-2 12H7"),
    ("question", "Question", f"{_CIRCLE}M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .9-1 1.7M12 17v.01"),
    ("refus", "Refus", "M6 6l12 12M18 6L6 18"),
    ("serveur", "Serveur", "M3 4h18v6H3zM3 14h18v6H3zM7 7v.01M7 17v.01"),
    ("valide", "Validé", "M5 12l5 5 9-10"),
]


def icons_starter_values() -> list[dict[str, str]]:
    return [{"code": c, "libelle": label, "svg": svg} for c, label, svg in ICONS_STARTER]


def read_icons(root: Path) -> dict[str, dict[str, str]] | None:
    """Les icônes du référentiel `icones` par code ({code: {label, svg}}) ; None s'il
    manque ou est illisible (l'affichage se fait alors sans icône)."""
    try:
        ref = read_referentiel(root, ICONS_REFERENTIEL)
    except (ReferentielError, OSError, ValueError):
        return None
    out: dict[str, dict[str, str]] = {}
    for value in ref.values:
        if not isinstance(value, dict):
            continue
        code, svg = value.get("code"), value.get("svg")
        if isinstance(code, str) and isinstance(svg, str) and code:
            label = value.get("libelle")
            out[code] = {"label": label if isinstance(label, str) and label else code, "svg": svg}
    return out


def ensure_icons(root: Path) -> bool:
    """Crée le référentiel `icones` avec le jeu de départ s'il manque. Vrai : créé ;
    faux : il existait déjà (laissé tel quel, jamais écrasé)."""
    try:
        read_referentiel(root, ICONS_REFERENTIEL)
        return False
    except ReferentielError as exc:
        if exc.code != "referentiel_not_found":
            raise
    write_referentiel(root, ICONS_REFERENTIEL, ICONS_MODEL, icons_starter_values(), create=True)
    return True


def check_rules(
    prop: str, rules: list[DisplayRule], icons: dict[str, dict[str, str]] | None
) -> None:
    """Refus nommés d'une saisie : couleur hors `#rrggbb`, icône inconnue, valeur en double."""
    seen: set[str] = set()
    for r in rules:
        if not COLOR.match(r.color):
            raise CartographieError(
                "display_color_invalid", status=400, property=prop, value=r.value, color=r.color
            )
        if icons is None or r.icon not in icons:
            raise CartographieError(
                "display_icon_unknown", status=400, property=prop, value=r.value, icon=r.icon
            )
        if r.value in seen or not r.value:
            raise CartographieError(
                "display_value_invalid", status=400, property=prop, value=r.value
            )
        seen.add(r.value)
