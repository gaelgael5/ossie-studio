"""Contrats d'import : répertoire dédié, page « Connecteurs Imports » du menu Réglages
(ticket docflow 7b164d3f, epic « Imports par API »).

Un contrat d'import est rangé dans son répertoire dédié (`contrats-imports/`, proposition
en attente de validation), jamais dans l'espace Contrats, raw ou l'index des contrats
exposés. Formats acceptés : OpenAPI 3.x, Swagger 2.0, GraphQL ; un autre fichier est
refusé et rien n'est écrit. Un contrat utilisé par des imports ne se supprime pas.
"""

from __future__ import annotations

import json
import signal
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.contrats import indexed as contrats_indexed
from ossie_studio.contrats.format import ContractError, exposures
from ossie_studio.contrats.format import read_contracts as read_exposed_contracts
from ossie_studio.doc_index.extract import index_file
from ossie_studio.imports.contracts import (
    IMPORT_CONTRACTS_DIR,
    MANIFEST_LAYOUT,
    MANIFEST_NAME,
    ContractInUse,
    analyze_file,
    contract_uses,
    create_contract,
    delete_contract,
    deposit_version,
    manifest_path,
    read_contract,
    read_contracts,
    version_content_path,
)
from ossie_studio.imports.declaration import (
    ImportDeclaration,
    dump_declaration,
    parse_declaration,
)
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contracts_graphql_wsdl import _INTROSPECTION, _SDL, _WSDL11

PASSWORD = "motdepasse-solide"

OPENAPI = """openapi: 3.1.0
info:
  title: API Commandes
  version: 2.4.0
paths:
  /commandes:
    get:
      summary: Lister les commandes
      responses:
        '200':
          description: ok
"""

SWAGGER = """swagger: "2.0"
info:
  title: API Clients
  version: 1.2.0
paths:
  /clients:
    get:
      responses:
        '200':
          description: ok
          schema:
            $ref: '#/definitions/Client'
definitions:
  Client:
    type: object
    properties:
      nom: {type: string}
"""


# Deux imports qui citent CTR-COMMANDES : la référence que le format « API REST »
# (ticket cca4fc61) remplira dans la déclaration.
USES: dict[str, str | None] = {
    "referentiels/pays/modele.schema.yaml": "type: object\nproperties: {}\n",
    "referentiels/pays/imports/depuis-api.yaml": (
        "label: Pays depuis l'API\nformat: json\ncontract: CTR-COMMANDES\n"
    ),
    "cartographie/imports/application/catalogue.yaml": (
        "label: Catalogue\nformat: json\ncontract: CTR-COMMANDES\n"
    ),
}


# --- Rangement (une seule constante) -------------------------------------------------------


def test_rangement_dans_une_seule_constante() -> None:
    """Le chemin et le nom du manifeste viennent de `MANIFEST_LAYOUT` (proposition faite
    à Gael, en attente de validation)."""
    assert MANIFEST_LAYOUT == "contrats-imports/{key}/contrat.yaml"
    assert (IMPORT_CONTRACTS_DIR, MANIFEST_NAME) == ("contrats-imports", "contrat.yaml")
    assert manifest_path("CTR-COMMANDES") == "contrats-imports/ctr-commandes/contrat.yaml"


# --- Analyse d'un fichier ------------------------------------------------------------------


def test_formats_acceptes() -> None:
    oas = analyze_file("openapi.yaml", OPENAPI.encode())
    assert (oas.format, oas.spec, oas.version, oas.title, oas.operations) == (
        "openapi",
        "openapi",
        "3.1.0",
        "API Commandes",
        1,
    )
    swagger = analyze_file("swagger.yaml", SWAGGER.encode())
    assert (swagger.format, swagger.spec, swagger.version, swagger.declared_version) == (
        "openapi",
        "swagger",
        "2.0",
        "1.2.0",
    )
    assert analyze_file("schema.graphql", _SDL.encode()).format == "graphql"
    intro = analyze_file("schema.json", json.dumps(_INTROSPECTION).encode())
    assert (intro.format, intro.extension) == ("graphql", "json")


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("service.wsdl", _WSDL11),
        ("config.yaml", "nom: ventes\nport: 8080\n"),
        ("package.json", '{"name": "front"}'),
        ("notes.txt", "openapi: 3.0.0\n"),
    ],
)
def test_ni_openapi_ni_graphql_refuse(filename: str, content: str) -> None:
    with pytest.raises(ContractError) as refused:
        analyze_file(filename, content.encode())
    assert refused.value.code == "import_contract_unrecognized"


