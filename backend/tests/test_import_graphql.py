"""Format d'import « GraphQL » (ticket docflow 28032759, epic « Imports par API ») :
contrat GraphQL (SDL ou introspection), champ racine de `Query` qui préremplit la requête,
requête et variables vérifiées par rapport au contrat avant l'appel, Tester vers l'aperçu
(contenu de `data`), `errors` affichés sans rien importer. Reprend le format « API REST » :
appel par urban-http depuis le serveur, mêmes secrets, même masquage.

Aucun appel réseau réel : un serveur HTTP local (127.0.0.1, port libre) joue l'API
GraphQL, comme dans `test_import_rest.py`, dont on reprend les outils.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import graphql
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.crypto import SecretValue
from ossie_studio.imports.contracts import create_contract, read_contract
from ossie_studio.imports.declaration import (
    ImportDeclaration,
    check_declaration,
    dump_declaration,
    example_name,
    parse_declaration,
)
from ossie_studio.imports.graphql_api import (
    call,
    content_of,
    contract_fields,
    contract_schema,
    fetch_page,
    request_errors,
    to_rest,
)
from ossie_studio.imports.graphql_request import (
    document_of,
    parse_graphql_request,
)
from ossie_studio.imports.rest import RestError, auth_for, to_model
from ossie_studio.imports.rest_request import RestRequestError
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_import_rest import (
    CARTO_TYPE,
    MODEL,
    TOKEN,
    FakeApi,
    Person,
    _closed_port,
    _draft,
    _everything_stored,
    _missing,
    _publish,
    elsewhere,
    loopback_api,
    person,  # noqa: F401 — fixture de pytest, reprise des imports « API REST »
)

SDL = '''"""Un pays du référentiel."""
type Pays {
  code: String!
  nom: String
  region: Region
}

type Region {
  code: String!
}

enum Continent {
  EUROPE
  AFRIQUE
}

type Application {
  cle: ID!
  nom: String!
}

type Query {
  "Tous les pays"
  pays(continent: Continent): [Pays!]!
  unPays(code: String!): Pays
  applications: [Application!]!
}

type Mutation {
  renommer(code: String!, nom: String!): Pays
}
'''

PAYS_QUERY = "query {\n  pays {\n    code\n    nom\n  }\n}\n"
PAYS = [{"code": "FR", "nom": "France"}, {"code": "BE", "nom": "Belgique"}]

# --- Le serveur GraphQL local ------------------------------------------------------------------

ANSWERS: dict[str, tuple[int, str, bytes]] = {
    "/graphql": (200, "application/json", json.dumps({"data": {"pays": PAYS}}).encode()),
    "/applications": (
        200,
        "application/json",
        json.dumps({"data": {"applications": [{"cle": "APP-01", "nom": "Facturation"}]}}).encode(),
    ),
    # Des `errors` à côté d'un `data` partiel : rien n'est importé.
    "/partiel": (
        200,
        "application/json",
        json.dumps(
            {
                "data": {"pays": [{"code": "FR", "nom": None}]},
                "errors": [
                    {
                        "message": "Nom indisponible",
                        "path": ["pays", 0, "nom"],
                        "locations": [{"line": 4, "column": 5}],
                    }
                ],
            }
        ).encode(),
    ),
    # Un serveur qui refuse la requête en 400, avec ses `errors` (GraphQL over HTTP).
    "/refus": (
        400,
        "application/graphql-response+json",
        json.dumps({"errors": [{"message": "Requête refusée par le serveur"}]}).encode(),
    ),
    "/panne": (500, "text/plain", b"panne"),
    "/pas-graphql": (200, "application/json", b'{"pays": []}'),
}


@pytest.fixture
def graphql_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeApi]:
    # Jamais de mandataire pour l'adresse locale, quel que soit l'environnement.
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY"):
        monkeypatch.delenv(name, raising=False)
    loopback_api(monkeypatch)
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            received.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": dict(self.headers.items()),
                    "body": json.loads(body or b"null"),
                }
            )
            if self.path == "/echo":
                # Une API qui renvoie les en-têtes reçus : le secret y revient.
                status, ctype = 200, "application/json"
                payload = json.dumps(
                    {"data": {"echo": {"auth": self.headers.get("Authorization")}}}
                ).encode()
            else:
                status, ctype, payload = ANSWERS.get(self.path, (404, "text/plain", b""))
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args: object) -> None:  # silence
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield FakeApi(f"http://127.0.0.1:{server.server_address[1]}", received)
    finally:
        server.shutdown()
        server.server_close()


def _request(api: FakeApi, path: str = "/graphql", **extra: Any) -> dict[str, Any]:
    return {"url": f"{api.url}{path}", "query": PAYS_QUERY, **extra}


# --- La requête --------------------------------------------------------------------------------


def test_requete_lue_et_rangee() -> None:
    request = parse_graphql_request(
        {
            "url": " https://api.exemple.fr/graphql ",
            "query": PAYS_QUERY,
            "headers": {"X-Version": "2"},
            "options": {"timeout_ms": 5000},
        }
    )
    assert request.url == "https://api.exemple.fr/graphql"
    assert request.variables == {}
    assert document_of(request) == {
        "url": "https://api.exemple.fr/graphql",
        "query": PAYS_QUERY,
        "variables": {},
        "headers": [["X-Version", "2"]],
        "options": {"timeout_ms": 5000},
    }


@pytest.mark.parametrize(
    ("data", "code", "field_", "detail"),
    [
        ([], "import_graphql_request_invalid", "", {}),
        ({"url": "ftp://x/y", "query": PAYS_QUERY}, "import_graphql_request_invalid", "url", {}),
        ({"url": "https://a.fr", "query": "  "}, "import_graphql_request_invalid", "query", {}),
        (
            {"url": "https://a.fr", "query": PAYS_QUERY, "variables": [1]},
            "import_graphql_request_invalid",
            "variables",
            {},
        ),
        (
            {"url": "https://a.fr", "query": PAYS_QUERY, "method": "GET"},
            "import_graphql_request_invalid",
            "method",
            {},
        ),
        (
            {"url": "https://a.fr", "query": PAYS_QUERY, "options": {"proxy": "http://x"}},
            "import_graphql_request_invalid",
            "options.proxy",
            {},
        ),
        # La syntaxe : ligne, colonne et message de l'analyseur.
        (
            {"url": "https://a.fr", "query": "query {\n  pays {\n"},
            "import_graphql_syntax",
            "query",
            {"line": 2, "column": 9},
        ),
        # Une seule opération, et une lecture : ni mutation, ni abonnement.
        (
            {"url": "https://a.fr", "query": "query A { pays { code } } query B { pays { nom } }"},
            "import_graphql_single_operation",
            "query",
            {"count": 2},
        ),
        (
            {
                "url": "https://a.fr",
                "query": 'mutation { renommer(code: "FR", nom: "X") { code } }',
            },
            "import_graphql_query_only",
            "query",
            {"operation": "mutation"},
        ),
        (
            {"url": "https://a.fr", "query": "subscription { pays { code } }"},
            "import_graphql_query_only",
            "query",
            {"operation": "subscription"},
        ),
        # Comme pour « API REST » : l'authentification vient du secret.
        (
            {"url": "https://a.fr", "query": PAYS_QUERY, "headers": [["Authorization", "x"]]},
            "import_rest_authorization_header",
            "Authorization",
            {},
        ),
    ],
)
def test_requete_refusee(data: Any, code: str, field_: str, detail: dict[str, Any]) -> None:
    with pytest.raises(RestRequestError) as refused:
        parse_graphql_request(data)
    assert (refused.value.code, refused.value.field) == (code, field_)
    assert {k: refused.value.detail[k] for k in detail} == detail
    if code == "import_graphql_syntax":
        assert "Syntax Error" in str(refused.value.detail["detail"])


def test_requete_http_portee_par_urban_http() -> None:
    """Le `POST` que montre le curl : corps `{"query", "variables"}` en JSON, jeton en
    Bearer, sans redirection suivie — sans évolution d'urban-http."""
    request = parse_graphql_request(
        {"url": "https://api.exemple.fr/graphql", "query": PAYS_QUERY, "variables": {"n": 2}}
    )
    model = to_model(to_rest(request), auth_for("api_token", SecretValue(TOKEN)))
    assert (model.method, model.url) == ("POST", "https://api.exemple.fr/graphql")
    assert model.header("Content-Type") == "application/json"
    assert model.header("Accept") == "application/json"
    assert json.loads(model.body.text) == {"query": PAYS_QUERY, "variables": {"n": 2}}
    assert (model.auth.kind, model.auth.token) == ("bearer", TOKEN)
    assert model.options.follow_redirects is False


