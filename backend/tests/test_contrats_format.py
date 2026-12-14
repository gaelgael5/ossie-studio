"""Format de l'espace Contrats (ticket docflow c6725ef9, epic « Contrats — espace
Contrats et formats GraphQL / WSDL »).

Un contrat est une API avec ses versions : déposées (rangées sous `contrats/`) ou
marquées depuis raw (la copie que la collecte tient à jour, jamais recopiée). Les
contrôles se font à la lecture ; une cible de raw disparue est signalée, pas
supprimée. Raw est en base (epic « Raw hors du dépôt de travail », ticket fe9b62bd) :
la vue ne porte que le manifeste de la source, jamais de fichier sous
`sources/<source>/raw/`.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest
import yaml

from ossie_studio.api.contrats import _version_payload
from ossie_studio.contrats.format import (
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    add_document,
    check_contract,
    check_deposit,
    clean_version_name,
    contract_domains,
    contract_file,
    contract_files,
    contract_manifests,
    delete_contract,
    deposit_version,
    detect_format,
    document_content_path,
    dump_contract,
    find_manifest,
    move_contract,
    next_version_name,
    parse_contract,
    propose_version,
    read_content,
    read_contract,
    read_contracts,
    read_manifest,
    remove_document,
    remove_version,
    save_contract,
    save_document_text,
    source_exists,
    suggest_version_name,
    version_content_path,
)
from ossie_studio.contrats.operations import version_operations
from ossie_studio.contrats.raw import (
    RawContracts,
    db_raw_contracts,
    db_with_contents,
    split_raw_path,
)
from ossie_studio.contrats.schema_model import OperationSchema, SchemaVersion
from ossie_studio.models import GitSpace
from ossie_studio.parsers.contract_copies import (
    GRAPHQL_COPIES,
    OPENAPI_COPIES,
    WSDL_COPIES,
    copy_names,
)
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.exclusion_prune import prune_excluded
from ossie_studio.sources.raw_store import db_list_raw_objects
from tests.link_repo import SECRET_TEXT, linked_tree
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
    domain="ventes",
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
    """Une source Git de l'espace dans la vue : son seul manifeste (raw est en base)."""
    base = root / "sources" / slug
    base.mkdir(parents=True, exist_ok=True)
    (base / "manifest.yaml").write_text(f"slug: {slug}\ntype: git\n", encoding="utf-8")
    return base


def _raw_contract(source_path: str, content: str) -> dict[str, str]:
    """Ce que la collecte tient en base pour un contrat OpenAPI : la copie intégrale et
    son index (chemins relatifs à raw/)."""
    [rel] = copy_names([source_path]).values()
    index = {"version": 1, "contracts": [{"path": rel, "source": source_path}]}
    return {f"contracts/{rel}": content, OPENAPI_COPIES.index: json.dumps(index)}


_V2 = _OPENAPI_V1.replace("1.0.0", "2.0.0")


def _raw(**changes: str | None) -> RawContracts:
    """Le raw de la source `depot-commandes`, en base : la copie de la v2 et le README
    (`changes` : chemin relatif à raw/ → contenu, None pour le retirer)."""
    files = {
        **_raw_contract("api/v2/openapi.yaml", _V2),
        "docs/docs/README.md": "# Commandes\n",
    }
    for rel, content in changes.items():
        files.pop(rel, None)
        if content is not None:
            files[rel] = content
    return RawContracts.from_files({"depot-commandes": files})


def _space(tmp_path: Path) -> Path:
    """Un contrat complet : v1 déposée, v2 marquée depuis Git, trois documents."""
    root = tmp_path / "espace"
    _source(root, "depot-commandes")
    (root / "contrats").mkdir(parents=True)
    _at(root, "versions/v1.yaml").write_text(_OPENAPI_V1, encoding="utf-8")
    for key in ("fonctionnel", "migration-v2"):
        _at(root, f"documents/{key}.md").write_text(f"# {key}\n", encoding="utf-8")
    _at(root, "contrat.yaml").write_text(dump_contract(_COMMANDES), encoding="utf-8")
    return root


def _at(root: Path, inner: str) -> Path:
    """Le fichier à plat de CTR-COMMANDES (domaine « ventes ») d'un chemin interne."""
    return root / contract_file("ventes", "CTR-COMMANDES", inner)


