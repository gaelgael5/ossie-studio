"""Contrat OpenAPI reconstruit depuis du code Python (ticket 4adb0ec3) : provenance des
paramètres, réponses, autorisation et tags des routes FastAPI et Flask, au format commun
des points d'entrée, puis le contrat écrit par le générateur commun (inchangé)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.models import GitSpace
from ossie_studio.parsers.application import module_key
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.openapi import load_document
from ossie_studio.parsers.py_entrypoints import Scope, constant, lit
from ossie_studio.parsers.py_http import status_of
from ossie_studio.parsers.python import (
    CONSTANTS_INDEX,
    FUNCTIONS_INDEX,
    _constants_index,
    _functions_index,
    file_functions,
)
from ossie_studio.parsers.source_constants import Constants
from ossie_studio.sources.code_contracts import _http_points, build_contract
from ossie_studio.sources.collect import SourceCollector
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _raw
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_contract_from_code import _oas_errors
from tests.test_py_cartography import _collect

COMMANDES = '''from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, Query, Security, UploadFile, status
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/commandes", tags=["commandes"])


@router.get("/{id}", response_model=Commande)
async def lire(id: UUID, detail: bool = False):
    """Lit une commande."""


@router.post("", status_code=201)
def creer(c: NouvelleCommande, db: Session = Depends(get_db)) -> Commande: ...


@router.get("", responses={404: {"model": Erreur}})
def lister(
    statut: Annotated[str | None, Query(alias="etat")] = None,
    trace_id: str = Header(None),
    page: int = Query(...),
    tri: Statut = Statut.DATE,
) -> list[Commande]: ...


@router.put("/{id}", tags=["ecriture"])
def modifier(id: UUID, user: User = Security(oauth2, scopes=["commandes:ecrire"])) -> JSONResponse:
    ...


@router.delete(
    "/{id}", dependencies=[Depends(require_admin)], status_code=status.HTTP_204_NO_CONTENT
)
def supprimer(id: UUID): ...


@router.post("/{id}/pieces")
def joindre(id: UUID, fichier: UploadFile, legende: Annotated[str, Form()]): ...


@router.post("/connexion")
def connexion(login: str = Form(...), mdp: str = Form(...)): ...


@celery.task
def relancer(commande_id: str): ...
'''

STATUTS = """from enum import Enum


class Statut(str, Enum):
    DATE = "date"
    MONTANT = "montant"
"""

STOCKS = """from flask import Blueprint, Flask
from flask_security import login_required, roles_accepted, roles_required

from app.roles import Roles
from app.securite import INCONNU, ROLE_ADMIN

app = Flask(__name__)
bp = Blueprint("stocks", __name__, url_prefix="/stocks")


@bp.route("/<int:id>", methods=["GET", "PUT"])
@roles_accepted("admin", "magasin")
def stock(id):
    ...


@bp.post("/<uuid:ref>/inventaire")
@roles_required(ROLE_ADMIN, Roles.MAGASIN)
def inventaire(ref, force=False):
    ...


@bp.delete("/<path:chemin>")
@roles_required(INCONNU)
def purger(chemin: str):
    ...


@bp.get("/<chemin>/historique")
@login_required
def historique(chemin):
    ...


@app.get("/sante")
def sante():
    ...
"""

SECURITE = 'ROLE_ADMIN = "admin"\n'
ROLES = 'from enum import Enum\n\n\nclass Roles(str, Enum):\n    MAGASIN = "magasin"\n'

FILES = {
    "app/commandes.py": COMMANDES,
    "app/statuts.py": STATUTS,
    "app/stocks.py": STOCKS,
    "app/securite.py": SECURITE,
    "app/roles.py": ROLES,
}


def _indexes(
    files: dict[str, str], previous: tuple[str | None, str | None] = (None, None)
) -> tuple[str, str]:
    """(index des constantes, index des fonctions) d'une source."""
    contents = {path: text.encode() for path, text in files.items()}
    crcs = {path: str(len(text)) + text[-40:] for path, text in files.items()}
    run = _constants_index(previous[0], contents, crcs, False)
    functions = _functions_index(
        previous[1], contents, crcs, False, table=run.table, stale=run.stale
    )
    return run.text, functions


def _functions(files: dict[str, str] = FILES) -> dict[str, list[dict[str, Any]]]:
    """Fichier → fonctions de l'index."""
    _, text = _indexes(files)
    return {path: entry["functions"] for path, entry in load_schema(text)["files"].items()}


