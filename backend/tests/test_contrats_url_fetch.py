"""Lecture d'un contrat par URL, côté serveur (ticket docflow 88b24cc4) : les protections
contre la lecture du réseau interne (SSRF) et la page Swagger UI. Aucun réseau réel :
résolveur et transport sont des doublures."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from ossie_studio.contrats.url_contract import (
    MAX_PAGE_SCAN,
    UrlChoice,
    UrlContract,
    guess_filename,
    read_contract_url,
)
from ossie_studio.contrats.url_fetch import (
    Answer,
    UrlFetchError,
    _redirect_target,
    check_url,
    fetch,
    is_public_address,
    masked_url,
    system_resolver,
)

PUBLIC = "93.184.216.34"
OTHER_PUBLIC = "93.184.216.35"
SWAGGER = b'{"openapi": "3.0.3", "info": {"title": "A", "version": "1"}, "paths": {}}'


def resolver(table: dict[str, list[str]]) -> Callable[[str, int], object]:
    async def resolve(host: str, port: int) -> list[str]:
        return table[host]

    return resolve


def client(handler: Callable[[httpx.Request], httpx.Response]) -> Callable[[], httpx.AsyncClient]:
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


async def _fetch(
    url: str, handler: Callable[[httpx.Request], httpx.Response], **hosts: str
) -> Answer:
    table = {"api.exemple.test": [PUBLIC], "sso.exemple.test": [OTHER_PUBLIC]}
    table.update({k.replace("_", "."): [v] for k, v in hosts.items()})
    return await fetch(url, 10_000, resolver=resolver(table), client_factory=client(handler))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "url",
    ["ftp://api.exemple.test/a.json", "https://user:pw@api.exemple.test/a", "https:///a", "nope"],
)
def test_check_url_forme_refusee_contract_url_invalid(url: str) -> None:
    with pytest.raises(UrlFetchError) as error:
        check_url(url)
    assert error.value.code == "contract_url_invalid"


@pytest.mark.parametrize(
    ("address", "public"),
    [
        (PUBLIC, True),
        ("10.0.0.1", False),
        ("127.0.0.1", False),
        ("169.254.169.254", False),  # métadonnées des hébergeurs
        ("100.64.0.1", False),  # réseau partagé (CGNAT)
        ("::1", False),
        ("fd00::1", False),
        ("::ffff:10.0.0.1", False),  # IPv4 privée déguisée en IPv6
        ("224.0.0.1", False),
        ("pas-une-adresse", False),
    ],
)
def test_is_public_address(address: str, public: bool) -> None:
    assert is_public_address(address) is public


async def test_fetch_se_connecte_a_l_adresse_verifiee_avec_le_nom_d_origine() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=SWAGGER, headers={"content-type": "application/json"})

    answer = await _fetch("https://api.exemple.test/v2/swagger.json", handler)
    assert answer.body == SWAGGER
    assert answer.url == "https://api.exemple.test/v2/swagger.json"
    [request] = seen
    # Pas de seconde résolution du nom : la connexion part vers l'adresse vérifiée.
    assert request.url.host == PUBLIC
    assert request.headers["host"] == "api.exemple.test"
    assert request.extensions["sni_hostname"] == "api.exemple.test"
    assert "authorization" not in request.headers and "cookie" not in request.headers


@pytest.mark.parametrize("address", ["10.1.2.3", "127.0.0.1", "169.254.169.254"])
async def test_fetch_adresse_interne_refusee_sans_appel(address: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("aucun appel ne doit partir")

    with pytest.raises(UrlFetchError) as error:
        await _fetch("http://interne.test/a.json", handler, interne_test=address)
    assert error.value.code == "contract_url_forbidden"


async def test_fetch_ip_litterale_interne_refusee() -> None:
    with pytest.raises(UrlFetchError) as error:
        await _fetch("http://169.254.169.254/latest/meta-data", lambda r: httpx.Response(200))
    assert error.value.code == "contract_url_forbidden"


async def test_fetch_nom_qui_mele_public_et_prive_refuse() -> None:
    table = {"mixte.test": [PUBLIC, "10.0.0.1"]}
    with pytest.raises(UrlFetchError) as error:
        await fetch(
            "http://mixte.test/a.json",
            10_000,
            resolver=resolver(table),  # type: ignore[arg-type]
            client_factory=client(lambda r: httpx.Response(200)),
        )
    assert error.value.code == "contract_url_forbidden"


async def test_fetch_redirection_publique_suivie_et_revérifiee() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(302, headers={"location": "https://sso.exemple.test/new.json"})
        assert request.url.host == OTHER_PUBLIC
        return httpx.Response(200, content=SWAGGER)

    answer = await _fetch("https://api.exemple.test/old", handler)
    assert answer.url == "https://sso.exemple.test/new.json"


async def test_fetch_redirection_vers_le_reseau_interne_non_suivie_protected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == PUBLIC:
            return httpx.Response(302, headers={"location": "http://intranet.test/login"})
        raise AssertionError("la redirection interne ne doit pas être suivie")

    with pytest.raises(UrlFetchError) as error:
        await _fetch("https://api.exemple.test/a.json", handler, intranet_test="10.0.0.5")
    assert error.value.code == "contract_url_protected"


async def test_fetch_trop_de_redirections() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/boucle"})

    with pytest.raises(UrlFetchError) as error:
        await _fetch("https://api.exemple.test/a", handler)
    assert error.value.code == "contract_url_redirects"


@pytest.mark.parametrize(("status", "code"), [(401, "contract_url_protected"),
                                              (403, "contract_url_protected"),
                                              (404, "contract_url_status")])  # fmt: skip
async def test_fetch_statut_refuse(status: int, code: str) -> None:
    with pytest.raises(UrlFetchError) as error:
        await _fetch("https://api.exemple.test/a", lambda r: httpx.Response(status))
    assert error.value.code == code


async def test_fetch_reponse_trop_lourde_coupee() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # Aucun Content-Length annoncé : la borne est lue sur le flux.
        async def chunks() -> AsyncIterator[bytes]:
            yield b"x" * 6000
            yield b"y" * 6000

        return httpx.Response(200, content=chunks())

    with pytest.raises(UrlFetchError) as error:
        await _fetch("https://api.exemple.test/a", handler)
    assert error.value.code == "contract_file_too_large"


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (httpx.ConnectError("refus"), "contract_url_unreachable"),
        (httpx.ReadTimeout("lent"), "contract_url_timeout"),
    ],
)
async def test_fetch_echec_reseau_nomme(exc: Exception, code: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    with pytest.raises(UrlFetchError) as error:
        await _fetch("https://api.exemple.test/a", handler)
    assert error.value.code == code


# --- Page Swagger UI ---------------------------------------------------------------------


def fake_fetcher(pages: dict[str, tuple[str, bytes]]) -> Callable[[str, int], object]:
    async def fetcher(url: str, max_bytes: int) -> Answer:
        if url not in pages:
            raise UrlFetchError("contract_url_status", "404")
        content_type, body = pages[url]
        return Answer(url, content_type, body)

    return fetcher


_PAGE_TWO = b"""<!DOCTYPE html><html><body><div id="swagger-ui"></div><script>
window.ui = SwaggerUIBundle({
  urls: [{url: "/v1/openapi.json", name: "v1"},
         {url: "https://api.exemple.test/v2/openapi.json", name: "v2"}],
  dom_id: '#swagger-ui'
})</script></body></html>"""


async def test_swagger_ui_a_deux_contrats_propose_le_choix() -> None:
    """Critère 2 : les deux sont proposés (URL relative lue par rapport à la page)."""
    fetcher = fake_fetcher({"https://api.exemple.test/docs/": ("text/html", _PAGE_TWO)})
    found = await read_contract_url("https://api.exemple.test/docs/", 10_000, fetcher=fetcher)  # type: ignore[arg-type]
    assert isinstance(found, UrlChoice)
    assert [(c.url, c.name) for c in found.candidates] == [
        ("https://api.exemple.test/v1/openapi.json", "v1"),
        ("https://api.exemple.test/v2/openapi.json", "v2"),
    ]


async def test_swagger_ui_avec_initializer_charge_le_contrat_unique() -> None:
    page = b'<html><head><link href="swagger-ui.css"></head><script src="./swagger-initializer.js"></script></html>'  # noqa: E501
    script = b'window.onload = function() { window.ui = SwaggerUIBundle({ url: "/api/swagger.json", dom_id: "#swagger-ui" }) }'  # noqa: E501
    fetcher = fake_fetcher(
        {
            "https://api.exemple.test/swagger/index.html": ("text/html", page),
            "https://api.exemple.test/swagger/swagger-initializer.js": (
                "application/javascript",
                script,
            ),
            "https://api.exemple.test/api/swagger.json": ("application/json", SWAGGER),
        }
    )
    found = await read_contract_url(
        "https://api.exemple.test/swagger/index.html",
        10_000,
        fetcher=fetcher,  # type: ignore[arg-type]
    )
    assert found == UrlContract(
        "https://api.exemple.test/api/swagger.json", "swagger.json", SWAGGER
    )


async def test_swagger_ui_springdoc_config_url() -> None:
    page = b"<html><script src='swagger-initializer.js'></script><div id='swagger-ui'></div></html>"
    script = b'window.ui = SwaggerUIBundle({"configUrl" : "/v3/api-docs/swagger-config", dom_id: "#swagger-ui"})'  # noqa: E501
    config = json.dumps(
        {"urls": [{"url": "/v3/api-docs/a", "name": "a"}, {"url": "/v3/api-docs/b", "name": "b"}]}
    )
    fetcher = fake_fetcher(
        {
            "https://h.test/swagger-ui/index.html": ("text/html", page),
            "https://h.test/swagger-ui/swagger-initializer.js": ("text/javascript", script),
            "https://h.test/v3/api-docs/swagger-config": ("application/json", config.encode()),
        }
    )
    found = await read_contract_url("https://h.test/swagger-ui/index.html", 10_000, fetcher=fetcher)  # type: ignore[arg-type]
    assert isinstance(found, UrlChoice)
    assert [c.name for c in found.candidates] == ["a", "b"]


async def test_page_html_qui_n_est_pas_swagger_ui_protegee() -> None:
    """Critère 3 : la page de connexion d'un portail SSO → « Ouvrir »."""
    login = b"<!doctype html><html><form action='/login'><input name='password'></form></html>"
    fetcher = fake_fetcher({"https://sso.test/x": ("text/html; charset=utf-8", login)})
    with pytest.raises(UrlFetchError) as error:
        await read_contract_url("https://sso.test/x", 10_000, fetcher=fetcher)  # type: ignore[arg-type]
    assert error.value.code == "contract_url_protected"


