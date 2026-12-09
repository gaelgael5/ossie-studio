"""Imports par API : secrets « clé d'API » (en-tête ou paramètre d'URL) et « client OAuth2 »
(flux client credentials), ticket docflow 9f2bbf44, epic « Imports par API ».

Deux catégories de secret s'ajoutent à `api_token` et `api_basic`, portées par urban-http
(`AuthSpec` « apikey » et « oauth2-client-credentials ») ; ce qui n'est pas secret (nom et
emplacement de la clé, adresse du jeton, portée, audience, envoi de l'identifiant) est
écrit dans la déclaration de l'import (`auth`). Ni la clé, ni le secret du client, ni le
jeton obtenu ne sortent du serveur (déclaration, journal, réponses d'API, logs) ; le curl
est vérifié côté écran (`frontend/src/imports/restRequest.test.ts`).

Aucun appel réseau réel : un serveur HTTP local (127.0.0.1, port libre) joue à la fois le
fournisseur OAuth2 (point d'accès du jeton) et l'API (REST et GraphQL), comme dans
`test_import_rest.py`, dont on reprend les outils.
"""

from __future__ import annotations

import base64
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from ossie_studio.crypto import SecretValue
from ossie_studio.imports.api_auth import AuthSettings, auth_document, parse_auth
from ossie_studio.imports.declaration import (
    ImportDeclaration,
    check_declaration,
    dump_declaration,
    parse_declaration,
)
from ossie_studio.imports.rest import SECRET_AUTH, RestError, auth_for, call, secret_forms
from ossie_studio.imports.rest_request import RestRequestError, parse_request
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.secretstore.categories import SECRET_CATEGORIES
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_import_rest import (
    MODEL,
    _closed_port,
    _draft,
    _everything_stored,
    loopback_api,
)

API_KEY = "cle-api-tres-secrete-3131"
CLIENT_ID = "client-ossie"
CLIENT_SECRET = "secret-du-client-9911"
ACCESS_TOKEN = "jeton-obtenu-oauth2-5150"
SECRETS = (API_KEY, CLIENT_SECRET, ACCESS_TOKEN)
PAYS = [{"code": "FR", "nom": "France"}, {"code": "BE", "nom": "Belgique"}]
PAYS_TEMPLATE = '{"code": $.code, "nom": $.nom}\n'


# --- Le serveur local : fournisseur OAuth2 et API -------------------------------------------


@dataclass
class Provider:
    url: str
    # Les appels à l'API (REST et GraphQL), et ceux au point d'accès du jeton.
    received: list[dict[str, Any]] = field(default_factory=list)
    tokens: list[dict[str, Any]] = field(default_factory=list)

    def api_calls(self) -> int:
        return len(self.received)


