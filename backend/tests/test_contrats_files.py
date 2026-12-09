"""Contrat de fichiers (ticket docflow dd1813f8) : format, contrôles à la lecture, versions
figées et écritures. Fichiers seulement (`tmp_path`), aucune base.

L'exemple est celui du ticket, abstrait et inventé (la demande est générique) : un « Contrat
de test » entre « Partie A » et « Partie B », deux fichiers, dont `FICHIER_B` où `TypeLigne`
commande les autres colonnes."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ossie_studio.contrats.files import (
    copy_rule,
    create_files_version,
    drop_column,
    drop_list,
    drop_party,
    move_column,
    put_column,
    put_file,
    put_list,
    put_party,
    put_rule,
    read_version_spec,
    set_control,
    set_version_note,
    update_spec,
)
from ossie_studio.contrats.files_model import (
    CatalogKey,
    Cell,
    Column,
    DataFile,
    FilesSpec,
    ListValue,
    Multiple,
    Party,
    Rule,
    Shape,
    ValueList,
    dump_files,
    parse_files,
)
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    Contract,
    ContractDocument,
    ContractError,
    add_document,
    check_contract,
    contract_file,
    contract_files,
    deposit_version,
    dump_contract,
    expose_version,
    move_contract,
    parse_contract,
    read_contract,
    read_contracts,
    remove_version,
    save_contract,
    save_document_text,
)
from ossie_studio.contrats.raw import RawContracts

KEY = "CTR-TEST"
NOW = "2026-12-08T10:00:00Z"
LATER = "2026-12-09T08:30:00Z"

_FICHIER_B = DataFile(
    key="fichier-b",
    name="FICHIER_B",
    description="Les lignes échangées entre les deux parties.",
    emitters=("partie-a", "partie-b"),
    name_pattern="FICHIER_B_<AAAAMMJJ>_<NNN>.csv",
    shape=Shape(separator=",", encoding="utf-8", bom=True, header=True, quote='"', escape='"'),
    columns=(
        Column("Identifiant", length=40, obligation="obligatoire"),
        Column("TypeLigne", length=20, obligation="obligatoire", list_key="type-ligne"),
        Column("Code", length=10, list_key="codes"),
        Column("Horodatage", type="date-heure", length=20, format="YYYY-MM-DDTHH:MM:SSZ"),
        Column(
            "Attributs",
            length=255,
            multiple=Multiple(
                separator="|",
                pair="=",
                keys=(
                    CatalogKey("CLE_A", list_key="valeurs-a"),
                    CatalogKey("CLE_B", type="decimal", format="12.5"),
                    CatalogKey("CLE_C", format="[A-Z]{2}[0-9]{4}"),
                ),
            ),
        ),
        Column("Commentaire", length=100, example='"Texte, avec virgule"'),
    ),
    controlled_by="TypeLigne",
    rules=(
        Rule(
            "TYPE_2",
            emitter="partie-a",
            cells=(
                Cell("Code", obligation="vide"),
                Cell("Attributs", keys=("CLE_A", "CLE_B")),
            ),
        ),
        Rule(
            "TYPE_4",
            emitter="partie-b",
            cells=(
                Cell("Code", obligation="obligatoire", values=("C1", "C2")),
                Cell("Attributs", obligation="vide"),
            ),
        ),
    ),
)
_FICHIER_A = DataFile(
    key="fichier-a",
    name="FICHIER_A",
    emitters=("partie-a",),
    columns=(Column("Identifiant"), Column("Date", type="date"), Column("Valeur", type="decimal")),
)
SPEC = FilesSpec(
    parties=(Party("partie-a", "Partie A"), Party("partie-b", "Partie B")),
    files=(_FICHIER_A, _FICHIER_B),
    lists=(
        ValueList(
            "type-ligne",
            "Type de ligne",
            values=tuple(ListValue(v) for v in ("TYPE_1", "TYPE_2", "TYPE_3", "TYPE_4")),
        ),
        ValueList(
            "codes",
            "Codes",
            values=(
                ListValue("C1", "Premier code"),
                ListValue("C2"),
                ListValue("C3"),
            ),
        ),
        ValueList("valeurs-a", "Valeurs de CLE_A", values=(ListValue("X"), ListValue("Y"))),
    ),
)


def _create(root: Path, domain: str = "tests") -> None:
    contract = Contract(key=KEY, name="Contrat de test", format=FORMAT_FILES, domain=domain)
    assert save_contract(root, contract, create=True) == []


def _contract(root: Path) -> Contract:
    found = read_contract(root, KEY)
    assert found is not None
    return found


def _codes(root: Path) -> list[str]:
    return [p.code for p in check_contract(root, _contract(root))]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """L'exemple de référence, écrit par les écritures : version `1.0`."""
    _create(tmp_path)
    create_files_version(tmp_path, KEY, "1.0", now=NOW)
    update_spec(tmp_path, KEY, "1.0", lambda _spec: SPEC, now=NOW)
    return tmp_path


