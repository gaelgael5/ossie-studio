"""PDF d'une version de contrat de fichiers (ticket docflow 93a2df79) : contenu, tableaux
longs, caractères, sections vides, PDF stable d'une version figée, « Brouillon », formats
sans PDF et temps de génération. Fichiers seulement (`tmp_path`), aucune base ; la route
est dans `test_contrats_pdf_api.py`.

L'exemple est celui du ticket, abstrait et inventé : « Contrat de test », versions `1.0` et
`1.1`, `FICHIER_B` où `TypeLigne` (TYPE_1 à TYPE_4) commande les autres colonnes et où
`Attributs` porte des paires `CLE=VALEUR` séparées par `|`, `FICHIER_A` sans colonne qui
commande."""

from __future__ import annotations

import io
import time
from dataclasses import replace
from pathlib import Path

import pytest
from pypdf import PdfReader

from ossie_studio.contrats.files import (
    create_files_version,
    set_version_note,
    update_spec,
)
from ossie_studio.contrats.files_model import (
    Cell,
    Column,
    DataFile,
    FilesSpec,
    ListValue,
    Party,
    Rule,
    ValueList,
)
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    FORMATS,
    Contract,
    ContractDocument,
    add_document,
    document_path,
    read_contract,
    save_contract,
    save_document_text,
)
from ossie_studio.contrats.pdf import (
    RENDERERS,
    WITHOUT_PDF,
    PdfDocument,
    PdfSource,
    pdf_documents,
    pdf_renderer,
    render_pdf,
)
from ossie_studio.contrats.pdf.files import files_pdf_content, files_pdf_reader
from ossie_studio.contrats.raw import RawContracts
from tests.test_contrats_files import KEY, LATER, NOW, SPEC, _create

LONG_VALUE = "CLE_A=X|CLE_B=12.5|CLE_C=AB1234"
SPECIAL = 'Accents é ü, barre |, antislash \\, point-virgule ;, guillemet "'
GUIDE = (
    "# Principes\n\nLes fichiers sont déposés chaque jour.\n\n"
    "| Jour | Heure |\n|---|---|\n| lundi | 06:00 |\n\n"
    '<img src="file:///etc/passwd"> reste du texte.\n'
)