def _codes(root: Path, raw: RawContracts | None = None) -> list[tuple[str, str]]:
    return [(p.code, p.detail) for p in read_contracts(root, raw or _raw()).problems]


# --- lecture ---------------------------------------------------------------------


def test_contrat_depose_et_marque_se_lit_sans_erreur(tmp_path: Path) -> None:
    """Critère 1 (lecture) : versions déposée et marquée, documents rédigés et marqués."""
    root = _space(tmp_path)
    raw = _raw()
    read = read_contracts(root, raw)
    assert read.problems == []
    assert read.contracts == [_COMMANDES]
    v1, v2 = _COMMANDES.versions
    assert version_content_path(root, raw, _COMMANDES, v1) == (
        "contrats/ventes.ctr-commandes.v1.version.yaml"
    )
    # La v2 se lit dans la copie que la collecte tient en base ; son chemin garde la
    # forme `sources/<source>/raw/…`, et son contenu est celui de l'objet en base.
    rel = version_content_path(root, raw, _COMMANDES, v2)
    assert rel == "sources/depot-commandes/raw/contracts/api/v2/contrat.full.openapi.yaml"
    assert read_content(root, raw, rel) == _V2.encode("utf-8")
    assert not (root / "sources/depot-commandes/raw").exists()
    # Raw inconnu ici (aucun accès à la base) : rien n'est vérifié ni signalé — inconnu
    # n'est pas absent.
    assert read_contracts(root).problems == []
    assert version_content_path(root, None, _COMMANDES, v2) is None


def test_manifeste_tel_que_decrit_par_le_ticket() -> None:
    text = dump_contract(_COMMANDES)
    assert text.startswith("cle: CTR-COMMANDES\nnom: API Commandes\nformat: openapi\n")
    assert "- version: v2\n  source: depot-commandes\n  chemin: api/v2/openapi.yaml\n" in text
    # Le domaine n'est pas dans le manifeste : il est dans le nom du fichier (07/12/2026).
    assert "ventes" not in text
    assert parse_contract(text) == replace(_COMMANDES, domain="")


def test_cible_git_disparue_signalee_le_contrat_reste(tmp_path: Path) -> None:
    """Critère 3 : la version est signalée, rien n'est supprimé."""
    root = _space(tmp_path)
    # L'objet n'est plus en base (la collecte ne l'a plus trouvé) : signalé.
    raw = _raw(
        **{OPENAPI_COPIES.index: '{"version": 1, "contracts": []}'}, **{"docs/docs/README.md": None}
    )
    assert _codes(root, raw) == [
        ("contract_version_raw_missing", "api/v2/openapi.yaml"),
        ("contract_document_raw_missing", "docs/README.md"),
    ]
    assert read_contracts(root, raw).contracts == [_COMMANDES]
    # Signalement non bloquant : le manifeste s'écrit toujours.
    assert save_contract(root, _COMMANDES, create=False) == []
    # La source elle-même a disparu de la vue (son raw a beau être en base) : erreur.
    (root / "sources/depot-commandes/manifest.yaml").unlink()
    assert ("contract_version_source_missing", "depot-commandes") in _codes(root)
    assert ("contract_version_source_missing", "depot-commandes") in [
        (p.code, p.detail) for p in read_contracts(root).problems
    ]


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda r: _at(r, "versions/v1.yaml").unlink(), ("contract_version_file_missing", "v1")),
        (
            lambda r: _at(r, "versions/v1.yaml").write_text(_WSDL11, encoding="utf-8"),
            ("contract_version_format_mismatch", "v1"),
        ),
        (
            lambda r: _at(r, "documents/fonctionnel.md").unlink(),
            ("contract_document_file_missing", "fonctionnel"),
        ),
    ],
)
def test_controles_des_fichiers(tmp_path: Path, edit, expected) -> None:  # type: ignore[no-untyped-def]
    root = _space(tmp_path)
    edit(root)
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
    path = _at(root, "contrat.yaml")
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
    # La même clé rangée dans un autre domaine : un seul contrat lu (la clé est unique).
    (root / "contrats" / "achats.ctr-commandes.contrat.yaml").write_text(
        "cle: CTR-COMMANDES\nnom: Copie\nformat: openapi\n", encoding="utf-8"
    )
    assert ("contract_key_duplicate", "CTR-COMMANDES") in _codes(root)
    assert len(read_contracts(root).contracts) == 1


