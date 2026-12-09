"""Garde-fous des conditions d'affichage (ticket docflow f285aac7) : une expression envoyée
par toute personne connectée ne fige pas le serveur, n'épuise pas sa mémoire et ne rend
pas d'erreur serveur ; les conditions légitimes donnent les mêmes résultats.

Aucun motif catastrophique n'est lancé ici : il est refusé avant. Les tailles sont
petites exprès : si un garde-fou cédait, le test échouerait en quelques secondes, sans
occuper la machine.
"""

from __future__ import annotations

import re
import time
from re import _constants as sre  # type: ignore[attr-defined]
from typing import Any

import pytest
from urban_json import JsltError

from ossie_studio import condition_guards
from ossie_studio.condition_guards import (
    GUARDS,
    MAX_PATTERN,
    MAX_SUBJECT,
    MAX_TEXT,
    check_pattern,
    guarded_registry,
)
from ossie_studio.errors import ApiError
from ossie_studio.imports.jslt_engine import (
    EvaluationError,
    Limits,
    compile_template,
    evaluate,
    function_registry,
)
from ossie_studio.property_conditions import (
    BUDGET,
    CONDITIONS_SECONDS,
    MAX_CONDITION_LENGTH,
    ConditionError,
    _compiled,
    check_conditions,
    condition_limits,
    conditions_payload,
    evaluate_condition,
)

CATASTROPHIC = 'regexismatch($.s, "(a+)+$")'
# 24 « a » puis « ! » : deux à quatre secondes si le motif était lancé, jamais plus.
VICTIM = {"s": "a" * 24 + "!"}


def _error(source: str, objet: dict[str, Any] | None = None) -> str:
    with pytest.raises(ConditionError) as refused:
        evaluate_condition(source, objet or {})
    return refused.value.message


# --- Cas A : expression régulière à retour arrière catastrophique --------------------------


def test_motif_catastrophique_refuse_avant_d_etre_lance() -> None:
    """Critère 1 : la réponse arrive tout de suite, avec le message de la condition."""
    started = time.perf_counter()
    message = _error(CATASTROPHIC, VICTIM)
    assert time.perf_counter() - started < 0.5
    assert "regexismatch" in message and "motif non admis" in message


@pytest.mark.parametrize(
    "pattern",
    [
        "(a+)+$",
        "(a*)*b",
        "(a|aa)+$",
        "(a|a)*b",
        "(\\\\w+\\\\s?)+$",
        "((ab)+)+c",
        "^(\\\\d+,?)+$",
        "(?:x+x+)+y",
        # Référence à un groupe : le coût n'est pas majoré par le compte des répétitions.
        "(a+)\\\\1",
    ],
)
@pytest.mark.parametrize(
    "call",
    [
        'regexismatch($.s, "{p}")',
        'count(regexmatches($.s, "{p}")) > 0',
        'regexreplace($.s, "{p}", "x") == "x"',
        'count(splitregex($.s, "{p}")) > 0',
        'schemaisvalid($.s, {{"type": "string", "pattern": "{p}"}})',
        'count(schemaerrors($, {{"properties": {{"s": {{"pattern": "{p}"}}}}}})) > 0',
    ],
)
def test_motifs_a_repetition_imbriquee_refuses_par_toutes_les_portes(
    call: str, pattern: str
) -> None:
    """Les quatre fonctions d'expressions régulières, et le `pattern` d'un schéma."""
    started = time.perf_counter()
    assert "motif non admis" in _error(call.format(p=pattern), VICTIM)
    assert time.perf_counter() - started < 0.5


def test_motif_trop_couteux_trop_long_ou_texte_trop_long() -> None:
    # Trois répétitions qui se recouvrent sur 300 caractères : polynomial, mais trop cher.
    assert "trop coûteux" in _error('regexismatch($.s, "a*a*a*b")', {"s": "a" * 300})
    long_pattern = "a" * (MAX_PATTERN + 1)
    assert "motif trop long" in _error(f'regexismatch($.s, "{long_pattern}")', {"s": "a"})
    assert "texte trop long" in _error('regexismatch($.s, "a")', {"s": "a" * (MAX_SUBJECT + 1)})
    # Un motif illisible garde l'erreur du moteur.
    assert "motif regex invalide" in _error('regexismatch($.s, "(a")', {"s": "a"})


