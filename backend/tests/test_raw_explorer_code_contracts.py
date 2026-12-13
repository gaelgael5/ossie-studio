"""Explorateur raw : le contrat OpenAPI reconstruit depuis le code (ticket 4896fcb6,
suite de a3be8bb0). Famille « Contrats OpenAPI auto-buildés » distincte des contrats
déposés, ouverture comme un contrat OpenAPI avec son module nommé, lien depuis la vue
Application et l'aperçu du module. Depuis le ticket 15b74980, un contrat par
contrôleur : tuile titrée de la classe, rangée dans le dossier du contrôleur, et
l'aperçu du module liste ses contrats ; les contrats par module d'une source collectée
avant restent lisibles. Les numéros renvoient aux critères des tickets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.application import dump_functions, module_key, module_schema
from ossie_studio.parsers.conventions import dump_schema, schema_file
from ossie_studio.parsers.openapi_full import CONTRACTS_INDEX, FULL_CONTRACT_NAME
from ossie_studio.sources.code_contracts import (
    SOURCE_CONTRACT,
    code_contract_file,
    file_contract_key,
    sync_code_contracts,
)
from ossie_studio.sources.explorer import (
    CODE_SCOPE_CLASS,
    CODE_SCOPE_FILE,
    CODE_SCOPE_MODULE,
    FAMILY_OPENAPI,
    FAMILY_OPENAPI_CODE,
    ExplorerContract,
    ModuleFacts,
    SchemaSummary,
    SearchCriteria,
    SourceEntries,
    clear_caches,
    code_contracts,
    contract_family,
    contract_matches,
    index_from_entries,
    subtree_file_counts,
)
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_raw_explorer import _manifest, _tech

RAW = "sources/app/raw"
API = "src/Boutique.Api/Boutique.Api.csproj"
ADMIN = "src/Boutique.Admin/Boutique.Admin.csproj"
DOMAIN = "src/Boutique.Domain/Boutique.Domain.csproj"
KNOWN = [API, ADMIN, DOMAIN]
DEPOSITED = f"api/{FULL_CONTRACT_NAME}"
COMMANDES = "src/Boutique.Api/Controllers/CommandesController.cs"
STOCKS = "src/Boutique.Admin/Controllers/StocksController.cs"
PROGRAM = "src/Boutique.Api/Program.cs"


def _module(project: str, nature: str, deps: tuple[str, ...] = ()) -> tuple[str, str]:
    schema = module_schema(
        project=project,
        name=project.rsplit("/", 1)[-1].removesuffix(".csproj"),
        language="csharp",
        nature=nature,
        targets=["net8.0"],
        dependencies=deps,
        known_projects=KNOWN,
    )
    return schema_file(module_key(project)), dump_schema(schema)


def _class(name: str) -> str:
    return dump_schema(
        {
            "$id": f"{name.lower()}.schema.yaml",
            "title": name,
            "type": "object",
            "x-kind": "class",
            "x-language": "csharp",
            "x-visibility": "public",
        }
    )


def _controller(origin: str, verb: str, route: str) -> str:
    return dump_functions(
        {
            "methods": [
                {
                    "name": "Lire",
                    "visibility": "public",
                    "source": {"file": origin, "line": 12},
                    "entryPoint": {"kind": "http", "verb": verb, "route": route},
                }
            ]
        }
    )


def _raw_files(code: str) -> dict[str, str]:
    """Le raw de la source, relatif à `raw/` : deux modules avec un contrôleur à routes
    HTTP, un module sans route, un contrat déposé. `code` : « controller », les
    contrats reconstruits par la vraie étape de la collecte (`sync_code_contracts`) ;
    « module », ceux d'une collecte d'avant le ticket 15b74980 (un par module, et
    celui hors module) ; « none », aucun (collecte d'avant a3be8bb0) ; « file », ceux
    de « controller » plus une minimal API dans `Program.cs` (index des fonctions
    libres)."""
    api_file, api = _module(API, "web", (DOMAIN,))
    admin_file, admin = _module(ADMIN, "web", (DOMAIN,))
    domain_file, domain = _module(DOMAIN, "library")
    files = {
        api_file: api,
        admin_file: admin,
        domain_file: domain,
        "commandescontroller.schema.yaml": _class("CommandesController"),
        "commandescontroller.extend.yaml": _controller(COMMANDES, "GET", "/api/commandes/{id}"),
        "stockscontroller.schema.yaml": _class("StocksController"),
        "stockscontroller.extend.yaml": _controller(STOCKS, "DELETE", "/admin/stocks/{id}"),
        "manifest-csharp.yaml": _tech(
            {
                COMMANDES: (["commandescontroller.schema.yaml"], "csharp"),
                STOCKS: (["stockscontroller.schema.yaml"], "csharp"),
            }
        ),
        f"contracts/{DEPOSITED}": "openapi: 3.0.3\ninfo: {title: API déposée, version: '1'}\n"
        "paths:\n  /api/commandes/{id}:\n    get:\n      responses: {'200': {description: ok}}\n",
        CONTRACTS_INDEX: yaml.safe_dump(
            {
                "contracts": [
                    {
                        "path": DEPOSITED,
                        "source": "api/boutique.yaml",
                        "title": "API déposée",
                        "version": "1",
                        "operations": 1,
                    }
                ]
            }
        ),
    }
    if code == "file":
        files["functions-csharp.yaml"] = dump_schema(
            {
                "language": "csharp",
                "files": {
                    PROGRAM: {
                        "functions": [
                            {
                                "name": "GET /sante",
                                "source": {"file": PROGRAM, "line": 2},
                                "entryPoint": {"kind": "http", "verb": "GET", "route": "/sante"},
                            }
                        ]
                    }
                },
            }
        )
    if code in ("controller", "file"):
        writes, _deletes = sync_code_contracts(files, [], [])
        files.update({w.path: w.content for w in writes})
    elif code == "module":
        # Le contenu n'importe pas à l'explorateur (lu par le nom) ; un document valide
        # pour l'ouverture.
        old = "openapi: 3.1.0\ninfo: {title: Boutique.Api, version: 0.0.0}\npaths: {}\n"
        files[code_contract_file(module_key(API))] = old
        files[SOURCE_CONTRACT] = old
    return files


API_CONTRACT = code_contract_file("commandescontroller")
ADMIN_CONTRACT = code_contract_file("stockscontroller")
OLD_API_CONTRACT = code_contract_file(module_key(API))
PROGRAM_CONTRACT = code_contract_file(file_contract_key(PROGRAM))


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


async def _space(client: AsyncClient, app: FastAPI, tmp_path: Path, code: str) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files = {f"{RAW}/{path}": text for path, text in _raw_files(code).items()}
    await forge_collect(app, space, {"sources/app/manifest.yaml": _manifest("app"), **files})
    return space


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await _space(client, app, tmp_path, code="controller")


def _base(sp: ApiSpace) -> str:
    return f"{sp.base}/raw-explorer/app"


# --- Sans base : la famille, le dossier, la recherche ----------------------------------------


def _summary(title: str, project: str | None) -> SchemaSummary:
    module = ModuleFacts(project, "web", "csharp") if project else None
    return SchemaSummary(title, "module" if project else "class", 0, (), "", False, module=module)


def test_contrats_reconstruits_lus_par_leur_nom() -> None:
    """15b74980 : un contrat de classe est titré de la classe, rangé à son fichier
    d'origine (manifeste technique) et rattaché au module de ce fichier ; l'ancien
    contrat par module reste lisible, nommé par son module."""
    api_module = schema_file(module_key(API))
    schemas = [
        (api_module, _summary("Boutique.Api", API)),
        ("commandescontroller.schema.yaml", _summary("CommandesController", None)),
    ]
    origins = {"commandescontroller.schema.yaml": (COMMANDES, "csharp", "", "")}
    names = [
        API_CONTRACT,
        OLD_API_CONTRACT,
        SOURCE_CONTRACT,
        # Classe ou module disparus de raw : leur contrat partira à la collecte suivante.
        ADMIN_CONTRACT,
        code_contract_file(module_key(ADMIN)),
        "commandescontroller.schema.yaml",
    ]
    found = {c.path: c for c in code_contracts(names, schemas, origins)}
    assert set(found) == {API_CONTRACT, OLD_API_CONTRACT, SOURCE_CONTRACT}
    api = found[API_CONTRACT]
    assert (api.title, api.source, api.module, api.module_title, api.scope) == (
        "CommandesController",
        COMMANDES,
        api_module,
        "Boutique.Api",
        CODE_SCOPE_CLASS,
    )
    assert (api.origin, api.format) == ("code", "openapi")
    old = found[OLD_API_CONTRACT]
    assert (old.title, old.source, old.module, old.scope) == (
        "Boutique.Api",
        API,
        api_module,
        CODE_SCOPE_MODULE,
    )
    assert (found[SOURCE_CONTRACT].module, found[SOURCE_CONTRACT].source) == ("", "")


def test_famille_a_part_dossier_du_controleur_et_recherche() -> None:
    """1 : la famille « auto-buildé » ne compte que les contrats reconstruits, la famille
    « openapi » que les contrats déposés ; un contrat reconstruit se range dans le
    dossier de son fichier d'origine, celui du contrôleur (15b74980) ; la recherche
    par le nom du module le trouve."""
    code = ExplorerContract(
        API_CONTRACT,
        COMMANDES,
        "CommandesController",
        "",
        0,
        origin="code",
        module="m.schema.yaml",
        module_title="Boutique.Api",
        scope=CODE_SCOPE_CLASS,
    )
    deposited = ExplorerContract(DEPOSITED, "api/boutique.yaml", "API déposée", "1", 1)
    assert contract_family(code) == FAMILY_OPENAPI_CODE
    assert contract_family(deposited) == FAMILY_OPENAPI
    entries = SourceEntries("app", "App", "git", "", True, [], [], [code, deposited])
    index = index_from_entries(entries)
    assert index.folders["src/Boutique.Api/Controllers"].contracts == [code]
    auto = subtree_file_counts(index, FAMILY_OPENAPI_CODE)
    assert auto[""] == 1 and auto["src/Boutique.Api/Controllers"] == 1 and auto["api"] == 0
    assert subtree_file_counts(index, FAMILY_OPENAPI)["src/Boutique.Api/Controllers"] == 0
    # Modes « nature » et « parseur » : le dossier de la famille.
    assert index_from_entries(entries, "kind").folders[FAMILY_OPENAPI_CODE].contracts == [code]
    assert contract_matches(code, SearchCriteria(text="boutique"))
    assert contract_matches(code, SearchCriteria(text="commandes"))
    assert not contract_matches(code, SearchCriteria(text="boutique", family=FAMILY_OPENAPI))
    assert contract_matches(code, SearchCriteria(text="boutique", family=FAMILY_OPENAPI_CODE))


# --- Par l'API, raw en base ----------------------------------------------------------------


async def test_le_type_auto_build_une_tuile_par_controleur(sp: ApiSpace) -> None:
    """1 et 15b74980 (6) : deux contrôleurs à routes HTTP → deux contrats dans le type,
    rangés dans le dossier du contrôleur, titrés de la classe ; aucun dans « Contrats
    OpenAPI »."""
    auto = (await sp.client.get(f"{_base(sp)}/tree", params={"family": FAMILY_OPENAPI_CODE})).json()
    counts = {f["path"]: f["files"] for f in auto["folders"]}
    assert counts[""] == 2
    assert counts["src/Boutique.Api/Controllers"] == 1
    assert counts["src/Boutique.Admin/Controllers"] == 1
    assert counts["api"] == 0
    oas = (await sp.client.get(f"{_base(sp)}/tree", params={"family": FAMILY_OPENAPI})).json()
    oas_counts = {f["path"]: f["files"] for f in oas["folders"]}
    assert oas_counts[""] == 1 and oas_counts["api"] == 1
    assert oas_counts["src/Boutique.Api/Controllers"] == 0

    project = (
        await sp.client.get(f"{_base(sp)}/folder", params={"path": "src/Boutique.Api"})
    ).json()
    assert project["contracts"] == []
    folder = (
        await sp.client.get(f"{_base(sp)}/folder", params={"path": "src/Boutique.Api/Controllers"})
    ).json()
    [tile] = folder["contracts"]
    assert tile == {
        "path": API_CONTRACT,
        "source": COMMANDES,
        "title": "CommandesController",
        "version": "",
        "operations": None,
        "format": "openapi",
        "origin": "code",
        "module": schema_file(module_key(API)),
        "module_title": "Boutique.Api",
        "scope": CODE_SCOPE_CLASS,
    }
    # La recherche par le nom du module avec le type : les deux reconstruits (titrés de
    # leur classe), pas le déposé.
    found = (
        await sp.client.get(
            f"{sp.base}/raw-explorer/search",
            params={"source": "app", "q": "boutique", "family": FAMILY_OPENAPI_CODE},
        )
    ).json()
    assert sorted(c["path"] for c in found["contracts"]) == [API_CONTRACT, ADMIN_CONTRACT]


async def test_ouvrir_un_contrat_reconstruit(sp: ApiSpace) -> None:
    """2 : opérations lisibles (et texte pour Swagger et l'onglet texte), classe et
    module nommés."""
    r = await sp.client.get(f"{_base(sp)}/contract", params={"path": API_CONTRACT})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["origin"], body["module"], body["title"], body["module_title"]) == (
        "code",
        schema_file(module_key(API)),
        "CommandesController",
        "Boutique.Api",
    )
    assert body["scope"] == CODE_SCOPE_CLASS
    info = yaml.safe_load(body["yaml"])["info"]
    assert (info["x-ossie-origin"], info["x-ossie-class"]) == (
        "code",
        "commandescontroller.schema.yaml",
    )
    assert body["readable"] is not None
    assert [(o["method"], o["path"]) for o in body["readable"]["operations"]] == [
        ("GET", "/api/commandes/{id}")
    ]
    assert body["operations"] == 1
    # Le contrat déposé s'ouvre comme avant, sous `contracts/`.
    deposited = await sp.client.get(f"{_base(sp)}/contract", params={"path": DEPOSITED})
    assert deposited.status_code == 200 and deposited.json()["origin"] == ""
    # Un nom de contrat reconstruit qui n'est pas dans raw : introuvable.
    missing = await sp.client.get(f"{_base(sp)}/contract", params={"path": OLD_API_CONTRACT})
    assert missing.status_code == 404


def _modules(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["title"]: m for m in view["modules"]}


async def test_vue_application_et_apercu_listent_les_contrats_du_module(sp: ApiSpace) -> None:
    """3 et 15b74980 (6) : le module liste les contrats reconstruits de ses
    contrôleurs ; les blocs « contrat » de la vue restent les seuls contrats déposés."""
    view = (await sp.client.get(f"{_base(sp)}/application")).json()
    assert [c["path"] for c in view["contracts"]] == [DEPOSITED]
    modules = _modules(view)
    assert modules["Boutique.Api"]["code_contracts"] == [
        {"path": API_CONTRACT, "title": "CommandesController"}
    ]
    assert modules["Boutique.Admin"]["code_contracts"] == [
        {"path": ADMIN_CONTRACT, "title": "StocksController"}
    ]
    assert modules["Boutique.Domain"]["code_contracts"] == []
    detail = (
        await sp.client.get(f"{_base(sp)}/module", params={"file": schema_file(module_key(API))})
    ).json()
    assert detail["code_contracts"] == [{"path": API_CONTRACT, "title": "CommandesController"}]


async def test_contrat_des_fonctions_libres_d_un_fichier(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """15b74980 (5, 6) : la minimal API de `Program.cs` a son contrat, lu par son seul
    nom : tuile dans le dossier du fichier, titrée du fichier, sous-titrée du module ;
    ouvert ; listé par le module avec ses contrôleurs."""
    space = await _space(client, app, tmp_path, code="file")
    base = _base(space)
    folder = (await space.client.get(f"{base}/folder", params={"path": "src/Boutique.Api"})).json()
    [tile] = folder["contracts"]
    assert (tile["path"], tile["title"], tile["source"], tile["scope"], tile["module_title"]) == (
        PROGRAM_CONTRACT,
        "Program.cs",
        PROGRAM,
        CODE_SCOPE_FILE,
        "Boutique.Api",
    )
    opened = await space.client.get(f"{base}/contract", params={"path": PROGRAM_CONTRACT})
    assert opened.status_code == 200, opened.text
    body = opened.json()
    assert body["scope"] == CODE_SCOPE_FILE
    assert [(o["method"], o["path"]) for o in body["readable"]["operations"]] == [("GET", "/sante")]
    assert yaml.safe_load(body["yaml"])["info"]["x-ossie-file"] == PROGRAM
    view = (await space.client.get(f"{base}/application")).json()
    assert _modules(view)["Boutique.Api"]["code_contracts"] == [
        {"path": API_CONTRACT, "title": "CommandesController"},
        {"path": PROGRAM_CONTRACT, "title": "Program.cs"},
    ]


async def test_source_collectee_avec_des_contrats_par_module(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """15b74980 (6) : une source collectée avant le découpage par contrôleur (contrats
    par module encore en base) s'affiche sans erreur : tuile dans le dossier du projet,
    nommée par le module, listée par le module, ouverte."""
    space = await _space(client, app, tmp_path, code="module")
    base = _base(space)
    auto = (await space.client.get(f"{base}/tree", params={"family": FAMILY_OPENAPI_CODE})).json()
    assert {f["path"]: f["files"] for f in auto["folders"]}[""] == 2
    folder = (await space.client.get(f"{base}/folder", params={"path": "src/Boutique.Api"})).json()
    [tile] = folder["contracts"]
    assert (tile["path"], tile["title"], tile["scope"]) == (
        OLD_API_CONTRACT,
        "Boutique.Api",
        CODE_SCOPE_MODULE,
    )
    view = (await space.client.get(f"{base}/application")).json()
    assert _modules(view)["Boutique.Api"]["code_contracts"] == [
        {"path": OLD_API_CONTRACT, "title": "Boutique.Api"}
    ]
    opened = await space.client.get(f"{base}/contract", params={"path": OLD_API_CONTRACT})
    assert opened.status_code == 200, opened.text
    assert opened.json()["scope"] == CODE_SCOPE_MODULE
    outside = await space.client.get(f"{base}/contract", params={"path": SOURCE_CONTRACT})
    assert outside.status_code == 200 and outside.json()["module"] == ""


async def test_source_collectee_avant_les_contrats_reconstruits(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """5 : aucun contrat reconstruit dans raw → le type n'a aucune tuile, rien ne casse."""
    space = await _space(client, app, tmp_path, code="none")
    base = _base(space)
    auto = (await space.client.get(f"{base}/tree", params={"family": FAMILY_OPENAPI_CODE})).json()
    assert {f["path"]: f["files"] for f in auto["folders"]}[""] == 0
    folder = await space.client.get(f"{base}/folder", params={"path": "src/Boutique.Api"})
    assert folder.status_code == 200 and folder.json()["contracts"] == []
    view = (await space.client.get(f"{base}/application")).json()
    assert [m["code_contracts"] for m in view["modules"]] == [[], [], []]
    assert [c["path"] for c in view["contracts"]] == [DEPOSITED]
