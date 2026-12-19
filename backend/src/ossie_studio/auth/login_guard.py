"""Garde de la connexion par mot de passe (ticket c47365dc).

Deux freins, tenus en mémoire du processus (le serveur tourne en un seul processus
uvicorn) :

- **Vérifications simultanées bornées.** Le calcul argon2 est volontairement lent et
  gourmand en mémoire. Au plus `max_verifying` vérifications tournent à la fois, au plus
  `max_waiting` attendent leur tour ; au-delà, ou après `wait_seconds` d'attente, la
  tentative est refusée (429 `login_busy`) sans rien demander à la base. Un flot anonyme
  sur `/api/login` ne peut donc plus occuper le pool de connexions ni le processeur.
- **Essais limités par compte.** Après `free_failures` échecs sur une même adresse, chaque
  nouvel échec impose un délai qui double (de `base_delay` à `max_delay`) ; pendant ce
  délai, toute tentative sur cette adresse est refusée (429 `login_throttled`) sans calcul
  argon2. Jamais de blocage définitif : le délai a un plafond, et le compteur s'efface
  après une connexion réussie ou `window` sans échec. L'adresse inconnue compte comme une
  connue : la réponse ne révèle pas qui a un compte.

Le comptage par adresse IP du client n'est pas fait ici : il dépend de la façon de lire
l'adresse réelle derrière le proxy (`X-Forwarded-For`), qui n'est pas réglée.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass


class LoginBusyError(Exception):
    """Trop de vérifications de mot de passe en cours ou en attente."""


@dataclass
class _Failures:
    count: int
    last_at: float
    blocked_until: float


class LoginGuard:
    def __init__(
        self,
        *,
        max_verifying: int = 4,
        max_waiting: int = 32,
        wait_seconds: float = 10.0,
        free_failures: int = 5,
        # Décision de Gael (19/12/2026) : au 5e échec en 15 min, 1 min de refus, puis 2, 4,
        # 8, et 15 min au plus.
        base_delay: float = 60.0,
        max_delay: float = 15 * 60.0,
        window: float = 15 * 60.0,
        max_tracked: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._slots = asyncio.Semaphore(max_verifying)
        self._max_waiting = max_waiting
        self._waiting = 0
        self._wait_seconds = wait_seconds
        self._free_failures = free_failures
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._window = window
        self._max_tracked = max_tracked
        self._clock = clock
        self._failures: OrderedDict[str, _Failures] = OrderedDict()

    @staticmethod
    def key(email: str) -> str:
        """L'adresse saisie, à la casse et aux espaces près (même règle que la connexion)."""
        return email.strip().lower()

    @asynccontextmanager
    async def verifying(self) -> AsyncIterator[None]:
        """Une place pour vérifier un mot de passe, ou `LoginBusyError` tout de suite si la
        file d'attente est pleine, ou après `wait_seconds` d'attente."""
        if self._waiting >= self._max_waiting:
            raise LoginBusyError
        self._waiting += 1
        try:
            await asyncio.wait_for(self._slots.acquire(), self._wait_seconds)
        except TimeoutError:
            raise LoginBusyError from None
        finally:
            self._waiting -= 1
        try:
            yield
        finally:
            self._slots.release()

    def retry_after(self, email: str) -> int | None:
        """Secondes à attendre avant un nouvel essai sur cette adresse, ou None."""
        entry = self._failures.get(self.key(email))
        if entry is None:
            return None
        remaining = entry.blocked_until - self._clock()
        return max(1, int(remaining + 0.999)) if remaining > 0 else None

    def record_failure(self, email: str) -> int:
        """Compte un échec ; rend le nombre d'échecs consécutifs sur cette adresse."""
        key = self.key(email)
        now = self._clock()
        entry = self._failures.pop(key, None)
        if entry is None or self._expired(entry, now):
            entry = _Failures(count=0, last_at=now, blocked_until=0.0)
        entry.count += 1
        entry.last_at = now
        beyond = entry.count - self._free_failures
        if beyond >= 0:
            delay = min(self._base_delay * 2 ** min(beyond, 32), self._max_delay)
            entry.blocked_until = now + delay
        self._failures[key] = entry
        self._trim(now)
        return entry.count

    def record_success(self, email: str) -> None:
        self._failures.pop(self.key(email), None)

    def _expired(self, entry: _Failures, now: float) -> bool:
        return now >= entry.blocked_until and now - entry.last_at >= self._window

    def _trim(self, now: float) -> None:
        """Borne la mémoire : on oublie d'abord les compteurs périmés, puis les plus
        anciens."""
        if len(self._failures) <= self._max_tracked:
            return
        for key in [k for k, e in self._failures.items() if self._expired(e, now)]:
            del self._failures[key]
        while len(self._failures) > self._max_tracked:
            self._failures.popitem(last=False)