def _v11(spec: FilesSpec) -> FilesSpec:
    """`1.1` : l'exemple de valeur longue et les caractères spéciaux dans `FICHIER_B`."""
    [file_a, file_b] = spec.files
    columns = tuple(
        replace(c, example=LONG_VALUE, description=SPECIAL) if c.name == "Attributs" else c
        for c in file_b.columns
    )
    return replace(spec, files=(file_a, replace(file_b, columns=columns)))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Versions `1.0` (figée) et `1.1`, chacune avec sa note, et un document."""
    _create(tmp_path)
    create_files_version(tmp_path, KEY, "1.0", now=NOW)
    update_spec(tmp_path, KEY, "1.0", lambda _spec: SPEC, now=NOW)
    set_version_note(tmp_path, KEY, "1.0", "Première diffusion aux partenaires.", now=NOW)
    create_files_version(tmp_path, KEY, "1.1", now=LATER)
    update_spec(tmp_path, KEY, "1.1", _v11, now=LATER)
    set_version_note(tmp_path, KEY, "1.1", "Ajout de CLE_C.", now=LATER)
    add_document(tmp_path, RawContracts(), KEY, ContractDocument("guide", "Guide d'échange"))
    save_document_text(tmp_path, KEY, "guide", GUIDE)
    return tmp_path


def _contract(root: Path, key: str = KEY) -> Contract:
    found = read_contract(root, key)
    assert found is not None
    return found


def _render(root: Path, name: str = "1.1", *, draft: bool = False, key: str = KEY) -> bytes:
    contract = _contract(root, key)
    version = contract.version(name)
    assert version is not None
    documents = tuple(
        PdfDocument(
            d.subject,
            (root / document_path(contract.domain, contract.key, d.key)).read_text("utf-8"),
        )
        for d in pdf_documents(contract, name)
    )
    content = files_pdf_content(root, contract, name)
    return render_pdf(PdfSource(contract, version, content, documents, draft))


def _pages(pdf: bytes) -> list[str]:
    """Le texte de chaque page : du texte sélectionnable, pas une image."""
    return [page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages]


def _compact(text: str) -> str:
    """Sans espaces ni retours : une valeur coupée en fin de ligne se retrouve entière."""
    return "".join(text.split())


# --- Critère 1 : les six parties, dans l'ordre, en texte --------------------------------------


def test_les_six_parties_dans_l_ordre(root: Path) -> None:
    pages = _pages(_render(root))
    title = pages[0]
    for expected in ("Contrat de test", "Version 1.1", "09/12/2026 à 08:30 UTC", "Partie A",
                     "Partie B", "Parties"):  # fmt: skip
        assert expected in title, expected
    text = "\n".join(pages)
    order = [
        "Historique des versions",
        "Première diffusion aux partenaires.",
        "FICHIER_A",
        "FICHIER_B",
        "Règles par valeur de TypeLigne",
        "TypeLigne = TYPE_1",
        "TypeLigne = TYPE_2",
        "TypeLigne = TYPE_3",
        "TypeLigne = TYPE_4",
        "Listes de valeurs",
        "Catalogues de clés",
        "Documents",
        "Les fichiers sont déposés chaque jour.",
    ]
    positions = [text.index(item, text.index("Historique des versions")) for item in order]
    assert positions == sorted(positions)
    # Historique : les deux versions, la plus récente d'abord, chacune avec sa note.
    history = text[text.index("Historique des versions") : text.index("FICHIER_A")]
    assert history.index("Ajout de CLE_C.") < history.index("Première diffusion")
    # Fichier : forme et colonnes ; section par valeur : partie, obligation, valeurs, clés.
    assert "Fichier à séparateur" in text
    assert "Obligationpardéfaut" in _compact(text)
    assert "Émise par Partie A" in text
    assert "Doit rester vide" in text
    assert "C1, C2" in text
    assert "CLE_A, CLE_B" in text
    assert "Toutes (Codes)" in text
    # Catalogue : chaque clé avec le format de sa valeur.
    assert "[A-Z]{2}[0-9]{4}" in text
    assert "Rattachée à : FICHIER_B · Code" in text


def test_un_document_est_rendu_depuis_son_markdown_sans_html(root: Path) -> None:
    text = "\n".join(_pages(_render(root)))
    documents = text[text.index("Guide d'échange") :]
    assert "Principes" in documents
    assert "lundi" in documents
    # Le HTML écrit dans le markdown reste du texte : rien n'est chargé.
    assert '<img src="file:///etc/passwd"> reste du texte.' in documents


# --- Critère 2 : un tableau long continue en répétant son en-tête, rien n'est tronqué --------


def test_tableau_long_sur_plusieurs_pages(root: Path) -> None:
    names = [f"COLONNE_{n:02d}" for n in range(1, 91)]
    long_file = DataFile(
        key="fichier-long",
        name="FICHIER_LONG",
        columns=tuple(Column(n, example=LONG_VALUE, description=SPECIAL) for n in names),
    )
    update_spec(root, KEY, "1.1", lambda s: replace(s, files=(*s.files, long_file)), now=LATER)
    pages = _pages(_render(root))
    holding = [i for i, page in enumerate(pages) if any(n in page for n in names)]
    assert len(holding) >= 2
    for i in holding:
        assert "Obligationpardéfaut" in _compact(pages[i]), f"page {i + 1} sans en-tête"
    compact = _compact("\n".join(pages[i] for i in holding))
    for name in names:
        assert name in compact, name
    assert compact.count(_compact(LONG_VALUE)) == len(names)


# --- Critère 3 : caractères accentués et spéciaux ---------------------------------------------


def test_caracteres_accentues_et_speciaux(root: Path) -> None:
    text = "\n".join(_pages(_render(root)))
    assert _compact(SPECIAL) in _compact(text)
    assert _compact(LONG_VALUE) in _compact(text)


# --- Critère 4 : aucune section vide ----------------------------------------------------------


def test_aucune_section_vide(tmp_path: Path) -> None:
    contract = Contract(key="CTR-SIMPLE", name="Contrat simple", format=FORMAT_FILES,
                        domain="tests")  # fmt: skip
    assert save_contract(tmp_path, contract, create=True) == []
    create_files_version(tmp_path, "CTR-SIMPLE", "1.0", now=NOW)
    [file_a, _file_b] = SPEC.files
    simple = FilesSpec(parties=SPEC.parties, files=(file_a,))
    update_spec(tmp_path, "CTR-SIMPLE", "1.0", lambda _spec: simple, now=NOW)
    text = "\n".join(_pages(_render(tmp_path, "1.0", key="CTR-SIMPLE")))
    assert "FICHIER_A" in text
    for absent in ("Règles par valeur", "Listes de valeurs", "Catalogues de clés", "Documents"):
        assert absent not in text, absent


def test_un_fichier_sans_colonne_qui_commande_n_a_pas_de_sections_par_valeur(
    root: Path,
) -> None:
    text = "\n".join(_pages(_render(root)))
    assert text.count("Règles par valeur de") == 1
    file_a = text[text.index("FICHIER_A (fichier-a)") : text.index("FICHIER_B (fichier-b)")]
    assert "Règles par valeur" not in file_a


# --- Critère 5 : le PDF d'une version figée ne change pas -------------------------------------


def test_le_pdf_d_une_version_figee_est_le_meme_a_chaque_fois(root: Path) -> None:
    first = _render(root, "1.0")
    assert _render(root, "1.0") == first
    # La dernière version bouge : le PDF de la version figée, non.
    update_spec(root, KEY, "1.1", lambda s: replace(s, parties=(*s.parties, Party("partie-c"))),
                now="2026-12-10T09:00:00Z")  # fmt: skip
    set_version_note(root, KEY, "1.1", "Note réécrite.", now="2026-12-10T09:00:00Z")
    assert _render(root, "1.0") == first
    history = "\n".join(_pages(first))
    assert "Ajout de CLE_C." not in history
    assert "08/12/2026 à 10:00 UTC" in history


# --- Critère 6 : « Brouillon » sur chaque page ------------------------------------------------


def test_brouillon_sur_chaque_page(root: Path) -> None:
    pages = _pages(_render(root, draft=True))
    assert len(pages) > 3
    for rank, page in enumerate(pages, start=1):
        assert "Brouillon" in page, f"page {rank}"
    assert all("Brouillon" not in page for page in _pages(_render(root)))


# --- Critère 8 : un format sans rendu n'a pas de PDF ; un autre rendu s'inscrit à part --------
# (OpenAPI, GraphQL, WSDL puis Avro se sont inscrits depuis : tickets 4fe25600, 9a218c2b,
# 48c488ed et c25b606e. Les contrats de messages n'ont pas de PDF, voulu ainsi : `WITHOUT_PDF`,
# ticket bd6228f5. Un format ajouté sans rendu ni place dans `WITHOUT_PDF` fait échouer ce
# test.)


def test_chaque_format_a_son_rendu_ou_est_declare_sans() -> None:
    assert set(RENDERERS) | WITHOUT_PDF == set(FORMATS)
    assert not set(RENDERERS) & WITHOUT_PDF
    for fmt in WITHOUT_PDF:
        assert pdf_renderer(Contract(key="CTR-X", name="X", format=fmt)) is None
    assert pdf_renderer(Contract(key="CTR-API", name="API", format="protobuf")) is None
    assert pdf_renderer(Contract(key=KEY, name="F", format=FORMAT_FILES)) is files_pdf_reader


# --- Critère 9 : 15 valeurs, 20 colonnes, en quelques secondes -------------------------------


def test_quinze_valeurs_vingt_colonnes_en_quelques_secondes(tmp_path: Path) -> None:
    contract = Contract(key="CTR-GRAND", name="Grand contrat", format=FORMAT_FILES,
                        domain="tests")  # fmt: skip
    assert save_contract(tmp_path, contract, create=True) == []
    create_files_version(tmp_path, "CTR-GRAND", "1.0", now=NOW)
    types = ValueList("types", "Types", values=tuple(ListValue(f"TYPE_{n}") for n in range(1, 16)))
    columns = (
        Column("Type", obligation="obligatoire", list_key="types"),
        *(Column(f"Colonne {n}", length=20, description=SPECIAL) for n in range(2, 21)),
    )
    rules = tuple(
        Rule(
            f"TYPE_{n}",
            emitter="partie-a",
            description="Règle de la valeur.",
            cells=tuple(
                Cell(c.name, obligation="obligatoire", note="Note de la case.") for c in columns[1:]
            ),
        )
        for n in range(1, 16)
    )
    big = FilesSpec(
        parties=SPEC.parties,
        files=(DataFile("grand", "GRAND", columns=columns, controlled_by="Type", rules=rules),),
        lists=(types,),
    )
    update_spec(tmp_path, "CTR-GRAND", "1.0", lambda _spec: big, now=NOW)
    started = time.monotonic()
    pdf = _render(tmp_path, "1.0", key="CTR-GRAND")
    elapsed = time.monotonic() - started
    assert "Type = TYPE_15" in "\n".join(_pages(pdf))
    assert elapsed < 10, f"{elapsed:.1f} s"
