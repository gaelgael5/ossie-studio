"""Cohérence des contraintes entre référentiels à la publication (ticket 6ee89aff, epic
80ce1589), sur la contrainte `x-referentiel` de `constraints.py` (ticket f3363062).

Gael (11/12/2026) : « ca necessite d'avoir les controles qui vont bien pour la publication
et valider que tout est cohérent. » Décision 1 : une valeur absente du référentiel visé
« Bloquer » — la saisie refuse déjà une valeur nouvelle ; la publication rattrape les
fichiers modifiés à la main et deux brouillons publiés chacun de leur côté. Ici plus de
« déjà là » : toute valeur absente est un problème, rangé bloquant par la règle.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ossie_studio.referentiels.constraints import (
    ABSENT_KEPT,
    TargetIndex,
    split_absent,
    target_problems,
    targets_of,
)
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import SEPARATOR, load_model
from ossie_studio.referentiels.repo import list_referentiels, model_path

Args = dict[str, str]


def _shown_value(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def model_publication_problems(
    name: str, model: dict[str, Any], index: TargetIndex
) -> list[tuple[str, Args]]:
    """(code, arguments) de chaque champ du modèle dont le référentiel visé est absent,
    illisible, à clé composée ou d'un autre type : bloquant sur le modèle (critère 5),
    la même règle que l'enregistrement d'un modèle, pour un fichier venu de Git."""
    title = str(model.get("title") or name)
    out = []
    for p, target in target_problems(index, model):
        args = {"referentiel": title, "where": p.path, "target": target.name}
        if p.code == "constraint_type_mismatch":
            args["kind"] = target.kind or ""
        out.append((p.code, args))
    return out


def values_publication_problems(
    name: str, model: dict[str, Any], values: list[Any], index: TargetIndex
) -> list[tuple[str, Args]]:
    """(code, arguments) de chaque valeur absente de son référentiel visé, nouvelle ou non
    (`before` vide). Le problème nomme la valeur, le chemin complet, référentiel compris
    (« Clients > C01 > Subscriptions[2] > Plan », écrit avec `SEPARATOR`) et le référentiel visé.
    Un référentiel visé qui ne peut pas l'être ne fait rien signaler ici : le modèle l'est."""
    title = str(model.get("title") or name)
    absent, _none = split_absent(model, values, [], index)
    return [
        (
            ABSENT_KEPT,
            {
                "where": f"{title}{SEPARATOR}{o.label}{SEPARATOR}{o.field}",
                "value": _shown_value(o.value),
                "target": index.get(o.target).title,
            },
        )
        for o in absent
    ]


def referentiels_targeting(root: Path, name: str) -> list[str]:
    """Les titres des autres référentiels dont un champ vise `name`, triés. Décision 3 du
    ticket 6ee89aff, confirmée par Gael (« oui sur tes choix ») : supprimer un référentiel
    visé est refusé tant que la contrainte existe, le même choix que pour un type de la
    cartographie (ticket e2518639). Le référentiel lui-même n'y est pas : une hiérarchie
    (« parent ») ne l'empêcherait jamais d'être supprimé. Seuls les modèles sont lus ; un
    modèle illisible est passé (il est déjà signalé à la publication)."""
    out = []
    for other in list_referentiels(root):
        if other == name:
            continue
        try:
            model = load_model((root / model_path(other)).read_text(encoding="utf-8"))
        except (ReferentielError, OSError, UnicodeDecodeError):
            continue
        if isinstance(model, dict) and name in targets_of(model):
            out.append(str(model.get("title") or other))
    return sorted(out, key=str.casefold)
