"""L'envoi gardé des imports par API (ticket docflow 5172f09c) : une adresse saisie par une
personne et appelée par le serveur ne mène ni à la boucle locale, ni à un réseau privé, ni
aux métadonnées d'un hébergeur ; la réponse est bornée pendant la lecture ; un délai total
borne l'appel ; aucun mandataire de l'environnement.

Aucun appel réseau réel. La résolution de noms est remplacée (`Net.table`) ; les tests
passent par le **vrai** transport gardé (`api_send.transport_factory` n'est pas remplacé),
et l'ouverture d'une connexion est remplacée elle aussi : chaque tentative est notée
(`Net.connects`), et seule l'adresse « publique » `PUBLIC` aboutit — à un faux serveur sur
la boucle locale, qui joue l'API publique.

Depuis le ticket 06e4a2f2, l'adresse appelée est l'adresse de base de la connexion d'API de
l'espace suivie du chemin de l'import (`api_pages.bind`) : la garde s'applique à cette
adresse, à l'adresse du jeton OAuth2 de la connexion, au test de la connexion à sa création,
et à chaque page. Le secret ne part jamais hors de l'adresse de base : ni redirection
suivie, ni page suivante sur un autre hôte.
"""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpcore2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from urban_http import AuthSpec

from ossie_studio.companions import mcp_net
from ossie_studio.crypto import SecretValue
from ossie_studio.imports import api_send, internal_hosts, rest
from ossie_studio.imports.api_auth import AuthSettings, parse_auth
from ossie_studio.imports.api_pages import bind, fetch_pages
from ossie_studio.imports.api_target import check_base_url
from ossie_studio.imports.graphql_api import call as graphql_call
from ossie_studio.imports.graphql_request import GraphQLRequest, parse_graphql_request
from ossie_studio.imports.pagination import parse_pagination
from ossie_studio.imports.rest import RestError, auth_for, call
from ossie_studio.imports.rest_request import RestRequest, RestRequestError, parse_request
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import model_path, values_path
from ossie_studio.referentiels.values import dump_values
from tests.conftest import bootstrap_admin, create_plain_user, login
from tests.space_connection_helpers import add_api_connection
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_import_rest import CARTO_TYPE, MODEL, PAYS_TEMPLATE, _carto, _publish, _ref

PUBLIC = "93.184.216.34"
TOKEN = "jeton-ultra-secret-4242"
CLIENT = "client-meteo:secret-du-client-99"
ACCESS_TOKEN = "jeton-obtenu-7788"
PAYS = [{"code": "FR", "nom": "France"}, {"code": "BE", "nom": "Belgique"}]
FORBIDDEN = "import_api_address_forbidden"
FLOW_CHUNKS = 500


# --- Le faux réseau ------------------------------------------------------------------------


@dataclass
class Net:
    """La résolution de noms et l'ouverture des connexions, remplacées."""

    # Nom → réponses successives de la résolution (la dernière se répète) ; une réponse
    # vide : nom inconnu.
    table: dict[str, list[list[str]]] = field(default_factory=dict)
    # Les noms demandés à la résolution, dans l'ordre.
    asked: list[str] = field(default_factory=list)
    # Les connexions tentées : (adresse, port).
    connects: list[tuple[str, int]] = field(default_factory=list)
    # Les adresses servies par le faux serveur du test ; les autres : réseau coupé.
    routed: set[str] = field(default_factory=lambda: {PUBLIC})


def _infos(addresses: list[str], port: int) -> list[Any]:
    return [
        (socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
        for a in addresses
    ]


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> Net:
    """Remplace la résolution de noms, pour toute boucle (l'appel crée la sienne dans son
    fil). Une écriture numérique (`0x7f000001`) est lue par la bibliothèque C, sans réseau
    (`AI_NUMERICHOST`) ; un nom absent de la table suit la résolution d'origine (la base
    de données des tests de routes)."""
    # Ce faux réseau ne couvre que l'envoi gardé. Avec un autre exécutant par défaut
    # (urllib), les adresses de ces tests seraient réellement appelées : on s'arrête avant.
    assert rest.send.__kwdefaults__["run"] is api_send.execute
    net = Net(table={"localhost": [["127.0.0.1", "::1"]]})
    original = asyncio.BaseEventLoop.getaddrinfo

    async def getaddrinfo(
        loop: asyncio.BaseEventLoop, host: str, port: int, **kwargs: Any
    ) -> list[Any]:
        if host in net.table:
            net.asked.append(host)
            answers = net.table[host]
            addresses = answers.pop(0) if len(answers) > 1 else answers[0]
            if not addresses:
                raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
            return _infos(addresses, port)
        try:
            numeric = socket.getaddrinfo(
                host, port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST
            )
        except OSError:
            return await original(loop, host, port, **kwargs)
        net.asked.append(host)
        return list(numeric)

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)
    return net


@pytest.fixture
def net(dns: Net, monkeypatch: pytest.MonkeyPatch) -> Net:
    """`dns`, et l'ouverture des connexions du transport gardé : notée, et refusée sauf
    vers `PUBLIC`, servie par la boucle locale (le faux serveur du test, même port)."""
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    original = httpcore2.AnyIOBackend.connect_tcp

    async def connect_tcp(
        backend: httpcore2.AnyIOBackend, host: str, port: int, **kwargs: Any
    ) -> httpcore2.AsyncNetworkStream:
        dns.connects.append((host, port))
        if host not in dns.routed:
            raise httpcore2.ConnectError("réseau coupé dans les tests")
        return await original(backend, "127.0.0.1", port, **kwargs)

    monkeypatch.setattr(httpcore2.AnyIOBackend, "connect_tcp", connect_tcp)
    return dns


# --- Le faux serveur qui joue l'API publique -----------------------------------------------


@dataclass
class FakeApi:
    port: int
    received: list[dict[str, Any]] = field(default_factory=list)
    tokens: list[dict[str, Any]] = field(default_factory=list)
    # Statuts à rendre aux prochains appels de `/pays` (avant la réponse normale).
    statuses: list[int] = field(default_factory=list)
    # `/flot` : les morceaux écrits avant que le client raccroche, et la fin de l'écriture.
    streamed: int = 0
    stream_done: threading.Event = field(default_factory=threading.Event)

    def url(self, path: str, host: str = "api.exemple") -> str:
        return f"http://{host}:{self.port}{path}"


