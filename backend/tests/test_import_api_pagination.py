"""Imports par API : pagination des réponses, REST et GraphQL (ticket docflow 1d19915c,
epic « Imports par API »). Toutes les pages sont lues, puis cumulées en **une seule
réponse** : le tableau du chemin des éléments, qui désigne les enregistrements (décision
de Gael du 3 décembre 2026, avec ou sans pagination : un enregistrement par élément) ;
Tester n'appelle que la première page ; une erreur, la limite de pages atteinte ou une
page suivante qui sort de l'adresse de base de la connexion d'API (autre hôte, port,
schéma, ou chemin hors du chemin de base, ticket 06e4a2f2) n'importent rien, et le secret
n'y part jamais ; le secret reste masqué partout.

Depuis le ticket 06e4a2f2, l'import cite une connexion d'API de son espace et un chemin :
la requête part à l'adresse de base de la connexion suivie du chemin (`base`).

Aucun appel réseau réel : des serveurs HTTP locaux (127.0.0.1, ports libres) jouent les
API, comme dans `test_import_rest.py` et `test_import_graphql.py` (mandataires neutralisés).
"""

from __future__ import annotations

import base64
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from urban_http import ExecuteResult, HttpRequestModel, HttpResponse

from ossie_studio.crypto import SecretValue
from ossie_studio.imports import api_pages
from ossie_studio.imports.api_pages import bind, fetch_pages, first_request
from ossie_studio.imports.api_target import inside
from ossie_studio.imports.declaration import (
    ImportDeclaration,
    check_declaration,
    dump_declaration,
    parse_declaration,
)
from ossie_studio.imports.graphql_api import call as graphql_call
from ossie_studio.imports.graphql_request import parse_graphql_request
from ossie_studio.imports.pagination import (
    NO_PAGINATION,
    lookup,
    next_link,
    pagination_document,
    parse_pagination,
)
from ossie_studio.imports.rest import RestError, auth_for
from ossie_studio.imports.rest import call as rest_call
from ossie_studio.imports.rest_request import RestRequestError, parse_request
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from ossie_studio.secretstore.destinations import http_destination
from tests.space_connection_helpers import add_api_connection
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_import_rest import API, MODEL, TOKEN, _draft, _everything_stored, loopback_api

ITEMS = [{"code": f"P{n}", "nom": f"Pays {n}"} for n in range(1, 7)]
PAYS_TEMPLATE = '{"code": $.code, "nom": $.nom}\n'
RELAY_QUERY = (
    "query($after: String) {\n  pays(first: 2, after: $after) {\n"
    "    nodes { code nom }\n    pageInfo { hasNextPage endCursor }\n  }\n}\n"
)

# --- Les serveurs HTTP locaux qui jouent les API paginées ---------------------------------------


@dataclass
class PagedApi:
    url: str
    received: list[dict[str, Any]] = field(default_factory=list)
    # L'adresse d'un autre serveur, pour une page suivante qui y pointe.
    other: str = ""

    def paths(self) -> list[str]:
        return [r["path"] for r in self.received]


Answer = tuple[int, Any, dict[str, str]]


def _number(query: dict[str, list[str]], name: str, default: int) -> int:
    return int(query.get(name, [str(default)])[0])


def _route(api: PagedApi, path: str, query: dict[str, list[str]], body: Any, auth: str) -> Answer:
    """La réponse de chaque scénario : (statut, corps JSON ou octets, en-têtes)."""
    page = _number(query, "page", 1)
    if path == "/pages":  # numéro de page, tableau à la racine : 3 pages de 2, puis vide
        size = _number(query, "per_page", 2)
        return 200, ITEMS[(page - 1) * size : page * size], {}
    if path == "/pages-enveloppe":  # numéro de page, tableau dans `items`
        return 200, {"items": ITEMS[(page - 1) * 2 : page * 2], "meta": {"page": page}}, {}
    if path == "/cinq":  # 5 pages pleines de 2 éléments
        return 200, [{"code": f"C{page}{n}", "nom": "x"} for n in range(2)] if page <= 5 else [], {}
    if path == "/offset":
        start, limit = _number(query, "offset", 0), _number(query, "limit", 2)
        return 200, ITEMS[start : start + limit], {}
    if path in ("/curseur", "/curseur-boucle"):
        cursor = query.get("cursor", [""])[0]
        start = {"": 0, "c2": 2, "c4": 4}.get(cursor, 6)
        following = "c2" if path == "/curseur-boucle" else {0: "c2", 2: "c4"}.get(start)
        return 200, {"items": ITEMS[start : start + 2], "meta": {"next_cursor": following}}, {}
    if path in ("/lien", "/lien-jeton", "/lien-ailleurs", "/v1/lien", "/v1/lien-sortie"):
        headers: dict[str, str] = {}
        if page < 3:
            if path == "/lien-ailleurs":
                target = f"{api.other}/lien?page={page + 1}"
            elif path == "/v1/lien-sortie":
                # Même hôte et même port, mais hors du chemin de base `/v1` de la connexion.
                target = f"{api.url}/lien?page={page + 1}"
            elif path == "/lien-jeton":
                # Une API qui recopie le jeton reçu dans l'adresse de la page suivante.
                target = f"{api.url}{path}?page={page + 1}&access_token={auth.split()[-1]}"
            elif page == 1:
                target = f"{api.url}{path}?page=2"
            else:
                target = f"{path}?page=3"  # référence relative (RFC 8288)
            headers["Link"] = f'<{api.url}{path}?page=3>; rel="last", <{target}>; rel="next"'
        return 200, ITEMS[(page - 1) * 2 : page * 2], headers
    if path in ("/panne", "/pas-json", "/lente", "/coupure"):  # la page 2 échoue
        if page == 2 and path == "/coupure":
            return 0, None, {}  # connexion fermée sans réponse (voir `_answer`)
        if page == 2 and path == "/panne":
            return 500, {"message": "panne"}, {}
        if page == 2 and path == "/pas-json":
            return 200, b"<html>maintenance</html>", {}
        if page == 2:
            time.sleep(1.5)
        return 200, ITEMS[(page - 1) * 2 : page * 2], {}
    if path == "/v1/lien-points":  # `..` encodé : remonte au-dessus de `/v1` côté serveur
        link = f'<{api.url}/v1/%2e%2e/lien?page=2>; rel="next"'
        return 200, ITEMS[:2], {"Link": link}
    if path == "/pas-un-tableau":
        return 200, {"items": {"code": "P1"}}, {}
    if path == "/trois":  # sans pagination, la liste imbriquée dans un objet
        return 200, {"items": ITEMS[:3], "total": 3}, {}
    if path == "/graphql-trois":  # sans pagination, un champ racine, liste dans `nodes`
        return 200, {"data": {"pays": {"nodes": ITEMS[:3], "total": 3}}}, {}
    if path == "/graphql":  # connexion Relay
        after = (body or {}).get("variables", {}).get("after")
        start = {None: 0, "c2": 2, "c4": 4}.get(after, 6)
        info = {"hasNextPage": start + 2 < 6, "endCursor": f"c{start + 2}"}
        return 200, {"data": {"pays": {"nodes": ITEMS[start : start + 2], "pageInfo": info}}}, {}
    return 404, {}, {}


