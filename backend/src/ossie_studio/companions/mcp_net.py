"""Appels sortants vers l'adresse d'un MCP supplémentaire (ticket e1c4c9ae).

L'adresse d'un MCP est saisie par une personne : c'est donc le serveur d'Ossie-studio
qui appelle une adresse choisie par un tiers. Tout appel de ce genre — sonde à la
proposition, lecture des outils, vérification d'un accès, découverte et échange OAuth —
passe par ce module, qui tient quatre règles :

1. **HTTPS seulement**, et une URL sans identifiants (`clean_url`) ;
2. **adresses publiques seulement** : le nom est résolu ici, la connexion part vers
   l'adresse vérifiée (jamais vers une seconde résolution), et **toutes** les adresses
   du nom doivent être publiques — sont refusées la boucle locale, les réseaux privés,
   le lien local (dont les métadonnées de nuage, 169.254.169.254), le NAT d'opérateur,
   et leurs formes IPv6 (adresses IPv4 enrobées comprises). Le contrôle se fait à la
   connexion : il vaut pour chaque requête, redirection comprise ;
3. **pas de redirection** : nos propres requêtes n'en suivent aucune ; le client MCP ne
   suit que celles qui restent dans l'origine du serveur, et elles repassent par la
   règle 2 ;
4. **délais courts et réponses bornées**.

Les réglages de mandataire de l'environnement sont ignorés : la connexion part
directement, pour que l'adresse contrôlée soit bien celle qui est jointe.

Limite : ces règles valent pour les appels faits **par ce serveur**. Dans une session,
c'est le moteur du compagnon qui appelle le MCP ; il reçoit l'URL validée, pas notre
transport.

Les tests remplacent `transport_factory` par de faux serveurs en mémoire : il n'existe
ni réglage ni variable d'environnement pour lever ces règles. Les imports par API
réutilisent la garde avec une liste d'adresses internes admises par l'administrateur
(`admitted`, ticket 5172f09c, `imports/internal_hosts.py`) ; les MCP n'en ont aucune.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

import httpcore2
import httpx2

URL_MAX = 500
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 10.0
# Une liste d'outils fait quelques dizaines de kilo-octets ; au-delà de cette taille,
# la réponse est abandonnée plutôt que lue.
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

# Refus d'une URL saisie (codes d'erreur de l'API, `errors.py`).
URL_REQUIRED = "companion_mcp_url_required"
URL_TOO_LONG = "companion_mcp_url_too_long"
URL_NOT_HTTPS = "companion_mcp_url_not_https"
URL_INVALID = "companion_mcp_url_invalid"

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# Préfixe NAT64 : les 32 derniers bits sont une adresse IPv4.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class Admission(Protocol):
    """Des adresses non publiques qu'un appelant admet (imports par API, ticket 5172f09c)."""

    def admits(self, host: str, address: IpAddress) -> bool: ...


class McpUrlError(ValueError):
    """L'URL saisie n'est pas celle d'un MCP distant acceptable ; `code` dit pourquoi."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class BlockedAddressError(httpcore2.ConnectError):
    """Le nom désigne une adresse qui n'est pas publique : aucune connexion n'est faite."""


class ResponseTooLargeError(httpx2.TransportError):
    """La réponse dépasse la taille admise : elle est abandonnée."""


def clean_url(raw: str) -> str:
    """L'URL d'un MCP distant, vérifiée et mise en forme ; lève `McpUrlError`.

    HTTPS seulement, un nom d'hôte, pas d'identifiants dans l'URL (ils finiraient en
    clair dans la base et les écrans), pas de fragment."""
    text = raw.strip()
    if not text:
        raise McpUrlError(URL_REQUIRED)
    if len(text) > URL_MAX:
        raise McpUrlError(URL_TOO_LONG)
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text) or "\\" in text:
        raise McpUrlError(URL_INVALID)
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise McpUrlError(URL_INVALID) from None
    if parts.scheme.lower() != "https":
        raise McpUrlError(URL_NOT_HTTPS if "://" in text else URL_INVALID)
    if not host or parts.username is not None or parts.password is not None or parts.fragment:
        raise McpUrlError(URL_INVALID)
    try:
        host = host.encode("idna").decode("ascii").lower() if not _is_ip(host) else host.lower()
    except UnicodeError:
        raise McpUrlError(URL_INVALID) from None
    if port == 0:
        raise McpUrlError(URL_INVALID)
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != 443:
        netloc += f":{port}"
    return urlunsplit(("https", netloc, parts.path, parts.query, ""))


def url_key(url: str) -> str:
    """Forme comparable d'une URL déjà passée par `clean_url` : deux saisies du même
    serveur (avec ou sans barre finale) ont la même clé."""
    parts = urlsplit(url)
    return urlunsplit(("https", parts.netloc, parts.path.rstrip("/"), parts.query, ""))


def host_of(url: str) -> str:
    """Le nom d'hôte seul : ce que les journaux gardent d'une URL saisie."""
    return urlsplit(url).hostname or ""


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def is_public_address(address: IpAddress) -> bool:
    """Vrai pour une adresse routée sur l'Internet public, et elle seule."""
    if isinstance(address, ipaddress.IPv6Address):
        # Une adresse IPv4 enrobée vaut ce que vaut l'adresse IPv4 : `::ffff:127.0.0.1`
        # est la boucle locale.
        if address.ipv4_mapped is not None:
            return is_public_address(address.ipv4_mapped)
        if address.sixtofour is not None:
            return is_public_address(address.sixtofour)
        if address in _NAT64:
            return is_public_address(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
        if address.teredo is not None or address.is_site_local:
            return False
    return address.is_global and not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


async def resolve_public(host: str, port: int, admitted: Admission | None = None) -> list[str]:
    """Les adresses du nom, toutes publiques ; lève `BlockedAddressError` si une seule
    ne l'est pas (un nom qui répond à la fois une adresse publique et une adresse
    interne est refusé en entier), `httpcore2.ConnectError` si le nom ne se résout pas.

    `admitted` : adresses non publiques admises pour CE nom (`admits(host, adresse)`) ;
    la règle « toutes les adresses » demeure, chacune publique ou admise."""
    try:
        literal: IpAddress | None = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        found: list[IpAddress] = [literal]
    else:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
        except (OSError, UnicodeError) as exc:
            raise httpcore2.ConnectError("name resolution failed") from exc
        found = []
        for info in infos:
            try:
                # Une adresse IPv6 peut porter une zone (« %eth0 ») : elle est retirée.
                found.append(ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]))
            except ValueError:
                raise BlockedAddressError("unreadable address") from None
    if not found:
        raise httpcore2.ConnectError("name resolution failed")
    if not all(
        is_public_address(address) or (admitted is not None and admitted.admits(host, address))
        for address in found
    ):
        raise BlockedAddressError("address is not public")
    return [str(address) for address in dict.fromkeys(found)]


