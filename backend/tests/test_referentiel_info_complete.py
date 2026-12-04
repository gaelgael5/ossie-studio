"""Ticket 63337cf5 : compléter un référentiel depuis l'exhaustivité d'une propriété.
Le champ « Contrainte » (et la fenêtre) savent si un référentiel est interne et quelles
propriétés obligatoires resteraient vides si on lui ajoutait des codes seuls."""

from __future__ import annotations

from typing import Any

from ossie_studio.cartographie.referentiel_links import _info
from ossie_studio.referentiels.model import INTERNAL_KEYWORD, KEY_KEYWORD


def _model(**extra: Any) -> dict[str, Any]:
    return {
        "title": "Équipes",
        KEY_KEYWORD: ["code"],
        "properties": {
            "code": {"type": "string"},
            "responsable": {"type": "string"},
            "pays": {"type": "string", "default": "FR"},
        },
        **extra,
    }


def test_referentiel_simple_ni_interne_ni_obligatoire() -> None:
    payload = _info("equipes", _model()).payload()
    assert (payload["internal"], payload["required_others"]) == (False, [])


def test_obligatoire_sans_defaut_nomme_hors_cle() -> None:
    model = _model(required=["code", "responsable", "pays"])
    assert _info("equipes", model).payload()["required_others"] == ["responsable"]


def test_referentiel_interne() -> None:
    assert _info("equipes", _model(**{INTERNAL_KEYWORD: True})).payload()["internal"] is True


def test_required_mal_forme_ignore() -> None:
    assert _info("equipes", _model(required="code")).payload()["required_others"] == []
