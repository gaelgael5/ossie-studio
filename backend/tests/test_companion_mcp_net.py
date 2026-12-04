"""Appels sortants vers un MCP supplémentaire (ticket e1c4c9ae) : URL acceptée, garde
des adresses, redirections, délais, taille, et lecture de la liste des outils.

Aucun appel réseau réel : faux serveurs en mémoire (`tests/fake_mcp.py`) ; les adresses
privées passent par le vrai transport, qui les refuse avant toute connexion.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator
from typing import Any

import httpcore2
import httpx2
import pytest

from ossie_studio.companions import mcp_client, mcp_net
from ossie_studio.companions.mcp_client import list_tools
from ossie_studio.companions.mcp_net import (
    BlockedAddressError,
    GuardedBackend,
    McpUrlError,
    Observation,
    clean_url,
    is_public_address,
    outbound_client,
    resolve_public,
    url_key,
)
from ossie_studio.crypto import SecretValue
from tests.fake_mcp import GOOD_TOKEN, FakeNet, fake_net, tool

URL = "https://mcp.test/mcp"


@pytest.fixture
async def net(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeNet]:
    async with fake_net(monkeypatch) as installed:
        yield installed


# --- L'URL saisie -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("https://mcp.exemple.fr/mcp", "https://mcp.exemple.fr/mcp"),
        ("  https://MCP.Exemple.FR/Mcp  ", "https://mcp.exemple.fr/Mcp"),
        ("https://mcp.exemple.fr:443/mcp", "https://mcp.exemple.fr/mcp"),
        ("https://mcp.exemple.fr:8443/mcp?x=1", "https://mcp.exemple.fr:8443/mcp?x=1"),
        ("HTTPS://mcp.exemple.fr", "https://mcp.exemple.fr"),
        ("https://bücher.example/mcp", "https://xn--bcher-kva.example/mcp"),
    ],
)
def test_clean_url_accepts_https(raw: str, cleaned: str) -> None:
    assert clean_url(raw) == cleaned


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", mcp_net.URL_REQUIRED),
        ("   ", mcp_net.URL_REQUIRED),
        ("http://mcp.exemple.fr/mcp", mcp_net.URL_NOT_HTTPS),
        ("ws://mcp.exemple.fr/mcp", mcp_net.URL_NOT_HTTPS),
        ("ftp://mcp.exemple.fr/mcp", mcp_net.URL_NOT_HTTPS),
        ("file:///etc/passwd", mcp_net.URL_NOT_HTTPS),
        ("mcp.exemple.fr/mcp", mcp_net.URL_INVALID),
        ("npx -y @exemple/mcp", mcp_net.URL_INVALID),
        ("/usr/bin/mcp-server", mcp_net.URL_INVALID),
        ("https://", mcp_net.URL_INVALID),
        ("https:///mcp", mcp_net.URL_INVALID),
        ("https://jean:secret@mcp.exemple.fr/mcp", mcp_net.URL_INVALID),
        ("https://jeton@mcp.exemple.fr/mcp", mcp_net.URL_INVALID),
        ("https://mcp.exemple.fr/mcp#frag", mcp_net.URL_INVALID),
        ("https://mcp.exemple.fr/a b", mcp_net.URL_INVALID),
        ("https://mcp.exemple.fr\\@interne/", mcp_net.URL_INVALID),
        ("https://mcp.exemple.fr:0/mcp", mcp_net.URL_INVALID),
        ("https://mcp.exemple.fr:99999/mcp", mcp_net.URL_INVALID),
        ("https://" + "a" * 600 + ".fr/", mcp_net.URL_TOO_LONG),
    ],
)
def test_clean_url_refuses_everything_else(raw: str, code: str) -> None:
    with pytest.raises(McpUrlError) as refused:
        clean_url(raw)
    assert refused.value.code == code


def test_url_key_ignores_trailing_slash_only() -> None:
    assert url_key("https://mcp.exemple.fr/mcp/") == url_key("https://mcp.exemple.fr/mcp")
    assert url_key("https://mcp.exemple.fr/") == url_key("https://mcp.exemple.fr")
    assert url_key("https://mcp.exemple.fr/a") != url_key("https://mcp.exemple.fr/b")
    assert url_key("https://mcp.exemple.fr/a?x=1") != url_key("https://mcp.exemple.fr/a")


# --- La garde des adresses ----------------------------------------------------------------

PRIVATE = [
    "127.0.0.1",
    "127.8.8.8",
    "10.0.0.1",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.169.254",  # métadonnées de nuage
    "169.254.0.1",
    "100.64.0.1",  # NAT d'opérateur
    "100.100.100.200",  # métadonnées (Alibaba)
    "0.0.0.0",  # noqa: S104 — adresse testée, pas une écoute
    "224.0.0.1",
    "255.255.255.255",
    "192.0.2.1",  # documentation
    "::1",
    "::",
    "fe80::1",
    "fc00::1",
    "fd00:ec2::254",  # métadonnées de nuage (IPv6)
    "fec0::1",
    "ff02::1",
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.1",
    "::ffff:169.254.169.254",
    "64:ff9b::7f00:1",  # NAT64 de 127.0.0.1
    "64:ff9b::a9fe:a9fe",  # NAT64 de 169.254.169.254
    "2002:7f00:1::",  # 6to4 de 127.0.0.1
    "2002:a00:1::",  # 6to4 de 10.0.0.1
    "2001:db8::1",  # documentation
]
PUBLIC = ["8.8.8.8", "1.1.1.1", "93.184.215.14", "2606:4700:4700::1111", "::ffff:8.8.8.8"]


@pytest.mark.parametrize("address", PRIVATE)
def test_private_addresses_are_not_public(address: str) -> None:
    assert is_public_address(ipaddress.ip_address(address)) is False


@pytest.mark.parametrize("address", PUBLIC)
def test_public_addresses_are_public(address: str) -> None:
    assert is_public_address(ipaddress.ip_address(address)) is True


def _resolver(monkeypatch: pytest.MonkeyPatch, answers: dict[str, list[str]]) -> list[str]:
    """Remplace la résolution de noms ; rend la liste des noms demandés."""
    asked: list[str] = []

    async def getaddrinfo(host: str, port: int, **_: Any) -> list[Any]:
        asked.append(host)
        if host not in answers:
            raise socket.gaierror("inconnu")
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (address, port),
            )
            for address in answers[host]
        ]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)
    return asked


async def test_resolution_refuses_a_name_that_points_inside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _resolver(
        monkeypatch,
        {
            "interne.exemple": ["10.1.2.3"],
            "boucle.exemple": ["127.0.0.1"],
            "meta.exemple": ["169.254.169.254"],
            "v6.exemple": ["fe80::1%eth0"],
            # Un nom qui répond une adresse publique ET une adresse interne : refusé en
            # entier (sinon il suffirait de retenter jusqu'à tomber sur la bonne).
            "mixte.exemple": ["8.8.8.8", "192.168.0.10"],
            "public.exemple": ["8.8.8.8", "2606:4700:4700::1111"],
        },
    )
    for name in ("interne.exemple", "boucle.exemple", "meta.exemple", "v6.exemple"):
        with pytest.raises(BlockedAddressError):
            await resolve_public(name, 443)
    with pytest.raises(BlockedAddressError):
        await resolve_public("mixte.exemple", 443)
    assert await resolve_public("public.exemple", 443) == ["8.8.8.8", "2606:4700:4700::1111"]
    # Un nom inconnu n'est pas « bloqué » : il est injoignable.
    with pytest.raises(httpcore2.ConnectError) as unknown:
        await resolve_public("inconnu.exemple", 443)
    assert not isinstance(unknown.value, BlockedAddressError)


async def test_literal_addresses_are_checked_without_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _resolver(monkeypatch, {})
    for literal in ("127.0.0.1", "[::1]", "169.254.169.254", "0x7f.1"):
        with pytest.raises(httpcore2.ConnectError):
            await resolve_public(literal, 443)
    with pytest.raises(BlockedAddressError):
        await resolve_public("127.0.0.1", 443)
    assert await resolve_public("8.8.8.8", 443) == ["8.8.8.8"]
    # Seule la forme non littérale (« 0x7f.1 ») est passée par la résolution.
    assert asked == ["0x7f.1"]


class _Listener:
    """Un port ouvert sur la boucle locale : compte les connexions reçues."""

    def __init__(self) -> None:
        self.connections = 0
        self._server: asyncio.Server | None = None
        self.port = 0

    async def __aenter__(self) -> _Listener:
        async def on_connect(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            self.connections += 1
            writer.close()

        self._server = await asyncio.start_server(on_connect, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()


async def test_the_connection_goes_to_the_checked_address_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Le nom est résolu une seule fois, par la garde, et la connexion part vers
    l'adresse vérifiée : aucune connexion n'est ouverte vers une adresse interne."""
    async with _Listener() as listener:
        asked = _resolver(monkeypatch, {"rebind.exemple": ["127.0.0.1"]})
        backend = GuardedBackend()
        with pytest.raises(BlockedAddressError):
            await backend.connect_tcp("rebind.exemple", listener.port, timeout=2)
        with pytest.raises(BlockedAddressError):
            await backend.connect_tcp("127.0.0.1", listener.port, timeout=2)
        with pytest.raises(BlockedAddressError):
            await backend.connect_unix_socket("/var/run/docker.sock")
        await asyncio.sleep(0.05)
        assert listener.connections == 0
        assert asked == ["rebind.exemple"]