async def test_swagger_ui_candidat_mal_forme_ignore() -> None:
    """Ticket d0290bb2 : une adresse mal formée lue dans la page est ignorée, sans 500."""
    page = b"""<html><div id="swagger-ui"></div><script src="http://[x/swagger-initializer.js">
    </script><script>SwaggerUIBundle({urls: [{url: "http://[::1", name: "casse"},
    {url: "/v1/openapi.json", name: "v1"}, {url: "/v2/openapi.json", name: "v2"}]})</script>
    </html>"""
    fetcher = fake_fetcher({"https://api.exemple.test/docs/": ("text/html", page)})
    found = await read_contract_url("https://api.exemple.test/docs/", 10_000, fetcher=fetcher)  # type: ignore[arg-type]
    assert isinstance(found, UrlChoice)
    assert [c.name for c in found.candidates] == ["v1", "v2"]


# --- Page piégée : temps linéaire, hors de la boucle (ticket 046c2bf1, H10) --------------

# Pages d'environ 240 Ko construites pour chacune des expressions qui cherchent l'adresse
# du contrat : avec le module `re`, la première gelait tout le serveur 52 s.
_TRAPS = [
    pytest.param(b"<html>swagger-ui " + b"urls:[" * 40_000, id="urls"),
    pytest.param(b"<html>" + b"<redoc " * 34_000, id="redoc"),
    pytest.param(b"<html>swagger-ui " + b"<script " * 30_000, id="initializer"),
    pytest.param(b"<html>swagger-ui " + b"{url: 'x" * 30_000, id="url"),
]


