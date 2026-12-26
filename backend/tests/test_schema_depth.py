"""Défaut D15 (campagne du 24/12/2026) : un schéma imbriqué sur une centaine de niveaux
(`items` dans `items`, `properties` dans `properties`) levait `RecursionError` dans la
garde des schémas : erreur 500, validation de l'espace en échec. Il devient un problème
nommé « schéma trop imbriqué », et valider une valeur contre lui ne plante pas."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ossie_studio import schema_guard as sg
from ossie_studio.doc_index.rules import CartoRule, ReferentielRule
from ossie_studio.drafts.validation import run_rules
from ossie_studio.referentiels.model import check_model, check_model_to_write, check_property
from ossie_studio.referentiels.model_change import preview
from ossie_studio.referentiels.values import check_values


def items(n: int) -> dict[str, Any]:
    """n tableaux imbriqués."""
    root: dict[str, Any] = {"type": "array"}
    cur = root
    for _ in range(n):
        cur["items"] = {"type": "array"}
        cur = cur["items"]
    return root


def properties(n: int) -> dict[str, Any]:
    """n objets imbriqués."""
    root: dict[str, Any] = {"type": "object"}
    cur = root
    for _ in range(n):
        cur["properties"] = {"a": {"type": "object"}}
        cur = cur["properties"]["a"]
    return root


SHAPES: list[tuple[Callable[[int], dict[str, Any]], int]] = [(items, 123), (properties, 98)]


@pytest.mark.parametrize(("shape", "n"), [*SHAPES, (items, 3000), (properties, 3000)])
def test_garde_sans_recursion_probleme_nomme(shape: Callable[[int], Any], n: int) -> None:
    schema = shape(n)
    started = time.monotonic()
    assert ((), sg.SCHEMA_TOO_DEEP) in sg.invalid_keywords(schema)
    validator = sg.guarded_validator(schema)
    validator.is_valid([[["x"]]])
    list(validator.iter_errors({"a": {"a": 1}}))
    assert time.monotonic() - started < 1.0


@pytest.mark.parametrize(("shape", "n"), [*SHAPES, (items, 3000)])
def test_modele_de_referentiel_trop_imbrique_refuse_par_son_nom(
    shape: Callable[[int], Any], n: int
) -> None:
    model = {
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {"code": {"type": "string"}, "p": shape(n)},
    }
    shown = preview(model, [], None).model_problems
    for found in (check_model(model), check_model_to_write(model), shown):
        assert [p.code for p in found] == [sg.SCHEMA_TOO_DEEP]
    assert [p.code for p in check_property(shape(n), "p")] == [sg.SCHEMA_TOO_DEEP]
    check_values(model, [{"code": "a", "p": [[1]]}])


def test_schema_de_dix_niveaux_inchange() -> None:
    schema = items(10)
    assert sg.invalid_keywords(schema) == []
    assert sg.validation_schema(schema) == schema
    assert sg.guarded_validator(schema).is_valid([[[]]])
    assert not sg.guarded_validator(schema).is_valid([[1]])
    assert not sg.schema_too_deep(properties(sg.MAX_SCHEMA_DEPTH))
    assert sg.schema_too_deep(properties(sg.MAX_SCHEMA_DEPTH + 1))


def test_validation_de_l_espace_nomme_le_fichier(tmp_path: Path) -> None:
    ref = tmp_path / "referentiels/pays"
    ref.mkdir(parents=True)
    model = {
        "title": "Pays",
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {"code": {"type": "string"}, "p": items(123)},
    }
    (ref / "modele.schema.yaml").write_text(json.dumps(model))
    (ref / "valeurs.json").write_text("[]")
    types = tmp_path / "cartographie/types"
    types.mkdir(parents=True)
    ctype = {
        "title": "Application",
        "x-archimate": "ApplicationComponent",
        "x-trigram": "APP",
        "type": "object",
        "properties": {"p": properties(98)},
    }
    (types / "application.schema.yaml").write_text(json.dumps(ctype))
    rules = [ReferentielRule(), CartoRule()]
    found = {(f.path, f.message_code) for f in run_rules(tmp_path, rules)}
    assert ("referentiels/pays/modele.schema.yaml", sg.SCHEMA_TOO_DEEP) in found
    assert ("cartographie/types/application.schema.yaml", sg.SCHEMA_TOO_DEEP) in found
    assert not any(code.startswith("rule_crashed") for _path, code in found)
