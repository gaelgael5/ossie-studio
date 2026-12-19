"""Format d'import « GraphQL » : l'appel (ticket 28032759, epic « Imports par API »).

Gael : « Une fois qu'on a fait ça on implémente également pour faire un appel GraphQL. »
Reprend le format « API REST » (`rest`, `rest_request`) : même appel par urban-http,
toujours **depuis le serveur**, mêmes secrets (`rest.SECRET_AUTH`), mêmes refus (délai,
hôte injoignable, réponse trop lourde ou non JSON), même masquage du secret.

- **L'appel** : un `POST` vers l'adresse du point d'accès, corps
  `{"query": …, "variables": …}` en JSON (`to_rest`) ; urban-http le porte tel quel
  (c'est la forme qu'il construit lui-même pour une requête GraphQL Postman), sans
  évolution du paquet ;
- **Le contrat** : un contrat d'import GraphQL (SDL ou introspection), lu par
  l'analyseur des contrats GraphQL (`parsers/graphql.py`) : ses champs racine de `Query`
  préremplissent la requête (`contract_fields`) ; son schéma valide la requête et ses
  variables **avant l'appel** (`check_request`), avec le validateur de `graphql-core` ;
- **La réponse** : un objet JSON avec `data` et/ou `errors`. Des `errors` : refus nommé
  qui les liste, **rien n'est importé**, même si `data` est partiellement rempli. Sinon,
  le contenu de `data` passe dans l'aperçu, l'essai et l'import (`content_of`) ; avec un
  chemin des éléments (ticket 1d19915c, `pays.nodes`, lu dans `data`), le tableau qu'il
  désigne, un enregistrement par élément (`api_pages`) ;
- **Une page à la fois** : `fetch_page` fait un appel et rend la réponse (statut,
  `data` brute). La pagination (ticket 1d19915c, mode « connexion Relay ») est la boucle
  commune à REST et GraphQL (`api_pages`) : elle appelle `fetch_page` page après page, le
  curseur (`pageInfo.endCursor`) passé en variable.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import graphql
from graphql.execution.values import get_variable_values
from urban_http import AuthSpec, ExecuteResult, HttpRequestModel

from ossie_studio.contrats.format import FORMAT_GRAPHQL, Contract
from ossie_studio.imports import rest
from ossie_studio.imports.api_send import execute
from ossie_studio.imports.graphql_request import GraphQLRequest, operation_of, parse_document
from ossie_studio.imports.rest import Exchange, Page, RestError, RestResponse
from ossie_studio.imports.rest_request import RestRequest
from ossie_studio.parsers import graphql as contracts
from ossie_studio.parsers.base import ParserError

# Erreurs gardées dans un refus, et longueur gardée de chacune.
MAX_ERRORS = 20
MAX_MESSAGE = 500


# --- La requête HTTP -------------------------------------------------------------------------


def _has(headers: list[tuple[str, str]], name: str) -> bool:
    return any(n.lower() == name.lower() for n, _ in headers)


def to_rest(request: GraphQLRequest) -> RestRequest:
    """La requête GraphQL en requête d'« API REST » : `POST`, corps JSON
    `{"query": …, "variables": …}` (`Content-Type: application/json` ajouté par
    `rest.to_model`), réponse JSON attendue."""
    headers = list(request.headers)
    if not _has(headers, "Accept"):
        headers.append(("Accept", "application/json"))
    return RestRequest(
        method="POST",
        path=request.path,
        url=request.url,
        headers=tuple(headers),
        body={"query": request.query, "variables": request.variables},
        timeout_ms=request.timeout_ms,
    )


# --- La réponse ------------------------------------------------------------------------------


def _clip(text: str) -> str:
    return text if len(text) <= MAX_MESSAGE else f"{text[:MAX_MESSAGE]}…"


def _response_error(item: Any) -> dict[str, Any]:
    """Une erreur de la réponse : son message, le chemin du champ en cause (`pays.0.nom`)
    et sa place dans la requête."""
    if not isinstance(item, dict):
        return {"message": _clip(str(item)), "path": "", "line": None, "column": None}
    path = item.get("path")
    locations = item.get("locations")
    where = locations[0] if isinstance(locations, list) and locations else {}
    where = where if isinstance(where, dict) else {}
    return {
        "message": _clip(str(item.get("message") or "")),
        "path": ".".join(str(p) for p in path) if isinstance(path, list) else "",
        "line": where.get("line") if isinstance(where.get("line"), int) else None,
        "column": where.get("column") if isinstance(where.get("column"), int) else None,
    }


def _shown(items: list[dict[str, Any]]) -> str:
    """Les erreurs en une ligne : `[pays.0.nom] message`, `[2:5] message`."""
    out: list[str] = []
    for item in items:
        if item.get("path"):
            where = f"[{item['path']}] "
        elif item.get("line") is not None:
            where = f"[{item['line']}:{item['column']}] "
        else:
            where = ""
        out.append(f"{where}{item['message']}")
    return " ; ".join(out)


def _errors_refusal(errors: list[Any], sent: Exchange) -> RestError:
    items = [_response_error(e) for e in errors[:MAX_ERRORS]]
    return RestError(
        "import_graphql_errors",
        http_status=sent.response.status,
        count=len(errors),
        detail=_shown(items),
        errors=items,
    )


# Une réponse GraphQL sans `errors` : l'appel (statut, durée) et `data` telle que l'API
# l'a rendue (secret masqué ; `raw` non masquée, pour trouver la page suivante).
GraphQLPage = Page


def fetch_page(
    request: GraphQLRequest,
    auth: AuthSpec | None,
    *,
    run: Callable[[HttpRequestModel], ExecuteResult] = execute,
) -> GraphQLPage:
    """Fait **un** appel (urban-http, `run` remplaçable dans les tests) et rend sa
    réponse. RestError : ceux de l'appel REST (délai, hôte injoignable, statut hors 2xx,
    réponse trop lourde ou non JSON), « import_graphql_errors » (la réponse porte des
    `errors`, même avec un statut hors 2xx ou un `data` partiel), « import_graphql_not_graphql »
    (un JSON sans `data` ni `errors`)."""
    sent = rest.send(to_rest(request), auth, run=run)
    if not sent.ok:
        # Un serveur GraphQL peut répondre 4xx avec ses `errors` : on les montre.
        try:
            payload = rest.decode(sent)
        except RestError:
            raise rest.status_error(sent) from None
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if isinstance(errors, list) and errors:
            raise _errors_refusal(errors, sent)
        raise rest.status_error(sent)
    raw = rest.read_json(sent)
    payload = rest.scrub(raw, sent.forms)
    if not isinstance(payload, dict) or ("data" not in payload and "errors" not in payload):
        raise RestError(
            "import_graphql_not_graphql",
            http_status=sent.response.status,
            content_type=sent.content_type,
            excerpt=sent.excerpt(),
        )
    errors = payload.get("errors")
    if errors:
        raise _errors_refusal(errors if isinstance(errors, list) else [errors], sent)
    return GraphQLPage(sent, payload.get("data"), raw.get("data"))


def content_of(data: Any) -> Any:
    """Ce que l'aperçu reçoit du contenu de `data`, **sans chemin des éléments** (avec un
    chemin, le tableau qu'il désigne dans `data` prend le pas : `api_pages`). Une requête
    qui lit **un seul champ racine** (le cas d'un champ de `Query` choisi dans le contrat) :
    la valeur de ce champ (une liste → une ligne par élément ; `null` → aucune ligne).
    Plusieurs champs : `data` telle quelle (une ligne)."""
    if isinstance(data, dict) and len(data) == 1:
        value = next(iter(data.values()))
        return [] if value is None else value
    return {} if data is None else data


def call(
    request: GraphQLRequest,
    auth: AuthSpec | None,
    *,
    run: Callable[[HttpRequestModel], ExecuteResult] = execute,
) -> RestResponse:
    """L'appel de Tester, de l'essai et de l'import : une page, son `data` déballé
    (`content_of`), comme la réponse d'une API REST."""
    page = fetch_page(request, auth, run=run)
    return rest.answer(page.sent, content_of(page.data))


def shown_target(request: GraphQLRequest) -> str:
    """L'appel tel que le journal le nomme : `POST` et l'adresse sans paramètres."""
    return rest.shown_target(to_rest(request))


# --- Le contrat ------------------------------------------------------------------------------


def _contract_file(root: Path, contract: Contract) -> tuple[str, bytes]:
    if contract.format != FORMAT_GRAPHQL:
        raise RestError("import_graphql_contract_not_graphql", 422, key=contract.key)
    rel = rest.latest_content(root, contract)
    return rel, (root / rel).read_bytes()


def _render(ref: contracts.TypeRef) -> str:
    """Un type GraphQL tel qu'on l'écrit : `[Pays!]!`."""
    if ref.kind == "non_null" and ref.of is not None:
        return f"{_render(ref.of)}!"
    if ref.kind == "list" and ref.of is not None:
        return f"[{_render(ref.of)}]"
    return ref.name


_EXAMPLES: dict[str, Any] = {
    "Int": 0,
    "Float": 0,
    "Long": 0,
    "BigInt": 0,
    "Decimal": 0,
    "Boolean": False,
}


def _example(schema: contracts.GraphQLSchema, ref: contracts.TypeRef, depth: int = 0) -> Any:
    """Une valeur d'exemple d'un argument requis (le contrat GraphQL n'en donne pas) :
    0, faux, la première valeur d'une énumération, un objet avec ses champs requis…"""
    if ref.kind == "non_null" and ref.of is not None:
        return _example(schema, ref.of, depth)
    if ref.kind == "list":
        return []
    if ref.name in _EXAMPLES:
        return _EXAMPLES[ref.name]
    typedef = schema.types.get(ref.name)
    if typedef is not None and typedef.kind == "enum":
        return typedef.values[0] if typedef.values else ""
    if typedef is not None and typedef.kind == "input":
        if depth >= 3:
            return {}
        return {
            f.name: _example(schema, f.type, depth + 1)
            for f in typedef.fields
            if f.type.kind == "non_null"
        }
    return ""


def _leaf(schema: contracts.GraphQLSchema, name: str) -> bool:
    """Un type sans sous-champs : scalaire (déclaré ou non, `String` n'est pas déclaré
    dans un SDL) ou énumération."""
    typedef = schema.types.get(name)
    return typedef is None or typedef.kind in ("scalar", "enum")


def _selection(schema: contracts.GraphQLSchema, name: str) -> list[str]:
    """Les champs lus du type renvoyé : ses champs scalaires sans argument requis ;
    `__typename` à défaut (union, type sans champ scalaire). Rien pour un scalaire."""
    if _leaf(schema, name):
        return []
    typedef = schema.types[name]
    if typedef.kind == "union":
        return ["__typename"]
    leaves = [
        f.name
        for f in typedef.fields
        if _leaf(schema, f.type.named()) and not any(a.type.kind == "non_null" for a in f.args)
    ]
    return leaves or ["__typename"]


def _prefilled(schema: contracts.GraphQLSchema, field: contracts.FieldDef) -> dict[str, Any]:
    """La requête préremplie d'un champ racine : ses arguments requis en variables
    (valeurs d'exemple), ses champs scalaires lus."""
    required = [a for a in field.args if a.type.kind == "non_null"]
    head = "query"
    call_args = ""
    if required:
        head += "(" + ", ".join(f"${a.name}: {_render(a.type)}" for a in required) + ")"
        call_args = "(" + ", ".join(f"{a.name}: ${a.name}" for a in required) + ")"
    lines = [f"{head} {{", f"  {field.name}{call_args}"]
    selection = _selection(schema, field.type.named())
    if selection:
        lines[-1] += " {"
        lines += [f"    {name}" for name in selection]
        lines.append("  }")
    lines.append("}")
    return {
        "query": "\n".join(lines) + "\n",
        "variables": {a.name: _example(schema, a.type) for a in required},
    }


def contract_fields(root: Path, contract: Contract) -> list[dict[str, Any]]:
    """Les champs racine de `Query` de la dernière version disponible d'un contrat
    d'import GraphQL, lus par l'analyseur des contrats GraphQL, chacun avec sa requête
    préremplie (`query`, `variables` ; l'adresse du point d'accès reste à donner : un
    contrat GraphQL ne la porte pas)."""
    rel, raw = _contract_file(root, contract)
    try:
        schema = contracts.read_contract(rel, raw)
    except ParserError as exc:
        raise RestError("contract_version_malformed", 422, detail=exc.detail or exc.code) from None
    query = schema.types.get(schema.roots.get("query", ""))
    return [
        {
            "id": f.name,
            "name": f.name,
            "type": _render(f.type),
            "summary": f.description,
            "request": _prefilled(schema, f),
        }
        for f in (query.fields if query is not None else [])
    ]


def contract_schema(root: Path, contract: Contract) -> graphql.GraphQLSchema:
    """Le schéma qui valide les requêtes (`check_request`). RestError :
    « import_graphql_contract_invalid » si le contrat ne se construit pas (un type cité
    mais absent, par exemple) : la requête ne peut pas être vérifiée, l'appel ne part pas."""
    rel, raw = _contract_file(root, contract)
    try:
        return contracts.executable_schema(rel, raw)
    except ParserError as exc:
        raise RestError(
            "import_graphql_contract_invalid", 422, key=contract.key, detail=exc.detail or exc.code
        ) from None


def _located(error: graphql.GraphQLError) -> dict[str, Any]:
    where = error.locations[0] if error.locations else None
    return {
        "message": _clip(error.message),
        "path": "",
        "line": where.line if where else None,
        "column": where.column if where else None,
    }


def request_errors(schema: graphql.GraphQLSchema, request: GraphQLRequest) -> list[dict[str, Any]]:
    """Ce qui ne va pas dans la requête par rapport au contrat (champs, arguments,
    fragments, types des variables) : le validateur de `graphql-core`, puis la lecture
    des variables. Vide : la requête est valide."""
    document = parse_document(request.query)
    found = graphql.validate(schema, document)
    if not found:
        coerced = get_variable_values(
            schema, operation_of(document).variable_definitions or (), request.variables
        )
        if isinstance(coerced, list):
            found = coerced
    return [_located(e) for e in found]


def check_request(schema: graphql.GraphQLSchema, request: GraphQLRequest, key: str) -> None:
    """Vérifie la requête avant l'appel. RestError « import_graphql_invalid » (422) qui
    liste les erreurs : aucun appel ne part."""
    errors = request_errors(schema, request)
    if errors:
        raise RestError(
            "import_graphql_invalid",
            422,
            key=key,
            count=len(errors),
            detail=_shown(errors[:MAX_ERRORS]),
            errors=errors[:MAX_ERRORS],
        )
