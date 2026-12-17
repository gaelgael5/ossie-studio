"""Format d'import « API REST » (ticket docflow cca4fc61, epic « Imports par API ») :
choix du contrat et du secret, requête JSON au format d'urban-http, Tester vers l'aperçu,
essai et import qui refont l'appel. L'appel part toujours du serveur ; le secret n'en
sort jamais (ni déclaration, ni journal, ni réponses d'API, ni logs).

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

from ossie_studio.crypto import SecretValue
from ossie_studio.doc_index.queue import PUBLISH, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.imports import api_send
from ossie_studio.imports.contracts import create_contract, read_contract
from ossie_studio.imports.declaration import (
    ImportDeclaration,
    check_declaration,
    dump_declaration,
    example_name,
    parse_declaration,
)
from ossie_studio.imports.rest import (
    RestError,
    auth_for,
    call,
    contract_operations,
    scrub,
    secret_forms,
    to_model,
)
from ossie_studio.imports.rest_request import RestRequestError, document_of, parse_request
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.secretstore.usage_targets import db_settle_secret_targets
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space, run_passes

TOKEN = "jeton-ultra-secret-4242"
PASSWORD = "mdp-tres-secret-77"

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
            "url": "https://api.exemple.fr/pays",
            "query": {"limit": 20, "actif": True},
            "headers": [["Accept", "application/json"]],
            "options": {"timeout_ms": 5000},
        }
    )
    assert request.method == "GET"
    assert request.query == (("limit", "20"), ("actif", "true"))
    assert document_of(request) == {
        "method": "GET",
        "url": "https://api.exemple.fr/pays",
        "query": [["limit", "20"], ["actif", "true"]],
        "headers": [["Accept", "application/json"]],
        "options": {"timeout_ms": 5000},
    }


@pytest.mark.parametrize(
    ("data", "code", "field_"),
    [
        ([], "import_rest_request_invalid", ""),
        ({"url": "ftp://x/y"}, "import_rest_request_invalid", "url"),
        ({"url": "pays"}, "import_rest_request_invalid", "url"),
        ({"method": "BREW", "url": "https://a.fr"}, "import_rest_request_invalid", "method"),
        ({"url": "https://a.fr", "cookies": "x"}, "import_rest_request_invalid", "cookies"),
        ({"url": "https://a.fr", "headers": [["A"]]}, "import_rest_request_invalid", "headers[0]"),
        # Les options d'urban-http qui lisent des fichiers ou détournent l'appel : refusées.
        (
            {"url": "https://a.fr", "options": {"client_cert": "/etc/x"}},
            "import_rest_request_invalid",
            "options.client_cert",
        ),
        (
            {"url": "https://a.fr", "options": {"timeout_ms": 0}},
            "import_rest_request_invalid",
            "options.timeout_ms",
        ),
        # L'authentification vient du secret, jamais d'un en-tête écrit en clair.
        (
            {"url": "https://a.fr", "headers": {"Authorization": "Bearer x"}},
            "import_rest_authorization_header",
            "Authorization",
        ),
    ],
)
def test_requete_json_mal_formee(data: Any, code: str, field_: str) -> None:
    with pytest.raises(RestRequestError) as refused:
        parse_request(data)
    assert (refused.value.code, refused.value.field) == (code, field_)


def test_modele_urban_http_parametres_dans_l_url_et_corps_json() -> None:
    request = parse_request(
        {
            "method": "POST",
            "url": "https://api.exemple.fr/pays?v=1",
            "query": [["limit", "20"]],
            "body": {"nom": "France"},
        }
    )
    model = to_model(request, auth_for("api_token", SecretValue(TOKEN)))
    assert model.url == "https://api.exemple.fr/pays?v=1&limit=20"
    assert model.header("Content-Type") == "application/json"
    assert model.body.text == '{"nom": "France"}'
    assert (model.auth.kind, model.auth.token) == ("bearer", TOKEN)
    assert model.options.follow_redirects is False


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


# --- L'appel, contre le serveur local --------------------------------------------------------


def _get(api: FakeApi, path: str, **extra: Any) -> Any:
    return parse_request({"method": "GET", "url": f"{api.url}{path}", **extra})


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
    request = parse_request({"url": f"http://127.0.0.1:{_closed_port()}/pays"})
    with pytest.raises(RestError) as refused:
        call(request, auth_for("api_token", SecretValue(TOKEN)))
    assert refused.value.code == "import_rest_unreachable"
    assert refused.value.detail["host"] == "127.0.0.1"
    assert "refused" in str(refused.value.detail["cause"]).lower()


# --- Opérations d'un contrat et déclaration --------------------------------------------------


def test_operations_du_contrat_preremplissent_la_requete(tmp_path: Path) -> None:
    create_contract(
        tmp_path, "CTR-PAYS", "API Pays", "v1", "api.yaml", _openapi("https://api.pays.fr").encode()
    )
    contract = read_contract(tmp_path, "CTR-PAYS")
    assert contract is not None
    operations = {op["id"]: op for op in contract_operations(tmp_path, contract)}
    assert set(operations) == {"GET /pays", "PUT /pays/{code}"}
    listing = operations["GET /pays"]
    assert listing["summary"] == "Lister les pays"
    assert listing["request"] == {
        "method": "GET",
        "url": "https://api.pays.fr/pays",
        "query": [["limit", "20"]],
        "headers": [],
        "options": {"timeout_ms": 30000},
    }
    update = operations["PUT /pays/{code}"]["request"]
    assert update["url"] == "https://api.pays.fr/pays/code"
    assert update["body"] == {"nom": "nom"}
    # La requête préremplie est valide telle quelle.
    parse_request(listing["request"])


def test_declaration_garde_la_reference_du_secret_jamais_sa_valeur() -> None:
    request = document_of(parse_request({"url": "https://api.pays.fr/pays"}))
    decl = ImportDeclaration(
        "pays-api",
        "Pays depuis l'API",
        "rest",
        contract="CTR-PAYS",
        operation="GET /pays",
        request=request,
        secret="jeton-pays",
    )
    text = dump_declaration(decl)
    assert "secret: jeton-pays" in text and "operation: GET /pays" in text
    assert parse_declaration("pays-api", text) == decl
    assert check_declaration(decl) == []
    assert example_name("pays-api", "rest") == "pays-api.exemple.json"
    bad = ImportDeclaration("x", "X", "rest", request={"url": "pays"}, secret="Pas un slug")
    assert {p.code for p in check_declaration(bad)} == {
        "import_rest_request_invalid",
        "import_rest_secret_invalid",
    }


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


async def _declare(space: ApiSpace, base: str, api: FakeApi, path: str, template: str) -> None:
    """Un import « API REST » : contrat déposé, opération choisie, requête préremplie
    pointée sur le serveur local, secret choisi, template enregistré."""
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
    request = {**operation["request"], "url": f"{api.url}{path}", "query": []}
    saved = await space.client.put(
        f"{base}/api/rest",
        json={
            "contract": "CTR-PAYS",
            "operation": "GET /pays",
            "request": request,
            "secret": "jeton-pays",
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["contract"], body["operation"], body["secret"]) == (
        "CTR-PAYS",
        "GET /pays",
        "jeton-pays",
    )
    assert body["secret_missing"] is False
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
    """Critère 1 : contrat, opération GET, secret de type jeton, Tester (200, JSON dans
    l'aperçu), template, essai et import comme avec un fichier ; critère 4 : le secret
    n'apparaît ni dans la déclaration, ni dans le journal, ni dans les réponses, ni dans
    les logs."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    tested = await space.client.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert (result["status"], result["count"]) == (200, 2)
    assert result["duration_ms"] >= 0
    assert json.loads(result["content"])[0] == {"code": "FR", "nom": "France"}
    # L'appel est parti du serveur, avec le jeton porté par urban-http.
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
    assert (kept.json()["secret"], kept.json()["request"]["url"]) == (
        "jeton-pays",
        f"{fake_api.url}/pays",
    )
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

    # La déclaration enregistrée porte la référence du secret, jamais sa valeur.
    declaration = await _draft(app, "referentiels/pays/imports/api.yaml")
    assert "secret: jeton-pays" in declaration and "contract: CTR-PAYS" in declaration
    assert TOKEN not in declaration
    # Ni le brouillon, ni le journal, ni les réponses d'API, ni les logs.
    stored = await _everything_stored(app)
    assert "referentiel_import" in stored and TOKEN not in stored
    detail = await space.client.get(_ref(space, "/api"))
    for answer in (tested, trial, done, detail):
        assert TOKEN not in answer.text
    logs = capfd.readouterr()
    assert "import_rest_call" in logs.out + logs.err
    assert TOKEN not in logs.out + logs.err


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
    shown = {
        "request": {"method": "GET", "url": f"{fake_api.url}/pays"},
        "secret": "jeton-pays",
    }
    tested = await space.client.post(_ref(space, "/api/rest/tester"), json=shown)
    assert tested.status_code == 200, tested.text
    trial = await space.client.post(
        _ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE, "rest": shown}
    )
    assert trial.json()["new"] == 2
    done = await space.client.post(_ref(space, "/api/import"), data={"rest": json.dumps(shown)})
    assert done.status_code == 200, done.text
    assert done.json()["new"] == 2