# --- Le contrat : champs racine de Query, validation ------------------------------------------


def _contract(root: Path, raw: str, name: str = "schema.graphql", key: str = "CTR-GQL") -> Any:
    create_contract(root, key, "API Pays GraphQL", "v1", name, raw.encode())
    contract = read_contract(root, key)
    assert contract is not None
    return contract


def _introspection() -> str:
    return json.dumps({"data": graphql.introspection_from_schema(graphql.build_schema(SDL))})


@pytest.mark.parametrize(("raw", "name"), [(SDL, "schema.graphql"), (None, "schema.json")])
def test_champs_racine_preremplissent_la_requete(
    tmp_path: Path, raw: str | None, name: str
) -> None:
    contract = _contract(tmp_path, raw if raw is not None else _introspection(), name)
    fields = {f["id"]: f for f in contract_fields(tmp_path, contract)}
    assert list(fields) == ["pays", "unPays", "applications"]
    assert (fields["pays"]["type"], fields["pays"]["summary"]) == ("[Pays!]!", "Tous les pays")
    # Les champs scalaires du type renvoyé ; l'argument facultatif n'est pas posé.
    assert fields["pays"]["request"] == {"query": PAYS_QUERY, "variables": {}}
    # L'argument requis devient une variable, avec une valeur d'exemple.
    one = fields["unPays"]["request"]
    assert one["query"] == (
        "query($code: String!) {\n  unPays(code: $code) {\n    code\n    nom\n  }\n}\n"
    )
    assert one["variables"] == {"code": ""}
    # Les requêtes préremplies sont valides par rapport au contrat.
    schema = contract_schema(tmp_path, contract)
    for field in fields.values():
        request = parse_graphql_request({"url": "https://a.fr", **field["request"]})
        assert request_errors(schema, request) == []


