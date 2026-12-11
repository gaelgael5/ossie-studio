"""Personnalisation des diagrammes DMN (ticket 78636c31, Gael le 05/12 : « il faut un endroit
dans la configuration pour paramétrer la personnalisation des diagram dmn. le paramétrage
des shapes. identifier quels objets de la carto sont acceptables sur un knowledge source,
sur une décision, sur un Business knowledge model et sur un input »).

Stockage : `cartographie/personnalisation/dmn.yaml`, dans le dépôt de l'espace, écrit par
le brouillon et publié comme le reste de la cartographie (Git est la source de vérité,
comme le fichier d'extension des types). Un réglage de la cartographie, donc lu avec elle
(`Cartographie.dmn`) : la boîte à outils, la fenêtre « Rattacher », la grille de propriétés
et le contrôle d'enregistrement passent tous par `decision.admitted_archimate`, qui le lit.

    admis:                      # par élément DMN ; élément absent = tous les objets
      input_data: [BusinessObject, DataObject]
      decision: [Principle]
    styles:                     # par type ArchiMate
      BusinessObject: {fond: '#fff4cc', trait: '#c9a400', police: '#333333', motif: dashed}

Les types sont des types **ArchiMate**, comme le point d'entrée `admitted_archimate` que ce
ticket branche (et les exemples du ticket : `BusinessObject`, `Principle`) : un réglage vaut
pour tous les types de l'espace bâtis dessus. Écarté : les slugs des types de l'espace, qui
obligeraient à refaire le réglage à chaque type créé sur la même base.

Une entrée illisible est ignorée à la lecture et signalée (`dmn_settings_invalid`) : un
réglage abîmé ne doit pas fermer l'éditeur. L'écriture, elle, refuse toute entrée invalide.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import CARTO_DIR
from ossie_studio.tree_guard import plain_path

DMN_SETTINGS_PATH = f"{CARTO_DIR}/personnalisation/dmn.yaml"
# Les éléments DMN réglables, dans l'ordre de l'écran (natures `decision.ATTACHABLE_KINDS`).
ELEMENTS = ("input_data", "knowledge_source", "decision", "business_knowledge_model")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
COLOR_FIELDS = ("fond", "trait", "police")
# Le motif de trait d'urban-dmn (`traitStyle`) : présentation seulement, pas dans le fichier
# DMN ; l'éditeur le réapplique à l'ouverture.
PATTERNS = ("solid", "dashed", "dotted")
ARCHIMATE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")


@dataclass(frozen=True)
class NodeStyle:
    fond: str = ""
    trait: str = ""
    police: str = ""
    motif: str = ""

    def payload(self) -> dict[str, str]:
        return {k: v for k, v in (("fond", self.fond), ("trait", self.trait),
                                  ("police", self.police), ("motif", self.motif)) if v}  # fmt: skip


@dataclass
class DmnSettings:
    # Types ArchiMate admis par élément ; un élément absent admet tous les objets.
    admitted: dict[str, frozenset[str]] = field(default_factory=dict)
    styles: dict[str, NodeStyle] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        return {
            "admis": {k: sorted(self.admitted[k]) for k in ELEMENTS if k in self.admitted},
            "styles": {name: s.payload() for name, s in sorted(self.styles.items())},
        }


def _style(raw: object) -> tuple[NodeStyle | None, str]:
    """Le style lu, ou None et la raison du refus."""
    if not isinstance(raw, dict):
        return None, "style_not_a_mapping"
    unknown = set(raw) - {*COLOR_FIELDS, "motif"}
    if unknown:
        return None, f"unknown_fields:{','.join(sorted(map(str, unknown)))}"
    values: dict[str, str] = {}
    for name in COLOR_FIELDS:
        value = raw.get(name)
        if value in (None, ""):
            continue
        # `fullmatch` (ticket 3535728a) : `$` laissait passer un saut de ligne final.
        if not isinstance(value, str) or not COLOR.fullmatch(value):
            return None, f"{name}:{value}"
        values[name] = value.lower()
    motif = raw.get("motif")
    if motif not in (None, ""):
        if motif not in PATTERNS:
            return None, f"motif:{motif}"
        values["motif"] = str(motif)
    return NodeStyle(**values), ""


def parse_dmn_settings(data: object, where: str = DMN_SETTINGS_PATH) -> DmnSettings:
    """Les réglages lus d'un contenu YAML déjà chargé ; les entrées invalides sont
    écartées et nommées dans `problems`."""
    settings = DmnSettings()

    def bad(detail: str, at: str = "") -> None:
        settings.problems.append(Problem(where, "dmn_settings_invalid", detail, field=at))

    if data is None:
        return settings
    if not isinstance(data, dict):
        bad("not_a_mapping")
        return settings
    admis = data.get("admis") or {}
    if not isinstance(admis, dict):
        bad("admis_not_a_mapping", "admis")
        admis = {}
    for element, names in admis.items():
        if element not in ELEMENTS:
            bad(f"unknown_element:{element}", "admis")
            continue
        if not isinstance(names, list) or not all(
            isinstance(n, str) and ARCHIMATE_NAME.match(n) for n in names
        ):
            bad(f"types:{element}", f"admis.{element}")
            continue
        # Une liste vide se lit comme l'absence de réglage : « aucun type admis » fermerait
        # l'élément entier, ce que l'écran ne permet pas de demander.
        if names:
            settings.admitted[str(element)] = frozenset(names)
    styles = data.get("styles") or {}
    if not isinstance(styles, dict):
        bad("styles_not_a_mapping", "styles")
        styles = {}
    for name, raw in styles.items():
        if not isinstance(name, str) or not ARCHIMATE_NAME.match(name):
            bad(f"style_type:{name}", "styles")
            continue
        style, reason = _style(raw)
        if style is None:
            bad(reason, f"styles.{name}")
            continue
        if style.payload():
            settings.styles[name] = style
    return settings


def read_dmn_settings(root: Path) -> DmnSettings:
    """Les réglages de la branche ; sans fichier : aucun réglage (tous les objets admis,
    apparence standard)."""
    path = root / DMN_SETTINGS_PATH
    if not path.is_file():
        return DmnSettings()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        settings = DmnSettings()
        settings.problems.append(Problem(DMN_SETTINGS_PATH, "dmn_settings_invalid", str(exc)))
        return settings
    return parse_dmn_settings(data)


def write_dmn_settings(root: Path, data: dict[str, Any]) -> DmnSettings:
    """Écrit les réglages demandés. Refus nommé (rien n'est écrit) si une entrée est
    invalide : couleur hors `#rrggbb`, motif inconnu, élément inconnu. Sans réglage du
    tout, le fichier disparaît."""
    settings = parse_dmn_settings(data, "")
    if settings.problems:
        raise CartographieError("dmn_settings_invalid", problems=settings.problems)
    # Jamais à travers un lien symbolique du dépôt (ticket cfe61975) : le fichier, ou un
    # dossier parent lié, ferait écrire ou supprimer hors de la vue (`plain_path`).
    path = plain_path(root, root / DMN_SETTINGS_PATH)
    content = {k: v for k, v in settings.payload().items() if v}
    if not content:
        path.unlink(missing_ok=True)
        return settings
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return settings
