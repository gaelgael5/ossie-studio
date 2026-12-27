"""Contrats OpenAPI trouvés dans une source Git (ticket docflow 56be38c6).

Le parseur `openapi`, choisi sur une source Git à côté des parseurs de code, ne
prend que les YAML / JSON dont la racine porte la clé `openapi` (3.x) ; il
identifie les schémas par le chemin du contrat et sa version déclarée.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from ossie_studio.models import GitSpace
from ossie_studio.parsers.base import FileRow, PluginContext, PluginResult
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.openapi import (
    CONTRACT_OPENAPI,
    CONTRACT_SWAGGER,
    TWIN_DIFFERS,
    OpenApiParser,
    inspect_contract,
    repo_prefix,
    sniff_contract,
)
from ossie_studio.parsers.registry import code_plugins, conflicting_glob, select_code_plugins
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.collect_core import KEY_COLLISION, checksum
from tests.test_collect_service import (
    _base_branch,
    _make_bare_with,
    _nothing_written,
    _push,
    _raw,
    setup,
)
from tests.test_contracts_graphql_wsdl import _Raw

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

_CONTRAT_COMMANDES = """openapi: 3.0.3
info:
  title: API Commandes
  version: 1.2.0
paths:
  /commandes:
    post:
      requestBody:
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/Commande'
      responses:
        '201':
          description: créée
components:
  schemas:
    Commande:
      type: object
      properties:
        id:
          type: string
"""

_CONTRAT_FACTURES = """{
  "openapi": "3.1.0",
  "info": {"title": "API Factures", "version": "2"},
  "paths": {},
  "components": {"schemas": {"Commande": {"type": "object",
    "properties": {"numero": {"type": "integer"}}}}}
}
"""

_SWAGGER = """swagger: '2.0'
info:
  title: Vieille API
  version: '0.9'
paths: {}
"""

_CONFIG_YAML = """server:
  port: 8080
  openapi: 3.0.0
"""

_PACKAGE_JSON = '{"name": "front", "version": "1.0.0", "dependencies": {}}'

_MAL_FORME = """openapi: 3.0.3
info:
  title: Cassé
  version: 1.0.0
components:
  schemas:
    A:
      $ref: '#/components/schemas/Absent'