@pytest.mark.parametrize(
    "target",
    [
        "https://127.0.0.1:{port}/mcp",
        "https://localhost:{port}/mcp",
        "https://[::1]:{port}/mcp",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/mcp",
        "https://192.168.1.1/mcp",
        "https://[::ffff:127.0.0.1]:{port}/mcp",
    ],
)
async def test_production_transport_refuses_private_targets(target: str) -> None:
    """Avec le transport de production (aucun faux réseau) : la lecture des outils d'une
    adresse interne est refusée, sans qu'aucune connexion ne soit ouverte."""
    assert mcp_net.transport_factory is mcp_net._production_transport
    async with _Listener() as listener:
        listing = await list_tools(target.format(port=listener.port), None, max_seconds=5)
        await asyncio.sleep(0.05)
        assert listing.outcome == "blocked"
        assert listener.connections == 0


async def test_production_transport_refuses_a_name_resolving_inside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _Listener() as listener:
        _resolver(monkeypatch, {"interne.exemple": ["127.0.0.1"]})
        listing = await list_tools(
            f"https://interne.exemple:{listener.port}/mcp", None, max_seconds=5
        )
        await asyncio.sleep(0.05)
        assert listing.outcome == "blocked"
        assert listener.connections == 0


async def test_production_transport_ignores_proxy_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un mandataire réglé dans l'environnement n'est pas utilisé : la garde contrôle
    l'adresse réellement jointe."""
    async with _Listener() as listener:
        for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "HTTP_PROXY"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{listener.port}")
        _resolver(monkeypatch, {})
        listing = await list_tools("https://public.exemple/mcp", None, max_seconds=5)
        await asyncio.sleep(0.05)
        assert listing.outcome == "unreachable"
        assert listener.connections == 0