def _serve(api_of: Callable[[], PagedApi]) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            api = api_of()
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body = json.loads(raw) if raw else None
            parts = urlsplit(self.path)
            api.received.append(
                {"path": self.path, "headers": dict(self.headers.items()), "body": body}
            )
            auth = self.headers.get("Authorization") or ""
            status, payload, headers = _route(api, parts.path, parse_qs(parts.query), body, auth)
            if status == 0:  # coupure : rien n'est répondu, la connexion se ferme
                self.close_connection = True
                return
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = _answer
        do_POST = _answer

        def log_message(self, *_args: object) -> None:  # silence
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def apis(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[PagedApi, PagedApi]]:
    """Deux serveurs locaux sur deux ports : l'API, et un « autre hôte » qui ne doit
    jamais rien recevoir quand une page suivante y pointe."""
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    loopback_api(monkeypatch)
    holder: dict[str, PagedApi] = {}
    main = _serve(lambda: holder["main"])
    other = _serve(lambda: holder["other"])
    other_url = f"http://127.0.0.1:{other.server_address[1]}"
    holder["main"] = PagedApi(f"http://127.0.0.1:{main.server_address[1]}", other=other_url)
    holder["other"] = PagedApi(other_url)
    try:
        yield holder["main"], holder["other"]
    finally:
        for server in (main, other):
            server.shutdown()
            server.server_close()


@pytest.fixture
def api(apis: tuple[PagedApi, PagedApi]) -> PagedApi:
    return apis[0]


AUTH = auth_for("api_token", SecretValue(TOKEN))

PAGE = {"mode": "page", "items": "", "param": "page", "first": 1, "size_param": "per_page"}
PAGE = {**PAGE, "size": 2}
OFFSET = {"mode": "offset", "items": "", "param": "offset", "size_param": "limit", "size": 2}
CURSOR = {"mode": "cursor", "items": "items", "cursor": "meta.next_cursor", "param": "cursor"}
LINK = {"mode": "link", "items": ""}
RELAY = {"mode": "relay", "items": "pays.nodes", "page_info": "pays.pageInfo"}
# Sans pagination, le chemin des éléments seul (décision du 3 décembre 2026).
NONE_ITEMS = {"mode": "none", "items": "items"}
NONE_NODES = {"mode": "none", "items": "pays.nodes"}
PAYS_QUERY = "query {\n  pays {\n    nodes { code nom }\n    total\n  }\n}\n"


def _rest(
    api: PagedApi, path: str, setting: dict[str, Any] | None, base: str = "", **kw: Any
) -> Any:
    """Les pages de `path` sous l'adresse de base `base` (celle du serveur par défaut)."""
    request = parse_request({"path": path, **kw.pop("request", {})})
    return fetch_pages(request, AUTH, parse_pagination(setting, "rest"), base=base or api.url, **kw)


def _relay(api: PagedApi, setting: dict[str, Any] | None = RELAY, **kw: Any) -> Any:
    request = parse_graphql_request({"path": "/graphql", "query": RELAY_QUERY})
    return fetch_pages(request, AUTH, parse_pagination(setting, "graphql"), base=api.url, **kw)


# --- Le réglage ---------------------------------------------------------------------------------


def test_reglage_lu_range_et_ecrit_dans_la_declaration() -> None:
    page = parse_pagination({**PAGE, "items": "$.data.results", "max_pages": 50}, "rest")
    assert (page.mode, page.param, page.first, page.size, page.max_pages) == (
        "page",
        "page",
        1,
        2,
        50,
    )
    # Les seules clés du mode, toujours dans le même ordre ; « Aucune » n'écrit rien.
    assert pagination_document(parse_pagination({**LINK, "param": "x"}, "rest")) == {
        "mode": "link",
        "items": "",
        "max_pages": 100,
    }
    assert pagination_document(parse_pagination({"mode": "none"}, "rest")) is None
    assert parse_pagination(None, "graphql") == NO_PAGINATION
    relay = parse_pagination(RELAY, "graphql")
    assert (relay.variable, relay.max_pages) == ("after", 100)
    decl = ImportDeclaration(
        "pays-api",
        "Pays",
        "rest",
        connection=API,
        request={"path": "/pays"},
        pagination=pagination_document(parse_pagination(CURSOR, "rest")),
    )
    text = dump_declaration(decl)
    assert "pagination:" in text and "cursor: meta.next_cursor" in text
    assert parse_declaration("pays-api", text) == decl
    assert check_declaration(decl) == []
    bad = ImportDeclaration("x", "X", "rest", pagination={"mode": "relay"})
    assert [(p.path, p.code, p.detail) for p in check_declaration(bad)] == [
        ("pagination", "import_api_pagination_invalid", "pagination.mode")
    ]


def test_chemin_des_elements_sans_pagination_dans_la_declaration() -> None:
    """Décision du 3 décembre : le chemin des éléments se règle en mode « Aucune » ; il est
    le seul gardé de ce mode, et une déclaration d'avant (sans lui) se lit telle quelle."""
    for fmt, setting in (("rest", NONE_ITEMS), ("graphql", NONE_NODES)):
        parsed = parse_pagination({**setting, "param": "page", "size": 5}, fmt)
        assert (parsed.mode, parsed.items, parsed.paged) == ("none", setting["items"], False)
        assert pagination_document(parsed) == setting
    # Vide : « Aucune » d'avant, rien n'est écrit.
    assert parse_pagination({"mode": "none", "items": " "}, "rest") == NO_PAGINATION
    assert pagination_document(parse_pagination({"mode": "none", "items": ""}, "rest")) is None
    decl = ImportDeclaration(
        "pays-api",
        "Pays",
        "rest",
        connection=API,
        request={"path": "/pays"},
        pagination=NONE_ITEMS,
    )
    text = dump_declaration(decl)
    assert "mode: none" in text and "items: items" in text
    assert parse_declaration("pays-api", text) == decl
    assert check_declaration(decl) == []
    # Une déclaration écrite avant cette décision : lue sans changement, chemin compris.
    before = parse_declaration(
        "pays-api",
        f"label: Pays\nformat: rest\nconnection: {API}\nrequest:\n  path: /pays\n"
        "pagination:\n  mode: cursor\n  items: items\n  cursor: meta.next_cursor\n"
        "  param: cursor\n  max_pages: 100\n",
    )
    assert check_declaration(before) == []
    assert parse_pagination(before.pagination, "rest").items == "items"
    assert parse_declaration("x", "label: X\nformat: rest\n").pagination is None
    wrong = ImportDeclaration("x", "X", "graphql", pagination={"mode": "none", "items": "a..b"})
    assert [(p.path, p.code, p.detail) for p in check_declaration(wrong)] == [
        ("pagination", "import_api_pagination_invalid", "pagination.items")
    ]