async def test_champ_json_d_un_formulaire_avec_nombre_non_fini_refuse(
    space: ApiSpace, fake_api: FakeApi
) -> None:
    """Décision de Gael (ticket c2fd0ee1) : un champ de formulaire qui porte du JSON (`rest`,
    `reading`) suit la règle du corps des requêtes ; rien n'est importé."""
    await _declare(space, _ref(space), fake_api, "/erreur", PAYS_TEMPLATE)
    shown = {"request": {"method": "GET", "url": f"{fake_api.url}/pays"}, "secret": "jeton-pays",
             "pagination": {"page_size": float("nan")}}  # fmt: skip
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


async def test_delai_et_hote_injoignable_par_l_api(space: ApiSpace, fake_api: FakeApi) -> None:
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    slow = {
        "request": {"url": f"{fake_api.url}/lent", "options": {"timeout_ms": 200}},
        "secret": "jeton-pays",
    }
    timed_out = await space.client.post(_ref(space, "/api/rest/tester"), json=slow)
    assert (timed_out.status_code, timed_out.json()["error"]) == (502, "import_rest_timeout")
    nowhere = {"request": {"url": f"http://127.0.0.1:{_closed_port()}/pays"}, "secret": ""}
    unreachable = await space.client.post(_ref(space, "/api/rest/tester"), json=nowhere)
    assert unreachable.json()["error"] == "import_rest_unreachable"
    assert unreachable.json()["error_args"]["cause"]