@pytest.mark.parametrize(
    ("source", "objet", "shown"),
    [
        ('regexismatch($.code, "^[A-Z]{3}-\\\\d+$")', {"code": "APP-042"}, True),
        ('regexismatch($.code, "^[A-Z]{3}-\\\\d+$")', {"code": "app-042"}, False),
        ('regexismatch($.statut, "^(obsolete|retire)$")', {"statut": "retire"}, True),
        ('regexismatch($.statut, "obso")', {"statut": "bientot obsolete"}, True),
        (
            'regexismatch($.mail, "^[\\\\w.+-]+@[\\\\w-]+\\\\.[\\\\w.]+$")',
            {"mail": "ana@example.org"},
            True,
        ),
        ('regexismatch($.n, "^\\\\d{4}$")', {"n": 2026}, True),
        ('regexismatch($.absent, "a")', {}, False),
        ('regexreplace($.code, "-\\\\d+$", "") == "APP"', {"code": "APP-042"}, True),
        ('count(regexmatches($.t, "\\\\d+")) == 3', {"t": "1 et 22 et 333"}, True),
        ('count(splitregex($.t, "\\\\s*;\\\\s*")) == 3', {"t": "a ; b;c"}, True),
        ('schemaisvalid($.code, {"type": "string", "pattern": "^APP-"})', {"code": "APP-1"}, True),
        ('regexismatch($.t, "(?i)^(?:ab){2}c?")', {"t": "ABabz"}, True),
        ('regexismatch($.t, "(?<=a)b(?=c)")', {"t": "abc"}, True),
    ],
)
def test_expressions_regulieres_simples_inchangees(
    source: str, objet: dict[str, Any], shown: bool
) -> None:
    """Critère 5 : les motifs simples donnent le résultat du moteur sans garde-fou."""
    assert evaluate_condition(source, objet) is shown
    unguarded = evaluate(compile_template(source), objet, BUDGET)
    assert (unguarded is True) is shown


def test_cout_majore_par_les_repetitions_et_l_ancre() -> None:
    """Le majorant : une position de départ si le motif est ancré, le produit des choix
    des répétitions ; il laisse passer un long texte pour un motif à une répétition."""
    check_pattern("regexismatch", "^[a-z]+$", MAX_SUBJECT)
    check_pattern("regexismatch", "\\d+", 3000)
    with pytest.raises(JsltError, match="trop coûteux"):
        check_pattern("regexismatch", "\\d+", MAX_SUBJECT)
    with pytest.raises(JsltError, match="trop coûteux"):
        check_pattern("regexismatch", "(?m)^a*a*b", 1000)
    check_pattern("regexismatch", "^a*a*b", 1000)


def test_elements_de_re_tous_reconnus_ou_refuses() -> None:
    """La lecture du motif dépend d'un module interne à CPython : un élément que ce module
    produirait et que le garde-fou ne connaît pas doit être refusé, jamais accepté."""

    class Unknown:
        def __repr__(self) -> str:
            return "NOUVEAU"

    with pytest.raises(condition_guards._Refused, match="non reconnu"):
        condition_guards._readings([(Unknown(), None)], 10)
    assert condition_guards._single_reading([(Unknown(), None)]) is False
    # Les éléments connus de la version qui tourne existent bien sous ces noms.
    for name in ("MAX_REPEAT", "MIN_REPEAT", "BRANCH", "SUBPATTERN", "GROUPREF", "ASSERT"):
        assert hasattr(sre, name)
    assert re.compile("a").pattern == "a"


# --- Cas B : mémoire --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        'stringlength(repeat("a", 4000000000)) > 0',
        'stringlength(repeat(repeat("a", 1000), 1001)) > 0',
        'stringlength(padleft("a", 4000000000, "x")) > 0',
        'stringlength(padright("a", 4000000000)) > 0',
        'stringlength(replace(repeat("a", 3000), "a", repeat("b", 3000))) > 0',
        'stringlength(regexreplace(repeat("a", 3000), "a", repeat("b", 3000))) > 0',
    ],
)
def test_texte_produit_trop_grand_refuse_sans_l_allouer(source: str) -> None:
    """Critère 2 : refus avec le message de la condition, sans allocation."""
    started = time.perf_counter()
    assert "résultat trop grand" in _error(source)
    assert time.perf_counter() - started < 0.5


def test_valeur_qui_double_arretee_des_la_borne() -> None:
    """Hors de toute fonction gardée : `reduce` double un texte à chaque tour ; quarante
    tours feraient mille milliards de caractères."""
    started = time.perf_counter()
    message = _error('stringlength(reduce(range(0, 40), $.acc + $.acc, "aaaaaaaaaa")) > 0')
    assert "valeur trop grande" in message and str(MAX_TEXT) in message
    assert time.perf_counter() - started < 2


