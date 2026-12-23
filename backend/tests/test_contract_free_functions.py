"""Contrat OpenAPI reconstruit : les modèles des fonctions libres (routes Python, minimal
API C#) sont reliés comme ceux des méthodes de classe (ticket b4c35929). Le socle relie
les types de l'index `functions-<parseur>.yaml`, chaque fichier dans son contexte
(espace de noms, imports, projet), et le générateur des contrats les lit là. Les
numéros renvoient aux critères d'acceptation du ticket."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.models import GitSpace
from ossie_studio.parsers.application import dump_functions, extend_file, module_key
from ossie_studio.parsers.base import OutputAction
from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.parsers.csharp import file_context
from ossie_studio.parsers.openapi import load_document
from ossie_studio.sources.code_contracts import code_contract_file, file_contract_key
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.schema_resolve import ProjectMap, resolve_source_schemas
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _raw
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_contract_from_code import _oas_errors
from tests.test_openapi_repo import _collect
from tests.test_py_cartography import _collect as _collect_python

# --- Le socle relie l'index des fonctions ---------------------------------------------------


def _schema(key: str, title: str, namespace: str, language: str = "csharp") -> str:
    return dump_schema(
        {
            "$id": f"{key}.schema.yaml",
            "title": title,
            "x-language": language,
            "x-kind": "class",
            "x-namespace": namespace,
            "type": "object",
        }
    )


def _route(file: str, type_name: str) -> dict[str, Any]:
    return {
        "name": "creer",
        "visibility": "public",
        "entryPoint": {"kind": "http", "verb": "POST", "route": "/commandes"},
        "source": {"file": file, "line": 3},
        "parameters": [
            {
                "name": "c",
                "type": type_name,
                "schema": {"x-unresolved-type": type_name},
                "in": "body",
                "required": True,
            }
        ],
    }


def _index(language: str, file: str, type_name: str, **context: Any) -> str:
    entry = {"checksum": "1", "functions": [_route(file, type_name)], **context}
    return dump_schema({"language": language, "version": "x", "files": {file: entry}})


def _resolved(raw: dict[str, str], index_path: str) -> dict[str, Any]:
    actions, _ = resolve_source_schemas(raw, [], [], projects=ProjectMap())
    out = {a.path: a.content for a in actions}
    data = load_schema(out.get(index_path, raw[index_path]))
    [entry] = data["files"].values()
    return dict(entry["functions"][0]["parameters"][0]["schema"])


def test_csharp_homonymes_departages_par_les_using_du_fichier() -> None:
    """6. Deux `Commande` : la minimal API cite celle de l'espace de noms qu'elle importe."""
    raw = {
        "acme-ventes-commande.schema.yaml": _schema(
            "acme-ventes-commande", "Commande", "Acme.Ventes"
        ),
        "acme-stocks-commande.schema.yaml": _schema(
            "acme-stocks-commande", "Commande", "Acme.Stocks"
        ),
        "functions-csharp.yaml": _index(
            "csharp", "src/Api/Program.cs", "Commande", usings=["Acme.Stocks"]
        ),
    }
    assert _resolved(raw, "functions-csharp.yaml") == {"$ref": "acme-stocks-commande.schema.yaml"}
    # Sans import qui départage, on ne devine pas.
    raw["functions-csharp.yaml"] = _index("csharp", "src/Api/Program.cs", "Commande")
    assert _resolved(raw, "functions-csharp.yaml") == {"x-unresolved-type": "Commande"}


def test_python_homonyme_du_meme_module_l_emporte() -> None:
    """6. Une route et un modèle du même module : ce modèle, pas l'homonyme d'ailleurs."""
    raw = {
        "app-commandes-commande.schema.yaml": _schema(
            "app-commandes-commande", "Commande", "app.commandes", "python"
        ),
        "app-autre-commande.schema.yaml": _schema(
            "app-autre-commande", "Commande", "app.autre", "python"
        ),
        "functions-python.yaml": _index(
            "python", "app/commandes.py", "Commande", namespace="app.commandes"
        ),
    }
    assert _resolved(raw, "functions-python.yaml") == {"$ref": "app-commandes-commande.schema.yaml"}


def test_type_introuvable_reste_nomme() -> None:
    """5. Un type absent de la source garde son nom, comme pour une méthode de classe."""
    raw = {"functions-python.yaml": _index("python", "app/r.py", "Inconnu", namespace="app.r")}
    actions, resolved = resolve_source_schemas(raw, [], [], projects=ProjectMap())
    assert (actions, resolved) == ([], 0)


def test_copie_du_module_reliee_dans_le_contexte_de_son_fichier() -> None:
    """La copie rangée dans le `.extend.yaml` du module vise la même cible que l'index."""
    module = module_key("src/Api/Api.csproj")
    function = _route("src/Api/Program.cs", "Commande")
    raw = {
        "acme-ventes-commande.schema.yaml": _schema(
            "acme-ventes-commande", "Commande", "Acme.Ventes"
        ),
        "acme-stocks-commande.schema.yaml": _schema(
            "acme-stocks-commande", "Commande", "Acme.Stocks"
        ),
        "functions-csharp.yaml": _index(
            "csharp", "src/Api/Program.cs", "Commande", usings=["Acme.Ventes"]
        ),
    }
    writes = [
        OutputAction(path=extend_file(module), content=dump_functions({"functions": [function]}))
    ]
    actions, _ = resolve_source_schemas(raw, writes, [], projects=ProjectMap())
    copy = load_schema(next(a.content for a in actions if a.path == extend_file(module)))
    assert copy["functions"][0]["parameters"][0]["schema"] == {
        "$ref": "acme-ventes-commande.schema.yaml"
    }


