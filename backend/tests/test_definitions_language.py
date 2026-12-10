"""Langue d'une définition détectée sur son terme et ses synonymes (ticket docflow
071aa423) : des indices simples, français en cas de doute ; la langue enregistrée passe
avant la langue détectée."""

from __future__ import annotations

import pytest

from ossie_studio.definitions.format import Definition
from ossie_studio.definitions.language import definition_language, detect_language


@pytest.mark.parametrize(
    ("names", "language"),
    [
        (["Client actif"], "fr"),
        (["journal"], "fr"),
        (["chiffre d'affaires"], "fr"),
        (["Délai de paiement"], "fr"),
        (["Purchase order"], "en"),
        (["company"], "en"),
        (["bill of materials"], "en"),
        (["Customer"], "en"),
        (["Shipping"], "en"),
        (["KPI", "key performance indicator"], "en"),
        # Dans le doute (sigle seul, indices à égalité) : français.
        (["CA"], "fr"),
        (["Taux de churn"], "fr"),
        ([], "fr"),
    ],
)
def test_detection(names: list[str], language: str) -> None:
    assert detect_language(names) == language


def test_langue_enregistree_avant_la_detectee() -> None:
    assert definition_language(Definition("po", "Purchase order", "x")) == "en"
    assert definition_language(Definition("po", "Purchase order", "x", language="fr")) == "fr"
    # Les synonymes comptent aussi.
    kpi = Definition("kpi", "KPI", "x", ("key performance indicator",))
    assert definition_language(kpi) == "en"