# --- écritures -------------------------------------------------------------------


def test_creer_deposer_rediger_retirer(tmp_path: Path) -> None:
    root = tmp_path / "espace"
    root.mkdir()
    created = Contract("CTR-ARTICLES", "API Articles", "graphql", domain="ventes")
    assert save_contract(root, created, create=True) == []
    assert [p.code for p in save_contract(root, created, create=True)] == ["contract_key_duplicate"]
    updated, replaced = deposit_version(
        root, "CTR-ARTICLES", "v1", "schema.graphql", _SDL.encode(), now="2026-01-02T03:04:05Z"
    )
    assert not replaced
    assert updated.versions == (
        ContractVersion("v1", file="versions/v1.graphql", updated_at="2026-01-02T03:04:05Z"),
    )
    assert (root / "contrats/ventes.ctr-articles.v1.version.graphql").read_text("utf-8") == _SDL
    # Un fichier déposé ne produit rien dans raw : aucune source n'est touchée.
    assert not (root / "sources").exists()
    _, replaced = deposit_version(root, "CTR-ARTICLES", "v1", "schema.graphql", _SDL.encode())
    assert replaced

    for key in ("auth", "erreurs", "quotas", "faq"):
        add_document(root, RawContracts(), "CTR-ARTICLES", ContractDocument(key, f"Sujet {key}"))
    with pytest.raises(ContractError) as exc:
        add_document(root, RawContracts(), "CTR-ARTICLES", ContractDocument("auth", "Encore"))
    assert exc.value.code == "contract_document_duplicate"
    # Ajouté, un document rédigé a son fichier (vide), pour être rédigé ensuite.
    assert (root / "contrats/ventes.ctr-articles.faq.document.md").read_text("utf-8") == ""
    save_document_text(root, "CTR-ARTICLES", "auth", "# Authentification\n")
    assert (root / "contrats/ventes.ctr-articles.auth.document.md").read_text("utf-8") == (
        "# Authentification\n"
    )
    assert read_contracts(root).problems == []
    assert len(read_contracts(root).contracts[0].documents) == 4  # sans limite

    remove_document(root, "CTR-ARTICLES", "faq")
    assert not (root / "contrats/ventes.ctr-articles.faq.document.md").exists()
    after = remove_version(root, "CTR-ARTICLES", "v1")
    assert after.versions == ()
    assert not (root / "contrats/ventes.ctr-articles.v1.version.graphql").exists()
    delete_contract(root, "CTR-ARTICLES")
    assert list((root / "contrats").iterdir()) == []


def test_deposer_un_autre_format_refuse(tmp_path: Path) -> None:
    """Critère 4 : un WSDL dans un contrat `openapi` est refusé, rien n'est écrit."""
    root = tmp_path / "espace"
    root.mkdir()
    assert (
        save_contract(root, Contract("CTR-A", "A", "openapi", domain="ventes"), create=True) == []
    )
    before = (root / "contrats/ventes.ctr-a.contrat.yaml").read_bytes()
    with pytest.raises(ContractError) as exc:
        deposit_version(root, "CTR-A", "v1", "service.wsdl", _WSDL11.encode())
    # Le détail dit le format reconnu ; vide si le fichier n'est pas un contrat reconnu.
    assert (exc.value.code, exc.value.detail) == ("contract_version_format_mismatch", "wsdl")
    with pytest.raises(ContractError) as exc:
        deposit_version(root, "CTR-A", "v1", "service.yaml", _WSDL11.encode())
    assert (exc.value.code, exc.value.detail) == ("contract_version_format_mismatch", "")
    assert [f.name for f in (root / "contrats").iterdir()] == ["ventes.ctr-a.contrat.yaml"]
    assert (root / "contrats/ventes.ctr-a.contrat.yaml").read_bytes() == before


_SECRET_URL = "https://jean:motdepasse@portail.exemple.test/openapi.yaml"