@pytest.mark.parametrize(
    ("query", "variables", "message"),
    [
        ("query { pays { code nme } }", {}, "Cannot query field 'nme' on type 'Pays'"),
        ("query { unPays { code } }", {}, "argument 'code' of type 'String!' is required"),
        (
            "query($code: String!) { unPays(code: $code) { code } }",
            {"code": 12},
            "String cannot represent a non string value: 12",
        ),
        (
            "query($code: String!) { unPays(code: $code) { code } }",
            {},
            "Variable '$code' of required type 'String!' was not provided.",
        ),
    ],
)
def test_requete_invalide_par_rapport_au_contrat(
    tmp_path: Path, query: str, variables: dict[str, Any], message: str
) -> None:
    schema = contract_schema(tmp_path, _contract(tmp_path, SDL))
    errors = request_errors(
        schema,
        parse_graphql_request({"url": "https://a.fr", "query": query, "variables": variables}),
    )
    assert errors and message in errors[0]["message"]
    if not variables or "nme" in query:
        assert errors[0]["line"] == 1 and errors[0]["column"]


def test_contrat_incomplet_ne_valide_pas(tmp_path: Path) -> None:
    """Un type cité mais absent : le contrat ne se construit pas, l'appel ne partira pas."""
    contract = _contract(tmp_path, "type Query {\n  pays: [Pays]\n}\n")
    with pytest.raises(RestError) as refused:
        contract_schema(tmp_path, contract)
    assert refused.value.code == "import_graphql_contract_invalid"
    assert "Pays" in str(refused.value.detail["detail"])


