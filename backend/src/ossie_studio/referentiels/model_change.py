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
from ossie_studio.referentiels.model import SEPARATOR, check_model_to_write, model_key
from ossie_studio.referentiels.values import check_values, key_label
from ossie_studio.schema_extend import property_renames

PREVIEW_PROBLEMS_MAX = 50


# --- Propriétés renommées (ticket a5d937cd) ------------------------------------------------
# Un renommage est un changement de nom, pas un retrait suivi d'un ajout : le serveur le
# reconnaît déjà pour les réglages d'affichage (`repo.model_settings_after`), les valeurs
# suivent par la MÊME règle, `schema_extend.property_renames` (même position, même
# définition), comme les objets d'un type de cartographie (`cartographie/space.py`,
# `save_type`). On ne devine jamais un renommage par ressemblance : une suppression voulue
# garderait des données.
#
# Gael, 11/12/2026 (ticket fdc18553, « oui aux quatre ») : les propriétés imbriquées
# suivent aussi, par la même règle appliquée à chaque niveau (objet dans un objet, objets
# d'un tableau) ; les imports déclarés du référentiel suivent les renommages de premier
# niveau, les seuls que leurs colonnes visent (`repo.follow_import_renames`) ; l'agent
# suit la même règle que l'écran (`ReferentielModelStore.write`).


def _properties(model: Any) -> dict[str, Any]:
    props = model.get("properties") if isinstance(model, dict) else None
    return props if isinstance(props, dict) else {}


def model_renames(before: Any, after: Any) -> dict[str, str]:
    """Les propriétés de premier niveau renommées entre deux modèles (ancien nom →
    nouveau nom) ; {} sans modèle d'avant."""
    return property_renames(_properties(before), _properties(after))


@dataclass(frozen=True)
class Renames:
    """Les renommages d'un niveau du modèle (ancien nom → nouveau nom) et, sous chaque
    propriété gardée ou renommée (par son nouveau nom), ceux de ses propriétés imbriquées
    — `True` pour les objets d'un tableau."""

    names: dict[str, str] = field(default_factory=dict)
    inner: dict[str, tuple[bool, Renames]] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.names or self.inner)

    def paths(self) -> list[tuple[list[str], list[str]]]:
        """Chaque renommage, de la racine : (chemin d'avant, chemin d'après), chaque
        chemin en noms, `[]` marquant les éléments d'un tableau."""
        out = [([old], [new]) for old, new in self.names.items()]
        back = {new: old for old, new in self.names.items()}
        for name, (array, sub) in self.inner.items():
            mark = ["[]"] if array else []
            for old, new in sub.paths():
                out.append(([back.get(name, name), *mark, *old], [name, *mark, *new]))
        return out


def _nested(schema: Any) -> tuple[bool, dict[str, Any]] | None:
    """Les propriétés imbriquées d'une propriété : celles de son objet (`False`), ou
    celles des objets de son tableau (`True`) ; None pour une propriété simple."""
    if not isinstance(schema, dict):
        return None
    if schema.get("type") == "object":
        return False, _properties(schema)
    items = schema.get("items")
    if schema.get("type") == "array" and isinstance(items, dict) and items.get("type") == "object":
        return True, _properties(items)
    return None


def _renames_between(before: Mapping[str, Any], after: Mapping[str, Any]) -> Renames:
    names = property_renames(before, after)
    back = {new: old for old, new in names.items()}
    inner: dict[str, tuple[bool, Renames]] = {}
    for name, schema in after.items():
        old_nested, new_nested = _nested(before.get(back.get(name, name))), _nested(schema)
        if old_nested is None or new_nested is None or old_nested[0] != new_nested[0]:
            continue
        sub = _renames_between(old_nested[1], new_nested[1])
        if sub:
            inner[name] = (new_nested[0], sub)
    return Renames(names, inner)


def model_rename_tree(before: Any, after: Any) -> Renames:
    """Les propriétés renommées entre deux modèles, à toute profondeur ; vide sans modèle
    d'avant."""
    return _renames_between(_properties(before), _properties(after))


def _renamed(value: Any, renames: Renames) -> Any:
    """La valeur avec ses propriétés renommées, chacune à sa place, à toute profondeur."""
    if not renames:
        return value
    if isinstance(value, list):
        return [_renamed(item, renames) for item in value]
    if not isinstance(value, dict):
        return value
    # Le nouveau nom n'était pas une propriété du modèle d'avant (règle du renommage) :
    # ce qu'une valeur portait déjà sous ce nom n'était pas une donnée du référentiel,
    # elle cède la place à la propriété renommée au lieu de l'écraser.
    targets = set(renames.names.values())
    out = {
        renames.names.get(name, name): sub
        for name, sub in value.items()
        if name in renames.names or name not in targets
    }
    for name, (_array, sub) in renames.inner.items():
        if name in out:
            out[name] = _renamed(out[name], sub)
    return out


def _carries(value: Any, path: list[str]) -> bool:
    """La valeur porte-t-elle la propriété au bout de `path` (au moins une fois) ?"""
    if not path:
        return True
    head, rest = path[0], path[1:]
    if head == "[]":
        return isinstance(value, list) and any(_carries(item, rest) for item in value)
    return isinstance(value, dict) and head in value and _carries(value[head], rest)


def _shown(path: list[str]) -> str:
    """Un chemin tel que l'aperçu l'écrit, comme les propriétés retirées (`_strip`)."""
    shown = ""
    for part in path:
        if part == "[]":
            shown += "[]"
        else:
            shown = f"{shown}{SEPARATOR}{part}" if shown else part
    return shown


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
    renames = model_rename_tree(before, model)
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
    model_problems = check_model_to_write(model)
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
    renamed = renamed_counts(before, model, values)
    return ModelPreview([], len(values), valid, removed, problems, duplicates, renamed)


def renamed_counts(before: Any, after: Any, values: list[Any]) -> list[tuple[str, str, int]]:
    """Chaque propriété renommée, à toute profondeur, chemins tels que l'aperçu les
    écrit : (ancien chemin, nouveau chemin, nombre de valeurs qui la portent)."""
    return [
        (_shown(old), _shown(new), sum(1 for v in values if _carries(v, old)))
        for old, new in model_rename_tree(before, after).paths()
    ]