# --- Critère 1 : écrit, relu sans signalement, réécrit à l'identique --------------------------


def test_exemple_ecrit_relu_sans_signalement_memes_octets(root: Path) -> None:
    contract = _contract(root)
    assert check_contract(root, contract) == []
    content = root / contract_file("tests", KEY, "fichiers/1.0.yaml")
    assert content.name == "tests.ctr-test.1.0.fichiers.yaml"
    text = content.read_text(encoding="utf-8")
    assert parse_files(text) == SPEC
    assert dump_files(parse_files(text)) == text
    manifest = (root / "contrats/tests.ctr-test.contrat.yaml").read_text(encoding="utf-8")
    assert dump_contract(parse_contract(manifest)) == manifest
    assert "contenu: fichiers/1.0.yaml" in manifest
    assert f"mis_a_jour_le: '{NOW}'" in manifest
    assert read_version_spec(root, contract, "1.0") == SPEC
    assert read_contracts(root).problems == []


def test_forme_et_colonnes_ecrites_en_yaml_lisible(root: Path) -> None:
    text = (root / "contrats/tests.ctr-test.1.0.fichiers.yaml").read_text(encoding="utf-8")
    assert "  forme:\n    type: separateur\n    separateur: ','\n    encodage: utf-8\n" in text
    assert "    bom: true\n    entete: true\n" in text
    assert "  commande: TypeLigne\n" in text
    assert "      paire: '='\n" in text


# --- Critère 2 : chaque contrôle signalé avec la clé en cause -------------------------------


def _broken(root: Path, text: str) -> list[tuple[str, str]]:
    (root / "contrats/tests.ctr-test.1.0.fichiers.yaml").write_text(text, encoding="utf-8")
    return [(p.code, p.detail) for p in check_contract(root, _contract(root))]


_BROKEN = """parties:
- cle: partie-a
  nom: Partie A
- cle: Partie A
  nom: Mauvaise clé
fichiers:
- cle: fichier-b
  nom: FICHIER_B
  emetteurs: [partie-z]
  forme: {type: separateur, separateur: '', encodage: klingon}
  colonnes:
  - {nom: Code, type: texte, obligation: facultative, liste: codes}
  - {nom: Code, type: texte, obligation: facultative}
  - {nom: Note, type: chaine, longueur: -3, obligation: parfois, liste: absente}
  - nom: Attributs
    type: texte
    obligation: facultative
    plusieurs:
      separateur: '|'
      paire: '='
      cles: [{cle: K}, {cle: K}]
  commande: Code
  regles:
  - valeur: C9
    emetteur: partie-y
    colonnes:
    - {colonne: Absente}
    - {colonne: Code, valeurs: [C7]}
    - {colonne: Attributs, cles: [Z]}
  - valeur: C1
  - valeur: C1
- cle: fichier-b
  nom: Doublon
  forme: {type: separateur, separateur: ';', encodage: utf-8}
  colonnes: [{nom: X, type: texte, obligation: facultative}]
- cle: fichier-c
  nom: ''
  forme: {type: largeur-fixe}
  colonnes: []
  commande: Inconnue
- cle: fichier-d
  nom: D
  forme: {type: separateur, separateur: ';', encodage: utf-8, guillemet: '""'}
  colonnes: [{nom: Sans, type: texte, obligation: facultative}]
  commande: Sans
listes:
- cle: codes
  nom: Codes
  valeurs: [{valeur: C1}, {valeur: C1}, {valeur: ' C2'}]
- cle: codes
  nom: Doublon
  valeurs: []
"""