# --- L'appel, contre le serveur local ---------------------------------------------------------


def _parsed(api: FakeApi, path: str = "/graphql", **extra: Any) -> Any:
    return parse_graphql_request(_request(api, path, **extra))


def test_appel_reussi_contenu_de_data(graphql_api: FakeApi) -> None:
    answer = call(
        _parsed(graphql_api, variables={"n": 1}), auth_for("api_token", SecretValue(TOKEN))
    )
    assert answer.status == 200
    # Un seul champ racine : sa valeur (la liste des pays) remplit l'aperçu.
    assert answer.data == PAYS
    assert json.loads(answer.content) == PAYS
    sent = graphql_api.received[-1]
    assert (sent["method"], sent["path"]) == ("POST", "/graphql")
    assert sent["body"] == {"query": PAYS_QUERY, "variables": {"n": 1}}
    assert sent["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert sent["headers"]["Content-Type"] == "application/json"


def test_une_page_rend_data_brute(graphql_api: FakeApi) -> None:
    """`fetch_page` : un appel, `data` telle que l'API l'a rendue (pour une future
    pagination, le curseur passé en variable)."""
    request = _parsed(graphql_api)
    page = fetch_page(replace(request, variables={"after": "c1"}), None)
    assert page.data == {"pays": PAYS}
    assert page.sent.response.status == 200
    assert graphql_api.received[-1]["body"]["variables"] == {"after": "c1"}


def test_contenu_de_data() -> None:
    assert content_of({"pays": PAYS}) == PAYS
    assert content_of({"unPays": None}) == []
    assert content_of({"a": 1, "b": 2}) == {"a": 1, "b": 2}


@pytest.mark.parametrize(
    ("path", "code", "detail"),
    [
        (
            "/partiel",
            "import_graphql_errors",
            {"http_status": 200, "count": 1, "detail": "[pays.0.nom] Nom indisponible"},
        ),
        (
            "/refus",
            "import_graphql_errors",
            {"http_status": 400, "count": 1, "detail": "Requête refusée par le serveur"},
        ),
        ("/panne", "import_rest_status", {"http_status": 500, "excerpt": "panne"}),
        ("/pas-graphql", "import_graphql_not_graphql", {"http_status": 200}),
    ],
)
def test_reponse_en_erreur(
    graphql_api: FakeApi, path: str, code: str, detail: dict[str, Any]
) -> None:
    with pytest.raises(RestError) as refused:
        call(_parsed(graphql_api, path), auth_for("api_token", SecretValue(TOKEN)))
    assert refused.value.code == code
    assert {k: refused.value.detail[k] for k in detail} == detail
    if code == "import_graphql_errors":
        assert refused.value.detail["errors"][0]["message"]


def test_reponse_qui_renvoie_le_secret_masquee(graphql_api: FakeApi) -> None:
    answer = call(_parsed(graphql_api, "/echo"), auth_for("api_token", SecretValue(TOKEN)))
    assert TOKEN not in answer.content
    assert answer.data == {"auth": "Bearer ***"}


def test_hote_injoignable(monkeypatch: pytest.MonkeyPatch) -> None:
    loopback_api(monkeypatch)
    request = parse_graphql_request(
        {"url": f"http://127.0.0.1:{_closed_port()}/graphql", "query": PAYS_QUERY}
    )
    with pytest.raises(RestError) as refused:
        call(request, None)
    assert refused.value.code == "import_rest_unreachable"


# --- La déclaration ---------------------------------------------------------------------------


def test_declaration_graphql() -> None:
    request = document_of(
        parse_graphql_request({"url": "https://a.fr/graphql", "query": PAYS_QUERY})
    )
    decl = ImportDeclaration(
        "pays-gql",
        "Pays par GraphQL",
        "graphql",
        contract="CTR-GQL",
        operation="pays",
        request=request,
        secret="jeton-pays",
    )
    text = dump_declaration(decl)
    assert "format: graphql" in text and "operation: pays" in text and "secret: jeton-pays" in text
    assert parse_declaration("pays-gql", text) == decl
    assert check_declaration(decl) == []
    assert example_name("pays-gql", "graphql") == "pays-gql.exemple.json"
    bad = replace(decl, request={"url": "https://a.fr", "query": "query {"})
    assert [p.code for p in check_declaration(bad)] == ["import_graphql_syntax"]


# --- Par l'API : référentiel et type de la cartographie ----------------------------------------

PAYS_TEMPLATE = '{"code": $.code, "nom": $.nom}\n'


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            model_path("pays"): dump_model(MODEL),
            values_path("pays"): dump_values(MODEL, [{"code": "DE", "nom": "Allemagne"}]),
            CARTO_TYPE: "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
        },
    )
    secret = await client.post(
        "/api/secrets",
        json={"slug": "jeton-pays", "label": "Jeton", "category": "api_token", "value": TOKEN},
    )
    assert secret.status_code == 201, secret.text
    return api_space


