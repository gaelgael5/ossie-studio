"""Lecture d'un contrat par son URL, côté serveur (ticket docflow 88b24cc4, epic
« Contrats — version par URL et schémas complémentaires d'opération »).

Gael : « parfois le lien que j'ai c'est un lien vers un swagger [...] je veux pouvoir
référencer l'url du swagger et faire un appel pour intégrer le contrat ».

L'URL est saisie par une personne et lue **par le serveur** : c'est une porte vers le
réseau interne (SSRF). Règles appliquées ici, chacune à son point d'application :

- `http` ou `https` seulement, un hôte, ni identifiant ni mot de passe dans l'URL ;
- l'hôte est résolu ici et **chaque** adresse doit être publique (`is_global`) : ni
  boucle locale, ni réseau privé, ni lien local (169.254.169.254, métadonnées des
  hébergeurs), ni partagé (100.64/10), ni multicast. La connexion part ensuite **vers
  l'adresse vérifiée** (le nom ne se résout pas une seconde fois : pas de « DNS
  rebinding »), le nom restant celui du certificat TLS (`sni_hostname`) et de `Host` ;
- aucune redirection suivie par la bibliothèque : chacune est revérifiée ici, au plus
  `MAX_REDIRECTS` ; une redirection vers une adresse refusée n'est pas suivie et se lit
  comme un contrat protégé (on propose « Ouvrir » dans le navigateur) ;
- taille bornée en lisant le flux (`max_bytes`), délai total borné (`TIMEOUT_S`, DNS et
  redirections compris) ; aucun cookie, aucun en-tête d'authentification, pas de proxy
  pris dans l'environnement.

**Écart volontaire** avec le ticket, qui demandait le paquet urban-http des imports « API
REST » : urban-http lit le corps entier (`resp.read()`) sans borne de taille ni délai
total, et résout le nom lui-même. Ces trois bornes étant la protection, l'appel passe par
httpx (déjà une dépendance), en flux. Les refus nommés reprennent ceux des imports.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import unquote, urljoin, urlsplit

import httpx
import structlog

log = structlog.get_logger(__name__)

TIMEOUT_S = 20.0
# Une adresse qui ne répond pas ne doit pas manger tout `TIMEOUT_S` avant qu'on essaie la
# suivante (ticket 98601858) ; le délai total reste celui de `fetch`.
CONNECT_TIMEOUT_S = 5.0
MAX_ADDRESSES = 4
MAX_REDIRECTS = 5
MAX_URL = 2000
_REDIRECTS = (301, 302, 303, 307, 308)
# Ce qu'on accepte de lire : les formes d'un contrat, et la page Swagger UI.
_ACCEPT = (
    "application/json, application/yaml, text/yaml, application/xml, text/xml, "
    "text/plain, text/html;q=0.8, */*;q=0.5"
)
_USER_AGENT = "Ossie-Studio (lecture d'un contrat)"

Resolver = Callable[[str, int], Awaitable[list[str]]]
ClientFactory = Callable[[], httpx.AsyncClient]


class UrlFetchError(Exception):
    """Un refus nommé : `code` stable (registre `errors.py`), `detail` pour le message."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Answer:
    """Une réponse 2xx lue en entier : l'URL finale (après redirections vérifiées), le
    type annoncé et le corps."""

    url: str
    content_type: str
    body: bytes


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UrlFetchError("contract_url_unreachable", f"{host} : {exc.strerror}") from None
    except UnicodeError:
        # Nom que l'encodage idna refuse (label vide ou trop long) : une faute de saisie,
        # pas une panne réseau (ticket d0290bb2). `check_url` l'écarte déjà ; ceci couvre
        # un appelant qui ne serait pas passé par elle.
        raise UrlFetchError("contract_url_invalid", host[:200]) from None
    # IPv4 d'abord, puis ordre stable (ticket 98601858). Le tri de chaînes plaçait
    # `2001:…` avant `51.…` : sur un serveur sans IPv6, seule l'IPv6 était tentée.
    return sorted({str(info[4][0]) for info in infos}, key=lambda a: (":" in a, a))


