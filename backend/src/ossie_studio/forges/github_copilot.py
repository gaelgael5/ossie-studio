"""Vérification du jeton GitHub d'une personne avant d'ouvrir une session Copilot.

Faite par Ossie-studio et non laissée au moteur : le moteur rend une seule erreur
générique (« Failed to fetch Copilot user info ») pour tous les cas, alors que
l'écran doit dire à la personne si elle doit relier à nouveau son compte ou
obtenir une licence (codes distincts, critère du ticket d990a3d2).

Rangé dans `forges/` : c'est ici, et seulement ici, qu'Ossie-studio parle à l'API
d'une forge (règle gardée par `test_aucun_service_n_appelle_l_api_d_une_forge_en_direct`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from ossie_studio.companions import errors
from ossie_studio.companions.errors import CompanionError
from ossie_studio.crypto import SecretValue

log = structlog.get_logger(__name__)

GITHUB_API = "https://api.github.com"
# API publique et documentée : un jeton refusé ici est révoqué (ou invalide).
_USER = f"{GITHUB_API}/user"
# Point d'entrée interne interrogé par le moteur Copilot lui-même au démarrage
# d'une session : c'est lui qui dit si le compte a une licence. Non documenté,
# donc lu prudemment : seuls 403/404 valent « sans licence ».
_COPILOT_USER = f"{GITHUB_API}/copilot_internal/user"
_NO_LICENSE_STATUSES = frozenset({403, 404})


async def check_copilot_access(
    http_factory: Callable[[], httpx.AsyncClient], token: SecretValue
) -> str:
    """Rend le login GitHub du jeton s'il ouvre Copilot ; sinon lève le refus nommé."""
    headers = {
        "Authorization": f"Bearer {token.reveal()}",
        "Accept": "application/vnd.github+json",
    }
    try:
        async with http_factory() as http:
            user = await http.get(_USER, headers=headers)
            if user.status_code == 401:
                raise CompanionError(errors.COMPANION_TOKEN_REVOKED)
            _expect_ok(user, "user")
            login = str(user.json().get("login", ""))
            copilot = await http.get(_COPILOT_USER, headers=headers)
    except httpx.HTTPError as exc:
        log.warning("companion_github_unreachable", error=type(exc).__name__)
        raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE) from exc
    if copilot.status_code == 401:
        raise CompanionError(errors.COMPANION_TOKEN_REVOKED)
    if copilot.status_code in _NO_LICENSE_STATUSES:
        raise CompanionError(errors.COMPANION_NO_LICENSE)
    _expect_ok(copilot, "copilot_user")
    return login


def _expect_ok(response: httpx.Response, step: str) -> None:
    if not response.is_success:
        log.warning("companion_github_unexpected", step=step, status=response.status_code)
        raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE)


# --- Liaison du compte par l'application OAuth GitHub (ticket 97a9e0c6) ------------------

GITHUB_WEB = "https://github.com"
_AUTHORIZE = f"{GITHUB_WEB}/login/oauth/authorize"
_ACCESS_TOKEN = f"{GITHUB_WEB}/login/oauth/access_token"
# Aucun droit sur les dépôts : Copilot n'a besoin que de l'identité de la personne.
_SCOPE = "read:user"


@dataclass(frozen=True)
class GitHubGrant:
    token: SecretValue
    # Secondes de validité ; None : jeton sans échéance (application OAuth classique).
    expires_in: int | None
    # Application OAuth qui fait expirer les jetons (ticket b0c3d25b) : de quoi obtenir le
    # jeton suivant sans la personne, valable `refresh_expires_in` secondes. None sinon.
    refresh_token: SecretValue | None = field(default=None, repr=False)
    refresh_expires_in: int | None = None


def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    query = urlencode(
        {"client_id": client_id, "redirect_uri": redirect_uri, "scope": _SCOPE, "state": state}
    )
    return f"{_AUTHORIZE}?{query}"


