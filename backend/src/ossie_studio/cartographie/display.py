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
  `libelle`, `svg` : le tracé d'une icône 24x24 **pleine**, peinte dans sa couleur, les
  détails en découpe — Gael : « que les icones soient pleins »). On peut y ajouter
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
        "tracé (attribut d d'un path SVG) d'une icône 24x24 pleine : remplie de sa "
        "couleur, règle evenodd (un sous-tracé intérieur fait une découpe)."
    ),
    "type": "object",
    "x-key": ["code"],
    "required": ["code", "libelle", "svg"],
    "properties": {
        "code": {"type": "string", "title": "Code"},
        "libelle": {"type": "string", "title": "Libellé"},
        # Affiché en icône dans les grilles et les listes (ticket 95fec2d9).
        "svg": {"type": "string", "title": "Tracé SVG (24x24)", "format": "svg-path"},
    },
}

# Jeu de départ : des icônes pleines (Gael, 30/11 : « dans la mesure du possible
# j'aimerai que les icones soient pleins »), remplies en règle evenodd. Plusieurs tracés
# reprennent Material Icons (Google, licence Apache 2.0) ; les autres sont dessinés pour
# Ossie.
_DISK = "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2z"
ICONS_STARTER: list[tuple[str, str, str]] = [
    ("alerte", "Alerte", "M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z"),
    (
        "archive",
        "Archive",
        "M20.54 5.23l-1.39-1.68C18.88 3.21 18.47 3 18 3H6c-.47 0-.88.21-1.16.55L3.46 5.23"
        "C3.17 5.57 3 6.02 3 6.5V19c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V6.5c0-.48-.17-.93-.46-1.27z"
        "M12 17.5L6.5 12H10v-2h4v2h3.5L12 17.5zM5.12 5l.81-1h12l.94 1H5.12z",
    ),
    (
        "base_de_donnees",
        "Base de données",
        "M12 2C7.58 2 4 3.34 4 5s3.58 3 8 3 8-1.34 8-3-3.58-3-8-3z"
        "M4 7v4c0 1.66 3.58 3 8 3s8-1.34 8-3V7c0 1.66-3.58 3-8 3S4 8.66 4 7z"
        "m0 6v4c0 1.66 3.58 3 8 3s8-1.34 8-3v-4c0 1.66-3.58 3-8 3s-8-1.34-8-3z",
    ),
    ("bouclier", "Bouclier", "M12 1L3 5v6c0 5.55 3.84 10.74 9 12 5.16-1.26 9-6.45 9-12V5l-9-4z"),
    (
        "cadenas",
        "Cadenas",
        "M18 8h-1V6c0-2.76-2.24-5-5-5S7 3.24 7 6v2H6c-1.1 0-2 .9-2 2v10c0 1.1.9 2 2 2h12"
        "c1.1 0 2-.9 2-2V10c0-1.1-.9-2-2-2zm-6 9c-1.1 0-2-.9-2-2s.9-2 2-2 2 .9 2 2-.9 2-2 2z"
        "m3.1-9H8.9V6c0-1.71 1.39-3.1 3.1-3.1 1.71 0 3.1 1.39 3.1 3.1v2z",
    ),
    ("carre", "Carré", "M4 4h16v16H4z"),
    ("cercle", "Cercle", _DISK),
    (
        "coeur",
        "Cœur",
        "M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 "
        "2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54z",
    ),
    ("drapeau", "Drapeau", "M14.4 6L14 4H5v17h2v-7h5.6l.4 2h7V6z"),
    ("eclair", "Éclair", "M7 2v11h3v9l7-12h-4l4-8z"),
    (
        "etiquette",
        "Étiquette",
        "M17.63 5.84C17.27 5.33 16.67 5 16 5L5 5.01C3.9 5.01 3 5.9 3 7v10c0 1.1.9 1.99 2 "
        "1.99L16 19c.67 0 1.27-.33 1.63-.84L22 12l-4.37-6.16z",
    ),
    (
        "etoile",
        "Étoile",
        "M12 17.27L18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z",
    ),
    (
        "feuille",
        "Feuille",
        "M20 3C10 3 4 8.5 4 16c0 1.5.3 2.9.8 4L3 21.8 4.2 23l2-2"
        "c1.4.6 2.9 1 4.3 1C17 22 21 15 20 3z",
    ),
    (
        "flamme",
        "Flamme",
        "M13.5.67s.74 2.65.74 4.8c0 2.06-1.35 3.73-3.41 3.73-2.07 0-3.63-1.67-3.63-3.73l.03-.36"
        "C5.21 7.51 4 10.62 4 14c0 4.42 3.58 8 8 8s8-3.58 8-8C20 8.61 17.41 3.8 13.5.67z",
    ),
    (
        "fleche_bas",
        "Flèche vers le bas",
        "M20 12l-1.41-1.41L13 16.17V4h-2v12.17l-5.58-5.59L4 12l8 8 8-8z",
    ),
    (
        "fleche_haut",
        "Flèche vers le haut",
        "M4 12l1.41 1.41L11 7.83V20h2V7.83l5.58 5.59L20 12l-8-8-8 8z",
    ),
    (
        "fusee",
        "Fusée",
        "M12 2c3 2.5 4.5 6 4 11l2.5 3.5V20l-4-1.5h-5L5.5 20v-3.5L8 13c-.5-5 1-8.5 4-11z"
        "m0 6a1.5 1.5 0 1 0 0 3 1.5 1.5 0 1 0 0-3z",
    ),
    (
        "globe",
        "Globe",
        f"{_DISK}m-1 2.1C8.6 6 8 9 8 11H4.1A8 8 0 0 1 11 4.1zm2 0A8 8 0 0 1 19.9 11H16"
        "c0-2-.6-5-3-6.9zM10 11c0-2.2.7-4.5 2-6 1.3 1.5 2 3.8 2 6zm-5.9 2H8c0 2 .6 5 3 6.9"
        "A8 8 0 0 1 4.1 13zm5.9 0h4c0 2.2-.7 4.5-2 6-1.3-1.5-2-3.8-2-6zm6 0h3.9"
        "a8 8 0 0 1-6.9 6.9c2.4-1.9 3-4.9 3-6.9z",
    ),
    ("horloge", "Horloge", f"{_DISK}M11 6v6.6l4.7 2.8 1-1.7-3.7-2.2V6z"),
    ("info", "Information", f"{_DISK}m1 15h-2v-6h2v6zm0-8h-2V7h2v2z"),
    (
        "insecte",
        "Anomalie",
        "M9 7h6a3 3 0 0 1 3 3v5a6 6 0 0 1-12 0v-5a3 3 0 0 1 3-3zM8 3l1.5-1 2 4h-1.5z"
        "M16 3l-1.5-1-2 4H14zM2 11h4v2H2zm16 0h4v2h-4zM2.5 18l3.5-2 1 1.7-3.5 2z"
        "m19 0l-3.5-2-1 1.7 3.5 2z",
    ),
    (
        "interdit",
        "Interdit",
        f"{_DISK}M4 12c0-4.42 3.58-8 8-8 1.85 0 3.55.63 4.9 1.69L5.69 16.9C4.63 15.55 4 13.85 4 12z"
        "m8 8c-1.85 0-3.55-.63-4.9-1.69L18.31 7.1C19.37 8.45 20 10.15 20 12c0 4.42-3.58 8-8 8z",
    ),
    ("lecture", "Lecture", "M8 5v14l11-7z"),
    # Demandée par Gael (30/11) : deux rubans et un médaillon, l'étoile en découpe.
    (
        "medaille",
        "Médaille",
        "M6 2h4l2 6H8.5zM14 2h4l-2.5 6H12zM12 9a6.5 6.5 0 1 0 0 13 6.5 6.5 0 1 0 0-13z"
        "m0 2.8l1.2 2.5 2.7.3-2 1.9.5 2.7-2.4-1.3-2.4 1.3.5-2.7-2-1.9 2.7-.3z",
    ),
    (
        "nuage",
        "Nuage",
        "M19.35 10.04C18.67 6.59 15.64 4 12 4 9.11 4 6.6 5.64 5.35 8.04 2.34 8.36 0 10.91 0 14"
        "c0 3.31 2.69 6 6 6h13c2.76 0 5-2.24 5-5 0-2.64-2.05-4.78-4.65-4.96z",
    ),
    ("pause", "Pause", "M6 19h4V5H6v14zm8-14v14h4V5h-4z"),
    (
        "personne",
        "Personne",
        "M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm0 2c-2.67 0-8 1.34-8 4v2h16"
        "v-2c0-2.66-5.33-4-8-4z",
    ),
    (
        "pouce_bas",
        "Pouce vers le bas",
        "M15 3H6c-.83 0-1.54.5-1.84 1.22l-3.02 7.05c-.09.23-.14.47-.14.73v2c0 1.1.9 2 2 2h6.31"
        "l-.95 4.57-.03.32c0 .41.17.79.44 1.06L9.83 23l6.59-6.59c.36-.36.58-.86.58-1.41V5"
        "c0-1.1-.9-2-2-2zm4 0v12h4V3h-4z",
    ),
    (
        "pouce_haut",
        "Pouce vers le haut",
        "M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06"
        "L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22"
        "l3.02-7.05c.09-.23.14-.47.14-.73v-2z",
    ),
    (
        "question",
        "Question",
        f"{_DISK}m1 17h-2v-2h2v2zm2.07-7.75l-.9.92C13.45 12.9 13 13.5 13 15h-2v-.5"
        "c0-1.1.45-2.1 1.17-2.83l1.24-1.26c.37-.36.59-.86.59-1.41 0-1.1-.9-2-2-2s-2 .9-2 2H8"
        "c0-2.21 1.79-4 4-4s4 1.79 4 4c0 .88-.36 1.68-.93 2.25z",
    ),
    (
        "refus",
        "Refus",
        "M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 "
        "19 17.59 13.41 12z",
    ),
    (
        "serveur",
        "Serveur",
        "M2 20h20v-4H2v4zm2-3h2v2H4v-2zM2 4v4h20V4H2zm4 3H4V5h2v2zm-4 7h20v-4H2v4zm2-3h2v2H4v-2z",
    ),
    ("valide", "Validé", "M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"),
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
