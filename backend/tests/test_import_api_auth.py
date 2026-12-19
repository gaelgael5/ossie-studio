"""Imports par API : secrets « clé d'API » (en-tête ou paramètre d'URL) et « client OAuth2 »
(flux client credentials), ticket docflow 9f2bbf44, epic « Imports par API ».

Deux catégories de secret s'ajoutent à `api_token` et `api_basic`, portées par urban-http
(`AuthSpec` « apikey » et « oauth2-client-credentials »). Depuis le ticket 06e4a2f2, le
mode d'authentification, ce qui n'est pas secret (nom et emplacement de la clé, adresse du
jeton, portée, audience, envoi de l'identifiant) et le secret sont portés par la connexion
d'API de l'espace que cite l'import, jamais par sa déclaration. Le secret ne part qu'à
l'adresse de base de la connexion et, en OAuth2, l'identifiant et le secret du client à
l'adresse du jeton de la connexion seulement. Ni la clé, ni le secret du client, ni le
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
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from ossie_studio.connections import api_connections as apis
from ossie_studio.crypto import SecretValue
from ossie_studio.imports.api_auth import AuthSettings, auth_document, parse_auth
from ossie_studio.imports.api_pages import bind
from ossie_studio.imports.declaration import (
    ImportDeclaration,
    check_declaration,
    dump_declaration,
    legacy_keys,
    parse_declaration,
)
from ossie_studio.imports.rest import SECRET_AUTH, RestError, auth_for, call, secret_forms
from ossie_studio.imports.rest_request import RestRequestError, parse_request
from ossie_studio.problems import Problem
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.secretstore.categories import SECRET_CATEGORIES
from tests.space_connection_helpers import add_api_connection, insert_space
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
    # L'hôte (en-tête Host) de chaque demande de jeton, dans l'ordre de `tokens`.
    token_hosts: list[str] = field(default_factory=list)

    def api_calls(self) -> int:
        return len(self.received)

    def elsewhere(self) -> str:
        """Une autre origine que l'adresse de base des connexions (autre nom d'hôte), servie
        par le même serveur : ce qui y part est noté comme le reste."""
        return self.url.replace("127.0.0.1", "localhost")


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
    token_hosts: list[str] = []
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
            token_hosts.append(self.headers.get("Host", ""))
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
            elif parts.path == "/pages-ailleurs":
                # La page suivante annoncée est sur une autre origine que l'adresse de base.
                other = base[0].replace("127.0.0.1", "localhost")
                link = f'<{other}/pages-ailleurs?page=2>; rel="next"'
                self._send(200, [PAYS[0]], {"Link": link})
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
        yield Provider(url, received, tokens, token_hosts)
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


def test_reglages_lus_ranges_et_gardes_par_la_connexion() -> None:
    assert parse_auth(None) == AuthSettings()
    assert auth_document(parse_auth({})) is None
    key = parse_auth({"name": " X-API-Key ", "location": "header"})
    assert auth_document(key) == {"name": "X-API-Key", "location": "header"}
    # Emplacement par défaut : l'en-tête ; envoi de l'identifiant par défaut : Basic.
    assert auth_document(parse_auth({"name": "api_key"})) == {
        "name": "api_key",
        "location": "header",
    }
    oauth = parse_auth({"token_url": "https://auth.example.org/token", "scope": "lecture"})
    assert auth_document(oauth) == {
        "token_url": "https://auth.example.org/token",
        "scope": "lecture",
        "client_auth": "basic",
    }
    # La connexion garde les réglages qu'exige son mode, et ceux-là seulement.
    mixed = {"name": "X-API-Key", "token_url": "https://auth.example.org/token", "scope": "s"}
    assert apis.auth_stored(apis.check_auth("apikey", mixed)) == {
        "name": "X-API-Key",
        "location": "header",
    }
    assert apis.auth_stored(apis.check_auth("oauth2", mixed)) == {
        "token_url": "https://auth.example.org/token",
        "scope": "s",
        "client_auth": "basic",
    }
    for mode in ("none", "bearer", "basic"):
        assert apis.auth_stored(apis.check_auth(mode, mixed)) == {}
    # Le réglage qu'exige le mode manque : refus nommé.
    for mode, needed in (("apikey", "auth.name"), ("oauth2", "auth.token_url")):
        with pytest.raises(RestRequestError) as refused:
            apis.check_auth(mode, {})
        assert (refused.value.code, refused.value.field) == (apis.AUTH_INCOMPLETE, needed)


def test_reglages_d_authentification_jamais_dans_la_declaration() -> None:
    """Une déclaration au nouveau format n'écrit aucun réglage d'authentification : ceux de
    la connexion. Un fichier qui en porte (`auth`, même mal formé) est de l'ancien format :
    refusé tel quel, jamais converti en silence."""
    decl = ImportDeclaration(
        "pays", "Pays", "rest", connection="cle-api", request={"path": "/pays"}
    )
    text = dump_declaration(decl)
    assert "auth" not in text and "secret" not in text
    assert parse_declaration("pays", text) == decl
    assert check_declaration(decl) == []
    legacy = parse_declaration(
        "pays",
        "label: Pays\nformat: rest\nconnection: cle-api\n"
        "auth:\n  name: X-API-Key\n  location: header\nrequest:\n  path: /pays\n",
    )
    assert legacy_keys(legacy) == ["auth"]
    assert check_declaration(legacy) == [Problem("connection", "import_api_legacy_format", "auth")]
    assert "auth:\n  name: X-API-Key\n  location: header\n" in dump_declaration(legacy)
    bad = parse_declaration("pays", "label: Pays\nformat: rest\nauth:\n  value: s3cret\n")
    assert [(p.path, p.code) for p in check_declaration(bad)] == [
        ("connection", "import_api_legacy_format")
    ]


@pytest.mark.parametrize(
    ("data", "field_"),
    [
        ([], "auth"),
        # Jamais une valeur secrète dans les réglages : aucune clé de plus.
        ({"value": "x"}, "auth.value"),
        ({"client_secret": "x"}, "auth.client_secret"),
        ({"name": "X API Key"}, "auth.name"),
        ({"name": "api key", "location": "query"}, "auth.name"),
        ({"name": "k", "location": "body"}, "auth.location"),
        ({"token_url": "ftp://auth/token"}, "auth.token_url"),
        ({"token_url": "https://a.example.org", "client_auth": "jwt"}, "auth.client_auth"),
        ({"scope": "a\nb"}, "auth.scope"),
    ],
)
def test_reglages_mal_formes(data: Any, field_: str) -> None:
    with pytest.raises(RestRequestError) as refused:
        parse_auth(data)
    assert (refused.value.code, refused.value.field) == ("import_api_auth_invalid", field_)


def test_quatre_categories_seulement() -> None:
    """Critère 6 : les catégories de forge, de base, Listmonk, OIDC… restent refusées ; seules
    les quatre catégories des imports par API sont portées par urban-http, une par mode
    d'authentification d'une connexion d'API."""
    assert set(SECRET_AUTH) == {"api_token", "api_basic", "api_key", "api_oauth2_client"}
    assert apis.CATEGORY_OF_MODE == {kind: category for category, kind in SECRET_AUTH.items()}
    assert set(apis.MODES) == {"none", *SECRET_AUTH.values()}
    for category in set(SECRET_CATEGORIES) - set(SECRET_AUTH):
        with pytest.raises(RestError) as refused:
            auth_for(category, SecretValue("x"), parse_auth(_header_key()))
        assert refused.value.code == "import_rest_secret_unsupported"


