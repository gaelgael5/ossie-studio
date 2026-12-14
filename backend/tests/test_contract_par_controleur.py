"""Contrat OpenAPI reconstruit : un contrat par contrôleur (par classe), et par fichier
pour les fonctions libres, au lieu d'un par module (ticket 15b74980, évolution de
a3be8bb0). Gael, 13/12/2026 : « Je préférerais que les contrats soient coupés par
controller. Plus facile de trouver les deltas. » Sans base : le vrai parseur C#, le
vrai objet module, la vraie étape de la collecte (`sync_code_contracts`) et la
lecture par l'explorateur (`code_contracts`). Les numéros renvoient aux critères
d'acceptation du ticket."""

from __future__ import annotations

from typing import Any

from ossie_studio.parsers.application import dump_functions, module_key, module_schema
from ossie_studio.parsers.base import OutputAction
from ossie_studio.parsers.conventions import dump_schema, load_schema, schema_file
from ossie_studio.parsers.csharp import FUNCTIONS_INDEX, CSharpParser, _functions_index
from ossie_studio.sources.code_contracts import (
    SOURCE_CONTRACT,
    code_contract_file,
    contract_origin_file,
    file_contract_key,
    sync_code_contracts,
)
from ossie_studio.sources.explorer import (
    CODE_SCOPE_CLASS,
    CODE_SCOPE_FILE,
    CODE_SCOPE_MODULE,
    _summarize,
    code_contracts,
)

FOLDER = "src/Pssa.Colis21.TrackingWeb"
PROJECT = f"{FOLDER}/Pssa.Colis21.TrackingWeb.csproj"
CONTROLLERS = f"{FOLDER}/Controllers"
MODULE = module_key(PROJECT)
NS = "pssa-colis21-trackingweb-controllers"

PUDO_API = """using Microsoft.AspNetCore.Mvc;
namespace Pssa.Colis21.TrackingWeb.Controllers
{
    [ApiController]
    [Route("/area/tracking/api/pudo")]
    public class PudoAPIController : ControllerBase
    {
        [HttpGet("{pudoId}/parcels")]
        public IActionResult Parcels(string pudoId) => Ok();

        [HttpPost("locker-status")]
        public IActionResult LockerStatus([FromBody] LockerStatusRequest request) => Ok();
    }

    public class LockerStatusRequest { public string Code { get; set; } }
}
"""
PARCEL_TRACKER = """using Microsoft.AspNetCore.Mvc;
namespace Pssa.Colis21.TrackingWeb.Controllers;

[ApiController]
[Route("/area/tracking/api/parceltracker")]
public class ParcelTrackerController(IModuleContext context) : ControllerBase
{
    [HttpGet]
    public IActionResult Get(string parcel) => Ok();
}
"""
PUDO_STATUS = """using Microsoft.AspNetCore.Mvc;
namespace Pssa.Colis21.TrackingWeb.Controllers;

[ApiController]
[Route("/area/tracking/api/tracking")]
public class PudoStatusController(IModuleContext context) : ControllerBase
{
    [HttpPost]
    public string[] Post(string[] statuses)
    {
        return [.. statuses.Select(s => s.Trim())];
    }
}
"""
# Contrôleur MVC : `Controller`, action `[HttpGet("{id}", Name = …)]` qui rend une vue.
PUDO = """using Microsoft.AspNetCore.Mvc;
namespace Pssa.Colis21.TrackingWeb.Controllers;

[Route("/area/tracking/pudo")]
public class PudoController : Controller
{
    [HttpGet("{id}", Name = "tracking_pudo")]
    public IActionResult Index(string id) { return View(); }
}
"""
# Contrôleur sans aucune route : aucun contrat.
HELPER = """using Microsoft.AspNetCore.Mvc;
namespace Pssa.Colis21.TrackingWeb.Controllers;

public class HelperController : Controller
{
    public IActionResult Aide() { return View(); }
}
"""
PROGRAM = """var app = WebApplication.Create(args);
app.MapGet("/area/tracking/health", () => "ok").AllowAnonymous();
app.MapPost("/area/tracking/ping", () => Results.Ok());
app.Run();
"""