@pytest.mark.parametrize(
    ("data", "fmt", "field_"),
    [
        ([], "rest", "pagination"),
        ({"mode": "page", "param": "page", "inconnu": 1}, "rest", "pagination.inconnu"),
        ({"mode": "relay", "items": "a", "page_info": "b"}, "rest", "pagination.mode"),
        ({"mode": "page", "param": "page"}, "graphql", "pagination.mode"),
        ({"mode": "page"}, "rest", "pagination.param"),
        ({"mode": "page", "param": "page", "first": 2}, "rest", "pagination.first"),
        ({"mode": "page", "param": "page", "size": 10}, "rest", "pagination.size_param"),
        ({"mode": "page", "param": "page", "size_param": "per_page"}, "rest", "pagination.size"),
        ({"mode": "offset", "param": "offset", "size_param": "limit"}, "rest", "pagination.size"),
        ({**OFFSET, "size": 0}, "rest", "pagination.size"),
        ({"mode": "cursor", "param": "cursor"}, "rest", "pagination.cursor"),
        ({**CURSOR, "cursor": "meta..next"}, "rest", "pagination.cursor"),
        ({**LINK, "max_pages": 1001}, "rest", "pagination.max_pages"),
        ({**LINK, "max_pages": 0}, "rest", "pagination.max_pages"),
        ({"mode": "relay", "page_info": "p"}, "graphql", "pagination.items"),
        ({"mode": "relay", "items": "p.nodes"}, "graphql", "pagination.page_info"),
        ({**RELAY, "variable": "$after"}, "graphql", "pagination.variable"),
    ],
)
def test_reglage_mal_forme(data: Any, fmt: str, field_: str) -> None:
    with pytest.raises(RestRequestError) as refused:
        parse_pagination(data, fmt)
    assert (refused.value.code, refused.value.field) == ("import_api_pagination_invalid", field_)


def test_chemins_json_et_en_tete_link() -> None:
    data = {"data": {"results": [1, 2]}, "liste": [{"a": "x"}]}
    assert lookup(data, "data.results") == [1, 2]
    assert lookup(data, "$.liste.0.a") == "x"
    assert lookup(data, "") is data
    base = "https://api.exemple.fr/v1/pays?page=1"
    github = (
        '<https://api.exemple.fr/v1/pays?page=2>; rel="next", '
        '<https://api.exemple.fr/v1/pays?page=9>; rel="last"'
    )
    assert next_link([github], base) == "https://api.exemple.fr/v1/pays?page=2"
    # Plusieurs en-têtes, plusieurs relations, référence relative.
    assert next_link(['<?page=1>; rel="prev"', '</v1/pays?page=3>; rel="last next"'], base) == (
        "https://api.exemple.fr/v1/pays?page=3"
    )
    assert next_link(['<https://a.fr/x>; rel="last"'], base) is None
    assert next_link([], base) is None


# --- La boucle : chaque mode, sur les serveurs locaux ---------------------------------------------


def test_numero_de_page_trois_pages_puis_une_vide(api: PagedApi) -> None:
    """Critère 1 : 3 pages de 2 éléments, puis 1 page vide : 6 éléments, 4 appels."""
    collected = _rest(api, "/pages", PAGE)
    assert collected.response.data == ITEMS
    assert collected.pages == 4
    assert api.paths() == [f"/pages?page={n}&per_page=2" for n in range(1, 5)]
    # Le secret part à chaque page.
    assert all(r["headers"]["Authorization"] == f"Bearer {TOKEN}" for r in api.received)


def test_cumul_des_elements_de_toutes_les_pages(api: PagedApi) -> None:
    """Décision du 3 décembre : la réponse rendue est le tableau du chemin des éléments,
    cumulé de page en page (le reste de chaque réponse ne passe pas au template)."""
    setting = {"mode": "page", "items": "items", "param": "page", "first": 1}
    collected = _rest(api, "/pages-enveloppe", setting)
    assert collected.response.data == ITEMS
    assert json.loads(collected.response.content) == collected.response.data
    # Sans taille demandée : l'arrêt vient de la page vide.
    assert collected.pages == 4


@pytest.mark.parametrize(
    ("path", "setting", "calls"),
    [
        ("/offset", OFFSET, [f"offset={n}&limit=2" for n in (0, 2, 4, 6)]),
        ("/curseur", CURSOR, ["", "cursor=c2", "cursor=c4"]),
        ("/lien", LINK, ["", "page=2", "page=3"]),
    ],
)
def test_decalage_curseur_et_en_tete_link(
    api: PagedApi, path: str, setting: dict[str, Any], calls: list[str]
) -> None:
    """Critère 2 (REST) : 6 éléments cumulés, chaque mode trouve la page suivante ; le
    curseur (tableau dans `items`) rend lui aussi le tableau, pas l'objet de la réponse."""
    collected = _rest(api, path, setting)
    assert collected.response.data == ITEMS
    # Décalage : 3 pages pleines, puis la page vide qui arrête.
    assert [urlsplit(p).query for p in api.paths()] == calls


def test_connexion_relay(api: PagedApi) -> None:
    """Critère 2 (GraphQL) : `pageInfo.endCursor` passé dans la variable `after`, jusqu'à
    `hasNextPage` faux ; la réponse rendue est le tableau des 6 nœuds (chemin lu dans
    `data`, à la place de « un seul champ racine → sa valeur »)."""
    collected = _relay(api)
    assert collected.response.data == ITEMS
    assert [r["body"]["variables"] for r in api.received] == [{}, {"after": "c2"}, {"after": "c4"}]
    assert collected.pages == 3


def test_tester_n_appelle_que_la_premiere_page(api: PagedApi) -> None:
    """Critère 3 : les éléments de la première page, et la page suivante trouvée."""
    first = _rest(api, "/pages", PAGE, only_first=True)
    assert (first.response.data, first.pages, first.next) == (ITEMS[:2], 1, "2")
    assert len(api.received) == 1
    cursor = _rest(api, "/curseur", CURSOR, only_first=True)
    assert (cursor.response.data, cursor.next) == (ITEMS[:2], "c2")
    assert _rest(api, "/lien", LINK, only_first=True).next == f"{api.url}/lien?page=2"
    relay = _relay(api, only_first=True)
    assert (relay.response.data, relay.next) == (ITEMS[:2], "c2")
    # Une seule page : la page renvoie moins que la taille demandée.
    single = _rest(api, "/pages", {**PAGE, "size": 10}, only_first=True)
    assert (single.next, len(single.response.data)) == (None, 6)


