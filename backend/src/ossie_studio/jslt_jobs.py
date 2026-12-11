"""Les travaux qu'exécute un processus d'évaluation (`jslt_sandbox`, décision de Gael,
ticket f285aac7).

Fonctions pures : des expressions et des documents en entrée, des valeurs simples en
sortie (tuples, listes, dictionnaires), jamais une exception du moteur — celles-ci sont
rendues comme valeurs et redeviennent, côté serveur, le refus habituel de chaque
appelant (`erreur` d'une condition, `computed_failed`, `template_*` d'un import). Chaque
travail reçoit un LOT (toutes les lignes d'une liste, tous les objets d'un import) : un
aller-retour par lot, pas par ligne.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.cartographie.computed import evaluate_rules
from ossie_studio.cartographie.key_rules import Found, Line, evaluate_lines, evaluate_round
from ossie_studio.imports.jslt_engine import EvaluationError, compile_template, evaluate
from ossie_studio.property_conditions import (
    CONDITION_KEY,
    ConditionError,
    condition_limits,
    evaluate_condition,
    hidden_by_conditions,
)

Outcome = tuple[Any, ...]


def conditions(
    sources: dict[str, str], records: list[dict[str, Any]], seconds: float
) -> list[tuple[list[str], dict[str, str]]]:
    """Pour chaque objet : les propriétés cachées et les conditions en erreur. Un seul
    délai (`seconds`) pour tout le lot : au-delà, les conditions restantes sont en erreur
    « délai de calcul dépassé » au lieu de faire tuer le processus."""
    settings = {name: {CONDITION_KEY: source} for name, source in sources.items()}
    limits = condition_limits(seconds=seconds)
    return [hidden_by_conditions(settings, record, limits) for record in records]


def condition(
    source: str, record: dict[str, Any], seconds: float
) -> tuple[bool | None, str | None]:
    """« Tester sur » : affichée ou cachée, ou le message d'erreur. Une expression vide
    est compilée comme les autres (elle ne serait pas une condition d'un lot)."""
    try:
        return evaluate_condition(source, record, condition_limits(seconds=seconds)), None
    except ConditionError as exc:
        return None, exc.message


def computed(
    items: list[tuple[list[tuple[str, str]], dict[str, Any]]],
) -> list[list[Outcome]]:
    """Pour chaque objet (règles « propriété, template » et entrée du template) : les
    valeurs calculées ou leur erreur (`computed.evaluate_rules`)."""
    return [evaluate_rules(rules, context) for rules, context in items]


def records(source: str, documents: list[Any], budget: int) -> list[Outcome]:
    """Le template d'import appliqué à chaque ligne : `("ok", valeur)` ou
    `("error", code, message, chemin, attendu)`. Le template a été vérifié avant
    l'envoi (`check_template`)."""
    template = compile_template(source)
    out: list[Outcome] = []
    for document in documents:
        try:
            out.append(("ok", evaluate(template, document, budget)))
        except EvaluationError as exc:
            out.append(("error", exc.code, exc.message, exc.path, exc.expected))
    return out


def key_rule(
    source: str,
    record: dict[str, Any],
    type_info: dict[str, Any],
    objects: dict[tuple[str, str | None], Found],
    draws: dict[str, list[int]],
    preview: bool,
) -> Outcome:
    """Un tour d'évaluation d'une règle de clé (epic d7de066e, ticket 02199190) : la clé,
    le refus, ou l'objet ou le numéro que la formule demande (`key_rules.evaluate_round`)."""
    return evaluate_round(source, record, type_info, objects, draws, preview)


def key_records(
    source: str,
    lines: list[Line],
    objects: dict[tuple[str, str | None], Found],
    type_info: dict[str, Any],
    budget: int,
) -> list[Outcome]:
    """Un tour du template d'un import vers un type de la cartographie qui appelle
    `sequence`, `object` ou `type` (ticket b2dbad17) : pour chaque ligne, la valeur, l'erreur
    (forme de `records`), ou l'objet ou le numéro qu'elle demande
    (`key_rules.evaluate_lines`)."""
    return evaluate_lines(source, lines, objects, type_info, budget)