SOURCES = {
    f"{CONTROLLERS}/PudoAPIController.cs": PUDO_API,
    f"{CONTROLLERS}/ParcelTrackerController.cs": PARCEL_TRACKER,
    f"{CONTROLLERS}/PudoStatusController.cs": PUDO_STATUS,
    f"{CONTROLLERS}/PudoController.cs": PUDO,
    f"{CONTROLLERS}/HelperController.cs": HELPER,
    f"{FOLDER}/Program.cs": PROGRAM,
}


def _contract(name: str) -> str:
    return code_contract_file(f"{NS}-{name.lower()}")


PROGRAM_CONTRACT = code_contract_file(file_contract_key(f"{FOLDER}/Program.cs"))
CONTRACTS = {
    _contract("PudoAPIController"): "PudoAPIController",
    _contract("ParcelTrackerController"): "ParcelTrackerController",
    _contract("PudoStatusController"): "PudoStatusController",
    _contract("PudoController"): "PudoController",
}


def _raw(sources: dict[str, str] | None = None) -> dict[str, str]:
    """Le raw de la source : sortie du vrai parseur C# (schémas, `.extend.yaml`, index
    des fonctions libres) et l'objet module du projet."""
    files = {path: text.encode() for path, text in (sources or SOURCES).items()}
    raw: dict[str, str] = {}
    for obj in CSharpParser().parse(files):
        raw[schema_file(obj.key)] = obj.schema
        if obj.extend:
            raw[f"{obj.key}.extend.yaml"] = obj.extend
    raw[FUNCTIONS_INDEX] = _functions_index(None, files, {}, True)
    module = module_schema(
        project=PROJECT, name="Pssa.Colis21.TrackingWeb", language="csharp", nature="web"
    )
    raw[schema_file(MODULE)] = dump_schema(module)
    return raw


def _origins() -> dict[str, tuple[str, ...]]:
    """Schéma → fichier d'origine, comme le manifeste technique de la collecte le donne
    à l'explorateur (`tech_origins`) : le schéma d'une classe C# ne porte pas `x-source`."""
    files = {path: text.encode() for path, text in SOURCES.items()}
    return {
        schema_file(o.key): (o.sources[0], "csharp", "", "") for o in CSharpParser().parse(files)
    }


def _collect(raw: dict[str, str]) -> tuple[dict[str, str], list[str], list[str]]:
    """Une collecte : l'étape des contrats reconstruits, appliquée à raw. Rend le raw
    d'après, les fichiers écrits et les fichiers retirés."""
    writes, deletes = sync_code_contracts(raw, [], [])
    after = {p: t for p, t in raw.items() if p not in deletes}
    after.update({w.path: w.content for w in writes})
    return after, [w.path for w in writes], deletes


def _paths(document: dict[str, Any]) -> set[tuple[str, str]]:
    return {(verb.upper(), path) for path, item in document["paths"].items() for verb in item}


def test_un_contrat_par_controleur_aucun_pour_le_controleur_sans_route() -> None:
    """1 : quatre contrôleurs à routes (dont le `Controller` MVC) → quatre contrats ; le
    contrôleur sans route n'en a pas ; titre : la classe ; module et classe nommés."""
    raw, written, _ = _collect(_raw())
    assert set(written) == {*CONTRACTS, PROGRAM_CONTRACT}
    assert not any("helpercontroller" in p for p in written)
    docs = {name: load_schema(raw[name]) for name in CONTRACTS}
    for name, title in CONTRACTS.items():
        info = docs[name]["info"]
        assert info["title"] == title
        assert info["x-ossie-module"] == schema_file(MODULE)
        assert info["x-ossie-class"] == name.replace(".code.openapi.yaml", ".schema.yaml")
    assert _paths(docs[_contract("PudoAPIController")]) == {
        ("GET", "/area/tracking/api/pudo/{pudoId}/parcels"),
        ("POST", "/area/tracking/api/pudo/locker-status"),
    }
    assert _paths(docs[_contract("ParcelTrackerController")]) == {
        ("GET", "/area/tracking/api/parceltracker")
    }
    assert _paths(docs[_contract("PudoStatusController")]) == {
        ("POST", "/area/tracking/api/tracking")
    }
    assert _paths(docs[_contract("PudoController")]) == {("GET", "/area/tracking/pudo/{id}")}


