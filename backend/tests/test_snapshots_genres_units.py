"""Les genres exposables au-delà des modèles (epic be2785a7) : séquences (ticket f67dbc4b),
processus BPMN (ticket 59ac0d8d).

Une séquence tient ses pointeurs dans son annexe (`<clé>.extend.yaml`), qui porte aussi du
contenu dessiné (références des items, objets liés au diagramme) : l'empreinte suit l'annexe
sans sa clé `cliches`. Les clés d'une séquence sont en majuscules, ses fichiers en
minuscules : la clé d'un cliché est toujours la clé canonique."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.sequence import save_sequence
from ossie_studio.snapshots.genres import GENRES, document_of, fingerprint, genre_of
from ossie_studio.snapshots.pointers import add_pointer, read_pointers, remove_pointer
from ossie_studio.snapshots.store import new_snapshot_id
from ossie_studio.snapshots.sync import touched_documents

SEQUENCES = "sequences"
MERMAID = "sequenceDiagram\n  participant A\n  participant B\n  A->>B: appel\n"
ANNEX = "version: 1\nnom: Séquence de test\nitems: {}\n"


def _sequence(root: Path, annex: str | None = ANNEX) -> None:
    folder = root / "cartographie" / "sequences"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "seq-test.mmd").write_text(MERMAID)
    if annex is not None:
        (folder / "seq-test.extend.yaml").write_text(annex)


def test_sequence_cle_canonique_et_fichiers() -> None:
    genre = genre_of(SEQUENCES)
    assert genre is not None and genre is GENRES[SEQUENCES]
    assert genre.read_capability == "cartographie:read"
    assert not genre.has_views
    assert genre.canonical("seq-test") == "SEQ-TEST"
    assert genre.valid_key("SEQ-TEST") and genre.valid_key("seq-test")
    assert not genre.valid_key("../x") and not genre.valid_key("")
    assert genre.document("SEQ-TEST") == "cartographie/sequences/seq-test.mmd"
    assert genre.pointers("SEQ-TEST") == "cartographie/sequences/seq-test.extend.yaml"
    assert document_of("cartographie/sequences/seq-test.mmd") == (genre, "SEQ-TEST")
    # L'annexe est du contenu dessiné : elle désigne le document.
    assert document_of("cartographie/sequences/seq-test.extend.yaml") == (genre, "SEQ-TEST")
    assert document_of("cartographie/sequences/sous/seq-test.mmd") is None
    assert document_of("cartographie/sequences/seq-test.txt") is None


def test_sequence_empreinte_suit_l_annexe_jamais_ses_pointeurs(tmp_path: Path) -> None:
    genre = GENRES[SEQUENCES]
    assert fingerprint(tmp_path, genre, "SEQ-TEST") is None
    _sequence(tmp_path)
    first = fingerprint(tmp_path, genre, "SEQ-TEST")
    assert first is not None
    rel = genre.pointers("SEQ-TEST")
    guid = new_snapshot_id()
    add_pointer(tmp_path, rel, guid)
    text = (tmp_path / rel).read_text()
    assert "nom: Séquence de test" in text and guid in text
    assert fingerprint(tmp_path, genre, "SEQ-TEST") == first
    remove_pointer(tmp_path, rel, guid)
    assert read_pointers(tmp_path, rel) == []
    assert (tmp_path / rel).is_file()
    assert fingerprint(tmp_path, genre, "SEQ-TEST") == first
    # Le nom, le rattachement et l'origine sont à Ossie : le composant ne les dessine pas.
    renamed = ANNEX.replace("Séquence de test", "Autre nom") + "detaille: interaction/INT-A\n"
    (tmp_path / rel).write_text(renamed)
    assert fingerprint(tmp_path, genre, "SEQ-TEST") == first
    # Une référence posée sur un item est dessinée (un marqueur) : l'empreinte change.
    linked = ANNEX.replace(
        "items: {}", "items:\n  A:\n    reference: {cle: APP-A, type: application}"
    )
    (tmp_path / rel).write_text(linked)
    assert fingerprint(tmp_path, genre, "SEQ-TEST") not in (None, first)
    # Le Mermaid aussi, bien sûr.
    _sequence(tmp_path)
    (tmp_path / "cartographie" / "sequences" / "seq-test.mmd").write_text(
        MERMAID + "  B-->>A: retour\n"
    )
    assert fingerprint(tmp_path, genre, "SEQ-TEST") not in (None, first)


def test_sequence_sans_annexe_puis_premier_cliche(tmp_path: Path) -> None:
    """Une séquence sans annexe : le premier cliché la crée (sans rien d'autre que ses
    pointeurs), et l'empreinte ne bouge pas."""
    genre = GENRES[SEQUENCES]
    _sequence(tmp_path, annex=None)
    first = fingerprint(tmp_path, genre, "SEQ-TEST")
    add_pointer(tmp_path, genre.pointers("SEQ-TEST"), new_snapshot_id())
    assert fingerprint(tmp_path, genre, "SEQ-TEST") == first


def test_enregistrer_une_sequence_garde_ses_pointeurs(tmp_path: Path) -> None:
    """L'éditeur (ou un agent) rend l'annexe sans les pointeurs, ou avec d'autres : ceux du
    fichier restent, seuls les clichés les écrivent."""
    _sequence(tmp_path)
    rel = GENRES[SEQUENCES].pointers("SEQ-TEST")
    guid = new_snapshot_id()
    add_pointer(tmp_path, rel, guid)
    for sent in ({"version": 1, "items": {}}, {"version": 1, "items": {}, "cliches": []}):
        save_sequence(tmp_path, "SEQ-TEST", MERMAID, {**sent, "nom": "Autre"}, create=False)
        assert read_pointers(tmp_path, rel) == [guid]
    assert "nom: Autre" in (tmp_path / rel).read_text()


