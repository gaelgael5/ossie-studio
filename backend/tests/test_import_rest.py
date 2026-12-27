"""Format d'import « API REST » (ticket docflow cca4fc61, epic « Imports par API ») :
choix du contrat et de la connexion d'API de l'espace, requête JSON au format d'urban-http,
Tester vers l'aperçu, essai et import qui refont l'appel. L'appel part toujours du serveur ;
le secret n'en sort jamais (ni déclaration, ni journal, ni réponses d'API, ni logs).

Depuis le ticket 06e4a2f2, la déclaration cite une connexion d'API de son espace (adresse de
base, authentification et secret) et un chemin sous cette adresse : elle ne porte ni secret,
ni adresse complète, ni réglage d'authentification. La connexion est relue dans l'espace de
l'import à chaque appel ; l'ancien format est refusé, jamais converti en silence.

Aucun appel réseau réel : un serveur HTTP local (127.0.0.1, port libre) joue l'API.
"""

from __future__ import annotations

import base64
import json
import socket
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from urban_http import ExecuteResult, HttpRequestModel, HttpResponse

from ossie_studio.crypto import SecretValue
from ossie_studio.doc_index.queue import PUBLISH, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.imports import api_send
from ossie_studio.imports.api_pages import bind
from ossie_studio.imports.contracts import create_contract, read_contract
from ossie_studio.imports.declaration import (
    ImportDeclaration,
    check_declaration,
    dump_declaration,
    example_name,
    legacy_keys,
    parse_declaration,
)
from ossie_studio.imports.rest import (
    EXCERPT,
    RestError,
    auth_for,
    call,
    contract_operations,
    fetch_page,
    full_url,
    scrub,
    secret_forms,
    to_model,
)
from ossie_studio.imports.rest_request import (
    RestRequestError,
    document_of,
    parse_request,
    request_document,
)
from ossie_studio.imports.rules import ImportRule
from ossie_studio.problems import Problem
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import imports_dir, model_path, values_path
from ossie_studio.referentiels.values import dump_values
from tests.conftest import create_plain_user, login
from tests.space_connection_helpers import add_api_connection, insert_space
from tests.space_fixture import ApiSpace, forge_edit, make_api_space, run_passes

TOKEN = "jeton-ultra-secret-4242"
PASSWORD = "mdp-tres-secret-77"
# La connexion d'API de l'espace que citent les imports des tests.
API = "api-pays"

# --- Le serveur HTTP local qui joue l'API ----------------------------------------------------


@dataclass
class FakeApi:
    url: str
    received: list[dict[str, Any]] = field(default_factory=list)


ROUTES: dict[str, tuple[int, str, bytes]] = {
    "/pays": (
        200,
        "application/json",
        json.dumps([{"code": "FR", "nom": "France"}, {"code": "BE", "nom": "Belgique"}]).encode(),
    ),
    "/applications": (
        200,
        "application/json",
        json.dumps({"items": [{"cle": "APP-01", "nom": "Facturation"}]}).encode(),
    ),
    # Sous une adresse de base qui a un chemin (`<serveur>/v1`).
    "/v1/livres": (
        200,
        "application/json",
        json.dumps([{"code": "L1", "nom": "Un livre"}]).encode(),
    ),
    "/erreur": (500, "application/json", b'{"message": "panne du service"}'),
    "/interdit": (403, "application/json", b'{"message": "refus"}'),
    "/texte": (200, "text/html", b"<html>pas du JSON</html>"),
}


def loopback_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """L'API de ces tests écoute sur la boucle locale, que l'envoi gardé des imports refuse
    (ticket 5172f09c, `api_send`) : ils passent par un transport sans garde. La garde
    elle-même est testée dans `test_import_api_send.py`, avec le transport de production."""
    monkeypatch.setattr(
        api_send, "transport_factory", lambda: httpx2.AsyncHTTPTransport(trust_env=False)
    )


@pytest.fixture
def fake_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeApi]:
    # Jamais de mandataire pour l'adresse locale, quel que soit l'environnement.
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY"):
        monkeypatch.delenv(name, raising=False)
    loopback_api(monkeypatch)
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            path = self.path.split("?", 1)[0]
            received.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": dict(self.headers.items()),
                    "body": body.decode(),
                }
            )
            if path == "/lent":
                time.sleep(1.5)
                status, ctype, payload = 200, "application/json", b"[]"
            elif path == "/echo":
                # Une API qui renvoie les en-têtes reçus (comme httpbin) : le secret y revient.
                status, ctype = 200, "application/json"
                payload = json.dumps({"headers": dict(self.headers.items())}).encode()
            else:
                status, ctype, payload = ROUTES.get(path, (404, "application/json", b"{}"))
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _answer
        do_POST = _answer
        do_PUT = _answer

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


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def _openapi(base_url: str) -> str:
    return f"""openapi: 3.0.3
info:
  title: API Pays
  version: 1.0.0
servers:
  - url: {base_url}
paths:
  /pays:
    get:
      summary: Lister les pays
      parameters:
        - name: limit
          in: query
          schema: {{type: integer, example: 20}}
      responses:
        '200':
          description: ok
  /pays/{{code}}:
    put:
      parameters:
        - name: code
          in: path
          required: true
          schema: {{type: string}}
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties:
                nom: {{type: string}}
      responses:
        '200':
          description: ok
"""


# --- La requête JSON (forme d'urban-http) ----------------------------------------------------


def test_requete_json_lue_et_rangee_en_paires() -> None:
    request = parse_request(
        {
            "method": "get",
            "path": "/pays",
            "query": {"limit": 20, "actif": True},
            "headers": [["Accept", "application/json"]],
            "options": {"timeout_ms": 5000},
        }
    )
    assert request.method == "GET"
    assert request.query == (("limit", "20"), ("actif", "true"))
    assert document_of(request) == {
        "method": "GET",
        "path": "/pays",
        "query": [["limit", "20"], ["actif", "true"]],
        "headers": [["Accept", "application/json"]],
        "options": {"timeout_ms": 5000},
    }


@pytest.mark.parametrize(
    ("data", "code", "field_"),
    [
        ([], "import_rest_request_invalid", ""),
        # Une adresse complète n'est plus une clé de la requête : celle de la connexion.
        ({"url": "https://api.example.org/pays"}, "import_rest_request_invalid", "url"),
        ({"path": "pays"}, "import_api_path_invalid", "path"),
        ({"path": "https://autre.example.org/x"}, "import_api_path_outside", "path"),
        ({"method": "BREW", "path": "/a"}, "import_rest_request_invalid", "method"),
        ({"path": "/a", "cookies": "x"}, "import_rest_request_invalid", "cookies"),
        ({"path": "/a", "headers": [["A"]]}, "import_rest_request_invalid", "headers[0]"),
        # Les options d'urban-http qui lisent des fichiers ou détournent l'appel : refusées.
        (
            {"path": "/a", "options": {"client_cert": "/etc/x"}},
            "import_rest_request_invalid",
            "options.client_cert",
        ),
        (
            {"path": "/a", "options": {"timeout_ms": 0}},
            "import_rest_request_invalid",
            "options.timeout_ms",
        ),
        # L'authentification vient de la connexion, jamais d'un en-tête écrit en clair.
        (
            {"path": "/a", "headers": {"Authorization": "Bearer x"}},
            "import_rest_authorization_header",
            "Authorization",
        ),
    ],
)
def test_requete_json_mal_formee(data: Any, code: str, field_: str) -> None:
    with pytest.raises(RestRequestError) as refused:
        parse_request(data)
    assert (refused.value.code, refused.value.field) == (code, field_)