def test_chaque_controle_signale_avec_la_cle_le_contrat_reste_lisible(root: Path) -> None:
    found = _broken(root, _BROKEN)
    expected = {
        ("contract_files_key_invalid", "1.0 · Partie A"),
        ("contract_files_duplicate", "1.0 · codes"),
        ("contract_files_duplicate", "1.0 · codes · C1"),
        ("contract_files_value_invalid", "1.0 · codes ·  C2"),
        ("contract_files_duplicate", "1.0 · fichier-b"),
        ("contract_files_party_unknown", "1.0 · fichier-b · partie-z"),
        ("contract_files_separator_missing", "1.0 · fichier-b"),
        ("contract_files_encoding_unknown", "1.0 · fichier-b · klingon"),
        ("contract_files_duplicate", "1.0 · fichier-b · Code"),
        ("contract_files_column_type_unknown", "1.0 · fichier-b · Note · chaine"),
        ("contract_files_length_invalid", "1.0 · fichier-b · Note"),
        ("contract_files_obligation_unknown", "1.0 · fichier-b · Note · parfois"),
        ("contract_files_list_unknown", "1.0 · fichier-b · Note · absente"),
        ("contract_files_duplicate", "1.0 · fichier-b · Attributs · K"),
        ("contract_files_rule_value_unknown", "1.0 · fichier-b · C9"),
        ("contract_files_party_unknown", "1.0 · fichier-b · C9 · partie-y"),
        ("contract_files_rule_column_unknown", "1.0 · fichier-b · C9 · Absente"),
        ("contract_files_value_not_allowed", "1.0 · fichier-b · C9 · Code · C7"),
        ("contract_files_key_not_allowed", "1.0 · fichier-b · C9 · Attributs · Z"),
        ("contract_files_duplicate", "1.0 · fichier-b · C1"),
        ("contract_files_name_missing", "1.0 · fichier-c"),
        ("contract_files_shape_invalid", "1.0 · fichier-c · largeur-fixe"),
        ("contract_files_file_no_column", "1.0 · fichier-c"),
        ("contract_files_control_column_unknown", "1.0 · fichier-c · Inconnue"),
        ("contract_files_shape_invalid", "1.0 · fichier-d"),
        ("contract_files_control_column_no_list", "1.0 · fichier-d · Sans"),
    }
    assert expected <= set(found), expected - set(found)
    # Lisible : le contrat reste dans la liste de l'espace, avec ses problèmes.
    assert read_contracts(root).get(KEY) is not None


def test_regles_sans_colonne_qui_commande_et_cle_sans_paire(root: Path) -> None:
    text = """fichiers:
- cle: f
  nom: F
  forme: {type: separateur, separateur: ';', encodage: utf-8}
  colonnes:
  - nom: L
    type: texte
    obligation: facultative
    plusieurs: {separateur: '', cles: [{cle: K}]}
  regles: [{valeur: X}]
"""
    found = set(_broken(root, text))
    assert ("contract_files_rule_without_control", "1.0 · f") in found
    assert ("contract_files_separator_missing", "1.0 · f · L") in found
    assert ("contract_files_separator_missing", "1.0 · f · L · paire") in found


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("fichiers: [unclosed", "contract_version_content_unreadable"),
        ("- une liste\n", "contract_version_content_unreadable"),
    ],
)
def test_contenu_illisible_signale(root: Path, text: str, code: str) -> None:
    assert code in [c for c, _ in _broken(root, text)]


def test_contenu_absent_ou_mal_place_signale(root: Path) -> None:
    (root / "contrats/tests.ctr-test.1.0.fichiers.yaml").unlink()
    assert _codes(root) == ["contract_version_content_missing"]
    manifest = root / "contrats/tests.ctr-test.contrat.yaml"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text.replace("contenu: fichiers/1.0.yaml", "contenu: ailleurs.yaml"))
    assert _codes(root) == ["contract_version_content_invalid"]
    manifest.write_text(text.replace("contenu: fichiers/1.0.yaml", "fichier: versions/1.0.yaml"))
    assert _codes(root) == ["contract_version_origin_invalid"]


def test_version_en_double_signalee(root: Path) -> None:
    manifest = root / "contrats/tests.ctr-test.contrat.yaml"
    text = manifest.read_text(encoding="utf-8")
    entry = text[text.index("- version:") :]
    manifest.write_text(text + entry)
    assert "contract_version_duplicate" in _codes(root)


def test_une_version_ecrite_dans_un_contrat_d_api_est_signalee(tmp_path: Path) -> None:
    contract = Contract(key="CTR-API", name="API", format="openapi", domain="tests")
    assert save_contract(tmp_path, contract, create=True) == []
    manifest = tmp_path / "contrats/tests.ctr-api.contrat.yaml"
    manifest.write_text(
        manifest.read_text() + "versions:\n- version: v1\n  contenu: fichiers/v1.yaml\n"
    )
    found = read_contract(tmp_path, "CTR-API")
    assert found is not None
    assert [p.code for p in check_contract(tmp_path, found)] == ["contract_version_origin_invalid"]


