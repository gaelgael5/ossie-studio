"""Contrat OpenAPI reconstruit depuis le code (epic « Contrat OpenAPI reconstruit
depuis le code », ticket a3be8bb0) : le parseur C# lit la provenance des paramètres,
les réponses, l'autorisation et les Areas ; le socle écrit un document OpenAPI 3.1
par contrôleur ayant des points d'entrée HTTP (par module avant le ticket 15b74980,
voir `test_contract_par_controleur.py`). Les numéros renvoient aux critères
d'acceptation du ticket a3be8bb0."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from ossie_studio.models import GitSpace
from ossie_studio.parsers.application import dump_functions, module_key
from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.parsers.csharp import (
    CONSTANTS_INDEX,
    CSharpParser,
    _constants,
    _constants_index,
    minimal_api,
)
from ossie_studio.parsers.csharp_entrypoints import ConstantTable, status_code
from ossie_studio.parsers.openapi import load_document
from ossie_studio.parsers.openapi_full import CONTRACTS_INDEX, parse_contracts_index
from ossie_studio.parsers.treesitter import parse as ts_parse
from ossie_studio.sources.code_contracts import (
    SOURCE_CONTRACT,
    _http_points,
    build_contract,
    openapi_path,
    sync_code_contracts,
)
from ossie_studio.sources.collect import SourceCollector
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _raw
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_openapi_repo import _collect

OAS_31 = json.loads((Path(__file__).parent / "fixtures/openapi/schema-3.1.json").read_text("utf-8"))


def _oas_errors(document: dict[str, Any]) -> list[str]:
    """Les erreurs du document au regard du schéma officiel d'OpenAPI 3.1."""
    validator = jsonschema.Draft202012Validator(OAS_31)
    return [f"{list(e.absolute_path)}: {e.message}" for e in validator.iter_errors(document)]


