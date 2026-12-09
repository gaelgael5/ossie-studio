"""Motif « contient » littéral pour LIKE / ILIKE (ticket f1d77c93)."""

from __future__ import annotations

from ossie_studio.db.like import like_contains


def test_like_contains_echappe_jokers_et_barre_oblique() -> None:
    assert like_contains("a_b") == "%a\\_b%"
    assert like_contains("100%") == "%100\\%%"
    assert like_contains("C:\\temp\\") == "%C:\\\\temp\\\\%"


def test_like_contains_garde_la_saisie_telle_quelle() -> None:
    # Ni repli des accents ni casse touchée : c'est ILIKE qui ignore la casse.
    assert like_contains("Éva") == "%Éva%"
    assert like_contains("") == "%%"
