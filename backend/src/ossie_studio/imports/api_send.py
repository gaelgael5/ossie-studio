"""L'envoi gardé des imports par API (« API REST », « GraphQL ») : ticket 5172f09c.

L'adresse appelée est saisie par une personne et appelée **par le serveur** : c'est une
porte vers le réseau interne (SSRF). `execute` remplace ici celui d'urban-http, avec le
même contrat (`HttpRequestModel` → `ExecuteResult`), pour tenir six règles :

1. **adresses publiques seulement** : la connexion passe par le transport gardé des MCP
   supplémentaires (`companions/mcp_net.py`, `GuardedTransport`). Le nom est résolu une
   seule fois, par la garde ; **toutes** ses adresses doivent être publiques ; la
   connexion part vers l'adresse vérifiée, le nom restant celui du certificat TLS et de
   `Host`. Le contrôle se fait à la connexion : il vaut pour l'adresse de la requête, pour
   chaque page d'une pagination et pour l'adresse du jeton OAuth2 ;
2. **aucune redirection suivie** ;
3. **taille bornée pendant la lecture** du flux (`MAX_RESPONSE_BYTES`) ;
4. **un délai total** (`options.timeout_ms`) pour l'appel entier d'une page : résolution,
   jeton OAuth2, envoi et lecture compris ;
5. **pas de mandataire** pris dans l'environnement du serveur ;
6. le refus ne nomme que l'hôte **saisi**, jamais l'adresse résolue (elle renseignerait
   sur le réseau interne).

**Écart volontaire** avec le ticket cca4fc61 (« on va utiliser le package urban-http pour
faire les appels ») : `execute` d'urban-http résout le nom lui-même (urllib), lit le corps
entier (`resp.read()`), ne connaît qu'un délai par opération de socket et prend le
mandataire de l'environnement. urban-http reste ce qui **prépare** la requête
(`prepare_request` : en-tête d'authentification, clé d'API, corps) et ce qui lit la
réponse du point d'accès du jeton (`parse_token_response`, `TokenCache`) ; seul l'envoi
est fait ici. `contrats/url_fetch.py` a fait le même choix pour la lecture d'un contrat.

Une API sur un réseau privé n'est appelée que si l'administrateur d'Ossie l'a listée dans
le réglage « Adresses internes des imports par API » (décision de Gael du 11/12/2026,
`imports/internal_hosts.py`) : liste vide par défaut, donc règle stricte. La liste ne
change que la règle 1, adresse par adresse ; les autres règles valent toujours. Elle est
posée pour un appel par `admitting`, dans le fil de l'appel ; sans elle, rien n'est
admis. Aucune variable d'environnement ne lève ces règles. Les tests remplacent
`transport_factory`.
"""

from __future__ import annotations

import asyncio
import base64
import os
import socket
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx2
from urban_http import (
    AuthSpec,
    ExecuteResult,
    HttpRequestModel,
    HttpResponse,
    OAuth2TokenError,
    PreparedRequest,
    TokenCache,
    prepare_request,
)
from urban_http.oauth2 import (  # type: ignore[import-untyped]
    parse_token_response,
    token_cache_key,
)

from ossie_studio.companions import mcp_net
from ossie_studio.imports.internal_hosts import AdmittedHosts

# La réponse d'une API pèse ce qu'un fichier importé peut peser.
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
# La réponse d'un point d'accès de jeton : un petit objet JSON.
MAX_TOKEN_BYTES = 1024 * 1024
DEFAULT_TIMEOUT_S = 30.0
_USER_AGENT = "Ossie-Studio (import par API)"
_OAUTH2 = "oauth2-client-credentials"

Headers = list[tuple[str, str]]


class BlockedHostError(Exception):
    """L'hôte ne mène pas à une machine publique : aucune connexion n'a été ouverte.
    `host` est le nom saisi, jamais l'adresse résolue."""

    def __init__(self, host: str) -> None:
        super().__init__(host)
        self.host = host


class ResponseTooLargeError(Exception):
    """La réponse dépasse `limit` octets : sa lecture a été abandonnée."""

    def __init__(self, limit: int) -> None:
        super().__init__(str(limit))
        self.limit = limit


# Les adresses internes admises pour l'appel en cours (`admitting`) ; aucune par défaut.
_admitted: ContextVar[AdmittedHosts | None] = ContextVar("import_api_admitted", default=None)


