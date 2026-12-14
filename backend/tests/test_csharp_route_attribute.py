"""Attribut de route maison (ticket 59235e4e) : une classe C# qui dérive de
`RouteAttribute` donne le gabarit de l'action, comme `[Route]`, et l'opération dit
quel attribut l'a placée. La dérivation se lit dans le code de la source, au besoin
dans un autre fichier ; aucun nom d'attribut maison n'est connu d'Ossie.

Tous les noms sont inventés. Sans base : le vrai parseur C#, son index transverse et
le vrai générateur de contrat."""

from __future__ import annotations

from typing import Any

from ossie_studio.parsers.base import FileRow, PluginContext
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.csharp import CONSTANTS_INDEX, CSharpParser, _constants_index
from ossie_studio.parsers.openapi_full import readable_contract
from ossie_studio.sources.code_contracts import _http_points, build_contract
from tests.test_contract_par_controleur import _collect, _raw
from tests.test_sqlserver_project import FakeRaw

CATALOG = """using System;
using Microsoft.AspNetCore.Mvc;
namespace Acme.Web.Routing
{
    /// <summary>
    /// Specifies an attribute route to an action. This action is listed in the public catalog.
    /// </summary>
    [AttributeUsage(AttributeTargets.Method)]
    public class CatalogRouteAttribute : Microsoft.AspNetCore.Mvc.RouteAttribute
    {
        public CatalogRouteAttribute(string template) : base(template) { }
    }
}
"""

BOOKS = """using Acme.Web.Routing;
using Microsoft.AspNetCore.Mvc;
namespace Acme.Library.Controllers;

[ApiController]
[Route("library/api/[controller]")]
public class BooksController : ControllerBase
{
    [HttpGet]
    [CatalogRoute("copies/{bookId}")]
    public IActionResult GetCopies(string bookId) => Ok();

    [HttpGet]
    [CatalogRoute("last-loan/{bookId}")]
    public IActionResult GetLastLoan(string bookId) => Ok();
}
"""


def _entries(files: dict[str, str], parser: CSharpParser | None = None) -> dict[str, Any]:
    """Nom de méthode → liste de ses points d'entrée (un par verbe)."""
    parsed = (parser or CSharpParser()).parse({p: s.encode() for p, s in files.items()})
    out: dict[str, Any] = {}
    for obj in parsed:
        if obj.extend:
            for method in load_schema(obj.extend).get("methods", []):
                if "entryPoint" in method:
                    out.setdefault(method["name"], []).append(method["entryPoint"])
    return out


def _contract(files: dict[str, str]) -> dict[str, Any]:
    """Le contrat OpenAPI reconstruit des contrôleurs de `files`."""
    parsed = CSharpParser().parse({p: s.encode() for p, s in files.items()})
    methods = [m for obj in parsed if obj.extend for m in load_schema(obj.extend)["methods"]]
    return build_contract(list(_http_points(methods)), {}, title="T", module=None)


def _controller(body: str, prefix: str = '[Route("library/api/[controller]")]') -> str:
    return (
        "using Microsoft.AspNetCore.Mvc;\nnamespace Acme.Library.Controllers;\n\n"
        f"[ApiController]\n{prefix}\npublic class BooksController : ControllerBase\n"
        f"{{\n{body}\n}}\n"
    )


MARK = {
    "name": "CatalogRoute",
    "description": "Specifies an attribute route to an action. This action is listed in the "
    "public catalog.",
}


