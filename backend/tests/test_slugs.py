"""La règle de slug de l'application (`slugs.slugify`), miroir de
`frontend/src/slug.ts`.

Gael, 5 décembre 2026 (ticket 8962ed8d) : œ, æ et ß s'écrivent en toutes lettres —
« Main d'œuvre » donne `main-d-oeuvre`, et non `main-d-uvre`. La liste des cas est
partagée avec le frontend (`frontend/src/slugCases.json`, lue aussi par
`frontend/src/slug.test.ts`) : pour ces entrées, les deux fonctions rendent le même
slug.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.slugs import is_valid_slug, slugify

_CASES: list[list[str]] = json.loads(
    (Path(__file__).resolve().parents[2] / "frontend" / "src" / "slugCases.json").read_text(
        encoding="utf-8"
    )
)


def test_la_liste_partagee_couvre_les_cas_demandes() -> None:
    cases = dict(map(tuple, _CASES))
    assert cases["Main d'œuvre"] == "main-d-oeuvre"
    assert cases["Cœur"] == "coeur"
    assert cases["Ex æquo"] == "ex-aequo"
    assert cases["Straße"] == "strasse"
    assert cases["Client web"] == "client-web"
    assert cases["Été"] == "ete"


@pytest.mark.parametrize(("label", "slug"), _CASES)
def test_meme_slug_que_cote_ecran(label: str, slug: str) -> None:
    assert slugify(label, fallback="") == slug
    assert slug == "" or is_valid_slug(slug)


def test_majuscules_et_minuscules_donnent_le_meme_slug() -> None:
    assert slugify("ŒUVRE") == slugify("œuvre") == "oeuvre"
    assert slugify("ÆQUO") == slugify("æquo") == "aequo"


def test_libelle_sans_caractere_exploitable_retombe_sur_le_repli() -> None:
    assert slugify("???") == "item"
    assert slugify("???", fallback="x") == "x"