def test_mal_forme_refuse_avec_la_cause() -> None:
    broken = SWAGGER.replace(
        "nom: {type: string}", "nom: {type: string}\n      adresse: {$ref: '#/definitions/Absent'}"
    )
    with pytest.raises(ContractError) as refused:
        analyze_file("swagger.yaml", broken.encode())
    assert (refused.value.code, refused.value.detail) == (
        "contract_version_malformed",
        "ref_missing",
    )


# --- Ancres YAML imbriquées (ticket 6b54d76f) ---------------------------------------

_OAS_HEAD = "openapi: 3.0.1\ninfo: {title: T, version: '1'}\npaths: {}\n"
_SWAGGER_HEAD = "swagger: '2.0'\ninfo: {title: T, version: '1'}\npaths: {}\n"


def bomb(levels: int, head: str = _OAS_HEAD, section: str = "components:\n  schemas:\n") -> bytes:
    """Le contrat du ticket : chaque ancre cite huit fois la précédente — moins d'un Ko,
    8^(niveaux-1) nœuds une fois déplié."""
    anchors = "x-a0: &a0 {type: string}\n" + "".join(
        f"x-a{i}: &a{i} {{allOf: [{', '.join([f'*a{i - 1}'] * 8)}]}}\n" for i in range(1, levels)
    )
    return (head + anchors + section + f"    A: *a{levels - 1}\n").encode()


def merge_bomb(levels: int) -> bytes:
    """La même bombe par clés de fusion : `<<: [*a, *a, …]` se déplie dès la construction
    des valeurs, avant tout parcours du document."""
    anchors = "x-a0: &a0 {k0: 1}\n" + "".join(
        f"x-a{i}: &a{i} {{<<: [{', '.join([f'*a{i - 1}'] * 8)}], k{i}: 1}}\n"
        for i in range(1, levels)
    )
    return (_OAS_HEAD + anchors + f"components:\n  schemas:\n    A: *a{levels - 1}\n").encode()


RECURSIVE = (
    _OAS_HEAD + "components:\n  schemas:\n    A: &a\n      type: object\n"
    "      properties:\n        self: *a\n"
).encode()


@contextmanager
def deadline(seconds: float) -> Iterator[None]:
    """Borne propre au test : sans la correction, l'analyse dure des heures."""

    def expired(*_args: Any) -> None:
        raise TimeoutError(f"plus de {seconds} s")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def test_ancres_imbriquees_refusees_en_moins_d_une_seconde() -> None:
    """Critère 1 : 12 niveaux, moins de 800 octets."""
    raw = bomb(12)
    assert len(raw) < 800
    started = time.perf_counter()
    with deadline(5), pytest.raises(ContractError) as refused:
        analyze_file("api.yaml", raw)
    assert time.perf_counter() - started < 1
    assert (refused.value.code, refused.value.detail) == (
        "contract_version_malformed",
        "yaml_alias_expansion",
    )


def test_ancres_par_cles_de_fusion_refusees_en_moins_d_une_seconde() -> None:
    """La clé de fusion se déplie au chargement : le contrôle porte sur les nœuds YAML,
    avant que les valeurs soient construites."""
    started = time.perf_counter()
    with deadline(5), pytest.raises(ContractError) as refused:
        analyze_file("api.yaml", merge_bomb(12))
    assert time.perf_counter() - started < 1
    assert refused.value.detail == "yaml_alias_expansion"


def test_alias_recursif_refuse_nomme() -> None:
    """Critère 3 : jamais de RecursionError."""
    with deadline(5), pytest.raises(ContractError) as refused:
        analyze_file("api.yaml", RECURSIVE)
    assert (refused.value.code, refused.value.detail) == (
        "contract_version_malformed",
        "yaml_alias_recursive",
    )


def test_imbrication_trop_profonde_refusee_nommee() -> None:
    """libyaml lit 5 000 niveaux d'imbrication : les parcours récursifs qui suivent ne
    doivent pas épuiser la pile."""
    deep = _OAS_HEAD + "components:\n  schemas:\n    A: " + "[" * 5000 + "]" * 5000 + "\n"
    with deadline(5), pytest.raises(ContractError) as refused:
        analyze_file("api.yaml", deep.encode())
    assert refused.value.detail == "yaml_too_deep"