def test_deux_actions_deux_adresses_marquees_sans_collision() -> None:
    """Critère 1 : l'attribut déclaré dans un autre fichier de la source donne
    l'adresse de chaque action ; plus de collision ; nom et description portés."""
    files = {"src/Web/CatalogRouteAttribute.cs": CATALOG, "src/Books/Books.cs": BOOKS}
    found = _entries(files)
    assert [(e["verb"], e["route"]) for e in found["GetCopies"]] == [
        ("GET", "/library/api/books/copies/{bookId}")
    ]
    assert [(e["verb"], e["route"]) for e in found["GetLastLoan"]] == [
        ("GET", "/library/api/books/last-loan/{bookId}")
    ]
    assert found["GetCopies"][0]["routeAttribute"] == MARK
    doc = _contract(files)
    assert "x-ossie-collisions" not in doc
    copies = doc["paths"]["/library/api/books/copies/{bookId}"]["get"]
    assert copies["x-ossie-route-attribute"] == "CatalogRoute"
    assert copies["x-ossie-route-attribute-description"] == MARK["description"]
    assert "x-ossie-route-inferred" not in copies
    assert copies["parameters"][0]["in"] == "path"
    assert "/library/api/books/last-loan/{bookId}" in doc["paths"]
    # Ce que l'écran reçoit pour la pastille.
    view = readable_contract(doc, {})
    assert {o["path"]: o.get("route_attribute") for o in view["operations"]} == {
        p: {"name": "CatalogRoute", "description": MARK["description"], "inferred": False}
        for p in ("/library/api/books/copies/{bookId}", "/library/api/books/last-loan/{bookId}")
    }


def test_attribut_declare_dans_le_meme_fichier() -> None:
    """Critère 2 : même résultat quand la classe est dans le fichier du contrôleur."""
    same = CATALOG + "\n" + BOOKS.replace("namespace Acme.Library.Controllers;", "")
    found = _entries({"src/Books.cs": same})
    assert found["GetCopies"][0]["route"] == "/library/api/books/copies/{bookId}"
    assert found["GetCopies"][0]["routeAttribute"] == MARK


def test_gabarit_du_verbe_comme_pour_route_et_marque_conservee() -> None:
    """Critère 3, règle de `[Route]` reprise telle quelle : le gabarit du verbe l'emporte
    sur celui de l'attribut de l'action ; la marque reste."""
    body = """    [HttpGet("x")]
    [CatalogRoute("y")]
    public IActionResult Both() => Ok();

    [HttpGet("x2")]
    [Route("y2")]
    public IActionResult WithRoute() => Ok();"""
    found = _entries({"a.cs": CATALOG, "b.cs": _controller(body)})
    assert [(e["route"], e.get("routeAttribute")) for e in found["Both"]] == [
        ("/library/api/books/x", MARK)
    ]
    # Le même cas avec `[Route]` : même gabarit, et pas de marque.
    assert [(e["route"], e.get("routeAttribute")) for e in found["WithRoute"]] == [
        ("/library/api/books/x2", None)
    ]


def test_attribut_qui_ne_derive_pas_de_route_ne_change_rien() -> None:
    """Critère 4 : `class AuditedAttribute : Attribute` ne place rien. Une classe de la
    source qui ne dérive pas de `RouteAttribute` ne passe pas non plus par le repli,
    même si son nom finit par `Route`."""
    audited = """using System;
namespace Acme.Web;
/// <summary>Audited action.</summary>
public class AuditedAttribute : Attribute { public AuditedAttribute(string s) { } }
public class AuditRouteAttribute : System.Attribute { public AuditRouteAttribute(string s) { } }
"""
    body = """    [HttpGet]
    [Audited("z")]
    public IActionResult Audited() => Ok();

    [HttpGet]
    [AuditRoute("z")]
    public IActionResult AuditRoute() => Ok();"""
    found = _entries({"a.cs": audited, "b.cs": _controller(body)})
    for name in ("Audited", "AuditRoute"):
        assert [(e["route"], e.get("routeAttribute")) for e in found[name]] == [
            ("/library/api/books", None)
        ]