@pytest.fixture
def api() -> Iterator[FakeApi]:
    fake = FakeApi(0)
    stop = threading.Event()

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

        def _stream(self, chunk: bytes, pause: float, limit: int) -> None:
            """Un corps sans taille annoncée, écrit par morceaux jusqu'à ce que le client
            raccroche — `limit` morceaux au plus : même si la borne testée cédait, le
            test ne remplirait pas la mémoire de la machine."""
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            try:
                for _ in range(limit):
                    if stop.is_set():
                        return
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    fake.streamed += 1
                    if pause:
                        time.sleep(pause)
            except OSError:
                return
            finally:
                fake.stream_done.set()

        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode() if length else ""
            parts = urlsplit(self.path)
            query = dict(parse_qsl(parts.query))
            seen = {
                "method": self.command,
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
            if parts.path == "/oauth/token":
                fake.tokens.append(seen)
                self._send(200, {"access_token": ACCESS_TOKEN, "token_type": "Bearer"})
                return
            fake.received.append(seen)
            if parts.path == "/pays":
                if fake.statuses:
                    self._send(fake.statuses.pop(0), {"message": "refus"})
                else:
                    self._send(200, PAYS)
            elif parts.path == "/pages":
                page = int(query.get("page", "1"))
                host = self.headers.get("Host", "")
                extra = {"Link": f'<http://{host}/pages?page=2>; rel="next"'} if page == 1 else {}
                self._send(200, [PAYS[page - 1]], extra)
            elif parts.path == "/pages-ailleurs":
                # La page suivante annoncée sur un autre hôte, servi par le même serveur :
                # s'il recevait la requête, `received` le montrerait.
                link = f'<http://autre.exemple:{fake.port}/pays?page=2>; rel="next"'
                self._send(200, [PAYS[0]], {"Link": link})
            elif parts.path == "/graphql":
                self._send(200, {"data": {"pays": PAYS}})
            elif parts.path == "/redirection":
                self._send(302, b"", {"Location": "http://169.254.169.254/latest/meta-data/"})
            elif parts.path == "/gros":
                # 40 Mo annoncés : refusés à l'en-tête, sans lire le corps.
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(40 * 1024 * 1024))
                self.end_headers()
            elif parts.path == "/flot":
                # 32 Mo en morceaux de 64 Ko, sans taille annoncée.
                self._stream(b"0," * 32_768, 0, FLOW_CHUNKS)
            elif parts.path == "/goutte":
                # Un octet tous les 50 ms : chaque lecture aboutit, la réponse ne finit pas.
                self._stream(b" ", 0.05, 400)
            else:
                self._send(404, {})

        do_GET = _answer
        do_POST = _answer
        do_PUT = _answer

        def log_message(self, *_args: object) -> None:  # silence
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    fake.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        stop.set()
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def _no_cached_token() -> Iterator[None]:
    """Le cache des jetons OAuth2 vit avec le processus : vidé entre deux tests."""
    api_send._token_cache = api_send.TokenCache()
    yield
    api_send._token_cache = api_send.TokenCache()


def _refused(run: Callable[[], Any]) -> RestError:
    with pytest.raises(RestError) as refused:
        run()
    return refused.value


def _oauth(token_url: str) -> AuthSpec:
    return auth_for("api_oauth2_client", SecretValue(CLIENT), AuthSettings(token_url=token_url))


def _split(url: str) -> tuple[str, str]:
    """L'adresse de base d'une connexion (l'origine de `url`, vérifiée comme à son
    enregistrement) et le chemin de l'import (le reste)."""
    parts = urlsplit(url)
    return check_base_url(f"{parts.scheme}://{parts.netloc}"), parts.path


def _bound(url: str, **extra: Any) -> RestRequest:
    """La requête d'un import « API REST » qui part à `url` : chemin sous l'adresse de base
    de sa connexion, liée comme à l'appel."""
    base, path = _split(url)
    return bind(parse_request({"path": path, **extra}), base)


def _bound_graphql(url: str, query: str) -> GraphQLRequest:
    base, path = _split(url)
    return bind(parse_graphql_request({"path": path, "query": query}), base)


# --- Adresses refusées, sans connexion ------------------------------------------------------


def test_transport_de_production_par_defaut() -> None:
    """Sans remplacement par un test, l'envoi passe par le transport gardé des MCP
    supplémentaires ; hors d'un appel lancé par `admitting`, aucune adresse interne
    n'est admise (ticket 5172f09c)."""
    assert api_send.transport_factory is api_send._guarded_transport
    assert isinstance(api_send.transport_factory(), mcp_net.GuardedTransport)
    assert api_send._admitted.get() is None


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("http://127.0.0.1:8080/latest", "127.0.0.1"),
        ("http://localhost:8080/admin", "localhost"),
        ("http://[::1]:5432/", "::1"),
        ("http://10.0.0.1/", "10.0.0.1"),
        ("http://192.168.1.1/", "192.168.1.1"),
        ("http://172.16.0.9/", "172.16.0.9"),
        # Métadonnées des hébergeurs (lien local).
        ("http://169.254.169.254/latest/meta-data/iam/security-credentials/r", "169.254.169.254"),
        # Plage partagée (NAT d'opérateur).
        ("http://100.64.0.1/", "100.64.0.1"),
        ("http://[fd00:ec2::254]/", "fd00:ec2::254"),
        ("http://[fe80::1]/", "fe80::1"),
        # Écritures inhabituelles de 127.0.0.1.
        ("http://0x7f000001/", "0x7f000001"),
        ("http://2130706433/", "2130706433"),
        ("http://[::ffff:127.0.0.1]/", "::ffff:127.0.0.1"),
        ("http://[::ffff:10.0.0.1]/", "::ffff:10.0.0.1"),
        # Un nom public qui se résout vers une adresse interne.
        ("http://interne.exemple/", "interne.exemple"),
        ("https://interne.exemple/v1/pays", "interne.exemple"),
        ("http://metadonnees.exemple/latest", "metadonnees.exemple"),
        # Un nom qui mêle public et privé est refusé en entier.
        ("https://mixte.exemple/", "mixte.exemple"),
    ],
)
def test_adresse_non_publique_refusee_sans_connexion(net: Net, url: str, host: str) -> None:
    net.table.update(
        {
            "interne.exemple": [["10.0.0.7"]],
            "metadonnees.exemple": [["169.254.169.254"]],
            "mixte.exemple": [[PUBLIC, "192.168.0.10"]],
        }
    )
    refused = _refused(lambda: call(_bound(url), None))
    assert (refused.code, refused.status) == (FORBIDDEN, 422)
    # Le refus nomme l'hôte saisi, jamais l'adresse résolue.
    assert refused.detail == {"host": host}
    assert net.connects == []


def test_methode_et_en_tetes_libres_ne_passent_pas_la_garde(net: Net) -> None:
    """Le `PUT` qui obtient le jeton du service de métadonnées d'un hébergeur."""
    request = _bound(
        "http://169.254.169.254/latest/api/token",
        method="PUT",
        headers=[["X-aws-ec2-metadata-token-ttl-seconds", "21600"]],
    )
    assert _refused(lambda: call(request, None)).code == FORBIDDEN
    assert net.connects == []