def test_swagger2_memes_garanties() -> None:
    """Critère 5 : par `analyze_file` et par la conversion `swagger2.convert_file`."""
    from ossie_studio.parsers import swagger2
    from ossie_studio.parsers.openapi import OpenApiError

    exploded = bomb(12, _SWAGGER_HEAD, "definitions:\n")
    recursive = RECURSIVE.replace(b"openapi: 3.0.1", b"swagger: '2.0'").replace(
        b"components:\n  schemas:\n    A:", b"definitions:\n  A:"
    )
    cases = (
        (exploded, "yaml_alias_expansion", "yaml_alias_expansion"),
        # La conversion nommait déjà une ancre récursive ainsi : nom gardé.
        (recursive, "yaml_alias_recursive", "swagger_unconvertible"),
    )
    for raw, analysis_code, conversion_code in cases:
        with deadline(5):
            with pytest.raises(ContractError) as refused:
                analyze_file("swagger.yaml", raw)
            assert refused.value.detail == analysis_code
            with pytest.raises(OpenApiError) as unconverted:
                swagger2.convert_file("swagger.yaml", raw)
            assert unconverted.value.code == conversion_code


def test_ancres_legitimes_toujours_acceptees() -> None:
    """Critère 4 : un schéma défini une fois et cité cinquante fois ; une clé de fusion."""
    error = "x-erreur: &erreur {description: erreur, content: {application/json: {schema: {type: object, properties: {code: {type: string}, message: {type: string}}}}}}\n"  # noqa: E501
    routes = "".join(
        f"  /r{i}:\n    get:\n      responses:\n        '200': {{description: ok}}\n"
        f"        '500': *erreur\n"
        for i in range(50)
    )
    merged = (
        "components:\n  schemas:\n"
        "    Commun: &commun {type: object, properties: {id: {type: string}}}\n"
        "    Commande:\n      <<: *commun\n      description: une commande\n"
    )
    raw = (_OAS_HEAD.replace("paths: {}\n", "") + error + "paths:\n" + routes + merged).encode()
    with deadline(5):
        found = analyze_file("api.yaml", raw)
    assert (found.operations, found.title) == (50, "T")
    swagger = (
        _SWAGGER_HEAD + "x-champ: &champ {type: string}\ndefinitions:\n"
        "  Client: {type: object, properties: {nom: *champ, prenom: *champ}}\n"
    )
    assert analyze_file("swagger.yaml", swagger.encode()).spec == "swagger"


# --- Écritures -----------------------------------------------------------------------------


def test_deposer_cree_le_repertoire_dedie(tmp_path: Path) -> None:
    created = create_contract(
        tmp_path, "CTR-COMMANDES", "API Commandes", "v2", "api.yaml", OPENAPI.encode()
    )
    assert (created.format, [v.file for v in created.versions]) == ("openapi", ["versions/v2.yaml"])
    assert (tmp_path / "contrats-imports/ctr-commandes/versions/v2.yaml").read_text() == OPENAPI
    manifest = (tmp_path / "contrats-imports/ctr-commandes/contrat.yaml").read_text()
    assert "cle: CTR-COMMANDES" in manifest and "format: openapi" in manifest
    assert [c.key for c in read_contracts(tmp_path).contracts] == ["CTR-COMMANDES"]
    assert read_contracts(tmp_path).problems == []
    with pytest.raises(ContractError) as taken:
        create_contract(tmp_path, "CTR-COMMANDES", "Encore", "v1", "api.yaml", OPENAPI.encode())
    assert taken.value.code == "contract_key_duplicate"


def test_refus_avant_toute_ecriture(tmp_path: Path) -> None:
    with pytest.raises(ContractError):
        create_contract(tmp_path, "CTR-SOAP", "SOAP", "v1", "service.wsdl", _WSDL11.encode())
    with pytest.raises(ContractError) as bad_key:
        create_contract(tmp_path, "mauvaise clé", "X", "v1", "api.yaml", OPENAPI.encode())
    assert bad_key.value.code == "contract_key_invalid"
    assert not (tmp_path / IMPORT_CONTRACTS_DIR).exists()