def _ref(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/referentiels/pays/imports{rest}"


def _carto(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/types/application/imports{rest}"


async def _declare(
    space: ApiSpace, base: str, api: FakeApi, path: str, field: str, template: str
) -> dict[str, Any]:
    """Un import « GraphQL » : contrat déposé, champ de `Query` choisi (requête
    préremplie), adresse du serveur local, secret choisi, template enregistré."""
    created = await space.client.post(
        base, json={"label": "Depuis GraphQL", "slug": "gql", "format": "graphql"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["paths"][2].endswith("/gql.exemple.json")
    contracts = f"{space.base}/contrats-imports"
    if not any(
        c["key"] == "CTR-GQL" for c in (await space.client.get(contracts)).json()["contracts"]
    ):
        deposit = await space.client.post(
            contracts,
            json={
                "key": "CTR-GQL",
                "name": "API Pays GraphQL",
                "version": "v1",
                "filename": "schema.graphql",
                "content": SDL,
            },
        )
        assert deposit.status_code == 201, deposit.text
    listed = await space.client.get(f"{contracts}/CTR-GQL/operations")
    assert listed.status_code == 200, listed.text
    operation = next(o for o in listed.json()["operations"] if o["id"] == field)
    request = {"url": f"{api.url}{path}", **operation["request"]}
    saved = await space.client.put(
        f"{base}/gql/graphql",
        json={
            "contract": "CTR-GQL",
            "operation": field,
            "request": request,
            "secret": "jeton-pays",
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["format"], body["contract"], body["operation"], body["secret"]) == (
        "graphql",
        "CTR-GQL",
        field,
        "jeton-pays",
    )
    assert body["secret_missing"] is False
    written = await space.client.put(f"{base}/gql/template", json={"template": template})
    assert written.status_code == 200, written.text
    return request


async def test_referentiel_tester_essai_import(
    app: FastAPI, space: ApiSpace, graphql_api: FakeApi, capfd: pytest.CaptureFixture[str]
) -> None:
    """Critère 1 : contrat, champ de `Query`, secret, Tester (le contenu de `data` dans
    l'aperçu), template, essai et import ; le secret ne sort pas."""
    await _declare(space, _ref(space), graphql_api, "/graphql", "pays", PAYS_TEMPLATE)
    tested = await space.client.post(_ref(space, "/gql/graphql/tester"))
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert (result["status"], result["count"]) == (200, 2)
    assert result["target"] == f"POST {graphql_api.url}/graphql"
    assert json.loads(result["content"]) == PAYS
    sent = graphql_api.received[-1]
    assert sent["body"] == {"query": PAYS_QUERY, "variables": {}}
    assert sent["headers"]["Authorization"] == f"Bearer {TOKEN}"

    trial = await space.client.post(_ref(space, "/gql/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    assert (trial.json()["new"], trial.json()["errors"]) == (2, 0)
    calls = len(graphql_api.received)
    done = await space.client.post(_ref(space, "/gql/import"))
    assert done.status_code == 200, done.text
    assert (done.json()["new"], done.json()["file"]) == (2, f"POST {graphql_api.url}/graphql")
    assert len(graphql_api.received) == calls + 1  # l'import a refait l'appel
    values = (await space.client.get(f"{space.base}/referentiels/pays/valeurs")).json()["values"]
    assert {v["code"] for v in values} == {"DE", "FR", "BE"}

    declaration = await _draft(app, "referentiels/pays/imports/gql.yaml")
    assert "format: graphql" in declaration and "contract: CTR-GQL" in declaration
    assert "secret: jeton-pays" in declaration and TOKEN not in declaration
    stored = await _everything_stored(app)
    assert "referentiel_import" in stored and TOKEN not in stored
    detail = await space.client.get(_ref(space, "/gql"))
    assert detail.json()["request"]["query"] == PAYS_QUERY
    for answer in (tested, trial, done, detail):
        assert TOKEN not in answer.text
    logs = capfd.readouterr()
    assert "import_rest_call" in logs.out + logs.err
    assert TOKEN not in logs.out + logs.err


async def test_type_de_cartographie(space: ApiSpace, graphql_api: FakeApi) -> None:
    template = '{"cle": $.cle, "nom": $.nom}'
    await _declare(space, _carto(space), graphql_api, "/applications", "applications", template)
    tested = await space.client.post(_carto(space, "/gql/graphql/tester"))
    assert (tested.status_code, tested.json()["count"]) == (200, 1)
    done = await space.client.post(_carto(space, "/gql/import"))
    assert done.status_code == 200, done.text
    fiche = await space.client.get(f"{space.base}/cartographie/objets/application/APP-01")
    assert fiche.json()["name"] == "Facturation"


@pytest.mark.parametrize(("path", "status"), [("/partiel", 200), ("/refus", 400)])
async def test_reponse_avec_errors_rien_n_est_importe(
    app: FastAPI, space: ApiSpace, graphql_api: FakeApi, path: str, status: int
) -> None:
    """Critère 2 : réponse avec `errors` (même avec un `data` partiel) : erreurs
    affichées, rien n'est importé ni journalisé."""
    await _declare(space, _ref(space), graphql_api, path, "pays", PAYS_TEMPLATE)
    for answer in (
        await space.client.post(_ref(space, "/gql/graphql/tester")),
        await space.client.post(_ref(space, "/gql/essai"), json={"template": PAYS_TEMPLATE}),
        await space.client.post(_ref(space, "/gql/import")),
    ):
        assert answer.status_code == 502, answer.text
        args = answer.json()["error_args"]
        assert answer.json()["error"] == "import_graphql_errors"
        assert (args["http_status"], args["count"]) == (status, 1)
        assert args["errors"][0]["message"]
    values = (await space.client.get(f"{space.base}/referentiels/pays/valeurs")).json()["values"]
    assert [v["code"] for v in values] == ["DE"]
    async with app.state.pool.acquire() as conn:
        audit = "SELECT count(*) FROM audit_log WHERE object_type = 'referentiel_import'"
        assert await conn.fetchval(audit) == 0


async def test_requete_invalide_signalee_avant_l_appel(
    space: ApiSpace, graphql_api: FakeApi
) -> None:
    """Critère 3 : requête invalide par rapport au contrat : signalée (vérification,
    Tester, essai, import) et aucun appel ne part."""
    request = await _declare(space, _ref(space), graphql_api, "/graphql", "pays", PAYS_TEMPLATE)
    calls = len(graphql_api.received)
    wrong = {
        "contract": "CTR-GQL",
        "operation": "pays",
        "secret": "jeton-pays",
        "request": {**request, "query": "query {\n  pays {\n    code\n    nme\n  }\n}\n"},
    }
    checked = await space.client.post(_ref(space, "/gql/graphql/verification"), json=wrong)
    assert checked.status_code == 200, checked.text
    assert checked.json()["checked"] is True
    [error] = checked.json()["errors"]
    assert "Cannot query field 'nme'" in error["message"]
    assert (error["line"], error["column"]) == (4, 5)
    for answer in (
        await space.client.post(_ref(space, "/gql/graphql/tester"), json=wrong),
        await space.client.post(
            _ref(space, "/gql/essai"), json={"template": PAYS_TEMPLATE, "rest": wrong}
        ),
        await space.client.post(_ref(space, "/gql/import"), data={"rest": json.dumps(wrong)}),
    ):
        assert answer.status_code == 422, answer.text
        assert answer.json()["error"] == "import_graphql_invalid"
        args = answer.json()["error_args"]
        assert (args["key"], args["count"]) == ("CTR-GQL", 1)
        assert "[4:5] Cannot query field 'nme'" in args["detail"]
    assert len(graphql_api.received) == calls
    # Valide : la vérification le dit ; sans contrat, rien à vérifier.
    fine = await space.client.post(
        _ref(space, "/gql/graphql/verification"), json={**wrong, "request": request}
    )
    assert fine.json() == {"checked": True, "errors": []}
    loose = await space.client.post(
        _ref(space, "/gql/graphql/verification"), json={**wrong, "contract": ""}
    )
    assert loose.json() == {"checked": False, "errors": []}


async def test_requete_illisible_ou_mutation_refusees(
    space: ApiSpace, graphql_api: FakeApi
) -> None:
    request = await _declare(space, _ref(space), graphql_api, "/graphql", "pays", PAYS_TEMPLATE)
    calls = len(graphql_api.received)
    broken = {
        "contract": "CTR-GQL",
        "secret": "jeton-pays",
        "request": {**request, "query": "query {"},
    }
    saved = await space.client.put(_ref(space, "/gql/graphql"), json=broken)
    assert (saved.status_code, saved.json()["error"]) == (400, "import_graphql_syntax")
    assert {"line", "column", "detail", "field"} <= set(saved.json()["error_args"])
    tested = await space.client.post(_ref(space, "/gql/graphql/tester"), json=broken)
    assert tested.json()["error"] == "import_graphql_syntax"
    mutation = {
        **broken,
        "request": {**request, "query": 'mutation { renommer(code: "FR", nom: "X") { code } }'},
    }
    refused = await space.client.post(_ref(space, "/gql/graphql/tester"), json=mutation)
    assert (refused.status_code, refused.json()["error"]) == (400, "import_graphql_query_only")
    assert len(graphql_api.received) == calls


async def test_contrat_et_format_attendus(space: ApiSpace, graphql_api: FakeApi) -> None:
    request = await _declare(space, _ref(space), graphql_api, "/graphql", "pays", PAYS_TEMPLATE)
    openapi = await space.client.post(
        f"{space.base}/contrats-imports",
        json={
            "key": "CTR-REST",
            "name": "API REST",
            "version": "v1",
            "filename": "api.yaml",
            "content": "openapi: 3.0.3\ninfo: {title: X, version: 1.0.0}\npaths: {}\n",
        },
    )
    assert openapi.status_code == 201, openapi.text
    wrong = await space.client.put(
        _ref(space, "/gql/graphql"), json={"contract": "CTR-REST", "request": request}
    )
    assert (wrong.status_code, wrong.json()["error"]) == (
        422,
        "import_graphql_contract_not_graphql",
    )
    as_rest = await space.client.put(_ref(space, "/gql/rest"), json={"request": None})
    assert as_rest.json()["error"] == "import_rest_format_required"
    rest_import = await space.client.post(
        _ref(space), json={"label": "REST", "slug": "rest", "format": "rest"}
    )
    assert rest_import.status_code == 201, rest_import.text
    as_graphql = await space.client.post(_ref(space, "/rest/graphql/tester"))
    assert as_graphql.json()["error"] == "import_graphql_format_required"


async def test_secret_supprime_aucun_appel(space: ApiSpace, graphql_api: FakeApi) -> None:
    await _declare(space, _ref(space), graphql_api, "/graphql", "pays", PAYS_TEMPLATE)
    removed = await space.client.delete("/api/secrets/jeton-pays")
    assert removed.status_code == 204, removed.text
    assert (await space.client.get(_ref(space, "/gql"))).json()["secret_missing"] is True
    calls = len(graphql_api.received)
    tested = await space.client.post(_ref(space, "/gql/graphql/tester"))
    assert (tested.status_code, tested.json()["error"]) == (409, "import_rest_secret_missing")
    assert len(graphql_api.received) == calls


async def test_secret_en_place_ne_part_pas_vers_une_autre_adresse(
    app: FastAPI,
    space: ApiSpace,
    graphql_api: FakeApi,
    person: Person,  # noqa: F811 — la fixture importée
) -> None:
    """Ticket 1491e6ba, critère 3 : par « Tester » d'un import GraphQL aussi, le secret
    d'avant le ticket 8b109524 ne part que vers l'adresse enregistrée quand la personne ne
    peut pas le choisir."""
    request = await _declare(space, _ref(space), graphql_api, "/graphql", "pays", PAYS_TEMPLATE)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET shared = NULL")
    await _publish(app, space)
    ana = await person("ana@example.org")
    tester = _ref(space, "/gql/graphql/tester")
    # Décision de Gael (ticket 1491e6ba) : plus de tolérance pour l'appel enregistré non plus.
    saved = await ana.post(tester)
    assert (saved.status_code, saved.json()["error"]) == (409, "import_rest_secret_unshared")
    calls = len(graphql_api.received)
    moved = {
        "secret": "jeton-pays",
        "request": {**request, "url": f"{elsewhere(graphql_api)}/echo"},
    }
    refused = await ana.post(tester, json=moved)
    assert (refused.status_code, refused.json()) == (409, _missing("jeton-pays"))
    assert len(graphql_api.received) == calls


async def test_lecture_seule_teste_la_requete_graphql_enregistree_renvoyee_telle_quelle(
    app: FastAPI,
    space: ApiSpace,
    graphql_api: FakeApi,
    person: Person,  # noqa: F811 — la fixture importée
) -> None:
    """Décision de Gael (tickets 1491e6ba et 5172f09c) : la requête GraphQL enregistrée,
    renvoyée telle que l'écran l'a reçue (requête, variables, sans réglage d'authentification
    ni pagination), se teste en lecture ; modifiée, elle exige le droit d'écriture."""
    await _declare(space, _ref(space), graphql_api, "/graphql", "pays", PAYS_TEMPLATE)
    changed = await space.client.put("/api/secrets/jeton-pays/shared", json={"shared": True})
    assert changed.status_code == 200, changed.text
    # Faille H4 : partagé, il ne part que vers ses cibles, ici l'API de l'import.
    targets = {"targets": [graphql_api.url]}
    posed = await space.client.put("/api/secrets/jeton-pays/targets", json=targets)
    assert posed.status_code == 200, posed.text
    await _publish(app, space)
    ana = await person("ana@example.org")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = $2 WHERE name = $1",
            "ana@example.org",
            ["spaces:read", "referentiels:read"],
        )
    detail = (await ana.get(_ref(space, "/gql"))).json()
    echoed = {
        "contract": detail["contract"],
        "operation": detail["operation"],
        "secret": detail["secret"],
        "request": detail["request"],
    }
    tester = _ref(space, "/gql/graphql/tester")
    tested = await ana.post(tester, json=echoed)
    assert tested.status_code == 200, tested.text
    moved = {**echoed, "request": {**detail["request"], "variables": {"autre": 1}}}
    refused = await ana.post(tester, json=moved)
    assert (refused.status_code, refused.json()["error"]) == (403, "import_api_call_write_required")