@pytest.mark.parametrize(
    "url",
    [
        # Mal formées (ticket d0290bb2) : refus nommé, pas d'exception.
        "http://[::1",
        "http://[foo]/x",
        "https://api..example.com/openapi.yaml",
        # Identifiant dans l'URL (ticket 3ca21178), avec ou sans mot de passe.
        _SECRET_URL,
        "https://jean@portail.exemple.test/openapi.yaml",
        # Les autres règles de la lecture par URL.
        "ftp://portail.exemple.test/openapi.yaml",
        "https://portail.exemple.test:99999/openapi.yaml",
        "https://portail.exemple.test/" + "a" * 2000,
    ],
)
def test_depot_url_refusee_contract_version_url_invalid_rien_ecrit(
    tmp_path: Path, url: str
) -> None:
    root = tmp_path / "espace"
    root.mkdir()
    assert save_contract(root, Contract("API", "A", "openapi", domain="ventes"), create=True) == []
    before = {f.name: f.read_bytes() for f in (root / "contrats").iterdir()}
    with pytest.raises(ContractError) as exc:
        deposit_version(root, "API", "v1", "api.yaml", _OPENAPI_V1.encode(), url=url)
    assert exc.value.code == "contract_version_url_invalid"
    # Le détail rendu à l'écran (et journalisé) ne porte pas le secret.
    assert "motdepasse" not in exc.value.detail
    assert {f.name: f.read_bytes() for f in (root / "contrats").iterdir()} == before


@pytest.mark.parametrize(
    "url", ["https://portail.exemple.test/openapi.yaml", "http://10.0.0.5/openapi.yaml"]
)
def test_depot_url_sans_identifiant_acceptee_meme_privee(tmp_path: Path, url: str) -> None:
    # Ticket 3ca21178, critère 3 : le serveur ne lit pas l'URL d'un dépôt (portail SSO
    # interne ouvert dans le navigateur) ; une adresse privée y reste acceptée.
    root = tmp_path / "espace"
    root.mkdir()
    assert save_contract(root, Contract("API", "A", "openapi", domain="ventes"), create=True) == []
    updated, _ = deposit_version(root, "API", "v1", "api.yaml", _OPENAPI_V1.encode(), url=url)
    assert updated.versions[0].url == url


@pytest.mark.parametrize("url", ["http://[::1", _SECRET_URL])
def test_manifeste_a_url_invalide_lisible_version_signalee(tmp_path: Path, url: str) -> None:
    """Tickets d0290bb2 et 3ca21178 : un manifeste écrit à la main se lit, la version est
    signalée, sans exception ni secret dans le détail."""
    root = tmp_path / "espace"
    root.mkdir()
    assert save_contract(root, Contract("API", "A", "openapi", domain="ventes"), create=True) == []
    good = "https://portail.exemple.test/openapi.yaml"
    deposit_version(root, "API", "v1", "api.yaml", _OPENAPI_V1.encode(), url=good)
    manifest = root / "contrats/ventes.api.contrat.yaml"
    manifest.write_text(manifest.read_text("utf-8").replace(good, url), "utf-8")
    found = read_contracts(root)
    [problem] = [p for p in found.problems if p.code == "contract_version_url_invalid"]
    assert "motdepasse" not in problem.detail
    assert [c.key for c in found.contracts] == ["API"]
    # Ce que la fiche du contrat reçoit : l'URL sans l'identifiant (critère 5 de 3ca21178).
    payload = _version_payload(root, RawContracts(), found.contracts[0], 0, found.problems)
    assert "motdepasse" not in payload["url"]
    assert payload["problems"][0]["code"] == "contract_version_url_invalid"


def test_url_a_jeton_acceptee_masquee_a_l_ecran_intacte_dans_git(tmp_path: Path) -> None:
    """Décision de Gael (ticket 3ca21178) : un paramètre qui ressemble à un jeton est masqué
    dans ce que la fiche reçoit ; le manifeste garde l'URL saisie (rien n'est réécrit)."""
    root = tmp_path / "espace"
    root.mkdir()
    assert save_contract(root, Contract("API", "A", "openapi", domain="ventes"), create=True) == []
    url = "https://portail.exemple.test/openapi.yaml?version=2&api_key=cle-secrete"
    deposit_version(root, "API", "v1", "api.yaml", _OPENAPI_V1.encode(), url=url)
    found = read_contracts(root)
    payload = _version_payload(root, RawContracts(), found.contracts[0], 0, found.problems)
    assert payload["url"] == "https://portail.exemple.test/openapi.yaml?version=2&api_key=***"
    assert url in (root / "contrats/ventes.api.contrat.yaml").read_text("utf-8")


