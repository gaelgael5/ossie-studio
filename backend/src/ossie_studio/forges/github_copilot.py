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
) -> None:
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
            copilot = await http.get(_COPILOT_USER, headers=headers)
    except httpx.HTTPError as exc:
        log.warning("companion_github_unreachable", error=type(exc).__name__)
        raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE) from exc
    if copilot.status_code == 401:
        raise CompanionError(errors.COMPANION_TOKEN_REVOKED)
    if copilot.status_code in _NO_LICENSE_STATUSES:
        raise CompanionError(errors.COMPANION_NO_LICENSE)
    _expect_ok(copilot, "copilot_user")


def _expect_ok(response: httpx.Response, step: str) -> None:
    if not response.is_success:
        log.warning("companion_github_unexpected", step=step, status=response.status_code)
        raise CompanionError(errors.COMPANION_PROVIDER_UNAVAILABLE)