def test_modele_urban_http_parametres_et_corps_json() -> None:
    request = bind(
        parse_request(
            {
                "method": "POST",
                "path": "/pays",
                "query": [["v", "1"], ["limit", "20"]],
                "body": {"nom": "France"},
            }
        ),
        "https://api.example.org",
    )
    model = to_model(request, auth_for("api_token", SecretValue(TOKEN)))
    assert model.url == "https://api.example.org/pays?v=1&limit=20"
    assert model.header("Content-Type") == "application/json"
    assert model.body.text == '{"nom": "France"}'
    assert (model.auth.kind, model.auth.token) == ("bearer", TOKEN)
    assert model.options.follow_redirects is False


def test_requete_liee_a_l_adresse_de_base_de_la_connexion() -> None:
    """L'adresse appelée est l'adresse de base de la connexion suivie du chemin ; une
    requête qui n'a pas été liée ne part pas."""
    request = parse_request({"path": "/livres"})
    assert bind(request, "https://api.example.org/v1").url == "https://api.example.org/v1/livres"
    assert bind(parse_request({}), "https://api.example.org/v1").url == (
        "https://api.example.org/v1"
    )
    with pytest.raises(RuntimeError):
        full_url(request)


def test_secret_porte_par_urban_http_et_categories_refusees() -> None:
    basic = auth_for("api_basic", SecretValue(f"ana:{PASSWORD}"))
    assert (basic.kind, basic.username, basic.password) == ("basic", "ana", PASSWORD)
    # Un jeton de forge, un mot de passe de base… ne partent pas vers une adresse d'import.
    for category in ("github", "postgres", "listmonk", "oidc"):
        with pytest.raises(RestError) as refused:
            auth_for(category, SecretValue("x"))
        assert refused.value.code == "import_rest_secret_unsupported"


def test_masquage_du_secret_dans_une_valeur_json() -> None:
    auth = auth_for("api_basic", SecretValue(f"ana:{PASSWORD}"))
    encoded = base64.b64encode(f"ana:{PASSWORD}".encode()).decode()
    data = {"auth": f"Basic {encoded}", "liste": [PASSWORD], "n": 3, PASSWORD: "clé"}
    assert scrub(data, secret_forms(auth)) == {
        "auth": "Basic ***",
        "liste": ["***"],
        "n": 3,
        "***": "clé",
    }


# --- Le début d'une réponse en erreur : masqué d'abord, coupé ensuite (ticket 8006cdc2) ------

_LONG_TOKEN = "jeton-invente-0123456789abcdefghijklmnopq"


def _pieces(secret: str, size: int = 6) -> set[str]:
    """Tous les morceaux de `size` caractères du secret : aucun ne doit rester lisible."""
    return {secret[i : i + size] for i in range(len(secret) - size + 1)}


def _answering(body: bytes, status: int) -> Callable[[HttpRequestModel], ExecuteResult]:
    def run(model: HttpRequestModel) -> ExecuteResult:
        response = HttpResponse(
            status=status,
            reason="",
            headers=[("Content-Type", "application/json")],
            body=body,
            url=model.url,
        )
        return ExecuteResult(response=response, attempts=1, issues=[], access_token=None)

    return run


def _excerpt(body: str, secret: str = _LONG_TOKEN, *, category: str = "api_token") -> str:
    request = bind(parse_request({"method": "GET", "path": "/livres"}), "https://api.example.com")
    with pytest.raises(RestError) as refused:
        fetch_page(
            request, auth_for(category, SecretValue(secret)), run=_answering(body.encode(), 400)
        )
    assert refused.value.code == "import_rest_status"
    shown = refused.value.detail["excerpt"]
    assert isinstance(shown, str) and len(shown) <= EXCERPT
    return shown


@pytest.mark.parametrize(
    ("start", "masked"),
    [
        (100, True),  # tout entier avant la borne
        (EXCERPT - 25, True),  # à cheval sur la borne
        (EXCERPT - 1, True),  # un seul caractère avant la borne
        (EXCERPT, False),  # juste après la borne : rien à masquer
    ],
)
def test_extrait_aucun_morceau_du_jeton_autour_de_la_borne(start: int, masked: bool) -> None:
    shown = _excerpt("." * start + _LONG_TOKEN + "." * 50)
    assert not any(piece in shown for piece in _pieces(_LONG_TOKEN))
    assert set(shown) <= {".", "*"}  # pas même un caractère du jeton
    assert ("*" in shown) is masked
    if start == EXCERPT - 25:
        assert "***" in shown


def test_extrait_jeton_plus_long_que_la_borne() -> None:
    secret = "".join(f"{n:04d}-" for n in range(100))
    shown = _excerpt(f"refus : {secret} fin", secret)
    assert shown == "refus : *** fin"


def test_extrait_jeton_repete_le_masque_raccourcit_le_texte() -> None:
    # Chaque masque raccourcit le texte : des jetons bien au-delà de la borne remontent dans
    # l'extrait. Ils doivent être masqués aussi, le dernier compris.
    shown = _excerpt(" ".join([_LONG_TOKEN] * 200))
    assert set(shown) == {"*", " "}


def test_extrait_forme_encodee_d_une_authentification_basic_coupee_par_la_borne() -> None:
    pair = f"ana:{PASSWORD}"
    encoded = base64.b64encode(pair.encode()).decode()
    shown = _excerpt("." * (EXCERPT - 10) + encoded, pair, category="api_basic")
    assert shown == "." * (EXCERPT - 10) + "***"


def test_extrait_corps_vide_court_ou_sans_secret() -> None:
    assert _excerpt("") == ""
    assert _excerpt("panne") == "panne"
    long_body = "refus de l'API ; " * 40
    assert _excerpt(long_body) == long_body[:EXCERPT]
    request = bind(parse_request({"method": "GET", "path": "/livres"}), "https://api.example.com")
    answer = _answering(long_body.encode(), 400)
    with pytest.raises(RestError) as refused:
        fetch_page(request, None, run=answer)
    assert refused.value.detail["excerpt"] == long_body[:EXCERPT]


def test_extrait_masque_d_une_reponse_non_json_aussi() -> None:
    body = ("<" + "." * (EXCERPT - 26) + _LONG_TOKEN + ">").encode()
    auth = auth_for("api_token", SecretValue(_LONG_TOKEN))
    request = bind(parse_request({"method": "GET", "path": "/livres"}), "https://api.example.com")
    expected = "<" + "." * (EXCERPT - 26) + "***>"
    for status, code in ((400, "import_rest_status"), (200, "import_rest_not_json")):
        with pytest.raises(RestError) as refused:
            fetch_page(request, auth, run=_answering(body, status))
        assert refused.value.code == code
        assert refused.value.detail["excerpt"] == expected


def test_extrait_d_un_corps_de_la_taille_maximale_reste_rapide() -> None:
    body = "." * (EXCERPT - 25) + _LONG_TOKEN + "." * (api_send.MAX_RESPONSE_BYTES - 400)
    started = time.perf_counter()
    shown = _excerpt(body)
    assert time.perf_counter() - started < 2
    assert shown == "." * (EXCERPT - 25) + "***" + "." * 22


# --- L'appel, contre le serveur local --------------------------------------------------------


def _get(api: FakeApi, path: str, **extra: Any) -> Any:
    return bind(parse_request({"method": "GET", "path": path, **extra}), api.url)


