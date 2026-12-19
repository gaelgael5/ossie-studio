"""La recherche globale cherche la description des diagrammes et les tags des objets
(ticket feb1dd99, Gael, 19/12/2026 : « Il faut ajouter la description dans les index de
recherche »). Sans base : chaque fichier passe par l'extraction de l'index des documents,
puis la liste du type est tirée de ce cliché, comme la recherche globale le fait.

Une librairie en ligne : une vue d'ensemble, un passage en caisse, des livres tagués.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.search import IndexedDoc, Snapshot
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.global_search.catalog import entry_of
from ossie_studio.global_search.ranking import Query, match_kind, ranked, score
from ossie_studio.mcp_surface import document_type_lists as lists
from ossie_studio.mcp_surface.document_type_base import Item, ListQuery

MODELS = "cartographie/modeles"
SEQUENCES = "cartographie/sequences"

FILES: dict[str, str] = {
    "cartographie/regles/standard.rules.yaml": "lang: fr\n",
    f"{MODELS}/vue-ensemble.graphique.yaml": "vues: {}\n",
    f"{MODELS}/vue-ensemble.modele.yaml": (
        "id: MOD-ENSEMBLE\nnom: Vue d'ensemble\n"
        "description: Le circuit de facturation des commandes de livres.\n"
        "tags:\n- finance\n"
        "regles: cartographie/regles/standard.rules.yaml\n"
        "graphique: cartographie/modeles/vue-ensemble.graphique.yaml\n"
        "documents: []\nelements: []\nrelationships: []\nvues: []\n"
    ),
    # Un modèle trouvé par son nom : il passe avant celui trouvé par sa description.
    f"{MODELS}/facturation.graphique.yaml": "vues: {}\n",
    f"{MODELS}/facturation.modele.yaml": (
        "id: MOD-FACTURATION\nnom: Facturation\n"
        "regles: cartographie/regles/standard.rules.yaml\n"
        "graphique: cartographie/modeles/facturation.graphique.yaml\n"
        "documents: []\nelements: []\nrelationships: []\nvues: []\n"
    ),
    # Sans description : trouvé comme avant, par son nom et sa clé.
    f"{MODELS}/stock.graphique.yaml": "vues: {}\n",
    f"{MODELS}/stock.modele.yaml": (
        "id: MOD-STOCK\nnom: Stock des rayons\n"
        "regles: cartographie/regles/standard.rules.yaml\n"
        "graphique: cartographie/modeles/stock.graphique.yaml\n"
        "documents: []\nelements: []\nrelationships: []\nvues: []\n"
    ),
    f"{SEQUENCES}/seq-caisse.mmd": (
        "sequenceDiagram\n  participant L as Lecteur\n  participant B as Boutique\n"
        "  L->>B: Payer le panier\n"
    ),
    f"{SEQUENCES}/seq-caisse.extend.yaml": (
        "version: 1\nnom: Passage en caisse\n"
        "description: Le lecteur règle son panier et reçoit sa facturation par courriel.\n"
        "tags:\n- finance\n"
    ),
    f"{SEQUENCES}/seq-retour.mmd": (
        "sequenceDiagram\n  participant L as Lecteur\n  participant B as Boutique\n"
        "  L->>B: Rendre un livre\n"
    ),
    "cartographie/types/livre.schema.yaml": "title: Livre\ntype: object\n",
    "cartographie/objets/livre/liv-roman.yaml": (
        "cle: LIV-ROMAN\ntype: livre\nnom: Roman policier\ntags:\n- finance\n- poche\n"
    ),
    "cartographie/objets/livre/liv-atlas.yaml": "cle: LIV-ATLAS\ntype: livre\nnom: Atlas\n",
}


def _snapshot(files: dict[str, str]) -> Snapshot:
    """La vue de l'index : chaque fichier passé par `index_file`, avec ses faits."""
    docs: list[IndexedDoc] = []
    facts: dict[str, tuple[str, dict[str, Any] | None]] = {}
    for rel, text in sorted(files.items()):
        data = text.encode("utf-8")
        found, blob = index_file(rel, data), git_blob_sha(data)
        docs += [
            IndexedDoc(rel, blob, d.document_type, d.identity, d.name, d.fields)
            for d in found.documents
        ]
        facts[rel] = (blob, found.facts)
    return Snapshot(tuple(docs), facts)


def _found(lister: Callable[[Snapshot, ListQuery], list[Item]], q: str) -> list[tuple[str, str]]:
    """Les résultats de la recherche dans la liste tirée de l'index : (nom, trouvé par)."""
    items = lister(_snapshot(FILES), ListQuery({}, {}))
    query = Query.of(q)
    scored = []
    for item in items:
        entry = entry_of("cartographie", "x", item)
        rank = score(entry, query)
        if rank is not None:
            scored.append((rank, entry))
    return [(f.entry.name, match_kind(f.rank)) for f in ranked(scored, query)]


def test_un_modele_est_trouve_par_sa_description_apres_celui_trouve_par_son_nom() -> None:
    assert _found(lists.carto_models_indexed, "facturation") == [
        ("Facturation", "name"),
        ("Vue d'ensemble", "content"),
    ]


def test_un_modele_sans_description_est_trouve_comme_avant() -> None:
    assert _found(lists.carto_models_indexed, "stock") == [("Stock des rayons", "name")]
    items = lists.carto_models_indexed(_snapshot(FILES), ListQuery({}, {}))
    assert {i.name: i.text for i in items}["Stock des rayons"] == ""


def test_une_sequence_est_trouvee_par_sa_description() -> None:
    assert _found(lists.sequences_indexed, "facturation") == [("Passage en caisse", "content")]
    # Sans annexe ni description : trouvée par son nom (la clé à défaut).
    assert _found(lists.sequences_indexed, "seq-retour") == [("SEQ-RETOUR", "name")]


def test_la_liste_des_sequences_rend_les_memes_champs_qu_avant() -> None:
    """La description est le texte cherché, pas un champ de plus de la vignette."""
    items = lists.sequences_indexed(_snapshot(FILES), ListQuery({}, {}))
    assert all("description" not in i.summary for i in items)


def test_un_objet_est_trouve_par_ses_tags() -> None:
    assert _found(lists.carto_objects_indexed, "finance") == [("Roman policier", "content")]
    assert _found(lists.carto_objects_indexed, "atlas") == [("Atlas", "name")]


def test_les_operateurs_s_appliquent_au_texte_ajoute() -> None:
    assert _found(lists.carto_objects_indexed, "roman & poche") == [("Roman policier", "content")]
    assert _found(lists.carto_objects_indexed, "roman & !finance") == []
    assert _found(lists.carto_objects_indexed, "atlas | finance") == [
        ("Atlas", "name"),
        ("Roman policier", "content"),
    ]
    assert _found(lists.carto_models_indexed, '"circuit de facturation"') == [
        ("Vue d'ensemble", "content")
    ]
    assert _found(lists.carto_models_indexed, "facturation & !circuit") == [("Facturation", "name")]


def test_un_diagramme_est_trouve_par_ses_tags() -> None:
    """Ticket ee5256c9 : les tags d'un modèle et d'une séquence rejoignent la description dans
    le texte cherché, sans réindexation (l'index garde le texte entier des deux fichiers)."""
    assert _found(lists.carto_models_indexed, "finance") == [("Vue d'ensemble", "content")]
    assert _found(lists.sequences_indexed, "finance") == [("Passage en caisse", "content")]
    items = lists.sequences_indexed(_snapshot(FILES), ListQuery({}, {}))
    assert all("tags" not in i.summary for i in items)