def _extend(files: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Nom de classe → méthodes (nom → liste des points d'entrée, un par verbe)."""
    objects = CSharpParser().parse({p: s.encode() for p, s in files.items()})
    out: dict[str, dict[str, Any]] = {}
    for obj in objects:
        if obj.extend:
            doc = load_schema(obj.extend)
            methods: dict[str, Any] = {}
            for method in doc.get("methods", []):
                methods.setdefault(method["name"], []).append(method)
            out[obj.key.rsplit("-", 1)[-1]] = methods
    return out


def _params(method: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in method.get("parameters", [])}


# --- Lecture C# : provenance, obligatoire, réponses -------------------------------------------

COMMANDES = """using Boutique.Api.Securite;
namespace Boutique.Api.Controllers;

[ApiController]
[Route("api/[controller]")]
[Authorize(Roles = "Admin,Manager")]
public class CommandesController : ControllerBase
{
    [HttpGet("{id:guid}")]
    public ActionResult<Commande> Lire(Guid id) => null;

    [HttpPost]
    [AllowAnonymous]
    [ProducesResponseType(typeof(Commande), StatusCodes.Status201Created)]
    [ProducesResponseType(StatusCodes.Status404NotFound)]
    public IActionResult Creer([FromBody] NouvelleCommande c, [FromServices] IHorloge h,
        CancellationToken ct) => null;

    [HttpGet]
    public List<Commande> Chercher(string statut, int page = 1) => null;

    [HttpGet("~/api/commandes")]
    public List<Commande> Lister() => null;

    [HttpGet(Inconnue.Route)]
    public void Perdue() { }

    [HttpPut("{id}/fichier")]
    public void Joindre(Guid id, IFormFile fichier, [FromHeader(Name = "X-Trace")] string trace,
        [FromQuery, Required] string motif, int? version, HttpContext contexte) { }
}
"""


def test_provenance_obligatoire_et_reponses() -> None:
    commandes = _extend({"src/Commandes.cs": COMMANDES})["commandescontroller"]
    [lire] = commandes["Lire"]
    assert lire["entryPoint"]["route"] == "/api/commandes/{id:guid}"
    assert _params(lire)["id"] | {"schema": None} == {
        "name": "id",
        "type": "Guid",
        "schema": None,
        "in": "path",
        "required": True,
    }
    # 2. Corps, service injecté, jeton d'annulation.
    [creer] = commandes["Creer"]
    assert [(p["name"], p["in"], p.get("required")) for p in creer["parameters"]] == [
        ("c", "body", True),
        ("h", "none", None),
        ("ct", "none", None),
    ]
    # 4. Réponses : constantes StatusCodes traduites ; 404 sans contenu.
    assert creer["entryPoint"]["responses"] == [
        {"status": 201, "type": "Commande", "schema": {"x-unresolved-type": "Commande"}},
        {"status": 404},
    ]
    # 3. Types simples en requête ; valeur par défaut → facultatif.
    [chercher] = commandes["Chercher"]
    assert [(p["name"], p["in"], p.get("required")) for p in chercher["parameters"]] == [
        ("statut", "query", None),
        ("page", "query", None),
    ]
    assert _params(chercher)["page"]["optional"] is True
    # Formulaire, en-tête nommé, [Required], nullable, contexte HTTP.
    [joindre] = commandes["Joindre"]
    assert {
        p["name"]: (p["in"], p.get("required"), p.get("httpName")) for p in joindre["parameters"]
    } == {
        "id": ("path", True, None),
        "fichier": ("form", None, None),
        "trace": ("header", None, "X-Trace"),
        "motif": ("query", True, None),
        "version": ("query", None, None),
        "contexte": ("none", None, None),
    }
    # 11. Gabarit non littéral : route inconnue, comme avant.
    assert commandes["Perdue"][0]["entryPoint"]["route"] is None


def test_codes_de_statut() -> None:
    assert status_code("201") == 201
    assert status_code("StatusCodes.Status404NotFound") == 404
    assert status_code("HttpStatusCode.Created") == 201
    assert status_code("(int)HttpStatusCode.NoContent") == 204
    assert status_code("Codes.Maison") is None


# --- Autorisation, constantes, Areas, plusieurs verbes -----------------------------------------

ROLES = """namespace Boutique.Api.Securite;
public static class Roles
{
    public const string Admin = "admin";
    public const string Vendeur = "vendeur";
    public const string Tous = Admin + "," + Vendeur;
}
"""

INTERNE = """using Boutique.Api.Securite;
namespace Boutique.Api.Controllers;

[ApiController]
[Route("api/interne")]
[Authorize(Policy = "Interne")]
public class InterneController : ControllerBase
{
    [HttpPost("purge")]
    [Authorize(Roles = Roles.Admin)]
    public void Purger() { }

    [HttpPost("archive")]
    [Authorize(Roles = Absente.Role)]
    public void Archiver() { }

    [HttpPost("tous")]
    [Authorize(Roles = Roles.Tous, AuthenticationSchemes = "Bearer")]
    public void Tous() { }
}
"""

LIBRE = """namespace Boutique.Api.Controllers;

[ApiController]
[Route("api/libre")]
public class LibreController : ControllerBase
{
    [HttpGet]
    public string Ping() => "";

    [HttpGet("etat")]
    [HttpHead("etat")]
    public void Etat() { }

    [AcceptVerbs("PUT", "PATCH", Route = "{id}")]
    [Obsolete]
    public void Modifier(int id) { }
}
"""

STOCKS = """namespace Boutique.Api.Areas.Back;

[ApiController]
[Area("Back")]
[Route("[area]/[controller]")]
public class StocksController : ControllerBase
{
    [HttpGet]
    public List<Stock> Lister() => null;
}
"""


def test_autorisation_constantes_areas_et_verbes() -> None:
    found = _extend(
        {
            "src/Roles.cs": ROLES,
            "src/Interne.cs": INTERNE,
            "src/Libre.cs": LIBRE,
            "src/Stocks.cs": STOCKS,
            "src/Commandes.cs": COMMANDES,
        }
    )
    interne = found["internecontroller"]
    # 5. Classe + méthode : les deux exigences ; 7. constante résolue.
    assert interne["Purger"][0]["entryPoint"]["authorization"] == {
        "requires": [{"policy": "Interne"}, {"roles": ["admin"]}]
    }
    # 7. Constante introuvable : texte gardé, marqué non résolu ; le reste intact.
    archiver = interne["Archiver"][0]["entryPoint"]
    assert archiver["authorization"] == {
        "requires": [{"policy": "Interne"}, {"unresolved": ["Absente.Role"]}]
    }
    assert archiver["route"] == "/api/interne/archive"
    # Constante composée, schéma d'authentification nommé.
    assert interne["Tous"][0]["entryPoint"]["authorization"]["requires"][1] == {
        "roles": ["admin", "vendeur"],
        "schemes": ["Bearer"],
    }
    # 1/2. « ou » des rôles ; [AllowAnonymous] l'emporte sur l'[Authorize] de la classe.
    commandes = found["commandescontroller"]
    assert commandes["Lire"][0]["entryPoint"]["authorization"] == {
        "requires": [{"roles": ["Admin", "Manager"]}]
    }
    assert commandes["Creer"][0]["entryPoint"]["authorization"] == {"anonymous": True}
    # 6. Aucun attribut : inconnue, jamais anonyme.
    libre = found["librecontroller"]
    assert "authorization" not in libre["Ping"][0]["entryPoint"]
    # 9. Un point d'entrée par verbe ; [AcceptVerbs] avec sa route.
    assert [m["entryPoint"]["verb"] for m in libre["Etat"]] == ["GET", "HEAD"]
    assert [(m["entryPoint"]["verb"], m["entryPoint"]["route"]) for m in libre["Modifier"]] == [
        ("PUT", "/api/libre/{id}"),
        ("PATCH", "/api/libre/{id}"),
    ]
    assert all(m["entryPoint"]["deprecated"] for m in libre["Modifier"])
    # 8. Area : jeton [area] remplacé, Area portée, tag « Area/Contrôleur ».
    [stocks] = found["stockscontroller"]["Lister"]
    assert stocks["entryPoint"] | {"responses": None} == {
        "kind": "http",
        "verb": "GET",
        "route": "/back/stocks",
        "area": "Back",
        "tags": ["Back/Stocks"],
        "responses": None,
    }


# --- Minimal API -------------------------------------------------------------------------------

PROGRAM = """using Boutique.Api.Securite;
var app = WebApplication.Create(args);
app.MapGroup("/paniers").RequireAuthorization("Clients").MapDelete("/{id}", Supprimer);
var api = app.MapGroup(Routes.Base).RequireAuthorization().WithTags("Api");
api.MapGet("/produits/{id:int}", (int id, [FromQuery] string q, IService s) => Results.Ok())
    .Produces<Produit>(200).Produces(StatusCodes.Status404NotFound)
    .RequireAuthorization(new AuthorizeAttribute { Roles = Roles.Admin });
app.MapGet("/sante", () => "ok").AllowAnonymous();
app.MapPost("/login", [AllowAnonymous] (Login body) => Results.Ok());
"""


def test_minimal_api_chaines_groupe_et_lambda() -> None:
    routes = 'namespace B; public static class Routes { public const string Base = "/api"; }'
    constants = {}
    for source in (ROLES, routes):
        constants.update(_constants(source.encode(), ts_parse("csharp", source.encode()).root_node))
    found = {
        f["name"]: f for f in minimal_api("Program.cs", PROGRAM.encode(), ConstantTable(constants))
    }
    # 10. Politique du groupe.
    supprimer = found["Supprimer"]["entryPoint"]
    assert (supprimer["verb"], supprimer["route"]) == ("DELETE", "/paniers/{id}")
    assert supprimer["authorization"] == {"requires": [{"policy": "Clients"}]}
    # Groupe : préfixe par constante, exigence sans argument, tag ; point d'entrée :
    # réponses, attribut construit, provenance des paramètres de la lambda.
    produit = found["GET /api/produits/{id:int}"]
    assert produit["entryPoint"]["tags"] == ["Api"]
    assert produit["entryPoint"]["authorization"] == {"requires": [{}, {"roles": ["admin"]}]}
    assert [r["status"] for r in produit["entryPoint"]["responses"]] == [200, 404]
    assert [(p["name"], p["in"]) for p in produit["parameters"]] == [
        ("id", "path"),
        ("q", "query"),
        ("s", "none"),
    ]
    # 10. `.AllowAnonymous()` chaîné, `[AllowAnonymous]` sur la lambda.
    assert found["GET /sante"]["entryPoint"]["authorization"] == {"anonymous": True}
    assert found["POST /login"]["entryPoint"]["authorization"] == {"anonymous": True}
    assert found["POST /login"]["parameters"][0]["in"] == "body"


def test_index_des_constantes_relit_les_fichiers_qui_les_nomment() -> None:
    files = {"Roles.cs": ROLES.encode(), "Interne.cs": INTERNE.encode(), "Libre.cs": LIBRE.encode()}
    crcs = {p: "1" for p in files}
    first = _constants_index(None, files, crcs, False)
    assert first.constants["Boutique.Api.Securite.Roles.Admin"] == [{"lit": "admin"}]
    # Inchangé : rien à relire.
    assert _constants_index(first.text, files, crcs, False).stale == set()
    # Roles.Admin change : le fichier qui la nomme est relu, pas l'autre.
    changed = {**files, "Roles.cs": ROLES.replace('"admin"', '"administrateur"').encode()}
    again = _constants_index(first.text, changed, {**crcs, "Roles.cs": "2"}, False)
    assert again.stale == {"Interne.cs"}
    # Le parseur d'un passage lit ses constantes dans l'index, même si le fichier qui
    # les déclare n'est pas relu avec lui.
    parsed = CSharpParser(again.constants).parse({"Interne.cs": INTERNE.encode()})
    extend = load_schema(next(o.extend for o in parsed if o.extend))
    purger = next(m for m in extend["methods"] if m["name"] == "Purger")
    assert purger["entryPoint"]["authorization"]["requires"][1] == {"roles": ["administrateur"]}


# --- Générateur commun -------------------------------------------------------------------------


def test_chemins_openapi() -> None:
    path, params = openapi_path("/api/{id:int}/{code?}/{*reste}/{page=1}")
    assert path == "/api/{id}/{code}/{reste}/{page}"
    assert [(p.name, p.constraint, p.optional) for p in params] == [
        ("id", "int", False),
        ("code", "", True),
        ("reste", "", False),
        ("page", "", True),
    ]


@pytest.mark.parametrize(
    ("route", "path", "names"),
    [
        # Ticket E2 : une contrainte qui porte ses propres accolades reste dans son segment.
        ("/api/commandes/{id:[0-9]{1,5}}", "/api/commandes/{id}", ["id"]),
        (r"/du/{date:\\d{4}-\\d{2}-\\d{2}}", "/du/{date}", ["date"]),
        # Accolades doublées d'une contrainte ASP.NET Core.
        (r"{code:regex(^[[A-Z]]{{2}}\\d{{4}}$)}", "/{code}", ["code"]),
        ("/simple/{code:[A-Z]+}", "/simple/{code}", ["code"]),
        ("par-id/{id:int:min(1)}", "/par-id/{id}", ["id"]),
        ("/api/commandes", "/api/commandes", []),
        ("/{id?}/{*chemin}/{id2=5}", "/{id}/{chemin}/{id2}", ["id", "chemin", "id2"]),
        ("/{a}-{b}", "/{a}-{b}", ["a", "b"]),
        # Accolade sans fermante : gardée telle quelle, sans exception.
        ("/x/{id:[0-9]{1,5}", "/x/{id:[0-9]{1,5}", []),
        ("/x/{id", "/x/{id", []),
        ("/x/}/{y}", "/x/}/{y}", ["y"]),
    ],
)
def test_chemins_openapi_contrainte_a_accolades(route: str, path: str, names: list[str]) -> None:
    got, params = openapi_path(route)
    assert got == path
    assert [p.name for p in params] == names


def _point(name: str, entry: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"name": name, "visibility": "public", "entryPoint": {"kind": "http", **entry}, **extra}


def test_securite_ou_et_politiques() -> None:
    authorization = {
        "requires": [
            {"roles": ["A", "B"]},
            {"roles": ["C"], "schemes": ["Bearer", "Cookies"]},
            {"policy": "P", "unresolved": ["X.Y"]},
        ]
    }
    points = list(
        _http_points([_point("Op", {"verb": "GET", "route": "/x", "authorization": authorization})])
    )
    doc = build_contract(points, {}, title="T", module=None)
    operation = doc["paths"]["/x"]["get"]
    # « et » : rôles réunis ; « ou » : une exigence par combinaison et par schéma.
    assert operation["security"] == [
        {"Bearer": ["A", "C"]},
        {"Bearer": ["B", "C"]},
        {"Cookies": ["A", "C"]},
        {"Cookies": ["B", "C"]},
    ]
    assert operation["x-ossie-policies"] == ["P"]
    assert operation["x-ossie-authorization-unresolved"] == ["X.Y"]
    schemes = doc["components"]["securitySchemes"]
    assert schemes["Bearer"]["scheme"] == "bearer"
    assert schemes["Cookies"]["in"] == "cookie"
    assert _oas_errors(doc) == []


def test_non_places_collisions_et_operation_id() -> None:
    source = {"file": "a.cs", "line": 1}
    points = [
        _point("Lister", {"verb": "GET", "route": "/c"}, source={"file": "b.cs", "line": 2}),
        _point("Chercher", {"verb": "GET", "route": "/C/"}, source=source),
        _point("Perdue", {"verb": "GET", "route": None}, source=source),
        _point("Lire", {"verb": "GET", "route": "/c/{id}", "tags": ["T"]}),
        _point("Lire", {"verb": "HEAD", "route": "/c/{id}", "tags": ["T"]}),
        _point("Lire", {"verb": "GET", "route": "/d/{x:guid}", "tags": ["T"]}),
    ]
    doc = build_contract(list(_http_points(points)), {}, title="T", module=None)
    # 12. Collision : le premier par fichier, ligne, nom est gardé.
    assert doc["paths"]["/C"]["get"]["x-ossie-function"] == "Chercher"
    assert "/c" not in doc["paths"]
    assert doc["x-ossie-collisions"] == [
        {
            "verb": "GET",
            "path": "/c",
            "kept": {"name": "Chercher", "verb": "GET", "file": "a.cs", "line": 1},
            "dropped": [{"name": "Lister", "verb": "GET", "file": "b.cs", "line": 2}],
        }
    ]
    # 11. Route inconnue : listée, avec le nom et le fichier.
    assert doc["x-ossie-unplaced"] == [
        {"name": "Perdue", "verb": "GET", "file": "a.cs", "line": 1, "reason": "route-unknown"}
    ]
    # operationId uniques ; paramètre de route non décrit : typé par sa contrainte.
    ids = [op["operationId"] for item in doc["paths"].values() for op in item.values()]
    assert sorted(ids) == ["Chercher", "T_Lire", "T_Lire_get", "T_Lire_head"]
    assert doc["paths"]["/d/{x}"]["get"]["parameters"] == [
        {
            "name": "x",
            "in": "path",
            "required": True,
            "schema": {"type": "string", "format": "uuid"},
        }
    ]
    assert _oas_errors(doc) == []


def test_ecrit_seulement_ce_qui_change_et_retire_le_perime() -> None:
    extend = {"methods": [_point("Ping", {"verb": "GET", "route": "/ping"})]}
    existing = {"app-ping.extend.yaml": dump_functions(extend)}
    # Un contrat par classe (ticket 15b74980), même hors de tout module.
    contract = "app-ping.code.openapi.yaml"
    writes, deletes = sync_code_contracts(existing, [], [])
    assert [w.path for w in writes] == [contract] and deletes == []
    existing[contract] = writes[0].content
    assert sync_code_contracts(existing, [], []) == ([], [])  # 15
    gone = ["app-ping.extend.yaml"]
    assert sync_code_contracts(existing, [], gone) == ([], [*gone, contract])


# --- Conventions : les exemples de la documentation -------------------------------------------


def test_exemples_des_conventions() -> None:
    from tests.test_application_formats import _doc_example

    extend = _doc_example("point-d-entree-http.yaml")
    assert load_schema(dump_functions(extend)) == extend  # valide au JSON Schema
    commande = {
        "$id": "boutique-api-commande.schema.yaml",
        "title": "Commande",
        "type": "object",
        "x-language": "csharp",
        "x-kind": "class",
        "x-visibility": "public",
        "x-namespace": "Boutique.Api",
        "properties": {
            "id": {"type": "string", "format": "uuid"},
            "total": {"type": "number", "format": "double"},
        },
        "required": ["id", "total"],
    }
    contract = build_contract(
        list(_http_points(extend["methods"])),
        {"boutique-api-commande.schema.yaml": dump_schema(commande)},
        title="CommandesController",
        module="module-src-boutique-api-boutique-api",
        class_key="boutique-api-areas-back-commandescontroller",
    )
    assert contract == _doc_example("contrat-openapi-reconstruit.openapi.yaml")
    assert _oas_errors(contract) == []


# --- Collecte de bout en bout : module Boutique.Api ------------------------------------------

API = "src/Boutique.Api/Boutique.Api.csproj"
OUTILS = "src/Outils/Outils.csproj"
# Un contrat par contrôleur, et par fichier de fonctions libres (ticket 15b74980).
CONTRACT = "boutique-api-controllers-commandescontroller.code.openapi.yaml"
INTERNE_CONTRACT = "boutique-api-controllers-internecontroller.code.openapi.yaml"
LIBRE_CONTRACT = "boutique-api-controllers-librecontroller.code.openapi.yaml"
STOCKS_CONTRACT = "boutique-api-areas-back-stockscontroller.code.openapi.yaml"
PING_CONTRACT = "boutique-api-controllers-pingcontroller.code.openapi.yaml"
PROGRAM_CONTRACT = "file~src~Boutique.Api~Program.cs.code.openapi.yaml"
ENTITES = """namespace Boutique.Api;
public class Commande { public Guid Id { get; set; } public Ligne Ligne { get; set; } }
public class Ligne { public int Quantite { get; set; } }
public class NouvelleCommande { public string Client { get; set; } }
public class Stock { public int Quantite { get; set; } }
public interface IHorloge { }
"""
MINIMAL = """var app = WebApplication.Create(args);
app.MapGroup("/paniers").RequireAuthorization("Clients").MapDelete("/{id}", Supprimer);
app.MapGet("/sante", () => "ok").AllowAnonymous();
"""
DEPOSE = """openapi: 3.0.3
info:
  title: Boutique
  version: '1.0'
servers:
  - url: https://boutique.example/api
paths:
  /commandes/{commandeId}:
    get:
      operationId: lireCommande
      responses:
        '200':
          description: ok
"""


def _repo() -> dict[str, str]:
    return {
        API: '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
        "src/Boutique.Api/Controllers/CommandesController.cs": COMMANDES,
        "src/Boutique.Api/Controllers/InterneController.cs": INTERNE,
        "src/Boutique.Api/Controllers/LibreController.cs": LIBRE,
        "src/Boutique.Api/Areas/Back/StocksController.cs": STOCKS,
        "src/Boutique.Api/Securite/Roles.cs": ROLES,
        "src/Boutique.Api/Entites.cs": ENTITES,
        "src/Boutique.Api/Program.cs": MINIMAL,
        OUTILS: '<Project Sdk="Microsoft.NET.Sdk"></Project>',
        "src/Outils/Calcul.cs": "namespace Outils;\npublic class Calcul { public int Un() => 1; }",
        "scripts/PingController.cs": LIBRE.replace("api/libre", "outil").replace("Libre", "Ping"),
        "api/openapi.yaml": DEPOSE,
    }


def _refs(value: Any) -> list[str]:
    """Tous les `$ref` d'un document."""
    if isinstance(value, dict):
        own = [value["$ref"]] if isinstance(value.get("$ref"), str) else []
        return own + [r for v in value.values() for r in _refs(v)]
    if isinstance(value, list):
        return [r for v in value for r in _refs(v)]
    return []


def _contract(raw: Path, name: str = CONTRACT) -> dict[str, Any]:
    text = (raw / name).read_text("utf-8")
    document = load_document(text.encode("utf-8"))  # 13 : se charge sans erreur
    assert _oas_errors(document) == []  # 13 : valide OpenAPI 3.1
    return document


async def test_collecte_ecrit_un_contrat_par_controleur(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", _repo())
    report = await _collect(collector, space, url)
    assert report.errors == []
    raw = _raw(tmp_path, space)
    # Ticket 15b74980 : un contrat par contrôleur, un pour le fichier de minimal API ;
    # aucun contrat par module.
    written = {p.name for p in raw.iterdir() if p.name.endswith(".code.openapi.yaml")}
    assert written == {
        CONTRACT,
        INTERNE_CONTRACT,
        LIBRE_CONTRACT,
        STOCKS_CONTRACT,
        PING_CONTRACT,
        PROGRAM_CONTRACT,
    }
    doc = _contract(raw)
    info = doc["info"]
    assert (info["x-ossie-origin"], info["title"]) == ("code", "CommandesController")
    assert info["x-ossie-module"] == f"{module_key(API)}.schema.yaml"
    assert info["x-ossie-class"] == "boutique-api-controllers-commandescontroller.schema.yaml"
    paths = doc["paths"]
    schemas = doc["components"]["schemas"]

    # 1. Chemin sans contrainte, paramètre uuid obligatoire, 200 Commande recopiée,
    # rôles Admin ou Manager.
    lire = paths["/api/commandes/{id}"]["get"]
    assert lire["parameters"] == [
        {
            "name": "id",
            "in": "path",
            "required": True,
            "schema": {"type": "string", "format": "uuid"},
        }
    ]
    assert lire["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Commande"
    }
    # Recopiée avec ce qu'elle référence ; aucun `$ref` vers un fichier raw.
    assert schemas["Commande"]["properties"]["Ligne"] == {
        "$ref": "#/components/schemas/Ligne",
        "x-nullability": "unknown",
    }
    assert "x-visibility" not in schemas["Ligne"]["properties"]["Quantite"]
    assert all(ref.startswith("#/components/") for ref in _refs(doc))
    assert lire["security"] == [{"default": ["Admin"]}, {"default": ["Manager"]}]
    assert lire["tags"] == ["Commandes"]
    assert lire["x-ossie-source"] == {
        "file": "src/Boutique.Api/Controllers/CommandesController.cs",
        "line": 10,
    }
    # 2. Corps NouvelleCommande ; ni service ni jeton ; anonyme ; 4. réponses 201 et 404.
    creer = paths["/api/commandes"]["post"]
    assert creer["requestBody"] == {
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/NouvelleCommande"}}
        },
        "required": True,
    }
    assert "parameters" not in creer
    assert creer["security"] == []
    assert creer["responses"] == {
        "201": {
            "description": "Created",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Commande"}}},
        },
        "404": {"description": "Not Found"},
    }
    # 3. Requête, `page` facultatif.
    chercher = paths["/api/commandes"]["get"]
    assert [(p["name"], p["in"], p.get("required", False)) for p in chercher["parameters"]] == [
        ("statut", "query", False),
        ("page", "query", False),
    ]
    # 12. Collision : Chercher (avant Lister dans le fichier) est gardé.
    assert chercher["x-ossie-function"] == "Chercher"
    [collision] = doc["x-ossie-collisions"]
    assert (collision["kept"]["name"], [d["name"] for d in collision["dropped"]]) == (
        "Chercher",
        ["Lister"],
    )
    # 11. Route inconnue : listée.
    assert {u["name"] for u in doc["x-ossie-unplaced"]} == {"Perdue"}
    # 5. Rôle et politique ; 7. constante résolue, puis introuvable.
    interne = _contract(raw, INTERNE_CONTRACT)["paths"]
    purger = interne["/api/interne/purge"]["post"]
    assert (purger["security"], purger["x-ossie-policies"]) == (
        [{"default": ["admin"]}],
        ["Interne"],
    )
    archiver = interne["/api/interne/archive"]["post"]
    assert archiver["x-ossie-authorization-unresolved"] == ["Absente.Role"]
    # 6. Sans attribut : aucune `security`, et surtout pas `security: []`.
    libre = _contract(raw, LIBRE_CONTRACT)["paths"]
    assert "security" not in libre["/api/libre"]["get"]
    # 8. Area dans la route, sur l'opération et dans son tag.
    stocks = _contract(raw, STOCKS_CONTRACT)["paths"]["/back/stocks"]["get"]
    assert (stocks["x-ossie-area"], stocks["tags"]) == ("Back", ["Back/Stocks"])
    # 9. Deux verbes, deux opérations.
    assert set(libre["/api/libre/etat"]) == {"get", "head"}
    # 10. Minimal API : le contrat de son fichier, rattaché à son module.
    program = _contract(raw, PROGRAM_CONTRACT)
    assert program["info"]["x-ossie-file"] == "src/Boutique.Api/Program.cs"
    assert program["info"]["x-ossie-module"] == f"{module_key(API)}.schema.yaml"
    supprimer = program["paths"]["/paniers/{id}"]["delete"]
    assert supprimer["x-ossie-policies"] == ["Clients"]
    assert supprimer["security"] == [{"default": []}]
    assert program["paths"]["/sante"]["get"]["security"] == []
    # Chaque contrat ne porte que le tag de son contrôleur.
    tags = {
        name: {t["name"] for t in _contract(raw, name).get("tags", [])}
        for name in (CONTRACT, INTERNE_CONTRACT, LIBRE_CONTRACT, STOCKS_CONTRACT)
    }
    assert tags == {
        CONTRACT: {"Commandes"},
        INTERNE_CONTRACT: {"Interne"},
        LIBRE_CONTRACT: {"Libre"},
        STOCKS_CONTRACT: {"Back/Stocks"},
    }

    # 14. Module sans point d'entrée HTTP : pas de contrat ; contrôleur hors module : son
    # contrat, sans module.
    assert not (raw / f"{module_key(OUTILS)}.code.openapi.yaml").exists()
    assert not (raw / SOURCE_CONTRACT).exists()
    ping = _contract(raw, PING_CONTRACT)
    assert set(ping["paths"]) == {"/outil", "/outil/etat", "/outil/{id}"}
    assert "x-ossie-module" not in ping["info"]
    # 16. Le contrat déposé : rapproché comme avant ; le contrat reconstruit n'est ni
    # listé ni rapproché.
    index = parse_contracts_index((raw / CONTRACTS_INDEX).read_text("utf-8"))
    assert list(index) == ["api/contrat.full.openapi.yaml"]
    ctrl = load_schema(
        (raw / "boutique-api-controllers-commandescontroller.extend.yaml").read_text("utf-8")
    )
    operations = [
        op
        for m in ctrl["methods"]
        for op in m["entryPoint"].get("contract", {}).get("operations", [])
    ]
    assert {op["file"] for op in operations} == {"api/contrat.full.openapi.yaml"}
    assert (raw / CONSTANTS_INDEX).exists()

    # 15. Deux collectes sans changement : mêmes octets, rien de réécrit.
    before = (raw / CONTRACT).read_bytes()
    again = await _collect(collector, space, url)
    assert (again.added, again.modified, again.deleted) == (0, 0, 0)
    assert (raw / CONTRACT).read_bytes() == before

    # Une constante change dans son seul fichier : le contrôleur qui la nomme est relu.
    roles = work / "src/Boutique.Api/Securite/Roles.cs"
    roles.write_text(ROLES.replace('"admin"', '"administrateur"'), encoding="utf-8")
    _push(work)
    await _collect(collector, space, url)
    purger = _contract(raw, INTERNE_CONTRACT)["paths"]["/api/interne/purge"]["post"]
    assert purger["security"] == [{"default": ["administrateur"]}]

    # 14. Plus aucun point d'entrée HTTP dans le module : les contrats de ses contrôleurs
    # et de son fichier de minimal API sont retirés.
    for rel in (
        "src/Boutique.Api/Controllers",
        "src/Boutique.Api/Areas",
        "src/Boutique.Api/Program.cs",
    ):
        target = work / rel
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    _push(work)
    await _collect(collector, space, url)
    left = {p.name for p in raw.iterdir() if p.name.endswith(".code.openapi.yaml")}
    assert left == {PING_CONTRACT}