def test_graphql_adresse_non_publique_refusee_sans_connexion(net: Net) -> None:
    request = _bound_graphql("http://10.0.0.1/graphql", "{ pays { nom } }")
    refused = _refused(lambda: graphql_call(request, None))
    assert (refused.code, refused.detail) == (FORBIDDEN, {"host": "10.0.0.1"})
    assert net.connects == []


class _Listener:
    """Un port ouvert sur la boucle locale : dit si une connexion y est arrivée."""

    def __init__(self) -> None:
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self._socket.settimeout(0.1)
        self.port: int = self._socket.getsockname()[1]

    def connected(self) -> bool:
        try:
            self._socket.accept()[0].close()
        except TimeoutError:
            return False
        return True

    def close(self) -> None:
        self._socket.close()


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1:{port}/",
        "http://localhost:{port}/",
        "http://0x7f000001:{port}/",
        "http://2130706433:{port}/",
        "http://[::ffff:127.0.0.1]:{port}/",
        "http://boucle.exemple:{port}/",
    ],
)
def test_aucune_connexion_n_arrive_sur_la_boucle_locale(dns: Net, target: str) -> None:
    """Sans remplacer l'ouverture des connexions : un service qui écoute vraiment sur la
    boucle locale ne reçoit rien."""
    dns.table["boucle.exemple"] = [["127.0.0.1"]]
    listener = _Listener()
    # Délai court : si la garde cédait, le port écouterait sans répondre.
    request = _bound(target.format(port=listener.port), options={"timeout_ms": 2000})
    try:
        assert _refused(lambda: call(request, None)).code == FORBIDDEN
        assert listener.connected() is False
    finally:
        listener.close()


def test_nom_qui_change_de_reponse_la_connexion_part_vers_l_adresse_verifiee(
    net: Net, api: FakeApi
) -> None:
    """Critère 4 : publique au contrôle, 127.0.0.1 ensuite. Le nom n'est résolu qu'une
    fois, par la garde, et la connexion part vers l'adresse qu'elle a vérifiée."""
    net.table["change.exemple"] = [[PUBLIC], ["127.0.0.1"]]
    request = _bound(api.url("/pays", "change.exemple"))
    assert call(request, None).status == 200
    assert net.asked == ["change.exemple"]
    assert net.connects == [(PUBLIC, api.port)]
    # Au second appel le nom répond 127.0.0.1 : refusé, toujours sans connexion.
    assert _refused(lambda: call(request, None)).code == FORBIDDEN
    assert net.connects == [(PUBLIC, api.port)]


# --- L'adresse du jeton OAuth2 --------------------------------------------------------------


@pytest.mark.parametrize(
    ("token_url", "host"),
    [
        ("http://169.254.169.254/oauth/token", "169.254.169.254"),
        ("http://127.0.0.1:9000/oauth/token", "127.0.0.1"),
        ("https://sso-interne.exemple/oauth/token", "sso-interne.exemple"),
    ],
)
def test_adresse_du_jeton_non_publique_refusee_le_secret_du_client_ne_part_pas(
    net: Net, api: FakeApi, token_url: str, host: str
) -> None:
    net.table.update({"api.exemple": [[PUBLIC]], "sso-interne.exemple": [["10.0.0.8"]]})
    refused = _refused(lambda: call(_bound(api.url("/pays")), _oauth(token_url)))
    assert (refused.code, refused.status, refused.detail) == (FORBIDDEN, 422, {"host": host})
    # Ni la demande de jeton, ni l'appel à l'API.
    assert net.connects == [] and api.tokens == [] and api.received == []


