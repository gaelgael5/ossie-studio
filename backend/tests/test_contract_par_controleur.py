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

FOLDER = "src/Acme.Library.Lending"
PROJECT = f"{FOLDER}/Acme.Library.Lending.csproj"
CONTROLLERS = f"{FOLDER}/Controllers"
MODULE = module_key(PROJECT)
NS = "acme-library-lending-controllers"

BOOKS_API = """using Microsoft.AspNetCore.Mvc;
namespace Acme.Library.Lending.Controllers
{
    [ApiController]
    [Route("/library/api/books")]
    public class BooksApiController : ControllerBase
    {
        [HttpGet("{bookId}/copies")]
        public IActionResult Copies(string bookId) => Ok();

        [HttpPost("loan-status")]
        public IActionResult LoanStatus([FromBody] LoanStatusRequest request) => Ok();
    }

    public class LoanStatusRequest { public string Code { get; set; } }
}
"""
RESERVATION_QUEUE = """using Microsoft.AspNetCore.Mvc;
namespace Acme.Library.Lending.Controllers;

[ApiController]
[Route("/library/api/reservationqueue")]
public class ReservationQueueController(ILibraryContext context) : ControllerBase
{
    [HttpGet]
    public IActionResult Get(string book) => Ok();
}
"""
BOOKS_STATUS = """using Microsoft.AspNetCore.Mvc;
namespace Acme.Library.Lending.Controllers;

[ApiController]
[Route("/library/api/status")]
public class BooksStatusController(ILibraryContext context) : ControllerBase
{
    [HttpPost]
    public string[] Post(string[] statuses)
    {
        return [.. statuses.Select(s => s.Trim())];
    }
}
"""
# Contrôleur MVC : `Controller`, action `[HttpGet("{id}", Name = …)]` qui rend une vue.
BOOKS = """using Microsoft.AspNetCore.Mvc;
namespace Acme.Library.Lending.Controllers;

[Route("/library/books")]
public class BooksController : Controller
{
    [HttpGet("{id}", Name = "library_books")]
    public IActionResult Index(string id) { return View(); }
}
"""
# Contrôleur sans aucune route : aucun contrat.
HELPER = """using Microsoft.AspNetCore.Mvc;
namespace Acme.Library.Lending.Controllers;

public class HelperController : Controller
{
    public IActionResult Aide() { return View(); }
}
"""
PROGRAM = """var app = WebApplication.Create(args);
app.MapGet("/library/health", () => "ok").AllowAnonymous();
app.MapPost("/library/ping", () => Results.Ok());
app.Run();
"""

SOURCES = {
    f"{CONTROLLERS}/BooksApiController.cs": BOOKS_API,
    f"{CONTROLLERS}/ReservationQueueController.cs": RESERVATION_QUEUE,
    f"{CONTROLLERS}/BooksStatusController.cs": BOOKS_STATUS,
    f"{CONTROLLERS}/BooksController.cs": BOOKS,
    f"{CONTROLLERS}/HelperController.cs": HELPER,
    f"{FOLDER}/Program.cs": PROGRAM,
}


def _contract(name: str) -> str:
    return code_contract_file(f"{NS}-{name.lower()}")


PROGRAM_CONTRACT = code_contract_file(file_contract_key(f"{FOLDER}/Program.cs"))
CONTRACTS = {
    _contract("BooksApiController"): "BooksApiController",
    _contract("ReservationQueueController"): "ReservationQueueController",
    _contract("BooksStatusController"): "BooksStatusController",
    _contract("BooksController"): "BooksController",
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
        project=PROJECT, name="Acme.Library.Lending", language="csharp", nature="web"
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
    assert _paths(docs[_contract("BooksApiController")]) == {
        ("GET", "/library/api/books/{bookId}/copies"),
        ("POST", "/library/api/books/loan-status"),
    }
    assert _paths(docs[_contract("ReservationQueueController")]) == {
        ("GET", "/library/api/reservationqueue")
    }
    assert _paths(docs[_contract("BooksStatusController")]) == {("POST", "/library/api/status")}
    assert _paths(docs[_contract("BooksController")]) == {("GET", "/library/books/{id}")}


def test_minimal_api_un_contrat_pour_le_fichier() -> None:
    """5 : les fonctions libres de `Program.cs` → un contrat pour ce fichier, dont la
    clé se relit en chemin."""
    raw, _, _ = _collect(_raw())
    document = load_schema(raw[PROGRAM_CONTRACT])
    assert PROGRAM_CONTRACT == "file~src~Acme.Library.Lending~Program.cs.code.openapi.yaml"
    assert contract_origin_file(file_contract_key(f"{FOLDER}/Program.cs")) == f"{FOLDER}/Program.cs"
    assert contract_origin_file(f"{NS}-bookscontroller") is None
    assert document["info"]["title"] == f"{FOLDER}/Program.cs"
    assert document["info"]["x-ossie-file"] == f"{FOLDER}/Program.cs"
    assert document["info"]["x-ossie-module"] == schema_file(MODULE)
    assert "x-ossie-class" not in document["info"]
    assert _paths(document) == {("GET", "/library/health"), ("POST", "/library/ping")}


def test_meme_route_dans_deux_controleurs_sans_collision() -> None:
    """2 : deux contrôleurs qui déclarent le même `GET /x` : chacun garde son
    opération, aucune collision signalée."""
    other = RESERVATION_QUEUE.replace("ReservationQueueController", "ReservationQueueV2Controller")
    sources = {**SOURCES, f"{CONTROLLERS}/ReservationQueueV2Controller.cs": other}
    raw, _, _ = _collect(_raw(sources))
    for name in ("ReservationQueueController", "ReservationQueueV2Controller"):
        document = load_schema(raw[_contract(name)])
        operation = document["paths"]["/library/api/reservationqueue"]["get"]
        assert operation["x-ossie-source"]["file"] == f"{CONTROLLERS}/{name}.cs"
        assert "x-ossie-collisions" not in document
    # Dans un même contrôleur, la collision reste signalée.
    twice = BOOKS.replace(
        "public IActionResult Index(string id) { return View(); }",
        "public IActionResult Index(string id) { return View(); }\n"
        '    [HttpGet("{id}")]\n    public IActionResult Autre(string id) { return View(); }',
    )
    raw, _, _ = _collect(_raw({**SOURCES, f"{CONTROLLERS}/BooksController.cs": twice}))
    [collision] = load_schema(raw[_contract("BooksController")])["x-ossie-collisions"]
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
    raw[old_module] = "openapi: 3.1.0\ninfo: {title: Acme.Library.Lending, version: 0.0.0}\n"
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
    without = BOOKS.replace('    [HttpGet("{id}", Name = "library_books")]\n', "")
    parsed = _raw({**SOURCES, f"{CONTROLLERS}/BooksController.cs": without})
    changed = {p: t for p, t in parsed.items() if raw.get(p) != t}
    gone = [p for p in raw if p not in parsed and not p.endswith(".code.openapi.yaml")]
    actions = [OutputAction(path=p, content=t) for p, t in changed.items()]
    writes, deletes = sync_code_contracts(raw, actions, gone)
    assert [w.path for w in writes if w.path.endswith(".code.openapi.yaml")] == []
    assert [d for d in deletes if d.endswith(".code.openapi.yaml")] == [
        _contract("BooksController")
    ]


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
    books = found[_contract("BooksController")]
    assert (books.title, books.source, books.module, books.module_title, books.scope) == (
        "BooksController",
        f"{CONTROLLERS}/BooksController.cs",
        schema_file(MODULE),
        "Acme.Library.Lending",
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
        "Acme.Library.Lending",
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