def test_appel_reussi_jeton_envoye_en_bearer(fake_api: FakeApi) -> None:
    answer = call(_get(fake_api, "/pays"), auth_for("api_token", SecretValue(TOKEN)))
    assert answer.status == 200 and answer.duration_ms >= 0
    assert answer.data == [{"code": "FR", "nom": "France"}, {"code": "BE", "nom": "Belgique"}]
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"


def test_reponse_qui_renvoie_le_secret_masquee(fake_api: FakeApi) -> None:
    answer = call(_get(fake_api, "/echo"), auth_for("api_token", SecretValue(TOKEN)))
    assert TOKEN not in answer.content
    assert answer.data["headers"]["Authorization"] == "Bearer ***"


@pytest.mark.parametrize(
    ("path", "code", "detail"),
    [
        ("/erreur", "import_rest_status", {"http_status": 500}),
        ("/interdit", "import_rest_status", {"http_status": 403}),
        ("/absent", "import_rest_status", {"http_status": 404}),
        ("/texte", "import_rest_not_json", {"http_status": 200, "content_type": "text/html"}),
    ],
)
def test_statut_hors_2xx_ou_reponse_non_json(
    fake_api: FakeApi, path: str, code: str, detail: dict[str, Any]
) -> None:
    with pytest.raises(RestError) as refused:
        call(_get(fake_api, path), auth_for("api_token", SecretValue(TOKEN)))
    assert refused.value.code == code
    assert {k: refused.value.detail[k] for k in detail} == detail
    assert TOKEN not in json.dumps(refused.value.detail)


def test_delai_depasse(fake_api: FakeApi) -> None:
    with pytest.raises(RestError) as refused:
        call(_get(fake_api, "/lent", options={"timeout_ms": 200}), None)
    assert (refused.value.code, refused.value.detail) == (
        "import_rest_timeout",
        {"timeout_ms": 200},
    )


def test_hote_injoignable(fake_api: FakeApi) -> None:
    request = bind(parse_request({"path": "/pays"}), f"http://127.0.0.1:{_closed_port()}")
    with pytest.raises(RestError) as refused:
        call(request, auth_for("api_token", SecretValue(TOKEN)))
    assert refused.value.code == "import_rest_unreachable"
    assert refused.value.detail["host"] == "127.0.0.1"
    assert "refused" in str(refused.value.detail["cause"]).lower()


# --- Opérations d'un contrat et déclaration --------------------------------------------------


def test_operations_du_contrat_preremplissent_la_requete(tmp_path: Path) -> None:
    """La requête préremplie porte le chemin de l'opération ; l'adresse complète décrite
    par le contrat est rendue à part (`url`), pour que l'écran en tire le chemin sous
    l'adresse de base de la connexion choisie."""
    create_contract(
        tmp_path,
        "CTR-PAYS",
        "API Pays",
        "v1",
        "api.yaml",
        _openapi("https://api.example.org").encode(),
    )
    contract = read_contract(tmp_path, "CTR-PAYS")
    assert contract is not None
    operations = {op["id"]: op for op in contract_operations(tmp_path, contract)}
    assert set(operations) == {"GET /pays", "PUT /pays/{code}"}
    listing = operations["GET /pays"]
    assert listing["summary"] == "Lister les pays"
    assert listing["url"] == "https://api.example.org/pays"
    assert listing["request"] == {
        "method": "GET",
        "path": "/pays",
        "query": [["limit", "20"]],
        "headers": [],
        "options": {"timeout_ms": 30000},
    }
    update = operations["PUT /pays/{code}"]["request"]
    assert update["path"] == "/pays/code"
    assert update["body"] == {"nom": "nom"}
    # La requête préremplie est valide telle quelle.
    parse_request(listing["request"])


def test_declaration_cite_la_connexion_jamais_son_secret_ni_son_adresse() -> None:
    request = document_of(parse_request({"path": "/pays"}))
    decl = ImportDeclaration(
        "pays-api",
        "Pays depuis l'API",
        "rest",
        contract="CTR-PAYS",
        operation="GET /pays",
        connection=API,
        request=request,
    )
    text = dump_declaration(decl)
    assert f"connection: {API}" in text and "operation: GET /pays" in text
    assert "path: /pays" in text
    assert "secret" not in text and "url" not in text and "http" not in text
    assert parse_declaration("pays-api", text) == decl
    assert check_declaration(decl) == []
    assert example_name("pays-api", "rest") == "pays-api.exemple.json"
    bad = ImportDeclaration("x", "X", "rest", request={"path": "pays"}, connection="Pas un slug")
    assert {p.code for p in check_declaration(bad)} == {
        "import_api_path_invalid",
        "import_api_connection_invalid",
    }
    # Une requête sans connexion ne peut partir nulle part.
    alone = ImportDeclaration("x", "X", "rest", request={"path": "/pays"})
    assert [p.code for p in check_declaration(alone)] == ["import_api_connection_required"]
    outside = ImportDeclaration("x", "X", "rest", request={"path": "/../x"}, connection=API)
    assert [(p.code, p.detail) for p in check_declaration(outside)] == [
        ("import_api_path_outside", "path")
    ]


LEGACY = """label: Depuis l'API
format: rest
secret: jeton-pays
auth:
  name: X-Cle
  location: header
request:
  method: GET
  url: https://api.example.org/pays
"""


def test_ancien_format_lu_tel_quel_et_refuse_sans_conversion() -> None:
    """Critère 7 : un fichier de l'ancien format (secret, réglages d'authentification,
    adresse complète) est lu tel quel et refusé par la vérification de la déclaration, avec
    un code nommé et ce qu'il porte ; réécrit, il reste tel quel (rien n'est converti en
    silence). Une déclaration de fichier n'est jamais concernée."""
    decl = parse_declaration("api", LEGACY)
    assert legacy_keys(decl) == ["secret", "auth", "request.url"]
    assert check_declaration(decl) == [
        Problem("connection", "import_api_legacy_format", "secret, auth, request.url")
    ]
    assert parse_declaration("api", dump_declaration(decl)) == decl
    assert "secret: jeton-pays" in dump_declaration(decl)
    only_url = parse_declaration("api", LEGACY.replace("secret: jeton-pays\n", ""))
    assert [p.detail for p in check_declaration(only_url)] == ["auth, request.url"]
    csv = parse_declaration("fichier", "label: Fichier\nformat: csv\nsecret: x\n")
    assert legacy_keys(csv) == []


# --- Par l'API : référentiel et type de la cartographie --------------------------------------

MODEL: dict[str, Any] = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "nom": {"type": "string"}},
}
PAYS_TEMPLATE = '{"code": $.code, "nom": $.nom}\n'
CARTO_TYPE = "cartographie/types/application.schema.yaml"


def test_ancien_format_refuse_a_la_validation_de_publication(tmp_path: Path) -> None:
    """Critère 7 : le journal de validation de la publication refuse l'ancien format, au
    niveau erreur, en disant ce qu'il porte."""
    (tmp_path / model_path("pays")).parent.mkdir(parents=True)
    (tmp_path / model_path("pays")).write_text(dump_model(MODEL))
    folder = tmp_path / imports_dir("pays")
    folder.mkdir(parents=True)
    (folder / "api.yaml").write_text(LEGACY)
    (folder / "api.jslt").write_text(PAYS_TEMPLATE)
    findings = ImportRule().check(tmp_path)
    assert [(f.level, f.message_code, f.args["detail"]) for f in findings] == [
        ("error", "import_api_legacy_format", "secret, auth, request.url")
    ]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path, fake_api: FakeApi) -> ApiSpace:
    """L'espace des tests, son référentiel « pays » et sa connexion d'API `api-pays` vers
    le serveur local, en jeton (Bearer)."""
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            model_path("pays"): dump_model(MODEL),
            values_path("pays"): dump_values(MODEL, [{"code": "DE", "nom": "Allemagne"}]),
            CARTO_TYPE: "title: Application\nx-archimate: ApplicationComponent\ntype: object\n",
        },
    )
    await add_api_connection(app, api_space.space_id, base_url=fake_api.url, value=TOKEN)
    return api_space