def test_premiere_requete_numero_et_taille_remplaces() -> None:
    request = bind(
        parse_request({"path": "/pays", "query": [["page", "7"], ["q", "x"], ["per_page", "100"]]}),
        "https://api.example.org/v1",
    )
    sent = first_request(request, parse_pagination(PAGE, "rest"))
    assert (sent.url, sent.query) == (
        "https://api.example.org/v1/pays",
        (("page", "1"), ("q", "x"), ("per_page", "2")),
    )
    # Une adresse qui porte déjà le paramètre (celle d'une page suivante `rel="next"`) :
    # il en est retiré, il partirait deux fois.
    linked = parse_request({"path": "/pays", "query": [["per_page", "100"], ["tri", "nom"]]})
    linked = replace(linked, url="https://api.example.org/v1/pays?page=7&q=x")
    sent = first_request(linked, parse_pagination(PAGE, "rest"))
    assert (sent.url, sent.query) == (
        "https://api.example.org/v1/pays?q=x",
        (("per_page", "2"), ("tri", "nom"), ("page", "1")),
    )


def test_aucune_pagination_identique_a_un_appel(api: PagedApi) -> None:
    """Critère 9 : « Aucune » rend exactement ce que rendait l'appel unique."""
    request = parse_request({"path": "/pages-enveloppe"})
    one = rest_call(bind(request, api.url), AUTH)
    collected = fetch_pages(request, AUTH, NO_PAGINATION, base=api.url)
    assert (collected.response.data, collected.response.content, collected.pages) == (
        one.data,
        one.content,
        1,
    )
    graphql_request = parse_graphql_request({"path": "/graphql", "query": RELAY_QUERY})
    assert fetch_pages(graphql_request, AUTH, NO_PAGINATION, base=api.url).response.data == (
        graphql_call(bind(graphql_request, api.url), AUTH).data
    )


def test_aucune_pagination_avec_chemin_des_elements(api: PagedApi) -> None:
    """Critère 10 : sans pagination, le chemin des éléments désigne les enregistrements :
    un appel, et la réponse rendue est le tableau qu'il désigne."""
    collected = _rest(api, "/trois", NONE_ITEMS)
    assert (collected.response.data, collected.pages, collected.next) == (ITEMS[:3], 1, None)
    assert json.loads(collected.response.content) == ITEMS[:3]
    assert len(api.received) == 1
    # GraphQL : le chemin se lit dans `data` et prend le pas sur « un seul champ racine →
    # sa valeur » (qui donnerait l'objet `{"nodes": …, "total": 3}`, un seul enregistrement).
    request = parse_graphql_request({"path": "/graphql-trois", "query": PAYS_QUERY})
    nodes = parse_pagination(NONE_NODES, "graphql")
    assert fetch_pages(request, AUTH, nodes, base=api.url).response.data == ITEMS[:3]
    # Sans chemin : la règle d'avant, telle quelle.
    assert fetch_pages(request, AUTH, NO_PAGINATION, base=api.url).response.data == {
        "nodes": ITEMS[:3],
        "total": 3,
    }


# --- Arrêts en erreur : rien n'est rendu ----------------------------------------------------------


def test_limite_de_pages_atteinte(api: PagedApi) -> None:
    """Critère 4 : limite 2, serveur de 5 pages : erreur avec le nombre de pages lues."""
    with pytest.raises(RestError) as refused:
        _rest(api, "/cinq", {**PAGE, "max_pages": 2})
    assert (refused.value.code, refused.value.detail) == (
        "import_api_too_many_pages",
        {"pages": 2, "limit": 2},
    )
    assert len(api.received) == 2


@pytest.mark.parametrize(
    ("path", "cause", "args"),
    [
        ("/panne", "import_rest_status", {"http_status": 500}),
        ("/pas-json", "import_rest_not_json", {"excerpt": "<html>maintenance</html>"}),
        ("/lente", "import_rest_timeout", {"timeout_ms": 300}),
        # L'erreur d'appel porte son propre `cause` (motif réseau) : il reste à côté du
        # code de la page, sans collision (avant : TypeError, donc une erreur 500).
        ("/coupure", "import_rest_unreachable", {"host": "127.0.0.1"}),
    ],
)
def test_page_en_erreur_au_milieu(
    api: PagedApi, path: str, cause: str, args: dict[str, Any]
) -> None:
    """Critère 5 : le numéro de la page et la cause (l'erreur de l'appel et ses détails)."""
    with pytest.raises(RestError) as refused:
        _rest(api, path, PAGE, request={"options": {"timeout_ms": 300}})
    assert refused.value.code == "import_api_page_failed"
    assert (refused.value.detail["page"], refused.value.detail["page_error"]) == (2, cause)
    assert {k: refused.value.detail[k] for k in args} == args
    if cause == "import_rest_unreachable":
        assert isinstance(refused.value.detail["cause"], str) and refused.value.detail["cause"]


def test_page_suivante_vers_un_autre_hote_refusee(apis: tuple[PagedApi, PagedApi]) -> None:
    """Critère 6 : `rel="next"` vers un autre hôte (ici un autre port) : refusé, et le
    serveur de cet hôte ne reçoit aucune requête."""
    api, other = apis
    with pytest.raises(RestError) as refused:
        _rest(api, "/lien-ailleurs", LINK)
    assert refused.value.code == "import_api_next_foreign"
    assert refused.value.detail["page"] == 1
    assert refused.value.detail["port"] == int(other.url.rsplit(":", 1)[1])
    assert other.received == []
    assert len(api.received) == 1


def test_autre_schema_refuse(api: PagedApi, monkeypatch: pytest.MonkeyPatch) -> None:
    """`https` vers `http` (ou l'inverse) : refusé de même."""
    monkeypatch.setattr(
        api_pages, "next_link", lambda _values, base: base.replace("http://", "https://")
    )
    with pytest.raises(RestError) as refused:
        _rest(api, "/lien", LINK)
    assert (refused.value.code, refused.value.detail["scheme"]) == (
        "import_api_next_foreign",
        "https",
    )


# --- Le port par défaut écrit dans le lien suivant (ticket D20b) ------------------------------


@pytest.mark.parametrize(
    ("url", "base"),
    [
        ("https://api.example.com:443/v1/livres?page=2", "https://api.example.com/v1"),
        ("https://api.example.com/v1/livres?page=2", "https://api.example.com:443/v1"),
        ("http://api.example.com:80/v1/livres?page=2", "http://api.example.com/v1"),
        ("http://api.example.com/v1/livres?page=2", "http://api.example.com:80/v1"),
        ("HTTPS://api.example.com:443/v1/livres", "https://api.example.com/v1"),
    ],
)
def test_port_par_defaut_ecrit_meme_origine(url: str, base: str) -> None:
    assert inside(url, base)
    assert http_destination(url) == http_destination(base)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com:8443/v1/livres",  # autre port
        "https://api.example.com:80/v1/livres",  # port de `http` face à une base `https`
        "http://api.example.com:443/v1/livres",  # autre schéma, même avec le port 443
        "http://api.example.com/v1/livres",  # autre schéma
        "https://autre.example.com:443/v1/livres",  # autre hôte
        "https://api.example.com:443/v2/livres",  # hors du chemin de base
        "https://api.example.com:abc/v1/livres",  # port illisible
        "https://api.example.com:99999/v1/livres",  # port hors bornes
        "https://api.example.com:-1/v1/livres",
    ],
)
def test_port_par_defaut_ne_couvre_pas_une_autre_origine(url: str) -> None:
    assert not inside(url, "https://api.example.com/v1")


