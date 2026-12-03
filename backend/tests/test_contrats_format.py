"""Format de l'espace Contrats (ticket docflow c6725ef9, epic « Contrats — espace
Contrats et formats GraphQL / WSDL »).

Un contrat est une API avec ses versions : déposées (rangées sous `contrats/`) ou
marquées depuis raw (la copie que la collecte tient à jour, jamais recopiée). Les
contrôles se font à la lecture ; une cible de raw disparue est signalée, pas
supprimée.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.contrats.format import (
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    add_document,
    check_deposit,
    clean_version_name,
    contract_dir,
    delete_contract,
    deposit_version,
    detect_format,
    dump_contract,
    next_version_name,
    parse_contract,
    propose_version,
    read_contracts,
    remove_document,
    remove_version,
    save_contract,
    save_document_text,
    suggest_version_name,
    version_content_path,
)
from ossie_studio.models import GitSpace
from ossie_studio.parsers.contract_copies import (
    GRAPHQL_COPIES,
    OPENAPI_COPIES,
    WSDL_COPIES,
    copy_names,
)
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.exclusion_prune import prune_excluded_raw
from tests.draft_helpers import view_dir
from tests.test_collect_service import _base_branch, _make_bare_with, _push, setup
from tests.test_contracts_graphql_wsdl import _SDL, _WSDL11

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

_OPENAPI_V1 = """openapi: 3.1.0
info:
  title: API Commandes
  version: 1.0.0
paths: {}
components:
  schemas:
    Commande:
      type: object
      properties:
        id: {type: string}
"""

_COMMANDES = Contract(
    key="CTR-COMMANDES",
    name="API Commandes",
    format="openapi",
    versions=(
        ContractVersion("v1", file="versions/v1.yaml"),
        ContractVersion("v2", source="depot-commandes", path="api/v2/openapi.yaml"),
    ),
    documents=(
        ContractDocument("fonctionnel", "Ce que fait l'API et pour qui"),
        ContractDocument("migration-v2", "Passer de la v1 à la v2", version="v2"),
        ContractDocument(
            "readme-depot", "README du dépôt", source="depot-commandes", path="docs/README.md"
        ),
    ),
)


def _source(root: Path, slug: str) -> Path:
    """Une source Git de l'espace : son manifeste et son répertoire raw."""
    base = root / "sources" / slug
    (base / "raw").mkdir(parents=True, exist_ok=True)
    (base / "manifest.yaml").write_text(f"slug: {slug}\ntype: git\n", encoding="utf-8")
    return base / "raw"


def _raw_contract(raw: Path, source_path: str, content: str) -> None:
    """Ce que la collecte tient dans raw : la copie intégrale et son index."""
    [rel] = copy_names([source_path]).values()
    (raw / "contracts" / rel).parent.mkdir(parents=True, exist_ok=True)
    (raw / "contracts" / rel).write_text(content, encoding="utf-8")
    index = {"version": 1, "contracts": [{"path": rel, "source": source_path}]}
    (raw / OPENAPI_COPIES.index).write_text(json.dumps(index), encoding="utf-8")


def _space(tmp_path: Path) -> Path:
    """Un contrat complet : v1 déposée, v2 marquée depuis Git, trois documents."""
    root = tmp_path / "espace"
    raw = _source(root, "depot-commandes")
    _raw_contract(raw, "api/v2/openapi.yaml", _OPENAPI_V1.replace("1.0.0", "2.0.0"))
    (raw / "docs" / "docs").mkdir(parents=True)
    (raw / "docs" / "docs" / "README.md").write_text("# Commandes\n", encoding="utf-8")
    base = root / contract_dir("CTR-COMMANDES")
    (base / "versions").mkdir(parents=True)
    (base / "versions" / "v1.yaml").write_text(_OPENAPI_V1, encoding="utf-8")
    (base / "documents").mkdir()
    for key in ("fonctionnel", "migration-v2"):
        (base / "documents" / f"{key}.md").write_text(f"# {key}\n", encoding="utf-8")
    (base / "contrat.yaml").write_text(dump_contract(_COMMANDES), encoding="utf-8")
    return root