# --- Critères 3 et 4 : versions — copie, anciennes figées, dernière modifiable --------------


def test_nouvelle_version_copie_tout_l_ancienne_figee_la_nouvelle_modifiable(root: Path) -> None:
    contract = create_files_version(root, KEY, "1.1", now=LATER)
    assert [v.name for v in contract.versions] == ["1.0", "1.1"]
    assert read_version_spec(root, contract, "1.1") == SPEC
    with pytest.raises(ContractError) as exc:
        update_spec(root, KEY, "1.0", lambda s: put_party(s, Party("partie-c")), now=LATER)
    assert (exc.value.code, exc.value.detail) == ("contract_version_frozen", "1.0")
    with pytest.raises(ContractError) as exc:
        set_version_note(root, KEY, "1.0", "trop tard", now=LATER)
    assert exc.value.code == "contract_version_frozen"
    with pytest.raises(ContractError) as exc:
        remove_version(root, KEY, "1.0")
    assert exc.value.code == "contract_version_frozen"
    _contract_after, spec = update_spec(
        root, KEY, "1.1", lambda s: put_party(s, Party("partie-c", "Partie C")), now=LATER
    )
    assert spec.party("partie-c") is not None
    # L'ancienne n'a pas bougé : ni son contenu, ni sa date.
    current = _contract(root)
    assert read_version_spec(root, current, "1.0") == SPEC
    assert current.version("1.0").updated_at == NOW  # type: ignore[union-attr]
    assert current.version("1.1").updated_at == LATER  # type: ignore[union-attr]


def test_la_seule_version_est_la_derniere_elle_reste_modifiable(root: Path) -> None:
    _contract_after, spec = update_spec(
        root, KEY, "1.0", lambda s: put_party(s, Party("partie-c", "Partie C")), now=LATER
    )
    assert spec.party("partie-c") is not None
    assert _contract(root).version("1.0").updated_at == LATER  # type: ignore[union-attr]


def test_note_de_version_sur_la_derniere(root: Path) -> None:
    set_version_note(root, KEY, "1.0", "  Première version.  ", now=LATER)
    version = _contract(root).version("1.0")
    assert version is not None
    assert (version.note, version.updated_at) == ("Première version.", LATER)
    assert check_contract(root, _contract(root)) == []


def test_premiere_version_vide_et_noms_refuses(tmp_path: Path) -> None:
    _create(tmp_path)
    contract = create_files_version(tmp_path, KEY, "v1", now=NOW)
    assert read_version_spec(tmp_path, contract, "v1") == FilesSpec()
    for name, code in (("V 1", "contract_version_name_invalid"), ("v1", "contract_version_taken")):
        with pytest.raises(ContractError) as exc:
            create_files_version(tmp_path, KEY, name, now=NOW)
        assert exc.value.code == code
    assert [v.name for v in _contract(tmp_path).versions] == ["v1"]


def test_retirer_la_derniere_version_supprime_son_contenu(root: Path) -> None:
    create_files_version(root, KEY, "1.1", now=LATER)
    remove_version(root, KEY, "1.1")
    assert not (root / "contrats/tests.ctr-test.1.1.fichiers.yaml").exists()
    assert [v.name for v in _contract(root).versions] == ["1.0"]
    # L'avant-dernière redevient la dernière, donc modifiable.
    update_spec(root, KEY, "1.0", lambda s: put_party(s, Party("partie-c")), now=LATER)


def test_on_ne_depose_ni_n_expose_rien_dans_un_contrat_de_fichiers(root: Path) -> None:
    with pytest.raises(ContractError) as exc:
        deposit_version(root, KEY, "2.0", "contrat.yaml", b"openapi: 3.0.0\n")
    assert exc.value.code == "contract_version_not_depositable"
    with pytest.raises(ContractError) as exc:
        expose_version(root, RawContracts(), _contract(root), "2.0", "src", "api.yaml")
    assert exc.value.code == "contract_version_not_depositable"


def test_ecritures_refusees_sur_un_contrat_d_api(tmp_path: Path) -> None:
    contract = Contract(key="CTR-API", name="API", format="openapi", domain="tests")
    assert save_contract(tmp_path, contract, create=True) == []
    with pytest.raises(ContractError) as exc:
        create_files_version(tmp_path, "CTR-API", "v1", now=NOW)
    assert exc.value.code == "contract_files_format_required"