def _link_pages(sent: list[str], link_of: Callable[[int], str | None]) -> Any:
    """Une API jouée ici (aucun appel réseau) : trois pages de deux éléments ; le lien
    `rel="next"` de la page `n` est `link_of(n)`."""

    def run(model: HttpRequestModel) -> ExecuteResult:
        sent.append(model.url)
        page = int(parse_qs(urlsplit(model.url).query).get("page", ["1"])[0])
        headers = [("Content-Type", "application/json")]
        following = link_of(page)
        if following is not None:
            headers.append(("Link", f'<{following}>; rel="next"'))
        body = json.dumps(ITEMS[(page - 1) * 2 : page * 2]).encode()
        response = HttpResponse(status=200, reason="", headers=headers, body=body, url=model.url)
        return ExecuteResult(response=response, attempts=1, issues=[], access_token=None)

    request = parse_request({"path": "/livres"})
    setting = parse_pagination(LINK, "rest")
    return fetch_pages(request, AUTH, setting, base="https://api.example.com/v1", run=run)


def test_pages_suivies_quand_le_lien_ecrit_le_port_par_defaut() -> None:
    """Une API qui écrit `:443` dans son lien `rel="next"` : toutes ses pages sont lues."""
    sent: list[str] = []
    collected = _link_pages(
        sent,
        lambda page: f"https://api.example.com:443/v1/livres?page={page + 1}" if page < 3 else None,
    )
    assert collected.response.data == ITEMS
    assert sent == [
        "https://api.example.com/v1/livres",
        "https://api.example.com:443/v1/livres?page=2",
        "https://api.example.com:443/v1/livres?page=3",
    ]


@pytest.mark.parametrize("port", ["abc", "99999", "8443"])
def test_lien_suivant_au_port_illisible_ou_autre_refus_nomme(port: str) -> None:
    """Un port illisible, hors bornes ou autre dans le lien suivant : le refus nommé, sans
    exception, et aucune deuxième requête."""
    sent: list[str] = []
    with pytest.raises(RestError) as refused:
        _link_pages(sent, lambda _page: f"https://api.example.com:{port}/v1/livres?page=2")
    assert refused.value.code == "import_api_next_foreign"
    assert sent == ["https://api.example.com/v1/livres"]


# --- Une page suivante ne sort jamais de l'adresse de base (ticket 06e4a2f2, critère 4) ---------


def test_page_suivante_sous_l_adresse_de_base_suivie(api: PagedApi) -> None:
    """Une connexion dont l'adresse de base a un chemin (`<serveur>/v1`) : les pages
    suivantes sous ce chemin (adresse absolue, puis référence relative) sont suivies, avec
    le secret à chaque page."""
    collected = _rest(api, "/lien", LINK, base=f"{api.url}/v1")
    assert collected.response.data == ITEMS
    assert api.paths() == ["/v1/lien", "/v1/lien?page=2", "/v1/lien?page=3"]
    assert all(r["headers"]["Authorization"] == f"Bearer {TOKEN}" for r in api.received)


@pytest.mark.parametrize(
    "path",
    [
        # Même hôte, même port : hors du chemin de base `/v1`.
        "/lien-sortie",
        # `..` encodé (`%2e%2e`) : le serveur remonterait au-dessus de `/v1`.
        "/lien-points",
    ],
)
def test_page_suivante_hors_du_chemin_de_base_refusee(api: PagedApi, path: str) -> None:
    """Critère 4 : un lien `rel="next"` envoyé par l'API qui sort du chemin de base de la
    connexion est refusé avant tout appel ; seule la première page est partie."""
    with pytest.raises(RestError) as refused:
        _rest(api, path, LINK, base=f"{api.url}/v1")
    assert (refused.value.code, refused.value.detail["page"]) == ("import_api_next_foreign", 1)
    assert api.paths() == [f"/v1{path}"]


