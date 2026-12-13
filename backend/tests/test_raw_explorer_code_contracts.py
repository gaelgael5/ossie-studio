"""Explorateur raw : le contrat OpenAPI reconstruit depuis le code (ticket 4896fcb6,
suite de a3be8bb0). Famille « Contrats OpenAPI auto-buildés » distincte des contrats
déposés, ouverture comme un contrat OpenAPI avec son module nommé, lien depuis la vue
Application et l'aperçu du module. Les numéros renvoient aux critères du ticket."""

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
    sync_code_contracts,
)
from ossie_studio.sources.explorer import (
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


def _raw_files(with_code_contracts: bool) -> dict[str, str]:
    """Le raw de la source, relatif à `raw/` : deux modules avec des routes HTTP, un
    module sans route, un contrat déposé ; les contrats reconstruits par la vraie étape
    de la collecte (`sync_code_contracts`), sauf pour une source collectée avant a3be8bb0."""
    api_file, api = _module(API, "web", (DOMAIN,))
    admin_file, admin = _module(ADMIN, "web", (DOMAIN,))
    domain_file, domain = _module(DOMAIN, "library")
    commandes = "src/Boutique.Api/Controllers/CommandesController.cs"
    stocks = "src/Boutique.Admin/Controllers/StocksController.cs"
    files = {
        api_file: api,
        admin_file: admin,
        domain_file: domain,
        "commandescontroller.schema.yaml": _class("CommandesController"),
        "commandescontroller.extend.yaml": _controller(commandes, "GET", "/api/commandes/{id}"),
        "stockscontroller.schema.yaml": _class("StocksController"),
        "stockscontroller.extend.yaml": _controller(stocks, "DELETE", "/admin/stocks/{id}"),
        "manifest-csharp.yaml": _tech(
            {
                commandes: (["commandescontroller.schema.yaml"], "csharp"),
                stocks: (["stockscontroller.schema.yaml"], "csharp"),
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
    if with_code_contracts:
        writes, _deletes = sync_code_contracts(files, [], [])
        files.update({w.path: w.content for w in writes})
    return files


API_CONTRACT = code_contract_file(module_key(API))
ADMIN_CONTRACT = code_contract_file(module_key(ADMIN))


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


async def _space(client: AsyncClient, app: FastAPI, tmp_path: Path, code: bool) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    files = {f"{RAW}/{path}": text for path, text in _raw_files(code).items()}
    await forge_collect(app, space, {"sources/app/manifest.yaml": _manifest("app"), **files})
    return space


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await _space(client, app, tmp_path, code=True)


def _base(sp: ApiSpace) -> str:
    return f"{sp.base}/raw-explorer/app"


# --- Sans base : la famille, le dossier, la recherche ----------------------------------------


def _summary(title: str, project: str | None) -> SchemaSummary:
    module = ModuleFacts(project, "web", "csharp") if project else None
    return SchemaSummary(title, "module" if project else "class", 0, (), "", False, module=module)


def test_contrats_reconstruits_lus_par_leur_nom_et_nommes_par_leur_module() -> None:
    schemas = [
        (schema_file(module_key(API)), _summary("Boutique.Api", API)),
        ("commande.schema.yaml", _summary("Commande", None)),
    ]
    names = [
        API_CONTRACT,
        SOURCE_CONTRACT,
        # Module disparu de raw : son contrat partira à la collecte suivante.
        code_contract_file(module_key(ADMIN)),
        "commande.schema.yaml",
    ]
    found = {c.path: c for c in code_contracts(names, schemas)}
    assert set(found) == {API_CONTRACT, SOURCE_CONTRACT}
    api = found[API_CONTRACT]
    assert (api.title, api.source, api.module, api.origin, api.format) == (
        "Boutique.Api",
        API,
        schema_file(module_key(API)),
        "code",
        "openapi",
    )
    assert (found[SOURCE_CONTRACT].module, found[SOURCE_CONTRACT].source) == ("", "")


def test_famille_a_part_dossier_du_module_et_recherche() -> None:
    """1 : la famille « auto-buildé » ne compte que les contrats reconstruits, la famille
    « openapi » que les contrats déposés ; un contrat reconstruit se range dans le
    dossier du fichier de projet de son module (là où mène « n classes »)."""
    code = ExplorerContract(
        API_CONTRACT, API, "Boutique.Api", "", 0, origin="code", module="m.schema.yaml"
    )
    deposited = ExplorerContract(DEPOSITED, "api/boutique.yaml", "API déposée", "1", 1)
    assert contract_family(code) == FAMILY_OPENAPI_CODE
    assert contract_family(deposited) == FAMILY_OPENAPI
    entries = SourceEntries("app", "App", "git", "", True, [], [], [code, deposited])
    index = index_from_entries(entries)
    assert index.folders["src/Boutique.Api"].contracts == [code]
    auto = subtree_file_counts(index, FAMILY_OPENAPI_CODE)
    assert auto[""] == 1 and auto["src/Boutique.Api"] == 1 and auto["api"] == 0
    assert subtree_file_counts(index, FAMILY_OPENAPI)["src/Boutique.Api"] == 0
    # Modes « nature » et « parseur » : le dossier de la famille.
    assert index_from_entries(entries, "kind").folders[FAMILY_OPENAPI_CODE].contracts == [code]
    words = SearchCriteria(text="boutique")
    assert contract_matches(code, words)
    assert not contract_matches(code, SearchCriteria(text="boutique", family=FAMILY_OPENAPI))
    assert contract_matches(code, SearchCriteria(text="boutique", family=FAMILY_OPENAPI_CODE))


# --- Par l'API, raw en base ----------------------------------------------------------------


async def test_le_type_auto_build_liste_les_deux_contrats_et_openapi_aucun(sp: ApiSpace) -> None:
    """1 : deux modules avec des routes HTTP → deux contrats dans le type ; aucun dans
    « Contrats OpenAPI »."""
    auto = (await sp.client.get(f"{_base(sp)}/tree", params={"family": FAMILY_OPENAPI_CODE})).json()
    counts = {f["path"]: f["files"] for f in auto["folders"]}
    assert counts[""] == 2
    assert counts["src/Boutique.Api"] == 1 and counts["src/Boutique.Admin"] == 1
    assert counts["api"] == 0
    oas = (await sp.client.get(f"{_base(sp)}/tree", params={"family": FAMILY_OPENAPI})).json()
    oas_counts = {f["path"]: f["files"] for f in oas["folders"]}
    assert oas_counts[""] == 1 and oas_counts["api"] == 1
    assert oas_counts["src/Boutique.Api"] == 0 and oas_counts["src/Boutique.Admin"] == 0

    folder = (
        await sp.client.get(f"{_base(sp)}/folder", params={"path": "src/Boutique.Api"})
    ).json()
    [tile] = folder["contracts"]
    assert tile == {
        "path": API_CONTRACT,
        "source": API,
        "title": "Boutique.Api",
        "version": "",
        "operations": None,
        "format": "openapi",
        "origin": "code",
        "module": schema_file(module_key(API)),
    }
    # La recherche par le texte avec le type : les deux reconstruits, pas le déposé.
    found = (
        await sp.client.get(
            f"{sp.base}/raw-explorer/search",
            params={"source": "app", "q": "boutique", "family": FAMILY_OPENAPI_CODE},
        )
    ).json()
    assert sorted(c["path"] for c in found["contracts"]) == [ADMIN_CONTRACT, API_CONTRACT]


async def test_ouvrir_un_contrat_reconstruit(sp: ApiSpace) -> None:
    """2 : opérations lisibles (et texte pour Swagger et l'onglet texte), module nommé."""
    r = await sp.client.get(f"{_base(sp)}/contract", params={"path": API_CONTRACT})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["origin"], body["module"], body["title"]) == (
        "code",
        schema_file(module_key(API)),
        "Boutique.Api",
    )
    assert yaml.safe_load(body["yaml"])["info"]["x-ossie-origin"] == "code"
    assert body["readable"] is not None
    assert [(o["method"], o["path"]) for o in body["readable"]["operations"]] == [
        ("GET", "/api/commandes/{id}")
    ]
    assert body["operations"] == 1
    # Le contrat déposé s'ouvre comme avant, sous `contracts/`.
    deposited = await sp.client.get(f"{_base(sp)}/contract", params={"path": DEPOSITED})
    assert deposited.status_code == 200 and deposited.json()["origin"] == ""
    # Un nom de contrat reconstruit qui n'est pas dans raw : introuvable.
    missing = await sp.client.get(
        f"{_base(sp)}/contract", params={"path": code_contract_file(module_key(DOMAIN))}
    )
    assert missing.status_code == 404


def _modules(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {m["title"]: m for m in view["modules"]}


async def test_vue_application_et_apercu_menent_au_contrat_reconstruit(sp: ApiSpace) -> None:
    """3 : le module connaît son contrat reconstruit ; les blocs « contrat » de la vue
    restent les seuls contrats déposés."""
    view = (await sp.client.get(f"{_base(sp)}/application")).json()
    assert [c["path"] for c in view["contracts"]] == [DEPOSITED]
    modules = _modules(view)
    assert modules["Boutique.Api"]["code_contract"] == API_CONTRACT
    assert modules["Boutique.Admin"]["code_contract"] == ADMIN_CONTRACT
    assert modules["Boutique.Domain"]["code_contract"] is None
    detail = (
        await sp.client.get(f"{_base(sp)}/module", params={"file": schema_file(module_key(API))})
    ).json()
    assert detail["code_contract"] == API_CONTRACT


async def test_source_collectee_avant_les_contrats_reconstruits(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """5 : aucun contrat reconstruit dans raw → le type n'a aucune tuile, rien ne casse."""
    space = await _space(client, app, tmp_path, code=False)
    base = _base(space)
    auto = (await space.client.get(f"{base}/tree", params={"family": FAMILY_OPENAPI_CODE})).json()
    assert {f["path"]: f["files"] for f in auto["folders"]}[""] == 0
    folder = await space.client.get(f"{base}/folder", params={"path": "src/Boutique.Api"})
    assert folder.status_code == 200 and folder.json()["contracts"] == []
    view = (await space.client.get(f"{base}/application")).json()
    assert {m["code_contract"] for m in view["modules"]} == {None}
    assert [c["path"] for c in view["contracts"]] == [DEPOSITED]