def test_distance_trop_longue_refusee_petite_inchangee() -> None:
    big = 'levenshtein(repeat("a", 2000), repeat("b", 2000)) > 0'
    assert "résultat trop grand" in _error(big)
    assert "résultat trop grand" in _error(big.replace("levenshtein", "similarity"))
    assert evaluate_condition('levenshtein($.a, "chien") == 3', {"a": "chat"}) is True
    assert evaluate_condition('similarity($.a, "chat") == 1', {"a": "chat"}) is True


def test_textes_produits_ordinaires_inchanges() -> None:
    assert evaluate_condition('repeat($.a, 3) == "ababab"', {"a": "ab"}) is True
    assert evaluate_condition('padleft($.a, 5, "0") == "00042"', {"a": "42"}) is True
    assert evaluate_condition('padright($.a, 4) == "42  "', {"a": "42"}) is True
    assert evaluate_condition('replace($.a, "-", "") == "APP042"', {"a": "APP-042"}) is True
    assert "nombre trop grand" in _error('repeat("a", 1e999) == ""')


# --- Cas C : imbrication ---------------------------------------------------------------------


def test_imbrication_profonde_message_de_condition_jamais_d_erreur_serveur() -> None:
    """Critère 3 : sous la longueur admise, des centaines de parenthèses épuisent la pile de
    l'analyseur ; c'est un message de condition, pas une `RecursionError`."""
    nested = "(" * 900 + "true" + ")" * 900
    assert len(nested) <= MAX_CONDITION_LENGTH
    assert _error(nested) == "expression trop imbriquée"
    payload = conditions_payload({"p": {"condition": nested}, "q": {"condition": "true"}}, {})
    assert payload == {"cachees": [], "erreurs": {"p": "expression trop imbriquée"}}


# --- Cas D : longueur, délai -----------------------------------------------------------------


def test_expression_trop_longue_refusee_avant_de_compiler() -> None:
    before = _compiled.cache_info().currsize
    source = "true or " * 400 + "true"
    assert len(source) > MAX_CONDITION_LENGTH
    assert "expression trop longue" in _error(source)
    assert _compiled.cache_info().currsize == before
    with pytest.raises(ApiError) as refused:
        check_conditions({"p": {"condition": source}}, [])
    assert refused.value.code == "property_condition_syntax"
    assert "expression trop longue" in str(refused.value.args_dict["message"])


def test_delai_commun_aux_conditions_d_un_objet() -> None:
    """Le délai court depuis la première condition : passé ce délai, les suivantes ne sont
    plus évaluées. Horloge remplacée : aucune attente."""
    now = [100.0]
    limits = condition_limits(clock=lambda: now[0])
    assert limits.deadline == 100.0 + CONDITIONS_SECONDS
    assert evaluate_condition("$.a == 1", {"a": 1}, limits) is True
    now[0] += CONDITIONS_SECONDS + 0.1
    with pytest.raises(ConditionError, match="délai de calcul dépassé"):
        evaluate_condition("$.a == 1", {"a": 1}, limits)


def test_bornes_du_moteur_absentes_sans_limites() -> None:
    """Critère 6 : les imports et les champs calculés gardent le registre et la borne de
    toujours (pas de garde-fou, pas de régression)."""
    template = compile_template('stringlength(repeat("a", 2000000))')
    assert evaluate(template, {}, 1000) == 2_000_000
    assert evaluate(compile_template('regexismatch($.s, "(a+)+$")'), {"s": "aaa"}, 1000) is True
    with pytest.raises(EvaluationError, match="evaluation") as stopped:
        evaluate(template, {}, 1000, limits=Limits(deadline=1.0, max_value=10, clock=lambda: 0.0))
    assert stopped.value.message == "valeur trop grande (2000000, maximum 10)"


def test_registre_garde_memes_fonctions_que_le_moteur() -> None:
    """Ce que le registre du moteur compile s'évalue dans le registre gardé : mêmes noms,
    mêmes descriptions ; seules les fonctions gardées changent."""
    engine, guarded = function_registry(), guarded_registry()
    assert sorted(guarded.names()) == sorted(engine.names())
    for name in engine.names():
        ours, theirs = guarded.describe(name), engine.describe(name)
        assert ours is not None and theirs is not None
        assert (ours.description, ours.lazy_args, ours.path_args) == (
            theirs.description,
            theirs.lazy_args,
            theirs.path_args,
        )
        assert (ours.function is theirs.function) is (name.lower() not in GUARDS)