def test_repli_classe_absente_nom_en_route() -> None:
    """Critère 5 : classe introuvable dans la source (paquet NuGet), nom en `…Route`,
    premier argument texte, sur une action à verbe : gabarit pris, `inferred`. Pas de
    repli sans texte en premier argument, ni sur une classe."""
    body = """    [HttpGet]
    [ArchiveRoute("archive/{id}")]
    public IActionResult Archive(string id) => Ok();

    [HttpGet]
    [ArchiveRoute(3)]
    public IActionResult NotText() => Ok();"""
    found = _entries({"b.cs": _controller(body)})
    assert [(e["route"], e.get("routeAttribute")) for e in found["Archive"]] == [
        ("/library/api/books/archive/{id}", {"name": "ArchiveRoute", "inferred": True})
    ]
    assert [(e["route"], e.get("routeAttribute")) for e in found["NotText"]] == [
        ("/library/api/books", None)
    ]
    operation = _contract({"b.cs": _controller(body)})["paths"]["/library/api/books/archive/{id}"]
    assert operation["get"]["x-ossie-route-inferred"] is True
    assert operation["get"]["x-ossie-route-attribute"] == "ArchiveRoute"
    # Sur la classe, aucun repli : sans `[Route]`, la route de l'action reste inconnue.
    on_class = _controller(
        "    [HttpGet]\n    public IActionResult Ping() => Ok();", prefix='[ArchiveRoute("v")]'
    )
    assert [
        (e["route"], e.get("routeAttribute")) for e in _entries({"c.cs": on_class})["Ping"]
    ] == [(None, None)]


def test_attribut_maison_sur_la_classe() -> None:
    """Sur la classe, un attribut dérivé donne le gabarit du contrôleur et marque ses
    actions, comme `[Route]` le ferait pour le gabarit."""
    body = '    [HttpGet("{id}")]\n    public IActionResult Read(string id) => Ok();'
    found = _entries(
        {"a.cs": CATALOG, "b.cs": _controller(body, prefix='[CatalogRoute("branches/books")]')}
    )
    assert [(e["route"], e.get("routeAttribute")) for e in found["Read"]] == [
        ("/branches/books/{id}", MARK)
    ]


def test_gabarit_en_constante_et_gabarit_illisible() -> None:
    """Critère 6 : une constante se lit comme pour `[Route]` ; un gabarit illisible
    laisse l'opération non placée (`x-ossie-unplaced`)."""
    routes = """namespace Acme.Web;
public static class Routes { public const string Copies = "copies/{bookId}"; }
"""
    body = """    [HttpGet]
    [CatalogRoute(Routes.Copies)]
    public IActionResult Copies(string bookId) => Ok();

    [HttpGet]
    [CatalogRoute(Missing.Value)]
    public IActionResult Lost() => Ok();"""
    files = {"a.cs": CATALOG, "r.cs": routes, "b.cs": "using Acme.Web;\n" + _controller(body)}
    found = _entries(files)
    assert found["Copies"][0]["route"] == "/library/api/books/copies/{bookId}"
    assert found["Lost"][0]["route"] is None
    doc = _contract(files)
    assert [(u["name"], u["reason"]) for u in doc["x-ossie-unplaced"]] == [
        ("Lost", "route-unknown")
    ]


def test_derivation_sur_deux_niveaux_et_cycle() -> None:
    """Critère 7 : `A : B`, `B : RouteAttribute` compte, y compris par un intermédiaire
    qui ne finit pas par `Attribute` ; un cycle `A : B`, `B : A` ne place rien et ne
    boucle pas."""
    chain = """using Microsoft.AspNetCore.Mvc;
namespace Acme.Web;
public abstract class BranchRouteBase : RouteAttribute
{
    protected BranchRouteBase(string t) : base(t) { }
}
/// <summary>Branch route.</summary>
public class BranchRouteAttribute : BranchRouteBase
{
    public BranchRouteAttribute(string t) : base(t) { }
}
public class LoopAAttribute : LoopBAttribute { public LoopAAttribute(string t) { } }
public class LoopBAttribute : LoopAAttribute { public LoopBAttribute(string t) { } }
"""
    body = """    [HttpGet]
    [BranchRoute("branch/{id}")]
    public IActionResult Branch(string id) => Ok();

    [HttpGet]
    [LoopA("loop")]
    public IActionResult Loop() => Ok();"""
    found = _entries({"a.cs": chain, "b.cs": _controller(body)})
    assert [(e["route"], e.get("routeAttribute")) for e in found["Branch"]] == [
        ("/library/api/books/branch/{id}", {"name": "BranchRoute", "description": "Branch route."})
    ]
    assert [(e["route"], e.get("routeAttribute")) for e in found["Loop"]] == [
        ("/library/api/books", None)
    ]