def admitting[T](admitted: AdmittedHosts, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Lance `fn` avec la liste des adresses internes admises (réglage de l'administrateur,
    lu par l'appelant) : à passer à `asyncio.to_thread`, l'appel bloquant s'y fait et les
    connexions qu'il ouvre lisent la liste. Hors de cette enveloppe, rien n'est admis."""
    token = _admitted.set(admitted or None)
    try:
        return fn(*args, **kwargs)
    finally:
        _admitted.reset(token)


def _guarded_transport() -> httpx2.AsyncBaseTransport:
    return mcp_net.GuardedTransport(_admitted.get())


# Remplacé par les tests dont l'API est un faux serveur sur la boucle locale. Aucun
# réglage ne le change : en production, c'est toujours le transport gardé.
transport_factory: Callable[[], httpx2.AsyncBaseTransport] = _guarded_transport

# Les jetons OAuth2 obtenus, gardés en mémoire pour le processus (comme le faisait
# `execute` d'urban-http avec son propre cache).
_token_cache = TokenCache()


def _has(headers: Headers, name: str) -> bool:
    return any(n.lower() == name for n, _ in headers)


def _wire_headers(prepared: PreparedRequest) -> Headers:
    """Les en-têtes envoyés : ceux de la requête, et ce qu'urllib ajoutait de lui-même, pour
    que les imports déjà réglés partent comme avant."""
    headers = list(prepared.headers)
    if not _has(headers, "user-agent"):
        headers.append(("User-Agent", _USER_AGENT))
    if not _has(headers, "accept-encoding"):
        # Le corps est lu tel qu'il arrive, sans décompression : une réponse compressée
        # de quelques kilo-octets pourrait sinon se déployer bien au-delà de la borne.
        headers.append(("Accept-Encoding", "identity"))
    if prepared.body is not None and not _has(headers, "content-type"):
        # Le défaut d'urllib (et de `curl -d`) pour un corps sans type déclaré.
        headers.append(("Content-Type", "application/x-www-form-urlencoded"))
    return headers


def _blocked(exc: BaseException) -> bool:
    """La garde d'adresses a refusé la connexion (cause d'une erreur de transport)."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, mcp_net.BlockedAddressError):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def _cause(exc: BaseException) -> str:
    """Le motif d'un échec réseau : celui du système (« Connection refused », « Name or
    service not known ») quand la chaîne des causes en porte un, sinon le message de la
    bibliothèque. Jamais le texte de l'erreur du système elle-même : asyncio y écrit
    l'adresse résolue (« Connect call failed ('93.184.216.34', 443) »)."""
    found = ""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, socket.gaierror) and seen.strerror:
            found = seen.strerror
        elif isinstance(seen, OSError) and seen.errno:
            found = os.strerror(seen.errno)
        seen = seen.__cause__ or seen.__context__
    return found or str(exc) or type(exc).__name__


async def _read_bounded(response: httpx2.Response, max_bytes: int, *, head: bool) -> bytes:
    declared = response.headers.get("content-length", "")
    # La réponse à `HEAD` annonce la taille d'un corps qu'elle n'envoie pas.
    if not head and declared.isdigit() and int(declared) > max_bytes:
        raise ResponseTooLargeError(max_bytes)
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_raw():
        size += len(chunk)
        # Borne lue sur le flux, pas sur l'en-tête annoncé : un serveur peut mentir, ou
        # ne rien annoncer.
        if size > max_bytes:
            raise ResponseTooLargeError(max_bytes)
        chunks.append(chunk)
    return b"".join(chunks)


async def _exchange(
    client: httpx2.AsyncClient, prepared: PreparedRequest, deadline: float, max_bytes: int
) -> HttpResponse:
    """Un envoi et sa réponse lue en entier, avant `deadline` (horloge de la boucle).
    BlockedHostError : adresse non publique, aucune connexion ; ResponseTooLargeError ;
    TimeoutError ; ConnectionError (hôte injoignable, échange coupé) ; ValueError (adresse
    que le client HTTP ne sait pas lire)."""
    host = urlsplit(prepared.url).hostname or ""
    try:
        request = httpx2.Request(
            prepared.method, prepared.url, headers=_wire_headers(prepared), content=prepared.body
        )
    except httpx2.InvalidURL as exc:
        raise ValueError(str(exc)) from None
    try:
        # Le délai total : la borne par opération de socket du client ne suffit pas (un
        # serveur qui envoie un octet de temps en temps ne la dépasse jamais).
        async with asyncio.timeout_at(deadline):
            response = await client.send(request, stream=True)
            try:
                body = await _read_bounded(response, max_bytes, head=prepared.method == "HEAD")
            finally:
                await response.aclose()
    except httpx2.TimeoutException:
        raise TimeoutError from None
    except httpx2.TransportError as exc:
        if _blocked(exc):
            raise BlockedHostError(host) from None
        raise ConnectionError(_cause(exc)) from None
    except mcp_net.BlockedAddressError:
        raise BlockedHostError(host) from None
    return HttpResponse(
        status=response.status_code,
        reason=response.reason_phrase,
        # Les noms tels que le serveur les a écrits (`.raw`), comme les rendait urllib.
        headers=[(n.decode("latin-1"), v.decode("latin-1")) for n, v in response.headers.raw],
        body=body,
        url=prepared.url,
    )


