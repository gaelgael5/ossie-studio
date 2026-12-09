"""Effet d'un nouveau modèle sur les valeurs existantes d'un référentiel.

À l'enregistrement d'un modèle, une propriété **renommée** garde sa donnée sous
son nouveau nom dans chaque valeur, puis les propriétés **retirées** du modèle sont
retirées des valeurs (à toute profondeur, objets et tableaux d'objets compris) ;
les valeurs obtenues doivent ensuite être valides pour le nouveau modèle (types,
propriétés requises, clé unique), sinon l'enregistrement est refusé.

L'aperçu (`preview`) dit tout cela **avant** d'enregistrer : combien de valeurs
restent valides, quelles propriétés sont renommées, combien de valeurs perdent
chaque propriété retirée, les problèmes et les clés en double.
"""

from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.referentiels.errors import Problem
from ossie_studio.referentiels.model import SEPARATOR, check_model, model_key
from ossie_studio.referentiels.values import check_values, key_label
from ossie_studio.schema_extend import property_renames

PREVIEW_PROBLEMS_MAX = 50


# --- Propriétés renommées (ticket a5d937cd) ------------------------------------------------
# Un renommage est un changement de nom, pas un retrait suivi d'un ajout : le serveur le
# reconnaît déjà pour les réglages d'affichage (`repo.model_settings_after`), les valeurs
# suivent par la MÊME règle, `schema_extend.property_renames` (même position, même
# définition). Hypothèse retenue pour la question posée à Gael dans le ticket (réponse
# attendue : oui) : les valeurs suivent, comme les objets d'un type de cartographie
# (`cartographie/space.py`, `save_type`). On ne devine jamais un renommage par
# ressemblance : une suppression voulue garderait des données. Premier niveau seulement,
# comme la règle ; les propriétés imbriquées et les imports déclarés du référentiel ne
# suivent pas (latitude du ticket : à demander à Gael).


def _properties(model: Any) -> dict[str, Any]:
    props = model.get("properties") if isinstance(model, dict) else None
    return props if isinstance(props, dict) else {}


def model_renames(before: Any, after: Any) -> dict[str, str]:
    """Les propriétés de premier niveau renommées entre deux modèles (ancien nom →
    nouveau nom) ; {} sans modèle d'avant."""
    return property_renames(_properties(before), _properties(after))


def _renamed(value: Any, renames: Mapping[str, str]) -> Any:
    """La valeur avec ses propriétés renommées, chacune à sa place."""
    if not renames or not isinstance(value, dict):
        return value
    # Le nouveau nom n'était pas une propriété du modèle d'avant (règle du renommage) :
    # ce qu'une valeur portait déjà sous ce nom n'était pas une donnée du référentiel,
    # elle cède la place à la propriété renommée au lieu de l'écraser.
    targets = set(renames.values())
    return {
        renames.get(name, name): sub
        for name, sub in value.items()
        if name in renames or name not in targets
    }


def _strip(schema: Any, value: Any, path: str, removed: Counter[str]) -> Any:
    """La valeur sans les propriétés que le schéma ne déclare plus."""
    if not isinstance(schema, dict):
        return value
    kind = schema.get("type")
    if kind == "object" and isinstance(value, dict):
        raw = schema.get("properties")
        props: dict[str, Any] = raw if isinstance(raw, dict) else {}
        out: dict[str, Any] = {}
        for name, sub in value.items():
            where = f"{path}{SEPARATOR}{name}" if path else name
            if name not in props:
                removed[where] += 1
                continue
            out[name] = _strip(props[name], sub, where, removed)
        return out
    if kind == "array" and isinstance(value, list):
        return [_strip(schema.get("items"), item, f"{path}[]", removed) for item in value]
    return value


def adapt_values(
    model: dict[str, Any], values: list[Any], before: Mapping[str, Any] | None = None
) -> tuple[list[Any], dict[str, int]]:
    """Les valeurs sans les propriétés retirées du modèle, et pour chaque
    propriété retirée le nombre de valeurs qui la portaient. `before` : le modèle
    sous lequel les valeurs ont été saisies ; une propriété renommée entre `before`
    et `model` garde sa donnée sous le nouveau nom au lieu d'être retirée. Sans lui,
    rien ne dit qu'un nom nouveau en remplace un ancien : tout nom absent est retiré."""
    renames = model_renames(before, model)
    adapted: list[Any] = []
    totals: Counter[str] = Counter()
    for value in values:
        removed: Counter[str] = Counter()
        # Renommer AVANT de retirer : sinon l'ancien nom, que le nouveau modèle ne
        # déclare plus, partirait avec sa donnée.
        renamed = _renamed(copy.deepcopy(value), renames)
        adapted.append(_strip(model, renamed, "", removed))
        for where in removed:
            totals[where] += 1
    return adapted, dict(sorted(totals.items()))


@dataclass(frozen=True)
class ModelPreview:
    model_problems: list[Problem]
    values: int
    valid: int
    removed: dict[str, int]
    problems: list[Problem] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    # (ancien nom, nouveau nom, nombre de valeurs qui portent la propriété).
    renamed: list[tuple[str, str, int]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.model_problems and not self.problems

    def payload(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "model_problems": [p.payload() for p in self.model_problems],
            "values": self.values,
            "valid": self.valid,
            "removed": [{"property": k, "values": n} for k, n in self.removed.items()],
            # Ticket a5d937cd : une propriété renommée n'est plus dans `removed` (qui
            # garde son sens : des valeurs perdues) ; elle est annoncée ici.
            "renamed": [{"from": o, "to": n, "values": c} for o, n, c in self.renamed],
            "problems": [p.payload() for p in self.problems[:PREVIEW_PROBLEMS_MAX]],
            "problem_count": len(self.problems),
            "duplicates": self.duplicates,
        }


def preview(model: Any, values: list[Any], before: Mapping[str, Any] | None = None) -> ModelPreview:
    """Ce que deviendraient les valeurs avec ce modèle. `before` : le modèle actuel
    du référentiel, pour reconnaître les propriétés renommées comme le fera
    l'enregistrement (`adapt_values`)."""
    model_problems = check_model(model)
    if model_problems:
        return ModelPreview(model_problems, len(values), 0, {})
    assert isinstance(model, dict)
    adapted, removed = adapt_values(model, values, before)
    problems = check_values(model, adapted)
    # Une valeur est touchée si un problème la désigne (par sa clé ou son rang).
    touched = {p.path.split(SEPARATOR)[0] for p in problems}
    key = model_key(model)
    valid = sum(1 for i, v in enumerate(adapted) if key_label(v, key, i) not in touched)
    duplicates = sorted({p.detail for p in problems if p.code == "key_duplicate"})
    renamed = [
        (old, new, sum(1 for v in values if isinstance(v, dict) and old in v))
        for old, new in model_renames(before, model).items()
    ]
    return ModelPreview([], len(values), valid, removed, problems, duplicates, renamed)