def test_remplacer_une_version(tmp_path: Path) -> None:
    create_contract(tmp_path, "CTR-ARTICLES", "Articles", "v1", "schema.graphql", _SDL.encode())
    with pytest.raises(ContractError) as taken:
        deposit_version(
            tmp_path, "CTR-ARTICLES", "v1", "s.graphql", _SDL.encode(), replace_existing=False
        )
    assert taken.value.code == "contract_version_taken"
    intro = json.dumps(_INTROSPECTION).encode()
    updated, replaced = deposit_version(
        tmp_path, "CTR-ARTICLES", "v1", "schema.json", intro, replace_existing=True
    )
    assert replaced and [v.file for v in updated.versions] == ["versions/v1.json"]
    assert not (tmp_path / "contrats-imports/ctr-articles/versions/v1.graphql").exists()
    with pytest.raises(ContractError) as mismatch:
        deposit_version(
            tmp_path, "CTR-ARTICLES", "v2", "api.yaml", OPENAPI.encode(), replace_existing=False
        )
    assert (mismatch.value.code, mismatch.value.detail) == (
        "contract_version_format_mismatch",
        "openapi",
    )


def test_manifeste_modifie_a_la_main_ne_fait_rien_lire_ailleurs(tmp_path: Path) -> None:
    """Un fichier de version qui sort de versions/ n'est ni disponible ni téléchargeable."""
    create_contract(tmp_path, "CTR-ARTICLES", "Articles", "v1", "schema.graphql", _SDL.encode())
    contract = read_contract(tmp_path, "CTR-ARTICLES")
    assert contract is not None
    [version] = contract.versions
    assert version_content_path(tmp_path, contract, version) == (
        "contrats-imports/ctr-articles/versions/v1.graphql"
    )
    manifest = tmp_path / manifest_path("CTR-ARTICLES")
    manifest.write_text(manifest.read_text().replace("versions/v1.graphql", "../../secret.graphql"))
    (tmp_path / "secret.graphql").write_text(_SDL)
    tampered = read_contract(tmp_path, "CTR-ARTICLES")
    assert tampered is not None
    assert version_content_path(tmp_path, tampered, tampered.versions[0]) is None


# --- Jamais dans l'espace Contrats, raw ou l'index des contrats exposés --------------------


def test_absent_de_l_espace_contrats_de_raw_et_de_l_index(tmp_path: Path) -> None:
    create_contract(tmp_path, "CTR-COMMANDES", "API Commandes", "v2", "api.yaml", OPENAPI.encode())
    # Espace Contrats et badges « Exposé » de l'explorateur raw.
    assert read_exposed_contracts(tmp_path).contracts == []
    assert read_exposed_contracts(tmp_path).problems == []
    assert exposures(tmp_path) == []
    # Rien sous une source (raw).
    assert not (tmp_path / "sources").exists()
    # Index des documents : aucun fait de contrat pour le répertoire dédié.
    for rel in (
        "contrats-imports/ctr-commandes/contrat.yaml",
        "contrats-imports/ctr-commandes/versions/v2.yaml",
    ):
        data = (tmp_path / rel).read_bytes()
        assert not contrats_indexed.is_manifest(rel)
        assert contrats_indexed.file_facts(rel, data) is None
        facts = index_file(rel, data).facts
        assert not {contrats_indexed.MANIFEST_FACT, contrats_indexed.DOCUMENT_FACT} & set(
            facts or {}
        )


# --- Imports qui utilisent un contrat ------------------------------------------------------


def test_reference_du_contrat_dans_la_declaration() -> None:
    decl = ImportDeclaration(slug="clients", label="Clients", format="json", contract="CTR-CLIENTS")
    text = dump_declaration(decl)
    assert "contract: CTR-CLIENTS" in text
    assert parse_declaration("clients", text).contract == "CTR-CLIENTS"
    assert parse_declaration("x", "label: X\nformat: csv\n").contract == ""