@pytest.mark.parametrize("page", _TRAPS)
async def test_page_piegee_lue_en_temps_lineaire_sans_geler_la_boucle(page: bytes) -> None:
    fetcher = fake_fetcher({"https://pieges.example.org/": ("text/html", page)})
    gaps: list[float] = []
    done = asyncio.Event()

    async def ticker() -> None:
        last = time.monotonic()
        while not done.is_set():
            await asyncio.sleep(0.02)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    beat = asyncio.create_task(ticker())
    started = time.monotonic()
    with pytest.raises(UrlFetchError) as error:
        await read_contract_url("https://pieges.example.org/", 5_000_000, fetcher=fetcher)  # type: ignore[arg-type]
    elapsed = time.monotonic() - started
    done.set()
    await beat
    # Rien à lire dans la page : refus nommé, comme une page Swagger UI vide.
    assert error.value.code in {"contract_url_swagger_empty", "contract_url_status"}
    # Marges larges pour une machine chargée : 52 s avant la correction.
    assert elapsed < 5, elapsed
    assert not gaps or max(gaps) < 2, max(gaps)


async def test_seule_la_tete_d_une_tres_grosse_page_est_parcourue() -> None:
    """Une configuration de Swagger UI est en tête de page : au-delà de la borne, le texte
    n'est pas lu (l'adresse placée après n'est pas trouvée)."""
    head = b"<html><div id='swagger-ui'></div>"
    late = b"<script>SwaggerUIBundle({url: '/tard/openapi.json'})</script></html>"
    page = head + b" " * MAX_PAGE_SCAN + late
    fetcher = fake_fetcher({"https://api.example.org/docs/": ("text/html", page)})
    with pytest.raises(UrlFetchError) as error:
        await read_contract_url("https://api.example.org/docs/", 5_000_000, fetcher=fetcher)  # type: ignore[arg-type]
    assert error.value.code == "contract_url_swagger_empty"