async def test_requete_mal_formee_refusee(space: ApiSpace, fake_api: FakeApi) -> None:
    """Critère 6 (côté serveur) : une requête mal formée n'est ni enregistrée ni appelée."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    calls = len(fake_api.received)
    bad = {"request": {"url": "pas une adresse"}, "secret": "jeton-pays"}
    saved = await space.client.put(_ref(space, "/api/rest"), json=bad)
    assert (saved.status_code, saved.json()["error"]) == (400, "import_rest_request_invalid")
    assert saved.json()["error_args"]["field"] == "url"
    tested = await space.client.post(_ref(space, "/api/rest/tester"), json=bad)
    assert tested.json()["error"] == "import_rest_request_invalid"
    clear = {
        "request": {"url": f"{fake_api.url}/pays", "headers": {"Authorization": "Bearer x"}},
        "secret": "",
    }
    refused = await space.client.put(_ref(space, "/api/rest"), json=clear)
    assert refused.json()["error"] == "import_rest_authorization_header"
    assert len(fake_api.received) == calls


async def test_secret_supprime_ni_essai_ni_import(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi
) -> None:
    """Critère 7 : secret supprimé après coup, l'import le signale ; ni l'essai ni l'import
    ne partent."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    removed = await space.client.delete("/api/secrets/jeton-pays")
    assert removed.status_code == 204, removed.text
    detail = (await space.client.get(_ref(space, "/api"))).json()
    assert detail["secret_missing"] is True
    calls = len(fake_api.received)
    for answer in (
        await space.client.post(_ref(space, "/api/rest/tester")),
        await space.client.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE}),
        await space.client.post(_ref(space, "/api/import")),
    ):
        assert answer.status_code == 409, answer.text
        assert answer.json() == {
            "error": "import_rest_secret_missing",
            "error_args": {"secret": "jeton-pays"},
        }
    assert len(fake_api.received) == calls
    values = (await space.client.get(f"{space.base}/referentiels/pays/valeurs")).json()["values"]
    assert [v["code"] for v in values] == ["DE"]


async def test_secret_d_une_autre_categorie_refuse(space: ApiSpace, fake_api: FakeApi) -> None:
    """Un jeton de forge (catégorie `github`) n'est jamais envoyé à l'adresse d'un import."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    calls = len(fake_api.received)
    shown = {"request": {"url": f"{fake_api.url}/pays"}, "secret": "gh"}
    refused = await space.client.post(_ref(space, "/api/rest/tester"), json=shown)
    assert (refused.status_code, refused.json()["error"]) == (422, "import_rest_secret_unsupported")
    assert refused.json()["error_args"]["category"] == "github"
    assert len(fake_api.received) == calls


async def test_secret_basic_par_l_api(space: ApiSpace, fake_api: FakeApi) -> None:
    created = await space.client.post(
        "/api/secrets",
        json={
            "slug": "basic-pays",
            "label": "Basic",
            "category": "api_basic",
            "username": "ana",
            "value": PASSWORD,
        },
    )
    assert created.status_code == 201, created.text
    await _declare(space, _ref(space), fake_api, "/echo", PAYS_TEMPLATE)
    shown = {"request": {"url": f"{fake_api.url}/echo"}, "secret": "basic-pays"}
    tested = await space.client.post(_ref(space, "/api/rest/tester"), json=shown)
    assert tested.status_code == 200, tested.text
    encoded = base64.b64encode(f"ana:{PASSWORD}".encode()).decode()
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Basic {encoded}"
    # L'API renvoie l'en-tête reçu : masqué dans la réponse rendue à l'écran.
    assert encoded not in tested.text and PASSWORD not in tested.text
    assert json.loads(tested.json()["content"])["headers"]["Authorization"] == "Basic ***"


# --- Propriétaire et partage du secret (ticket docflow 8b109524) ---------------------------
#
# Un import est fait au nom de la personne qui le règle ou le lance : elle y met son
# secret, un secret partagé ou, administratrice des secrets, un secret sans propriétaire ;
# et le secret est vérifié pour elle à chaque appel.

IMPORT_CAPS = ["spaces:read", "referentiels:read", "referentiels:write"]
ANA_TOKEN = "jeton-d-ana-tres-secret-5151"
Person = Callable[[str], Awaitable[AsyncClient]]


@pytest.fixture
async def person(app: FastAPI) -> AsyncIterator[Person]:
    """Ouvre la session d'une personne qui importe sans administrer les secrets."""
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


def _missing(secret: str) -> dict[str, Any]:
    return {"error": "import_rest_secret_missing", "error_args": {"secret": secret}}