# --- Critère 5 : les écritures suivent les références ----------------------------------------


def _b(root: Path) -> DataFile:
    found = read_version_spec(root, _contract(root), "1.0").file("fichier-b")
    assert found is not None
    return found


def test_retirer_une_colonne_retire_ses_cases_de_regles(root: Path) -> None:
    update_spec(root, KEY, "1.0", lambda s: drop_column(s, "fichier-b", "Code"), now=LATER)
    data_file = _b(root)
    assert data_file.column("Code") is None
    assert all(c.column != "Code" for r in data_file.rules for c in r.cells)
    assert [r.value for r in data_file.rules] == ["TYPE_2", "TYPE_4"]
    assert check_contract(root, _contract(root)) == []


def test_retirer_la_colonne_qui_commande_retire_les_regles(root: Path) -> None:
    update_spec(root, KEY, "1.0", lambda s: drop_column(s, "fichier-b", "TypeLigne"), now=LATER)
    data_file = _b(root)
    assert (data_file.controlled_by, data_file.rules) == ("", ())


def test_retirer_une_valeur_de_liste_retire_ses_regles_et_les_valeurs_permises(
    root: Path,
) -> None:
    spec = read_version_spec(root, _contract(root), "1.0")
    types = spec.value_list("type-ligne")
    codes = spec.value_list("codes")
    assert types is not None and codes is not None

    def change(s: FilesSpec) -> FilesSpec:
        s = put_list(
            s, replace(types, values=tuple(v for v in types.values if v.value != "TYPE_4"))
        )
        return put_list(s, replace(codes, values=tuple(v for v in codes.values if v.value != "C2")))

    update_spec(root, KEY, "1.0", change, now=LATER)
    data_file = _b(root)
    assert [r.value for r in data_file.rules] == ["TYPE_2"]
    assert check_contract(root, _contract(root)) == []
    # Avec TYPE_4 revenu, sa règle n'est plus là, mais rien d'autre n'a été perdu.
    assert data_file.rule("TYPE_2") == SPEC.files[1].rule("TYPE_2")


def test_renommer_une_colonne_suit_dans_les_regles(root: Path) -> None:
    def change(s: FilesSpec) -> FilesSpec:
        s = put_column(
            s, "fichier-b", Column("Type", length=20, list_key="type-ligne"), previous="TypeLigne"
        )
        return put_column(s, "fichier-b", Column("CodeLigne", list_key="codes"), previous="Code")

    update_spec(root, KEY, "1.0", change, now=LATER)
    data_file = _b(root)
    assert data_file.controlled_by == "Type"
    rule = data_file.rule("TYPE_4")
    assert rule is not None and rule.cell("CodeLigne") == Cell(
        "CodeLigne", obligation="obligatoire", values=("C1", "C2")
    )
    assert check_contract(root, _contract(root)) == []


def test_ajouter_deplacer_une_colonne_l_ordre_suit(root: Path) -> None:
    def change(s: FilesSpec) -> FilesSpec:
        s = move_column(s, "fichier-b", "Attributs", 0)
        s = move_column(s, "fichier-b", "Attributs", 4)
        s = drop_column(s, "fichier-b", "Commentaire")
        return put_column(s, "fichier-b", Column("Commentaire", length=100), position=5)

    update_spec(root, KEY, "1.0", change, now=LATER)
    assert [c.name for c in _b(root).columns] == [
        "Identifiant",
        "TypeLigne",
        "Code",
        "Horodatage",
        "Attributs",
        "Commentaire",
    ]


def test_changer_de_colonne_qui_commande_retire_les_regles(root: Path) -> None:
    update_spec(root, KEY, "1.0", lambda s: set_control(s, "fichier-b", "Code"), now=LATER)
    data_file = _b(root)
    assert (data_file.controlled_by, data_file.rules) == ("Code", ())