# --- URL mal formée : refus nommé, jamais une exception (ticket d0290bb2) ---------------

_MALFORMED = [
    "http://[::1",
    "http://[foo]/x",
    "https://api..example.com/openapi.json",
    "https://" + "a" * 70 + ".com/x",
    # Caractères de contrôle : httpx lèverait InvalidURL (non rattrapée).
    "https://api.exemple.test/a\tb",
    "https://api.exem\tple.test/a",
    "https://api.exemple.test/a\nb",
    "https://api.exemple.test/a\x01b",
    "https://api.exemple.test/a\x7fb",
    # Nom que la règle IDNA de httpx refuse (InvalidURL ou IDNAError dans `_pinned`).
    "https://☃.exemple.test/a",
    "https://ex​emple.test/a",
    "https://xn--zz.exemple.test/a",
]


@pytest.mark.parametrize("url", _MALFORMED)
def test_check_url_mal_formee_contract_url_invalid(url: str) -> None:
    with pytest.raises(UrlFetchError) as error:
        check_url(url)
    assert error.value.code == "contract_url_invalid"


@pytest.mark.parametrize("url", _MALFORMED)
async def test_fetch_url_mal_formee_refus_nomme_sans_resolution(url: str) -> None:
    async def no_resolver(host: str, port: int) -> list[str]:
        raise AssertionError("aucune résolution pour une URL mal formée")

    with pytest.raises(UrlFetchError) as error:
        await fetch(url, 10_000, resolver=no_resolver, client_factory=client(lambda r: 1 / 0))  # type: ignore[arg-type,return-value]
    assert error.value.code == "contract_url_invalid"


async def test_system_resolver_nom_impossible_a_encoder_refus_nomme() -> None:
    # L'encodage idna échoue avant toute requête DNS : aucun réseau.
    with pytest.raises(UrlFetchError) as error:
        await system_resolver("api..example.com", 443)
    assert error.value.code == "contract_url_invalid"


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("https://jean:secret@h.test/a?x=1", "https://***@h.test/a?x=1"),
        ("https://jean@h.test/a", "https://***@h.test/a"),
        ("http://u:p@w@[::1", "http://***@[::1"),  # mal formée, deux @
        ("https://h.test/a?mail=x@y.test", "https://h.test/a?mail=x@y.test"),
    ],
)
def test_masked_url_retire_l_identifiant(url: str, shown: str) -> None:
    # Ticket 3ca21178 : ce qui est rendu à l'écran ou journalisé.
    assert masked_url(url) == shown


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("https://h.test/a?token=abc&x=1", "https://h.test/a?token=***&x=1"),
        ("https://h.test/a?x=1&api_key=k1", "https://h.test/a?x=1&api_key=***"),
        ("https://h.test/a?APIKEY=K&Key=k", "https://h.test/a?APIKEY=***&Key=***"),
        ("https://h.test/a?access_token=t#frag", "https://h.test/a?access_token=***#frag"),
        ("https://h.test/a?sig=s&signature=s2", "https://h.test/a?sig=***&signature=***"),
        ("https://h.test/a?secret=s&password=p", "https://h.test/a?secret=***&password=***"),
        # Variantes reconnues par la fin du nom (Azure APIM, AWS présigné, OAuth).
        ("https://h.test/a?subscription-key=k", "https://h.test/a?subscription-key=***"),
        (
            "https://h.test/a?X-Amz-Security-Token=t&X-Amz-Signature=s",
            "https://h.test/a?X-Amz-Security-Token=***&X-Amz-Signature=***",
        ),
        ("https://h.test/a?client_secret=s", "https://h.test/a?client_secret=***"),
        # Jeton dans le fragment (retour OAuth implicite).
        ("https://h.test/a#access_token=t&state=x", "https://h.test/a#access_token=***&state=x"),
        # Identifiant et jeton ensemble.
        ("https://u:p@h.test/a?token=t", "https://***@h.test/a?token=***"),
        # Rien qui ressemble à un jeton : rendu tel quel.
        ("https://h.test/a?version=2&format=json", "https://h.test/a?version=2&format=json"),
        ("https://h.test/a?monkey=1&keyword=k", "https://h.test/a?monkey=1&keyword=k"),
        ("https://h.test/openapi.yaml", "https://h.test/openapi.yaml"),
        ("https://h.test/a?token=", "https://h.test/a?token="),
        # Mal formée : le masquage marche quand même.
        ("http://[::1?token=t", "http://[::1?token=***"),
    ],
)
def test_masked_url_masque_les_parametres_qui_ressemblent_a_un_jeton(url: str, shown: str) -> None:
    # Décision de Gael (ticket 3ca21178) : à l'écran comme pour l'agent.
    assert masked_url(url) == shown