def test_secret_porte_par_urban_http() -> None:
    key = auth_for("api_key", SecretValue(API_KEY), parse_auth(_query_key()))
    assert (key.kind, key.name, key.location, key.value) == ("apikey", "api_key", "query", API_KEY)
    settings = parse_auth(
        {
            "token_url": "https://auth.example.org/t",
            "scope": "s",
            "audience": "a",
            "client_auth": "body",
        }
    )
    oauth = auth_for("api_oauth2_client", SecretValue(f"{CLIENT_ID}:{CLIENT_SECRET}"), settings)
    assert (oauth.kind, oauth.client_id, oauth.client_secret) == (
        "oauth2-client-credentials",
        CLIENT_ID,
        CLIENT_SECRET,
    )
    assert (oauth.token_url, oauth.scope, oauth.audience, oauth.client_auth) == (
        "https://auth.example.org/t",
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
        parse_auth({"token_url": "https://auth.example.org/t"}),
    )
    assert CLIENT_SECRET in secret_forms(oauth) and CLIENT_ID not in secret_forms(oauth)
    assert ACCESS_TOKEN in secret_forms(oauth, ACCESS_TOKEN)


# --- L'appel, contre le serveur local --------------------------------------------------------


def _get(p: Provider, path: str) -> Any:
    return bind(parse_request({"method": "GET", "path": path}), p.url)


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
        _oauth(provider, scope="lecture:pays", audience="https://api.example.org", client_auth=how)
    )
    auth = auth_for("api_oauth2_client", SecretValue(f"{CLIENT_ID}:{CLIENT_SECRET}"), settings)
    answer = call(_get(provider, "/echo"), auth)
    assert provider.received[-1]["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"
    assert provider.tokens == [
        {
            "grant_type": "client_credentials",
            "scope": "lecture:pays",
            "audience": "https://api.example.org",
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

# Les connexions d'API de l'espace des tests, toutes sous l'adresse du serveur local : leur
# slug, leur mode, la valeur rangée de leur secret et leurs réglages (`_oauth` : l'adresse du
# jeton du serveur local).
CONNECTIONS: tuple[tuple[str, str, str, str], ...] = (
    ("cle-entete", "Clé en en-tête", "apikey", API_KEY),
    ("cle-param", "Clé en paramètre", "apikey", API_KEY),
    ("client-oauth", "Client OAuth2", "oauth2", f"{CLIENT_ID}:{CLIENT_SECRET}"),
    ("client-faux", "Client OAuth2 faux", "oauth2", f"{CLIENT_ID}:faux-secret"),
)


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path, provider: Provider) -> ApiSpace:
    """L'espace et ses connexions d'API, rangées sans appel (le test par la route a le sien,
    `test_connexion_d_api_creee_modifiee_et_testee_par_la_route`) : ni jeton demandé, ni
    appel noté avant le test."""
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            model_path("pays"): dump_model(MODEL),
            values_path("pays"): dump_values(MODEL, [{"code": "DE", "nom": "Allemagne"}]),
        },
    )
    settings = {
        "cle-entete": _header_key(),
        "cle-param": _query_key(),
        "client-oauth": _oauth(provider),
        "client-faux": _oauth(provider),
    }
    for slug, label, mode, value in CONNECTIONS:
        await add_api_connection(
            app,
            api_space.space_id,
            slug=slug,
            label=label,
            base_url=provider.url,
            mode=mode,
            value=value,
            auth=settings[slug],
        )
    return api_space