def test_date_de_mise_a_jour_au_depot(tmp_path: Path) -> None:
    """Ticket 4fe25600 : « Mise à jour le » = le dernier dépôt qui a changé le fichier."""
    root = tmp_path / "espace"
    root.mkdir()
    save_contract(root, Contract("CTR-A", "A", "openapi", domain="ventes"), create=True)
    first, _ = deposit_version(
        root, "CTR-A", "v1", "v1.yaml", _OPENAPI_V1.encode(), now="2026-01-02T03:04:05Z"
    )
    assert first.versions[0].updated_at == "2026-01-02T03:04:05Z"
    manifest = yaml.safe_load((root / "contrats/ventes.ctr-a.contrat.yaml").read_text("utf-8"))
    assert manifest["versions"][0]["mis_a_jour_le"] == "2026-01-02T03:04:05Z"
    assert read_contracts(root).contracts[0].versions[0].updated_at == "2026-01-02T03:04:05Z"
    # Le même fichier redéposé : la version n'a pas changé, elle garde sa date.
    same, replaced = deposit_version(
        root, "CTR-A", "v1", "v1.yaml", _OPENAPI_V1.encode(), now="2026-03-04T05:06:07Z"
    )
    assert replaced
    assert same.versions[0].updated_at == "2026-01-02T03:04:05Z"
    # Un contenu différent : la date suit.
    changed = _OPENAPI_V1.replace("version: 1.0.0", "version: 1.0.1")
    other, _ = deposit_version(
        root, "CTR-A", "v1", "v1.yaml", changed.encode(), now="2026-03-04T05:06:07Z"
    )
    assert other.versions[0].updated_at == "2026-03-04T05:06:07Z"
    # Sans date fournie, l'horloge (UTC, à la seconde).
    third, _ = deposit_version(root, "CTR-A", "v2", "v2.yaml", _OPENAPI_V1.encode())
    assert len(third.versions[1].updated_at) == len("2026-01-02T03:04:05Z")
    assert third.versions[1].updated_at.endswith("Z")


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
        assert (
            save_contract(root, Contract("CTR-A", "A", "openapi", domain="ventes"), create=True)
            == []
        )
        # La date du dépôt est fixée : seule l'horloge pourrait faire différer les octets.
        deposit_version(
            root, "CTR-A", "v1", "v1.yaml", _OPENAPI_V1.encode(), now="2026-01-02T03:04:05Z"
        )
    for rel in ("contrats/ventes.ctr-a.contrat.yaml", "contrats/ventes.ctr-a.v1.version.yaml"):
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
        author_email="a@a",
        force=False,
        parsers=["openapi", "graphql", "wsdl"],
    )