def test_annexe_seule_touchee_document_touche_sans_resynchroniser(tmp_path: Path) -> None:
    """L'annexe d'une séquence désigne son document (elle porte du contenu) ; un changement
    de ses seuls pointeurs garde l'empreinte, donc ne demande aucun recalcul."""
    assert touched_documents(["cartographie/sequences/seq-test.extend.yaml"]) == {
        (SEQUENCES, "SEQ-TEST")
    }
    assert touched_documents(["cartographie/modeles/vue.extend.yaml"]) == set()


# --- Processus BPMN (ticket 59ac0d8d) ------------------------------------------------------

PROCESSES = "processus"


def test_processus_cle_canonique_et_fichiers() -> None:
    """Un seul fichier, le BPMN ; les pointeurs dans un `<clé>.extend.yaml` à côté, qui ne
    désigne pas le document (il ne porte que des pointeurs)."""
    genre = genre_of(PROCESSES)
    assert genre is not None and genre is GENRES[PROCESSES]
    assert genre.read_capability == "cartographie:read"
    assert not genre.has_views
    assert genre.canonical("prc-retours") == "PRC-RETOURS"
    assert genre.valid_key("PRC-RETOURS") and genre.valid_key("prc-retours")
    assert not genre.valid_key("../x")
    assert genre.files("PRC-RETOURS") == ("cartographie/processus/prc-retours.bpmn",)
    assert genre.pointers("PRC-RETOURS") == "cartographie/processus/prc-retours.extend.yaml"
    assert document_of("cartographie/processus/prc-retours.bpmn") == (genre, "PRC-RETOURS")
    assert document_of("cartographie/processus/prc-retours.extend.yaml") is None
    assert touched_documents(["cartographie/processus/prc-retours.extend.yaml"]) == set()


def test_processus_empreinte_suit_le_bpmn_seul(tmp_path: Path) -> None:
    genre = GENRES[PROCESSES]
    folder = tmp_path / "cartographie" / "processus"
    folder.mkdir(parents=True)
    assert fingerprint(tmp_path, genre, "PRC-RETOURS") is None
    (folder / "prc-retours.bpmn").write_text("<definitions/>")
    first = fingerprint(tmp_path, genre, "PRC-RETOURS")
    assert first is not None
    add_pointer(tmp_path, genre.pointers("PRC-RETOURS"), new_snapshot_id())
    assert fingerprint(tmp_path, genre, "PRC-RETOURS") == first
    (folder / "prc-retours.bpmn").write_text("<definitions><process/></definitions>")
    assert fingerprint(tmp_path, genre, "PRC-RETOURS") not in (None, first)


# --- Décisions DMN (ticket acbc47fe) --------------------------------------------------------

DECISIONS = "decisions"


def test_decision_cle_canonique_fichiers_et_empreinte(tmp_path: Path) -> None:
    """Le fichier DMN seul (graphe et tables) ; les pointeurs à côté, hors empreinte. Le
    graphe des décisions seul se cadre : urban-dmn n'exporte pas encore les tables."""
    genre = genre_of(DECISIONS)
    assert genre is not None and genre is GENRES[DECISIONS]
    assert genre.read_capability == "cartographie:read"
    assert not genre.has_views
    assert genre.canonical("dmn-remise") == "DMN-REMISE"
    assert genre.files("DMN-REMISE") == ("cartographie/decisions/dmn-remise.dmn",)
    assert genre.pointers("DMN-REMISE") == "cartographie/decisions/dmn-remise.extend.yaml"
    assert document_of("cartographie/decisions/dmn-remise.dmn") == (genre, "DMN-REMISE")
    assert document_of("cartographie/decisions/dmn-remise.extend.yaml") is None
    folder = tmp_path / "cartographie" / "decisions"
    folder.mkdir(parents=True)
    (folder / "dmn-remise.dmn").write_text("<definitions/>")
    first = fingerprint(tmp_path, genre, "DMN-REMISE")
    add_pointer(tmp_path, genre.pointers("DMN-REMISE"), new_snapshot_id())
    assert fingerprint(tmp_path, genre, "DMN-REMISE") == first is not None
    (folder / "dmn-remise.dmn").write_text("<definitions><decision/></definitions>")
    assert fingerprint(tmp_path, genre, "DMN-REMISE") not in (None, first)


def test_exposer_demande_d_ecrire_le_fichier_des_pointeurs() -> None:
    """Ticket 61baa446 : les quatre genres de la cartographie écrivent leurs pointeurs dans
    `cartographie/`, ce qui demande `cartographie:write` ; le diagramme de classes garde
    `curation:write` (ticket d3278ec4)."""
    for slug in ("modeles", "sequences", "processus", "decisions"):
        genre = GENRES[slug]
        assert genre.pointers(genre.canonical("abc-test")).startswith("cartographie/")
        assert genre.write_capability == "cartographie:write", slug
    assert GENRES["classes"].write_capability == "curation:write"
    assert set(GENRES) == {"modeles", "sequences", "processus", "decisions", "classes"}