def _uses_two_imports(root: Path) -> None:
    """Un import d'un référentiel et un import d'un type de la cartographie qui citent
    le même contrat (la référence que le format « API REST » remplira)."""
    files = {
        **USES,
        "referentiels/pays/imports/fichier.yaml": "label: Fichier\nformat: csv\n",
        "cartographie/imports/application/casse.yaml": "format: [\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text or "")


def test_supprimer_un_contrat_utilise_par_deux_imports(tmp_path: Path) -> None:
    create_contract(tmp_path, "CTR-COMMANDES", "API Commandes", "v2", "api.yaml", OPENAPI.encode())
    _uses_two_imports(tmp_path)
    uses = contract_uses(tmp_path)["CTR-COMMANDES"]
    assert [(u.target, u.owner, u.slug, u.label) for u in uses] == [
        ("referentiel", "pays", "depuis-api", "Pays depuis l'API"),
        ("cartographie", "application", "catalogue", "Catalogue"),
    ]
    with pytest.raises(ContractInUse) as refused:
        delete_contract(tmp_path, "CTR-COMMANDES")
    assert [u.slug for u in refused.value.uses] == ["depuis-api", "catalogue"]
    assert (tmp_path / manifest_path("CTR-COMMANDES")).is_file()


def test_supprimer_un_contrat_libre(tmp_path: Path) -> None:
    create_contract(tmp_path, "CTR-LIBRE", "Libre", "v1", "s.graphql", _SDL.encode())
    delete_contract(tmp_path, "CTR-LIBRE")
    assert not (tmp_path / "contrats-imports/ctr-libre").exists()
    with pytest.raises(ContractError) as missing:
        delete_contract(tmp_path, "CTR-LIBRE")
    assert missing.value.code == "import_contract_not_found"


# --- Par l'API -----------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats-imports{rest}"


async def _draft_paths(space: ApiSpace) -> set[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"] for o in draft["objects"]}


def _create_body(
    key: str = "CTR-COMMANDES", content: str = OPENAPI, filename: str = "api.yaml"
) -> dict[str, str]:
    return {
        "key": key,
        "name": "API Commandes",
        "version": "v2",
        "filename": filename,
        "content": content,
    }


async def test_deposer_un_openapi_depuis_la_page(space: ApiSpace) -> None:
    """Critère 1 : rangé dans le répertoire dédié, dans le brouillon ; absent de
    l'espace Contrats et de raw."""
    analysis = await space.client.post(
        _url(space, "/analyser"), json={"filename": "api.yaml", "content": OPENAPI}
    )
    body = analysis.json()
    assert (body["valid"], body["format"], body["suggested_name"], body["title"]) == (
        True,
        "openapi",
        "v2",
        "API Commandes",
    )
    created = await space.client.post(_url(space), json=_create_body())
    assert created.status_code == 201, created.text
    item = created.json()
    assert (item["key"], item["format"], item["use_count"], item["state"]) == (
        "CTR-COMMANDES",
        "openapi",
        0,
        "created",
    )
    paths = await _draft_paths(space)
    assert {
        "contrats-imports/ctr-commandes/contrat.yaml",
        "contrats-imports/ctr-commandes/versions/v2.yaml",
    } <= paths
    assert not any(p.startswith(("sources/", "contrats/")) for p in paths)
    assert (await space.client.get(f"{space.base}/contrats")).json()["contracts"] == []
    assert (await space.client.get(f"{space.base}/contrats/expositions?source=x")).json() == {
        "exposures": []
    }
    [listed] = (await space.client.get(_url(space))).json()["contracts"]
    assert [v["name"] for v in listed["versions"]] == ["v2"]
    download = await space.client.get(_url(space, "/CTR-COMMANDES/versions/v2/telecharger"))
    assert download.content == OPENAPI.encode()
    assert "ctr-commandes-v2.yaml" in download.headers["content-disposition"]


async def test_fichier_non_reconnu_refuse_rien_n_est_ecrit(space: ApiSpace) -> None:
    """Critère 4 : refus avec le message, rien n'est écrit."""
    analysis = (
        await space.client.post(
            _url(space, "/analyser"), json={"filename": "service.wsdl", "content": _WSDL11}
        )
    ).json()
    assert (analysis["valid"], analysis["error"]["code"]) == (False, "import_contract_unrecognized")
    refused = await space.client.post(
        _url(space), json=_create_body(content=_WSDL11, filename="service.wsdl")
    )
    assert (refused.status_code, refused.json()["error"]) == (422, "import_contract_unrecognized")
    assert not any(p.startswith(IMPORT_CONTRACTS_DIR) for p in await _draft_paths(space))


async def test_remplacer_depuis_la_page(space: ApiSpace) -> None:
    await space.client.post(_url(space), json=_create_body())
    analysis = (
        await space.client.post(
            _url(space, "/analyser"),
            json={"key": "CTR-COMMANDES", "filename": "api.yaml", "content": OPENAPI},
        )
    ).json()
    assert (analysis["suggested_name"], analysis["replaces"]) == ("v2", True)
    graphql = (
        await space.client.post(
            _url(space, "/analyser"),
            json={"key": "CTR-COMMANDES", "filename": "s.graphql", "content": _SDL},
        )
    ).json()
    assert (graphql["valid"], graphql["error"]["code"]) == (
        False,
        "contract_version_format_mismatch",
    )
    taken = await space.client.put(
        _url(space, "/CTR-COMMANDES/versions/v2"), json={"filename": "api.yaml", "content": OPENAPI}
    )
    assert (taken.status_code, taken.json()["error"]) == (409, "contract_version_taken")
    replaced = await space.client.put(
        _url(space, "/CTR-COMMANDES/versions/v2"),
        json={
            "filename": "api.json",
            "content": json.dumps(
                {"openapi": "3.0.3", "info": {"title": "A", "version": "2"}, "paths": {}}
            ),
            "replace": True,
        },
    )
    assert replaced.status_code == 200, replaced.text
    assert [v["file"] for v in replaced.json()["versions"]] == ["versions/v2.json"]


async def test_suppression_refusee_les_deux_imports_nommes(space: ApiSpace) -> None:
    """Critère 3 : refus, les deux imports sont nommés."""
    forge_edit(space, USES)
    await space.client.post(_url(space), json=_create_body())
    [listed] = (await space.client.get(_url(space))).json()["contracts"]
    assert listed["use_count"] == 2
    refused = await space.client.delete(_url(space, "/CTR-COMMANDES"))
    assert refused.status_code == 409
    body = refused.json()
    assert body["error"] == "import_contract_in_use"
    args = body["error_args"]
    assert (args["count"], args["names"]) == (2, "Pays depuis l'API, Catalogue")
    assert [(u["target"], u["owner"], u["slug"]) for u in args["uses"]] == [
        ("referentiel", "pays", "depuis-api"),
        ("cartographie", "application", "catalogue"),
    ]
    assert "contrats-imports/ctr-commandes/contrat.yaml" in await _draft_paths(space)


async def test_supprimer_un_contrat_libre_par_l_api(space: ApiSpace) -> None:
    await space.client.post(_url(space), json=_create_body())
    assert (await space.client.delete(_url(space, "/CTR-COMMANDES"))).status_code == 204
    assert (await space.client.get(_url(space))).json()["contracts"] == []
    missing = await space.client.delete(_url(space, "/CTR-COMMANDES"))
    assert (missing.status_code, missing.json()["error"]) == (404, "import_contract_not_found")


async def _as(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            email,
            capabilities,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(client, email, PASSWORD)
    return client


async def test_droits_la_capacite_qui_protege_les_imports(app: FastAPI, space: ApiSpace) -> None:
    """Lecture avec référentiels ou cartographie en lecture ; écriture avec l'une des
    deux en modification ; les capacités des Contrats n'y donnent pas accès."""
    await space.client.post(_url(space), json=_create_body())
    reader = await _as(app, "ana@example.org", ["spaces:read", "referentiels:read"])
    try:
        assert (await reader.get(_url(space))).status_code == 200
        assert (await reader.post(_url(space), json=_create_body("CTR-B"))).status_code == 403
        assert (await reader.delete(_url(space, "/CTR-COMMANDES"))).status_code == 403
    finally:
        await reader.aclose()
    carto_writer = await _as(
        app, "carl@example.org", ["spaces:read", "cartographie:read", "cartographie:write"]
    )
    try:
        created = await carto_writer.post(_url(space), json=_create_body("CTR-B"))
        assert created.status_code == 201, created.text
    finally:
        await carto_writer.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read", "contrats:read", "contrats:write"])
    try:
        assert (await outsider.get(_url(space))).status_code == 403
        assert (await outsider.post(_url(space), json=_create_body("CTR-C"))).status_code == 403
    finally:
        await outsider.aclose()


async def test_analyse_depuis_la_page_ne_bloque_pas_les_autres_requetes(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket 6b54d76f, critère 6 : l'analyse ne tourne plus dans la boucle d'événements
    (calcul simulé d'1 s)."""
    from ossie_studio.api import import_contracts as api
    from tests.test_contrats_api import _SLOW, _longest_pause, _slowed

    monkeypatch.setattr(api, "analyze_file", _slowed(api.analyze_file))
    analysis, pause = await _longest_pause(
        space.client.post(
            _url(space, "/analyser"), json={"filename": "api.yaml", "content": OPENAPI}
        )
    )
    assert (analysis.status_code, analysis.json()["valid"]) == (200, True)
    assert pause < _SLOW / 2, f"boucle prise {pause:.2f} s pendant l'analyse"
    refused = await space.client.post(
        _url(space, "/analyser"), json={"filename": "api.yaml", "content": bomb(12).decode()}
    )
    assert refused.json()["error"] == {
        "code": "contract_version_malformed",
        "detail": "yaml_alias_expansion",
    }