async def test_la_version_git_suit_la_collecte(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critères 1 et 2 : la version marquée suit le contrat Git d'une collecte à
    l'autre, sans aucune écriture dans `contrats/` ; le fichier déposé n'est jamais
    collecté dans raw. Le contenu se lit en base (ticket fe9b62bd) : la vue ne porte
    que le manifeste de la source."""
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
        domain="ventes",
    )
    soap = Contract(
        "CTR-SOAP", "SOAP", "wsdl", (ContractVersion("v1", source="api", path="soap/c.wsdl"),)
    )

    # L'espace tel que l'écran le lit : `contrats/` et le manifeste de la source ; raw
    # est celui que la collecte vient d'inscrire en base.
    root = tmp_path / "espace"
    _source(root, "api")

    async def content(c: Contract) -> str:
        async with collector._pool.acquire() as conn:
            raw = await db_raw_contracts(conn, space.id)
            rel = version_content_path(root, raw, c, c.versions[0])
            assert rel is not None
            found = split_raw_path(rel)
            assert found is not None
            loaded = await db_with_contents(conn, space.id, raw, [found])
        data = read_content(root, loaded, rel)
        assert data is not None
        return data.decode("utf-8")

    assert save_contract(root, contract, create=True) == []
    assert "version: 1.0.0" in await content(contract)
    assert await content(soap) == _WSDL11
    manifest = (root / "contrats/ventes.ctr-commandes.contrat.yaml").read_bytes()

    (work / "api/v2/openapi.yaml").write_text(_OPENAPI_V1.replace("1.0.0", "1.1.0"), "utf-8")
    _push(work)
    await _collect(collector, space, url)
    assert "version: 1.1.0" in await content(contract)
    async with collector._pool.acquire() as conn:
        raw = await db_raw_contracts(conn, space.id)
        objects = await db_list_raw_objects(conn, space.id, "api", with_content=False)
    assert read_contracts(root, raw).problems == []
    # Aucune écriture dans `contrats/` ; rien de `contrats/` dans raw ; aucun fichier
    # raw dans la vue lue.
    assert (root / "contrats/ventes.ctr-commandes.contrat.yaml").read_bytes() == manifest
    assert not any("contrats" in PurePosixPath(o.path).parts for o in objects)
    assert not (root / "sources/api/raw").exists()


def test_exclure_un_repertoire_retire_les_copies_de_tous_les_formats() -> None:
    # La règle de l'exclusion, sur l'état raw d'une source en base (ticket 1e5b3664).
    files: dict[str, str] = {}
    for kind, source in ((GRAPHQL_COPIES, "api/s.graphql"), (WSDL_COPIES, "soap/c.wsdl")):
        [rel] = copy_names([source], kind=kind).values()
        files[f"contracts/{rel}"] = "x"
        index = {"version": 1, "contracts": [{"path": rel, "source": source}]}
        files[kind.index] = json.dumps(index)
    pruned = prune_excluded(files, ["api"])
    assert pruned.removed == ["contracts/api/contrat.full.graphql"]
    assert "contracts/soap/contrat.full.wsdl" in files
    assert set(pruned.rewritten) == {GRAPHQL_COPIES.index}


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


# --- domaines (Gael, 07/12/2026) ------------------------------------------------------


def test_fichiers_a_plat_prefixes_par_le_domaine() -> None:
    """Nommage à plat comme les datasets ; le suffixe de nature évite toute collision,
    même avec un nom de version qui contient des points."""

    def at(inner: str) -> str:
        return contract_file("ventes", "CTR-A", inner)

    assert at("contrat.yaml") == "contrats/ventes.ctr-a.contrat.yaml"
    assert at("versions/1.2.0.yaml") == "contrats/ventes.ctr-a.1.2.0.version.yaml"
    assert at("versions/swagger2/1.2.0.json") == "contrats/ventes.ctr-a.1.2.0.swagger2.json"
    assert at("documents/guide.md") == "contrats/ventes.ctr-a.guide.document.md"
    assert at("schemas/evt/1.0.json") == "contrats/ventes.ctr-a.evt.1.0.schema.json"
    # Une version nommée comme un suffixe ne se confond pas avec l'original converti.
    assert at("versions/1.0.swagger2.yaml") != at("versions/swagger2/1.0.yaml")
    # Un chemin interne de forme inconnue ne désigne aucun fichier, et reste sous contrats/.
    assert "/" not in at("../../etc/passwd").removeprefix("contrats/")


def test_domaine_obligatoire(tmp_path: Path) -> None:
    root = tmp_path / "espace"
    root.mkdir()
    problems = save_contract(root, Contract("CTR-A", "A", "openapi"), create=True)
    assert [(p.code, p.detail) for p in problems] == [("contract_domain_invalid", "CTR-A")]
    assert not (root / "contrats").exists()


def test_changer_de_domaine_renomme_les_fichiers(tmp_path: Path) -> None:
    root = _space(tmp_path)
    before = sorted(f.name for f in (root / "contrats").iterdir())
    moved = move_contract(root, "CTR-COMMANDES", "logistique")
    assert moved.domain == "logistique"
    after = sorted(f.name for f in (root / "contrats").iterdir())
    assert after == [n.replace("ventes.", "logistique.", 1) for n in before]
    # Le manifeste n'est pas réécrit : seul son nom change.
    assert read_contract(root, "CTR-COMMANDES") == moved
    assert read_contracts(root, _raw()).problems == []
    assert contract_domains(root) == ["logistique"]
    with pytest.raises(ContractError) as exc:
        move_contract(root, "CTR-COMMANDES", "Pas Un Slug")
    assert exc.value.code == "contract_domain_invalid"
    # Même domaine : rien ne change.
    assert move_contract(root, "CTR-COMMANDES", "logistique") == moved


def test_liste_des_domaines_et_cle_unique(tmp_path: Path) -> None:
    root = tmp_path / "espace"
    root.mkdir()
    for key, domain in (("CTR-A", "ventes"), ("CTR-B", "logistique"), ("CTR-C", "ventes")):
        assert save_contract(root, Contract(key, key, "openapi", domain=domain), create=True) == []
    assert contract_domains(root) == ["logistique", "ventes"]
    # La clé reste unique parmi tous les contrats, quel que soit le domaine.
    taken = save_contract(root, Contract("CTR-A", "A", "openapi", domain="achats"), create=True)
    assert [p.code for p in taken] == ["contract_key_duplicate"]
    assert read_contract(root, "CTR-B") == Contract(
        "CTR-B", "CTR-B", "openapi", domain="logistique"
    )


def test_un_json_recu_est_range_en_yaml() -> None:
    # Gael, 08/12/2026 : « quand je télécharge un contrat en JSON, il faut le convertir
    # automatiquement en YAML ». Même document ; un autre format ou un YAML : tel quel.
    from ossie_studio.contrats.format import converted_deposit

    raw = b'{"openapi": "3.0.3", "info": {"title": "\u00c9", "version": "1"}, "paths": {}}'
    received = converted_deposit("openapi", "api.json", raw)
    assert received.filename == "api.yaml" and received.original is None
    text = received.content.decode()
    assert text.startswith("openapi: 3.0.3") and "title: É" in text
    assert yaml.safe_load(text) == json.loads(raw)
    as_yaml = b"openapi: 3.0.3\ninfo: {title: A, version: '1'}\npaths: {}\n"
    assert converted_deposit("openapi", "api.yaml", as_yaml).content == as_yaml


# --- Liens symboliques du dépôt (ticket 15e80eea) ---------------------------------------------
# Un lien poussé sur la forge n'est jamais suivi : la version, le document, le schéma ou
# le manifeste qu'il remplace sont absents, et rien n'est écrit à travers lui.

_API = Contract(
    key="API",
    name="Mon API",
    format="openapi",
    domain="d",
    versions=(
        ContractVersion("v1", file="versions/v1.yaml"),
        ContractVersion("v2", file="versions/v2.yaml", original="versions/swagger2/v2.yaml"),
    ),
    documents=(ContractDocument("guide", "Le guide"),),
    schemas=(
        OperationSchema(
            "evt",
            "Événement",
            "GET /x",
            "json-schema",
            versions=(SchemaVersion("1", "schemas/evt/1.json"),),
        ),
    ),
)
_API_MANIFEST = "contrats/d.api.contrat.yaml"
_API_V1 = "contrats/d.api.v1.version.yaml"
_LINKED_NAMES = {
    "v1": _API_V1,
    "v2": "contrats/d.api.v2.version.yaml",
    "original": "contrats/d.api.v2.swagger2.yaml",
    "document": "contrats/d.api.guide.document.md",
    "schema": "contrats/d.api.evt.1.schema.json",
}


def test_noms_a_plat_du_contrat_des_tests_de_liens() -> None:
    """Les chemins liés ci-dessous sont bien ceux que le manifeste désigne."""
    assert _API_MANIFEST == contract_file("d", "API", "contrat.yaml")
    assert _LINKED_NAMES == {
        "v1": contract_file("d", "API", "versions/v1.yaml"),
        "v2": contract_file("d", "API", "versions/v2.yaml"),
        "original": contract_file("d", "API", "versions/swagger2/v2.yaml"),
        "document": contract_file("d", "API", "documents/guide.md"),
        "schema": contract_file("d", "API", "schemas/evt/1.json"),
    }


@pytest.mark.parametrize(
    "target",
    ["{secret}", "../../serveur/secret.env", "d.api.contrat.yaml", "nulle-part.yaml", "chaine"],
    ids=["cible_absolue", "relatif_sortant", "cible_dans_la_vue", "lien_casse", "chaine_de_liens"],
)
def test_fichiers_d_un_contrat_derriere_un_lien_absents_et_jamais_lus(
    tmp_path: Path, target: str
) -> None:
    links = {rel: ("maillon" if target == "chaine" else target) for rel in _LINKED_NAMES.values()}
    if target == "chaine":
        links["contrats/maillon"] = "{secret}"
    tree = linked_tree(tmp_path, {_API_MANIFEST: dump_contract(_API)}, links)
    root, raw = tree.root, RawContracts()
    contract = read_contract(root, "API")
    assert contract is not None
    for version in contract.versions:
        assert version_content_path(root, raw, contract, version) is None
        assert version_operations(root, raw, contract, version) == set()
    assert document_content_path(root, raw, contract, contract.documents[0]) is None
    for rel in _LINKED_NAMES.values():
        assert read_content(root, raw, rel) is None, rel
    # Signalé comme un fichier manquant, sans erreur et sans lire la cible (aucune version
    # lisible : l'opération du schéma n'est donc pas connue non plus).
    codes = sorted(p.code for p in check_contract(root, contract, _API_MANIFEST, raw))
    assert codes == [
        "contract_document_file_missing",
        "contract_schema_operation_unknown",
        "contract_schema_version_file_missing",
        "contract_version_file_invalid",
        "contract_version_file_missing",
    ]
    assert contract_files(root, "d", "API") == [_API_MANIFEST]
    assert SECRET_TEXT.strip() not in repr(read_contracts(root, raw))
    assert tree.intact()


def test_manifeste_derriere_un_lien_n_est_pas_un_contrat(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        {_API_MANIFEST: dump_contract(_API)},
        {
            "contrats/d.lie.contrat.yaml": "d.api.contrat.yaml",
            "contrats/d.dehors.contrat.yaml": "{outside}/manifeste.yaml",
            "sources/crm/manifest.yaml": "{secret}",
        },
        outside_files={"manifeste.yaml": "cle: DEHORS\nnom: SECRET\nformat: openapi\n"},
    )
    root = tree.root
    assert contract_manifests(root) == [_API_MANIFEST]
    assert find_manifest(root, "LIE") is None and find_manifest(root, "DEHORS") is None
    assert read_contract(root, "DEHORS") is None
    assert [c.key for c in read_contracts(root).contracts] == ["API"]
    with pytest.raises(OSError):
        read_manifest(root, "contrats/d.dehors.contrat.yaml")
    # Le manifeste lié d'une source ne fait pas exister la source.
    assert source_exists(root, "crm") is False


def test_dossier_contrats_derriere_un_lien_vide_et_non_lu(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        {"README.txt": "x\n"},
        {"contrats": "{outside}"},
        outside_files={"d.api.contrat.yaml": dump_contract(_API), "d.api.v1.version.yaml": "x\n"},
    )
    root = tree.root
    assert (root / _API_MANIFEST).is_file()  # sans garde, le dossier lié est lu
    assert contract_manifests(root) == []
    assert find_manifest(root, "API") is None
    assert contract_files(root, "d", "API") == []
    assert read_contracts(root).contracts == []


def test_ecritures_d_un_contrat_a_travers_un_lien_refusees(tmp_path: Path) -> None:
    openapi = _OPENAPI_V1.encode()
    tree = linked_tree(
        tmp_path,
        {_API_MANIFEST: dump_contract(replace(_API, versions=(), documents=(), schemas=()))},
        {
            _API_V1: "{secret}",
            "contrats/d.api.guide.document.md": "{outside}/neuf.md",
            "contrats/d.autre.contrat.yaml": "{outside}/neuf.yaml",
            "contrats/e.api.contrat.yaml": "{secret}",
        },
    )
    root = tree.root
    refusals = [
        lambda: deposit_version(root, "API", "v1", "api.yaml", openapi),
        lambda: add_document(root, RawContracts(), "API", ContractDocument("guide", "Le guide")),
        lambda: move_contract(root, "API", "e"),
    ]
    for attempt in refusals:
        with pytest.raises(ContractError) as exc:
            attempt()
        assert exc.value.code == "draft_path_invalid"
    with pytest.raises(ContractError) as exc:
        save_contract(root, Contract("AUTRE", "Autre", "openapi", domain="d"), create=True)
    assert exc.value.code == "draft_path_invalid"
    assert tree.intact()
    for rel in (_API_V1, "contrats/e.api.contrat.yaml"):
        assert (root / rel).is_symlink()
    # Un fichier ordinaire s'écrit toujours.
    deposit_version(root, "API", "v3", "api.yaml", openapi)
    assert (root / "contrats/d.api.v3.version.yaml").read_bytes() == openapi