def _unshared(secret: str) -> dict[str, Any]:
    return {"error": "import_rest_secret_unshared", "error_args": {"secret": secret}}


def _write_required() -> dict[str, Any]:
    return {"error": "import_api_call_write_required", "error_args": {}}


async def _choose(http: AsyncClient, space: ApiSpace, secret: str) -> Any:
    """Enregistre l'import avec un autre secret, le reste de l'appel inchangé."""
    detail = (await http.get(_ref(space, "/api"))).json()
    return await http.put(
        _ref(space, "/api/rest"),
        json={
            "contract": detail["contract"],
            "operation": detail["operation"],
            "request": detail["request"],
            "secret": secret,
        },
    )


async def _share(space: ApiSpace, slug: str, shared: bool) -> None:
    changed = await space.client.put(f"/api/secrets/{slug}/shared", json={"shared": shared})
    assert changed.status_code == 200, changed.text


async def _targets(space: ApiSpace, slug: str, *origins: str) -> None:
    """Faille H4 : l'administrateur lie le secret partagé aux adresses où il peut partir."""
    changed = await space.client.put(
        f"/api/secrets/{slug}/targets", json={"targets": list(origins)}
    )
    assert changed.status_code == 200, changed.text


def _target_refused(secret: str, target: str) -> dict[str, Any]:
    args = {"secret": secret, "target": target}
    return {"error": "secret_target_not_allowed", "error_args": args}


