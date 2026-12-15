"""Repérage des termes du glossaire côté serveur (ticket docflow c56a976a) : la même règle
que l'écran (jeu de cas commun avec `frontend/src/definitions/glossaryMatch.test.ts`), et
le texte utile d'un texte Markdown enregistré (titres compris, sans code ni liens)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ossie_studio.definitions.format import Culture, Definition
from ossie_studio.definitions.matching import (
    TEXT_FACT,
    build_glossary,
    find_terms,
    markdown_texts,
    terms_in,
    text_facts,
)
from ossie_studio.definitions.plurals import glossary_culture_names, glossary_plurals

CASES = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "src"
        / "definitions"
        / "glossaryMatch.cases.json"
    ).read_text(encoding="utf-8")
)


@dataclass(frozen=True)
class Entry:
    key: str
    term: str
    synonyms: list[str] = field(default_factory=list)


def _found(
    text: str,
    entries: list[Entry],
    plurals: dict[str, list[str]] | None = None,
    culture_names: dict[str, list[str]] | None = None,
) -> list[list[str]]:
    glossary = build_glossary(entries, plurals, culture_names)
    if glossary is None:
        return []
    return [[text[m.start : m.end], m.key] for m in find_terms(text, glossary)]


@pytest.mark.parametrize("case", CASES["cases"], ids=[c["title"] for c in CASES["cases"]])
def test_jeu_de_cas_commun_avec_l_ecran(case: dict[str, object]) -> None:
    entries = CASES["entries"]
    glossary = case["glossary"]
    assert isinstance(glossary, list)
    chosen = [Entry(key, entries[key]["term"], entries[key]["synonyms"]) for key in glossary]
    # Les pluriels tels que le serveur les rend avec la définition (ticket 071aa423).
    plurals = {key: entries[key]["plurals"] for key in glossary if "plurals" in entries[key]}
    # Les termes des cultures et leurs pluriels, de même (ticket 85b7abe2).
    names = {k: entries[k]["culture_names"] for k in glossary if "culture_names" in entries[k]}
    assert _found(str(case["text"]), chosen, plurals, names) == case["found"]


def test_jeu_de_cas_commun_pluriels_calcules_par_le_serveur() -> None:
    """Les pluriels et les noms des cultures écrits dans le jeu commun sont bien ceux que
    le serveur calcule : sans ce contrôle, le jeu ne prouverait rien sur les règles
    (tickets 071aa423 et 85b7abe2)."""
    entries = {k: e for k, e in CASES["entries"].items() if "plurals" in e}
    definitions = [
        Definition(
            key,
            e["term"],
            "x",
            tuple(e["synonyms"]),
            culture=e.get("culture", ""),
            cultures=tuple(Culture(c["culture"], c["term"]) for c in e.get("cultures", [])),
        )
        for key, e in entries.items()
    ]
    assert glossary_plurals(definitions) == {k: tuple(e["plurals"]) for k, e in entries.items()}
    assert glossary_culture_names(definitions) == {
        k: tuple(e.get("culture_names", [])) for k, e in entries.items()
    }


def test_pluriel_repere_apres_les_synonymes() -> None:
    """Un pluriel compte comme un synonyme, après les synonymes déclarés : au même nom, le
    synonyme écrit par quelqu'un garde le repérage."""
    entries = [Entry("a", "Alpha", []), Entry("b", "Beta", ["alphas"])]
    assert _found("Des alphas.", entries, {"a": ["Alphas"]}) == [["alphas", "b"]]
    assert _found("Des alphas.", entries[:1], {"a": ["Alphas"]}) == [["alphas", "a"]]


def test_glossaire_sans_mot() -> None:
    assert build_glossary([]) is None
    assert build_glossary([Entry("x", " — ")]) is None


def test_terms_in_chaque_texte_a_part() -> None:
    glossary = build_glossary([Entry("client-actif", "Client actif")])
    assert glossary is not None
    # Un terme ne déborde pas d'un texte (d'un bloc) sur le suivant.
    assert terms_in(["Le client", "actif"], glossary) == set()
    assert terms_in(["Le client actif"], glossary) == {"client-actif"}


def test_texte_utile_titres_compris_sans_code_ni_liens() -> None:
    markdown = "\n".join(
        [
            "## CLIENT ACTIF et ca",
            "Le **chiffre d'affaires** du mois, voir [le CA](https://exemple.fr/ca).",
            "",
            "- un client",
            "- actif",
            "",
            "```sql",
            "SELECT ca FROM client_actif",
            "```",
            "Du `CA` en ligne et une adresse https://exemple.fr/client-actif.",
            "> Citation du client",
        ]
    )
    # Un lien ou un extrait de code coupe le texte : un terme ne le franchit pas.
    assert markdown_texts(markdown) == [
        "## CLIENT ACTIF et ca",
        "Le chiffre d'affaires du mois, voir",
        "- un client",
        "- actif",
        "Du",
        "en ligne et une adresse",
        "> Citation du client",
    ]
    glossary = build_glossary(
        [
            Entry("client-actif", "Client actif"),
            Entry("ca", "CA", ["chiffre d'affaires"]),
        ]
    )
    assert glossary is not None
    assert terms_in(markdown_texts(markdown), glossary) == {"client-actif", "ca"}
    # Le code et les liens ne comptent pas ; une liste ne joint pas ses éléments.
    assert terms_in(markdown_texts("- client\n- actif\n\n`CA` [CA](x)"), glossary) == set()


def test_bloc_de_code_non_referme_jusqu_a_la_fin() -> None:
    assert markdown_texts("Le CA\n\n~~~\nclient actif\n") == ["Le CA"]


def test_fait_de_l_index() -> None:
    assert text_facts("# Titre\n\nUn texte.") == {TEXT_FACT: ["# Titre", "Un texte."]}
    assert text_facts("```\ncode\n```\n") == {}
    assert text_facts("") == {}


def test_performance_1000_termes() -> None:
    words = ["client", "commande", "stock", "facture", "livraison", "actif", "retour", "remise"]
    entries = [
        Entry(f"t{i}", f"{words[i % 8]} {words[(i * 7 + 3) % 8]} n{i}", [f"syn{i}"])
        for i in range(1000)
    ]
    entries.append(Entry("client-actif", "Client actif", ["client en activité"]))
    text = "".join(
        f"Le {words[i % 8]} actif {words[(i * 3) % 8]} n{i % 1000}, client actif. "
        for i in range(400)
    )
    started = time.perf_counter()
    glossary = build_glossary(entries)
    assert glossary is not None
    matches = find_terms(text, glossary)
    assert len(matches) > 100
    assert time.perf_counter() - started < 1.0