@pytest.mark.parametrize(
    "target",
    [
        "http://localhost:{port}/v1/lien?page=2",  # autre hôte
        "{other}/v1/lien?page=2",  # autre port
        "https://127.0.0.1:{port}/v1/lien?page=2",  # autre schéma
        "{url}/v2/lien?page=2",  # hors du chemin de base
        "{url}/v1-admin/lien?page=2",  # préfixe du chemin de base, pas en dessous
        "{url}/v1/../admin",
        "{url}/v1/%2e%2e/admin",
        "{url}/v1/%2E%2E%2Fadmin",
        "{url}/v1/%252e%252e/admin",  # encodé deux fois
        "{url}/v1/.%2e/admin",
        "http://intrus@127.0.0.1:{port}/v1/lien?page=2",  # identifiant dans l'adresse
        "http://192.0.2.10/v1/lien?page=2",
    ],
)
def test_page_suivante_hors_de_l_adresse_de_base_ne_recoit_jamais_le_secret(
    apis: tuple[PagedApi, PagedApi], monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    """Critère 4 : quelle que soit la façon dont l'adresse suivante sort de l'adresse de
    base de la connexion (hôte, port, schéma, chemin, `..` même encodé, identifiant), elle
    est refusée avant tout appel : ni l'autre serveur ni une autre adresse du même serveur
    ne reçoivent le secret."""
    api, other = apis
    port = int(api.url.rsplit(":", 1)[1])
    shown = target.format(url=api.url, other=other.url, port=port)
    monkeypatch.setattr(api_pages, "next_link", lambda _values, _base: shown)
    with pytest.raises(RestError) as refused:
        _rest(api, "/lien", LINK, base=f"{api.url}/v1")
    assert (refused.value.code, refused.value.detail["page"]) == ("import_api_next_foreign", 1)
    assert api.paths() == ["/v1/lien"]
    assert other.received == []


def test_curseur_qui_revient_a_la_meme_valeur(api: PagedApi) -> None:
    """Critère 7 : le même curseur deux fois de suite : arrêt en erreur (boucle)."""
    with pytest.raises(RestError) as refused:
        _rest(api, "/curseur-boucle", CURSOR)
    assert (refused.value.code, refused.value.detail) == (
        "import_api_pagination_loop",
        {"page": 2, "value": "c2"},
    )
    assert len(api.received) == 2


@pytest.mark.parametrize(
    ("path", "setting", "code", "detail"),
    [
        ("/pas-un-tableau", {**CURSOR}, "import_api_items_not_list", {"kind": "object"}),
        ("/curseur", {**CURSOR, "items": "resultats"}, "import_api_items_missing", {}),
        ("/pages-enveloppe", PAGE, "import_api_items_not_list", {"path": "$"}),
        # Sans pagination (décision du 3 décembre) : la même erreur.
        ("/trois", {**NONE_ITEMS, "items": "resultats"}, "import_api_items_missing", {}),
        (
            "/trois",
            {**NONE_ITEMS, "items": "total"},
            "import_api_items_not_list",
            {"kind": "number"},
        ),
        ("/pas-un-tableau", NONE_ITEMS, "import_api_items_not_list", {"path": "items"}),
    ],
)
def test_chemin_des_elements_absent_ou_pas_un_tableau(
    api: PagedApi, path: str, setting: dict[str, Any], code: str, detail: dict[str, Any]
) -> None:
    """Critère 8 : erreur claire, dès la première page (donc aussi à Tester), avec ou sans
    pagination."""
    for only_first in (True, False):
        with pytest.raises(RestError) as refused:
            _rest(api, path, setting, only_first=only_first)
        assert refused.value.code == code
        assert refused.value.detail["page"] == 1
        assert {k: refused.value.detail[k] for k in detail} == detail


def test_relay_sans_variable_declaree_ni_page_info(api: PagedApi) -> None:
    request = parse_graphql_request(
        {"path": "/graphql", "query": "query { pays { nodes { code } } }"}
    )
    with pytest.raises(RestError) as refused:
        fetch_pages(request, AUTH, parse_pagination(RELAY, "graphql"), base=api.url)
    assert (refused.value.code, refused.value.detail) == (
        "import_api_relay_variable",
        {"variable": "after"},
    )
    assert api.received == []  # refusé avant tout appel
    with pytest.raises(RestError) as missing:
        _relay(api, {**RELAY, "page_info": "pays.infos"})
    assert (missing.value.code, missing.value.detail["path"]) == (
        "import_api_page_info_missing",
        "pays.infos",
    )


def test_limite_de_taille_totale(api: PagedApi, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_pages, "MAX_TOTAL_BYTES", 150)
    with pytest.raises(RestError) as refused:
        _rest(api, "/pages", PAGE)
    assert (refused.value.code, refused.value.detail) == (
        "import_api_total_too_large",
        {"limit": 150, "pages": 3},
    )


def test_secret_masque_dans_l_adresse_suivante(
    api: PagedApi, capfd: pytest.CaptureFixture[str]
) -> None:
    """Critère 10 : une adresse `next` qui contient le jeton n'est montrée que masquée ;
    elle est suivie telle quelle (même hôte)."""
    first = _rest(api, "/lien-jeton", LINK, only_first=True)
    assert first.next == f"{api.url}/lien-jeton?page=2&access_token=***"
    collected = _rest(api, "/lien-jeton", LINK)
    assert collected.response.data == ITEMS
    assert f"access_token={TOKEN}" in api.received[-1]["path"]
    assert TOKEN not in collected.response.content
    logs = capfd.readouterr()
    assert "import_rest_call" in logs.out + logs.err
    assert TOKEN not in logs.out + logs.err


# --- Par l'API : Tester, essai, import ------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path, api: PagedApi) -> ApiSpace:
    """L'espace, son référentiel « pays » et sa connexion d'API `api-pays` vers le serveur
    local paginé, en jeton (Bearer)."""
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(
        api_space,
        {
            model_path("pays"): dump_model(MODEL),
            values_path("pays"): dump_values(MODEL, [{"code": "DE", "nom": "Allemagne"}]),
        },
    )
    await add_api_connection(app, api_space.space_id, base_url=api.url, value=TOKEN)
    return api_space


def _ref(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/referentiels/pays/imports/api{rest}"


async def _declare(
    space: ApiSpace,
    request: dict[str, Any],
    pagination: dict[str, Any] | None,
    template: str = PAYS_TEMPLATE,
    fmt: str = "rest",
    connection: str = API,
) -> None:
    """Un import par API, sans contrat (facultatif), sur la connexion d'API `connection` de
    l'espace, avec son réglage de pagination."""
    created = await space.client.post(
        f"{space.base}/referentiels/pays/imports",
        json={"label": "Depuis l'API", "slug": "api", "format": fmt},
    )
    assert created.status_code == 201, created.text
    saved = await space.client.put(
        _ref(space, f"/{fmt}"),
        json={"request": request, "connection": connection, "pagination": pagination},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["pagination"] == pagination_document(parse_pagination(pagination, fmt))
    assert (saved.json()["connection"], saved.json()["connection_missing"]) == (connection, False)
    written = await space.client.put(_ref(space, "/template"), json={"template": template})
    assert written.status_code == 200, written.text


async def _values(space: ApiSpace) -> set[str]:
    listed = await space.client.get(f"{space.base}/referentiels/pays/valeurs")
    return {v["code"] for v in listed.json()["values"]}


async def _journal_count(app: FastAPI) -> int:
    async with app.state.pool.acquire() as conn:
        count: int = await conn.fetchval(
            "SELECT count(*) FROM audit_log WHERE object_type = 'referentiel_import'"
        )
    return count


async def test_numero_de_page_tester_essai_import_par_l_api(
    app: FastAPI, space: ApiSpace, api: PagedApi
) -> None:
    """Critères 1 et 3 : Tester lit la première page et dit la suivante ; l'essai voit
    6 éléments ; l'import les écrit avec le template inchangé et le journal note 4 pages."""
    await _declare(space, {"path": "/pages"}, PAGE)
    tested = await space.client.post(_ref(space, "/rest/tester"))
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert (result["count"], result["pagination"], result["next"]) == (2, "page", "2")
    assert json.loads(result["content"]) == ITEMS[:2]
    assert len(api.received) == 1
    trial = await space.client.post(_ref(space, "/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    assert (trial.json()["lines"], trial.json()["new"], trial.json()["errors"]) == (6, 6, 0)
    done = await space.client.post(_ref(space, "/import"))
    assert done.status_code == 200, done.text
    assert done.json()["new"] == 6
    assert await _values(space) == {"DE", *(i["code"] for i in ITEMS)}
    run = await space.client.get(_ref(space, f"/executions/{done.json()['run_id']}"))
    assert run.json()["pages"] == 4
    declaration = await _draft(app, "referentiels/pays/imports/api.yaml")
    assert "pagination:" in declaration and "per_page" in declaration


async def test_une_seule_page_et_reglage_affiche(space: ApiSpace, api: PagedApi) -> None:
    """Critère 3 : « une seule page » (`next` nul) ; le réglage affiché, non enregistré,
    s'applique à Tester ; sans pagination, `next` est nul aussi."""
    await _declare(space, {"path": "/pages"}, None)
    plain = (await space.client.post(_ref(space, "/rest/tester"))).json()
    assert (plain["pagination"], plain["next"], plain["count"]) == ("none", None, 2)
    shown = {
        "request": {"path": "/pages"},
        "connection": API,
        "pagination": {**PAGE, "size": 10},
    }
    single = (await space.client.post(_ref(space, "/rest/tester"), json=shown)).json()
    assert (single["pagination"], single["next"], single["count"]) == ("page", None, 6)
    bad = {**shown, "pagination": {"mode": "page"}}
    refused = await space.client.post(_ref(space, "/rest/tester"), json=bad)
    assert (refused.status_code, refused.json()["error"]) == (400, "import_api_pagination_invalid")
    assert refused.json()["error_args"]["field"] == "pagination.param"
    saved = await space.client.put(_ref(space, "/rest"), json=bad)
    assert (saved.status_code, saved.json()["error"]) == (400, "import_api_pagination_invalid")


@pytest.mark.parametrize(
    ("path", "setting", "tested"),
    [
        ("/offset", OFFSET, 2),
        ("/lien", LINK, 2),
        # Le curseur est dans la réponse et le tableau dans `items` : la réponse est un
        # objet, mais le chemin des éléments désigne les enregistrements (décision du
        # 3 décembre) ; Tester en voit 2 (sa page), l'essai 6.
        ("/curseur", CURSOR, 2),
    ],
)
async def test_autres_modes_essai_et_import_par_l_api(
    space: ApiSpace,
    api: PagedApi,
    path: str,
    setting: dict[str, Any],
    tested: int,
) -> None:
    """Critère 2 (REST) par l'API : l'essai et l'import lisent toutes les pages, et voient
    **6 enregistrements** (pas un seul objet) ; l'import en écrit 6 avec le template
    inchangé."""
    await _declare(space, {"path": path}, setting)
    test = await space.client.post(_ref(space, "/rest/tester"))
    assert test.status_code == 200, test.text
    assert test.json()["count"] == tested
    # Critère 3 : l'aperçu de la réponse de Tester, un enregistrement par élément.
    assert await _preview_count(space, test.json()["content"]) == tested
    trial = await space.client.post(_ref(space, "/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    assert (trial.json()["lines"], trial.json()["new"], trial.json()["errors"]) == (6, 6, 0)
    done = await space.client.post(_ref(space, "/import"))
    assert done.status_code == 200, done.text
    assert done.json()["new"] == 6
    assert await _values(space) == {"DE", *(i["code"] for i in ITEMS)}


async def test_relay_par_l_api(space: ApiSpace, api: PagedApi) -> None:
    """Critères 2 et 3 (GraphQL) par l'API : Tester dit le curseur suivant et voit les 2
    nœuds de la première page ; l'essai et l'import lisent les 3 pages, **6
    enregistrements**, écrits avec le template inchangé."""
    await _declare(
        space, {"path": "/graphql", "query": RELAY_QUERY}, RELAY, PAYS_TEMPLATE, "graphql"
    )
    tested = (await space.client.post(_ref(space, "/graphql/tester"))).json()
    assert (tested["pagination"], tested["next"], tested["count"]) == ("relay", "c2", 2)
    assert json.loads(tested["content"]) == ITEMS[:2]
    trial = await space.client.post(_ref(space, "/essai"), json={"template": PAYS_TEMPLATE})
    assert (trial.json()["lines"], trial.json()["new"], trial.json()["errors"]) == (6, 6, 0)
    done = await space.client.post(_ref(space, "/import"))
    assert done.status_code == 200, done.text
    assert done.json()["new"] == 6
    assert await _values(space) == {"DE", *(i["code"] for i in ITEMS)}


async def _preview_count(space: ApiSpace, content: str) -> int:
    """L'aperçu d'une réponse de Tester, comme l'écran le demande (fichier d'exemple en
    attente) : le nombre d'enregistrements lus."""
    example = base64.b64encode(content.encode("utf-8")).decode("ascii")
    shown = await space.client.post(_ref(space, "/apercu"), json={"example": example})
    assert shown.status_code == 200, shown.text
    count: int = shown.json()["count"]
    return count


async def test_aucune_pagination_avec_chemin_rest_par_l_api(
    app: FastAPI, space: ApiSpace, api: PagedApi
) -> None:
    """Critère 10 (REST) : `{"items": [3 éléments]}` et le chemin `items` sans pagination :
    3 enregistrements à Tester (et dans l'aperçu), à l'essai et à l'import."""
    await _declare(space, {"path": "/trois"}, NONE_ITEMS)
    tested = await space.client.post(_ref(space, "/rest/tester"))
    assert tested.status_code == 200, tested.text
    result = tested.json()
    assert (result["count"], result["pagination"], result["next"]) == (3, "none", None)
    assert json.loads(result["content"]) == ITEMS[:3]
    assert await _preview_count(space, result["content"]) == 3
    trial = await space.client.post(_ref(space, "/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.status_code == 200, trial.text
    assert (trial.json()["lines"], trial.json()["new"], trial.json()["errors"]) == (3, 3, 0)
    done = await space.client.post(_ref(space, "/import"))
    assert done.status_code == 200, done.text
    assert done.json()["new"] == 3
    assert await _values(space) == {"DE", "P1", "P2", "P3"}
    assert len(api.received) == 3  # un appel par geste, sans pagination
    run = await space.client.get(_ref(space, f"/executions/{done.json()['run_id']}"))
    assert run.json()["pages"] is None
    declaration = await _draft(app, "referentiels/pays/imports/api.yaml")
    assert "mode: none" in declaration and "items: items" in declaration


async def test_aucune_pagination_avec_chemin_graphql_par_l_api(
    space: ApiSpace, api: PagedApi
) -> None:
    """Critère 10 (GraphQL) : `data.pays.nodes` (3 éléments) et le chemin `pays.nodes` :
    3 enregistrements à Tester, à l'essai et à l'import. Sans chemin, la règle « un seul
    champ racine → sa valeur » reste : un seul enregistrement (l'objet `pays`)."""
    request = {"path": "/graphql-trois", "query": PAYS_QUERY}
    await _declare(space, request, None, PAYS_TEMPLATE, "graphql")
    plain = (await space.client.post(_ref(space, "/graphql/tester"))).json()
    assert plain["count"] == 1
    shown = {"request": request, "connection": API, "pagination": NONE_NODES}
    tested = await space.client.post(_ref(space, "/graphql/tester"), json=shown)
    assert tested.status_code == 200, tested.text
    assert (tested.json()["count"], tested.json()["pagination"]) == (3, "none")
    assert await _preview_count(space, tested.json()["content"]) == 3
    # L'essai et l'import avec le réglage affiché, puis enregistré.
    trial = await space.client.post(
        _ref(space, "/essai"), json={"template": PAYS_TEMPLATE, "rest": shown}
    )
    assert (trial.json()["lines"], trial.json()["new"], trial.json()["errors"]) == (3, 3, 0)
    saved = await space.client.put(_ref(space, "/graphql"), json=shown)
    assert saved.status_code == 200, saved.text
    assert saved.json()["pagination"] == NONE_NODES
    done = await space.client.post(_ref(space, "/import"))
    assert done.status_code == 200, done.text
    assert done.json()["new"] == 3
    assert await _values(space) == {"DE", "P1", "P2", "P3"}


@pytest.mark.parametrize(
    ("path", "setting", "code", "args"),
    [
        ("/cinq", {**PAGE, "max_pages": 2}, "import_api_too_many_pages", {"pages": 2}),
        ("/panne", PAGE, "import_api_page_failed", {"page": 2, "page_error": "import_rest_status"}),
        (
            "/coupure",
            PAGE,
            "import_api_page_failed",
            {"page": 2, "page_error": "import_rest_unreachable"},
        ),
        ("/curseur-boucle", CURSOR, "import_api_pagination_loop", {"page": 2, "value": "c2"}),
        ("/lien-ailleurs", LINK, "import_api_next_foreign", {"page": 1}),
    ],
)
async def test_erreur_rien_n_est_importe(
    app: FastAPI,
    space: ApiSpace,
    apis: tuple[PagedApi, PagedApi],
    path: str,
    setting: dict[str, Any],
    code: str,
    args: dict[str, Any],
) -> None:
    """Critères 4 à 7 par l'API : erreur nommée à l'essai et à l'import, rien n'est
    importé ni journalisé ; l'autre hôte ne reçoit rien."""
    other = apis[1]
    await _declare(space, {"path": path}, setting)
    for answer in (
        await space.client.post(_ref(space, "/essai"), json={"template": PAYS_TEMPLATE}),
        await space.client.post(_ref(space, "/import")),
    ):
        assert answer.status_code in (422, 502), answer.text
        assert answer.json()["error"] == code
        assert {k: answer.json()["error_args"][k] for k in args} == args
    assert await _values(space) == {"DE"}
    assert await _journal_count(app) == 0
    assert other.received == []


@pytest.mark.parametrize("setting", [CURSOR, NONE_ITEMS])
async def test_chemin_des_elements_a_tester_et_a_l_essai(
    app: FastAPI, space: ApiSpace, api: PagedApi, setting: dict[str, Any]
) -> None:
    """Critère 8 par l'API, avec ou sans pagination : erreur claire à Tester, à l'essai et
    à l'import ; rien n'est importé ni journalisé."""
    await _declare(space, {"path": "/pas-un-tableau"}, setting)
    for answer in (
        await space.client.post(_ref(space, "/rest/tester")),
        await space.client.post(_ref(space, "/essai"), json={"template": PAYS_TEMPLATE}),
        await space.client.post(_ref(space, "/import")),
    ):
        assert answer.status_code == 422, answer.text
        assert answer.json() == {
            "error": "import_api_items_not_list",
            "error_args": {"path": "items", "page": 1, "kind": "object"},
        }
    assert await _values(space) == {"DE"}
    assert await _journal_count(app) == 0


async def test_chemin_des_elements_absent_graphql_sans_pagination(
    space: ApiSpace, api: PagedApi
) -> None:
    """Critère 8 (GraphQL, sans pagination) : chemin absent de `data`, ou qui désigne un
    objet : erreur claire à Tester et à l'essai."""
    request = {"path": "/graphql-trois", "query": PAYS_QUERY}
    await _declare(space, request, None, PAYS_TEMPLATE, "graphql")
    for items, code, extra in (
        ("pays.noeuds", "import_api_items_missing", {}),
        ("pays", "import_api_items_not_list", {"kind": "object"}),
    ):
        shown = {
            "request": request,
            "connection": API,
            "pagination": {"mode": "none", "items": items},
        }
        trial = {"template": PAYS_TEMPLATE, "rest": shown}
        for answer in (
            await space.client.post(_ref(space, "/graphql/tester"), json=shown),
            await space.client.post(_ref(space, "/essai"), json=trial),
        ):
            assert answer.status_code == 422, answer.text
            assert answer.json() == {
                "error": code,
                "error_args": {"path": items, "page": 1, **extra},
            }


async def test_secret_nulle_part_en_clair(
    app: FastAPI, space: ApiSpace, api: PagedApi, capfd: pytest.CaptureFixture[str]
) -> None:
    """Critère 10 : le serveur renvoie un `next` qui contient le jeton ; ni Tester, ni
    l'essai, ni l'import, ni la déclaration, ni le journal, ni les logs ne le montrent."""
    await _declare(space, {"path": "/lien-jeton"}, LINK)
    tested = await space.client.post(_ref(space, "/rest/tester"))
    assert tested.json()["next"] == f"{api.url}/lien-jeton?page=2&access_token=***"
    trial = await space.client.post(_ref(space, "/essai"), json={"template": PAYS_TEMPLATE})
    assert trial.json()["new"] == 6
    done = await space.client.post(_ref(space, "/import"))
    assert done.status_code == 200, done.text
    run = await space.client.get(_ref(space, f"/executions/{done.json()['run_id']}"))
    assert run.json()["pages"] == 3
    detail = await space.client.get(_ref(space))
    for answer in (tested, trial, done, run, detail):
        assert TOKEN not in answer.text
    stored = await _everything_stored(app)
    assert "referentiel_import" in stored and TOKEN not in stored
    logs = capfd.readouterr()
    assert TOKEN not in logs.out + logs.err


async def test_page_suivante_hors_de_la_connexion_par_l_api(
    app: FastAPI, space: ApiSpace, apis: tuple[PagedApi, PagedApi]
) -> None:
    """Critère 4 par l'API : une connexion d'adresse de base `<serveur>/v1`. L'import dont
    les pages suivantes restent sous `/v1` lit ses 3 pages, le secret à chacune ; celui
    dont l'API annonce une page suivante hors de `/v1` (même hôte, même port), ou `..`
    encodé, est refusé à Tester, à l'essai et à l'import : rien n'est importé ni
    journalisé, et l'adresse hors de la base ne reçoit jamais rien."""
    api, other = apis
    await add_api_connection(
        app, space.space_id, slug="api-v1", base_url=f"{api.url}/v1", value=TOKEN
    )
    await _declare(space, {"path": "/lien"}, LINK, connection="api-v1")
    done = await space.client.post(_ref(space, "/import"))
    assert (done.status_code, done.json()["new"]) == (200, 6)
    assert api.paths() == ["/v1/lien", "/v1/lien?page=2", "/v1/lien?page=3"]
    assert all(r["headers"]["Authorization"] == f"Bearer {TOKEN}" for r in api.received)

    for path in ("/lien-sortie", "/lien-points"):
        api.received.clear()
        shown = {"request": {"path": path}, "connection": "api-v1", "pagination": LINK}
        for answer in (
            await space.client.post(_ref(space, "/rest/tester"), json=shown),
            await space.client.post(
                _ref(space, "/essai"), json={"template": PAYS_TEMPLATE, "rest": shown}
            ),
            await space.client.post(_ref(space, "/import"), data={"rest": json.dumps(shown)}),
        ):
            assert answer.status_code == 502, answer.text
            assert (answer.json()["error"], answer.json()["error_args"]["page"]) == (
                "import_api_next_foreign",
                1,
            )
        # Seule la première page, sous la base, est partie (une fois par geste).
        assert api.paths() == [f"/v1{path}"] * 3
    assert other.received == []
    assert await _journal_count(app) == 1