def _codes(root: Path) -> list[tuple[str, str]]:
    return [(p.code, p.detail) for p in read_contracts(root).problems]


# --- lecture ---------------------------------------------------------------------


def test_contrat_depose_et_marque_se_lit_sans_erreur(tmp_path: Path) -> None:
    """Critère 1 (lecture) : versions déposée et marquée, documents rédigés et marqués."""
    root = _space(tmp_path)
    read = read_contracts(root)
    assert read.problems == []
    assert read.contracts == [_COMMANDES]
    v1, v2 = _COMMANDES.versions
    assert version_content_path(root, _COMMANDES, v1) == "contrats/ctr-commandes/versions/v1.yaml"
    # La v2 se lit dans la copie que la collecte tient dans raw.
    assert version_content_path(root, _COMMANDES, v2) == (
        "sources/depot-commandes/raw/contracts/api/v2/contrat.full.openapi.yaml"
    )


def test_manifeste_tel_que_decrit_par_le_ticket() -> None:
    text = dump_contract(_COMMANDES)
    assert text.startswith("cle: CTR-COMMANDES\nnom: API Commandes\nformat: openapi\n")
    assert "- version: v2\n  source: depot-commandes\n  chemin: api/v2/openapi.yaml\n" in text
    assert parse_contract(text) == _COMMANDES


def test_cible_git_disparue_signalee_le_contrat_reste(tmp_path: Path) -> None:
    """Critère 3 : la version est signalée, rien n'est supprimé."""
    root = _space(tmp_path)
    raw = root / "sources/depot-commandes/raw"
    (raw / OPENAPI_COPIES.index).write_text('{"version": 1, "contracts": []}', encoding="utf-8")
    (raw / "docs/docs/README.md").unlink()
    assert _codes(root) == [
        ("contract_version_raw_missing", "api/v2/openapi.yaml"),
        ("contract_document_raw_missing", "docs/README.md"),
    ]
    assert read_contracts(root).contracts == [_COMMANDES]
    # La source elle-même a disparu : signalé aussi.
    (root / "sources/depot-commandes/manifest.yaml").unlink()
    assert ("contract_version_source_missing", "depot-commandes") in _codes(root)


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda b: (b / "versions/v1.yaml").unlink(), ("contract_version_file_missing", "v1")),
        (
            lambda b: (b / "versions/v1.yaml").write_text(_WSDL11, encoding="utf-8"),
            ("contract_version_format_mismatch", "v1"),
        ),
        (
            lambda b: (b / "documents/fonctionnel.md").unlink(),
            ("contract_document_file_missing", "fonctionnel"),
        ),
    ],
)
def test_controles_des_fichiers(tmp_path: Path, edit, expected) -> None:  # type: ignore[no-untyped-def]
    root = _space(tmp_path)
    edit(root / contract_dir("CTR-COMMANDES"))
    assert _codes(root) == [expected]


def test_controles_du_manifeste(tmp_path: Path) -> None:
    root = _space(tmp_path)
    bad = Contract(
        key="CTR-COMMANDES",
        name="API Commandes",
        format="openapi",
        versions=(
            ContractVersion("V1!", file="versions/v1.yaml"),
            ContractVersion("v3", file="../../etc/passwd"),
            ContractVersion("v4"),
        ),
        documents=(ContractDocument("notes", "Notes", version="v9"),),
    )
    path = root / contract_dir("CTR-COMMANDES") / "contrat.yaml"
    path.write_text(dump_contract(bad), encoding="utf-8")
    assert _codes(root) == [
        ("contract_version_name_invalid", "V1!"),
        ("contract_version_file_invalid", "../../etc/passwd"),
        ("contract_version_origin_invalid", "v4"),
        ("contract_document_version_unknown", "v9"),
        ("contract_document_file_missing", "notes"),
    ]
    path.write_text("cle: CTR-X\nnom: X\nformat: soap\n", encoding="utf-8")
    assert ("contract_format_unknown", "soap") in _codes(root)
    path.write_text("cle: [\n", encoding="utf-8")
    assert [c for c, _ in _codes(root)] == ["contract_unreadable"]


