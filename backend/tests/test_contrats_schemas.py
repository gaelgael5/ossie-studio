"""Schémas complémentaires d'une opération dans contrat.yaml (ticket docflow 937bfcea) et
origine `url` d'une version (ticket 88b24cc4) : format, contrôles à la lecture, écritures.
Fichiers seulement (`tmp_path`), aucune base."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    ContractVersion,
    check_contract,
    contract_file,
    deposit_version,
    dump_contract,
    parse_contract,
    read_contract,
    read_contracts,
    save_contract,
)
from ossie_studio.contrats.schema_model import OperationSchema, SchemaVersion, check_schema_content
from ossie_studio.contrats.schemas import (
    add_schema,
    deposit_schema_version,
    remove_schema,
    remove_schema_version,
    schemas_payload,
    update_schema,
)

_OPENAPI = """openapi: 3.0.3
info: {title: Messages, version: 1.0.0}
paths:
  /messages:
    post:
      responses: {'200': {description: ok}}
"""
_SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
           "required": ["id"], "properties": {"id": {"type": "string"}}}  # fmt: skip
_MANIFEST = """cle: CTR-A
nom: A
format: openapi
versions:
- version: v1
  fichier: versions/v1.yaml
schemas:
- cle: commande-creee
  nom: Commande créée
  operation: POST /messages
  format: json-schema
  reconnaissance: le modèle porte typeEvenement = COMMANDE_CREEE
  versions:
  - version: '1.0'
    fichier: schemas/commande-creee/1.0.json
  - version: '1.1'
    fichier: schemas/commande-creee/1.1.json
    url: https://exemple.test/schemas/commande-creee.json
    recupere_le: '2026-12-04T10:00:00Z'
- cle: commande-annulee
  nom: Commande annulée
  operation: POST /messages
  format: json-schema
  versions:
  - version: '1.0'
    fichier: schemas/commande-annulee/1.0.json