def _ref(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/referentiels/pays/imports{rest}"


def _carto(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/types/application/imports{rest}"


def _shown(path: str, connection: str = API, **request: Any) -> dict[str, Any]:
    """La connexion et la requête affichées à l'écran."""
    return {"connection": connection, "request": {"method": "GET", "path": path, **request}}


async def _declare(
    space: ApiSpace,
    base: str,
    api: FakeApi,
    path: str,
    template: str,
    connection: str = API,
    base_url: str | None = None,
) -> None:
    """Un import « API REST » : contrat déposé, opération choisie, requête préremplie dont
    le chemin est `path`, connexion d'API de l'espace choisie, template enregistré."""
    created = await space.client.post(
        base, json={"label": "Depuis l'API", "slug": "api", "format": "rest"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["paths"][2].endswith("/api.exemple.json")
    contracts = f"{space.base}/contrats-imports"
    if (await space.client.get(f"{contracts}")).json()["contracts"] == []:
        deposit = await space.client.post(
            contracts,
            json={
                "key": "CTR-PAYS",
                "name": "API Pays",
                "version": "v1",
                "filename": "api.yaml",
                "content": _openapi(api.url),
            },
        )
        assert deposit.status_code == 201, deposit.text
    listed = await space.client.get(f"{contracts}/CTR-PAYS/operations")
    assert listed.status_code == 200, listed.text
    operation = next(o for o in listed.json()["operations"] if o["id"] == "GET /pays")
    assert (operation["url"], operation["request"]["path"]) == (f"{api.url}/pays", "/pays")
    request = {**operation["request"], "path": path, "query": []}
    saved = await space.client.put(
        f"{base}/api/rest",
        json={
            "contract": "CTR-PAYS",
            "operation": "GET /pays",
            "request": request,
            "connection": connection,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["contract"], body["operation"], body["connection"]) == (
        "CTR-PAYS",
        "GET /pays",
        connection,
    )
    assert (body["connection_missing"], body["legacy"]) == (False, [])
    assert body["connection_base_url"] == (base_url or api.url)
    assert "secret" not in body and "auth" not in body
    written = await space.client.put(f"{base}/api/template", json={"template": template})
    assert written.status_code == 200, written.text


async def _draft(app: FastAPI, path: str) -> str:
    async with app.state.pool.acquire() as conn:
        content = await conn.fetchval("SELECT content FROM draft_objects WHERE path = $1", path)
    return bytes(content).decode() if content else ""


async def _everything_stored(app: FastAPI) -> str:
    """Tout ce que la base garde du brouillon et du journal, en texte."""
    async with app.state.pool.acquire() as conn:
        drafts = await conn.fetch("SELECT path, content FROM draft_objects")
        audit = await conn.fetch("SELECT * FROM audit_log")
    parts = [f"{r['path']} {bytes(r['content'] or b'').decode('utf-8', 'replace')}" for r in drafts]
    parts += [json.dumps(dict(r), default=str) for r in audit]
    return "\n".join(parts)


async def test_referentiel_tester_essai_import(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, capfd: pytest.CaptureFixture[str]
) -> None:
    """Critère 1 : contrat, opération GET, connexion d'API de l'espace (jeton), Tester (200,
    JSON dans l'aperçu), template, essai et import comme avec un fichier ; l'appel part à
    l'adresse de base de la connexion suivie du chemin, avec son secret. Le secret
    n'apparaît ni dans la déclaration, ni dans le journal, ni dans les réponses, ni dans
    les logs ; la déclaration ne porte ni secret ni adresse."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    tested = await space.client.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert (result["status"], result["count"]) == (200, 2)
    assert result["duration_ms"] >= 0
    assert result["target"] == f"GET {fake_api.url}/pays"
    assert json.loads(result["content"])[0] == {"code": "FR", "nom": "France"}
    # L'appel est parti du serveur, avec le jeton de la connexion porté par urban-http.
    assert fake_api.received[-1]["path"] == "/pays"
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    # L'aperçu lit la réponse comme un fichier JSON (envoyée en attente, puis enregistrée).
    pending = base64.b64encode(result["content"].encode()).decode()
    shown = await space.client.post(_ref(space, "/api/apercu"), json={"example": pending})
    assert shown.status_code == 200, shown.text
    assert shown.json()["count"] == 2
    assert {"path": "$.code", "kind": "string", "description": ""} in shown.json()["paths"]
    # « Enregistrer » garde la réponse comme exemple ; l'appel décrit reste dans la déclaration.
    kept = await space.client.put(
        _ref(space, "/api/exemple"),
        files={"file": ("reponse.json", result["content"].encode(), "application/json")},
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["example_size"] > 0
    assert (kept.json()["connection"], kept.json()["request"]["path"]) == (API, "/pays")
    assert json.loads(await _draft(app, "referentiels/pays/imports/api.exemple.json"))[1] == {
        "code": "BE",
        "nom": "Belgique",
    }

    trial = await space.client.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    assert (trial.json()["new"], trial.json()["errors"]) == (2, 0)
    calls = len(fake_api.received)
    done = await space.client.post(_ref(space, "/api/import"))
    assert done.status_code == 200, done.text
    assert (done.json()["new"], done.json()["file"]) == (2, f"GET {fake_api.url}/pays")
    assert len(fake_api.received) == calls + 1  # l'import a refait l'appel
    values = (await space.client.get(f"{space.base}/referentiels/pays/valeurs")).json()["values"]
    assert {v["code"] for v in values} == {"DE", "FR", "BE"}

    # La déclaration enregistrée cite la connexion et le chemin : ni secret, ni adresse.
    declaration = await _draft(app, "referentiels/pays/imports/api.yaml")
    assert f"connection: {API}" in declaration and "contract: CTR-PAYS" in declaration
    assert "path: /pays" in declaration
    assert TOKEN not in declaration and "secret" not in declaration
    assert "127.0.0.1" not in declaration and "url" not in declaration
    # Ni le brouillon, ni le journal, ni les réponses d'API, ni les logs.
    stored = await _everything_stored(app)
    assert "referentiel_import" in stored and TOKEN not in stored
    detail = await space.client.get(_ref(space, "/api"))
    assert (detail.json()["connection_label"], detail.json()["connection_missing"]) == (
        "API Pays",
        False,
    )
    for answer in (tested, trial, done, detail):
        assert TOKEN not in answer.text
    logs = capfd.readouterr()
    assert "import_rest_call" in logs.out + logs.err
    assert TOKEN not in logs.out + logs.err


async def test_adresse_de_base_avec_un_chemin(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi
) -> None:
    """L'adresse de base d'une connexion peut avoir un chemin : le chemin de l'import s'y
    ajoute (`<serveur>/v1` + `/livres`)."""
    await add_api_connection(
        app, space.space_id, slug="api-v1", base_url=f"{fake_api.url}/v1/", value=TOKEN
    )
    await _declare(
        space,
        _ref(space),
        fake_api,
        "/livres",
        PAYS_TEMPLATE,
        connection="api-v1",
        base_url=f"{fake_api.url}/v1",
    )
    tested = await space.client.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    assert tested.json()["target"] == f"GET {fake_api.url}/v1/livres"
    assert fake_api.received[-1]["path"] == "/v1/livres"
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    done = await space.client.post(_ref(space, "/api/import"))
    assert (done.status_code, done.json()["new"]) == (200, 1)


async def test_type_de_cartographie_tester_essai_import(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi
) -> None:
    """Critère 2 : même chose sur un type de la cartographie (réponse objet → une ligne,
    le template prend la liste)."""
    await _declare(
        space,
        _carto(space),
        fake_api,
        "/applications",
        '{"cle": $.items[0].cle, "nom": $.items[0].nom}',
    )
    tested = await space.client.post(_carto(space, "/api/rest/tester"))
    assert (tested.status_code, tested.json()["count"]) == (200, 1)
    trial = await space.client.post(
        _carto(space, "/api/essai"),
        json={"template": '{"cle": $.items[0].cle, "nom": $.items[0].nom}'},
    )
    assert (trial.json()["new"], trial.json()["errors"]) == (1, 0)
    done = await space.client.post(_carto(space, "/api/import"))
    assert done.status_code == 200, done.text
    fiche = await space.client.get(f"{space.base}/cartographie/objets/application/APP-01")
    assert fiche.json()["name"] == "Facturation"
    assert TOKEN not in await _everything_stored(app)


async def test_requete_affichee_non_enregistree(space: ApiSpace, fake_api: FakeApi) -> None:
    """Tester, l'essai et l'import appliquent la requête affichée sans l'enregistrer."""
    await _declare(space, _ref(space), fake_api, "/erreur", PAYS_TEMPLATE)
    shown = _shown("/pays")
    tested = await space.client.post(_ref(space, "/api/rest/tester"), json=shown)
    assert tested.status_code == 200, tested.text
    trial = await space.client.post(
        _ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE, "rest": shown}
    )
    assert trial.json()["new"] == 2
    done = await space.client.post(_ref(space, "/api/import"), data={"rest": json.dumps(shown)})
    assert done.status_code == 200, done.text
    assert done.json()["new"] == 2
    assert (await space.client.get(_ref(space, "/api"))).json()["request"]["path"] == "/erreur"


async def test_champ_json_d_un_formulaire_avec_nombre_non_fini_refuse(
    space: ApiSpace, fake_api: FakeApi
) -> None:
    """Décision de Gael (ticket c2fd0ee1) : un champ de formulaire qui porte du JSON (`rest`,
    `reading`) suit la règle du corps des requêtes ; rien n'est importé."""
    await _declare(space, _ref(space), fake_api, "/erreur", PAYS_TEMPLATE)
    shown = {**_shown("/pays"), "pagination": {"page_size": float("nan")}}
    text = json.dumps(shown)
    assert "NaN" in text
    for path, form_field in (("/api/import", "rest"), ("/api/erreurs.csv", "rest")):
        answer = await space.client.post(_ref(space, path), data={form_field: text})
        assert answer.status_code == 422, (path, answer.text)
        assert answer.json()["error_args"]["problems"] == [
            {"field": form_field, "type": "json_number_not_finite"}
        ]
    answer = await space.client.post(
        _ref(space, "/api/import"), data={"reading": '{"skip": Infinity}'}
    )
    assert answer.status_code == 422, answer.text
    assert answer.json()["error_args"]["problems"][0]["field"] == "reading"


@pytest.mark.parametrize(
    ("path", "code", "arg"),
    [
        ("/erreur", "import_rest_status", ("http_status", 500)),
        ("/texte", "import_rest_not_json", ("content_type", "text/html")),
    ],
)
async def test_appel_en_echec_rien_n_est_importe(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, path: str, code: str, arg: tuple[str, Any]
) -> None:
    """Critère 5 : statut 4xx/5xx, réponse non JSON : message avec le statut ou la cause,
    rien n'est importé ni journalisé."""
    await _declare(space, _ref(space), fake_api, path, PAYS_TEMPLATE)
    for answer in (
        await space.client.post(_ref(space, "/api/rest/tester")),
        await space.client.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE}),
        await space.client.post(_ref(space, "/api/import")),
    ):
        assert answer.status_code == 502, answer.text
        assert answer.json()["error"] == code
        assert answer.json()["error_args"][arg[0]] == arg[1]
    values = (await space.client.get(f"{space.base}/referentiels/pays/valeurs")).json()["values"]
    assert [v["code"] for v in values] == ["DE"]
    async with app.state.pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM audit_log WHERE object_type = 'referentiel_import'"
            )
            == 0
        )


