"""Défaut D5 (campagne du 24/12/2026) : un modèle de référentiel dont la clé ou le libellé
a un type écrit en liste (`[string, "null"]`) levait `TypeError` (écran en 500, validation
de l'espace en échec). Le modèle reçoit ses problèmes nommés, sans exception ; le type en
liste reste refusé."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.doc_index.rules import ReferentielRule
from ossie_studio.drafts.validation import run_rules
from ossie_studio.referentiels.model import (
    SEPARATOR,
    check_model,
    check_model_to_write,
    is_simple,
)
from ossie_studio.referentiels.model_change import preview

LIST_TYPE = ["string", "null"]
MODEL: dict[str, Any] = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "x-label": "nom",
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "nom": {"type": LIST_TYPE}},
}


def _codes(problems: list[Any]) -> set[tuple[str, str]]:
    return {(p.code, p.path) for p in problems}


def test_libelle_au_type_en_liste_problemes_nommes() -> None:
    expected = {
        ("property_type_unsupported", "nom"),
        ("label_property_not_simple", f"x-label{SEPARATOR}nom"),
    }
    assert _codes(check_model(MODEL)) == expected
    refused = check_model_to_write(MODEL)
    assert refused is not None and expected <= _codes(refused)
    assert expected <= _codes(preview(MODEL, [], None).model_problems)


def test_cle_au_type_en_liste_problemes_nommes() -> None:
    model = copy.deepcopy(MODEL)
    model["properties"] = {"code": {"type": LIST_TYPE}, "nom": {"type": "string"}}
    assert ("key_property_not_simple", f"x-key{SEPARATOR}code") in _codes(check_model(model))


def test_champ_contraint_au_type_en_liste_probleme_nomme() -> None:
    model = copy.deepcopy(MODEL)
    model["properties"]["nom"] = {"type": "string"}
    model["properties"]["continent"] = {"type": LIST_TYPE, "x-referentiel": "continents"}
    assert ("constraint_not_simple", "continent") in _codes(check_model(model))


@pytest.mark.parametrize("kind", [{}, 3, None, [], LIST_TYPE])
def test_types_inattendus_sans_exception(kind: object) -> None:
    model = copy.deepcopy(MODEL)
    model["properties"]["nom"] = {"type": kind}
    assert ("label_property_not_simple", f"x-label{SEPARATOR}nom") in _codes(check_model(model))
    assert check_model_to_write(model) is not None
    assert not is_simple({"type": kind})


def test_propriete_qui_n_est_pas_un_objet_sans_exception() -> None:
    model = copy.deepcopy(MODEL)
    model["properties"]["nom"] = "texte"
    assert ("property_invalid", "nom") in _codes(check_model(model))


def test_modele_valide_inchange() -> None:
    model = copy.deepcopy(MODEL)
    model["properties"]["nom"] = {"type": "string"}
    assert check_model(model) == []
    assert is_simple({"type": "integer"})


def test_validation_de_l_espace_nomme_le_modele(tmp_path: Path) -> None:
    folder = tmp_path / "referentiels/pays"
    folder.mkdir(parents=True)
    (folder / "modele.schema.yaml").write_text(
        "title: Pays\ntype: object\nx-key: [code]\nx-label: nom\nrequired: [code]\n"
        "properties:\n  code: {type: string}\n  nom: {type: [string, 'null']}\n"
    )
    (folder / "valeurs.json").write_text("[]")
    found = {(f.path, f.message_code) for f in run_rules(tmp_path, [ReferentielRule()])}
    assert ("referentiels/pays/modele.schema.yaml", "label_property_not_simple") in found
    assert not any(code.startswith("rule_crashed") for _path, code in found)