async def test_plain_http_never_leaves(net: FakeNet) -> None:
    await net.add_mcp("mcp.test")
    listing = await list_tools("http://mcp.test/mcp", SecretValue(GOOD_TOKEN))
    assert listing.outcome == "blocked"
    assert net.requests == []


# --- La lecture des outils ----------------------------------------------------------------


async def test_list_tools_with_the_right_token(net: FakeNet) -> None:
    fake = await net.add_mcp("mcp.test")
    listing = await list_tools(URL, SecretValue(GOOD_TOKEN))
    assert listing.ok
    assert [(t.name, t.read_only_hint) for t in listing.tools] == [
        ("create_page", False),
        ("delete_page", False),
        ("search", True),
    ]
    assert listing.tools[2].description == "Cherche des pages"
    assert (listing.ignored, listing.truncated) == (0, False)
    assert fake.tokens_seen == {f"Bearer {GOOD_TOKEN}"}
    # Lire la liste n'appelle aucun outil.
    assert fake.calls == []


async def test_list_tools_refused_access(net: FakeNet) -> None:
    fake = await net.add_mcp("mcp.test")
    fake.www_authenticate = 'Bearer resource_metadata="https://mcp.test/.well-known/x"'
    wrong = await list_tools(URL, SecretValue("mauvais-jeton"))
    assert wrong.outcome == "denied"
    assert wrong.tools == ()
    assert "resource_metadata" in wrong.www_authenticate
    missing = await list_tools(URL, None)
    assert missing.outcome == "denied"
    fake.token = "autre"
    fake.forced_status = 403
    assert (await list_tools(URL, SecretValue(GOOD_TOKEN))).outcome == "denied"


async def test_open_server_needs_no_token(net: FakeNet) -> None:
    fake = await net.add_mcp("mcp.test", token=None)
    listing = await list_tools(URL, None)
    assert listing.ok and len(listing.tools) == 3
    assert fake.tokens_seen == {None}


async def test_list_tools_failures_are_told_apart(net: FakeNet) -> None:
    fake = await net.add_mcp("mcp.test", token=None)
    assert (await list_tools("https://mcp.test/ailleurs", None)).outcome == "not_mcp"
    fake.html = True
    assert (await list_tools(URL, None)).outcome == "not_mcp"
    fake.html = False
    fake.forced_status = 500
    assert (await list_tools(URL, None)).outcome == "not_mcp"
    fake.forced_status = None
    fake.huge = True
    assert (await list_tools(URL, None)).outcome == "too_large"
    assert (await list_tools("https://absent.test/mcp", None)).outcome == "unreachable"