async def exchange_code(
    http_factory: Callable[[], httpx.AsyncClient],
    client_id: str,
    client_secret: SecretValue,
    code: str,
    redirect_uri: str,
) -> GitHubGrant:
    """Échange le code de retour contre le jeton de la personne. GitHub répond 200
    même en cas d'échec, avec un champ `error` : c'est lui qui fait foi."""
    try:
        async with http_factory() as http:
            response = await http.post(
                _ACCESS_TOKEN,
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret.reveal(),
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )
    except httpx.HTTPError as exc:
        log.warning("companion_github_unreachable", error=type(exc).__name__, step="token")
        raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE) from exc
    body = response.json() if response.is_success else {}
    token = body.get("access_token") if isinstance(body, dict) else None
    if not token:
        reason = body.get("error") if isinstance(body, dict) else None
        log.warning("companion_oauth_exchange_failed", status=response.status_code, reason=reason)
        raise CompanionError(errors.COMPANION_OAUTH_FAILED)
    return _grant(body)


def _grant(body: dict[str, Any]) -> GitHubGrant:
    refresh = body.get("refresh_token")
    return GitHubGrant(
        SecretValue(str(body["access_token"])),
        _seconds(body.get("expires_in")),
        SecretValue(refresh) if isinstance(refresh, str) and refresh else None,
        _seconds(body.get("refresh_token_expires_in")),
    )


def _seconds(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.isdigit() and int(value) > 0:
        return int(value)
    return None


# Réponses qui disent « réessayez plus tard », non « ce jeton est mort » (ticket b0c3d25b).
_PASSING_STATUSES = frozenset({408, 429})


async def refresh_grant(
    http_factory: Callable[[], httpx.AsyncClient],
    client_id: str,
    client_secret: SecretValue,
    refresh_token: SecretValue,
) -> GitHubGrant:
    """Le jeton suivant de la personne, contre son jeton de renouvellement (ticket b0c3d25b).

    Deux échecs distincts, parce que la suite diffère : `COMPANION_TOKEN_EXPIRED` quand
    GitHub ne veut plus de ce jeton (échu, application révoquée par la personne, secret
    changé en back-office) — il faut relier le compte et ne plus jamais le rejouer ;
    `COMPANION_PROVIDER_UNAVAILABLE` pour une panne passagère ou une réponse qui n'est pas
    un verdict — la liaison est gardée. Comme pour l'échange du code, GitHub répond 200
    avec un champ `error` : c'est lui qui fait foi, pas le statut."""
    try:
        async with http_factory() as http:
            response = await http.post(
                _ACCESS_TOKEN,
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret.reveal(),
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token.reveal(),
                },
            )
    except httpx.HTTPError as exc:
        log.warning("companion_github_unreachable", error=type(exc).__name__, step="refresh")
        raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE) from exc
    body = _json_object(response)
    refusal = body.get("error") if body is not None else None
    passing = response.status_code >= 500 or response.status_code in _PASSING_STATUSES
    if isinstance(refusal, str) and refusal and not passing:
        log.warning(
            "companion_token_refresh_rejected",
            status=response.status_code,
            # Le code d'erreur OAuth seulement, borné : jamais `error_description`, qui peut
            # citer le jeton présenté.
            reason=re.sub(r"[^a-z_]", "", refusal)[:40],
        )
        raise CompanionError(errors.COMPANION_TOKEN_EXPIRED)
    if response.is_success and body is not None and body.get("access_token"):
        return _grant(body)
    # Ni jeton ni champ `error` (proxy, page HTML, limite de débit, réponse vide) : ce
    # n'est pas un verdict de GitHub. Le compter comme un refus effacerait pour de bon un
    # jeton de renouvellement peut-être encore bon ; il est gardé, comme pour une panne.
    log.warning("companion_github_unexpected", step="refresh", status=response.status_code)
    raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE)


def _json_object(response: httpx.Response) -> dict[str, Any] | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None
