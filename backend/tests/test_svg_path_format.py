"""Genre « tracé SVG » (ticket docflow 95fec2d9) : `format: svg-path` est accepté sur une
propriété texte d'un modèle (mot-clé standard, valeur libre) ; le modèle livré du
référentiel « Icônes » le porte sur `svg`."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.display import (
    ICONS_MODEL,
    ICONS_REFERENTIEL,
    ICONS_STARTER,
    ensure_icons,
)
from ossie_studio.referentiels.model import check_model
from ossie_studio.referentiels.repo import read_referentiel


def test_format_svg_path_accepte() -> None:
    model = {
        "title": "Icônes",
        "type": "object",
        "x-key": ["code"],
        "required": ["code"],
        "properties": {"code": {"type": "string"}, "svg": {"type": "string", "format": "svg-path"}},
    }
    assert check_model(model) == []
    other = {
        **model,
        "properties": {**model["properties"], "svg": {"type": "string", "format": "icone"}},
    }
    assert [p.code for p in check_model(other)] == ["property_format_unsupported"]


def test_referentiel_icones_livre_avec_le_format(tmp_path: Path) -> None:
    assert ICONS_MODEL["properties"]["svg"]["format"] == "svg-path"
    assert ensure_icons(tmp_path) is True
    ref = read_referentiel(tmp_path, ICONS_REFERENTIEL)
    assert ref.model["properties"]["svg"]["format"] == "svg-path"
    assert len(ref.values) == len(ICONS_STARTER)