def _client_of(headers: dict[str, str], form: dict[str, str]) -> tuple[str, str, str]:
    """L'identifiant et le secret du client tels que le fournisseur les reçoit, et la façon
    dont ils sont arrivés (en-tête Basic ou corps du formulaire)."""
    header = headers.get("Authorization", "")
    if header.startswith("Basic "):
        user, _, password = base64.b64decode(header[6:]).decode().partition(":")
        return user, password, "basic"
    return form.get("client_id", ""), form.get("client_secret", ""), "body"


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[Provider]:
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY"):
        monkeypatch.delenv(name, raising=False)
    loopback_api(monkeypatch)
    received: list[dict[str, Any]] = []
    tokens: list[dict[str, Any]] = []
    base: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: Any, extra: dict[str, str] | None = None) -> None:
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self, query: dict[str, str]) -> bool:
            return (
                self.headers.get("X-API-Key") == API_KEY
                or query.get("api_key") == API_KEY
                or self.headers.get("Authorization") == f"Bearer {ACCESS_TOKEN}"
            )

        def _token(self, body: str) -> None:
            form = dict(parse_qsl(body))
            client_id, client_secret, how = _client_of(dict(self.headers.items()), form)
            tokens.append({**form, "client_id": client_id, "how": how})
            if (client_id, client_secret) != (CLIENT_ID, CLIENT_SECRET):
                self._send(401, {"error": "invalid_client"})
            else:
                answer = {"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 3600}
                self._send(200, answer)

        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode() if length else ""
            parts = urlsplit(self.path)
            query = dict(parse_qsl(parts.query))
            if parts.path == "/oauth/token":
                self._token(body)
                return
            if parts.path == "/oauth/pas-json":
                tokens.append({})
                self._send(200, b"<html>pas du JSON</html>")
                return
            received.append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                }
            )
            if not self._authorized(query):
                self._send(401, {"message": "non authentifié"})
            elif parts.path == "/pays":
                self._send(200, PAYS)
            elif parts.path == "/echo":
                # Une API qui renvoie ce qu'elle a reçu (en-têtes, adresse) : le secret, ou le
                # jeton obtenu, y revient, jusque dans les valeurs importées.
                seen = " ".join(
                    [
                        self.headers.get("Authorization", ""),
                        self.headers.get("X-API-Key", ""),
                        self.path,
                    ]
                )
                self._send(200, [{"code": "EC", "nom": seen}])
            elif parts.path == "/pages":
                # Pagination par en-tête Link : l'adresse suivante reprend tous les paramètres
                # reçus, la clé d'API comprise (comme le font beaucoup d'API).
                page = int(query.get("page", "1"))
                extra = {}
                if page == 1:
                    nxt = f"{base[0]}/pages?api_key={query.get('api_key', '')}&page=2"
                    extra = {"Link": f'<{nxt}>; rel="next"'}
                self._send(200, [PAYS[page - 1]], extra)
            elif parts.path == "/graphql":
                self._send(200, {"data": {"pays": PAYS}})
            else:
                self._send(404, {})

        do_GET = _answer
        do_POST = _answer

        def log_message(self, *_args: object) -> None:  # silence
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    base.append(url)
    try:
        yield Provider(url, received, tokens)
    finally:
        server.shutdown()
        server.server_close()


def _header_key() -> dict[str, Any]:
    return {"name": "X-API-Key", "location": "header"}


def _query_key() -> dict[str, Any]:
    return {"name": "api_key", "location": "query"}


def _oauth(p: Provider, **extra: Any) -> dict[str, Any]:
    return {"token_url": f"{p.url}/oauth/token", "client_auth": "basic", **extra}


# --- Les réglages non secrets et les catégories ----------------------------------------------


def test_reglages_lus_ranges_et_ecrits_dans_la_declaration() -> None:
    assert parse_auth(None) == AuthSettings()
    assert auth_document(parse_auth({})) is None
    key = parse_auth({"name": " X-API-Key ", "location": "header"})
    assert auth_document(key) == {"name": "X-API-Key", "location": "header"}
    # Emplacement par défaut : l'en-tête ; envoi de l'identifiant par défaut : Basic.
    assert auth_document(parse_auth({"name": "api_key"})) == {
        "name": "api_key",
        "location": "header",
    }
    oauth = parse_auth({"token_url": "https://auth.exemple.fr/token", "scope": "lecture"})
    assert auth_document(oauth) == {
        "token_url": "https://auth.exemple.fr/token",
        "scope": "lecture",
        "client_auth": "basic",
    }
    request = {"method": "GET", "url": "https://api.exemple.fr/pays"}
    decl = ImportDeclaration(
        "pays", "Pays", "rest", request=request, secret="cle-api", auth=auth_document(key)
    )
    text = dump_declaration(decl)
    assert "auth:\n  name: X-API-Key\n  location: header\n" in text
    assert parse_declaration("pays", text) == decl
    assert check_declaration(decl) == []
    bad = ImportDeclaration("pays", "Pays", "rest", auth={"value": "s3cret"})
    assert [(p.path, p.code) for p in check_declaration(bad)] == [
        ("auth", "import_api_auth_invalid")
    ]


@pytest.mark.parametrize(
    ("data", "field_"),
    [
        ([], "auth"),
        # Jamais une valeur secrète dans la déclaration : aucune clé de plus.
        ({"value": "x"}, "auth.value"),
        ({"client_secret": "x"}, "auth.client_secret"),
        ({"name": "X API Key"}, "auth.name"),
        ({"name": "api key", "location": "query"}, "auth.name"),
        ({"name": "k", "location": "body"}, "auth.location"),
        ({"token_url": "ftp://auth/token"}, "auth.token_url"),
        ({"token_url": "https://a.fr", "client_auth": "jwt"}, "auth.client_auth"),
        ({"scope": "a\nb"}, "auth.scope"),
    ],
)
def test_reglages_mal_formes(data: Any, field_: str) -> None:
    with pytest.raises(RestRequestError) as refused:
        parse_auth(data)
    assert (refused.value.code, refused.value.field) == ("import_api_auth_invalid", field_)


