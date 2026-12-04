"""Vérification du jeton GitHub d'une personne avant d'ouvrir une session Copilot.

Faite par Ossie-studio et non laissée au moteur : le moteur rend une seule erreur
générique (« Failed to fetch Copilot user info ») pour tous les cas, alors que
l'écran doit dire à la personne si elle doit relier à nouveau son compte ou
obtenir une licence (codes distincts, critère du ticket d990a3d2).

Rangé dans `forges/` : c'est ici, et seulement ici, qu'Ossie-studio parle à l'API
d'une forge (règle gardée par `test_aucun_service_n_appelle_l_api_d_une_forge_en_direct`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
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
    expires = body.get("expires_in")
    return GitHubGrant(SecretValue(str(token)), int(expires) if expires else None)
