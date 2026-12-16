"""L'ordre des résultats de la recherche globale, sans base : la place de chaque document
selon ce qui correspond, et la part de l'identité qui est cherchée."""

from __future__ import annotations

from typing import Any

from ossie_studio.global_search.catalog import entry_of, identity_text, own_identity
from ossie_studio.global_search.ranking import Query, match_kind, ranked, score
from ossie_studio.mcp_surface.document_type_base import Item


def _entry(name: str, identity: dict[str, Any] | None = None, text: str = "") -> Any:
    item = Item(identity or {"key": name.upper()}, name, f"x/{name}.yaml", text=text)
    return entry_of("cartographie", "carto_objet", item)


def test_place_selon_ce_qui_correspond() -> None:
    query = Query.of("Commande")
    assert score(_entry("commande"), query) == 0
    assert score(_entry("Commandes du jour"), query) == 1
    assert score(_entry("Prise de commande"), query) == 2
    assert score(_entry("Sous-commande"), query) == 3
    assert score(_entry("Panier", {"key": "PANIER-COMMANDE"}), query) == 4
    assert score(_entry("Panier", text="lié à une commande"), query) == 5
    assert score(_entry("Panier"), query) is None
    assert [match_kind(rank) for rank in range(6)] == [
        "name",
        "name",
        "name",
        "name",
        "identity",
        "content",
    ]


def test_chaque_mot_dans_n_importe_quel_ordre_sans_accents() -> None:
    entry = _entry("Prise de commande en ligne")
    assert score(entry, Query.of("LIGNE prise")) == 2
    assert score(entry, Query.of("prise télé")) is None
    assert score(_entry("Éléments réglés"), Query.of("elements regles")) == 0
    assert Query.of("   ").empty


def test_a_egalite_le_nom_le_plus_court_puis_l_alphabet() -> None:
    entries = [_entry(n) for n in ("Commande fournisseur", "Commande client", "Commande")]
    found = ranked([(0, e) for e in entries], Query.of("commande"))
    assert [f.entry.name for f in found] == ["Commande", "Commande client", "Commande fournisseur"]


def test_l_identite_cherchee_est_celle_du_document() -> None:
    """Les premiers champs désignent ce qui contient le document : chercher le nom d'un
    référentiel ne trouve pas chacune de ses valeurs."""
    value = {"referentiel": "pays", "key": "FR"}
    assert own_identity(value) == "FR"
    assert identity_text(value) == "pays/FR"
    composite = {"referentiel": "taux", "key": {"pays": "FR", "annee": "2026"}}
    assert own_identity(composite) == "FR/2026"
    assert score(_entry("FR", value), Query.of("pays")) is None
    assert entry_of("referentiels", "referentiel_valeur", Item({}, "", "x")).name == ""