def test_minimal_api_un_contrat_pour_le_fichier() -> None:
    """5 : les fonctions libres de `Program.cs` → un contrat pour ce fichier, dont la
    clé se relit en chemin."""
    raw, _, _ = _collect(_raw())
    document = load_schema(raw[PROGRAM_CONTRACT])
    assert PROGRAM_CONTRACT == "file~src~Pssa.Colis21.TrackingWeb~Program.cs.code.openapi.yaml"
    assert contract_origin_file(file_contract_key(f"{FOLDER}/Program.cs")) == f"{FOLDER}/Program.cs"
    assert contract_origin_file(f"{NS}-pudocontroller") is None
    assert document["info"]["title"] == f"{FOLDER}/Program.cs"
    assert document["info"]["x-ossie-file"] == f"{FOLDER}/Program.cs"
    assert document["info"]["x-ossie-module"] == schema_file(MODULE)
    assert "x-ossie-class" not in document["info"]
    assert _paths(document) == {("GET", "/area/tracking/health"), ("POST", "/area/tracking/ping")}


def test_meme_route_dans_deux_controleurs_sans_collision() -> None:
    """2 : deux contrôleurs qui déclarent le même `GET /x` : chacun garde son
    opération, aucune collision signalée."""
    other = PARCEL_TRACKER.replace("ParcelTrackerController", "ParcelTrackerV2Controller")
    sources = {**SOURCES, f"{CONTROLLERS}/ParcelTrackerV2Controller.cs": other}
    raw, _, _ = _collect(_raw(sources))
    for name in ("ParcelTrackerController", "ParcelTrackerV2Controller"):
        document = load_schema(raw[_contract(name)])
        operation = document["paths"]["/area/tracking/api/parceltracker"]["get"]
        assert operation["x-ossie-source"]["file"] == f"{CONTROLLERS}/{name}.cs"
        assert "x-ossie-collisions" not in document
    # Dans un même contrôleur, la collision reste signalée.
    twice = PUDO.replace(
        "public IActionResult Index(string id) { return View(); }",
        "public IActionResult Index(string id) { return View(); }\n"
        '    [HttpGet("{id}")]\n    public IActionResult Autre(string id) { return View(); }',
    )
    raw, _, _ = _collect(_raw({**SOURCES, f"{CONTROLLERS}/PudoController.cs": twice}))
    [collision] = load_schema(raw[_contract("PudoController")])["x-ossie-collisions"]
    assert (collision["kept"]["name"], [d["name"] for d in collision["dropped"]]) == (
        "Index",
        ["Autre"],
    )


def test_ancien_contrat_par_module_retire_et_collecte_rejouee_sans_ecriture() -> None:
    """3 : un raw qui porte encore les contrats d'avant (par module, hors module) : ils
    sont retirés, ceux par contrôleur écrits ; rejouée sans changement, la collecte
    n'écrit rien."""
    raw = _raw()
    old_module = code_contract_file(MODULE)
    raw[old_module] = "openapi: 3.1.0\ninfo: {title: Pssa.Colis21.TrackingWeb, version: 0.0.0}\n"
    raw[SOURCE_CONTRACT] = "openapi: 3.1.0\ninfo: {title: hors module, version: 0.0.0}\n"
    raw, written, deleted = _collect(raw)
    assert sorted(deleted) == sorted([old_module, SOURCE_CONTRACT])
    assert set(written) == {*CONTRACTS, PROGRAM_CONTRACT}
    assert old_module not in raw and SOURCE_CONTRACT not in raw
    assert sync_code_contracts(raw, [], []) == ([], [])


