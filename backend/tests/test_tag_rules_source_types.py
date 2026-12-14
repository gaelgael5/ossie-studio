"""Une seule liste des types de source (ticket bfd576fb).

Les types qu'une règle de tags peut viser sont ceux que le serveur collecte
(`sources/manifest.py`) : ajouter un type de source à cette liste suffit. L'écran en
garde une copie (`frontend/src/sourceTypes.ts`), qui doit rester égale.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from ossie_studio.governance import tag_rules
from ossie_studio.governance.tag_rules import parse_rule
from ossie_studio.sources import manifest

ROOT = Path(__file__).resolve().parents[2]


def test_regles_de_tags_suivent_les_types_collectes() -> None:
    assert tag_rules.SOURCE_TYPES is manifest.SOURCE_TYPES


def test_chaque_type_collecte_est_visable() -> None:
    for source_type in manifest.SOURCE_TYPES:
        rule, errors = parse_rule(
            "r", {"sources": [source_type], "tags": ["t"], "when": {"name": ["X"]}}
        )
        assert rule is not None, (source_type, errors)


def test_la_liste_de_l_ecran_est_celle_du_serveur() -> None:
    text = (ROOT / "frontend/src/sourceTypes.ts").read_text(encoding="utf-8")
    found = re.search(r"export const SOURCE_TYPES[^=]*=\s*(\[[^\]]*\])", text)
    assert found, "frontend/src/sourceTypes.ts : SOURCE_TYPES introuvable"
    assert tuple(ast.literal_eval(found.group(1))) == manifest.SOURCE_TYPES


def test_la_surface_mcp_cite_chaque_type() -> None:
    text = (ROOT / "backend/src/ossie_studio/mcp_surface/standards/regle-tag.md").read_text(
        encoding="utf-8"
    )
    for source_type in manifest.SOURCE_TYPES:
        assert f"`{source_type}`" in text, source_type
