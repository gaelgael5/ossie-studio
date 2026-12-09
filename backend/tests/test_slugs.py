"""La règle de slug de l'application (`slugs.slugify`), la même que celle de
`frontend/src/slug.ts`.

Gael, 5 décembre 2026 :
- ticket 8962ed8d : œ, æ et ß s'écrivent en toutes lettres — « Main d'œuvre » donne
  `main-d-oeuvre`, et non `main-d-uvre` ;
- ticket e5f34151 : une seule règle des deux côtés — décomposition NFKD, tout
  caractère non reconnu devient un tiret (il n'est plus supprimé côté serveur),
  64 caractères au plus.

La liste des cas est partagée avec le frontend (`frontend/src/slugCases.json`, lue aussi
par `frontend/src/slug.test.ts`) : pour ces entrées, les deux fonctions rendent le même
slug.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.slugs import SLUG_MAX_LENGTH, is_valid_slug, slug_letters, slugify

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
    # Ticket e5f34151, critère 1 : les cinq lignes du tableau de la fiche, et les autres.
    assert cases["Main d\u2019œuvre"] == "main-d-oeuvre"  # apostrophe typographique
    assert cases["n² total"] == "n2-total"
    assert cases["ﬁche"] == "fiche"
    assert cases["aдb"] == "a-b"
    assert cases["Clé GitHub (prod)"] == "cle-github-prod"
    # Critère 2 : les cas limites.
    assert cases[""] == "" and cases["???"] == "" and cases["\u2019\u2019"] == ""
    assert cases["  Forge  --  Data  "] == "forge-data"
    assert cases["2026"] == "2026"
    cut = "Référentiel des clients et des fournisseurs de la région Europe du Nord"
    assert cases[cut] == "referentiel-des-clients-et-des-fournisseurs-de-la-region-europe"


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
    assert slugify("") == "item"
    assert slugify("\u2019\u2019", fallback="x") == "x"
    assert slugify("Привет мир", fallback="x") == "x"


def test_coupe_a_64_caracteres_sans_tiret_final() -> None:
    """Critère 2 : la coupe tombe sur un tiret, il ne reste pas en fin de slug."""
    label = f"{'a' * (SLUG_MAX_LENGTH - 1)} b"
    assert slugify(label) == "a" * (SLUG_MAX_LENGTH - 1)
    assert slugify("a" * 200) == "a" * SLUG_MAX_LENGTH
    assert slugify(f"{'a' * SLUG_MAX_LENGTH}b") == "a" * SLUG_MAX_LENGTH
    assert is_valid_slug(slugify("x" * 300))


def test_un_caractere_non_reconnu_separe_il_n_est_pas_supprime() -> None:
    """Avant le ticket e5f34151, le serveur supprimait le caractère : « aдb » donnait
    `ab`, et « Main d'œuvre » écrit avec l'apostrophe typographique `main-doeuvre`."""
    assert slugify("aдb") == "a-b"
    assert slugify("Main d\u2019œuvre") == slugify("Main d'œuvre") == "main-d-oeuvre"
    assert slugify("100€HT") == "100-ht"
    # Une suite de caractères non reconnus ne donne qu'un tiret.
    assert slugify("a — д … b") == "a-b"


def test_slug_letters_les_etapes_1_a_4_sans_nettoyage_des_bords_ni_coupe() -> None:
    """La seule source du traitement des caractères côté serveur (bug e5f34151) :
    `slugify` l'appelle, le nom de propriété d'une colonne d'import aussi."""
    assert slug_letters("  Main d\u2019œuvre !") == "-main-d-oeuvre-"
    assert slug_letters("Straße n² ﬁche") == "strasse-n2-fiche"
    assert slug_letters("") == "" and slug_letters("???") == "-"
    assert slug_letters("a" * 200) == "a" * 200


@pytest.mark.parametrize("value", [2026, True, None, ["pays"], {"a": 1}, b"pays"])
def test_is_valid_slug_rend_faux_pour_une_valeur_non_textuelle(value: object) -> None:
    """Ticket 5dd1972e : une identité MCP mal typée (un nombre au lieu d'un texte) faisait
    lever `TypeError` ici, rendu à l'agent comme une erreur interne."""
    assert is_valid_slug(value) is False  # type: ignore[arg-type]
