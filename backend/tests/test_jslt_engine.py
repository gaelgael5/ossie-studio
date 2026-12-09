"""Moteur JSLT des imports de référentiels : le registre isolé garde tout ce que le
moteur d'urban-json sait d'une fonction du cœur (montée 0.2.1 → 0.8.0)."""

from __future__ import annotations

import pytest
from urban_json import default_registry

from ossie_studio.cartographie.computed import template_problem
from ossie_studio.imports.jslt_engine import (
    _CORE_MODULE,
    TemplateSyntaxError,
    UnknownFunctionError,
    compile_template,
    derived_registry,
    evaluate,
    function_registry,
)


def test_imbrication_profonde_refus_nomme_pas_une_erreur_de_pile() -> None:
    """Ticket f285aac7 : des milliers de parenthèses épuisent la pile de l'analyseur ; les
    imports et les champs calculés reçoivent un refus de syntaxe, pas une `RecursionError`
    (qui devenait une erreur serveur)."""
    deep = "(" * 3000 + "true" + ")" * 3000
    with pytest.raises(TemplateSyntaxError, match="trop imbriquée"):
        compile_template(deep)
    assert template_problem(deep) == "expression trop imbriquée"


def test_registre_derive_refuse_un_nom_absent() -> None:
    """Un garde-fou posé sur une fonction que le moteur n'a plus ne passe pas en silence."""
    with pytest.raises(LookupError, match="inexistante"):
        derived_registry({"inexistante": lambda function: function})


DOC = {
    "actif": True,
    "lignes": [{"nom": "a", "ok": True, "n": 2}, {"nom": "b", "ok": False, "n": 3}],
}


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('{"r": ifelse($.actif, "oui", "non")}', {"r": "oui"}),
        ('{"r": map($.lignes, $.nom)}', {"r": ["a", "b"]}),
        ('{"r": filter($.lignes, $.ok)}', {"r": [{"nom": "a", "ok": True, "n": 2}]}),
        ('{"r": find($.lignes, $.ok)}', {"r": {"nom": "a", "ok": True, "n": 2}}),
    ],
)
def test_fonctions_a_arguments_paresseux(source: str, expected: object) -> None:
    """`ifelse`, `map`, `filter`… reçoivent leurs arguments non évalués : recopiées
    sans `lazy_args`, elles échouaient dans ce moteur (« 'str' object is not callable »)."""
    assert evaluate(compile_template(source), DOC, 10_000) == expected


def test_registre_isole_fidele_au_coeur() -> None:
    """Chaque fonction du cœur garde ses arguments de chemin, ses arguments paresseux et
    sa page de référence ; aucune fonction de plugin n'entre."""
    registry = function_registry()
    for name in registry.names():
        ours = registry.describe(name)
        theirs = default_registry.describe(name)
        assert ours is not None
        if theirs is None or theirs.function is not ours.function:
            continue  # la conversion stricte, propre à ce moteur
        assert ours.function.__module__.startswith(_CORE_MODULE), name
        assert (ours.path_args, ours.lazy_args, ours.doc) == (
            theirs.path_args,
            theirs.lazy_args,
            theirs.doc,
        ), name
    assert any(registry.describe(n).lazy_args for n in registry.names())  # type: ignore[union-attr]


def test_today_ecartee() -> None:
    """`today` dépend du jour d'exécution : refusée, nommée ; `now` et `uuid` restent
    (décision de Gael, 26/11/2026)."""
    with pytest.raises(UnknownFunctionError) as refused:
        compile_template('{"jour": today()}')
    [violation] = refused.value.violations
    assert (violation.construct, violation.detail) == ("fonction_inconnue", "today")
    names = set(function_registry().names())
    assert "today" not in names and {"now", "uuid"} <= names


@pytest.mark.parametrize(
    ("source", "document", "expected"),
    [
        ('{"s": (null ?? "false") == "true"}', {}, {"s": False}),
        (
            '{"s": ($["Statut archivé"] ?? "false") == "true"}',
            {"Statut archivé": "true"},
            {"s": True},
        ),
        (
            '{"s": ($["Statut archivé"] ?? "false") == "true"}',
            {"Statut archivé": "false"},
            {"s": False},
        ),
        ('{"s": ($["Statut archivé"] ?? "false") == "true"}', {}, {"s": False}),
        ('{"s": $.n != 2}', {"n": 3}, {"s": True}),
        ('{"s": $.n >= 2}', {"n": 2}, {"s": True}),
    ],
)
def test_comparaisons_admises(source: str, document: object, expected: object) -> None:
    """Ticket 2d39db17 : la ligne de Gael compile et donne un booléen."""
    assert evaluate(compile_template(source), document, 10_000) == expected


@pytest.mark.parametrize(
    ("source", "document", "expected"),
    [
        ('{"s": $.a + 1}', {"a": 2}, {"s": 3}),
        ('{"s": !$.a}', {"a": True}, {"s": False}),
    ],
)
def test_langage_complet_admis(source: str, document: object, expected: object) -> None:
    """Gael, 27/11 : le template est choisi pour sa flexibilité ; plus de profil qui
    retire l'arithmétique, la logique ou la négation."""
    assert evaluate(compile_template(source), document, 10_000) == expected


def test_fonction_inconnue_refusee_et_nommee() -> None:
    with pytest.raises(UnknownFunctionError) as caught:
        compile_template('{"s": inexistante($.a)}')
    assert [(v.construct, v.detail) for v in caught.value.violations] == [
        ("fonction_inconnue", "inexistante")
    ]