def test_deux_contrats_de_meme_cle(tmp_path: Path) -> None:
    root = _space(tmp_path)
    other = root / "contrats" / "copie"
    other.mkdir()
    (other / "contrat.yaml").write_text(
        "cle: CTR-COMMANDES\nnom: Copie\nformat: openapi\n", encoding="utf-8"
    )
    assert ("contract_key_duplicate", "CTR-COMMANDES") in _codes(root)
    assert len(read_contracts(root).contracts) == 1


# --- écritures -------------------------------------------------------------------


def test_creer_deposer_rediger_retirer(tmp_path: Path) -> None:
    root = tmp_path / "espace"
    root.mkdir()
    created = Contract("CTR-COLIS", "API Colis", "graphql")
    assert save_contract(root, created, create=True) == []
    assert [p.code for p in save_contract(root, created, create=True)] == ["contract_key_duplicate"]
    updated, replaced = deposit_version(root, "CTR-COLIS", "v1", "schema.graphql", _SDL.encode())
    assert not replaced
    assert updated.versions == (ContractVersion("v1", file="versions/v1.graphql"),)
    assert (root / "contrats/ctr-colis/versions/v1.graphql").read_text("utf-8") == _SDL
    # Un fichier déposé ne produit rien dans raw : aucune source n'est touchée.
    assert not (root / "sources").exists()
    _, replaced = deposit_version(root, "CTR-COLIS", "v1", "schema.graphql", _SDL.encode())
    assert replaced

    for key in ("auth", "erreurs", "quotas", "faq"):
        add_document(root, "CTR-COLIS", ContractDocument(key, f"Sujet {key}"))
    with pytest.raises(ContractError) as exc:
        add_document(root, "CTR-COLIS", ContractDocument("auth", "Encore"))
    assert exc.value.code == "contract_document_duplicate"
    # Ajouté, un document rédigé a son fichier (vide), pour être rédigé ensuite.
    assert (root / "contrats/ctr-colis/documents/faq.md").read_text("utf-8") == ""
    save_document_text(root, "CTR-COLIS", "auth", "# Authentification\n")
    assert (root / "contrats/ctr-colis/documents/auth.md").read_text("utf-8") == (
        "# Authentification\n"
    )
    assert read_contracts(root).problems == []
    assert len(read_contracts(root).contracts[0].documents) == 4  # sans limite

    remove_document(root, "CTR-COLIS", "faq")
    assert not (root / "contrats/ctr-colis/documents/faq.md").exists()
    after = remove_version(root, "CTR-COLIS", "v1")
    assert after.versions == ()
    assert not (root / "contrats/ctr-colis/versions/v1.graphql").exists()
    delete_contract(root, "CTR-COLIS")
    assert not (root / "contrats/ctr-colis").exists()


def test_deposer_un_autre_format_refuse(tmp_path: Path) -> None:
    """Critère 4 : un WSDL dans un contrat `openapi` est refusé, rien n'est écrit."""
    root = tmp_path / "espace"
    root.mkdir()
    assert save_contract(root, Contract("CTR-A", "A", "openapi"), create=True) == []
    before = (root / "contrats/ctr-a/contrat.yaml").read_bytes()
    with pytest.raises(ContractError) as exc:
        deposit_version(root, "CTR-A", "v1", "service.wsdl", _WSDL11.encode())
    # Le détail dit le format reconnu ; vide si le fichier n'est pas un contrat reconnu.
    assert (exc.value.code, exc.value.detail) == ("contract_version_format_mismatch", "wsdl")
    with pytest.raises(ContractError) as exc:
        deposit_version(root, "CTR-A", "v1", "service.yaml", _WSDL11.encode())
    assert (exc.value.code, exc.value.detail) == ("contract_version_format_mismatch", "")
    assert not (root / "contrats/ctr-a/versions").exists()
    assert (root / "contrats/ctr-a/contrat.yaml").read_bytes() == before