async def test_delai_et_hote_injoignable_par_l_api(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi
) -> None:
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    slow = _shown("/lent", options={"timeout_ms": 200})
    timed_out = await space.client.post(_ref(space, "/api/rest/tester"), json=slow)
    assert (timed_out.status_code, timed_out.json()["error"]) == (502, "import_rest_timeout")
    await add_api_connection(
        app,
        space.space_id,
        slug="api-fermee",
        base_url=f"http://127.0.0.1:{_closed_port()}",
        mode="none",
    )
    nowhere = _shown("/pays", connection="api-fermee")
    unreachable = await space.client.post(_ref(space, "/api/rest/tester"), json=nowhere)
    assert unreachable.json()["error"] == "import_rest_unreachable"
    assert unreachable.json()["error_args"]["cause"]


async def test_requete_mal_formee_refusee(space: ApiSpace, fake_api: FakeApi) -> None:
    """Critère 6 (côté serveur) : une requête mal formée n'est ni enregistrée ni appelée."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    calls = len(fake_api.received)
    for bad, code, field_ in (
        (_shown("pas un chemin"), "import_api_path_invalid", "path"),
        (
            {"connection": API, "request": {"url": f"{fake_api.url}/pays"}},
            "import_rest_request_invalid",
            "url",
        ),
        (
            _shown("/pays", headers={"Authorization": "Bearer x"}),
            "import_rest_authorization_header",
            "Authorization",
        ),
    ):
        saved = await space.client.put(_ref(space, "/api/rest"), json=bad)
        assert (saved.status_code, saved.json()["error"]) == (400, code), bad
        assert saved.json()["error_args"]["field"] == field_
        tested = await space.client.post(_ref(space, "/api/rest/tester"), json=bad)
        assert (tested.status_code, tested.json()["error"]) == (400, code), bad
    # Une requête sans connexion ne peut partir nulle part.
    alone = await space.client.put(_ref(space, "/api/rest"), json=_shown("/pays", connection=""))
    assert (alone.status_code, alone.json()["error"]) == (400, "import_api_connection_required")
    bad_slug = await space.client.put(
        _ref(space, "/api/rest"), json=_shown("/pays", connection="Pas un slug")
    )
    assert bad_slug.json()["error"] == "import_api_connection_invalid"
    # Les anciennes clés (secret, réglages d'authentification) ne sont plus acceptées.
    for legacy in ({"secret": "jeton-pays"}, {"auth": {"name": "cle"}}):
        refused = await space.client.put(_ref(space, "/api/rest"), json={**_shown("/a"), **legacy})
        assert refused.status_code == 422, refused.text
    assert len(fake_api.received) == calls
    assert (await space.client.get(_ref(space, "/api"))).json()["request"]["path"] == "/pays"


# --- Confinement sous l'adresse de base (ticket 06e4a2f2, critère 3) --------------------------


def elsewhere(api: FakeApi) -> str:
    """Une autre origine que celle de la connexion (autre nom d'hôte), servie par le même
    faux serveur : si une requête y partait, `api.received` le montrerait."""
    return api.url.replace("127.0.0.1", "localhost")


async def test_chemin_qui_sortirait_de_l_adresse_de_base_refuse_avant_tout_appel(
    space: ApiSpace, fake_api: FakeApi
) -> None:
    """Critère 3 : un chemin qui commence par `//`, une adresse complète, `..` au-dessus du
    chemin de base, même encodés, sont refusés avec un code nommé : ni enregistrés, ni
    testés, ni essayés, ni importés. Rien ne part."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    other = elsewhere(fake_api)
    calls = len(fake_api.received)
    for path in (
        f"//{other.split('://', 1)[1]}/pays",
        "//autre.example.org/x",
        "https://autre.example.org/x",
        f"{other}/pays",
        "/../../x",
        "/%2e%2e/x",
        "/..%2fx",
        "/%252e%252e/x",
        "/%2F%2Fautre.example.org/x",
        "/a\\b",
    ):
        shown = _shown(path)
        saved = await space.client.put(_ref(space, "/api/rest"), json=shown)
        assert (saved.status_code, saved.json()) == (
            400,
            {"error": "import_api_path_outside", "error_args": {"field": "path"}},
        ), path
        for answer in (
            await space.client.post(_ref(space, "/api/rest/tester"), json=shown),
            await space.client.post(
                _ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE, "rest": shown}
            ),
            await space.client.post(
                _ref(space, "/api/erreurs.csv"), data={"rest": json.dumps(shown)}
            ),
            await space.client.post(_ref(space, "/api/import"), data={"rest": json.dumps(shown)}),
        ):
            assert (answer.status_code, answer.json()["error"]) == (
                400,
                "import_api_path_outside",
            ), path
    assert len(fake_api.received) == calls
    assert (await space.client.get(_ref(space, "/api"))).json()["request"]["path"] == "/pays"