def _default_client() -> httpx.AsyncClient:
    # `trust_env=False` : un proxy déclaré dans l'environnement du serveur ne doit pas
    # recevoir (ni détourner) une lecture choisie par une personne.
    return httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=TIMEOUT_S)


def check_url(url: str) -> str:
    """L'URL nettoyée si elle est de la forme acceptée ; UrlFetchError
    « contract_url_invalid » sinon. Ne dit rien de l'adresse (voir `_public_addresses`)."""
    text = url.strip()
    # Le détail du refus est rendu à l'écran : jamais l'identifiant ni le mot de passe
    # qu'une URL refusée porterait (ticket 3ca21178).
    shown = masked_url(text)[:200]
    try:
        parts = urlsplit(text)
        port = parts.port
        # Un nom que l'encodage idna refuse (label vide, plus de 63 caractères) faisait
        # lever la résolution plus loin, en erreur 500 (ticket d0290bb2). UnicodeError
        # est une ValueError.
        (parts.hostname or "").encode("idna")
        # httpx relit l'URL dans `_pinned`, avec sa propre règle IDNA (plus stricte :
        # `☃.exemple.test`, espace de largeur nulle, A-label faux) : ce qu'il refuserait
        # là, en InvalidURL ou IDNAError non rattrapée (500), est refusé ici. `.host`
        # décode le nom : un A-label faux ne lève qu'à ce moment.
        _ = httpx.URL(text).host
    except (ValueError, httpx.InvalidURL):
        raise UrlFetchError("contract_url_invalid", shown) from None
    if (
        len(text) > MAX_URL
        or parts.scheme not in ("http", "https")
        or not parts.hostname
        # Un identifiant dans l'URL serait écrit dans contrat.yaml : interdit (ticket).
        or parts.username is not None
        or parts.password is not None
        or (port is not None and not 0 < port < 65536)
        # Caractère de contrôle (tabulation collée, `\x01`…) : `urlsplit` le tolère ou
        # le retire, httpx le refuse ensuite par une InvalidURL non rattrapée, en 500
        # (ticket d0290bb2).
        or _CONTROL.search(text) is not None
    ):
        raise UrlFetchError("contract_url_invalid", shown)
    return text


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def is_acceptable_url(url: str) -> bool:
    """L'URL a la forme que `check_url` accepte. Sert à l'URL gardée par une version
    déposée (ticket 3ca21178) : même règle qu'à la lecture, sans juger l'adresse — le
    serveur ne lit pas cette URL (portail SSO interne ouvert dans le navigateur)."""
    try:
        check_url(url)
    except UrlFetchError:
        return False
    return True


# L'identifiant d'une URL : entre `//` et le dernier `@` avant le chemin.
_USERINFO = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/?#]*@")


# Paramètres d'URL qui ressemblent à un jeton : leur valeur est masquée à l'affichage
# (décision de Gael, ticket 3ca21178). Noms comparés sans la casse, `-` lu comme `_`.
# Liste exacte d'abord : les noms courants des API (clé d'API, jeton OAuth, signature
# d'URL Azure SAS `sig`, mot de passe passé en clair).
TOKEN_PARAMS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "auth",
        "auth_token",
        "key",
        "apikey",
        "api_key",
        "sig",
        "signature",
        "secret",
        "client_secret",
        "password",
        "passwd",
        "pwd",
    }
)
# Puis par la fin du nom, pour les variantes de fournisseur (`subscription-key` d'Azure
# APIM, `X-Amz-Security-Token` et `X-Amz-Signature` d'une URL AWS présignée). « key » ne
# compte qu'après un `_` : `monkey` ou `keyword` ne sont pas des jetons.
TOKEN_PARAM_SUFFIXES = ("_key", "token", "secret", "password", "signature")
# Une partie `nom=valeur` de la requête ou du fragment (séparées par `&` ou `;`).
_PARAM = re.compile(r"(?P<sep>^|[?#&;])(?P<name>[^=&;#?]+)=(?P<value>[^&;#]*)")


