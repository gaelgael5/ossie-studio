"""Métadonnées des colonnes d'un contrat de fichiers (epic 5be349e8, ticket f48544d8) : le
fichier dédié, les écritures qui le font suivre, et la règle de publication. Fichiers
seulement (`tmp_path`), aucune base.

L'exemple est inventé : le contrat d'échange d'une librairie, un fichier `livres` dont la
colonne `Auteur` vise un objet de la cartographie, une définition et un référentiel."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.contrats.column_metadata import (
    ColumnMetadata,
    Metadata,
    checked_items,
    dump_metadata,
    file_read_metadata,
    metadata_path,
    parse_metadata,
)
from ossie_studio.contrats.files import (
    create_files_version,
    drop_column,
    drop_file,
    put_column,
    update_spec,
)
from ossie_studio.contrats.files_model import Column, DataFile, FilesSpec, Party, Shape
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    Contract,
    ContractError,
    contract_files,
    read_contract,
    remove_version,
    save_contract,
)
from ossie_studio.contrats.metadata_rules import ContractMetadataRule
from ossie_studio.contrats.metadata_targets import reference_choices

KEY = "CTR-LIVRES"
NOW = "2026-12-15T09:00:00Z"
LATER = "2026-12-15T10:00:00Z"

AUTHOR = Metadata("reference", "objet", "auteur/AUT-01")
TERM = Metadata("reference", "definition", "isbn")
COUNTRIES = Metadata("reference", "referentiel", "pays")

_BOOKS = DataFile(
    key="livres",
    name="LIVRES",
    emitters=("editeur",),
    shape=Shape(separator=";", encoding="utf-8"),
    columns=(Column("Isbn"), Column("Auteur"), Column("Titre")),
)
SPEC = FilesSpec(parties=(Party("editeur", "Éditeur"),), files=(_BOOKS,))

_TARGETS = {
    "cartographie/types/auteur.schema.yaml": (
        "title: Auteur\nx-archimate: BusinessActor\ntype: object\n"
    ),
    "cartographie/objets/auteur/aut-01.yaml": "cle: AUT-01\ntype: auteur\nnom: Auteur invité\n",
    "definitions/isbn.yaml": "cle: isbn\nterme: ISBN\ndefinition: Numéro d'un livre.\n",
    "referentiels/pays/modele.schema.yaml": "title: Pays\ntype: object\n",
}


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _contract(root: Path) -> Contract:
    found = read_contract(root, KEY)
    assert found is not None
    return found


@pytest.fixture
def root(tmp_path: Path) -> Path:
    contract = Contract(key=KEY, name="Échanges librairie", format=FORMAT_FILES, domain="librairie")
    assert save_contract(tmp_path, contract, create=True) == []
    create_files_version(tmp_path, KEY, "v1", now=NOW)
    update_spec(tmp_path, KEY, "v1", lambda _spec: SPEC, now=NOW)
    _write(tmp_path, _TARGETS)
    return tmp_path


def _put(root: Path, column: str, items: tuple[Metadata, ...], version: str = "v1") -> None:
    update_spec(
        root, KEY, version, lambda spec: spec, now=LATER,
        metadata=lambda m: m.put(version, "livres", column, items),
    )  # fmt: skip


def _findings(root: Path) -> list[tuple[str, str, dict[str, str]]]:
    return [(f.level, f.message_code, f.args) for f in ContractMetadataRule().check(root)]


# --- Le fichier dédié -------------------------------------------------------------------------


def test_sans_metadonnee_aucun_fichier_et_contenu_inchange(root: Path) -> None:
    before = {rel: (root / rel).read_bytes() for rel in contract_files(root, "librairie", KEY)}
    update_spec(root, KEY, "v1", lambda s: put_column(s, "livres", Column("Prix")), now=LATER)
    _put(root, "Auteur", (AUTHOR,))
    _put(root, "Auteur", ())
    after = {rel: (root / rel).read_bytes() for rel in contract_files(root, "librairie", KEY)}
    assert metadata_path(_contract(root)) not in after
    assert set(after) == set(before)
    assert (
        after["contrats/librairie.ctr-livres.v1.fichiers.yaml"]
        != before["contrats/librairie.ctr-livres.v1.fichiers.yaml"]
    )  # la colonne Prix est bien écrite, dans le seul fichier du contenu


def test_trois_references_relues_et_ecriture_deterministe(root: Path) -> None:
    content = (root / "contrats/librairie.ctr-livres.v1.fichiers.yaml").read_bytes()
    _put(root, "Auteur", (AUTHOR, TERM, COUNTRIES))
    assert (root / "contrats/librairie.ctr-livres.v1.fichiers.yaml").read_bytes() == content
    read = file_read_metadata(root, _contract(root))
    assert read.of("v1", "livres", "Auteur") == (AUTHOR, TERM, COUNTRIES)
    assert (root / metadata_path(_contract(root))).read_text(encoding="utf-8") == (
        "colonnes:\n"
        "- version: v1\n"
        "  fichier: livres\n"
        "  colonne: Auteur\n"
        "  metadonnees:\n"
        "  - type: reference\n"
        "    cible: objet\n"
        "    ref: auteur/AUT-01\n"
        "  - type: reference\n"
        "    cible: definition\n"
        "    ref: isbn\n"
        "  - type: reference\n"
        "    cible: referentiel\n"
        "    ref: pays\n"
    )
    # Deux ordres d'écriture, mêmes octets : les colonnes sont rangées.
    one = (
        ColumnMetadata()
        .put("v1", "livres", "Titre", (TERM,))
        .put("v1", "livres", "Auteur", (AUTHOR,))
    )
    two = (
        ColumnMetadata()
        .put("v1", "livres", "Auteur", (AUTHOR,))
        .put("v1", "livres", "Titre", (TERM,))
    )
    assert dump_metadata(one) == dump_metadata(two)
    assert parse_metadata(dump_metadata(one)) == one
    # Un fichier retouché à la main, colonnes dans le désordre, se réécrit rangé.
    unsorted = parse_metadata(
        "colonnes:\n"
        "- {version: v1, fichier: livres, colonne: Titre, metadonnees: "
        "[{type: reference, cible: definition, ref: isbn}]}\n"
        "- {version: v1, fichier: livres, colonne: Auteur, metadonnees: "
        "[{type: reference, cible: objet, ref: auteur/AUT-01}]}\n"
    )
    assert dump_metadata(unsorted) == dump_metadata(one)


def test_renommer_garde_retirer_retire(root: Path) -> None:
    _put(root, "Auteur", (AUTHOR,))
    _put(root, "Titre", (TERM,))
    update_spec(
        root, KEY, "v1",
        lambda s: put_column(s, "livres", Column("Auteur principal"), previous="Auteur"),
        now=LATER,
        metadata=lambda m: m.renamed("v1", "livres", "Auteur", "Auteur principal"),
    )  # fmt: skip
    read = file_read_metadata(root, _contract(root))
    assert read.of("v1", "livres", "Auteur principal") == (AUTHOR,)
    assert read.of("v1", "livres", "Auteur") == ()
    update_spec(root, KEY, "v1", lambda s: drop_column(s, "livres", "Auteur principal"), now=LATER)
    assert file_read_metadata(root, _contract(root)).of("v1", "livres", "Auteur principal") == ()
    assert file_read_metadata(root, _contract(root)).of("v1", "livres", "Titre") == (TERM,)
    update_spec(root, KEY, "v1", lambda s: drop_file(s, "livres"), now=LATER)
    assert not (root / metadata_path(_contract(root))).exists()


def test_nouvelle_version_recopie_retrait_de_version_retire(root: Path) -> None:
    _put(root, "Auteur", (AUTHOR, TERM))
    create_files_version(root, KEY, "v2", now=LATER)
    read = file_read_metadata(root, _contract(root))
    assert read.of("v2", "livres", "Auteur") == (AUTHOR, TERM)
    assert read.of("v1", "livres", "Auteur") == (AUTHOR, TERM)
    remove_version(root, KEY, "v2")
    read = file_read_metadata(root, _contract(root))
    assert read.of("v2", "livres", "Auteur") == ()
    assert read.of("v1", "livres", "Auteur") == (AUTHOR, TERM)


@pytest.mark.parametrize(
    "item",
    [
        Metadata("etiquette", "objet", "auteur/AUT-01"),
        Metadata("reference", "page", "x"),
        Metadata("reference", "objet", "AUT-01"),
        Metadata("reference", "dataset", "livres"),
        Metadata("reference", "definition", " isbn"),
    ],
)
def test_metadonnee_mal_formee_refusee(item: Metadata) -> None:
    with pytest.raises(ContractError) as exc:
        checked_items((item,), "livres · Auteur")
    assert exc.value.code == "contract_metadata_invalid"


def test_fichier_illisible_refuse_l_ecriture_sans_empecher_le_reste(root: Path) -> None:
    rel = metadata_path(_contract(root))
    (root / rel).write_text("colonnes: [illisible\n", encoding="utf-8")
    with pytest.raises(ContractError) as exc:
        _put(root, "Auteur", (AUTHOR,))
    assert exc.value.code == "contract_metadata_unreadable"
    # Retirer une colonne passe, le fichier reste tel quel (signalé à la publication).
    update_spec(root, KEY, "v1", lambda s: drop_column(s, "livres", "Titre"), now=LATER)
    assert (root / rel).read_text(encoding="utf-8") == "colonnes: [illisible\n"


# --- Règle de publication ---------------------------------------------------------------------


def test_publication_cible_supprimee_bloque_puis_reference_retiree(root: Path) -> None:
    _put(root, "Auteur", (AUTHOR, TERM, COUNTRIES))
    assert _findings(root) == []
    (root / "cartographie/objets/auteur/aut-01.yaml").unlink()
    found = _findings(root)
    assert found == [
        (
            "error",
            "contract_metadata_target_unknown",
            {"contract": KEY, "version": "v1", "file": "livres", "column": "Auteur",
             "kind": "objet", "target": "auteur/AUT-01"},
        )
    ]  # fmt: skip
    assert {f.path for f in ContractMetadataRule().check(root)} == {
        "contrats/librairie.ctr-livres.metadonnees.yaml"
    }
    _put(root, "Auteur", (TERM, COUNTRIES))
    assert _findings(root) == []


def test_publication_chaque_genre_de_cible_absente(root: Path) -> None:
    absent = (
        Metadata("reference", "referentiel", "devises"),
        Metadata("reference", "definition", "ean"),
        Metadata("reference", "dataset", "catalogue/livres"),
        Metadata("reference", "modele", "vue-generale"),
    )
    _put(root, "Titre", absent)
    assert [(code, args["kind"]) for _l, code, args in _findings(root)] == [
        ("contract_metadata_target_unknown", "referentiel"),
        ("contract_metadata_target_unknown", "definition"),
        ("contract_metadata_target_unknown", "dataset"),
        ("contract_metadata_target_unknown", "modele"),
    ]


def test_publication_fichier_retouche_a_la_main(root: Path) -> None:
    rel = metadata_path(_contract(root))
    (root / rel).write_text("colonnes: [illisible\n", encoding="utf-8")
    assert [(lvl, code) for lvl, code, _a in _findings(root)] == [
        ("error", "contract_metadata_unreadable")
    ]
    (root / rel).write_text(
        "colonnes:\n"
        "- version: v1\n  fichier: livres\n  colonne: Disparue\n"
        "  metadonnees:\n  - type: reference\n    cible: definition\n    ref: isbn\n"
        "- version: v1\n  fichier: livres\n  colonne: Auteur\n"
        "  metadonnees:\n  - type: etiquette\n",
        encoding="utf-8",
    )
    assert [(lvl, code, a.get("column")) for lvl, code, a in _findings(root)] == [
        ("warning", "contract_metadata_column_unknown", "Disparue"),
        ("error", "contract_metadata_invalid", "Auteur"),
    ]


# --- Ce que l'écran propose -------------------------------------------------------------------


def test_cibles_proposees_selon_les_droits(root: Path) -> None:
    every = reference_choices(
        root, {"referentiels:read", "definitions:read", "cartographie:read", "curation:read"}
    )
    assert every["kinds"] == ["referentiel", "definition", "objet", "dataset", "modele"]
    assert every["types"] == [{"slug": "auteur", "title": "Auteur"}]
    assert {(c["kind"], c["ref"], c["label"]) for c in every["choices"]} == {
        ("referentiel", "pays", "Pays"),
        ("definition", "isbn", "ISBN"),
        ("objet", "auteur/AUT-01", "Auteur invité"),
    }
    only = reference_choices(root, {"definitions:read"})
    assert only["kinds"] == ["definition"]
    assert only["types"] == []
    assert [c["ref"] for c in only["choices"]] == ["isbn"]