async def test_secret_partage_ne_part_que_vers_ses_cibles(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Faille H4 : le jeton partagé d'un import ne part que vers les cibles que
    l'administrateur lui a posées. Ana, qui ne l'administre pas, essaie l'import vers une
    autre origine (`localhost` au lieu de `127.0.0.1` : le même faux service, qui noterait
    le jeton) : refusé et nommé, rien ne part ; ni l'essai, ni l'enregistrement de cette
    adresse dans la déclaration. Vers la cible permise, l'import tourne. Un client OAuth2
    partagé est refusé si le point d'accès du jeton n'est pas une de ses cibles."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await _publish(app, space)
    await _share(space, "jeton-pays", True)
    ana = await person("ana@example.org")
    other = elsewhere(fake_api)
    shown = {"request": {"url": f"{other}/pays"}, "secret": "jeton-pays"}
    calls = len(fake_api.received)
    tried = await ana.post(_ref(space, "/api/rest/tester"), json=shown)
    assert (tried.status_code, tried.json()) == (409, _target_refused("jeton-pays", other))
    assert len(fake_api.received) == calls

    # Aucune cible encore : même l'adresse de la déclaration est refusée.
    refused = await ana.post(_ref(space, "/api/rest/tester"))
    assert (refused.status_code, refused.json()) == (
        409,
        _target_refused("jeton-pays", fake_api.url),
    )
    await _targets(space, "jeton-pays", fake_api.url)
    tested = await ana.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    done = await ana.post(_ref(space, "/api/import"))
    assert (done.status_code, done.json()["new"]) == (200, 2)
    calls = len(fake_api.received)
    for answer in (
        await ana.post(_ref(space, "/api/rest/tester"), json=shown),
        await space.client.post(_ref(space, "/api/rest/tester"), json=shown),
    ):
        assert (answer.status_code, answer.json()) == (409, _target_refused("jeton-pays", other))
    detail = (await ana.get(_ref(space, "/api"))).json()
    moved = await ana.put(
        _ref(space, "/api/rest"),
        json={
            "contract": detail["contract"],
            "operation": detail["operation"],
            "request": {**detail["request"], "url": f"{other}/pays"},
            "secret": "jeton-pays",
        },
    )
    assert (moved.status_code, moved.json()) == (409, _target_refused("jeton-pays", other))
    assert len(fake_api.received) == calls

    # Client OAuth2 partagé : son secret part au point d'accès du jeton, puis le jeton
    # obtenu vers l'API ; les deux doivent être des cibles.
    created = await space.client.post(
        "/api/secrets",
        json={"slug": "client-pays", "label": "Client", "category": "api_oauth2_client"}
        | {"username": "client-id", "value": "client-secret"},
    )
    assert created.status_code == 201, created.text
    await _share(space, "client-pays", True)
    await _targets(space, "client-pays", fake_api.url)
    oauth = {
        "request": {"url": f"{fake_api.url}/pays"},
        "secret": "client-pays",
        "auth": {"token_url": f"{other}/jeton"},
    }
    answer = await ana.post(_ref(space, "/api/rest/tester"), json=oauth)
    assert (answer.status_code, answer.json()) == (409, _target_refused("client-pays", other))
    assert len(fake_api.received) == calls


async def test_reprise_un_secret_partage_garde_l_origine_des_imports_publies(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Faille H4, reprise au démarrage : un secret partagé d'avant la correction, cité par
    un import publié, reçoit pour cible l'origine de l'API de la déclaration (relue dans la
    copie de la branche publiée). L'import continue de tourner pour Ana."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await _publish(app, space)
    async with app.state.pool.acquire() as conn:
        view = ViewKey(uuid.UUID(space.space_id), uuid.UUID(space.branch_id), None)
        await request_pass(conn, view, PUBLISH)
    await run_passes(app)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET shared = true, allowed_targets = NULL")
        settled = await db_settle_secret_targets(conn, app.state.workdir_manager.root)
    assert settled["jeton-pays"] == [fake_api.url]
    ana = await person("ana@example.org")
    done = await ana.post(_ref(space, "/api/import"))
    assert (done.status_code, done.json()["new"]) == (200, 2)


async def test_partage_retire_l_import_le_signale_et_ne_part_plus(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Un secret de l'administrateur : réservé à lui tant qu'il ne le partage pas ;
    partagé, tous s'en servent sans voir sa valeur ; le partage retiré, l'import qui le
    désigne le signale et aucun appel ne part pour les autres."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await _publish(app, space)
    ana = await person("ana@example.org")

    detail = (await ana.get(_ref(space, "/api"))).json()
    assert (detail["secret"], detail["secret_missing"]) == ("jeton-pays", True)
    calls = len(fake_api.received)
    refused = await ana.post(_ref(space, "/api/rest/tester"))
    assert (refused.status_code, refused.json()) == (409, _missing("jeton-pays"))
    assert len(fake_api.received) == calls

    await _share(space, "jeton-pays", True)
    await _targets(space, "jeton-pays", fake_api.url)
    assert (await ana.get(_ref(space, "/api"))).json()["secret_missing"] is False
    choices = (await ana.get("/api/me/secrets/choices")).json()["secrets"]
    assert [(c["slug"], c["mine"], c["shared"]) for c in choices] == [("jeton-pays", False, True)]
    tested = await ana.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    trial = await ana.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    done = await ana.post(_ref(space, "/api/import"))
    assert (done.status_code, done.json()["new"]) == (200, 2)
    for answer in (tested, trial, done):
        assert TOKEN not in answer.text and TOKEN not in json.dumps(choices)

    await _share(space, "jeton-pays", False)
    assert (await ana.get(_ref(space, "/api"))).json()["secret_missing"] is True
    assert (await ana.get("/api/me/secrets/choices")).json()["secrets"] == []
    calls = len(fake_api.received)
    for answer in (
        await ana.post(_ref(space, "/api/rest/tester")),
        await ana.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE}),
        await ana.post(_ref(space, "/api/import")),
    ):
        assert (answer.status_code, answer.json()) == (409, _missing("jeton-pays"))
    assert len(fake_api.received) == calls
    # L'administrateur, lui, s'en sert toujours.
    assert (await space.client.get(_ref(space, "/api"))).json()["secret_missing"] is False
    assert (await space.client.post(_ref(space, "/api/rest/tester"))).status_code == 200


async def test_secret_d_une_personne_choisi_et_utilise_par_elle_seule(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await _publish(app, space)
    ana = await person("ana@example.org")
    bob = await person("bob@example.org")
    created = await ana.post(
        "/api/me/secrets",
        json={"slug": "jeton-ana", "label": "Mon jeton", "category": "api_token"}
        | {"value": ANA_TOKEN},
    )
    assert created.status_code == 201, created.text

    # Ana met son secret dans l'import : l'appel part avec lui.
    saved = await _choose(ana, space, "jeton-ana")
    assert saved.status_code == 200, saved.text
    assert (saved.json()["secret"], saved.json()["secret_missing"]) == ("jeton-ana", False)
    tested = await ana.post(_ref(space, "/api/rest/tester"))
    assert tested.status_code == 200, tested.text
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {ANA_TOKEN}"
    assert ANA_TOKEN not in saved.text + tested.text

    # Bob et l'administrateur ne peuvent ni le choisir ni s'en servir : il répond comme un
    # slug inconnu, et rien ne part.
    calls = len(fake_api.received)
    for http in (bob, space.client):
        unknown = await _choose(http, space, "inconnu")
        assert (unknown.status_code, unknown.json()) == (409, _missing("inconnu"))
        chosen = await _choose(http, space, "jeton-ana")
        assert (chosen.status_code, chosen.json()) == (409, _missing("jeton-ana"))
        shown = {"request": {"url": f"{fake_api.url}/pays"}, "secret": "jeton-ana"}
        tried = await http.post(_ref(space, "/api/rest/tester"), json=shown)
        assert (tried.status_code, tried.json()) == (409, _missing("jeton-ana"))
        assert (await http.get(_ref(space, "/api"))).json()["secret"] == "jeton-pays"
    assert len(fake_api.received) == calls

    # La déclaration d'Ana publiée : les autres voient l'import, qui signale le secret.
    await _publish(app, space, "ana@example.org")
    carl = await person("carl@example.org")
    detail = (await carl.get(_ref(space, "/api"))).json()
    assert (detail["secret"], detail["secret_missing"]) == ("jeton-ana", True)
    refused = await carl.post(_ref(space, "/api/rest/tester"))
    assert (refused.status_code, refused.json()) == (409, _missing("jeton-ana"))

    # Ana supprimée : ses secrets partent avec elle, l'import le signale toujours.
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM users WHERE email = 'ana@example.org'")
        assert await conn.fetchval("SELECT count(*) FROM secrets WHERE slug = 'jeton-ana'") == 0
    assert (await carl.get(_ref(space, "/api"))).json()["secret_missing"] is True
    for answer in (
        await carl.post(_ref(space, "/api/rest/tester")),
        await carl.post(_ref(space, "/api/import")),
    ):
        assert (answer.status_code, answer.json()) == (409, _missing("jeton-ana"))
    assert len(fake_api.received) == calls


async def test_secret_au_partage_non_regle_l_import_refuse_en_le_nommant(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Décision de Gael (ticket 1491e6ba, décision A) : la tolérance qui laissait un secret
    d'avant le ticket 8b109524 (partage jamais réglé) servir l'import qui le désigne est
    retirée. L'import échoue alors pour qui n'administre pas les secrets, avec un refus
    nommé qui dit quoi faire (`import_rest_secret_unshared`), jamais en silence ; aucun
    appel ne part. L'administratrice s'en sert toujours ; le partage réglé, tous."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    other = await space.client.post(
        "/api/secrets",
        json={"slug": "jeton-autre", "label": "Autre", "category": "api_token", "value": "v-autre"},
    )
    assert other.status_code == 201, other.text
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET shared = NULL")
    await _publish(app, space)
    ana = await person("ana@example.org")

    detail = (await ana.get(_ref(space, "/api"))).json()
    assert (detail["secret_missing"], detail["secret_unshared"]) == (False, True)
    calls = len(fake_api.received)
    for answer in (
        await ana.post(_ref(space, "/api/rest/tester")),
        await ana.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE}),
        await ana.post(_ref(space, "/api/erreurs.csv")),
        await ana.post(_ref(space, "/api/import")),
    ):
        assert (answer.status_code, answer.json()) == (409, _unshared("jeton-pays"))
    assert len(fake_api.received) == calls
    # L'administratrice des secrets n'a jamais eu besoin de la tolérance.
    by_admin = await space.client.post(_ref(space, "/api/rest/tester"))
    assert by_admin.status_code == 200, by_admin.text
    admin_detail = (await space.client.get(_ref(space, "/api"))).json()
    assert admin_detail["secret_unshared"] is False

    # Ni proposé, ni accepté pour une autre référence que celle déjà enregistrée.
    assert (await ana.get("/api/me/secrets/choices")).json()["secrets"] == []
    calls = len(fake_api.received)
    chosen = await _choose(ana, space, "jeton-autre")
    assert (chosen.status_code, chosen.json()) == (409, _missing("jeton-autre"))
    shown = {"request": {"url": f"{fake_api.url}/pays"}, "secret": "jeton-autre"}
    tried = await ana.post(_ref(space, "/api/rest/tester"), json=shown)
    assert (tried.status_code, tried.json()) == (409, _missing("jeton-autre"))
    assert len(fake_api.received) == calls

    # Le partage réglé, et sa cible posée (faille H4) : l'import tourne pour Ana.
    await _share(space, "jeton-pays", True)
    await _targets(space, "jeton-pays", fake_api.url)
    assert (await ana.get(_ref(space, "/api"))).json()["secret_unshared"] is False
    done = await ana.post(_ref(space, "/api/import"))
    assert (done.status_code, done.json()["new"]) == (200, 2)
    # Puis retiré : le secret est réglé (réservé à l'administratrice), il répond comme un
    # secret inconnu — le refus nommé ne vaut que pour un partage jamais réglé.
    await _share(space, "jeton-pays", False)
    detail = (await ana.get(_ref(space, "/api"))).json()
    assert (detail["secret_missing"], detail["secret_unshared"]) == (True, False)
    calls = len(fake_api.received)
    refused = await ana.post(_ref(space, "/api/rest/tester"))
    assert (refused.status_code, refused.json()) == (409, _missing("jeton-pays"))
    assert len(fake_api.received) == calls