def _looks_like_token(name: str) -> bool:
    folded = unquote(name).strip().casefold().replace("-", "_")
    return folded in TOKEN_PARAMS or folded.endswith(TOKEN_PARAM_SUFFIXES)


def _mask_param(match: re.Match[str]) -> str:
    if not match["value"] or not _looks_like_token(match["name"]):
        return match[0]
    return f"{match['sep']}{match['name']}=***"


def masked_url(url: str) -> str:
    """L'URL sans identifiant ni mot de passe (`***@`), et sans la valeur des paramètres
    qui ressemblent à un jeton (`token=***`), pour l'afficher ou la journaliser.

    Par expression et non par `urlsplit` : elle doit marcher sur une URL mal formée.
    Décision de Gael (ticket 3ca21178) : masquée à l'écran **et** pour l'agent, mais rien
    n'est réécrit dans Git — le manifeste garde l'URL telle qu'elle a été saisie (une
    lecture qui rendrait l'URL masquée ferait réécrire `***` au prochain enregistrement)."""
    without_userinfo = _USERINFO.sub(r"\1***@", url)
    start = min((i for i in (without_userinfo.find("?"), without_userinfo.find("#")) if i >= 0),
                default=-1)  # fmt: skip
    if start < 0:
        return without_userinfo
    head, tail = without_userinfo[:start], without_userinfo[start:]
    return head + _PARAM.sub(_mask_param, tail)


def is_public_address(address: str) -> bool:
    """Vrai pour une adresse routable sur Internet. Une IPv6 qui embarque une IPv4
    (`::ffff:10.0.0.1`) est jugée sur l'IPv4 : sinon elle contournerait la règle."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


async def _public_addresses(url: str, resolver: Resolver, *, redirected: bool) -> list[str]:
    """Les adresses de l'hôte, toutes publiques ; sinon UrlFetchError
    « contract_url_forbidden » pour l'URL saisie, « contract_url_protected » pour la
    cible d'une redirection (un portail SSO d'entreprise renvoie souvent vers son réseau :
    la personne l'ouvre dans son navigateur, le serveur ne la suit pas). Un nom qui mêle
    public et privé est refusé en entier : on ne choisit pas l'adresse pour l'attaquant."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        addresses = await resolver(host, port)
    if not addresses or not all(is_public_address(a) for a in addresses):
        raise UrlFetchError(
            "contract_url_protected" if redirected else "contract_url_forbidden", host
        )
    return addresses


def _pinned(url: str, address: str) -> tuple[httpx.URL, dict[str, str], dict[str, str]]:
    """La requête vers l'adresse vérifiée : l'URL avec l'adresse à la place du nom, `Host`
    et le nom TLS gardant le nom d'origine (le certificat est vérifié pour lui)."""
    original = httpx.URL(url)
    target = original.copy_with(host=address)
    host_header = original.netloc.decode("ascii")
    extensions = {"sni_hostname": original.host} if original.scheme == "https" else {}
    return target, {"Host": host_header}, extensions


async def _one_request(
    client: httpx.AsyncClient, url: str, address: str, max_bytes: int
) -> tuple[int, str, str, bytes]:
    target, host, extensions = _pinned(url, address)
    headers = {"Accept": _ACCEPT, "User-Agent": _USER_AGENT, **host}
    timeout = httpx.Timeout(TIMEOUT_S, connect=CONNECT_TIMEOUT_S)
    request = client.build_request(
        "GET", target, headers=headers, extensions=extensions, timeout=timeout
    )
    response = await client.send(request, stream=True)
    try:
        if response.status_code in _REDIRECTS:
            return response.status_code, response.headers.get("location", ""), "", b""
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > max_bytes:
            raise UrlFetchError("contract_file_too_large", str(max_bytes))
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            # Borne lue sur le flux, pas sur l'en-tête annoncé : un serveur peut mentir.
            if size > max_bytes:
                raise UrlFetchError("contract_file_too_large", str(max_bytes))
            chunks.append(chunk)
        content_type = response.headers.get("content-type", "")
        return response.status_code, "", content_type, b"".join(chunks)
    finally:
        await response.aclose()


