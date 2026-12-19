"""Les propriétés ajoutées aux définitions : où vit leur modèle, et le contrôle des valeurs
(ticket docflow 9e8b6b9c, epic « Définitions d'entreprise » b4ec4298).

Gael, 15/12/2026 : « On veut la possibilité d'ajouter des propriétés dans les définitions.
On veut le même système d'ajout de propriété que l'on a déjà dans Référentiels et dans
les types de la cartographie. » Un seul modèle pour tout le glossaire (pas un par
domaine) : un JSON Schema écrit en YAML, à côté de son fichier d'extension
(`schema_extend`), dans le brouillon comme le reste.

Le modèle est rangé dans un **sous-dossier** de `definitions/` : une définition est un
fichier posé directement dans `definitions/` (`format.definition_files`) et sa clé n'a
que des minuscules, chiffres et tirets ; `_modele/` ne peut donc être ni lu comme une
définition, ni pris par l'une d'elles.

Ce module ne dépend pas de `format` : `format` s'en sert pour contrôler les valeurs
d'une définition, `model` pour enregistrer le modèle.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.model import is_empty, non_finite_numbers
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.schema_guard import guarded_validator
from ossie_studio.tree_guard import is_plain_file, read_plain_text

MODEL_DIR = "definitions/_modele"
MODEL_PATH = f"{MODEL_DIR}/definition.schema.yaml"
# La clé du fichier d'une définition qui range les valeurs des propriétés ajoutées, à
# part des champs fixes : un nom de propriété ne peut jamais écraser `terme` ou `cle`.
# Même nom que la rubrique des valeurs d'un objet de la cartographie.
VALUES_KEY = "proprietes"

PROPERTY_UNKNOWN = "definition_property_unknown"
PROPERTY_REQUIRED = "definition_property_required"
PROPERTY_INVALID = "definition_property_invalid"


class ModelUnreadable(Exception):
    """Le fichier du modèle ne se lit pas (YAML invalide, pas un objet)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def read_model(root: Path) -> dict[str, Any] | None:
    """Le modèle des définitions tel qu'écrit (None : aucun). Un lien symbolique n'est
    pas suivi (règle de `tree_guard`, comme pour les définitions). Illisible :
    `ModelUnreadable`."""
    target = root / MODEL_PATH
    if not is_plain_file(root, target):
        return None
    try:
        data = load_schema(read_plain_text(root, target))
    except (SchemaReadError, OSError, UnicodeDecodeError) as exc:
        raise ModelUnreadable(str(exc)) from None
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ModelUnreadable("objet attendu")
    return data


def model_properties(model: Mapping[str, Any] | None) -> dict[str, Any]:
    props = (model or {}).get("properties")
    return dict(props) if isinstance(props, dict) else {}


def model_required(model: Mapping[str, Any] | None) -> list[str]:
    required = (model or {}).get("required")
    return [str(r) for r in required] if isinstance(required, list) else []


def values_schema(model: Mapping[str, Any] | None) -> dict[str, Any]:
    """Le schéma des valeurs d'une définition : les propriétés du modèle, rien d'autre."""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": model_properties(model),
        "additionalProperties": False,
    }
    required = model_required(model)
    if required:
        schema["required"] = required
    return schema


def cleaned_values(values: Mapping[str, Any]) -> dict[str, Any]:
    """Les valeurs écrites : une valeur vide n'est pas gardée (comme sur un objet de la
    cartographie), et une définition sans valeur garde ses octets d'avant le ticket."""
    return {str(k): v for k, v in values.items() if not is_empty(v)}


@dataclass(frozen=True)
class ValueProblem:
    """Une valeur qui ne suit pas le modèle : le code, la propriété et le détail (en
    anglais, celui du validateur, comme pour les objets de la cartographie)."""

    code: str
    property: str
    detail: str = ""


_REQUIRED_NAME = re.compile(r"'([^']+)'")


def value_problems(
    model: Mapping[str, Any] | None, values: Mapping[str, Any]
) -> list[ValueProblem]:
    """Ce qui ne va pas dans les valeurs d'une définition au vu du modèle : propriété
    inconnue, propriété obligatoire absente, valeur non conforme ; dans l'ordre des
    chemins. Même lecture que les propriétés d'un objet (`cartographie.model.check_object`) :
    NaN et ±Infinity sont refusés, ils ne s'écrivent pas en JSON."""
    present = cleaned_values(values)
    # Le cas courant (aucune valeur, rien d'obligatoire) ne construit pas de validateur :
    # la lecture du glossaire passe ici pour chaque définition (ticket c56a976a : un
    # glossaire de 1 000 termes se relit à chaque requête).
    if not present and not model_required(model):
        return []
    not_finite = non_finite_numbers(present)
    out = [
        ValueProblem(PROPERTY_INVALID, where, f"{value} is not a finite number")
        for where, value in not_finite.items()
    ]
    # Sans récupération de référence, `pattern` par RE2, mots-clés hors liste sans effet
    # (faille H5) : le modèle vient du brouillon, donc de Git.
    validator = guarded_validator(values_schema(model))
    for error in sorted(validator.iter_errors(present), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in error.absolute_path)
        if error.validator == "additionalProperties":
            known = set(error.schema.get("properties", {}))
            out.extend(ValueProblem(PROPERTY_UNKNOWN, n) for n in sorted(set(present) - known))
        elif error.validator == "required":
            missing = _REQUIRED_NAME.findall(error.message)
            out.append(ValueProblem(PROPERTY_REQUIRED, missing[0] if missing else ""))
        elif where not in not_finite:
            out.append(ValueProblem(PROPERTY_INVALID, where, error.message))
    return out