def test_formats_reconnus_au_depot() -> None:
    assert detect_format("v1.yaml", _OPENAPI_V1.encode()) == "openapi"
    assert detect_format("s.graphql", _SDL.encode()) == "graphql"
    assert detect_format("s.wsdl", _WSDL11.encode()) == "wsdl"
    assert detect_format("swagger.yaml", b"swagger: '2.0'\ninfo: {}\n") is None
    assert check_deposit("openapi", "v1.yml", _OPENAPI_V1.encode()) == "yaml"
    with pytest.raises(ContractError) as exc:
        check_deposit("graphql", "s.graphql", b"type A { x: ")
    assert exc.value.code == "contract_version_malformed"


def test_deux_ecritures_identiques_memes_octets(tmp_path: Path) -> None:
    """Critère 5."""
    first, second = tmp_path / "a", tmp_path / "b"
    for root in (first, second):
        root.mkdir()
        assert save_contract(root, Contract("CTR-A", "A", "openapi"), create=True) == []
        deposit_version(root, "CTR-A", "v1", "v1.yaml", _OPENAPI_V1.encode())
    for rel in ("contrats/ctr-a/contrat.yaml", "contrats/ctr-a/versions/v1.yaml"):
        assert (first / rel).read_bytes() == (second / rel).read_bytes()
    assert dump_contract(_COMMANDES) == dump_contract(parse_contract(dump_contract(_COMMANDES)))


def test_noms_des_copies_par_format() -> None:
    assert copy_names(["api/s.graphql"], kind=GRAPHQL_COPIES) == {
        "api/s.graphql": "api/contrat.full.graphql"
    }
    # Un SDL et son introspection voisins, de même radical : départagés.
    assert copy_names(["api/s.graphql", "api/s.json"], kind=GRAPHQL_COPIES) == {
        "api/s.graphql": "api/s.graphql.contrat.full.graphql",
        "api/s.json": "api/s.json.contrat.full.graphql.json",
    }
    assert copy_names(["c.wsdl"], kind=WSDL_COPIES) == {"c.wsdl": "contrat.full.wsdl"}


# --- avec une vraie collecte -----------------------------------------------------


async def _collect(collector: SourceCollector, space: GitSpace, url: str):  # type: ignore[no-untyped-def]
    return await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_name="a@a",
        author_email="a@a",
        force=False,
        parsers=["openapi", "graphql", "wsdl"],
    )


async def test_la_version_git_suit_la_collecte(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critères 1 et 2 : la version marquée suit le contrat Git d'une collecte à
    l'autre, sans aucune écriture dans `contrats/` ; le fichier déposé n'est jamais
    collecté dans raw."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(
        tmp_path, "src", {"api/v2/openapi.yaml": _OPENAPI_V1, "soap/c.wsdl": _WSDL11}
    )
    await _collect(collector, space, url)
    contract = Contract(
        "CTR-COMMANDES",
        "API Commandes",
        "openapi",
        (ContractVersion("v2", source="api", path="api/v2/openapi.yaml"),),
    )
    soap = Contract(
        "CTR-SOAP", "SOAP", "wsdl", (ContractVersion("v1", source="api", path="soap/c.wsdl"),)
    )

    def espace() -> Path:
        """L'espace tel que l'écran le lit : `contrats/` et la source, dont raw est
        celui que la collecte vient d'écrire dans le brouillon (lien, rien de copié)."""
        root = tmp_path / "espace"
        source = root / "sources" / "api"
        source.mkdir(parents=True, exist_ok=True)
        (source / "manifest.yaml").write_text("slug: api\n", encoding="utf-8")
        (source / "raw").unlink(missing_ok=True)
        (source / "raw").symlink_to(view_dir(tmp_path, space) / "sources" / "api" / "raw")
        return root

    def content(root: Path, c: Contract) -> str:
        rel = version_content_path(root, c, c.versions[0])
        assert rel is not None
        return (root / rel).read_text(encoding="utf-8")

    root = espace()
    assert save_contract(root, contract, create=True) == []
    assert "version: 1.0.0" in content(root, contract)
    assert content(root, soap) == _WSDL11
    manifest = (root / "contrats/ctr-commandes/contrat.yaml").read_bytes()

    (work / "api/v2/openapi.yaml").write_text(_OPENAPI_V1.replace("1.0.0", "1.1.0"), "utf-8")
    _push(work)
    await _collect(collector, space, url)
    root = espace()
    assert "version: 1.1.0" in content(root, contract)
    assert read_contracts(root).problems == []
    # Aucune écriture dans `contrats/` ; rien de `contrats/` dans raw.
    assert (root / "contrats/ctr-commandes/contrat.yaml").read_bytes() == manifest
    assert not any("contrats" in p.parts for p in (root / "sources/api/raw").rglob("*"))