def test_quatre_categories_seulement() -> None:
    """Critère 6 : les catégories de forge, de base, Listmonk, OIDC… restent refusées ; seules
    les quatre catégories des imports par API sont portées par urban-http."""
    assert set(SECRET_AUTH) == {"api_token", "api_basic", "api_key", "api_oauth2_client"}
    for category in set(SECRET_CATEGORIES) - set(SECRET_AUTH):
        with pytest.raises(RestError) as refused:
            auth_for(category, SecretValue("x"), parse_auth(_header_key()))
        assert refused.value.code == "import_rest_secret_unsupported"


def test_secret_porte_par_urban_http() -> None:
    key = auth_for("api_key", SecretValue(API_KEY), parse_auth(_query_key()))
    assert (key.kind, key.name, key.location, key.value) == ("apikey", "api_key", "query", API_KEY)
    settings = parse_auth(
        {"token_url": "https://auth.fr/t", "scope": "s", "audience": "a", "client_auth": "body"}
    )
    oauth = auth_for("api_oauth2_client", SecretValue(f"{CLIENT_ID}:{CLIENT_SECRET}"), settings)
    assert (oauth.kind, oauth.client_id, oauth.client_secret) == (
        "oauth2-client-credentials",
        CLIENT_ID,
        CLIENT_SECRET,
    )
    assert (oauth.token_url, oauth.scope, oauth.audience, oauth.client_auth) == (
        "https://auth.fr/t",
        "s",
        "a",
        "body",
    )
    # Le réglage qu'exige la catégorie manque : refus nommé, aucun appel.
    for category, value, needed in (
        ("api_key", API_KEY, "auth.name"),
        ("api_oauth2_client", f"{CLIENT_ID}:{CLIENT_SECRET}", "auth.token_url"),
    ):
        with pytest.raises(RestError) as refused:
            auth_for(category, SecretValue(value))
        assert (refused.value.code, refused.value.detail["field"]) == (
            "import_api_auth_incomplete",
            needed,
        )


def test_formes_masquees_cle_encodee_et_jeton() -> None:
    key = auth_for("api_key", SecretValue("a&b=c d"), parse_auth(_query_key()))
    forms = secret_forms(key)
    assert {"a&b=c d", "a%26b%3Dc%20d", "a%26b%3Dc+d"} <= set(forms)
    oauth = auth_for(
        "api_oauth2_client",
        SecretValue(f"{CLIENT_ID}:{CLIENT_SECRET}"),
        parse_auth({"token_url": "https://auth.fr/t"}),
    )
    assert CLIENT_SECRET in secret_forms(oauth) and CLIENT_ID not in secret_forms(oauth)
    assert ACCESS_TOKEN in secret_forms(oauth, ACCESS_TOKEN)


# --- L'appel, contre le serveur local --------------------------------------------------------


def _get(p: Provider, path: str) -> Any:
    return parse_request({"method": "GET", "url": f"{p.url}{path}"})


def test_cle_d_api_en_en_tete_puis_en_parametre(provider: Provider) -> None:
    header = auth_for("api_key", SecretValue(API_KEY), parse_auth(_header_key()))
    assert call(_get(provider, "/pays"), header).data == PAYS
    assert provider.received[-1]["headers"]["x-api-key"] == API_KEY
    query = auth_for("api_key", SecretValue(API_KEY), parse_auth(_query_key()))
    answer = call(_get(provider, "/echo"), query)
    assert provider.received[-1]["path"] == f"/echo?api_key={API_KEY}"
    # L'API renvoie l'adresse reçue : la clé y est masquée.
    assert answer.data == [{"code": "EC", "nom": "  /echo?api_key=***"}]
    assert API_KEY not in answer.content


