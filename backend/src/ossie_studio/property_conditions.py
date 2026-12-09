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

from collections.abc import Callable, Collection, Mapping
from functools import lru_cache
from time import monotonic
from typing import Any

from ossie_studio.cartographie.computed import BASE_FIELDS, template_problem
from ossie_studio.condition_guards import MAX_TEXT, guarded_registry
from ossie_studio.errors import ApiError
from ossie_studio.imports.jslt_engine import (
    EvaluationError,
    Limits,
    Template,
    TemplateSyntaxError,
    UnknownFunctionError,
    UnsupportedConstructError,
    compile_template,
    evaluate,
)
from ossie_studio.jslt_paths import read_properties, renamed_reads

CONDITION_KEY = "condition"
# Même borne que les imports et les champs calculés.
BUDGET = 100_000
# Une condition est une expression d'une ligne. Bornée AVANT de compiler (ticket
# f285aac7) : l'analyseur coûte selon la longueur, et `_compiled` garde 512 expressions.
MAX_CONDITION_LENGTH = 2_000
# Le temps de calcul des conditions d'UN objet (une grille, une ligne d'une liste) : une
# condition légitime prend moins d'une milliseconde.
CONDITIONS_SECONDS = 2.0


def condition_limits(clock: Callable[[], float] = monotonic) -> Limits:
    """Les bornes des conditions d'un objet : un délai commun à toutes, et la taille d'une
    valeur intermédiaire (`jslt_engine.Limits`)."""
    return Limits(deadline=clock() + CONDITIONS_SECONDS, max_value=MAX_TEXT, clock=clock)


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


def too_long(source: str) -> str | None:
    """Le refus d'une expression trop longue pour une condition, None sinon."""
    if len(source) <= MAX_CONDITION_LENGTH:
        return None
    return f"expression trop longue ({len(source)} caractères, maximum {MAX_CONDITION_LENGTH})"


def evaluate_condition(
    source: str, record: Mapping[str, Any], limits: Limits | None = None
) -> bool:
    """La propriété est-elle affichée pour cet objet ? Lève `ConditionError` si
    l'expression est trop longue, ne se compile pas, échoue, dépasse une borne
    (`limits` : celles de l'objet, communes à ses conditions ; absentes, des bornes neuves),
    ou ne rend ni vrai, ni faux, ni rien."""
    reason = too_long(source)
    if reason is not None:
        raise ConditionError(reason)
    try:
        template = _compiled(source)
    except (TemplateSyntaxError, UnknownFunctionError, UnsupportedConstructError):
        raise ConditionError(template_problem(source) or "expression illisible") from None
    try:
        # Règle de sécurité (ticket f285aac7) : une condition s'évalue pour toute personne
        # connectée, dans le processus du serveur. Le registre gardé refuse les appels
        # qui figent le serveur ou épuisent sa mémoire ; les bornes arrêtent le reste.
        # Ne pas revenir à `evaluate(template, record, BUDGET)` : la borne en nœuds ne
        # voit pas le coût d'un nœud.
        result = evaluate(
            template,
            dict(record),
            BUDGET,
            registry=guarded_registry(),
            limits=limits or condition_limits(),
        )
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
    # Un seul délai pour toutes les conditions de l'objet : sinon une grille de deux cents
    # conditions lentes ferait deux cents fois le délai (ticket f285aac7).
    limits = condition_limits()
    for name, entry in settings.items():
        source = condition_of(entry)
        if source is None:
            continue
        try:
            if not evaluate_condition(source, record, limits):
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
        # Trop longue, elle ne s'évaluerait jamais : refusée avant d'être analysée.
        reason = too_long(value) or template_problem(value)
        if reason is not None:
            raise ApiError("property_condition_syntax", property=name, message=reason)


# Une condition reçoit les propriétés à la racine (`record_of`) : `$.statut`.
CONDITION_PREFIXES: tuple[tuple[str, ...], ...] = ((),)


def with_renamed_conditions(
    settings: Mapping[str, Mapping[str, Any]], renames: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """Les réglages où une condition suit le renommage des propriétés qu'elle lit
    (décision de Gael, ticket a8162553 : « les expressions suivent le renommage », comme
    les gabarits de lien). Par l'arbre JSLT, jamais par remplacement de texte : un texte
    entre guillemets ou un nom qui en prolonge un autre ne bougent pas. Une lecture qui
    n'a pas pu être réécrite reste telle quelle : `conditions_reading` la retrouve et
    l'enregistrement est refusé."""
    out = {name: dict(entry) for name, entry in settings.items()}
    if not renames:
        return out
    for entry in out.values():
        source = entry.get(CONDITION_KEY)
        if isinstance(source, str):
            moved, _stuck = renamed_reads(source, CONDITION_PREFIXES, renames)
            if moved != source:
                entry[CONDITION_KEY] = moved
    return out


def conditions_reading(
    settings: Mapping[str, Mapping[str, Any]], names: Collection[str]
) -> list[str]:
    """Les propriétés dont la condition lit l'un de ces noms."""
    return sorted(
        prop
        for prop, source in conditions_of(settings).items()
        if read_properties(source, CONDITION_PREFIXES) & set(names)
    )
