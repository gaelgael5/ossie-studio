"""Ticket D11 : la fiche de propriétés et le serveur donnent le même verdict sur les
formats `date`, `date-time`, `uri` et `email`. Le tableau est partagé avec le test de
l'écran (`frontend/src/propertyGrid/formats.test.ts`) ; ce test vérifie que le serveur
rend bien les verdicts que l'écran reprend, sans que le serveur change."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.referentiels.values import _validator
from ossie_studio.schema_guard import guarded_validator

SHARED = Path(__file__).resolve().parents[2] / "frontend/src/propertyGrid/formats.cases.json"
CASES: list[dict[str, Any]] = json.loads(SHARED.read_text(encoding="utf-8"))["cases"]


def _schema(fmt: str) -> dict[str, Any]:
    return {"type": "object", "properties": {"p": {"type": "string", "format": fmt}}}


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['format']}:{c['value']}")
def test_verdict_du_serveur_des_referentiels(case: dict[str, Any]) -> None:
    assert _validator(_schema(case["format"])).is_valid({"p": case["value"]}) is case["serveur"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['format']}:{c['value']}")
def test_la_cartographie_ne_verifie_aucun_format(case: dict[str, Any]) -> None:
    """Comme `cartographie.model` : validateur sans vérificateur de format."""
    assert guarded_validator(_schema(case["format"])).is_valid({"p": case["value"]})


def test_ecran_et_serveur_d_accord_sauf_ecart_nomme() -> None:
    differ = [c for c in CASES if c["ecran"] != c["serveur"]]
    assert all(c.get("ecart") for c in differ)
    assert [c["value"] for c in differ] == ["2026-11-24 10:00:00Z"]