"""


# --- reconnaissance par contenu -------------------------------------------------


def test_sniff_reconnait_la_cle_openapi_a_la_racine() -> None:
    assert sniff_contract("api/commandes.yaml", _CONTRAT_COMMANDES.encode()) == CONTRACT_OPENAPI
    assert sniff_contract("api/factures.json", _CONTRAT_FACTURES.encode()) == CONTRACT_OPENAPI


def test_sniff_ignore_une_cle_openapi_indentee_et_les_autres_fichiers() -> None:
    # `openapi:` sous `server:` n'est pas à la racine : ce n'est pas un contrat.
    assert sniff_contract("config/app.yaml", _CONFIG_YAML.encode()) is None
    assert sniff_contract("front/package.json", _PACKAGE_JSON.encode()) is None
    assert sniff_contract("ci.yml", b"stages: [build]\n") is None
    assert sniff_contract("bin.json", b"\xff\xfe\x00") is None


def test_sniff_signale_swagger_2() -> None:
    assert sniff_contract("old/swagger.yaml", _SWAGGER.encode()) == CONTRACT_SWAGGER
    assert sniff_contract("old/s.json", b'{"swagger": "2.0"}') == CONTRACT_SWAGGER


def test_sniff_garde_un_json_mal_forme_qui_porte_la_cle() -> None:
    # Illisible mais manifestement un contrat : retenu, pour être signalé en erreur.
    assert sniff_contract("api.json", b'{"openapi": "3.0.0", "info": ') == CONTRACT_OPENAPI


def test_repo_prefix_chemin_et_version() -> None:
    assert repo_prefix("services/commandes/openapi.yaml", "1.2.0") == (
        "services-commandes-openapi-1-2-0"
    )
    assert repo_prefix("openapi.json", "") == "openapi"


def test_inspect_contract_decrit_sans_ecrire() -> None:
    found = inspect_contract("api/commandes.yaml", _CONTRAT_COMMANDES.encode())
    assert found is not None
    assert (found.status, found.title, found.version, found.openapi) == (
        "supported",
        "API Commandes",
        "1.2.0",
        "3.0.3",
    )
    swagger = inspect_contract("old/swagger.yaml", _SWAGGER.encode())
    assert swagger is not None and swagger.status == "unsupported"
    assert (swagger.title, swagger.openapi) == ("Vieille API", "2.0")
    broken = inspect_contract("broken.yaml", _MAL_FORME.encode())
    assert broken is not None and (broken.status, broken.error) == ("invalid", "ref_missing")
    assert inspect_contract("front/package.json", _PACKAGE_JSON.encode()) is None


# --- registre ------------------------------------------------------------------


def test_openapi_est_choisissable_sur_une_source_git() -> None:
    assert "openapi" in {p.id for p in code_plugins()}
    [plugin] = select_code_plugins(["openapi"])
    assert "**/*.yaml" in plugin.globs()
    # Aucun conflit déclaré avec les parseurs de code : le contenu départage.
    assert conflicting_glob(["csharp", "openapi", "jsonschema-demo", "markdown"]) is None


# --- collecte ------------------------------------------------------------------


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
        parsers=["csharp", "openapi"],
    )


def _repo_files() -> dict[str, str]:
    return {
        "src/Commande.cs": "namespace App; public class Ligne { public int Q { get; set; } }",
        "services/commandes/openapi.yaml": _CONTRAT_COMMANDES,
        "services/factures/openapi.json": _CONTRAT_FACTURES,
        "old/swagger.yaml": _SWAGGER,
        "config/app.yaml": _CONFIG_YAML,
        "front/package.json": _PACKAGE_JSON,
    }


async def test_collecte_code_et_contrats_ignore_la_configuration(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    report = await _collect(collector, space, url)
    assert report.errors == []
    raw = _raw(tmp_path, space)
    names = {p.name for p in raw.glob("*.schema.yaml")}
    # Deux objets `Commande` de deux contrats : deux schémas distincts.
    commandes = "services-commandes-openapi-1-2-0-commande.schema.yaml"
    factures = "services-factures-openapi-2-commande.schema.yaml"
    assert {"app-ligne.schema.yaml", commandes, factures} <= names
    schema = load_schema((raw / commandes).read_text(encoding="utf-8"))
    assert schema["x-source"]["file"] == "services/commandes/openapi.yaml"
    assert schema["x-used-by"] == ["POST /commandes"]
    other = load_schema((raw / factures).read_text(encoding="utf-8"))
    assert set(other["properties"]) == {"numero"}
    statuts = {f.path: f.statut for f in report.files}
    # Configuration, package.json et Swagger 2.0 : ignorés, pas en erreur.
    for path in ("config/app.yaml", "front/package.json", "old/swagger.yaml"):
        assert statuts[path] == "ignoré", path


async def test_contrat_modifie_seul_retransforme_puis_supprime(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", _repo_files())
    await _collect(collector, space, url)
    changed = _CONTRAT_FACTURES.replace('"integer"', '"string"')
    (work / "services/factures/openapi.json").write_text(changed, encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.read == 1  # seul le contrat modifié est relu
    assert report.modified == 1

    (work / "services/commandes/openapi.yaml").unlink()
    _push(work)
    report = await _collect(collector, space, url)
    assert report.deleted == 1
    raw = _raw(tmp_path, space)
    assert not (raw / "services-commandes-openapi-1-2-0-commande.schema.yaml").exists()
    assert (raw / "services-factures-openapi-2-commande.schema.yaml").exists()


async def test_contrat_mal_forme_signale_les_autres_continuent(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {**_repo_files(), "broken/openapi.yaml": _MAL_FORME}
    url, _ = _make_bare_with(tmp_path, "src", files)
    report = await _collect(collector, space, url)
    assert [e.source for e in report.errors] == ["broken/openapi.yaml"]
    assert report.errors[0].cause == "syntax"
    raw = _raw(tmp_path, space)
    assert (raw / "services-commandes-openapi-1-2-0-commande.schema.yaml").exists()


async def test_rechercher_les_contrats_sans_rien_ecrire(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    found = await collector.find_contracts(
        space=space,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [(c.path, c.status) for c in found] == [
        ("old/swagger.yaml", "unsupported"),
        ("services/commandes/openapi.yaml", "supported"),
        ("services/factures/openapi.json", "supported"),
    ]
    assert found[1].title == "API Commandes" and found[2].openapi == "3.1.0"
    # Rien n'a été écrit.
    await _nothing_written(collector, tmp_path, space)


async def test_rechercher_respecte_les_exclusions(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    found = await collector.find_contracts(
        space=space,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
        exclusions=["services/factures", "old"],
    )
    assert [c.path for c in found] == ["services/commandes/openapi.yaml"]


# --- contrats jumeaux (ticket E3) ---------------------------------------------------

_JUMEAU = {
    "openapi": "3.0.3",
    "info": {"title": "Boutique", "version": "1.0"},
    "paths": {},
    "components": {
        "schemas": {"Commande": {"type": "object", "properties": {"id": {"type": "string"}}}}
    },
}
_COMMANDE = "docs-openapi-1-0-commande.schema.yaml"


def _with(**schemas: dict) -> dict:  # type: ignore[type-arg]
    return {**_JUMEAU, "components": {"schemas": {**_JUMEAU["components"]["schemas"], **schemas}}}


def _run_openapi(files: dict[str, bytes]) -> PluginResult:
    context = PluginContext(
        files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(files.items())],
        contents=files,
        raw=_Raw(),
        params={},
        force=False,
        branch="main",
    )
    return OpenApiParser().run(context)


def _schemas_written(result: PluginResult) -> dict[str, dict]:  # type: ignore[type-arg]
    return {
        w.path: load_schema(w.content) for w in result.writes if w.path.endswith(".schema.yaml")
    }


def test_jumeaux_yaml_et_json_un_seul_schema() -> None:
    files = {
        "docs/openapi.yaml": yaml.safe_dump(_JUMEAU).encode(),
        "docs/openapi.json": json.dumps(_JUMEAU).encode(),
    }
    result = _run_openapi(files)
    assert result.errors == []
    assert result.notes == []
    assert result.statuses == {"docs/openapi.yaml": "traité", "docs/openapi.json": "traité"}
    written = _schemas_written(result)
    assert list(written) == [_COMMANDE]  # la clé d'un contrat seul
    # Le YAML porte `x-source`, quel que soit l'ordre des fichiers.
    assert written[_COMMANDE]["x-source"]["file"] == "docs/openapi.yaml"
    objects = OpenApiParser().parse(dict(reversed(files.items())))
    assert [(o.key, o.sources) for o in objects] == [
        ("docs-openapi-1-0-commande", ["docs/openapi.yaml", "docs/openapi.json"])
    ]
    # Le contrat seul : le même objet, à l'identique.
    alone = _schemas_written(_run_openapi({"docs/openapi.yaml": files["docs/openapi.yaml"]}))
    assert alone == written


def test_jumeaux_yml_yaml_et_trois_fichiers() -> None:
    texte = yaml.safe_dump(_JUMEAU).encode()
    for names in (
        ("docs/openapi.yml", "docs/openapi.yaml"),
        ("docs/openapi.yml", "docs/openapi.yaml", "docs/openapi.json"),
    ):
        result = _run_openapi({n: texte for n in names})
        assert result.errors == [], names
        assert list(_schemas_written(result)) == [_COMMANDE], names


def test_jumeaux_de_versions_differentes_restent_distincts() -> None:
    autre = {**_JUMEAU, "info": {"title": "Boutique", "version": "2.0"}}
    result = _run_openapi(
        {
            "docs/openapi.yaml": yaml.safe_dump(_JUMEAU).encode(),
            "docs/openapi.json": json.dumps(autre).encode(),
        }
    )
    assert result.errors == [] and result.notes == []
    assert sorted(_schemas_written(result)) == [
        _COMMANDE,
        "docs-openapi-2-0-commande.schema.yaml",
    ]


def test_jumeaux_differents_rien_ne_disparait_en_silence() -> None:
    # Un schéma de plus dans le JSON : il est écrit, et le YAML dit ce qui lui manque.
    plus = _with(Facture={"type": "object"})
    result = _run_openapi(
        {
            "docs/openapi.yaml": yaml.safe_dump(_JUMEAU).encode(),
            "docs/openapi.json": json.dumps(plus).encode(),
        }
    )
    assert result.errors == []
    assert sorted(_schemas_written(result)) == [_COMMANDE, "docs-openapi-1-0-facture.schema.yaml"]
    assert [(n.source, n.cause, n.detail) for n in result.notes] == [
        ("docs/openapi.yaml", TWIN_DIFFERS, "Facture (docs/openapi.json)")
    ]
    # Le même nom, deux schémas différents : les deux fichiers en `key_collision`.
    autre = _with(Commande={"type": "object", "properties": {"id": {"type": "integer"}}})
    result = _run_openapi(
        {
            "docs/openapi.yaml": yaml.safe_dump(_JUMEAU).encode(),
            "docs/openapi.json": json.dumps(autre).encode(),
        }
    )
    assert [(e.source, e.cause) for e in result.errors] == [
        ("docs/openapi.json", KEY_COLLISION),
        ("docs/openapi.yaml", KEY_COLLISION),
    ]
    assert "docs/openapi.json" in result.errors[0].detail
    assert "docs/openapi.yaml" in result.errors[0].detail


def test_noms_confondus_dans_un_meme_contrat_toujours_en_collision() -> None:
    meme = _with(commande=_JUMEAU["components"]["schemas"]["Commande"])
    result = _run_openapi({"docs/openapi.yaml": yaml.safe_dump(meme).encode()})
    assert [e.cause for e in result.errors] == [KEY_COLLISION]


async def test_collecte_ajouter_puis_retirer_le_jumeau_ne_change_aucun_objet(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", {"docs/openapi.yaml": yaml.safe_dump(_JUMEAU)})
    report = await _collect(collector, space, url)
    assert report.errors == [] and report.added == 1
    before = (_raw(tmp_path, space) / _COMMANDE).read_text("utf-8")

    (work / "docs/openapi.json").write_text(json.dumps(_JUMEAU), encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.errors == []
    assert (report.added, report.modified, report.deleted) == (0, 0, 0)
    assert (_raw(tmp_path, space) / _COMMANDE).read_text("utf-8") == before

    (work / "docs/openapi.json").unlink()
    _push(work)
    report = await _collect(collector, space, url)
    assert report.errors == []
    assert (report.added, report.modified, report.deleted) == (0, 0, 0)
    assert (_raw(tmp_path, space) / _COMMANDE).read_text("utf-8") == before