def _by_name(functions: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for function in functions:
        out.setdefault(function["name"], []).append(function)
    return out


def _params(function: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in function.get("parameters", [])}


def _contract(path: str, functions: list[dict[str, Any]]) -> dict[str, Any]:
    return build_contract(list(_http_points(functions)), {}, title=path, module=None, file=path)


# --- FastAPI -----------------------------------------------------------------------------


def test_fastapi_provenance_reponses_et_tags() -> None:
    functions = _by_name(_functions()["app/commandes.py"])
    # 1. Chemin préfixé, `id` de chemin obligatoire en uuid, `detail` de requête
    # facultatif, 200 `Commande` (response_model), tag du routeur.
    [lire] = functions["lire"]
    assert lire["entryPoint"] == {
        "kind": "http",
        "verb": "GET",
        "route": "/commandes/{id}",
        "tags": ["commandes"],
        "responses": [
            {"status": 200, "type": "Commande", "schema": {"x-unresolved-type": "Commande"}}
        ],
    }
    params = _params(lire)
    assert params["id"] == {
        "name": "id",
        "type": "UUID",
        "schema": {"type": "string", "format": "uuid"},
        "in": "path",
        "required": True,
    }
    assert params["detail"] == {
        "name": "detail",
        "type": "bool",
        "schema": {"type": "boolean"},
        "in": "query",
        "optional": True,
    }
    # 2. Modèle → corps obligatoire ; 201 avec le type de retour ; `Depends(get_db)`
    # n'est pas un paramètre HTTP.
    [creer] = functions["creer"]
    params = _params(creer)
    assert (params["c"]["in"], params["c"]["required"]) == ("body", True)
    assert params["db"]["in"] == "none"
    assert creer["entryPoint"]["responses"] == [
        {"status": 201, "type": "Commande", "schema": {"x-unresolved-type": "Commande"}}
    ]
    # 3. `Annotated[…, Query(alias=…)] = None` → requête `etat`, facultative ; Header
    # sans alias : `_` → `-` ; `Query(...)` obligatoire malgré la valeur par défaut
    # Python ; une énumération de la source est un type simple → requête.
    [lister] = functions["lister"]
    params = _params(lister)
    assert params["statut"] == {
        "name": "statut",
        "type": "str | None",
        "schema": {"type": "string"},
        "in": "query",
        "httpName": "etat",
        "optional": True,
    }
    assert (params["trace_id"]["in"], params["trace_id"]["httpName"]) == ("header", "trace-id")
    assert (params["page"]["required"], "optional" in params["page"]) == (True, False)
    assert (params["tri"]["in"], params["tri"].get("optional")) == ("query", True)
    assert lister["entryPoint"]["responses"][1] == {
        "status": 404,
        "type": "Erreur",
        "schema": {"x-unresolved-type": "Erreur"},
    }
    # Une classe `…Response` en retour n'a pas de schéma ; tags du routeur puis du
    # décorateur.
    [modifier] = functions["modifier"]
    assert modifier["entryPoint"]["responses"] == [{"status": 200}]
    assert modifier["entryPoint"]["tags"] == ["commandes", "ecriture"]
    # Fichier envoyé : formulaire (multipart, par défaut) ; champs seuls : encodés en URL.
    [joindre] = functions["joindre"]
    params = _params(joindre)
    assert params["fichier"]["schema"] == {"type": "string", "format": "binary"}
    assert (params["fichier"]["in"], params["legende"]["in"]) == ("form", "form")
    assert "consumes" not in joindre["entryPoint"]
    [connexion] = functions["connexion"]
    assert connexion["entryPoint"]["consumes"] == ["application/x-www-form-urlencoded"]
    # 11. Celery : une tâche, jamais une opération.
    assert functions["relancer"][0]["entryPoint"] == {"kind": "task"}


def test_fastapi_autorisation() -> None:
    functions = _by_name(_functions()["app/commandes.py"])
    # 4. `Security(…, scopes=[…])` : les scopes sont les rôles ; `user` n'est pas HTTP.
    [modifier] = functions["modifier"]
    assert modifier["entryPoint"]["authorization"] == {
        "requires": [{"roles": ["commandes:ecrire"]}]
    }
    assert _params(modifier)["user"]["in"] == "none"
    # 5. `dependencies=[Depends(require_admin)]` (décision de Gael du 14/12/2026) : une
    # dépendance non interprétée, son nom tel qu'écrit ; l'autorisation reste inconnue
    # (ni « exigée » ni « anonyme ») : `Depends(get_db)` s'écrit pareil.
    [supprimer] = functions["supprimer"]
    assert "authorization" not in supprimer["entryPoint"]
    assert supprimer["entryPoint"]["dependencies"] == ["require_admin"]
    assert supprimer["entryPoint"]["responses"] == [{"status": 204}]
    [creer] = functions["creer"]
    assert "authorization" not in creer["entryPoint"]
    assert creer["entryPoint"]["dependencies"] == ["get_db"]
    # 6. Ni dépendance ni décorateur d'autorisation : autorisation inconnue.
    assert "authorization" not in functions["lire"][0]["entryPoint"]
    assert "dependencies" not in functions["lire"][0]["entryPoint"]

    doc = _contract("app/commandes.py", _functions()["app/commandes.py"])
    paths = doc["paths"]
    assert paths["/commandes/{id}"]["put"]["security"] == [{"default": ["commandes:ecrire"]}]
    assert "x-ossie-dependencies" not in paths["/commandes/{id}"]["put"]
    delete = paths["/commandes/{id}"]["delete"]
    assert "security" not in delete  # 5 : inconnue, jamais « anonyme »
    assert "x-ossie-authorization-unresolved" not in delete
    assert delete["x-ossie-dependencies"] == ["require_admin"]
    assert paths["/commandes"]["post"]["x-ossie-dependencies"] == ["get_db"]
    assert "security" not in paths["/commandes/{id}"]["get"]  # 6
    assert "x-ossie-dependencies" not in paths["/commandes/{id}"]["get"]


def test_fastapi_dependances_non_interpretees() -> None:
    """Routeur, décorateur, paramètre (valeur par défaut ou `Annotated`), classe
    (`Depends()`) : chaque `Depends` donne son nom, dans l'ordre, une fois ; un
    `Security(dep)` sans scope reste une exigence d'autorisation non lue."""
    source = b"""from typing import Annotated
from fastapi import APIRouter, Depends, Security
router = APIRouter(prefix="/v", dependencies=[Depends(verifier_cle)])

@router.get("/a", dependencies=[Depends(journal), Depends(verifier_cle)])
def a(
    db: Annotated[Session, Depends(get_db)],
    page: Pagination = Depends(),
    u: User = Security(utilisateur_courant),
    q: str = "",
): ...
"""
    [a] = file_functions("app/v.py", source)
    entry = a["entryPoint"]
    assert entry["dependencies"] == ["verifier_cle", "journal", "get_db", "Pagination"]
    assert entry["authorization"] == {"requires": [{"unresolved": ["utilisateur_courant"]}]}
    params = _params(a)
    assert [params[n]["in"] for n in ("db", "page", "u", "q")] == ["none", "none", "none", "query"]
    doc = _contract("app/v.py", [a])
    operation = doc["paths"]["/v/a"]["get"]
    assert operation["x-ossie-dependencies"] == ["verifier_cle", "journal", "get_db", "Pagination"]
    assert operation["x-ossie-authorization-unresolved"] == ["utilisateur_courant"]
    assert [p["name"] for p in operation["parameters"]] == ["q"]
    assert _oas_errors(doc) == []


def test_fastapi_contrat_reconstruit() -> None:
    functions = _functions()["app/commandes.py"]
    doc = _contract("app/commandes.py", functions)
    paths = doc["paths"]
    lire = paths["/commandes/{id}"]["get"]
    assert lire["tags"] == ["commandes"]
    assert lire["parameters"] == [
        {
            "name": "id",
            "in": "path",
            "schema": {"type": "string", "format": "uuid"},
            "required": True,
        },
        {"name": "detail", "in": "query", "schema": {"type": "boolean"}},
    ]
    assert set(lire["responses"]) == {"200"}
    creer = paths["/commandes"]["post"]
    assert creer["requestBody"]["required"] is True
    assert set(creer["responses"]) == {"201"}
    assert "parameters" not in creer  # 2 : `db` absent du contrat
    lister = paths["/commandes"]["get"]
    assert [(p["name"], p["in"]) for p in lister["parameters"]] == [
        ("etat", "query"),
        ("trace-id", "header"),
        ("page", "query"),
        ("tri", "query"),
    ]
    assert set(lister["responses"]) == {"200", "404"}
    form = paths["/commandes/connexion"]["post"]["requestBody"]["content"]
    assert list(form) == ["application/x-www-form-urlencoded"]
    pieces = paths["/commandes/{id}/pieces"]["post"]["requestBody"]["content"]
    assert pieces["multipart/form-data"]["schema"]["properties"]["fichier"] == {
        "type": "string",
        "format": "binary",
    }
    # 11. La tâche Celery n'est pas une opération.
    assert all(op["x-ossie-function"] != "relancer" for p in paths.values() for op in p.values())
    # 10. Valide OpenAPI 3.1.
    assert _oas_errors(doc) == []


# --- Flask -------------------------------------------------------------------------------


def test_flask_convertisseurs_roles_et_tag() -> None:
    functions = _by_name(_functions()["app/stocks.py"])
    # 7. Un point d'entrée par verbe, `id` entier, admin **ou** magasin, tag du Blueprint.
    assert [f["entryPoint"] for f in functions["stock"]] == [
        {
            "kind": "http",
            "verb": verb,
            "route": "/stocks/{id}",
            "tags": ["stocks"],
            "authorization": {"requires": [{"roles": ["admin", "magasin"]}]},
        }
        for verb in ("GET", "PUT")
    ]
    assert _params(functions["stock"][0])["id"] == {
        "name": "id",
        "in": "path",
        "required": True,
        "schema": {"type": "integer"},
    }
    # 9. Constantes d'autres modules de la source (texte et membre d'énumération) :
    # admin **et** magasin ; `<uuid:ref>` → uuid ; `force` ne vient pas de la requête.
    [inventaire] = functions["inventaire"]
    assert inventaire["entryPoint"]["authorization"] == {
        "requires": [{"roles": ["admin"]}, {"roles": ["magasin"]}]
    }
    params = _params(inventaire)
    assert params["ref"]["schema"] == {"type": "string", "format": "uuid"}
    assert params["force"] == {"name": "force", "in": "none", "optional": True}
    # 9. Constante introuvable : texte gardé, non résolu.
    [purger] = functions["purger"]
    assert purger["entryPoint"]["authorization"] == {"requires": [{"unresolved": ["INCONNU"]}]}
    assert _params(purger)["chemin"]["schema"] == {"type": "string"}  # `<path:…>`
    # `@login_required` : authentification exigée, sans rôle.
    assert functions["historique"][0]["entryPoint"]["authorization"] == {"requires": [{}]}
    # 8. Sans annotation de retour ni réponse déclarée : 200 sans schéma ; pas de tag
    # hors Blueprint.
    [sante] = functions["sante"]
    assert sante["entryPoint"] == {"kind": "http", "verb": "GET", "route": "/sante"}
    doc = _contract("app/stocks.py", _functions()["app/stocks.py"])
    assert doc["paths"]["/sante"]["get"]["responses"] == {"200": {"description": "OK"}}
    stock = doc["paths"]["/stocks/{id}"]
    assert set(stock) == {"get", "put"}
    assert stock["get"]["security"] == [{"default": ["admin"]}, {"default": ["magasin"]}]
    assert doc["paths"]["/stocks/{ref}/inventaire"]["post"]["security"] == [
        {"default": ["admin", "magasin"]}
    ]
    assert _oas_errors(doc) == []


# --- Constantes et relecture ---------------------------------------------------------------


def test_une_constante_modifiee_fait_relire_les_fichiers_qui_la_nomment() -> None:
    constants, functions = _indexes(FILES)
    # Sans changement : les deux index sont repris tels quels.
    assert _indexes(FILES, (constants, functions)) == (constants, functions)
    changed = {**FILES, "app/securite.py": 'ROLE_ADMIN = "administrateur"\n'}
    _, after = _indexes(changed, (constants, functions))
    stocks = _by_name(load_schema(after)["files"]["app/stocks.py"]["functions"])
    assert stocks["inventaire"][0]["entryPoint"]["authorization"]["requires"][0] == {
        "roles": ["administrateur"]
    }
    # Une constante de même nom dans deux modules, de valeurs différentes : non résolue
    # (on ne devine pas), sauf depuis son propre module.
    table = Constants({"a.ROLE": "x", "b.ROLE": "y"})
    assert Scope(table, "c").text(constant("ROLE")) is None
    assert Scope(table, "a").text(constant("ROLE")) == "x"
    assert Scope(table).text(constant("b.ROLE")) == "y"


def test_codes_de_statut() -> None:
    scope = Scope(Constants({"app.CREE": 201}), "app")
    assert status_of(constant("status.HTTP_201_CREATED"), scope) == 201
    assert status_of(constant("HTTPStatus.NO_CONTENT"), scope) == 204
    assert status_of(constant("http.HTTPStatus.ACCEPTED"), scope) == 202
    assert status_of(constant("CREE"), scope) == 201
    assert status_of(lit("404"), scope) == 404
    assert status_of(constant("AUTRE"), scope) is None


def test_route_non_lue_garde_la_provenance_sure() -> None:
    """Route inconnue : un paramètre simple sans marqueur n'a pas de provenance (chemin
    ou requête ?), un modèle reste un corps, un marqueur reste lu."""
    source = b"""from fastapi import APIRouter, Query
router = APIRouter(prefix=PREFIXE)

@router.post("/{id}")
def creer(id: int, c: Commande, q: str = Query(None)): ...
"""
    [creer] = file_functions("app/x.py", source)
    params = _params(creer)
    assert "in" not in params["id"]
    assert (params["c"]["in"], params["q"]["in"]) == ("body", "query")


# --- Collecte de bout en bout --------------------------------------------------------------

API = "services/api/pyproject.toml"
CONTRACT = "file~services~api~src~boutique~commandes.py.code.openapi.yaml"
STOCKS_CONTRACT = "file~services~api~src~boutique~stocks.py.code.openapi.yaml"


def _repo() -> dict[str, str]:
    base = "services/api/src/boutique"
    return {
        API: '[project]\nname = "boutique"\ndependencies = ["fastapi", "flask"]\n',
        f"{base}/commandes.py": COMMANDES,
        f"{base}/statuts.py": STATUTS,
        f"{base}/stocks.py": STOCKS.replace("app.", "boutique."),
        f"{base}/securite.py": SECURITE,
        f"{base}/roles.py": ROLES,
        f"{base}/modeles.py": (
            "from pydantic import BaseModel\n\n\n"
            "class Commande(BaseModel):\n    ref: str\n\n\n"
            "class NouvelleCommande(BaseModel):\n    total: float\n\n\n"
            "class Erreur(BaseModel):\n    message: str\n"
        ),
    }


async def test_collecte_ecrit_le_contrat_des_routes_python(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", _repo())
    report = await _collect(collector, space, url)
    assert report.errors == []
    raw = _raw(tmp_path, space)
    assert (raw / CONSTANTS_INDEX).is_file() and (raw / FUNCTIONS_INDEX).is_file()
    text = (raw / CONTRACT).read_text("utf-8")
    doc = load_document(text.encode("utf-8"))  # 10 : se charge
    assert _oas_errors(doc) == []  # 10 : valide OpenAPI 3.1
    assert doc["info"]["x-ossie-module"] == f"{module_key(API)}.schema.yaml"
    # Le socle relie les types de l'index des fonctions comme ceux d'une méthode (ticket
    # b4c35929) : le modèle est recopié dans le contrat. Le `.extend.yaml` du module porte
    # la même copie reliée.
    lire = doc["paths"]["/commandes/{id}"]["get"]
    assert lire["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Commande"
    }
    assert doc["components"]["schemas"]["Commande"]["properties"]["ref"]["type"] == "string"
    module = load_schema((raw / f"{module_key(API)}.extend.yaml").read_text("utf-8"))
    [placed] = [f for f in module["functions"] if f["name"] == "lire"]
    assert placed["entryPoint"]["responses"][0]["schema"] == {
        "$ref": "services-api-src-boutique-modeles-commande.schema.yaml"
    }
    # Dépendance non interprétée : écrite dans le `.extend.yaml` (format validé) et dans
    # le contrat, sans exigence d'autorisation.
    [supprimer] = [f for f in module["functions"] if f["name"] == "supprimer"]
    assert supprimer["entryPoint"]["dependencies"] == ["require_admin"]
    delete = doc["paths"]["/commandes/{id}"]["delete"]
    assert (delete["x-ossie-dependencies"], "security" in delete) == (["require_admin"], False)
    assert _oas_errors(load_document((raw / STOCKS_CONTRACT).read_bytes())) == []
    # 10. Deux collectes identiques : mêmes octets, rien de réécrit.
    again = await _collect(collector, space, url)
    assert (again.added, again.modified, again.deleted) == (0, 0, 0)
    assert (raw / CONTRACT).read_text("utf-8") == text
    # Une constante change dans un autre fichier : le contrat qui la nomme suit.
    (work / "services/api/src/boutique/securite.py").write_text('ROLE_ADMIN = "chef"\n')
    _push(work)
    await _collect(collector, space, url)
    stocks = load_document((raw / STOCKS_CONTRACT).read_bytes())
    assert stocks["paths"]["/stocks/{ref}/inventaire"]["post"]["security"] == [
        {"default": ["chef", "magasin"]}
    ]