def test_controleur_sans_derniere_route_perd_son_contrat() -> None:
    """4 : un contrôleur dont on retire la dernière route : son contrat est retiré à
    la collecte suivante, les autres ne sont pas réécrits."""
    raw, _, _ = _collect(_raw())
    without = PUDO.replace('    [HttpGet("{id}", Name = "tracking_pudo")]\n', "")
    parsed = _raw({**SOURCES, f"{CONTROLLERS}/PudoController.cs": without})
    changed = {p: t for p, t in parsed.items() if raw.get(p) != t}
    gone = [p for p in raw if p not in parsed and not p.endswith(".code.openapi.yaml")]
    actions = [OutputAction(path=p, content=t) for p, t in changed.items()]
    writes, deletes = sync_code_contracts(raw, actions, gone)
    assert [w.path for w in writes if w.path.endswith(".code.openapi.yaml")] == []
    assert [d for d in deletes if d.endswith(".code.openapi.yaml")] == [_contract("PudoController")]


def test_explorateur_lit_les_contrats_par_leur_nom() -> None:
    """6 : par le seul nom du fichier, chaque contrat est titré de sa classe, rangé
    dans le dossier du contrôleur et rattaché à son module ; le contrat du fichier de
    fonctions libres dans le dossier du fichier ; les anciens contrats par module se
    lisent encore."""
    raw, _, _ = _collect(_raw())
    old_module = code_contract_file(MODULE)
    names = [*raw, old_module, SOURCE_CONTRACT, code_contract_file(f"{NS}-disparucontroller")]
    schemas = [
        (name, _summarize(text.encode()))
        for name, text in raw.items()
        if name.endswith(".schema.yaml")
    ]
    found = {c.path: c for c in code_contracts(names, schemas, _origins())}
    assert set(found) == {*CONTRACTS, PROGRAM_CONTRACT, old_module, SOURCE_CONTRACT}
    pudo = found[_contract("PudoController")]
    assert (pudo.title, pudo.source, pudo.module, pudo.module_title, pudo.scope) == (
        "PudoController",
        f"{CONTROLLERS}/PudoController.cs",
        schema_file(MODULE),
        "Pssa.Colis21.TrackingWeb",
        CODE_SCOPE_CLASS,
    )
    program = found[PROGRAM_CONTRACT]
    assert (program.title, program.source, program.module, program.scope) == (
        "Program.cs",
        f"{FOLDER}/Program.cs",
        schema_file(MODULE),
        CODE_SCOPE_FILE,
    )
    legacy = found[old_module]
    assert (legacy.title, legacy.source, legacy.module, legacy.scope) == (
        "Pssa.Colis21.TrackingWeb",
        PROJECT,
        schema_file(MODULE),
        CODE_SCOPE_MODULE,
    )
    assert (found[SOURCE_CONTRACT].module, found[SOURCE_CONTRACT].scope) == ("", CODE_SCOPE_MODULE)


def test_classe_hors_module() -> None:
    """Une classe hors de tout module a son contrat, sans module."""
    extend = {
        "methods": [
            {
                "name": "Ping",
                "visibility": "public",
                "source": {"file": "scripts/Ping.cs", "line": 3},
                "entryPoint": {"kind": "http", "verb": "GET", "route": "/ping"},
            }
        ]
    }
    schema = {"$id": "ping.schema.yaml", "title": "Ping", "x-source": [{"file": "scripts/Ping.cs"}]}
    raw = {"ping.extend.yaml": dump_functions(extend), "ping.schema.yaml": dump_schema(schema)}
    raw, written, _ = _collect(raw)
    assert written == ["ping.code.openapi.yaml"]
    info = load_schema(raw["ping.code.openapi.yaml"])["info"]
    assert (info["title"], info["x-ossie-class"]) == ("Ping", "ping.schema.yaml")
    assert "x-ossie-module" not in info
    [contract] = code_contracts(
        raw, [("ping.schema.yaml", _summarize(raw["ping.schema.yaml"].encode()))]
    )
    assert (contract.source, contract.module, contract.module_title) == ("scripts/Ping.cs", "", "")
