"""Catalogue des fonctions JSLT, pour l'auto-complétion de l'éditeur de template
(repris de Miles, `portail/backend/src/miles/transform/api_editor.py`).

Le composant `<jslt-editor>` va chercher ce catalogue à l'URL qu'on lui donne. Il vient
d'`urban-json` lui-même : les fonctions proposées à la saisie sont celles que la
transformation saura exécuter.
"""

from __future__ import annotations

from typing import Any

import urban_json_editor
from fastapi import APIRouter
from pydantic import BaseModel, Field

from ossie_studio.api.common import CurrentUser
from ossie_studio.imports.jslt_engine import function_registry
from ossie_studio.property_conditions import (
    ConditionError,
    conditions_payload,
    evaluate_condition,
)

# Assets du composant. Sous /api : seul préfixe relayé par le nginx du front.
JSLT_EDITOR_PATH = "/api/jslt-editor"

router = APIRouter()


@router.get("/api/jslt-functions")
def jslt_functions(_: CurrentUser) -> dict[str, list[dict[str, Any]]]:
    """Les fonctions proposées à la saisie : exactement celles qu'accepte le moteur des
    imports (registre isolé : cœur seulement, sans plugin ni fonction écartée), pas tout
    le registre global d'urban-json."""
    return {"functions": urban_json_editor.catalog(function_registry())}


class ConditionTest(BaseModel):
    expression: str
    # L'objet tel que le montre la grille : propriétés à la racine, et pour la
    # cartographie `cle`, `nom`, `documentation`.
    objet: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/jslt-condition")
def test_condition(body: ConditionTest, _: CurrentUser) -> dict[str, Any]:
    """« Tester sur » d'une condition d'affichage (ticket 10b654fa) : « affichée »,
    « cachée », ou l'erreur du moteur (compilation comprise) — jamais un refus HTTP :
    l'Inspecteur montre le message sur place. Aucune lecture ni écriture du dépôt."""
    try:
        return {"affichee": evaluate_condition(body.expression, body.objet), "erreur": None}
    except ConditionError as exc:
        return {"affichee": None, "erreur": exc.message}


class ConditionsEvaluation(BaseModel):
    # Propriété → expression : les conditions du schéma, telles que la grille les a
    # reçues avec lui.
    conditions: dict[str, str] = Field(default_factory=dict)
    objet: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/jslt-conditions")
def evaluate_conditions(body: ConditionsEvaluation, _: CurrentUser) -> dict[str, Any]:
    """L'évaluation en direct d'une grille en édition (ticket b808461a) : les propriétés
    cachées par leur condition pour l'objet en cours de saisie, et les conditions en
    erreur (la propriété reste affichée). Le moteur JSLT étant en Python, la grille
    l'appelle à chaque pause de frappe ; aucune lecture ni écriture du dépôt."""
    settings = {name: {"condition": source} for name, source in body.conditions.items()}
    return conditions_payload(settings, body.objet)
