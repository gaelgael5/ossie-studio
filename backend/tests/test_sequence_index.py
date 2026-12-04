"""Le type de document séquence dans l'index des documents (feature docflow b81d7bf6,
epic « Cartographie — diagrammes de séquence ») : ce que l'index retient du couple de
fichiers (le diagramme porte la clé, l'annexe le nom, l'objet détaillé et les références),
et la liste tirée de l'index, la même que celle des fichiers."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.cartographie.indexed import SEQUENCE_FACT
from ossie_studio.doc_index.extract import index_file
from ossie_studio.doc_index.search import IndexedDoc, Snapshot
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface import document_type_lists as lists
from ossie_studio.mcp_surface.document_reads import resolve_document_type
from ossie_studio.mcp_surface.document_type_base import ListQuery
from tests.test_cartographie_sequence import ANNEX, CONTRACT, LEGACY_ANNEX, _put, root  # noqa: F401

MMD = "cartographie/sequences/seq-commande.mmd"
EXTEND = "cartographie/sequences/seq-commande.extend.yaml"
# L'annexe du contrat, avec un objet lié au diagramme entier déjà cité par un participant.
LINKED = ANNEX + "diagram:\n  references:\n    - cle: APP-ERP\n      type: application\n"


def test_le_diagramme_porte_la_cle_de_la_sequence() -> None:
    found = index_file(MMD, CONTRACT.encode())
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "sequence",
        {"key": "SEQ-COMMANDE"},
        "SEQ-COMMANDE",
    )
    assert doc.fields == {"part": "diagram", "readable": True}
    assert (found.keys, found.refs) == ([f"path:{MMD}", "sequence:SEQ-COMMANDE"], [])
    # Le texte exact, pour la liste (fins de ligne du fichier comprises).
    crlf = CONTRACT.replace("\n", "\r\n")
    assert index_file(MMD, crlf.encode()).facts == {SEQUENCE_FACT: crlf}
    # Pas un sequenceDiagram, pas en UTF-8 : le document reste, illisible.
    assert index_file(MMD, b"flowchart LR\n").documents[0].fields["readable"] is False
    binary = index_file(MMD, b"\xff\xfe")
    assert binary.documents[0].fields["readable"] is False
    assert binary.facts == {SEQUENCE_FACT: None}


def test_l_annexe_porte_le_nom_l_objet_detaille_et_les_references() -> None:
    found = index_file(EXTEND, LINKED.encode())
    [doc] = found.documents
    assert (doc.document_type, doc.identity, doc.name) == (
        "sequence",
        {"key": "SEQ-COMMANDE"},
        "Passage de commande",
    )
    assert doc.fields == {
        "part": "annex",
        "readable": True,
        "detail_of": "interaction-applicative/INT-COMMANDE",
    }
    # Une annexe seule n'est pas une séquence : la clé reste au diagramme.
    assert found.keys == [f"path:{EXTEND}"]
    # L'objet détaillé, les objets liés au diagramme, puis les liens des items, sans doublon.
    assert found.refs == [
        "carto_objet:interaction-applicative/INT-COMMANDE",
        "carto_objet:application/APP-ERP",
        "carto_objet:application/APP-BOUTIQUE",
        "carto_objet:flux/FLX-COMMANDE",
    ]
    assert found.facts == {SEQUENCE_FACT: LINKED}
    # Les anciennes clés `objet` et `flux` sont lues comme la référence équivalente ; une
    # clé seule cite l'objet comme une extrémité de relation écrite en clé seule.
    legacy = index_file(EXTEND, LEGACY_ANNEX.encode())
    assert "carto_objet:flux/FLX-COMMANDE" in legacy.refs
    assert index_file(EXTEND, b"items:\n  C:\n    objet: APP-BOUTIQUE\n").refs == [
        "carto_objet:*/APP-BOUTIQUE"
    ]


def test_annexe_illisible_ou_fichier_hors_rangement() -> None:
    broken = index_file(EXTEND, b"items: [ouvert\n")
    [doc] = broken.documents
    assert (doc.name, doc.fields, broken.refs) == (
        "SEQ-COMMANDE",
        {"part": "annex", "readable": False},
        [],
    )
    # Un sous-dossier ou une autre extension ne sont pas des séquences (`list_sequences`).
    assert index_file("cartographie/sequences/x/seq-a.mmd", CONTRACT.encode()).documents == []
    assert index_file("cartographie/sequences/seq-a.mermaid", CONTRACT.encode()).documents == []


def _snapshot(base: Path) -> Snapshot:
    """La vue de l'index d'une copie de travail : chaque fichier indexé par `index_file`,
    les faits de ceux de `cartographie/sequences/` (le préfixe que lit la liste)."""
    docs, files = [], {}
    for file in sorted(base.rglob("*")):
        if not file.is_file():
            continue
        rel, data = file.relative_to(base).as_posix(), file.read_bytes()
        found, blob = index_file(rel, data), git_blob_sha(data)
        docs += [
            IndexedDoc(rel, blob, d.document_type, d.identity, d.name, d.fields)
            for d in found.documents
        ]
        if rel.startswith("cartographie/sequences/"):
            files[rel] = (blob, found.facts)
    return Snapshot(tuple(docs), files)


def test_la_liste_par_l_index_est_celle_des_fichiers(root: Path) -> None:  # noqa: F811
    """`list_documents` lit les séquences dans l'index : mêmes éléments, mêmes champs de
    la vignette, même version (celle de read_document, qui couvre les deux fichiers)."""
    assert resolve_document_type("sequence").index_lister is lists.sequences_indexed
    _put(root, "SEQ-COMMANDE", CONTRACT, ANNEX)
    _put(root, "SEQ-ANCIENNE", CONTRACT, LEGACY_ANNEX)
    _put(root, "SEQ-SEULE", CONTRACT, None)
    _put(root, "SEQ-FIN-DE-LIGNE", CONTRACT.replace("\n", "\r\n"), ANNEX.replace("\n", "\r\n"))
    _put(root, "SEQ-ANNEXE-CASSEE", CONTRACT, "items: [ouvert\n")
    _put(root, "SEQ-PAS-MERMAID", "flowchart LR\n", ANNEX)
    snap = _snapshot(root)
    every = ListQuery({}, {})
    from_files = lists.sequences(root, every)
    assert len(from_files) == 6
    assert lists.sequences_indexed(snap, every) == from_files
    named = {i.identity["key"]: i for i in from_files}
    assert named["SEQ-COMMANDE"].name == "Passage de commande"
    assert named["SEQ-COMMANDE"].related == ("cartographie/sequences/seq-commande.extend.yaml",)
    assert named["SEQ-FIN-DE-LIGNE"].version != named["SEQ-COMMANDE"].version
    assert named["SEQ-PAS-MERMAID"].summary == {"readable": False}


@pytest.mark.parametrize(
    ("wanted", "keys"),
    [
        ("INT-COMMANDE", ["SEQ-ANCIENNE", "SEQ-COMMANDE"]),
        ("interaction-applicative/INT-COMMANDE", ["SEQ-ANCIENNE", "SEQ-COMMANDE"]),
        ("INT-ACCUEIL", []),
        ("INT-INCONNUE", []),
    ],
)
def test_le_filtre_detail_of_par_l_index(root: Path, wanted: str, keys: list[str]) -> None:  # noqa: F811
    _put(root, "SEQ-COMMANDE", CONTRACT, ANNEX)
    _put(root, "SEQ-ANCIENNE", CONTRACT, LEGACY_ANNEX)
    _put(root, "SEQ-SEULE", CONTRACT, None)
    query = ListQuery({}, {"detail_of": wanted})
    indexed = lists.sequences_indexed(_snapshot(root), query)
    assert indexed == lists.sequences(root, query)
    assert sorted(i.identity["key"] for i in indexed) == keys