"""


def _write(root: Path, rel: str, text: str) -> None:
    """Écrit le fichier à plat de CTR-A (domaine « ventes ») d'un chemin interne."""
    target = root / contract_file("ventes", "CTR-A", rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    save_contract(
        tmp_path, Contract(key="CTR-A", name="A", format="openapi", domain="ventes"), create=True
    )
    deposit_version(tmp_path, "CTR-A", "v1", "openapi.yaml", _OPENAPI.encode())
    return tmp_path


def _codes(root: Path) -> list[str]:
    contract = read_contract(root, "CTR-A")
    assert contract is not None
    return [p.code for p in check_contract(root, contract)]


def test_deux_schemas_meme_operation_relus_sans_erreur_memes_octets(root: Path) -> None:
    """Critère 1 : deux schémas JSON Schema sur la même opération, l'un à deux versions."""
    for rel in ("schemas/commande-creee/1.0.json", "schemas/commande-creee/1.1.json",
                "schemas/commande-annulee/1.0.json"):  # fmt: skip
        _write(root, rel, json.dumps(_SCHEMA))
    _write(root, "contrat.yaml", _MANIFEST)
    contract = read_contract(root, "CTR-A")
    assert contract is not None
    assert check_contract(root, contract) == []
    assert dump_contract(contract) == _MANIFEST
    assert contract.schemas[0].versions[1] == SchemaVersion(
        "1.1",
        "schemas/commande-creee/1.1.json",
        "https://exemple.test/schemas/commande-creee.json",
        "2026-12-04T10:00:00Z",
    )


def test_format_non_traite_se_declare_et_se_relit_sans_analyse(root: Path) -> None:
    """Critère 2 : `xsd` déclaré ; son contenu n'est pas analysé."""
    add_schema(root, "CTR-A", OperationSchema("ordre", "Ordre", "POST /messages", "xsd"), None)
    deposit_schema_version(root, "CTR-A", "ordre", "1.0", "ordre.xsd", b"pas du XML du tout")
    assert _codes(root) == []
    contract = read_contract(root, "CTR-A")
    assert contract is not None and contract.schemas[0].versions[0].file == "schemas/ordre/1.0.xsd"


def test_operation_disparue_signalee_le_schema_reste(root: Path) -> None:
    """Critère 3 : l'opération disparaît du contrat, le schéma est signalé et reste."""
    add_schema(root, "CTR-A", OperationSchema("cc", "CC", "POST /messages", "json-schema"), None)
    deposit_version(
        root, "CTR-A", "v1", "openapi.yaml", _OPENAPI.replace("/messages", "/autre").encode()
    )
    assert _codes(root) == ["contract_schema_operation_unknown"]
    # Signalé, pas bloquant : le contrat s'écrit encore (renommage).
    contract = read_contract(root, "CTR-A")
    assert contract is not None and contract.schema("cc") is not None
    from dataclasses import replace

    assert save_contract(root, replace(contract, name="A2"), create=False) == []


def test_supprimer_un_schema_supprime_son_repertoire_rien_d_autre(root: Path) -> None:
    """Critère 4."""
    for key in ("aa", "bb"):
        add_schema(root, "CTR-A", OperationSchema(key, key, "POST /messages", "json-schema"), None)
        deposit_schema_version(root, "CTR-A", key, "1.0", "s.json", json.dumps(_SCHEMA).encode())
    remove_schema(root, "CTR-A", "aa")
    base = root / "contrats"
    assert not (base / "ventes.ctr-a.aa.1.0.schema.json").exists()
    assert (base / "ventes.ctr-a.bb.1.0.schema.json").is_file()
    assert (base / "ventes.ctr-a.v1.version.yaml").is_file()
    contract = read_contract(root, "CTR-A")
    assert contract is not None and [s.key for s in contract.schemas] == ["bb"]


@pytest.mark.parametrize(
    ("schema", "operations", "code"),
    [
        (
            OperationSchema("Pas-Bon", "X", "POST /messages", "json-schema"),
            None,
            "contract_schema_key_invalid",
        ),
        (
            OperationSchema("x", " ", "POST /messages", "json-schema"),
            None,
            "contract_schema_name_missing",
        ),
        (
            OperationSchema("x", "X", "POST /messages", "yaml-magique"),
            None,
            "contract_schema_format_unknown",
        ),
        (OperationSchema("x", "X", "", "json-schema"), None, "contract_schema_operation_required"),
        (
            OperationSchema("x", "X", "GET /ailleurs", "json-schema"),
            {"POST /messages"},
            "contract_schema_operation_unknown",
        ),
    ],
)
def test_add_schema_refuse(
    root: Path, schema: OperationSchema, operations: set[str] | None, code: str
) -> None:
    with pytest.raises(ContractError) as error:
        add_schema(root, "CTR-A", schema, operations)
    assert error.value.code == code


def test_add_schema_cle_deja_prise(root: Path) -> None:
    add_schema(root, "CTR-A", OperationSchema("x", "X", "POST /messages", "json-schema"), None)
    with pytest.raises(ContractError) as error:
        add_schema(root, "CTR-A", OperationSchema("x", "Y", "POST /messages", "json-schema"), None)
    assert error.value.code == "contract_schema_duplicate"


def test_depot_d_un_json_schema_invalide_refuse_rien_n_est_ecrit(root: Path) -> None:
    add_schema(root, "CTR-A", OperationSchema("x", "X", "POST /messages", "json-schema"), None)
    with pytest.raises(ContractError) as error:
        deposit_schema_version(root, "CTR-A", "x", "1.0", "s.json", b'{"type": 12}')
    assert error.value.code == "contract_schema_content_invalid"
    assert not list((root / "contrats").glob("ventes.ctr-a.x.*"))


def test_version_par_url_gardee_au_remplacement_puis_retrait(root: Path) -> None:
    add_schema(root, "CTR-A", OperationSchema("x", "X", "POST /messages", "json-schema"), None)
    body = json.dumps(_SCHEMA).encode()
    deposit_schema_version(root, "CTR-A", "x", "1.0", "s.json", body, url="https://e.test/s.json",
                           fetched_at="2026-12-04T10:00:00Z")  # fmt: skip
    _contract, existed = deposit_schema_version(
        root, "CTR-A", "x", "1.0", "s.yaml", b"type: object\n"
    )
    assert existed
    contract = read_contract(root, "CTR-A")
    assert contract is not None
    [version] = contract.schemas[0].versions
    assert (version.file, version.url) == ("schemas/x/1.0.yaml", "https://e.test/s.json")
    assert not (root / "contrats/ventes.ctr-a.x.1.0.schema.json").exists()
    remove_schema_version(root, "CTR-A", "x", "1.0")
    assert not (root / "contrats/ventes.ctr-a.x.1.0.schema.yaml").exists()


@pytest.mark.parametrize(
    "url",
    [
        "http://[::1",  # ticket d0290bb2 : mal formée, refus nommé
        "https://jean:motdepasse@e.test/s.json",  # ticket 3ca21178 : identifiant
        "https://jean@e.test/s.json",
    ],
)
def test_version_de_schema_url_refusee_rien_ecrit(root: Path, url: str) -> None:
    add_schema(root, "CTR-A", OperationSchema("x", "X", "POST /messages", "json-schema"), None)
    before = {f.name: f.read_bytes() for f in (root / "contrats").iterdir()}
    with pytest.raises(ContractError) as error:
        deposit_schema_version(
            root, "CTR-A", "x", "1.0", "s.json", json.dumps(_SCHEMA).encode(), url=url
        )
    assert error.value.code == "contract_version_url_invalid"
    assert "motdepasse" not in error.value.detail
    assert {f.name: f.read_bytes() for f in (root / "contrats").iterdir()} == before


def test_version_de_schema_a_identifiant_dans_le_manifeste_signalee(root: Path) -> None:
    # Ticket 3ca21178 : même règle à la lecture qu'au dépôt.
    _write(root, "contrat.yaml", _MANIFEST.replace("https://exemple.test/", "https://u:p@e.test/"))
    _write(root, "schemas/commande-creee/1.0.json", json.dumps(_SCHEMA))
    _write(root, "schemas/commande-creee/1.1.json", json.dumps(_SCHEMA))
    _write(root, "schemas/commande-annulee/1.0.json", json.dumps(_SCHEMA))
    assert "contract_version_url_invalid" in _codes(root)
    # La fiche reçoit l'URL sans l'identifiant (critère 5).
    contract = read_contract(root, "CTR-A")
    assert contract is not None
    [schema, _other] = schemas_payload(root, contract, [], [])
    versions = schema["versions"]
    assert isinstance(versions, list)
    assert versions[1]["url"] == "https://***@e.test/schemas/commande-creee.json"


def test_update_schema_nom_et_reconnaissance_seulement(root: Path) -> None:
    add_schema(root, "CTR-A", OperationSchema("x", "X", "POST /messages", "json-schema"), None)
    updated = update_schema(root, "CTR-A", "x", "Nouveau nom", "typeEvenement = X")
    schema = updated.schemas[0]
    assert (schema.name, schema.recognition, schema.operation) == (
        "Nouveau nom", "typeEvenement = X", "POST /messages",
    )  # fmt: skip


def test_controles_a_la_lecture_fichier_absent_contenu_invalide_version_en_double(
    root: Path,
) -> None:
    _write(root, "schemas/a/1.0.json", '{"type": 3}')
    _write(
        root,
        "contrat.yaml",
        """cle: CTR-A
nom: A
format: openapi
versions:
- version: v1
  fichier: versions/v1.yaml
schemas:
- cle: a
  nom: A
  operation: POST /messages
  format: json-schema
  versions:
  - version: '1.0'
    fichier: schemas/a/1.0.json
  - version: '1.0'
    fichier: schemas/a/1.0.json
  - version: '2.0'
    fichier: schemas/a/2.0.json
  - version: '3.0'
    fichier: ../../ailleurs.json
""",
    )
    assert _codes(root) == [
        "contract_schema_content_invalid",
        "contract_schema_version_duplicate",
        "contract_schema_version_file_missing",
        "contract_schema_version_file_invalid",
    ]


def test_contrat_sans_schemas_reecrit_a_l_identique() -> None:
    text = "cle: CTR-A\nnom: A\nformat: openapi\nversions:\n- version: v1\n  fichier: versions/v1.yaml\n"  # noqa: E501
    assert dump_contract(parse_contract(text)) == text


def test_url_sur_une_version_marquee_depuis_raw_refusee(tmp_path: Path) -> None:
    contract = Contract("CTR-A", "A", "openapi", versions=(
        ContractVersion("v1", source="depot", path="a.yaml", url="https://e.test/a"),
    ), domain="ventes")  # fmt: skip
    assert "contract_version_origin_invalid" in [p.code for p in check_contract(tmp_path, contract)]


def test_check_schema_content_json_schema_seulement() -> None:
    assert check_schema_content("json-schema", "a.json", b"{}") is None
    assert check_schema_content("json-schema", "a.json", b"true") is None
    assert check_schema_content("json-schema", "a.json", b"[1]") == "objet JSON attendu"
    assert check_schema_content("json-schema", "a.json", b"{pas du json") is not None
    assert check_schema_content("avro", "a.avsc", b"{pas du json") is None


@pytest.mark.parametrize(
    ("filename", "raw"),
    [
        ("s.json", b'{"$schema": 5, "type": "object"}'),
        ("s.json", b'{"$schema": true}'),
        ("s.json", b'{"$schema": ["x"]}'),
        ("s.json", b'{"$schema": {"a": 1}}'),
        ("s.yaml", b"$schema: 5\ntype: object\n"),
        ("s.yml", b"$schema: [x]\n"),
    ],
)
def test_check_schema_content_dollar_schema_non_textuel_motif(filename: str, raw: bytes) -> None:
    # Ticket 90979ac6 : un motif, jamais une exception de la bibliothèque.
    why = check_schema_content("json-schema", filename, raw)
    assert why is not None and "$schema" in why


@pytest.mark.parametrize(
    "raw",
    [
        b'{"type": "object"}',
        b'{"$schema": "http://json-schema.org/draft-07/schema#", "type": "object"}',
        b'{"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}',
        b'{"$schema": "https://exemple.test/inconnu", "type": "object"}',
        b"true",
        b"false",
    ],
)
def test_check_schema_content_schemas_valides_acceptes(raw: bytes) -> None:
    assert check_schema_content("json-schema", "s.json", raw) is None


@pytest.mark.parametrize(
    ("filename", "raw"),
    [
        # Imbriqué dans un mot-clé que le méta-schéma parcourt (`items`) : la validation
        # épuise la pile (selon la version de Python, la lecture JSON avant elle).
        ("s.json", b'{"items": ' * 20_000 + b"{}" + b"}" * 20_000),
        ("s.yaml", b"[" * 20_000 + b"]" * 20_000),
    ],
)
def test_check_schema_content_document_tres_imbrique_motif(filename: str, raw: bytes) -> None:
    assert check_schema_content("json-schema", filename, raw) is not None


def test_schema_a_dollar_schema_non_textuel_dans_le_depot_signale(root: Path) -> None:
    """Critère 2 : la lecture du contrat signale la version, sans exception."""
    for rel in ("schemas/commande-creee/1.0.json", "schemas/commande-annulee/1.0.json"):
        _write(root, rel, json.dumps(_SCHEMA))
    _write(root, "schemas/commande-creee/1.1.json", '{"$schema": 5, "type": "object"}')
    _write(root, "contrat.yaml", _MANIFEST)
    assert "contract_schema_content_invalid" in _codes(root)
    assert [c.key for c in read_contracts(root).contracts] == ["CTR-A"]


def test_contrat_sans_version_l_operation_se_saisit(tmp_path: Path) -> None:
    """Gael, 08/12/2026 : un contrat non téléchargeable (aucune version) reçoit quand même
    des schémas ; l'opération, saisie, n'est ni refusée ni signalée."""
    from ossie_studio.contrats.format import verifiable_operations

    save_contract(
        tmp_path, Contract(key="CTR-B", name="B", format="openapi", domain="ventes"), create=True
    )
    contract = read_contract(tmp_path, "CTR-B")
    assert contract is not None and verifiable_operations(tmp_path, None, contract) is None
    add_schema(
        tmp_path,
        "CTR-B",
        OperationSchema("commande", "Commande", "POST /orders", "json-schema"),
        verifiable_operations(tmp_path, None, contract),
    )
    contract = read_contract(tmp_path, "CTR-B")
    assert contract is not None and contract.schema("commande") is not None
    assert [p.code for p in check_contract(tmp_path, contract)] == []