def test_contexte_csharp_du_fichier() -> None:
    """Le parseur C# note l'espace de noms (s'il est seul) et les `using` du fichier."""
    source = b"using Acme.Ventes;\nnamespace Acme.Api;\nusing Acme.Stocks;\nclass A {}\n"
    assert file_context(source) == {
        "namespace": "Acme.Api",
        "usings": ["Acme.Ventes", "Acme.Stocks"],
    }
    assert file_context(b"namespace A { }\nnamespace B { }\n") == {}


# --- Collecte de bout en bout ---------------------------------------------------------------


def _contract(raw: Path, origin: str) -> dict[str, Any]:
    text = (raw / code_contract_file(file_contract_key(origin))).read_text("utf-8")
    document = load_document(text.encode("utf-8"))  # 9 : se charge
    assert _oas_errors(document) == []  # 9 : valide OpenAPI 3.1
    return document


def _body(operation: dict[str, Any]) -> Any:
    return operation["requestBody"]["content"]["application/json"]["schema"]


ROUTES_PY = """from fastapi import APIRouter

router = APIRouter(prefix="/commandes")


@router.get("/{id}", response_model=Commande)
def lire(id: int): ...


@router.post("")
def creer(c: NouvelleCommande) -> Commande: ...
"""
MODELES_PY = """from pydantic import BaseModel


class Commande(BaseModel):
    ref: str


class NouvelleCommande(BaseModel):
    total: float
"""


async def test_routes_python_hors_module_reliees(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """1, 2, 4, 8. Source Python sans `pyproject.toml` : réponse et corps reliés, schémas
    recopiés ; deux collectes identiques ne réécrivent rien ; un champ qui change suit."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(
        tmp_path, "src", {"app/routes.py": ROUTES_PY, "app/modeles.py": MODELES_PY}
    )
    report = await _collect_python(collector, space, url)
    assert report.errors == []
    raw = _raw(tmp_path, space)
    doc = _contract(raw, "app/routes.py")
    lire = doc["paths"]["/commandes/{id}"]["get"]
    assert lire["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Commande"
    }
    assert _body(doc["paths"]["/commandes"]["post"]) == {
        "$ref": "#/components/schemas/NouvelleCommande"
    }
    schemas = doc["components"]["schemas"]
    assert set(schemas) == {"Commande", "NouvelleCommande"}
    assert "x-unresolved-type" not in str(doc)

    text = (raw / code_contract_file(file_contract_key("app/routes.py"))).read_text("utf-8")
    again = await _collect_python(collector, space, url)
    assert (again.added, again.modified, again.deleted) == (0, 0, 0)
    assert (raw / code_contract_file(file_contract_key("app/routes.py"))).read_text("utf-8") == text

    (work / "app/modeles.py").write_text(MODELES_PY.replace("ref: str", "ref: int"))
    _push(work)
    await _collect_python(collector, space, url)
    changed = _contract(raw, "app/routes.py")["components"]["schemas"]["Commande"]
    assert changed["properties"]["ref"]["type"] == "integer"


PROGRAM_CS = """using Acme.Boutique.Modeles;

var app = WebApplication.Create(args);
app.MapPost("/commandes", (NouvelleCommande c) => Results.Ok(c));
"""
MODELES_CS = """namespace Acme.Boutique.Modeles;
public class NouvelleCommande { public string Client { get; set; } }
"""


async def test_minimal_api_csharp_reliee(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """3. `app.MapPost` dont le corps est déclaré dans un autre fichier du projet."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _work = _make_bare_with(
        tmp_path,
        "src",
        {
            "src/Api/Api.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
            "src/Api/Program.cs": PROGRAM_CS,
            "src/Api/Modeles.cs": MODELES_CS,
        },
    )
    report = await _collect(collector, space, url)
    assert report.errors == []
    raw = _raw(tmp_path, space)
    doc = _contract(raw, "src/Api/Program.cs")
    assert _body(doc["paths"]["/commandes"]["post"]) == {
        "$ref": "#/components/schemas/NouvelleCommande"
    }
    properties = doc["components"]["schemas"]["NouvelleCommande"]["properties"]
    assert "Client" in properties