def _ref(space: ApiSpace, slug: str, rest: str = "") -> str:
    return f"{space.base}/referentiels/pays/imports/{slug}{rest}"


def _apis(space: ApiSpace, rest: str = "") -> str:
    return f"/api/spaces/{space.space_id}/connections/apis{rest}"


async def _listed(space: ApiSpace) -> dict[str, dict[str, Any]]:
    """Les connexions d'API de l'espace, par slug, telles que l'écran les lit."""
    listed = await space.client.get(f"/api/spaces/{space.space_id}/connections")
    assert listed.status_code == 200, listed.text
    return {c["slug"]: c for c in listed.json()["apis"]}


async def _declare(
    space: ApiSpace,
    slug: str,
    path: str,
    connection: str,
    *,
    fmt: str = "rest",
    pagination: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Un import par API (sans contrat, facultatif) : connexion de l'espace, chemin de la
    requête, template. Rend la réponse de l'enregistrement."""
    created = await space.client.post(
        f"{space.base}/referentiels/pays/imports",
        json={"label": f"Depuis l'API ({slug})", "slug": slug, "format": fmt},
    )
    assert created.status_code == 201, created.text
    request = {**GRAPHQL, "path": path} if fmt == "graphql" else {"path": path}
    saved = await space.client.put(
        _ref(space, slug, f"/{fmt}"),
        json={"connection": connection, "request": request, "pagination": pagination},
    )
    assert saved.status_code == 200, saved.text
    body: dict[str, Any] = saved.json()
    assert (body["connection"], body["connection_missing"]) == (connection, False)
    # Ni secret ni réglage d'authentification : ceux de la connexion.
    assert "secret" not in body and "auth" not in body
    written = await space.client.put(
        _ref(space, slug, "/template"), json={"template": PAYS_TEMPLATE}
    )
    assert written.status_code == 200, written.text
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
    sont ceux de la connexion, visibles dans la liste des connexions de l'espace ; le détail
    de l'import nomme la connexion et son adresse de base."""
    saved = await _declare(space, "cle", "/pays", "cle-entete")
    assert (saved["connection_label"], saved["connection_base_url"]) == (
        "Clé en en-tête",
        provider.url,
    )
    connection = (await _listed(space))["cle-entete"]
    assert (connection["auth_mode"], connection["auth"], connection["has_secret"]) == (
        "apikey",
        {"name": "X-API-Key", "location": "header"},
        True,
    )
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
    quelle vers le même hôte, sous l'adresse de base de la connexion."""
    await _declare(space, "param", "/pages", "cle-param", pagination={"mode": "link", "items": ""})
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
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Critère 3 : OAuth2 client credentials sur un faux fournisseur (adresse du jeton de la
    connexion et API) : Tester, essai et import fonctionnent ; deux essais successifs ne
    redemandent pas le jeton (cache en mémoire d'urban-http)."""
    await add_api_connection(
        app,
        space.space_id,
        slug="client-lecture",
        label="Client en lecture",
        base_url=provider.url,
        mode="oauth2",
        value=f"{CLIENT_ID}:{CLIENT_SECRET}",
        auth=_oauth(provider, scope="lecture", audience="https://api.example.org"),
    )
    await _declare(space, "oauth", "/pays", "client-lecture")
    assert (await _listed(space))["client-lecture"]["auth"] == {
        "token_url": f"{provider.url}/oauth/token",
        "scope": "lecture",
        "audience": "https://api.example.org",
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


async def test_oauth2_le_client_ne_part_qu_a_l_adresse_du_jeton_de_la_connexion(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Critère 5 du ticket 06e4a2f2 : l'identifiant et le secret du client partent à
    l'adresse du jeton de la connexion, et là seulement (ici une autre origine que
    l'adresse de base) ; le jeton obtenu part sous l'adresse de base seulement. La
    déclaration et la requête affichée ne peuvent déplacer ni l'un ni l'autre : une page
    suivante annoncée ailleurs est refusée, sans appel."""
    other = provider.elsewhere()
    await add_api_connection(
        app,
        space.space_id,
        slug="client-ailleurs",
        label="Client au jeton ailleurs",
        base_url=provider.url,
        mode="oauth2",
        value=f"{CLIENT_ID}:{CLIENT_SECRET}",
        auth={"token_url": f"{other}/oauth/token", "client_auth": "body", "scope": "ailleurs"},
    )
    await _declare(space, "oauth", "/echo", "client-ailleurs")
    tested, trial, done = await _tester_essai_import(space, "oauth")
    assert (tested.json()["count"], trial.json()["new"], done.json()["new"]) == (1, 1, 1)
    # Le client est allé à l'adresse du jeton, et le jeton n'a pas été redemandé.
    assert provider.tokens == [
        {
            "grant_type": "client_credentials",
            "scope": "ailleurs",
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "how": "body",
        }
    ]
    assert [h.split(":")[0] for h in provider.token_hosts] == ["localhost"]
    # L'API, sous l'adresse de base, n'a reçu que le jeton obtenu.
    assert provider.api_calls() == 3
    for received in provider.received:
        assert received["headers"]["host"].split(":")[0] == "127.0.0.1"
        assert received["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"
        sent = json.dumps(received)
        assert CLIENT_SECRET not in sent and CLIENT_ID not in sent
    for answer in (tested, trial, done):
        for secret in SECRETS:
            assert secret not in answer.text

    # Ni réglage d'authentification, ni adresse dans ce qui est affiché : refusés, rien ne
    # part.
    calls, tokens = provider.api_calls(), len(provider.tokens)
    moved_token = {
        "connection": "client-ailleurs",
        "request": {"path": "/echo"},
        "auth": {"token_url": f"{provider.url}/oauth/token"},
    }
    refused = await space.client.post(_ref(space, "oauth", "/rest/tester"), json=moved_token)
    assert refused.status_code == 422, refused.text
    other_host = other.split("://", 1)[1]
    for path in (f"//{other_host}/echo", f"{other}/echo"):
        shown = {"connection": "client-ailleurs", "request": {"path": path}}
        outside = await space.client.post(_ref(space, "oauth", "/rest/tester"), json=shown)
        assert (outside.status_code, outside.json()["error"]) == (400, "import_api_path_outside")
    # Une page suivante annoncée sur une autre origine : refusée avant de la demander.
    paged = {
        "connection": "client-ailleurs",
        "request": {"path": "/pages-ailleurs"},
        "pagination": {"mode": "link", "items": ""},
    }
    foreign = await space.client.post(
        _ref(space, "oauth", "/import"), data={"rest": json.dumps(paged)}
    )
    assert (foreign.status_code, foreign.json()["error"]) == (502, "import_api_next_foreign")
    assert provider.api_calls() == calls + 1  # la première page, sous l'adresse de base
    assert provider.received[-1]["path"] == "/pages-ailleurs"
    assert len(provider.tokens) == tokens
    assert all(r["headers"]["host"].split(":")[0] == "127.0.0.1" for r in provider.received)


async def test_oauth2_mauvais_secret_rien_n_est_importe(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Critère 4 : un mauvais secret client (`invalid_client`) : refus traduit avec le
    statut, ni l'API n'est appelée ni rien n'est importé ou journalisé."""
    await _declare(space, "faux", "/pays", "client-faux")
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


async def test_reglages_incomplets_de_la_connexion_ou_ecrits_dans_la_requete(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Une connexion dont le réglage qu'exige son mode a disparu (nom de la clé, adresse du
    jeton ; écrits hors d'Ossie) : refus nommé avant tout appel. Des réglages
    d'authentification ou un secret envoyés avec la requête ne sont ni enregistrés ni
    appliqués : ce ne sont plus des champs d'un import."""
    await _declare(space, "cle", "/pays", "cle-entete")
    await _declare(space, "oauth", "/pays", "client-oauth")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE api_connections SET auth = '{}'::jsonb WHERE space_id = $1 "
            "AND slug IN ('cle-entete', 'client-oauth')",
            uuid.UUID(space.space_id),
        )
    for slug, connection, category, needed in (
        ("cle", "cle-entete", "api_key", "auth.name"),
        ("oauth", "client-oauth", "api_oauth2_client", "auth.token_url"),
    ):
        refused = await space.client.post(_ref(space, slug, "/rest/tester"))
        assert (refused.status_code, refused.json()) == (
            422,
            {
                "error": "import_api_auth_incomplete",
                "error_args": {"connection": connection, "category": category, "field": needed},
            },
        )
    for extra in ({"auth": {"name": "X-API-Key"}}, {"secret": "cle-entete"}):
        shown = {"connection": "cle-param", "request": {"path": "/pays"}, **extra}
        for answer in (
            await space.client.put(_ref(space, "cle", "/rest"), json=shown),
            await space.client.post(_ref(space, "cle", "/rest/tester"), json=shown),
        ):
            assert answer.status_code == 422, answer.text
            assert answer.json()["error"] == "invalid_request"
    assert (await space.client.get(_ref(space, "cle"))).json()["connection"] == "cle-entete"
    assert provider.api_calls() == 0 and provider.tokens == []


async def test_connexion_affichee_non_enregistree(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Tester, l'essai et l'import appliquent la connexion affichée sans l'enregistrer ; le
    journal signale un import fait avec une connexion non enregistrée."""
    await _declare(space, "affiche", "/pays", "cle-entete")
    shown = {"connection": "cle-param", "request": {"path": "/pays"}}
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
    # La même connexion que celle enregistrée : rien à signaler.
    same = {**shown, "connection": "cle-entete"}
    again = await space.client.post(
        _ref(space, "affiche", "/import"), data={"rest": json.dumps(same)}
    )
    assert again.status_code == 200, again.text
    assert provider.received[-1]["headers"]["x-api-key"] == API_KEY
    async with app.state.pool.acquire() as conn:
        detail_row = await conn.fetchval(
            "SELECT detail FROM audit_log WHERE id = $1", again.json()["run_id"]
        )
    journal = detail_row if isinstance(detail_row, dict) else json.loads(detail_row)
    assert "unsaved" not in journal
    detail = await space.client.get(_ref(space, "affiche"))
    assert detail.json()["connection"] == "cle-entete"


async def test_connexion_supprimee_ou_secret_hors_de_l_espace_ni_essai_ni_import(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """Critère 7 (ticket 9f2bbf44), sous connexion : la connexion à clé d'API supprimée
    (l'import n'est pas publié, rien ne la cite), l'import le signale ; la connexion OAuth2
    dont le secret n'est pas un secret de son espace (rangé hors d'Ossie) : le secret n'est
    pas lu. Ni Tester, ni l'essai, ni l'import ne partent, ni jeton demandé."""
    await _declare(space, "cle", "/pays", "cle-entete")
    await _declare(space, "oauth", "/pays", "client-oauth")
    removed = await space.client.delete(
        _apis(space, f"/{(await _listed(space))['cle-entete']['id']}")
    )
    assert removed.status_code == 204, removed.text
    async with app.state.pool.acquire() as conn:
        like = await conn.fetchval("SELECT id FROM connections WHERE space_id IS NULL LIMIT 1")
        other = await insert_space(conn, name="autre", like=like, repo_url=f"{space.url}-autre")
        foreign = await conn.fetchval("SELECT slug FROM secrets WHERE space_id = $1", other)
        await conn.execute(
            "UPDATE api_connections SET secret_slug = $1 WHERE space_id = $2 "
            "AND slug = 'client-oauth'",
            foreign,
            uuid.UUID(space.space_id),
        )
    assert (await space.client.get(_ref(space, "cle"))).json()["connection_missing"] is True
    for slug, refused in (
        (
            "cle",
            {
                "error": "import_api_connection_not_in_space",
                "error_args": {"connection": "cle-entete"},
            },
        ),
        (
            "oauth",
            {
                "error": "import_api_connection_secret_missing",
                "error_args": {"connection": "client-oauth"},
            },
        ),
    ):
        for answer in (
            await space.client.post(_ref(space, slug, "/rest/tester")),
            await space.client.post(_ref(space, slug, "/essai"), json={"template": PAYS_TEMPLATE}),
            await space.client.post(_ref(space, slug, "/import")),
        ):
            assert (answer.status_code, answer.json()) == (409, refused)
    assert provider.api_calls() == 0 and provider.tokens == []
    assert set(await _values(space)) == {"DE"}


GRAPHQL = {"path": "", "query": "query {\n  pays {\n    code\n    nom\n  }\n}\n", "variables": {}}


@pytest.mark.parametrize("which", ["cle", "oauth"])
async def test_graphql_cle_d_api_et_oauth2(space: ApiSpace, provider: Provider, which: str) -> None:
    """Critère 8 : les critères 1 et 3 passent aussi en GraphQL (même appel par urban-http)."""
    connection = "cle-entete" if which == "cle" else "client-oauth"
    await _declare(space, "gql", "/graphql", connection, fmt="graphql")
    tested, trial, done = await _tester_essai_import(space, "gql", "graphql")
    assert (tested.json()["status"], tested.json()["count"]) == (200, 2)
    assert (trial.json()["new"], done.json()["new"]) == (2, 2)
    assert set(await _values(space)) == {"DE", "FR", "BE"}
    assert provider.received[-1]["path"] == "/graphql"
    sent = provider.received[-1]["headers"]
    if which == "cle":
        assert sent["x-api-key"] == API_KEY
    else:
        assert sent["authorization"] == f"Bearer {ACCESS_TOKEN}"
        assert len(provider.tokens) == 1


# --- La connexion d'API créée, modifiée et testée par la route (ticket 06e4a2f2) ---------------


async def test_connexion_d_api_creee_modifiee_et_testee_par_la_route(
    app: FastAPI, space: ApiSpace, provider: Provider
) -> None:
    """La route de l'espace crée la connexion après l'avoir testée (un `GET` de l'adresse de
    base, avec son authentification) : un formulaire incomplet ou une API qui refuse le
    secret, et rien n'est enregistré. Le secret ne part qu'à l'adresse de base et, en
    OAuth2, à l'adresse du jeton ; changer l'une ou l'autre, ou le mode, exige de le
    saisir à nouveau. Le test garde son résultat. Le journal ne garde aucun secret."""
    created = await space.client.post(
        _apis(space),
        json={
            "label": "Clé par la route",
            "slug": "cle-route",
            "base_url": f"{provider.url}/",
            "auth_mode": "apikey",
            "auth": _header_key(),
            "secret": API_KEY,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["base_url"], body["auth"], body["has_secret"], body["last_status"]) == (
        provider.url,
        {"name": "X-API-Key", "location": "header"},
        True,
        "valid",
    )
    assert API_KEY not in created.text
    assert (provider.received[-1]["path"], provider.received[-1]["headers"]["x-api-key"]) == (
        "/",
        API_KEY,
    )
    async with app.state.pool.acquire() as conn:
        stored = await conn.fetchrow(
            "SELECT s.category, s.space_id, s.owner_id FROM api_connections a "
            "JOIN secrets s ON s.slug = a.secret_slug WHERE a.id = $1",
            uuid.UUID(body["id"]),
        )
    assert (stored["category"], str(stored["space_id"]), stored["owner_id"]) == (
        "api_key",
        space.space_id,
        None,
    )

    # L'API refuse le secret : rien n'est enregistré.
    wrong = await space.client.post(
        _apis(space),
        json={
            "label": "Clé refusée",
            "slug": "cle-refusee",
            "base_url": provider.url,
            "auth_mode": "apikey",
            "auth": _header_key(),
            "secret": "mauvaise-cle",
        },
    )
    assert (wrong.status_code, wrong.json()) == (
        400,
        {"error": "api_connection_auth_refused", "error_args": {"http_status": 401}},
    )
    assert "cle-refusee" not in await _listed(space)

    # Un formulaire incomplet ou mal formé : refusé avant tout appel, champ par champ.
    calls, tokens = provider.api_calls(), len(provider.tokens)
    oauth = {
        "label": "Client",
        "base_url": provider.url,
        "auth_mode": "oauth2",
        "auth": _oauth(provider),
        "identifier": CLIENT_ID,
        "secret": CLIENT_SECRET,
    }
    key = {**oauth, "auth_mode": "apikey", "auth": _header_key(), "identifier": ""}
    for form, fields in (
        ({**key, "label": " "}, ["label_required"]),
        ({**key, "base_url": "ftp://api.example.org"}, ["api_base_url_invalid"]),
        ({**key, "base_url": "https://api.example.org/?a=1"}, ["api_base_url_invalid"]),
        ({**key, "auth_mode": "jwt"}, ["api_auth_mode_invalid"]),
        ({**key, "auth": {}}, ["api_key_name_required"]),
        ({**key, "auth": {"name": "X API Key"}}, ["api_key_name_invalid"]),
        ({**key, "auth": {"name": "X-API-Key", "value": API_KEY}}, ["api_auth_settings_invalid"]),
        ({**key, "secret": ""}, ["secret_required"]),
        ({**oauth, "auth": {}}, ["api_token_url_required"]),
        ({**oauth, "auth": {"token_url": "pas une adresse"}}, ["api_token_url_invalid"]),
        ({**oauth, "identifier": ""}, ["api_identifier_required"]),
        ({**oauth, "identifier": "client:ossie"}, ["api_identifier_invalid"]),
    ):
        refused = await space.client.post(_apis(space), json=form)
        assert (refused.status_code, refused.json()) == (
            400,
            {"error": "invalid_request", "error_args": {"fields": fields}},
        ), form
        assert API_KEY not in refused.text and CLIENT_SECRET not in refused.text
    assert (provider.api_calls(), len(provider.tokens)) == (calls, tokens)

    # OAuth2 : le client part à l'adresse du jeton, le jeton obtenu à l'adresse de base.
    client = await space.client.post(
        _apis(space),
        json={
            **oauth,
            "label": "Client par la route",
            "slug": "client-route",
            "auth": _oauth(provider, scope="route", client_auth="body"),
        },
    )
    assert client.status_code == 201, client.text
    assert client.json()["auth"] == {
        "token_url": f"{provider.url}/oauth/token",
        "scope": "route",
        "client_auth": "body",
    }
    assert provider.tokens[-1]["client_secret"] == CLIENT_SECRET
    assert provider.received[-1]["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"
    assert CLIENT_SECRET not in client.text and ACCESS_TOKEN not in client.text
    url = _apis(space, f"/{client.json()['id']}")

    # Le secret en place ne part pas vers une autre adresse, ni sous un autre mode.
    calls, tokens = provider.api_calls(), len(provider.tokens)
    other = provider.elsewhere()
    kept = {"label": "Client par la route", "base_url": provider.url, "auth_mode": "oauth2"}
    for form, fields in (
        (
            {**kept, "auth": _oauth(provider, scope="route", token_url=f"{other}/oauth/token")},
            ["secret_required_new_address"],
        ),
        (
            {**kept, "base_url": other, "auth": _oauth(provider, scope="route")},
            ["secret_required_new_address"],
        ),
        ({**kept, "auth_mode": "apikey", "auth": _header_key()}, ["secret_required"]),
    ):
        refused = await space.client.put(url, json=form)
        assert (refused.status_code, refused.json()) == (
            400,
            {"error": "invalid_request", "error_args": {"fields": fields}},
        ), form
    assert (provider.api_calls(), len(provider.tokens)) == (calls, tokens)
    # Même adresse du jeton, même adresse de base : le secret en place sert, et la
    # connexion est testée avant d'être enregistrée.
    scoped = await space.client.put(
        url, json={**kept, "auth": _oauth(provider, scope="autre", client_auth="body")}
    )
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["auth"]["scope"] == "autre"
    assert provider.tokens[-1]["scope"] == "autre"
    # Une autre adresse du jeton, le secret saisi à nouveau : il part là, et là seulement.
    moved = await space.client.put(
        url,
        json={
            **kept,
            "auth": _oauth(provider, scope="ailleurs", token_url=f"{other}/oauth/token"),
            "identifier": CLIENT_ID,
            "secret": CLIENT_SECRET,
        },
    )
    assert moved.status_code == 200, moved.text
    assert provider.token_hosts[-1].split(":")[0] == "localhost"
    assert provider.tokens[-1]["scope"] == "ailleurs"
    # Un autre mode : un nouveau secret, de sa catégorie ; l'ancien est supprimé.
    async with app.state.pool.acquire() as conn:
        before = await conn.fetchval(
            "SELECT secret_slug FROM api_connections WHERE id = $1",
            uuid.UUID(client.json()["id"]),
        )
    rekeyed = await space.client.put(
        url, json={**kept, "auth_mode": "apikey", "auth": _header_key(), "secret": API_KEY}
    )
    assert rekeyed.status_code == 200, rekeyed.text
    assert (rekeyed.json()["auth_mode"], rekeyed.json()["has_secret"]) == ("apikey", True)
    assert provider.received[-1]["headers"]["x-api-key"] == API_KEY
    async with app.state.pool.acquire() as conn:
        left = await conn.fetchval("SELECT count(*) FROM secrets WHERE slug = $1", before)
        category = await conn.fetchval(
            "SELECT s.category FROM api_connections a JOIN secrets s ON s.slug = a.secret_slug "
            "WHERE a.id = $1",
            uuid.UUID(client.json()["id"]),
        )
    assert (left, category) == (0, "api_key")

    # Le test garde son résultat : refusé pour le client faux, valide pour la clé.
    connections = await _listed(space)
    failed = await space.client.post(_apis(space, f"/{connections['client-faux']['id']}/test"))
    assert failed.status_code == 200, failed.text
    assert (failed.json()["last_status"], failed.json()["last_error_code"]) == (
        "error",
        "import_api_oauth2_token_http_error",
    )
    passed = await space.client.post(_apis(space, f"/{connections['cle-entete']['id']}/test"))
    assert (passed.json()["last_status"], passed.json()["last_error_code"]) == ("valid", None)

    async with app.state.pool.acquire() as conn:
        audit = await conn.fetch(
            "SELECT * FROM audit_log WHERE object_type = 'space_api_connection'"
        )
    journal = "\n".join(json.dumps(dict(r), default=str) for r in audit)
    assert len(audit) == 5  # deux créations, trois modifications
    assert f"{other}/oauth/token" in journal and "oauth2_endpoint" in journal
    for secret in (*SECRETS, "mauvaise-cle"):
        assert secret not in journal


# --- Critère 5 : le secret n'apparaît nulle part en clair, un test par endroit -----------------


async def _everything_said(space: ApiSpace, provider: Provider) -> list[Response]:
    """Les deux catégories sur une API qui renvoie ce qu'elle reçoit : la clé en paramètre
    d'URL (l'adresse revient dans la réponse) et le client OAuth2 (le jeton obtenu revient).
    Tester, essai, import, détail, compte rendu des erreurs, un refus avec extrait : tout ce
    que l'API d'Ossie a répondu."""
    said: list[Response] = []
    await _declare(space, "cle", "/echo", "cle-param")
    await _declare(space, "oauth", "/echo", "client-oauth")
    for slug in ("cle", "oauth"):
        said += list(await _tester_essai_import(space, slug))
        said.append(await space.client.get(_ref(space, slug)))
        said.append(await space.client.post(_ref(space, slug, "/erreurs.csv")))
        refused = {"connection": "cle-param", "request": {"path": "/absent"}}
        said.append(await space.client.post(_ref(space, slug, "/rest/tester"), json=refused))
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
    assert "connection: client-oauth" in declaration and "path: /echo" in declaration
    # Ni secret, ni réglage d'authentification, ni adresse : ceux de la connexion.
    for absent in ("secret", "auth:", "token_url", "client_id", "127.0.0.1"):
        assert absent not in declaration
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
    # La création d'une connexion OAuth2 par la route est journalisée, sans son secret.
    created = await space.client.post(
        _apis(space),
        json={
            "label": "Client journalisé",
            "base_url": provider.url,
            "auth_mode": "oauth2",
            "auth": _oauth(provider, scope="journal"),
            "identifier": CLIENT_ID,
            "secret": CLIENT_SECRET,
        },
    )
    assert created.status_code == 201, created.text
    async with app.state.pool.acquire() as conn:
        audit = await conn.fetch("SELECT * FROM audit_log")
    journal = "\n".join(json.dumps(dict(r), default=str) for r in audit)
    assert "space_api_connection" in journal and "oauth2_endpoint" in journal
    for secret in SECRETS:
        assert secret not in journal
    assert CLIENT_SECRET not in await _everything_stored(app)


async def test_secret_absent_des_reponses_d_api(space: ApiSpace, provider: Provider) -> None:
    said = await _everything_said(space, provider)
    listed = await space.client.get("/api/secrets")
    connections = await space.client.get(f"/api/spaces/{space.space_id}/connections")
    for answer in [*said, listed, connections]:
        for secret in SECRETS:
            assert secret not in answer.text
    # Les réponses de l'API lue arrivent masquées dans l'aperçu.
    assert json.loads(said[0].json()["content"]) == [{"code": "EC", "nom": "  /echo?api_key=***"}]


async def test_secret_absent_des_logs(
    space: ApiSpace, provider: Provider, capfd: pytest.CaptureFixture[str]
) -> None:
    await _everything_said(space, provider)
    wrong = await _declare(space, "faux", "/pays", "client-faux")
    assert wrong["connection"] == "client-faux"
    refused = await space.client.post(_ref(space, "faux", "/rest/tester"))
    assert refused.json()["error"] == "import_api_oauth2_token_http_error"
    logs = capfd.readouterr()
    text = logs.out + logs.err
    assert "import_rest_call" in text and "import_api_oauth2_token_refused" in text
    for secret in (*SECRETS, "faux-secret"):
        assert secret not in text