def test_check_url_refus_sans_le_secret_dans_le_detail() -> None:
    with pytest.raises(UrlFetchError) as error:
        check_url("https://jean:secret@h.test/a")
    assert "secret" not in error.value.detail


def test_redirect_target_mal_formee_protected() -> None:
    with pytest.raises(UrlFetchError) as error:
        _redirect_target("https://api.exemple.test/a.json", "http://[::1/login")
    assert error.value.code == "contract_url_protected"


async def test_fetch_redirection_mal_formee_refus_nomme() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://[::1/login"})

    # httpx refuse lui-même un `Location` illisible (RemoteProtocolError) avant notre code :
    # « injoignable », déjà avant le ticket d0290bb2 (vérifié). `_redirect_target` ne voit
    # ce cas que si httpx le laisse passer (test ci-dessus).
    with pytest.raises(UrlFetchError) as error:
        await _fetch("https://api.exemple.test/a.json", handler)
    assert error.value.code == "contract_url_unreachable"


# --- Plusieurs adresses : la suivante après un échec de connexion (ticket 98601858) ------

V6 = "2606:4700::1111"


def _dual(handler: Callable[[httpx.Request], httpx.Response]) -> Callable[[], object]:
    return lambda: fetch(
        "https://double.exemple.test/a.json",
        10_000,
        resolver=resolver({"double.exemple.test": [V6, PUBLIC]}),  # type: ignore[arg-type]
        client_factory=client(handler),
    )


@pytest.mark.parametrize(
    "failure", [httpx.ConnectError("réseau inaccessible"), httpx.ConnectTimeout("muette")]
)
async def test_fetch_premiere_adresse_injoignable_la_suivante_repond(failure: Exception) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        if request.url.host == V6:
            raise failure
        return httpx.Response(200, content=SWAGGER)

    answer = await _dual(handler)()  # type: ignore[misc]
    assert answer.body == SWAGGER
    # L'IPv6 entre crochets passe par `_pinned` ; chaque essai vise une adresse vérifiée.
    assert seen == [V6, PUBLIC]


async def test_fetch_toutes_les_adresses_injoignables_unreachable() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        raise httpx.ConnectError("refus")

    with pytest.raises(UrlFetchError) as error:
        await _dual(handler)()  # type: ignore[misc]
    assert error.value.code == "contract_url_unreachable"
    assert seen == [V6, PUBLIC]


@pytest.mark.parametrize(("status", "code"), [(500, "contract_url_status"),
                                              (401, "contract_url_protected")])  # fmt: skip
async def test_fetch_reponse_http_pas_d_essai_sur_une_autre_adresse(status: int, code: str) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(status)

    with pytest.raises(UrlFetchError) as error:
        await _dual(handler)()  # type: ignore[misc]
    assert error.value.code == code
    assert len(seen) == 1


async def test_system_resolver_ipv4_d_abord_ordre_stable(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def fake(host: str, port: int, *args: object, **kwargs: object) -> list[tuple]:  # type: ignore[type-arg]
        return [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:41d0::1", port, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("51.0.0.2", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("51.0.0.1", port)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:41d0::1", port, 0, 0)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    assert await system_resolver("double.exemple.test", 443) == [
        "51.0.0.1",
        "51.0.0.2",
        "2001:41d0::1",
    ]


def test_guess_filename_extension_de_l_url_sinon_contenu() -> None:
    assert guess_filename("https://h.test/a/openapi.yaml?x=1", b"") == "openapi.yaml"
    assert guess_filename("https://h.test/v3/api-docs", SWAGGER) == "contrat.json"
