"""La requête d'un import « GraphQL » (ticket 28032759, epic « Imports par API »).

Reprend la requête d'un import « API REST » (`rest_request`) : même chemin sous l'adresse
de base de la connexion d'API (ticket 06e4a2f2, `api_target`), mêmes en-têtes, même
délai, mêmes refus. Ce qui change : pas de méthode ni de corps libres,
mais la requête GraphQL et ses variables, envoyées en `POST` avec le corps
`{"query": …, "variables": …}` (la forme qu'urban-http construit lui-même pour une
requête GraphQL d'une collection Postman). Elle est écrite telle quelle dans la
déclaration de l'import (`request`).

```json
{
  "path": "/graphql",
  "query": "query {\\n  pays {\\n    code\\n    nom\\n  }\\n}",
  "variables": {},
  "headers": [["Accept", "application/json"]],
  "options": {"timeout_ms": 30000}
}
```

- `query` : un document GraphQL lisible (syntaxe vérifiée par `graphql-core`, déjà utilisé
  par l'analyseur des contrats GraphQL), d'**une seule opération**, de type `query` : un
  import lit des données, il n'en modifie pas (`mutation` refusée) et ne s'abonne pas
  (`subscription` refusée) ;
- `variables` : absent, `null` ou un objet JSON ;
- `headers`, `options` : comme pour « API REST » (`Authorization` refusé, seulement
  `timeout_ms`).

La vérification par rapport au **contrat** (champs, arguments, types des variables) se
fait avant chaque appel (`graphql_api.check_request`) : elle a besoin du contrat, ce
module non.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from graphql import GraphQLSyntaxError, OperationDefinitionNode, parse
from graphql.language import DocumentNode

from ossie_studio.imports.api_target import check_path
from ossie_studio.imports.rest_request import (
    DEFAULT_TIMEOUT_MS,
    RestRequestError,
    check_headers,
    check_timeout,
)

INVALID = "import_graphql_request_invalid"
_KEYS = ("path", "query", "variables", "headers", "options")
# Une requête GraphQL tient en quelques Ko ; au-delà, c'est une erreur. Borne posée avant
# toute analyse : avec graphql-core 3.2.12 et plus (ticket 3fa6c8bf), la validation d'une
# requête de cette taille, même piégée, dure environ une seconde au pire.
MAX_QUERY = 100_000


@dataclass(frozen=True)
class GraphQLRequest:
    # Le chemin écrit dans la déclaration, sous l'adresse de base de la connexion.
    path: str
    query: str
    variables: dict[str, Any] = field(default_factory=dict)
    headers: tuple[tuple[str, str], ...] = ()
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    # L'adresse appelée, posée au moment de l'appel (`api_target.bind`) ; vide avant.
    url: str = ""


def _invalid(field_name: str) -> RestRequestError:
    return RestRequestError(INVALID, field_name)


def parse_document(query: str) -> DocumentNode:
    """Le document GraphQL d'une requête, s'il est lisible et porte une seule opération
    `query`. RestRequestError : « import_graphql_syntax » (ligne, colonne, message de
    l'analyseur), « import_graphql_single_operation », « import_graphql_query_only »."""
    try:
        document = parse(query, no_location=False)
    except GraphQLSyntaxError as exc:
        where = exc.locations[0] if exc.locations else None
        raise RestRequestError(
            "import_graphql_syntax",
            "query",
            line=where.line if where else 0,
            column=where.column if where else 0,
            detail=exc.message,
        ) from None
    operations = [d for d in document.definitions if isinstance(d, OperationDefinitionNode)]
    if len(operations) != 1:
        raise RestRequestError("import_graphql_single_operation", "query", count=len(operations))
    kind = operations[0].operation.value
    if kind != "query":
        raise RestRequestError("import_graphql_query_only", "query", operation=kind)
    return document


def operation_of(document: DocumentNode) -> OperationDefinitionNode:
    """La seule opération d'un document vérifié par `parse_document`."""
    return next(d for d in document.definitions if isinstance(d, OperationDefinitionNode))


def parse_graphql_request(data: Any) -> GraphQLRequest:
    """Lit et vérifie la requête ; RestRequestError sinon (« import_graphql_request_invalid »
    avec le champ en cause, erreurs de `parse_document`, « import_rest_authorization_header »)."""
    if not isinstance(data, dict):
        raise _invalid("")
    unknown = sorted(str(k) for k in data if k not in _KEYS)
    if unknown:
        raise _invalid(unknown[0])
    path = check_path(data.get("path"))
    query = data.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY:
        raise _invalid("query")
    parse_document(query)
    variables = data.get("variables")
    if variables is None:
        variables = {}
    if not isinstance(variables, dict):
        raise _invalid("variables")
    return GraphQLRequest(
        path=path,
        query=query,
        variables=variables,
        headers=check_headers(data.get("headers"), INVALID),
        timeout_ms=check_timeout(data.get("options"), INVALID),
    )


def request_document(
    path: str,
    query: str,
    variables: dict[str, Any] | None = None,
    headers: tuple[tuple[str, str], ...] | list[tuple[str, str]] = (),
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict[str, Any]:
    """La requête telle qu'on l'écrit (déclaration) : toujours les mêmes clés, dans le
    même ordre."""
    return {
        "path": path,
        "query": query,
        "variables": dict(variables or {}),
        "headers": [[n, v] for n, v in headers],
        "options": {"timeout_ms": timeout_ms},
    }


def document_of(request: GraphQLRequest) -> dict[str, Any]:
    return request_document(
        request.path, request.query, request.variables, request.headers, request.timeout_ms
    )