async def test_chemin_hors_base_ecrit_dans_un_fichier_publie_refuse(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi
) -> None:
    """Critère 3, par un fichier publié hors d'Ossie : le chemin qui sortirait de l'adresse
    de base est refusé à la lecture de la déclaration, avant tout appel."""
    folder = imports_dir("pays")
    decl = ImportDeclaration(
        "api", "Depuis l'API", "rest", connection=API, request={"path": "/%2e%2e/admin"}
    )
    forge_edit(
        space,
        {f"{folder}/api.yaml": dump_declaration(decl), f"{folder}/api.jslt": PAYS_TEMPLATE},
    )
    calls = len(fake_api.received)
    for answer in (
        await space.client.post(_ref(space, "/api/rest/tester")),
        await space.client.post(_ref(space, "/api/import")),
    ):
        assert (answer.status_code, answer.json()["error"]) == (400, "import_api_path_outside")
    assert len(fake_api.received) == calls


# --- La connexion d'API de l'espace (ticket 06e4a2f2) -----------------------------------------


async def test_connexion_d_une_autre_categorie_que_l_api_refusee(
    space: ApiSpace, fake_api: FakeApi
) -> None:
    """La forge de l'espace (connexion `github`, son jeton) n'est pas une connexion d'API :
    l'import qui la citerait est refusé comme une connexion absente de l'espace, et le
    jeton de forge ne part jamais vers l'adresse d'un import."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    calls = len(fake_api.received)
    shown = _shown("/pays", connection="github")
    refused = await space.client.post(_ref(space, "/api/rest/tester"), json=shown)
    assert (refused.status_code, refused.json()) == (
        409,
        {"error": "import_api_connection_not_in_space", "error_args": {"connection": "github"}},
    )
    saved = await space.client.put(_ref(space, "/api/rest"), json=shown)
    assert (saved.status_code, saved.json()["error"]) == (409, "import_api_connection_not_in_space")
    assert len(fake_api.received) == calls


async def test_connexion_basic_par_l_api(app: FastAPI, space: ApiSpace, fake_api: FakeApi) -> None:
    await add_api_connection(
        app,
        space.space_id,
        slug="basic-pays",
        base_url=fake_api.url,
        mode="basic",
        value=f"ana:{PASSWORD}",
    )
    await _declare(space, _ref(space), fake_api, "/echo", PAYS_TEMPLATE)
    tested = await space.client.post(
        _ref(space, "/api/rest/tester"), json=_shown("/echo", connection="basic-pays")
    )
    assert tested.status_code == 200, tested.text
    encoded = base64.b64encode(f"ana:{PASSWORD}".encode()).decode()
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Basic {encoded}"
    # L'API renvoie l'en-tête reçu : masqué dans la réponse rendue à l'écran.
    assert encoded not in tested.text and PASSWORD not in tested.text
    assert json.loads(tested.json()["content"])["headers"]["Authorization"] == "Basic ***"


async def test_connexion_supprimee_ni_essai_ni_import(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi
) -> None:
    """Connexion supprimée alors que l'import n'est pas publié (rien ne la cite encore) :
    l'import le signale ; ni Tester, ni l'essai, ni l'import ne partent."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    apis = f"/api/spaces/{space.space_id}/connections"
    listed = (await space.client.get(apis)).json()["apis"]
    assert [(a["slug"], a["used_by_imports"]) for a in listed] == [(API, 0)]
    removed = await space.client.delete(f"{apis}/apis/{listed[0]['id']}")
    assert removed.status_code == 204, removed.text
    detail = (await space.client.get(_ref(space, "/api"))).json()
    assert (detail["connection"], detail["connection_missing"]) == (API, True)
    calls = len(fake_api.received)
    for answer in (
        await space.client.post(_ref(space, "/api/rest/tester")),
        await space.client.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE}),
        await space.client.post(_ref(space, "/api/import")),
    ):
        assert answer.status_code == 409, answer.text
        assert answer.json() == {
            "error": "import_api_connection_not_in_space",
            "error_args": {"connection": API},
        }
    assert len(fake_api.received) == calls
    values = (await space.client.get(f"{space.base}/referentiels/pays/valeurs")).json()["values"]
    assert [v["code"] for v in values] == ["DE"]


IMPORT_CAPS = ["spaces:read", "referentiels:read", "referentiels:write"]
Person = Callable[[str], Awaitable[AsyncClient]]


@pytest.fixture
async def person(app: FastAPI) -> AsyncIterator[Person]:
    """Ouvre la session d'une personne qui importe, sans déclarer de sources ni
    administrer l'espace."""
    opened: list[AsyncClient] = []

    async def _person(email: str) -> AsyncClient:
        await create_plain_user(app, email, PASSWORD)
        async with app.state.pool.acquire() as conn:
            profile = await conn.fetchval(
                "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
                email,
                IMPORT_CAPS,
            )
            await conn.execute("UPDATE users SET profile_id = $2 WHERE email = $1", email, profile)
        http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        opened.append(http)
        await login(http, email, PASSWORD)
        return http

    yield _person
    for http in opened:
        await http.aclose()


async def _caps(app: FastAPI, email: str, caps: list[str]) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE profiles SET capabilities = $2 WHERE name = $1", email, caps)


async def _publish(app: FastAPI, space: ApiSpace, email: str | None = None) -> None:
    """Pose sur la branche le brouillon de l'administrateur (ou de `email`) : les autres
    personnes voient alors l'import."""
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT o.path, o.content FROM draft_objects o JOIN drafts d ON d.id = o.draft_id "
            "JOIN users u ON u.id = d.user_id WHERE o.content IS NOT NULL "
            "AND CASE WHEN $1::text IS NULL THEN u.is_bootstrap ELSE u.email = $1 END",
            email,
        )
    assert rows
    forge_edit(space, {r["path"]: bytes(r["content"]).decode() for r in rows})