async def test_slow_server_is_given_up_quickly(net: FakeNet) -> None:
    fake = await net.add_mcp("mcp.test", token=None)
    fake.hang = True
    started = asyncio.get_running_loop().time()
    listing = await list_tools(URL, None, max_seconds=0.3)
    assert listing.outcome == "unreachable"
    assert asyncio.get_running_loop().time() - started < 3


@pytest.mark.parametrize(
    "location",
    [
        "https://169.254.169.254/latest/meta-data/",
        "https://127.0.0.1/mcp",
        "http://interne.test/mcp",
        "https://ailleurs.test/mcp",
    ],
)
async def test_redirects_out_of_the_server_are_not_followed(net: FakeNet, location: str) -> None:
    fake = await net.add_mcp("mcp.test", token=None)
    await net.add_mcp("ailleurs.test", token=None)
    fake.redirect_to = location
    listing = await list_tools(URL, SecretValue(GOOD_TOKEN))
    assert listing.outcome == "redirect"
    # Aucune requête n'est partie ailleurs que vers le serveur saisi.
    assert net.requests
    assert all(httpx2.URL(r.split(" ", 1)[1]).host == "mcp.test" for r in net.requests)


async def test_our_own_requests_follow_no_redirect(net: FakeNet) -> None:
    fake = await net.add_mcp("mcp.test", token=None)
    await net.add_mcp("ailleurs.test", token=None)
    fake.redirect_to = "https://ailleurs.test/mcp"
    observation = Observation()
    async with outbound_client(observation) as http:
        response = await http.get(URL)
    assert response.status_code == 307
    assert observation.redirected
    assert net.requests_to("ailleurs.test") == []


async def test_response_size_is_bounded(net: FakeNet) -> None:
    fake = await net.add_mcp("mcp.test", token=None)
    fake.huge = True
    observation = Observation()
    async with outbound_client(observation, max_bytes=1000) as http:
        with pytest.raises(mcp_net.ResponseTooLargeError):
            await http.get(URL)
    assert observation.too_large


async def test_tools_are_read_page_by_page_up_to_a_limit(
    net: FakeNet, monkeypatch: pytest.MonkeyPatch
) -> None:
    many = [tool(f"outil_{i:02d}") for i in range(7)]
    await net.add_mcp("mcp.test", token=None, tools=many, page_size=2)
    listing = await list_tools(URL, None)
    assert [t.name for t in listing.tools] == [f"outil_{i:02d}" for i in range(7)]
    assert listing.truncated is False
    first = await list_tools(URL, None, first_page_only=True)
    assert len(first.tools) == 2
    monkeypatch.setattr(mcp_client, "MAX_PAGES", 2)
    cut = await list_tools(URL, None)
    assert (len(cut.tools), cut.truncated) == (4, True)
    monkeypatch.setattr(mcp_client, "MAX_PAGES", 10)
    monkeypatch.setattr(mcp_client, "MAX_TOOLS", 3)
    capped = await list_tools(URL, None)
    assert (len(capped.tools), capped.truncated) == (3, True)


async def test_tools_with_unusable_names_are_ignored_and_counted(net: FakeNet) -> None:
    tools = [tool("ok_tool"), tool("avec.point"), tool("avec espace"), tool("x" * 129)]
    await net.add_mcp("mcp.test", token=None, tools=tools)
    listing = await list_tools(URL, None)
    assert [t.name for t in listing.tools] == ["ok_tool"]
    assert listing.ignored == 3


async def test_the_token_is_never_logged_nor_shown(
    net: FakeNet, capsys: pytest.CaptureFixture[str]
) -> None:
    await net.add_mcp("mcp.test")
    secret = "jeton-a-ne-jamais-voir-9911"
    token = SecretValue(secret)
    refused = await list_tools(URL, token)
    accepted = await list_tools(URL, SecretValue(GOOD_TOKEN))
    await list_tools("https://absent.test/mcp?cle=dans-l-url", token)
    printed = capsys.readouterr()
    for text in (printed.out, printed.err, repr(refused), repr(accepted), repr(token)):
        assert secret not in text
        assert GOOD_TOKEN not in text
        # Les journaux ne gardent que l'hôte d'une URL saisie.
        assert "dans-l-url" not in text