@pytest.mark.parametrize("how", ["basic", "body"])
def test_oauth2_jeton_obtenu_garde_et_masque(provider: Provider, how: str) -> None:
    settings = parse_auth(
        _oauth(provider, scope="lecture:pays", audience="https://api.pays.fr", client_auth=how)
    )
    auth = auth_for("api_oauth2_client", SecretValue(f"{CLIENT_ID}:{CLIENT_SECRET}"), settings)
    answer = call(_get(provider, "/echo"), auth)
    assert provider.received[-1]["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"
    assert provider.tokens == [
        {
            "grant_type": "client_credentials",
            "scope": "lecture:pays",
            "audience": "https://api.pays.fr",
            "client_id": CLIENT_ID,
            "how": how,
            **({"client_secret": CLIENT_SECRET} if how == "body" else {}),
        }
    ]
    # Le jeton obtenu est un secret : l'API qui le renvoie ne le montre pas.
    assert answer.data == [{"code": "EC", "nom": "Bearer ***  /echo"}]
    assert ACCESS_TOKEN not in answer.content
    # Un second appel : le jeton vient du cache d'urban-http, sans nouvelle demande.
    call(_get(provider, "/pays"), auth)
    assert len(provider.tokens) == 1


def test_oauth2_jeton_refuse(provider: Provider) -> None:
    """Critère 4 (appel) : `invalid_client` → refus nommé avec le statut ; l'API n'est pas
    appelée. Réponse inutilisable, hôte injoignable : refus nommés avec la cause."""
    wrong = auth_for(
        "api_oauth2_client", SecretValue(f"{CLIENT_ID}:faux-secret"), parse_auth(_oauth(provider))
    )
    with pytest.raises(RestError) as refused:
        call(_get(provider, "/pays"), wrong)
    assert refused.value.code == "import_api_oauth2_token_http_error"
    assert refused.value.detail == {
        "host": "127.0.0.1",
        "http_status": 401,
        "error": "invalid_client",
    }
    assert provider.api_calls() == 0

    value = SecretValue(f"{CLIENT_ID}:{CLIENT_SECRET}")
    not_json = auth_for(
        "api_oauth2_client", value, parse_auth({"token_url": f"{provider.url}/oauth/pas-json"})
    )
    with pytest.raises(RestError) as refused:
        call(_get(provider, "/pays"), not_json)
    assert refused.value.code == "import_api_oauth2_token_invalid_response"
    assert refused.value.detail["http_status"] == 200
    assert refused.value.detail["problem"] == "réponse non JSON"

    nowhere = auth_for(
        "api_oauth2_client",
        value,
        parse_auth({"token_url": f"http://127.0.0.1:{_closed_port()}/token"}),
    )
    with pytest.raises(RestError) as refused:
        call(_get(provider, "/pays"), nowhere)
    assert refused.value.code == "import_api_oauth2_token_unreachable"
    assert "refused" in str(refused.value.detail["problem"]).lower()
    assert provider.api_calls() == 0
    for secret in SECRETS:
        assert secret not in json.dumps(refused.value.detail)


# --- Par l'API ---------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            model_path("pays"): dump_model(MODEL),
            values_path("pays"): dump_values(MODEL, [{"code": "DE", "nom": "Allemagne"}]),
        },
    )
    for body in (
        {"slug": "cle-api", "label": "Clé", "category": "api_key", "value": API_KEY},
        {
            "slug": "client-oauth",
            "label": "Client OAuth2",
            "category": "api_oauth2_client",
            "username": CLIENT_ID,
            "value": CLIENT_SECRET,
        },
        {
            "slug": "client-faux",
            "label": "Client OAuth2 faux",
            "category": "api_oauth2_client",
            "username": CLIENT_ID,
            "value": "faux-secret",
        },
    ):
        created = await client.post("/api/secrets", json=body)
        assert created.status_code == 201, created.text
    return api_space


def _ref(space: ApiSpace, slug: str, rest: str = "") -> str:
    return f"{space.base}/referentiels/pays/imports/{slug}{rest}"