async def _index_published(app: FastAPI, space: ApiSpace) -> None:
    """Indexe la branche publiée, comme le travailleur de fond après une publication."""
    async with app.state.pool.acquire() as conn:
        view = ViewKey(uuid.UUID(space.space_id), uuid.UUID(space.branch_id), None)
        await request_pass(conn, view, PUBLISH)
    await run_passes(app)


def _choice_forbidden() -> dict[str, Any]:
    return {"error": "import_api_connection_choice_forbidden", "error_args": {}}


def _write_required() -> dict[str, Any]:
    return {"error": "import_api_call_write_required", "error_args": {}}


async def test_connexion_de_l_espace_servie_a_qui_importe_sans_voir_son_secret(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """L'import publié tourne pour Ana, qui l'importe sans déclarer de sources : la connexion
    de l'espace part avec son secret, qu'Ana ne voit jamais. Choisir une autre connexion
    exige `sources:declare` (ou d'administrer l'espace), vérifié avant tout appel."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await add_api_connection(
        app, space.space_id, slug="api-autre", base_url=fake_api.url, mode="none"
    )
    await _publish(app, space)
    ana = await person("ana@example.org")
    detail = await ana.get(_ref(space, "/api"))
    assert (detail.json()["connection"], detail.json()["connection_missing"]) == (API, False)
    tested = await ana.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    trial = await ana.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    done = await ana.post(_ref(space, "/api/import"))
    assert (done.status_code, done.json()["new"]) == (200, 2)
    for answer in (detail, tested, trial, done):
        assert TOKEN not in answer.text

    calls = len(fake_api.received)
    other = _shown("/pays", connection="api-autre")
    for answer in (
        await ana.post(_ref(space, "/api/rest/tester"), json=other),
        await ana.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE, "rest": other}),
        await ana.post(_ref(space, "/api/erreurs.csv"), data={"rest": json.dumps(other)}),
        await ana.post(_ref(space, "/api/import"), data={"rest": json.dumps(other)}),
        await ana.put(_ref(space, "/api/rest"), json=other),
    ):
        assert (answer.status_code, answer.json()) == (403, _choice_forbidden())
    assert len(fake_api.received) == calls
    assert (await ana.get(_ref(space, "/api"))).json()["connection"] == API

    # Avec `sources:declare`, Ana choisit la connexion.
    await _caps(app, "ana@example.org", [*IMPORT_CAPS, "sources:declare"])
    chosen = await ana.put(_ref(space, "/api/rest"), json=other)
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["connection"] == "api-autre"
    tested = await ana.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    assert "Authorization" not in fake_api.received[-1]["headers"]


async def test_connexion_d_api_vue_et_testee_par_qui_declare_des_sources_sans_la_gerer(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Qui déclare des sources dans l'espace voit ses connexions d'API et les teste, sans
    jamais lire le secret ; les créer, les modifier et les supprimer reste à qui administre
    l'espace. Qui ne fait qu'importer ne les liste ni ne les teste."""
    base = f"/api/spaces/{space.space_id}/connections"
    listed = await space.client.get(base)
    found = next(c for c in listed.json()["apis"] if c["slug"] == API)
    test_url = f"{base}/apis/{found['id']}/test"
    ana = await person("ana@example.org")
    calls = len(fake_api.received)
    assert (await ana.get(base)).status_code == 403
    assert (await ana.post(test_url)).status_code == 403
    assert len(fake_api.received) == calls

    await _caps(app, "ana@example.org", [*IMPORT_CAPS, "sources:declare"])
    seen = await ana.get(base)
    assert seen.status_code == 200, seen.text
    assert seen.json()["can_manage"] is False
    shown = next(c for c in seen.json()["apis"] if c["slug"] == API)
    assert (shown["base_url"], shown["auth_mode"], shown["has_secret"]) == (
        fake_api.url,
        "bearer",
        True,
    )
    tested = await ana.post(test_url)
    assert tested.status_code == 200, tested.text
    assert tested.json()["last_status"] == "valid"
    # Le test n'appelle que l'adresse de base, avec le secret de la connexion.
    assert fake_api.received[-1]["path"] == "/"
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    for answer in (seen, tested):
        assert TOKEN not in answer.text

    edited = {"label": "Autre", "base_url": fake_api.url, "auth_mode": "none"}
    for answer in (
        await ana.post(f"{base}/apis", json={**edited, "slug": "api-ana"}),
        await ana.put(f"{base}/apis/{found['id']}", json=edited),
        await ana.delete(f"{base}/apis/{found['id']}"),
    ):
        assert answer.status_code == 403, answer.text
    after = await space.client.get(base)
    assert [(c["slug"], c["label"]) for c in after.json()["apis"]] == [(API, found["label"])]


async def test_connexion_d_un_autre_espace_refusee_quel_que_soit_le_chemin_du_fichier(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Critère 6 : un fichier de l'espace A qui cite une connexion de l'espace B, publié
    hors d'Ossie : l'import le signale, et rien ne part, ni pour Ana ni pour
    l'administrateur. La connexion de B ne se choisit pas non plus dans A."""
    async with app.state.pool.acquire() as conn:
        like = await conn.fetchval("SELECT id FROM connections WHERE space_id IS NULL LIMIT 1")
        space_b = await insert_space(conn, name="autre", like=like, repo_url=f"{space.url}-autre")
    await add_api_connection(
        app, space_b, slug="api-b", base_url=elsewhere(fake_api), value="jeton-de-b-0909"
    )
    folder = imports_dir("pays")
    decl = ImportDeclaration(
        "api",
        "Depuis l'API",
        "rest",
        connection="api-b",
        request=request_document("GET", "/pays"),
    )
    forge_edit(
        space,
        {f"{folder}/api.yaml": dump_declaration(decl), f"{folder}/api.jslt": PAYS_TEMPLATE},
    )
    ana = await person("ana@example.org")
    refused = {"error": "import_api_connection_not_in_space", "error_args": {"connection": "api-b"}}
    calls = len(fake_api.received)
    for http in (ana, space.client):
        detail = (await http.get(_ref(space, "/api"))).json()
        assert (detail["connection"], detail["connection_missing"]) == ("api-b", True)
        assert detail["connection_base_url"] is None
        for answer in (
            await http.post(_ref(space, "/api/rest/tester")),
            await http.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE}),
            await http.post(_ref(space, "/api/erreurs.csv")),
            await http.post(_ref(space, "/api/import")),
        ):
            assert (answer.status_code, answer.json()) == (409, refused)
    chosen = await space.client.put(
        _ref(space, "/api/rest"), json=_shown("/pays", connection="api-b")
    )
    assert (chosen.status_code, chosen.json()) == (409, refused)
    assert len(fake_api.received) == calls