def test_exclure_un_repertoire_retire_les_copies_de_tous_les_formats(tmp_path: Path) -> None:
    root = tmp_path / "espace"
    raw = _source(root, "depot")
    for kind, source in ((GRAPHQL_COPIES, "api/s.graphql"), (WSDL_COPIES, "soap/c.wsdl")):
        [rel] = copy_names([source], kind=kind).values()
        (raw / "contracts" / rel).parent.mkdir(parents=True, exist_ok=True)
        (raw / "contracts" / rel).write_text("x", encoding="utf-8")
        index = {"version": 1, "contracts": [{"path": rel, "source": source}]}
        (raw / kind.index).write_text(json.dumps(index), encoding="utf-8")
    removed = prune_excluded_raw(root, "depot", ["api"])
    assert removed == ["contracts/api/contrat.full.graphql"]
    assert (raw / "contracts/soap/contrat.full.wsdl").is_file()


def test_nom_de_version_propose() -> None:
    """Ticket ac698745 : la version lue dans le fichier (`info.version` telle quelle,
    nettoyée), sinon la suivante de la dernière du contrat."""
    openapi = Contract("CTR-A", "A", "openapi", (ContractVersion("v1", file="versions/v1.yaml"),))
    declared = _OPENAPI_V1.replace("1.0.0", "2.3.0").encode()
    assert propose_version(openapi, declared) == ("2.3.0", "file")
    # Version déclarée déjà prise : proposée quand même (remplacement à confirmer).
    assert suggest_version_name(openapi, _OPENAPI_V1.encode()) == "1.0.0"
    # Caractères refusés dans un nom de version : nettoyés.
    beta = _OPENAPI_V1.replace("1.0.0", "'2.0 Beta'").encode()
    assert propose_version(openapi, beta) == ("2.0-beta", "file")
    # Vide ou absente : version suivante.
    empty = _OPENAPI_V1.replace("1.0.0", "''").encode()
    assert propose_version(openapi, empty) == ("v2", "next")
    graphql = Contract(
        "CTR-G",
        "G",
        "graphql",
        (
            ContractVersion("v1", file="versions/v1.graphql"),
            ContractVersion("v3", source="s", path="p"),
        ),
    )
    # La plus haute est v3 : v4.
    assert propose_version(graphql, _SDL.encode()) == ("v4", "next")


def test_version_suivante() -> None:
    def versions(*names: str) -> Contract:
        return Contract(
            "C",
            "C",
            "graphql",
            tuple(ContractVersion(n, file=f"versions/{n}.graphql") for n in names),
        )

    assert next_version_name(versions()) == "v1"
    assert next_version_name(versions("v1", "v2")) == "v3"
    assert next_version_name(versions("1.4.0")) == "1.5.0"
    assert next_version_name(versions("1.4", "1.10")) == "1.11"
    assert next_version_name(versions("beta")) == "v1"
    assert clean_version_name("  ") == ""
    assert clean_version_name("V2.0") == "v2.0"