def _token_request(auth: AuthSpec) -> PreparedRequest:
    """La demande de jeton (RFC 6749, flux « client credentials »), telle que la construit
    `_fetch_token` d'urban-http — reprise ici parce que cette fonction envoie elle-même, par
    urllib, hors de la garde."""
    form: Headers = [("grant_type", "client_credentials")]
    if auth.scope:
        form.append(("scope", auth.scope))
    if auth.audience:
        form.append(("audience", auth.audience))
    headers: Headers = [
        ("Content-Type", "application/x-www-form-urlencoded"),
        ("Accept", "application/json"),
    ]
    if (auth.client_auth or "basic") == "body":
        form += [("client_id", auth.client_id or ""), ("client_secret", auth.client_secret or "")]
    else:
        pair = f"{auth.client_id or ''}:{auth.client_secret or ''}".encode()
        headers.append(("Authorization", "Basic " + base64.b64encode(pair).decode("ascii")))
    return PreparedRequest(
        url=auth.token_url or "", method="POST", headers=headers, body=urlencode(form).encode()
    )


async def _new_token(client: httpx2.AsyncClient, auth: AuthSpec, deadline: float) -> str:
    """Demande un jeton au point d'accès et le garde en cache. L'adresse du jeton passe par
    la même garde que celle de l'API : vers une adresse non publique, BlockedHostError, et
    le secret du client ne part pas. Les autres échecs : OAuth2TokenError (codes stables
    d'urban-http, traduits par `rest.token_error`)."""
    try:
        response = await _exchange(client, _token_request(auth), deadline, MAX_TOKEN_BYTES)
    except TimeoutError:
        raise OAuth2TokenError("oauth2_token_unreachable", detail="délai dépassé") from None
    except ResponseTooLargeError:
        raise OAuth2TokenError(
            "oauth2_token_invalid_response", detail="réponse trop lourde"
        ) from None
    except (OSError, ValueError) as exc:
        raise OAuth2TokenError("oauth2_token_unreachable", detail=str(exc)) from None
    found: tuple[str, float | None] = parse_token_response(response.status, response.body)
    _token_cache.set(token_cache_key(auth), *found)
    return found[0]


def _with_bearer(prepared: PreparedRequest, token: str) -> PreparedRequest:
    headers = [(n, v) for n, v in prepared.headers if n.lower() != "authorization"]
    headers.append(("Authorization", f"Bearer {token}"))
    return PreparedRequest(prepared.url, prepared.method, headers, prepared.body, prepared.issues)


async def _execute(model: HttpRequestModel, max_bytes: int) -> ExecuteResult:
    prepared = prepare_request(model)
    timeout = model.options.timeout_ms / 1000 if model.options.timeout_ms else DEFAULT_TIMEOUT_S
    deadline = asyncio.get_running_loop().time() + timeout
    oauth = model.auth if model.auth is not None and model.auth.kind == _OAUTH2 else None
    if oauth is not None and _has(prepared.headers, "authorization"):
        oauth = None
    access_token: str | None = None
    async with httpx2.AsyncClient(
        transport=transport_factory(),
        follow_redirects=False,
        # Un mandataire déclaré dans l'environnement du serveur ne doit ni recevoir ni
        # détourner un appel choisi par une personne.
        trust_env=False,
        timeout=httpx2.Timeout(timeout),
    ) as client:
        from_cache = False
        if oauth is not None:
            access_token = _token_cache.get(token_cache_key(oauth))
            from_cache = access_token is not None
            if access_token is None:
                access_token = await _new_token(client, oauth, deadline)
            prepared = _with_bearer(prepared, access_token)
        response = await _exchange(client, prepared, deadline, max_bytes)
        if response.status == 401 and oauth is not None and from_cache:
            # Jeton du cache peut-être périmé : jeté, redemandé une fois, l'appel rejoué
            # une fois (règle d'urban-http). Un second 401 est rendu tel quel.
            _token_cache.discard(token_cache_key(oauth))
            access_token = await _new_token(client, oauth, deadline)
            prepared = _with_bearer(prepared, access_token)
            response = await _exchange(client, prepared, deadline, max_bytes)
    return ExecuteResult(
        response=response, attempts=1, issues=list(prepared.issues), access_token=access_token
    )


def execute(model: HttpRequestModel) -> ExecuteResult:
    """Fait l'appel décrit, sous la garde du module. Bloquant : à lancer dans un fil
    (`asyncio.to_thread`), jamais depuis la boucle du serveur. Lève BlockedHostError,
    ResponseTooLargeError, TimeoutError, OAuth2TokenError, OSError ou ValueError, que
    `rest.send` traduit en refus nommés."""
    return asyncio.run(_execute(model, MAX_RESPONSE_BYTES))