async def _declare(
    space: ApiSpace,
    slug: str,
    request: dict[str, Any],
    secret: str,
    auth: dict[str, Any] | None,
    *,
    fmt: str = "rest",
    pagination: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Un import par API (sans contrat, facultatif) : requête, secret, réglages non secrets
    de son authentification, template. Rend la réponse de l'enregistrement."""
    created = await space.client.post(
        f"{space.base}/referentiels/pays/imports",
        json={"label": f"Depuis l'API ({slug})", "slug": slug, "format": fmt},
    )
    assert created.status_code == 201, created.text
    saved = await space.client.put(
        _ref(space, slug, f"/{fmt}"),
        json={"request": request, "secret": secret, "auth": auth, "pagination": pagination},
    )
    assert saved.status_code == 200, saved.text
    written = await space.client.put(
        _ref(space, slug, "/template"), json={"template": PAYS_TEMPLATE}
    )
    assert written.status_code == 200, written.text
    body: dict[str, Any] = saved.json()
    return body


async def _values(space: ApiSpace) -> dict[str, str]:
    listed = await space.client.get(f"{space.base}/referentiels/pays/valeurs")
    return {v["code"]: v.get("nom", "") for v in listed.json()["values"]}


async def _journal_count(app: FastAPI) -> int:
    async with app.state.pool.acquire() as conn:
        count: int = await conn.fetchval(
            "SELECT count(*) FROM audit_log WHERE object_type = 'referentiel_import'"
        )
    return count


async def _tester_essai_import(
    space: ApiSpace, slug: str, fmt: str = "rest"
) -> tuple[Response, Response, Response]:
    tested = await space.client.post(_ref(space, slug, f"/{fmt}/tester"))
    assert tested.status_code == 200, tested.text
    trial = await space.client.post(_ref(space, slug, "/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    done = await space.client.post(_ref(space, slug, "/import"))
    assert done.status_code == 200, done.text
    return tested, trial, done


async def test_cle_d_api_en_en_tete_tester_essai_import(
    space: ApiSpace, provider: Provider
) -> None:
    """Critère 1 : une clé d'API en en-tête (`X-API-Key`), sur un serveur qui l'exige :
    Tester rend 200 et l'aperçu ; l'essai et l'import fonctionnent. Les réglages non secrets
    sont dans la déclaration, visibles dans le détail."""
    saved = await _declare(space, "cle", {"url": f"{provider.url}/pays"}, "cle-api", _header_key())
    assert saved["auth"] == {"name": "X-API-Key", "location": "header"}
    assert saved["secret_category"] == "api_key"
    assert saved["secret_categories"]["api_key"] == "apikey"
    assert saved["secret_categories"]["api_oauth2_client"] == "oauth2"
    tested, trial, done = await _tester_essai_import(space, "cle")
    assert (tested.json()["status"], tested.json()["count"]) == (200, 2)
    assert json.loads(tested.json()["content"]) == PAYS
    assert (trial.json()["new"], trial.json()["errors"]) == (2, 0)
    assert done.json()["new"] == 2
    assert set(await _values(space)) == {"DE", "FR", "BE"}
    assert {r["headers"].get("x-api-key") for r in provider.received} == {API_KEY}


async def test_cle_d_api_en_parametre_tester_essai_import(
    space: ApiSpace, provider: Provider
) -> None:
    """Critère 2 : la même chose avec la clé en paramètre d'URL ; l'adresse de la page
    suivante qu'annonce l'API (en-tête Link) la reprend : montrée masquée, elle repart telle
    quelle vers le même hôte."""
    await _declare(
        space,
        "param",
        {"url": f"{provider.url}/pages"},
        "cle-api",
        _query_key(),
        pagination={"mode": "link", "items": ""},
    )
    tested, trial, done = await _tester_essai_import(space, "param")
    assert tested.json()["next"] == f"{provider.url}/pages?api_key=***&page=2"
    assert tested.json()["count"] == 1
    assert (trial.json()["new"], done.json()["new"]) == (2, 2)
    assert set(await _values(space)) == {"DE", "FR", "BE"}
    # Tester (première page), puis l'essai et l'import (deux pages chacun) ; la clé n'est pas
    # doublée dans l'adresse suivante, qui la porte déjà.
    assert [r["path"] for r in provider.received] == [
        f"/pages?api_key={API_KEY}",
        *[f"/pages?api_key={API_KEY}", f"/pages?api_key={API_KEY}&page=2"] * 2,
    ]


async def test_oauth2_tester_essai_import_un_seul_jeton(
    space: ApiSpace, provider: Provider
) -> None:
    """Critère 3 : OAuth2 client credentials sur un faux fournisseur (point d'accès du jeton
    et API) : Tester, essai et import fonctionnent ; deux essais successifs ne redemandent
    pas le jeton (cache en mémoire d'urban-http)."""
    saved = await _declare(
        space,
        "oauth",
        {"url": f"{provider.url}/pays"},
        "client-oauth",
        _oauth(provider, scope="lecture", audience="https://api.pays.fr"),
    )
    assert saved["auth"] == {
        "token_url": f"{provider.url}/oauth/token",
        "scope": "lecture",
        "audience": "https://api.pays.fr",
        "client_auth": "basic",
    }
    tested, trial, done = await _tester_essai_import(space, "oauth")
    assert (tested.json()["status"], tested.json()["count"]) == (200, 2)
    again = await space.client.post(
        _ref(space, "oauth", "/essai"), json={"template": PAYS_TEMPLATE}
    )
    assert again.status_code == 200, again.text
    assert (trial.json()["new"], done.json()["new"]) == (2, 2)
    assert len(provider.tokens) == 1
    assert provider.tokens[0]["scope"] == "lecture"
    assert provider.api_calls() == 4
    assert {r["headers"]["authorization"] for r in provider.received} == {f"Bearer {ACCESS_TOKEN}"}


async def test_oauth2_mauvais_secret_rien_n_est_importe(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Critère 4 : un mauvais secret client (`invalid_client`) : refus traduit avec le
    statut, ni l'API n'est appelée ni rien n'est importé ou journalisé."""
    await _declare(space, "faux", {"url": f"{provider.url}/pays"}, "client-faux", _oauth(provider))
    for answer in (
        await space.client.post(_ref(space, "faux", "/rest/tester")),
        await space.client.post(_ref(space, "faux", "/essai"), json={"template": PAYS_TEMPLATE}),
        await space.client.post(_ref(space, "faux", "/import")),
    ):
        assert answer.status_code == 502, answer.text
        assert answer.json() == {
            "error": "import_api_oauth2_token_http_error",
            "error_args": {"host": "127.0.0.1", "http_status": 401, "error": "invalid_client"},
        }
    assert provider.api_calls() == 0
    assert set(await _values(space)) == {"DE"}
    assert await _journal_count(app) == 0


async def test_reglages_incomplets_ou_mal_formes(space: ApiSpace, provider: Provider) -> None:
    """Une clé d'API sans nom d'en-tête, un client OAuth2 sans adresse du jeton : refus nommé
    avant tout appel. Des réglages mal formés ne sont ni enregistrés ni appliqués."""
    await _declare(space, "incomplet", {"url": f"{provider.url}/pays"}, "cle-api", None)
    refused = await space.client.post(_ref(space, "incomplet", "/rest/tester"))
    assert (refused.status_code, refused.json()["error"]) == (422, "import_api_auth_incomplete")
    assert refused.json()["error_args"] == {
        "secret": "cle-api",
        "category": "api_key",
        "field": "auth.name",
    }
    shown = {"request": {"url": f"{provider.url}/pays"}, "secret": "client-oauth"}
    refused = await space.client.post(_ref(space, "incomplet", "/rest/tester"), json=shown)
    assert refused.json()["error_args"]["field"] == "auth.token_url"
    bad = {**shown, "auth": {"token_url": "pas une adresse"}}
    saved = await space.client.put(_ref(space, "incomplet", "/rest"), json=bad)
    assert (saved.status_code, saved.json()["error"]) == (400, "import_api_auth_invalid")
    assert saved.json()["error_args"] == {"field": "auth.token_url"}
    tested = await space.client.post(_ref(space, "incomplet", "/rest/tester"), json=bad)
    assert tested.json()["error"] == "import_api_auth_invalid"
    assert provider.api_calls() == 0 and provider.tokens == []


async def test_reglages_affiches_non_enregistres(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Tester, l'essai et l'import appliquent les réglages affichés sans les enregistrer ; le
    journal signale un import fait avec des réglages non enregistrés."""
    await _declare(space, "affiche", {"url": f"{provider.url}/pays"}, "cle-api", _header_key())
    shown = {"request": {"url": f"{provider.url}/pays"}, "secret": "cle-api", "auth": _query_key()}
    tested = await space.client.post(_ref(space, "affiche", "/rest/tester"), json=shown)
    assert tested.status_code == 200, tested.text
    assert provider.received[-1]["path"] == f"/pays?api_key={API_KEY}"
    done = await space.client.post(
        _ref(space, "affiche", "/import"), data={"rest": json.dumps(shown)}
    )
    assert done.status_code == 200, done.text
    async with app.state.pool.acquire() as conn:
        detail_row = await conn.fetchval(
            "SELECT detail FROM audit_log WHERE id = $1", done.json()["run_id"]
        )
    journal = detail_row if isinstance(detail_row, dict) else json.loads(detail_row)
    assert journal["unsaved"] is True
    # Les mêmes réglages que ceux enregistrés : rien à signaler.
    same = {**shown, "auth": _header_key()}
    again = await space.client.post(
        _ref(space, "affiche", "/import"), data={"rest": json.dumps(same)}
    )
    assert again.status_code == 200, again.text
    async with app.state.pool.acquire() as conn:
        detail_row = await conn.fetchval(
            "SELECT detail FROM audit_log WHERE id = $1", again.json()["run_id"]
        )
    journal = detail_row if isinstance(detail_row, dict) else json.loads(detail_row)
    assert "unsaved" not in journal
    detail = await space.client.get(_ref(space, "affiche"))
    assert detail.json()["auth"] == {"name": "X-API-Key", "location": "header"}


async def test_secret_supprime_ni_essai_ni_import(space: ApiSpace, provider: Provider) -> None:
    """Critère 7 : secret supprimé après coup (clé d'API, client OAuth2) : l'import signale le
    secret manquant ; ni Tester, ni l'essai, ni l'import ne partent (ni jeton demandé)."""
    await _declare(space, "cle", {"url": f"{provider.url}/pays"}, "cle-api", _header_key())
    await _declare(
        space, "oauth", {"url": f"{provider.url}/pays"}, "client-oauth", _oauth(provider)
    )
    for secret in ("cle-api", "client-oauth"):
        removed = await space.client.delete(f"/api/secrets/{secret}")
        assert removed.status_code == 204, removed.text
    for slug, secret in (("cle", "cle-api"), ("oauth", "client-oauth")):
        detail = (await space.client.get(_ref(space, slug))).json()
        assert detail["secret_missing"] is True
        for answer in (
            await space.client.post(_ref(space, slug, "/rest/tester")),
            await space.client.post(_ref(space, slug, "/essai"), json={"template": PAYS_TEMPLATE}),
            await space.client.post(_ref(space, slug, "/import")),
        ):
            assert answer.status_code == 409, answer.text
            assert answer.json() == {
                "error": "import_rest_secret_missing",
                "error_args": {"secret": secret},
            }
    assert provider.api_calls() == 0 and provider.tokens == []
    assert set(await _values(space)) == {"DE"}


GRAPHQL = {"url": "", "query": "query {\n  pays {\n    code\n    nom\n  }\n}\n", "variables": {}}


@pytest.mark.parametrize("which", ["cle", "oauth"])
async def test_graphql_cle_d_api_et_oauth2(space: ApiSpace, provider: Provider, which: str) -> None:
    """Critère 8 : les critères 1 et 3 passent aussi en GraphQL (même appel par urban-http)."""
    secret, auth = (
        ("cle-api", _header_key()) if which == "cle" else ("client-oauth", _oauth(provider))
    )
    request = {**GRAPHQL, "url": f"{provider.url}/graphql"}
    await _declare(space, "gql", request, secret, auth, fmt="graphql")
    tested, trial, done = await _tester_essai_import(space, "gql", "graphql")
    assert (tested.json()["status"], tested.json()["count"]) == (200, 2)
    assert (trial.json()["new"], done.json()["new"]) == (2, 2)
    assert set(await _values(space)) == {"DE", "FR", "BE"}
    sent = provider.received[-1]["headers"]
    if which == "cle":
        assert sent["x-api-key"] == API_KEY
    else:
        assert sent["authorization"] == f"Bearer {ACCESS_TOKEN}"
        assert len(provider.tokens) == 1


# --- Critère 5 : le secret n'apparaît nulle part en clair, un test par endroit -----------------


async def _everything_said(space: ApiSpace, provider: Provider) -> list[Response]:
    """Les deux catégories sur une API qui renvoie ce qu'elle reçoit : la clé en paramètre
    d'URL (l'adresse revient dans la réponse) et le client OAuth2 (le jeton obtenu revient).
    Tester, essai, import, détail, compte rendu des erreurs, un refus avec extrait : tout ce
    que l'API d'Ossie a répondu."""
    said: list[Response] = []
    await _declare(space, "cle", {"url": f"{provider.url}/echo"}, "cle-api", _query_key())
    await _declare(
        space, "oauth", {"url": f"{provider.url}/echo"}, "client-oauth", _oauth(provider)
    )
    for slug in ("cle", "oauth"):
        said += list(await _tester_essai_import(space, slug))
        said.append(await space.client.get(_ref(space, slug)))
        said.append(await space.client.post(_ref(space, slug, "/erreurs.csv")))
        refused = {"request": {"url": f"{provider.url}/absent"}, "secret": "cle-api"}
        said.append(
            await space.client.post(
                _ref(space, slug, "/rest/tester"), json={**refused, "auth": _query_key()}
            )
        )
    assert said[-1].json()["error"] == "import_rest_status"
    # L'API a bien reçu les secrets : ils auraient pu revenir partout.
    assert any(API_KEY in r["path"] for r in provider.received)
    assert any(ACCESS_TOKEN in r["headers"].get("authorization", "") for r in provider.received)
    return said


async def test_secret_absent_de_la_declaration_et_du_brouillon(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    await _everything_said(space, provider)
    declaration = await _draft(app, "referentiels/pays/imports/oauth.yaml")
    assert "secret: client-oauth" in declaration and "token_url:" in declaration
    assert "client_id" not in declaration
    values = await _values(space)
    # La valeur importée venait de la réponse : la clé et le jeton y sont masqués.
    assert values["EC"] == "Bearer ***  /echo"
    async with app.state.pool.acquire() as conn:
        drafts = await conn.fetch("SELECT path, content FROM draft_objects")
    stored = "\n".join(bytes(r["content"] or b"").decode("utf-8", "replace") for r in drafts)
    for secret in (*SECRETS, CLIENT_ID + ":" + CLIENT_SECRET):
        assert secret not in stored


async def test_secret_absent_du_journal(app: FastAPI, space: ApiSpace, provider: Provider) -> None:
    await _everything_said(space, provider)
    assert await _journal_count(app) == 2
    async with app.state.pool.acquire() as conn:
        audit = await conn.fetch("SELECT * FROM audit_log")
    journal = "\n".join(json.dumps(dict(r), default=str) for r in audit)
    assert "api_oauth2_client" in journal  # la création du secret, sans sa valeur
    for secret in SECRETS:
        assert secret not in journal
    assert CLIENT_SECRET not in await _everything_stored(app)


async def test_secret_absent_des_reponses_d_api(space: ApiSpace, provider: Provider) -> None:
    said = await _everything_said(space, provider)
    listed = await space.client.get("/api/secrets")
    for answer in [*said, listed]:
        for secret in SECRETS:
            assert secret not in answer.text
    # Les réponses de l'API lue arrivent masquées dans l'aperçu.
    assert json.loads(said[0].json()["content"]) == [{"code": "EC", "nom": "  /echo?api_key=***"}]


async def test_secret_absent_des_logs(
    space: ApiSpace, provider: Provider, capfd: pytest.CaptureFixture[str]
) -> None:
    await _everything_said(space, provider)
    wrong = await _declare(
        space, "faux", {"url": f"{provider.url}/pays"}, "client-faux", _oauth(provider)
    )
    assert wrong["secret"] == "client-faux"
    refused = await space.client.post(_ref(space, "faux", "/rest/tester"))
    assert refused.json()["error"] == "import_api_oauth2_token_http_error"
    logs = capfd.readouterr()
    text = logs.out + logs.err
    assert "import_rest_call" in text and "import_api_oauth2_token_refused" in text
    for secret in (*SECRETS, "faux-secret"):
        assert secret not in text