def test_oauth2_public_le_jeton_est_demande_puis_porte(net: Net, api: FakeApi) -> None:
    net.table.update({"api.exemple": [[PUBLIC]], "sso.exemple": [[PUBLIC]]})
    request = _bound(api.url("/pays"))
    auth = _oauth(api.url("/oauth/token", "sso.exemple"))
    assert call(request, auth).status == 200
    [asked] = api.tokens
    pair = base64.b64encode(CLIENT.encode()).decode()
    assert asked["headers"]["authorization"] == f"Basic {pair}"
    assert dict(parse_qsl(asked["body"])) == {"grant_type": "client_credentials"}
    assert api.received[-1]["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"
    # Second appel : le jeton vient du cache, sans nouvelle demande.
    assert call(request, auth).status == 200
    assert len(api.tokens) == 1


def test_oauth2_jeton_du_cache_refuse_redemande_une_fois(net: Net, api: FakeApi) -> None:
    """Un 401 avec un jeton pris dans le cache : jeté, redemandé, l'appel rejoué une fois."""
    net.table.update({"api.exemple": [[PUBLIC]]})
    request = _bound(api.url("/pays"))
    auth = _oauth(api.url("/oauth/token"))
    assert call(request, auth).status == 200
    api.statuses.append(401)
    assert call(request, auth).status == 200
    assert len(api.tokens) == 2
    assert [r["path"] for r in api.received] == ["/pays", "/pays", "/pays"]


def test_oauth2_identifiant_dans_le_corps_portee_et_audience(net: Net, api: FakeApi) -> None:
    net.table.update({"api.exemple": [[PUBLIC]]})
    settings = parse_auth(
        {
            "token_url": api.url("/oauth/token"),
            "client_auth": "body",
            "scope": "lecture",
            "audience": "https://api.exemple.fr",
        }
    )
    auth = auth_for("api_oauth2_client", SecretValue(CLIENT), settings)
    assert call(_bound(api.url("/pays")), auth).status == 200
    [asked] = api.tokens
    assert "authorization" not in asked["headers"]
    assert dict(parse_qsl(asked["body"])) == {
        "grant_type": "client_credentials",
        "scope": "lecture",
        "audience": "https://api.exemple.fr",
        "client_id": "client-meteo",
        "client_secret": "secret-du-client-99",
    }


# --- Une API publique continue de fonctionner ----------------------------------------------


def test_api_publique_appelee_par_son_nom_avec_le_secret(net: Net, api: FakeApi) -> None:
    net.table["api.exemple"] = [[PUBLIC]]
    request = _bound(api.url("/pays"), query=[["limit", "20"]], headers=[["X-Version", "2"]])
    answer = call(request, auth_for("api_token", SecretValue(TOKEN)))
    assert (answer.status, answer.reason, answer.data) == (200, "OK", PAYS)
    [seen] = api.received
    assert (seen["method"], seen["path"]) == ("GET", "/pays?limit=20")
    # Le nom reste celui de `Host` ; la connexion est partie vers l'adresse vérifiée.
    assert seen["headers"]["host"] == f"api.exemple:{api.port}"
    assert seen["headers"]["authorization"] == f"Bearer {TOKEN}"
    assert seen["headers"]["x-version"] == "2"
    assert seen["headers"]["accept-encoding"] == "identity"
    assert net.connects == [(PUBLIC, api.port)]


def test_corps_json_et_corps_texte_sans_type_declare(net: Net, api: FakeApi) -> None:
    net.table["api.exemple"] = [[PUBLIC]]
    call(_bound(api.url("/pays"), method="POST", body={"a": 1}), None)
    assert api.received[-1]["body"] == '{"a": 1}'
    assert api.received[-1]["headers"]["content-type"] == "application/json"
    call(_bound(api.url("/pays"), method="POST", body="a=1&b=2"), None)
    assert api.received[-1]["body"] == "a=1&b=2"
    # Le défaut qu'urllib posait : un import déjà réglé part comme avant.
    assert api.received[-1]["headers"]["content-type"] == "application/x-www-form-urlencoded"


def test_graphql_public(net: Net, api: FakeApi) -> None:
    net.table["api.exemple"] = [[PUBLIC]]
    request = _bound_graphql(api.url("/graphql"), "{ pays { code nom } }")
    answer = graphql_call(request, auth_for("api_token", SecretValue(TOKEN)))
    assert answer.data == PAYS
    assert api.received[-1]["headers"]["authorization"] == f"Bearer {TOKEN}"


def test_pagination_chaque_page_repasse_par_la_garde(net: Net, api: FakeApi) -> None:
    """La page 1 est lue ; à la page 2 le nom répond une adresse interne : refus nommé de
    la page, aucune connexion vers cette adresse, rien n'est rendu."""
    net.table["api.exemple"] = [[PUBLIC], ["10.0.0.7"]]
    request = parse_request({"path": "/pages"})
    pagination = parse_pagination({"mode": "link"}, "rest")
    refused = _refused(lambda: fetch_pages(request, None, pagination, base=api.url("")))
    assert (refused.code, refused.status) == ("import_api_page_failed", 422)
    assert refused.detail == {"page": 2, "page_error": FORBIDDEN, "host": "api.exemple"}
    assert net.connects == [(PUBLIC, api.port)]
    assert [r["path"] for r in api.received] == ["/pages"]


def test_pagination_publique_toutes_les_pages(net: Net, api: FakeApi) -> None:
    net.table["api.exemple"] = [[PUBLIC]]
    collected = fetch_pages(
        parse_request({"path": "/pages"}),
        auth_for("api_token", SecretValue(TOKEN)),
        parse_pagination({"mode": "link"}, "rest"),
        base=api.url(""),
    )
    assert (collected.pages, collected.response.data) == (2, PAYS)
    assert net.connects == [(PUBLIC, api.port), (PUBLIC, api.port)]
    assert [r["headers"]["authorization"] for r in api.received] == [f"Bearer {TOKEN}"] * 2


def test_page_suivante_sur_un_autre_hote_ne_recoit_jamais_le_secret(net: Net, api: FakeApi) -> None:
    """Critère 4 du ticket 06e4a2f2 : la page suivante annoncée sur un autre hôte (public,
    servi par le même faux serveur) sort de l'adresse de base de la connexion : refus nommé,
    aucune connexion vers lui, le secret n'est parti qu'à l'adresse de base."""
    net.table.update({"api.exemple": [[PUBLIC]], "autre.exemple": [[PUBLIC]]})
    refused = _refused(
        lambda: fetch_pages(
            parse_request({"path": "/pages-ailleurs"}),
            auth_for("api_token", SecretValue(TOKEN)),
            parse_pagination({"mode": "link"}, "rest"),
            base=api.url(""),
        )
    )
    assert (refused.code, refused.detail["host"]) == ("import_api_next_foreign", "autre.exemple")
    assert TOKEN not in json.dumps(refused.detail)
    assert net.asked == ["api.exemple"] and net.connects == [(PUBLIC, api.port)]
    assert [(r["path"], r["headers"]["host"]) for r in api.received] == [
        ("/pages-ailleurs", f"api.exemple:{api.port}")
    ]


def test_redirection_non_suivie_le_secret_ne_part_pas_ailleurs(net: Net, api: FakeApi) -> None:
    """Critère 4 du ticket 06e4a2f2 : la redirection (vers les métadonnées d'un hébergeur)
    n'est pas suivie ; le secret n'est parti qu'à l'adresse de base de la connexion."""
    net.table["api.exemple"] = [[PUBLIC]]
    auth = auth_for("api_token", SecretValue(TOKEN))
    refused = _refused(lambda: call(_bound(api.url("/redirection")), auth))
    assert (refused.code, refused.detail["http_status"]) == ("import_rest_status", 302)
    assert TOKEN not in json.dumps(refused.detail)
    assert net.asked == ["api.exemple"] and net.connects == [(PUBLIC, api.port)]
    assert [r["path"] for r in api.received] == ["/redirection"]


def test_mandataire_de_l_environnement_ignore(
    net: Net, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    listener = _Listener()
    try:
        for name in ("http_proxy", "HTTP_PROXY", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{listener.port}")
        net.table["api.exemple"] = [[PUBLIC]]
        assert call(_bound(api.url("/pays")), None).status == 200
        assert net.connects == [(PUBLIC, api.port)]
        assert listener.connected() is False
    finally:
        listener.close()


def test_hote_inconnu_ou_injoignable_n_est_pas_un_refus_d_adresse(net: Net) -> None:
    net.table.update({"inconnu.exemple": [[]], "eteint.exemple": [["93.184.216.35"]]})
    unknown = _refused(lambda: call(_bound("http://inconnu.exemple/"), None))
    assert (unknown.code, unknown.detail["host"]) == ("import_rest_unreachable", "inconnu.exemple")
    down = _refused(lambda: call(_bound("http://eteint.exemple/"), None))
    assert (down.code, down.detail["host"]) == ("import_rest_unreachable", "eteint.exemple")
    # L'adresse résolue ne revient pas dans le motif.
    assert "93.184.216.35" not in json.dumps(down.detail)
    assert net.connects == [("93.184.216.35", 80)]


# --- Taille bornée pendant la lecture, délai total -----------------------------------------


def test_reponse_trop_lourde_annoncee_refusee_sans_lire_le_corps(net: Net, api: FakeApi) -> None:
    net.table["api.exemple"] = [[PUBLIC]]
    started = time.monotonic()
    refused = _refused(lambda: call(_bound(api.url("/gros")), None))
    assert (refused.code, refused.status) == ("import_rest_too_large", 413)
    assert refused.detail == {"limit": api_send.MAX_RESPONSE_BYTES}
    assert time.monotonic() - started < 5


def test_reponse_sans_taille_annoncee_abandonnee_pendant_la_lecture(
    net: Net, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Aucune taille annoncée : la lecture s'arrête à la borne, et le serveur, coupé,
    n'a pas pu écrire tout son corps (32 Mo pour une borne de 256 Ko)."""
    monkeypatch.setattr(api_send, "MAX_RESPONSE_BYTES", 256 * 1024)
    net.table["api.exemple"] = [[PUBLIC]]
    request = _bound(api.url("/flot"), options={"timeout_ms": 20_000})
    refused = _refused(lambda: call(request, None))
    assert (refused.code, refused.detail) == ("import_rest_too_large", {"limit": 256 * 1024})
    assert api.stream_done.wait(10)
    assert api.streamed < FLOW_CHUNKS


def test_reponse_goutte_a_goutte_coupee_au_delai_total(net: Net, api: FakeApi) -> None:
    """Un octet toutes les 50 ms : aucune lecture ne dépasse le délai, l'appel entier si."""
    net.table["api.exemple"] = [[PUBLIC]]
    started = time.monotonic()
    request = _bound(api.url("/goutte"), options={"timeout_ms": 400})
    refused = _refused(lambda: call(request, None))
    assert (refused.code, refused.detail) == ("import_rest_timeout", {"timeout_ms": 400})
    assert 0.3 < time.monotonic() - started < 3


def test_jeton_goutte_a_goutte_le_delai_total_couvre_aussi_le_jeton(net: Net, api: FakeApi) -> None:
    net.table["api.exemple"] = [[PUBLIC]]
    request = _bound(api.url("/pays"), options={"timeout_ms": 400})
    started = time.monotonic()
    refused = _refused(lambda: call(request, _oauth(api.url("/goutte"))))
    assert refused.code == "import_api_oauth2_token_unreachable"
    assert refused.detail["problem"] == "délai dépassé"
    assert time.monotonic() - started < 3
    assert api.received[-1]["path"] == "/goutte"  # l'API elle-même n'a pas été appelée


# --- La forme de l'adresse ------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://utilisateur:motdepasse@api.example.org/pays",
        "https://jeton@api.example.org/pays",
        "http://api.example.org:99999/pays",
        "http://[::1/pays",
    ],
)
def test_adresse_avec_identifiant_ou_illisible_refusee_a_la_lecture(url: str) -> None:
    """L'adresse de base d'une connexion, l'adresse du jeton OAuth2 : refusées avec un
    identifiant ou illisibles. Écrite comme chemin d'un import, l'adresse sortirait de
    l'adresse de base : refusée aussi."""
    with pytest.raises(RestRequestError) as base:
        check_base_url(url)
    assert (base.value.code, base.value.field) == ("api_connection_base_url_invalid", "base_url")
    with pytest.raises(RestRequestError) as auth:
        parse_auth({"token_url": url})
    assert (auth.value.code, auth.value.field) == ("import_api_auth_invalid", "auth.token_url")
    with pytest.raises(RestRequestError) as rest:
        parse_request({"path": url})
    assert (rest.value.code, rest.value.field) == ("import_api_path_outside", "path")
    with pytest.raises(RestRequestError) as gql:
        parse_graphql_request({"path": url, "query": "{ pays { code } }"})
    assert (gql.value.code, gql.value.field) == ("import_api_path_outside", "path")


# --- Adresses internes admises par l'administrateur (décision de Gael du 11/12/2026) -------

INTERNAL = "10.20.1.5"


def _admitted(*entries: str) -> internal_hosts.AdmittedHosts:
    return internal_hosts.admitted_from(internal_hosts.parse_entries(entries))


def _call_admitted(admitted: internal_hosts.AdmittedHosts, request: Any, auth: Any = None) -> Any:
    return api_send.admitting(admitted, call, request, auth)


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("api.interne.exemple", "api.interne.exemple"),
        (" API.Interne.Exemple. ", "api.interne.exemple"),
        ("10.20.1.5", "10.20.1.5"),
        ("10.20.1.5/32", "10.20.1.5"),
        ("10.20.1.9/16", "10.20.0.0/16"),
        ("172.16.0.0/12", "172.16.0.0/12"),
        ("192.168.4.0/24", "192.168.4.0/24"),
        ("100.64.0.1", "100.64.0.1"),
        ("fd00:1::/64", "fd00:1::/64"),
    ],
)
def test_liste_entree_acceptee_et_mise_en_forme(given: str, kept: str) -> None:
    assert internal_hosts.parse_entries([given, "", kept]) == [kept]


