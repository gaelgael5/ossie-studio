"""Catalogue des fonctions JSLT, pour l'auto-complétion de l'éditeur de template
(repris de Miles, `portail/backend/src/miles/transform/api_editor.py`).

Le composant `<jslt-editor>` va chercher ce catalogue à l'URL qu'on lui donne. Il vient
d'`urban-json` lui-même : les fonctions proposées à la saisie sont celles que la
transformation saura exécuter.
"""

from __future__ import annotations

from typing import Annotated, Any

import urban_json_editor
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ossie_studio.api.common import CurrentUser, require_capability_anywhere
from ossie_studio.cartographie.key_rules import key_registry
from ossie_studio.errors import ApiError
from ossie_studio.imports.jslt_engine import function_registry
from ossie_studio.models import User
from ossie_studio.property_conditions import conditions_payload, try_condition

# Assets du composant. Sous /api : seul préfixe relayé par le nginx du front.
JSLT_EDITOR_PATH = "/api/jslt-editor"

# Bornes des deux routes d'évaluation (ticket f285aac7). Une vraie grille compte quelques
# dizaines de propriétés, et son objet quelques milliers de caractères : ces bornes ne la
# gênent pas.
MAX_CONDITIONS = 200
# Taille de l'objet : un par valeur, plus les caractères de ses textes et de ses clés.
MAX_OBJECT_SIZE = 262_144

router = APIRouter()

# Décision de Gael (ticket f285aac7) : les deux routes d'évaluation exigent une capacité de
# lecture, celle des écrans qui s'en servent (Inspecteur et grilles de la cartographie et
# des référentiels). Tenue globalement OU sur au moins un espace (comme le ticket
# aa688624) : les routes n'ont pas d'espace dans leur chemin, et une personne qui ne lit la
# cartographie que par l'équipe d'un espace doit pouvoir tester ses conditions.
ConditionReader = Annotated[
    User, Depends(require_capability_anywhere("cartographie:read", "referentiels:read"))
]


def _check_object(objet: dict[str, Any]) -> None:
    """Refus nommé (413) d'un objet trop gros pour une grille ; le compte s'arrête dès la
    borne passée."""
    size, stack = 0, [objet]
    while stack:
        item: Any = stack.pop()
        size += 1
        if isinstance(item, str):
            size += len(item)
        elif isinstance(item, dict):
            size += sum(len(str(key)) for key in item)
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        if size > MAX_OBJECT_SIZE:
            raise ApiError("invalid_request", status_code=413, fields=["objet_too_large"])


@router.get("/api/jslt-functions")
def jslt_functions(_: CurrentUser) -> dict[str, list[dict[str, Any]]]:
    """Les fonctions proposées à la saisie : exactement celles qu'accepte le moteur des
    imports (registre isolé : cœur seulement, sans plugin ni fonction écartée), pas tout
    le registre global d'urban-json."""
    return {"functions": urban_json_editor.catalog(function_registry())}


@router.get("/api/jslt-functions/identifiants")
def key_rule_functions(_: CurrentUser) -> dict[str, list[dict[str, Any]]]:
    """Les fonctions d'une règle d'identifiant généré (ticket 7734ac1c) : celles des
    imports, plus `sequence`, `object` et `type` (`key_rules`)."""
    return {"functions": urban_json_editor.catalog(key_registry())}


class ConditionTest(BaseModel):
    expression: str
    # L'objet tel que le montre la grille : propriétés à la racine, et pour la
    # cartographie `cle`, `nom`, `documentation`.
    objet: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/jslt-condition")
def test_condition(body: ConditionTest, _: ConditionReader) -> dict[str, Any]:
    """« Tester sur » d'une condition d'affichage (ticket 10b654fa) : « affichée »,
    « cachée », ou l'erreur du moteur (compilation comprise, expression trop longue ou
    trop coûteuse) — jamais un refus HTTP pour l'expression : l'Inspecteur montre le
    message sur place. Seul un objet trop gros est refusé (413). Aucune lecture ni
    écriture du dépôt. Évaluée dans un processus d'évaluation (ticket f285aac7) : un
    dépassement (délai, mémoire) est le message de la condition. Route `def` exprès :
    l'attente du processus se fait dans un fil, jamais dans la boucle du serveur."""
    _check_object(body.objet)
    shown, error = try_condition(body.expression, body.objet)
    return {"affichee": shown, "erreur": error}


class ConditionsEvaluation(BaseModel):
    # Propriété → expression : les conditions du schéma, telles que la grille les a
    # reçues avec lui.
    conditions: dict[str, str] = Field(default_factory=dict)
    objet: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/jslt-conditions")
def evaluate_conditions(body: ConditionsEvaluation, _: ConditionReader) -> dict[str, Any]:
    """L'évaluation en direct d'une grille en édition (ticket b808461a) : les propriétés
    cachées par leur condition pour l'objet en cours de saisie, et les conditions en
    erreur (la propriété reste affichée). Le moteur JSLT étant en Python, la grille
    l'appelle à chaque pause de frappe ; aucune lecture ni écriture du dépôt. Trop de
    conditions ou un objet trop gros : refus nommé (413), rien n'est évalué."""
    if len(body.conditions) > MAX_CONDITIONS:
        raise ApiError("invalid_request", status_code=413, fields=["conditions_too_many"])
    _check_object(body.objet)
    settings = {name: {"condition": source} for name, source in body.conditions.items()}
    return conditions_payload(settings, body.objet)