async def _first_answer(
    client: httpx.AsyncClient, url: str, addresses: list[str], max_bytes: int
) -> tuple[int, str, str, bytes]:
    """La réponse de la première adresse vérifiée qui accepte la connexion (ticket
    98601858). Seul un échec de connexion fait passer à la suivante : une réponse, même
    401 ou 500, est celle de l'hôte. Toutes ces adresses ont été jugées publiques avant le
    premier essai (`_public_addresses`), et chaque essai vise l'adresse, jamais le nom :
    laisser httpx résoudre le nom pour profiter de son repli rouvrirait le « DNS
    rebinding »."""
    tried = addresses[:MAX_ADDRESSES]
    for address in tried[:-1]:
        try:
            return await _one_request(client, url, address, max_bytes)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            continue
    return await _one_request(client, url, tried[-1], max_bytes)


async def _follow(
    url: str, max_bytes: int, resolver: Resolver, client_factory: ClientFactory
) -> Answer:
    current = check_url(url)
    async with client_factory() as client:
        for hop in range(MAX_REDIRECTS + 1):
            addresses = await _public_addresses(current, resolver, redirected=hop > 0)
            status, location, content_type, body = await _first_answer(
                client, current, addresses, max_bytes
            )
            if status in _REDIRECTS:
                current = _redirect_target(current, location)
                continue
            _judge_status(status, current)
            return Answer(current, content_type, body)
    raise UrlFetchError("contract_url_redirects", str(MAX_REDIRECTS))


def _redirect_target(current: str, location: str) -> str:
    """La cible d'une redirection, si elle est de forme acceptée. Une cible refusée
    (autre schéma, identifiant dans l'URL) se lit comme un portail : « Ouvrir »."""
    if not location:
        raise UrlFetchError("contract_url_protected", current)
    try:
        return check_url(urljoin(current, location))
    # ValueError : `urljoin` sur un `Location` mal formé (crochet non fermé), envoyé par
    # le serveur distant (ticket d0290bb2).
    except (UrlFetchError, ValueError):
        raise UrlFetchError("contract_url_protected", current) from None


def _judge_status(status: int, url: str) -> None:
    # 401 / 403 : un portail SSO ou une authentification ; Ossie ne s'y connecte pas
    # (piste écartée par le ticket), la personne ouvre l'URL dans son navigateur.
    if status in (401, 403, 407):
        raise UrlFetchError("contract_url_protected", url)
    if not 200 <= status < 300:
        raise UrlFetchError("contract_url_status", str(status))


async def fetch(
    url: str,
    max_bytes: int,
    *,
    resolver: Resolver = system_resolver,
    client_factory: ClientFactory = _default_client,
) -> Answer:
    """Lit l'URL (redirections vérifiées comprises) et rend la réponse 2xx. UrlFetchError :
    URL invalide, adresse refusée, injoignable, délai dépassé, trop lourd, protégée
    (401/403, redirection vers une adresse ou une forme refusée), autre statut."""
    started = time.monotonic()
    # La forme d'abord (ticket d0290bb2) : `urlsplit` lève sur un crochet mal fermé, et
    # cette ligne précédait le contrôle fait dans `_follow` (erreur 500).
    host = urlsplit(check_url(url)).hostname or ""
    try:
        async with asyncio.timeout(TIMEOUT_S):
            answer = await _follow(url, max_bytes, resolver, client_factory)
    except TimeoutError:
        raise UrlFetchError("contract_url_timeout", str(int(TIMEOUT_S))) from None
    except httpx.TimeoutException:
        raise UrlFetchError("contract_url_timeout", str(int(TIMEOUT_S))) from None
    except httpx.HTTPError as exc:
        log.info("contract_url_unreachable", host=host, cause=type(exc).__name__)
        raise UrlFetchError("contract_url_unreachable", host) from None
    # Journal : hôte, taille et durée ; jamais le chemin ni les paramètres (un lien
    # partagé peut porter un jeton dans sa requête).
    log.info(
        "contract_url_read",
        host=host,
        bytes=len(answer.body),
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return answer