def test_copier_les_regles_d_une_valeur_vers_une_autre(root: Path) -> None:
    def change(s: FilesSpec) -> FilesSpec:
        s = put_rule(s, "fichier-b", Rule("TYPE_3", emitter="partie-b"))
        s = copy_rule(s, "fichier-b", "TYPE_2", "TYPE_3")
        rule = s.file("fichier-b").rule("TYPE_3")  # type: ignore[union-attr]
        assert rule is not None
        return put_rule(
            s, "fichier-b", replace(rule, cells=(Cell("Code", obligation="facultative"),))
        )

    update_spec(root, KEY, "1.0", change, now=LATER)
    data_file = _b(root)
    assert data_file.rule("TYPE_3") == Rule(
        "TYPE_3", emitter="partie-b", cells=(Cell("Code", obligation="facultative"),)
    )
    assert data_file.rule("TYPE_2") == SPEC.files[1].rule("TYPE_2")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda s: drop_party(s, "partie-a"), "contract_files_party_unknown"),
        (lambda s: drop_list(s, "codes"), "contract_files_list_unknown"),
        (
            lambda s: set_control(s, "fichier-b", "Identifiant"),
            "contract_files_control_column_no_list",
        ),
        (lambda s: put_column(s, "fichier-b", Column("Code")), "contract_files_duplicate"),
        (lambda s: put_file(s, DataFile("Mauvaise Clé", "X")), "contract_files_key_invalid"),
        (lambda s: put_rule(s, "fichier-b", Rule("TYPE_9")), "contract_files_rule_value_unknown"),
        (lambda s: drop_column(s, "fichier-b", "Absente"), "contract_files_item_not_found"),
        (lambda s: drop_column(s, "inconnu", "Code"), "contract_files_item_not_found"),
    ],
)
def test_ecriture_qui_casserait_le_contenu_refusee_rien_n_est_ecrit(
    root: Path, change: object, code: str
) -> None:
    path = root / "contrats/tests.ctr-test.1.0.fichiers.yaml"
    before = path.read_bytes()
    with pytest.raises(ContractError) as exc:
        update_spec(root, KEY, "1.0", change, now=LATER)  # type: ignore[arg-type]
    assert exc.value.code == code
    assert path.read_bytes() == before
    assert _contract(root).version("1.0").updated_at == NOW  # type: ignore[union-attr]


def test_ajouter_un_fichier_sans_colonne_est_permis_et_signale(root: Path) -> None:
    update_spec(
        root, KEY, "1.0", lambda s: put_file(s, DataFile("fichier-c", "FICHIER_C")), now=LATER
    )
    assert _codes(root) == ["contract_files_file_no_column"]


# --- Critères 6 et 7 : documents, description, changement de domaine ------------------------


def test_document_redige_et_description_comme_un_contrat_d_api(root: Path) -> None:
    contract = replace(_contract(root), description="Échange de lignes **de test**.")
    assert save_contract(root, contract, create=False) == []
    add_document(root, RawContracts(), KEY, ContractDocument("transfert", "Transfert"))
    save_document_text(root, KEY, "transfert", "# Transfert\n\nDépôt quotidien.\n")
    found = _contract(root)
    assert found.description == "Échange de lignes **de test**."
    assert (root / "contrats/tests.ctr-test.transfert.document.md").is_file()
    assert check_contract(root, found) == []


def test_changer_de_domaine_renomme_tous_les_fichiers_sans_rien_perdre(root: Path) -> None:
    create_files_version(root, KEY, "1.1", now=LATER)
    move_contract(root, KEY, "echanges")
    assert contract_files(root, "echanges", KEY) == [
        "contrats/echanges.ctr-test.1.0.fichiers.yaml",
        "contrats/echanges.ctr-test.1.1.fichiers.yaml",
        "contrats/echanges.ctr-test.contrat.yaml",
    ]
    moved = _contract(root)
    assert moved.domain == "echanges"
    assert check_contract(root, moved) == []
    assert read_version_spec(root, moved, "1.1") == SPEC


# --- Critère 9 : cas vides -------------------------------------------------------------------


def test_cas_vides_lus_sans_plantage(tmp_path: Path) -> None:
    _create(tmp_path)
    assert check_contract(tmp_path, _contract(tmp_path)) == []  # ni fichier ni version
    create_files_version(tmp_path, KEY, "1.0", now=NOW)
    assert check_contract(tmp_path, _contract(tmp_path)) == []  # version vide
    (tmp_path / "contrats/tests.ctr-test.1.0.fichiers.yaml").write_text("", encoding="utf-8")
    assert check_contract(tmp_path, _contract(tmp_path)) == []  # contenu vide
    update_spec(tmp_path, KEY, "1.0", lambda s: put_list(s, ValueList("vide", "Vide")), now=NOW)
    assert check_contract(tmp_path, _contract(tmp_path)) == []  # liste sans valeur


def test_contrat_d_api_sans_version_ecrite_reecrit_a_l_identique() -> None:
    text = (
        "cle: CTR-A\nnom: A\nformat: openapi\n"
        "versions:\n- version: v1\n  fichier: versions/v1.yaml\n"
    )
    assert dump_contract(parse_contract(text)) == text