async def test_connexion_citee_par_un_import_publie_ne_se_supprime_pas(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi
) -> None:
    """Critère 8 : la connexion d'API citée par un import publié de l'espace ne se
    supprime pas ; le refus nomme les imports. La liste des connexions dit combien
    d'imports la citent. Plus citée, elle se supprime."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await _publish(app, space)
    await _index_published(app, space)
    async with app.state.pool.acquire() as conn:
        branch = await conn.fetchval(
            "SELECT label FROM space_branches WHERE id = $1", uuid.UUID(space.branch_id)
        )
    apis = f"/api/spaces/{space.space_id}/connections"
    listed = (await space.client.get(apis)).json()["apis"]
    assert [(a["slug"], a["used_by_imports"]) for a in listed] == [(API, 1)]
    refused = await space.client.delete(f"{apis}/apis/{listed[0]['id']}")
    assert (refused.status_code, refused.json()) == (
        409,
        {
            "error": "connection_used_by_imports",
            "error_args": {"count": 1, "imports": f"pays / Depuis l'API ({branch})"},
        },
    )
    assert (await space.client.post(_ref(space, "/api/rest/tester"))).status_code == 200

    # L'import publié cite une autre connexion : la première se supprime.
    await add_api_connection(
        app, space.space_id, slug="api-autre", base_url=fake_api.url, mode="none"
    )
    moved = await space.client.put(_ref(space, "/api/rest"), json=_shown("/pays", "api-autre"))
    assert moved.status_code == 200, moved.text
    await _publish(app, space)
    await _index_published(app, space)
    removed = await space.client.delete(f"{apis}/apis/{listed[0]['id']}")
    assert removed.status_code == 204, removed.text


# --- L'ancien format (secret, adresse complète, réglages d'authentification) ------------------


async def _legacy_published(app: FastAPI, space: ApiSpace, api: FakeApi) -> str:
    """Un import de l'ancien format publié hors d'Ossie : il cite le secret « jeton-pays »
    (un secret de l'application) et l'adresse complète de l'API. Rend son texte."""
    secret = await space.client.post(
        "/api/secrets",
        json={"slug": "jeton-pays", "label": "Jeton", "category": "api_token", "value": TOKEN},
    )
    assert secret.status_code == 201, secret.text
    text = LEGACY.replace("https://api.example.org", api.url).replace(
        "auth:\n  name: X-Cle\n  location: header\n", ""
    )
    folder = imports_dir("pays")
    forge_edit(space, {f"{folder}/api.yaml": text, f"{folder}/api.jslt": PAYS_TEMPLATE})
    return text


async def test_ancien_format_refuse_a_la_lecture_et_converti_par_un_geste_explicite(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Critère 7 : un fichier de l'ancien format publié est lu, signalé (ce qu'il porte),
    et refusé par Tester, l'essai, le compte rendu et l'import, avec un code nommé ; rien ne
    part. Toute autre modification de l'import est refusée. Seul l'enregistrement de la
    requête avec une connexion de l'espace le réécrit au nouveau format, par qui peut
    choisir une connexion."""
    await _legacy_published(app, space, fake_api)
    ana = await person("ana@example.org")
    refused = {
        "error": "import_api_legacy_format",
        "error_args": {"slug": "api", "keys": "secret, request.url"},
    }
    calls = len(fake_api.received)
    for http in (space.client, ana):
        detail = (await http.get(_ref(space, "/api"))).json()
        assert (detail["legacy"], detail["connection"]) == (["secret", "request.url"], "")
        assert "secret" not in detail
        for answer in (
            await http.post(_ref(space, "/api/rest/tester")),
            await http.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE}),
            await http.post(_ref(space, "/api/erreurs.csv")),
            await http.post(_ref(space, "/api/import")),
        ):
            assert (answer.status_code, answer.json()) == (409, refused)
    assert len(fake_api.received) == calls
    edited = await space.client.put(_ref(space, "/api/template"), json={"template": "{}"})
    assert (edited.status_code, edited.json()["error"]) == (400, "import_invalid")
    assert [p["code"] for p in edited.json()["error_args"]["problems"]] == [
        "import_api_legacy_format"
    ]

    # Ana importe sans pouvoir choisir de connexion : elle ne le convertit pas.
    converted = _shown("/pays")
    assert (await ana.put(_ref(space, "/api/rest"), json=converted)).json() == _choice_forbidden()
    saved = await space.client.put(_ref(space, "/api/rest"), json=converted)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["legacy"], saved.json()["connection"]) == ([], API)
    declaration = await _draft(app, "referentiels/pays/imports/api.yaml")
    assert "secret" not in declaration and "url" not in declaration
    assert (await space.client.post(_ref(space, "/api/rest/tester"))).status_code == 200


# --- Droit d'écriture pour un appel modifié (décision de Gael, tickets 1491e6ba et 5172f09c) --
#
# « Tester », l'essai et le compte rendu d'erreurs exigent le droit d'écriture quand la requête
# envoyée diffère de la requête enregistrée ; la requête enregistrée se teste en lecture.


async def _published_import(
    app: FastAPI, space: ApiSpace, api: FakeApi, person: Person
) -> AsyncClient:
    """L'import publié ; rend la session d'Ana en lecture seule."""
    await _declare(space, _ref(space), api, "/pays", PAYS_TEMPLATE)
    await _publish(app, space)
    ana = await person("ana@example.org")
    await _caps(app, "ana@example.org", ["spaces:read", "referentiels:read"])
    return ana


async def test_lecture_seule_teste_la_requete_enregistree(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """La requête enregistrée, sans corps ou renvoyée telle que l'écran l'a reçue (l'écran
    envoie toujours la requête affichée), se teste, s'essaie et donne son compte rendu avec
    le seul droit de lecture."""
    ana = await _published_import(app, space, fake_api, person)
    detail = (await ana.get(_ref(space, "/api"))).json()
    echoed = {
        "contract": detail["contract"],
        "operation": detail["operation"],
        "connection": detail["connection"],
        "request": detail["request"],
        "pagination": detail["pagination"],
    }
    for body in (None, echoed):
        tested = await ana.post(_ref(space, "/api/rest/tester"), json=body)
        assert tested.status_code == 200, tested.text
    trial = await ana.post(
        _ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE, "rest": echoed}
    )
    assert trial.status_code == 200, trial.text
    report = await ana.post(_ref(space, "/api/erreurs.csv"), data={"rest": json.dumps(echoed)})
    assert report.status_code == 200, report.text


async def test_lecture_seule_appel_modifie_exige_le_droit_d_ecriture(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Un autre chemin, une autre méthode, un en-tête, une autre connexion ou aucune :
    refus nommé (403 `import_api_call_write_required`) avant tout appel, par Tester,
    l'essai et le compte rendu."""
    ana = await _published_import(app, space, fake_api, person)
    await add_api_connection(
        app, space.space_id, slug="api-autre", base_url=fake_api.url, mode="none"
    )
    detail = (await ana.get(_ref(space, "/api"))).json()
    base = {"request": detail["request"], "connection": API}
    request = detail["request"]
    variants = [
        {**base, "request": {**request, "path": "/applications"}},
        {**base, "request": {**request, "method": "POST"}},
        {**base, "request": {**request, "headers": [["X-Essai", "1"]]}},
        {**base, "connection": "api-autre"},
        {**base, "connection": ""},
    ]
    calls = len(fake_api.received)
    for shown in variants:
        tested = await ana.post(_ref(space, "/api/rest/tester"), json=shown)
        assert (tested.status_code, tested.json()) == (403, _write_required()), shown
    moved = variants[0]
    trial = await ana.post(
        _ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE, "rest": moved}
    )
    assert (trial.status_code, trial.json()) == (403, _write_required())
    report = await ana.post(_ref(space, "/api/erreurs.csv"), data={"rest": json.dumps(moved)})
    assert (report.status_code, report.json()) == (403, _write_required())
    assert len(fake_api.received) == calls


async def test_droit_d_ecriture_teste_un_appel_modifie(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Avec le droit d'écriture, l'appel modifié part, sur la connexion enregistrée."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await _publish(app, space)
    ana = await person("ana@example.org")
    shown = _shown("/pays", query=[["essai", "1"]])
    tested = await ana.post(_ref(space, "/api/rest/tester"), json=shown)
    assert tested.status_code == 200, tested.text
    assert fake_api.received[-1]["path"].endswith("essai=1")