async def test_secret_au_partage_non_regle_la_page_secrets_nomme_les_imports_publies(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Ticket 666d7d9a (décision A de Gael, ticket 1491e6ba) : pour un secret « Partage à
    régler », la page Secrets nomme, avant tout refus, les imports publiés qui le citent
    (espace, branche, cible, import), lus dans l'index des documents. Une personne qui ne
    voit pas l'espace n'en a que le nombre ; aucune valeur n'est montrée."""
    ana = await legacy_secret_import(app, space, fake_api, person)
    async with app.state.pool.acquire() as conn:
        view = ViewKey(uuid.UUID(space.space_id), uuid.UUID(space.branch_id), None)
        await request_pass(conn, view, PUBLISH)
        names = await conn.fetchrow(
            "SELECT s.name AS space, b.label AS branch FROM git_spaces s "
            "JOIN space_branches b ON b.space_id = s.id WHERE b.id = $1",
            uuid.UUID(space.branch_id),
        )
    await run_passes(app)

    async def row(http: AsyncClient) -> dict[str, Any]:
        listed = await http.get("/api/secrets")
        assert listed.status_code == 200, listed.text
        assert TOKEN not in listed.text
        found: dict[str, Any] = next(
            s for s in listed.json()["secrets"] if s["slug"] == "jeton-pays"
        )
        return found

    unsettled = await row(space.client)
    assert unsettled["sharing_unsettled"] is True
    assert unsettled["cited_by"] == [
        {
            "space": names["space"],
            "branch": names["branch"],
            "target": "referentiel",
            "owner": "pays",
            "import": "api",
            "label": "Depuis l'API",
        }
    ]
    assert unsettled["cited_elsewhere"] == 0
    # Lectrice des secrets qui ne voit pas l'espace : le nombre, pas le nom.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = $2 WHERE name = $1",
            "ana@example.org",
            ["secrets:read"],
        )
    hidden = await row(ana)
    assert (hidden["cited_by"], hidden["cited_elsewhere"]) == ([], 1)
    # Le partage réglé, plus rien à signaler.
    await _share(space, "jeton-pays", True)
    settled = await row(space.client)
    assert settled["sharing_unsettled"] is False
    assert "cited_by" not in settled