@pytest.mark.parametrize(
    "given",
    [
        "127.0.0.1",
        "127.0.0.0/8",
        "::1",
        "169.254.169.254",
        "169.254.0.0/16",
        "fe80::1",
        "0.0.0.0",  # noqa: S104 - une entrée refusée, aucune écoute
        "224.0.0.1",
        "8.8.8.8",
        "93.184.216.0/24",
        "10.0.0.0/7",
        "::ffff:10.0.0.1",
        "2130706433",
        "10.1",
        "*.interne.exemple",
        "http://api.interne.exemple",
        "api_interne.exemple",
        "-api.exemple",
        "a..b",
        "x" * 300,
    ],
)
def test_liste_entree_refusee_nommee(given: str) -> None:
    with pytest.raises(internal_hosts.HostsError) as refused:
        internal_hosts.parse_entries(["api.interne.exemple", given])
    assert refused.value.entries == [given.strip()[: internal_hosts.MAX_ENTRY]]


def test_liste_de_plus_de_cent_entrees_refusee() -> None:
    entries = [f"10.0.{i // 250}.{i % 250}" for i in range(internal_hosts.MAX_ENTRIES + 1)]
    with pytest.raises(internal_hosts.HostsError):
        internal_hosts.parse_entries(entries)
    assert len(internal_hosts.parse_entries(entries[:-1])) == internal_hosts.MAX_ENTRIES


def test_api_interne_admise_par_son_nom_connexion_vers_l_adresse_verifiee(
    net: Net, api: FakeApi
) -> None:
    net.table["api.interne.exemple"] = [[INTERNAL]]
    net.routed.add(INTERNAL)
    request = _bound(api.url("/pays", "api.interne.exemple"))
    answer = _call_admitted(_admitted("api.interne.exemple"), request)
    assert answer.status == 200 and json.loads(answer.content) == PAYS
    assert net.connects == [(INTERNAL, api.port)]
    # Hors de l'appel admis, la règle stricte revient : refus, aucune connexion de plus.
    assert api_send._admitted.get() is None
    refused = _refused(lambda: call(request, None))
    assert (refused.code, refused.detail) == (FORBIDDEN, {"host": "api.interne.exemple"})
    assert net.connects == [(INTERNAL, api.port)]