class GuardedBackend(httpcore2.AsyncNetworkBackend):
    """Ouvre les connexions vers une adresse vérifiée, jamais vers un nom : la résolution
    faite ici est la seule (pas de seconde résolution qui répondrait autre chose)."""

    def __init__(self, admitted: Admission | None = None) -> None:
        self._inner = httpcore2.AnyIOBackend()
        self._admitted = admitted

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 — signature imposée par httpcore
        local_address: str | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        addresses = await resolve_public(host, port, self._admitted)
        return await self._inner.connect_tcp(
            addresses[0],
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 — signature imposée par httpcore
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        raise BlockedAddressError("unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class GuardedTransport(httpx2.AsyncHTTPTransport):
    """Le transport de production : connexion directe (aucun mandataire), certificat
    vérifié sur le nom demandé, adresse contrôlée par `GuardedBackend` (avec les adresses
    internes `admitted`, imports par API seulement)."""

    def __init__(self, admitted: Admission | None = None) -> None:
        super().__init__(trust_env=False)
        self._pool = httpcore2.AsyncConnectionPool(
            ssl_context=httpx2.create_ssl_context(trust_env=False),
            max_connections=10,
            max_keepalive_connections=0,
            http1=True,
            http2=False,
            retries=0,
            network_backend=GuardedBackend(admitted),
        )


def _production_transport() -> httpx2.AsyncBaseTransport:
    return GuardedTransport()


# Remplacé par les tests (faux serveurs en mémoire). Aucun réglage ne le change.
transport_factory: Callable[[], httpx2.AsyncBaseTransport] = _production_transport


@dataclass
class Observation:
    """Ce qu'un échange a montré, quand le client MCP ne le dit pas lui-même (il rend la
    même erreur pour un refus d'accès et pour une panne)."""

    statuses: list[int] = field(default_factory=list)
    # En-tête `WWW-Authenticate` du dernier refus d'accès (401) : point de départ de la
    # découverte OAuth.
    www_authenticate: str = ""
    blocked: bool = False
    too_large: bool = False
    connect_failed: bool = False
    timed_out: bool = False

    @property
    def denied(self) -> bool:
        return any(status in (401, 403) for status in self.statuses)

    @property
    def redirected(self) -> bool:
        return any(300 <= status < 400 for status in self.statuses)

    @property
    def answered(self) -> bool:
        return bool(self.statuses)


class _BoundedStream(httpx2.AsyncByteStream):
    def __init__(self, inner: httpx2.AsyncByteStream, observation: Observation, limit: int):
        self._inner = inner
        self._observation = observation
        self._limit = limit

    async def __aiter__(self) -> AsyncIterator[bytes]:
        read = 0
        async for chunk in self._inner:
            read += len(chunk)
            if read > self._limit:
                self._observation.too_large = True
                raise ResponseTooLargeError("response too large")
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()


class ObservingTransport(httpx2.AsyncBaseTransport):
    """Enveloppe le transport : refuse ce qui n'est pas HTTPS, note les statuts reçus,
    et borne la taille de chaque réponse."""

    def __init__(
        self,
        inner: httpx2.AsyncBaseTransport,
        observation: Observation,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        self._inner = inner
        self._observation = observation
        self._max_bytes = max_bytes

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.scheme != "https":
            self._observation.blocked = True
            raise httpx2.UnsupportedProtocol("only https is allowed")
        try:
            response = await self._inner.handle_async_request(request)
        except httpx2.TimeoutException:
            self._observation.timed_out = True
            raise
        except httpx2.TransportError as exc:
            if isinstance(exc.__cause__, BlockedAddressError):
                self._observation.blocked = True
            else:
                self._observation.connect_failed = True
            raise
        except BlockedAddressError:
            self._observation.blocked = True
            raise
        self._observation.statuses.append(response.status_code)
        if response.status_code == 401:
            self._observation.www_authenticate = response.headers.get("www-authenticate", "")
        assert isinstance(response.stream, httpx2.AsyncByteStream)
        response.stream = _BoundedStream(response.stream, self._observation, self._max_bytes)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


@asynccontextmanager
async def outbound_client(
    observation: Observation | None = None,
    headers: Mapping[str, str] | None = None,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> AsyncIterator[httpx2.AsyncClient]:
    """Un client HTTP pour une adresse saisie par un utilisateur : transport gardé,
    aucune redirection suivie, délais courts, réponses bornées, mandataire ignoré."""
    transport = ObservingTransport(transport_factory(), observation or Observation(), max_bytes)
    async with httpx2.AsyncClient(
        transport=transport,
        headers=dict(headers or {}),
        timeout=httpx2.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        yield client