# --- La tolérance ne sert que l'appel enregistré (ticket docflow 1491e6ba) -----------------
#
# Choisir l'adresse où part un secret, c'est le choisir : une personne qui ne peut pas
# choisir le secret d'avant le ticket 8b109524 ne l'utilise que là où la déclaration
# enregistrée l'envoie (même origine, mêmes réglages d'authentification).


async def legacy_secret_import(
    app: FastAPI, space: ApiSpace, api: FakeApi, person: Person, caps: list[str] | None = None
) -> AsyncClient:
    """L'import réglé avec « jeton-pays », secret d'avant le ticket 8b109524 (partage jamais
    réglé), publié ; rend la session d'Ana, qui n'administre pas les secrets (`caps` : ses
    capacités, celles de `person` par défaut)."""
    await _declare(space, _ref(space), api, "/pays", PAYS_TEMPLATE)
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE secrets SET shared = NULL")
    await _publish(app, space)
    ana = await person("ana@example.org")
    if caps is not None:
        async with app.state.pool.acquire() as conn:
            await conn.execute(
                "UPDATE profiles SET capabilities = $2 WHERE name = $1", "ana@example.org", caps
            )
    return ana


def elsewhere(api: FakeApi) -> str:
    """Une autre origine que celle de l'import (autre nom d'hôte), servie par le même faux
    serveur : si le secret y partait, `api.received` le montrerait."""
    return api.url.replace("127.0.0.1", "localhost")


async def test_secret_en_place_lecture_seule_ne_part_pas_vers_une_autre_adresse(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Ana, en lecture seule. Décision de Gael (ticket 1491e6ba) : l'appel enregistré (sans
    corps, ou avec un corps identique à la déclaration) n'a plus la tolérance — refus nommé
    `import_rest_secret_unshared` ; tout autre appel exige le droit d'écriture (décision B),
    vérifié avant le secret. Rien ne part."""
    read_only = ["spaces:read", "referentiels:read"]
    ana = await legacy_secret_import(app, space, fake_api, person, read_only)
    tester = _ref(space, "/api/rest/tester")
    detail = (await ana.get(_ref(space, "/api"))).json()
    same = {
        "request": detail["request"],
        "secret": "jeton-pays",
        "auth": detail["auth"],
        "pagination": detail["pagination"],
    }
    calls = len(fake_api.received)
    for body in (None, same):
        tested = await ana.post(tester, json=body)
        assert (tested.status_code, tested.json()) == (409, _unshared("jeton-pays"))
    other = elsewhere(fake_api)
    for shown in (
        {"secret": "jeton-pays", "request": {"url": f"{fake_api.url}/applications"}},
        {"secret": "jeton-pays", "request": {"method": "GET", "url": f"{other}/echo"}},
        {**same, "auth": {"name": "jeton", "location": "query"}},
        {**same, "auth": {"token_url": f"{other}/echo", "client_auth": "body"}},
        {**same, "auth": {"token_url": f"{other}/echo", "scope": "tout", "audience": "x"}},
    ):
        refused = await ana.post(tester, json=shown)
        assert (refused.status_code, refused.json()) == (403, _write_required()), shown
    assert len(fake_api.received) == calls


async def test_secret_en_place_essai_compte_rendu_import_et_enregistrement(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Critère 3 : même refus par l'essai, le compte rendu des erreurs et l'import. Et par
    l'enregistrement : garder le secret en changeant sa destination, c'est le choisir."""
    ana = await legacy_secret_import(app, space, fake_api, person)
    calls = len(fake_api.received)
    moved = {
        "secret": "jeton-pays",
        "request": {"method": "GET", "url": f"{elsewhere(fake_api)}/echo"},
    }
    for answer in (
        await ana.post(_ref(space, "/api/essai"), json={"template": PAYS_TEMPLATE, "rest": moved}),
        await ana.post(_ref(space, "/api/erreurs.csv"), data={"rest": json.dumps(moved)}),
        await ana.post(_ref(space, "/api/import"), data={"rest": json.dumps(moved)}),
        await ana.put(_ref(space, "/api/rest"), json=moved),
    ):
        assert (answer.status_code, answer.json()) == (409, _missing("jeton-pays"))
    assert len(fake_api.received) == calls
    assert (await ana.get(_ref(space, "/api"))).json()["request"]["url"] == f"{fake_api.url}/pays"
    # L'appel enregistré n'a plus la tolérance (décision de Gael) : refus nommé. Ana règle
    # encore ce qui ne déplace pas le secret (un autre chemin de la même origine).
    saved_call = await ana.post(_ref(space, "/api/import"))
    assert (saved_call.status_code, saved_call.json()) == (409, _unshared("jeton-pays"))
    detail = (await ana.get(_ref(space, "/api"))).json()
    kept = await ana.put(
        _ref(space, "/api/rest"),
        json={
            "contract": detail["contract"],
            "operation": detail["operation"],
            "request": {**detail["request"], "url": f"{fake_api.url}/applications"},
            "secret": "jeton-pays",
        },
    )
    assert kept.status_code == 200, kept.text