def test_api_interne_admise_par_sa_plage_quel_que_soit_le_nom(net: Net, api: FakeApi) -> None:
    net.table["autre.interne.exemple"] = [["10.20.9.9"]]
    net.routed |= {INTERNAL, "10.20.9.9"}
    admitted = _admitted("10.20.0.0/16")
    by_address = _bound(api.url("/pays", INTERNAL))
    by_name = _bound(api.url("/pays", "autre.interne.exemple"))
    assert _call_admitted(admitted, by_address).status == 200
    assert _call_admitted(admitted, by_name).status == 200
    assert net.connects == [(INTERNAL, api.port), ("10.20.9.9", api.port)]
    outside = _bound(api.url("/pays", "10.21.0.1"))
    assert _refused(lambda: _call_admitted(admitted, outside)).code == FORBIDDEN
    assert len(net.connects) == 2


@pytest.mark.parametrize(
    ("answers", "entries"),
    [
        # Un nom listé ne rend jamais admise la boucle locale ni les métadonnées.
        (["127.0.0.1"], ["api.interne.exemple"]),
        (["169.254.169.254"], ["api.interne.exemple"]),
        # Toutes les adresses du nom : une seule non admise refuse tout.
        ([INTERNAL, "127.0.0.1"], ["api.interne.exemple"]),
        ([INTERNAL, "10.99.0.1"], ["10.20.0.0/16"]),
        # Un autre nom vers la même adresse : le nom listé n'admet que lui-même.
        ([INTERNAL], ["sso.interne.exemple"]),
    ],
    ids=["boucle", "metadonnees", "mixte-boucle", "mixte-hors-plage", "autre-nom"],
)
def test_adresse_admise_n_ouvre_pas_la_voie_a_une_autre(
    net: Net, answers: list[str], entries: list[str]
) -> None:
    net.table["api.interne.exemple"] = [answers]
    net.routed.add(INTERNAL)
    request = _bound("http://api.interne.exemple/pays")
    refused = _refused(lambda: _call_admitted(_admitted(*entries), request))
    assert (refused.code, refused.detail) == (FORBIDDEN, {"host": "api.interne.exemple"})
    assert net.connects == []


def test_api_interne_admise_redirection_non_suivie(net: Net, api: FakeApi) -> None:
    """La redirection vers les métadonnées n'est pas suivie : seule l'adresse admise est
    jointe."""
    net.table["api.interne.exemple"] = [[INTERNAL]]
    net.routed.add(INTERNAL)
    request = _bound(api.url("/redirection", "api.interne.exemple"))
    refused = _refused(lambda: _call_admitted(_admitted("api.interne.exemple"), request))
    assert refused.code == "import_rest_status"
    assert net.connects == [(INTERNAL, api.port)]


def test_jeton_oauth2_interne_admis_seulement_si_son_adresse_est_listee(
    net: Net, api: FakeApi
) -> None:
    """L'adresse du jeton passe par la même règle : l'API admise n'admet pas son jeton."""
    net.table.update({"api.interne.exemple": [[INTERNAL]], "sso.interne.exemple": [["10.30.0.2"]]})
    net.routed |= {INTERNAL, "10.30.0.2"}
    request = _bound(api.url("/pays", "api.interne.exemple"))
    auth = _oauth(api.url("/oauth/token", "sso.interne.exemple"))
    refused = _refused(lambda: _call_admitted(_admitted("api.interne.exemple"), request, auth))
    assert (refused.code, refused.detail) == (FORBIDDEN, {"host": "sso.interne.exemple"})
    assert api.tokens == [] and net.connects == []
    both = _admitted("api.interne.exemple", "sso.interne.exemple")
    assert _call_admitted(both, request, auth).status == 200
    assert len(api.tokens) == 1
    assert api.received[-1]["headers"]["authorization"] == f"Bearer {ACCESS_TOKEN}"


def test_les_mcp_ne_lisent_pas_la_liste(dns: Net) -> None:
    """La garde des MCP supplémentaires reste stricte : la liste n'est passée que par
    l'envoi des imports par API."""
    dns.table["api.interne.exemple"] = [[INTERNAL]]
    with pytest.raises(mcp_net.BlockedAddressError):
        asyncio.run(mcp_net.resolve_public("api.interne.exemple", 443))
    found = asyncio.run(
        mcp_net.resolve_public("api.interne.exemple", 443, _admitted("api.interne.exemple"))
    )
    assert found == [INTERNAL]


# --- Par les routes : les cinq portes, sur un référentiel et sur un type de cartographie ---
#
# Tests avec base. L'import est réglé sur une connexion d'API de l'espace vers un nom public
# (jamais appelé ici) ; chaque route reçoit ensuite une requête affichée qui cite une
# connexion de l'espace dont l'adresse de base est interne (ticket 06e4a2f2 : l'adresse
# appelée est toujours celle d'une connexion, suivie du chemin).

PASSWORD = "mdp-tres-secret-77"
READ_CAPS = ["spaces:read", "referentiels:read", "cartographie:read"]
GQL_QUERY = "{ pays { code nom } }"
PUBLIC_BASE = "https://api.example.org"
# Connexions de l'espace dont l'adresse de base est interne : slug → (adresse, hôte refusé).
INTERNAL_CONNECTIONS = {
    "metadonnees": ("http://169.254.169.254", "169.254.169.254"),
    "interne": ("https://interne.exemple/v1", "interne.exemple"),
    "boucle": ("http://[::1]:8080", "::1"),
    "reseau-prive": ("http://10.0.0.1", "10.0.0.1"),
    "reseau-local": ("http://192.168.1.1", "192.168.1.1"),
}
METADATA = {"connection": "metadonnees", "request": {"method": "GET", "path": "/latest/meta-data/"}}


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
    await add_api_connection(
        app, api_space.space_id, slug="api-publique", base_url=PUBLIC_BASE, mode="none"
    )
    # Rangées sans test (comme une connexion dont le nom a changé de réponse depuis) : la
    # garde les refuse à chaque appel. Le jeton ne doit jamais y partir.
    for slug, (base_url, _host) in INTERNAL_CONNECTIONS.items():
        await add_api_connection(app, api_space.space_id, slug=slug, base_url=base_url, value=TOKEN)
    for base in (_ref(api_space), _carto(api_space)):
        await _declare_public(api_space, base)
    return api_space