def _context(files: dict[str, str], crcs: dict[str, str], raw: dict[str, str]) -> PluginContext:
    contents = {p: s.encode() for p, s in files.items()}
    return PluginContext(
        files=[FileRow(path=p, crc=crcs[p]) for p in contents],
        contents=contents,
        raw=FakeRaw(raw),
        params={},
        force=False,
        branch="main",
    )


def test_modifier_la_classe_de_l_attribut_fait_relire_le_controleur() -> None:
    """Critère 8 : seul le fichier qui déclare l'attribut change ; à la collecte
    suivante, le contrôleur qui l'emploie est relu et perd ses adresses maison."""
    files = {"src/Web/CatalogRouteAttribute.cs": CATALOG, "src/Books/Books.cs": BOOKS}
    crcs = dict.fromkeys(files, "1")
    first = CSharpParser().run(_context(files, crcs, {}))
    raw = {w.path: w.content for w in first.writes}
    extend = next(p for p in raw if p.endswith("bookscontroller.extend.yaml"))
    assert "/library/api/books/copies/{bookId}" in raw[extend]
    # Rien ne change : rien n'est relu.
    again = CSharpParser().run(_context(files, crcs, raw))
    assert extend not in {w.path for w in again.writes}
    # La classe ne dérive plus de RouteAttribute : seul son fichier change.
    plain = CATALOG.replace(": Microsoft.AspNetCore.Mvc.RouteAttribute", ": Attribute").replace(
        " : base(template)", ""
    )
    changed = {**files, "src/Web/CatalogRouteAttribute.cs": plain}
    second = CSharpParser().run(
        _context(changed, {**crcs, "src/Web/CatalogRouteAttribute.cs": "2"}, raw)
    )
    written = {w.path: w.content for w in second.writes}
    assert extend in written
    methods = {m["name"]: m["entryPoint"] for m in load_schema(written[extend])["methods"]}
    assert methods["GetCopies"]["route"] == "/library/api/books"
    assert "routeAttribute" not in methods["GetCopies"]


def test_index_des_classes_d_attribut() -> None:
    """L'index transverse porte les classes d'attribut et les attributs employés ; une
    description changée fait aussi relire, un fichier sans rapport non."""
    other = _controller("    [HttpGet]\n    public IActionResult Ping() => Ok();")
    files = {"a.cs": CATALOG.encode(), "b.cs": BOOKS.encode(), "c.cs": other.encode()}
    crcs = dict.fromkeys(files, "1")
    first = _constants_index(None, files, crcs, False)
    assert first.attribute_classes["CatalogRouteAttribute"]["base"] == "RouteAttribute"
    index = load_schema(first.text)["files"]
    assert "CatalogRoute" in index["b.cs"]["attributes"]
    assert CONSTANTS_INDEX == "constants-csharp.yaml"
    assert _constants_index(first.text, files, crcs, False).stale == set()
    reworded = CATALOG.replace("listed in the public catalog", "listed in the staff catalog")
    again = _constants_index(
        first.text, {**files, "a.cs": reworded.encode()}, {**crcs, "a.cs": "2"}, False
    )
    assert again.stale == {"b.cs"}


def test_de_bout_en_bout_le_contrat_ecrit_par_la_collecte() -> None:
    """La chaîne réelle : `.extend.yaml` écrit par le parseur, contrat écrit par
    l'étape de la collecte, vue lisible servie à l'écran."""
    files = {"src/Web/CatalogRouteAttribute.cs": CATALOG, "src/Books/Books.cs": BOOKS}
    raw, written, _ = _collect(_raw(files))
    [contract] = [p for p in written if p.endswith("bookscontroller.code.openapi.yaml")]
    doc = load_schema(raw[contract])
    assert "x-ossie-collisions" not in doc
    operation = doc["paths"]["/library/api/books/copies/{bookId}"]["get"]
    assert operation["x-ossie-route-attribute"] == "CatalogRoute"
    assert operation["x-ossie-route-attribute-description"] == MARK["description"]
    view = readable_contract(doc, {})
    assert [o["route_attribute"]["name"] for o in view["operations"]] == ["CatalogRoute"] * 2