async def test_secret_en_place_qui_peut_le_choisir_change_l_adresse(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """Critère 5 : l'administratrice des secrets, et toute personne une fois le secret
    partagé, envoient le secret à l'adresse de leur choix — parmi les cibles que
    l'administratrice a posées sur le secret partagé (faille H4)."""
    ana = await legacy_secret_import(app, space, fake_api, person)
    moved = {"secret": "jeton-pays", "request": {"url": f"{elsewhere(fake_api)}/pays"}}
    by_admin = await space.client.post(_ref(space, "/api/rest/tester"), json=moved)
    assert by_admin.status_code == 200, by_admin.text
    sent = {k.lower(): v for k, v in fake_api.received[-1]["headers"].items()}
    assert sent["host"].startswith("localhost")
    await _share(space, "jeton-pays", True)
    await _targets(space, "jeton-pays", elsewhere(fake_api))
    calls = len(fake_api.received)
    by_ana = await ana.post(_ref(space, "/api/rest/tester"), json=moved)
    assert by_ana.status_code == 200, by_ana.text
    assert len(fake_api.received) == calls + 1
    assert fake_api.received[-1]["headers"]["Authorization"] == f"Bearer {TOKEN}"


# --- Droit d'écriture pour un appel modifié (décision de Gael, tickets 1491e6ba et 5172f09c) --
#
# « Tester », l'essai et le compte rendu d'erreurs exigent le droit d'écriture quand la requête
# envoyée diffère de la requête enregistrée ; la requête enregistrée se teste en lecture.


async def _shared_import(
    app: FastAPI, space: ApiSpace, api: FakeApi, person: Person
) -> AsyncClient:
    """L'import publié, son secret partagé (Ana peut le choisir) ; rend la session d'Ana en
    lecture seule."""
    await _declare(space, _ref(space), api, "/pays", PAYS_TEMPLATE)
    await _share(space, "jeton-pays", True)
    await _targets(space, "jeton-pays", api.url)
    await _publish(app, space)
    ana = await person("ana@example.org")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = $2 WHERE name = $1",
            "ana@example.org",
            ["spaces:read", "referentiels:read"],
        )
    return ana


async def test_lecture_seule_teste_la_requete_enregistree(
    app: FastAPI, space: ApiSpace, fake_api: FakeApi, person: Person
) -> None:
    """La requête enregistrée, sans corps ou renvoyée telle que l'écran l'a reçue (l'écran
    envoie toujours la requête affichée), se teste, s'essaie et donne son compte rendu avec
    le seul droit de lecture."""
    ana = await _shared_import(app, space, fake_api, person)
    detail = (await ana.get(_ref(space, "/api"))).json()
    echoed = {
        "contract": detail["contract"],
        "operation": detail["operation"],
        "request": detail["request"],
        "secret": detail["secret"],
        "auth": detail["auth"],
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
    """Une autre adresse (même origine), une autre méthode, un en-tête, des réglages
    d'authentification différents, ou un autre secret : refus nommé (403
    `import_api_call_write_required`) avant tout appel, par Tester, l'essai et le compte
    rendu."""
    ana = await _shared_import(app, space, fake_api, person)
    detail = (await ana.get(_ref(space, "/api"))).json()
    base = {"request": detail["request"], "secret": "jeton-pays", "auth": detail["auth"]}
    request = detail["request"]
    variants = [
        {**base, "request": {**request, "url": f"{fake_api.url}/applications"}},
        {**base, "request": {**request, "method": "POST"}},
        {**base, "request": {**request, "headers": [["X-Essai", "1"]]}},
        {**base, "auth": {"name": "jeton", "location": "query"}},
        {**base, "secret": ""},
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
    """Avec le droit d'écriture, l'appel modifié part (le secret partagé se choisit)."""
    await _declare(space, _ref(space), fake_api, "/pays", PAYS_TEMPLATE)
    await _share(space, "jeton-pays", True)
    await _targets(space, "jeton-pays", fake_api.url)
    await _publish(app, space)
    ana = await person("ana@example.org")
    shown = {"secret": "jeton-pays", "request": {"url": f"{fake_api.url}/pays?essai=1"}}
    tested = await ana.post(_ref(space, "/api/rest/tester"), json=shown)
    assert tested.status_code == 200, tested.text
    assert fake_api.received[-1]["path"].endswith("essai=1")