async def _declare_public(space: ApiSpace, base: str) -> None:
    """Un import « API REST » (`api`) et un import « GraphQL » (`gql`) sur la connexion
    publique de l'espace."""
    for slug, fmt, request in (
        ("api", "rest", {"method": "GET", "path": "/v1/pays"}),
        ("gql", "graphql", {"path": "/graphql", "query": GQL_QUERY}),
    ):
        created = await space.client.post(base, json={"label": slug, "slug": slug, "format": fmt})
        assert created.status_code == 201, created.text
        saved = await space.client.put(
            f"{base}/{slug}/{fmt}", json={"connection": "api-publique", "request": request}
        )
        assert saved.status_code == 200, saved.text
        written = await space.client.put(
            f"{base}/{slug}/template", json={"template": PAYS_TEMPLATE}
        )
        assert written.status_code == 200, written.text


@pytest.fixture
async def reader(app: FastAPI, space: ApiSpace) -> AsyncIterator[AsyncClient]:
    """Ana : le seul droit de lecture (référentiels et cartographie), aucun secret."""
    await _publish(app, space)
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            "lecture",
            READ_CAPS,
        )
        await conn.execute(
            "UPDATE users SET profile_id = $2 WHERE email = $1", "ana@example.org", profile
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        await login(http, "ana@example.org", PASSWORD)
        yield http


def _is_forbidden(answer: Response, host: str) -> bool:
    return (answer.status_code, answer.json()) == (
        422,
        {"error": FORBIDDEN, "error_args": {"host": host}},
    )


@pytest.mark.parametrize("target", ["referentiel", "cartographie"])
async def test_routes_en_lecture_seule_adresse_interne_refusee_sans_connexion(
    app: FastAPI, space: ApiSpace, reader: AsyncClient, net: Net, target: str
) -> None:
    """Critère 1 : Tester (REST et GraphQL), l'essai et le compte rendu des erreurs refusent
    l'adresse interne d'une connexion sans ouvrir de connexion réseau. Avec le seul droit de
    lecture, une requête modifiée (une autre connexion) est refusée plus tôt encore : droit
    d'écriture exigé (décision de Gael, tickets 1491e6ba et 5172f09c) ; avec le droit
    d'écriture, la garde d'adresse refuse. Et l'import enregistré sur une connexion interne,
    que la lecture seule suffit à tester, est refusé par la garde de même."""
    net.table["interne.exemple"] = [["10.0.0.7"]]
    base = _ref(space) if target == "referentiel" else _carto(space)
    shown = METADATA
    by_name = {"connection": "interne", "request": {"method": "GET", "path": "/pays"}}
    gql = {"connection": "boucle", "request": {"path": "/graphql", "query": GQL_QUERY}}
    write_required = {"error": "import_api_call_write_required", "error_args": {}}

    for http, expect in ((reader, None), (space.client, "garde")):
        answers = {
            "169.254.169.254": [
                await http.post(f"{base}/api/rest/tester", json=shown),
                await http.post(
                    f"{base}/api/essai", json={"template": PAYS_TEMPLATE, "rest": shown}
                ),
                await http.post(f"{base}/api/erreurs.csv", data={"rest": json.dumps(shown)}),
            ],
            "interne.exemple": [await http.post(f"{base}/api/rest/tester", json=by_name)],
            "::1": [await http.post(f"{base}/gql/graphql/tester", json=gql)],
        }
        for host, replies in answers.items():
            for answer in replies:
                if expect is None:
                    assert (answer.status_code, answer.json()) == (403, write_required)
                else:
                    assert _is_forbidden(answer, host), answer.text
                assert TOKEN not in answer.text
    assert net.connects == []

    # L'import enregistré, publié, cite la connexion interne : refusé pour Ana aussi.
    saved = await space.client.put(f"{base}/api/rest", json=by_name)
    assert saved.status_code == 200, saved.text
    await _publish(app, space)
    tested = await reader.post(f"{base}/api/rest/tester")
    assert _is_forbidden(tested, "interne.exemple"), tested.text
    assert net.connects == []


async def test_route_import_adresse_interne_refusee_rien_n_est_importe(
    app: FastAPI, space: ApiSpace, net: Net
) -> None:
    """Critère 1, avec le droit d'écriture : `…/import` refuse de même, sans connexion, et
    rien n'est écrit ni journalisé."""
    for slug, shown in (
        ("api", {"connection": "reseau-prive", "request": {"method": "GET", "path": "/pays"}}),
        (
            "gql",
            {"connection": "reseau-local", "request": {"path": "/graphql", "query": GQL_QUERY}},
        ),
    ):
        done = await space.client.post(
            _ref(space, f"/{slug}/import"), data={"rest": json.dumps(shown)}
        )
        assert _is_forbidden(done, INTERNAL_CONNECTIONS[shown["connection"]][1]), done.text
    assert net.connects == []
    values = (await space.client.get(f"{space.base}/referentiels/pays/valeurs")).json()["values"]
    assert {v["code"] for v in values} == {"DE"}
    async with app.state.pool.acquire() as conn:
        imports = await conn.fetchval(
            "SELECT count(*) FROM audit_log WHERE object_type = 'referentiel_import'"
        )
    assert imports == 0


async def test_route_adresse_du_jeton_interne_refusee_le_secret_ne_part_pas(
    app: FastAPI, space: ApiSpace, net: Net
) -> None:
    """Critère 2 : l'adresse du jeton OAuth2 d'une connexion vers une adresse interne. Par
    Tester : refusée, ni le secret du client ni l'appel ne partent. À la création de la
    connexion, son test passe par la même garde : refusée, rien n'est enregistré."""
    net.table["api.example.org"] = [[PUBLIC]]
    client_id, _, client_secret = CLIENT.partition(":")
    await add_api_connection(
        app,
        space.space_id,
        slug="client",
        base_url=f"{PUBLIC_BASE}/v1",
        mode="oauth2",
        value=CLIENT,
        auth={"token_url": "http://169.254.169.254/oauth/token"},
    )
    shown = {"connection": "client", "request": {"method": "GET", "path": "/pays"}}
    tested = await space.client.post(_ref(space, "/api/rest/tester"), json=shown)
    assert _is_forbidden(tested, "169.254.169.254"), tested.text
    assert net.connects == []
    assert client_secret not in tested.text

    apis = f"/api/spaces/{space.space_id}/connections/apis"
    created = await space.client.post(
        apis,
        json={
            "label": "Client interne",
            "slug": "client-interne",
            "base_url": f"{PUBLIC_BASE}/v1",
            "auth_mode": "oauth2",
            "auth": {"token_url": "http://169.254.169.254/oauth/token"},
            "identifier": client_id,
            "secret": client_secret,
        },
    )
    assert (created.status_code, created.json()) == (
        400,
        {"error": FORBIDDEN, "error_args": {"host": "169.254.169.254"}},
    )
    assert net.connects == []
    listed = (await space.client.get(f"/api/spaces/{space.space_id}/connections")).json()
    assert "client-interne" not in [a["slug"] for a in listed["apis"]]


async def test_route_adresse_avec_identifiant_refusee_et_non_enregistree(
    space: ApiSpace, net: Net
) -> None:
    """Critère 3 : `utilisateur:motdepasse@` n'est ni enregistré comme adresse de base d'une
    connexion, ni accepté comme chemin d'un import (il sortirait de l'adresse de base) ;
    rien n'est appelé."""
    apis = f"/api/spaces/{space.space_id}/connections/apis"
    created = await space.client.post(
        apis,
        json={
            "label": "Avec identifiant",
            "base_url": "https://ana:secret@api.example.org/v1",
            "auth_mode": "none",
        },
    )
    assert (created.status_code, created.json()["error"]) == (400, "invalid_request")
    assert "api_base_url_invalid" in created.json()["error_args"]["fields"]
    shown = {
        "connection": "api-publique",
        "request": {"method": "GET", "path": "//ana:secret@api.example.org/v1/pays"},
    }
    tested = await space.client.post(_ref(space, "/api/rest/tester"), json=shown)
    assert (tested.status_code, tested.json()["error"]) == (400, "import_api_path_outside")
    saved = await space.client.put(_ref(space, "/api/rest"), json=shown)
    assert (saved.status_code, saved.json()["error"]) == (400, "import_api_path_outside")
    assert net.connects == []


# --- Le réglage des adresses internes (Réglages > Paramètres, ticket 5172f09c) ------------


async def test_reglage_des_adresses_internes_lu_ecrit_et_journalise(
    app: FastAPI, client: AsyncClient
) -> None:
    await bootstrap_admin(client)
    assert (await client.get("/api/import-api-hosts")).json() == {"hosts": []}
    saved = await client.put(
        "/api/import-api-hosts", json={"hosts": [" API.Interne.Exemple ", "10.20.1.9/16", ""]}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"hosts": ["api.interne.exemple", "10.20.0.0/16"]}
    assert (await client.get("/api/import-api-hosts")).json() == saved.json()
    refused = await client.put(
        "/api/import-api-hosts", json={"hosts": ["api.interne.exemple", "127.0.0.1", "8.8.8.8"]}
    )
    assert (refused.status_code, refused.json()) == (
        422,
        {"error": "import_api_hosts_invalid", "error_args": {"entries": "127.0.0.1, 8.8.8.8"}},
    )
    assert (await client.get("/api/import-api-hosts")).json() == saved.json()
    async with app.state.pool.acquire() as conn:
        audited = await conn.fetchval(
            "SELECT count(*) FROM audit_log WHERE object_type = 'app_setting' "
            "AND object_id = 'import_api_internal_hosts'"
        )
    assert audited == 1
    cleared = await client.put("/api/import-api-hosts", json={"hosts": []})
    assert cleared.json() == {"hosts": []}
    async with app.state.pool.acquire() as conn:
        row = await conn.fetchval(
            "SELECT count(*) FROM app_settings WHERE key = 'import_api_internal_hosts'"
        )
    assert row == 0


async def test_reglage_des_adresses_internes_reserve_aux_reglages(
    app: FastAPI, space: ApiSpace, reader: AsyncClient
) -> None:
    """Sans `settings:read` ni `settings:write` : ni lecture ni écriture."""
    assert (await reader.get("/api/import-api-hosts")).status_code == 403
    put = await reader.put("/api/import-api-hosts", json={"hosts": ["api.interne.exemple"]})
    assert put.status_code == 403


async def test_route_tester_api_interne_appelee_une_fois_listee(
    app: FastAPI, space: ApiSpace, net: Net, api: FakeApi
) -> None:
    """Le réglage est lu à chaque appel : refusée avant, l'API interne (l'adresse de base
    d'une connexion de l'espace) est appelée dès qu'elle est listée, à l'adresse vérifiée ;
    la liste vidée, la règle stricte revient."""
    net.table["api.interne.exemple"] = [[INTERNAL]]
    net.routed.add(INTERNAL)
    await add_api_connection(
        app,
        space.space_id,
        slug="api-interne",
        base_url=api.url("", "api.interne.exemple"),
        value=TOKEN,
    )
    shown = {"connection": "api-interne", "request": {"method": "GET", "path": "/pays"}}
    url = _ref(space, "/api/rest/tester")
    before = await space.client.post(url, json=shown)
    assert _is_forbidden(before, "api.interne.exemple"), before.text
    assert net.connects == []
    listed = await space.client.put(
        "/api/import-api-hosts", json={"hosts": ["api.interne.exemple"]}
    )
    assert listed.status_code == 200, listed.text
    tested = await space.client.post(url, json=shown)
    assert tested.status_code == 200, tested.text
    assert net.connects == [(INTERNAL, api.port)]
    assert api.received[-1]["headers"]["authorization"] == f"Bearer {TOKEN}"
    await space.client.put("/api/import-api-hosts", json={"hosts": []})
    after = await space.client.post(url, json=shown)
    assert _is_forbidden(after, "api.interne.exemple"), after.text
    assert net.connects == [(INTERNAL, api.port)]


async def test_route_connexion_d_api_interne_creee_une_fois_listee(
    space: ApiSpace, net: Net, api: FakeApi
) -> None:
    """Le test d'une connexion d'API à sa création passe par la même garde et le même
    réglage : refusée tant que son adresse de base interne n'est pas listée, rien n'est
    enregistré ; listée, la connexion est testée à l'adresse vérifiée puis enregistrée."""
    net.table["api.interne.exemple"] = [[INTERNAL]]
    net.routed.add(INTERNAL)
    apis = f"/api/spaces/{space.space_id}/connections/apis"
    body = {
        "label": "API interne",
        "slug": "api-interne",
        "base_url": api.url("", "api.interne.exemple"),
        "auth_mode": "bearer",
        "secret": TOKEN,
    }
    refused = await space.client.post(apis, json=body)
    assert (refused.status_code, refused.json()) == (
        400,
        {"error": FORBIDDEN, "error_args": {"host": "api.interne.exemple"}},
    )
    assert net.connects == [] and api.received == []
    listed = (await space.client.get(f"/api/spaces/{space.space_id}/connections")).json()
    assert "api-interne" not in [a["slug"] for a in listed["apis"]]
    admitted = await space.client.put(
        "/api/import-api-hosts", json={"hosts": ["api.interne.exemple"]}
    )
    assert admitted.status_code == 200, admitted.text
    created = await space.client.post(apis, json=body)
    assert created.status_code == 201, created.text
    assert TOKEN not in created.text
    assert net.connects == [(INTERNAL, api.port)]
    assert api.received[-1]["headers"]["authorization"] == f"Bearer {TOKEN}"
