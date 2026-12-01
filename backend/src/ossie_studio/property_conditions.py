"""Affichage conditionnel d'une propriété (epic « Property grid - Affichage conditionnel
d'une propriété », tickets 10b654fa et b808461a).

Gael (01/12/2026) : un champ n'apparaît que si l'objet remplit une condition, écrite en
**expression JSLT qui a accès à tout l'objet** ; stockée dans le fichier d'extension du
schéma (affichage seulement, pas les `if/then` du JSON Schema), clé
`proprietes.<propriété>.condition` :

    proprietes:
      date_decommissionnement:
        condition: '$.statut == "obsolete"'

L'expression reçoit l'objet tel que le montre une property grid : ses propriétés à la
racine (`$.statut`), et pour un objet de la cartographie sa clé, son nom et sa
documentation (`$.cle`, `$.nom`, `$.documentation`) — la même entrée que les liens par
gabarit (ticket 04b3b489), pour tous les schémas. Résultat `true` : affichée ; `false`,
`null` ou absent : cachée ; toute autre valeur est une erreur (la propriété reste alors
affichée, avec un avertissement, côté grille).

Un champ caché garde sa valeur dans l'objet, intacte. Refus nommés à l'enregistrement,
avant toute écriture : expression qui ne se compile pas (avec le message du moteur),
condition sur une propriété obligatoire (même règle que `property_hidden_required`).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from functools import lru_cache
from typing import Any

from ossie_studio.cartographie.computed import BASE_FIELDS, template_problem
from ossie_studio.errors import ApiError
from ossie_studio.imports.jslt_engine import (
    EvaluationError,
    Template,
    TemplateSyntaxError,
    UnknownFunctionError,
    UnsupportedConstructError,
    compile_template,
    evaluate,
)

CONDITION_KEY = "condition"
# Même borne que les imports et les champs calculés.
BUDGET = 100_000


class ConditionError(Exception):
    """L'expression ne s'évalue pas sur cet objet : le message du moteur."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@lru_cache(maxsize=512)
def _compiled(source: str) -> Template:
    """L'expression compilée, gardée : une liste de valeurs évalue la même condition
    sur chaque ligne."""
    return compile_template(source)


def condition_of(entry: Mapping[str, Any] | None) -> str | None:
    """L'expression d'une entrée de réglages ; None : toujours affichée."""
    value = entry.get(CONDITION_KEY) if entry else None
    return value if isinstance(value, str) and value.strip() else None


def record_of(
    properties: Mapping[str, Any], base: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """L'entrée d'une condition : les propriétés à la racine, et les champs de base d'un
    objet de la cartographie (clé, nom, documentation) quand une propriété ne porte
    pas déjà leur nom."""
    record = {k: v for k, v in (base or {}).items() if k in BASE_FIELDS}
    record.update(properties)
    return record


def evaluate_condition(source: str, record: Mapping[str, Any]) -> bool:
    """La propriété est-elle affichée pour cet objet ? Lève `ConditionError` si
    l'expression ne se compile pas, échoue, ou ne rend ni vrai, ni faux, ni rien."""
    try:
        template = _compiled(source)
    except (TemplateSyntaxError, UnknownFunctionError, UnsupportedConstructError):
        raise ConditionError(template_problem(source) or "expression illisible") from None
    try:
        result = evaluate(template, dict(record), BUDGET)
    except EvaluationError as exc:
        raise ConditionError(exc.message or exc.code) from None
    if result is None or result is False:
        return False
    if result is True:
        return True
    raise ConditionError(f"la condition doit rendre vrai ou faux, pas {result!r}")


def hidden_by_conditions(
    settings: Mapping[str, Mapping[str, Any]], record: Mapping[str, Any]
) -> tuple[list[str], dict[str, str]]:
    """Les propriétés cachées par leur condition pour cet objet, et les conditions en
    erreur (propriété → message ; elle reste affichée)."""
    hidden: list[str] = []
    errors: dict[str, str] = {}
    for name, entry in settings.items():
        source = condition_of(entry)
        if source is None:
            continue
        try:
            if not evaluate_condition(source, record):
                hidden.append(name)
        except ConditionError as exc:
            errors[name] = exc.message
    return sorted(hidden), errors


def conditions_of(settings: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    """Les conditions d'un schéma : propriété → expression."""
    return {name: source for name, entry in settings.items() if (source := condition_of(entry))}


def conditions_payload(
    settings: Mapping[str, Mapping[str, Any]], record: Mapping[str, Any]
) -> dict[str, Any]:
    """Ce que reçoit une grille (ticket b808461a) : les propriétés cachées par leur
    condition et les conditions en erreur (affichées, avec leur message)."""
    hidden, errors = hidden_by_conditions(settings, record)
    return {"cachees": hidden, "erreurs": errors}


def check_conditions(
    settings: Mapping[str, Mapping[str, Any]],
    required: Collection[str],
    before_settings: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Refuse une condition mal réglée : pas un texte, expression qui ne se compile pas
    (seulement si elle change), propriété obligatoire."""
    for name, entry in settings.items():
        if CONDITION_KEY not in entry:
            continue
        value = entry[CONDITION_KEY]
        if not isinstance(value, str) or not value.strip():
            raise ApiError("property_condition_syntax", property=name, message="texte attendu")
        if name in required:
            raise ApiError("property_condition_required", property=name)
        if before_settings is not None and condition_of(before_settings.get(name)) == value:
            continue
        reason = template_problem(value)
        if reason is not None:
            raise ApiError("property_condition_syntax", property=name, message=reason)
