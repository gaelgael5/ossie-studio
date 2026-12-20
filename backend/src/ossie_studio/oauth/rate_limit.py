"""Débit des routes anonymes de l'OAuth (ticket B7).

`/register` (enregistrement dynamique, RFC 7591) et `/authorize` répondent sans compte :
sans frein, un inconnu y écrit en boucle des clients et des demandes d'autorisation. Chaque
adresse du visiteur dispose d'un nombre d'appels par période ; au-delà, 429 jusqu'à la fin
de la période. Tenu en mémoire du processus, comme la garde de la connexion (le serveur
tourne en un seul processus uvicorn), et borné en nombre d'adresses suivies.

L'adresse est celle que donne `client_address.client_ip` (relais de confiance, bug
8cdbfa19) ; une adresse IPv6 compte pour son réseau /64, comme pour la connexion.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from ossie_studio.auth.login_guard import LoginGuard


@dataclass(frozen=True)
class Quota:
    calls: int
    period: float


# Un client réel s'enregistre une fois par installation, et demande une autorisation quand
# la personne (re)connecte l'agent : ces plafonds laissent de la marge à un bureau entier
# derrière une même adresse, et arrêtent un flot.
DEFAULT_QUOTAS: dict[str, Quota] = {
    "/register": Quota(calls=20, period=3600.0),
    "/authorize": Quota(calls=60, period=600.0),
}


class OAuthRateLimiter:
    """Nombre d'appels par route et par adresse, sur une période fixe."""

    def __init__(
        self,
        quotas: dict[str, Quota] | None = None,
        *,
        max_tracked: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._quotas = DEFAULT_QUOTAS if quotas is None else quotas
        self._max_tracked = max_tracked
        self._clock = clock
        # (route, adresse) → (début de la période, appels comptés)
        self._windows: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()

    def hit(self, path: str, client: str) -> int | None:
        """Compte un appel ; rend les secondes à attendre s'il dépasse le quota, sinon None.
        Une route sans quota, ou une adresse inconnue, n'est pas comptée."""
        quota = self._quotas.get(path)
        address = LoginGuard.client_key(client)
        if quota is None or address is None:
            return None
        now = self._clock()
        key = (path, address)
        start, calls = self._windows.pop(key, (now, 0))
        if now - start >= quota.period:
            start, calls = now, 0
        calls += 1
        self._windows[key] = (start, calls)
        self._trim(now)
        if calls <= quota.calls:
            return None
        return max(1, int(start + quota.period - now + 0.999))

    def _trim(self, now: float) -> None:
        """Borne la mémoire : on oublie d'abord les périodes finies, puis les plus anciennes."""
        if len(self._windows) <= self._max_tracked:
            return
        for key in [
            k for k, (start, _) in self._windows.items() if now - start >= self._quotas[k[0]].period
        ]:
            del self._windows[key]
        while len(self._windows) > self._max_tracked:
            self._windows.popitem(last=False)
