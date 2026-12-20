"""Garde de la connexion par mot de passe (ticket c47365dc).

Deux freins, tenus en mémoire du processus (le serveur tourne en un seul processus
uvicorn) :

- **Vérifications simultanées bornées.** Le calcul argon2 est volontairement lent et
  gourmand en mémoire. Au plus `max_verifying` vérifications tournent à la fois, au plus
  `max_waiting` attendent leur tour ; au-delà, ou après `wait_seconds` d'attente, la
  tentative est refusée (429 `login_busy`) sans rien demander à la base. Un flot anonyme
  sur `/api/login` ne peut donc plus occuper le pool de connexions ni le processeur.
- **Essais limités par compte et par adresse IP.** Deux compteurs d'échecs, tenus de la
  même façon : après `free_failures` échecs sur une même adresse saisie (ou
  `ip_free_failures` depuis une même adresse IP du client), chaque nouvel échec impose un
  délai qui double (de `base_delay` à `max_delay`) ; pendant ce délai, toute tentative
  sur ce compte, ou depuis cette adresse IP, est refusée (429 `login_throttled`) sans
  calcul argon2. Jamais de blocage définitif : le délai a un plafond, et un compteur
  s'efface après `window` sans échec. Une connexion réussie efface le compteur du compte,
  pas celui de l'adresse IP : sinon, se connecter de temps en temps à son propre compte
  suffirait à essayer sans fin ceux des autres. L'adresse saisie inconnue compte comme
  une connue : la réponse ne révèle pas qui a un compte.

Le compteur par compte freine la devinette sur une victime depuis beaucoup d'adresses ;
le compteur par adresse IP freine une même source qui essaie beaucoup de comptes. Son
seuil est plus haut, parce que plusieurs personnes peuvent partager une adresse (bureau,
réseau d'opérateur). L'adresse IP est celle que donne `client_address.client_ip`, lue
derrière les relais de confiance (bug 8cdbfa19) ; une adresse IPv6 compte pour son
réseau /64, qu'un même abonné reçoit en entier.
"""

from __future__ import annotations

import asyncio
import ipaddress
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


class _FailureCounter:
    """Échecs consécutifs par clé, avec un délai qui double au-delà du seuil."""

    def __init__(
        self,
        *,
        free_failures: int,
        base_delay: float,
        max_delay: float,
        window: float,
        max_tracked: int,
        clock: Callable[[], float],
    ) -> None:
        self._free_failures = free_failures
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._window = window
        self._max_tracked = max_tracked
        self._clock = clock
        self.entries: OrderedDict[str, _Failures] = OrderedDict()

    def retry_after(self, key: str) -> int | None:
        entry = self.entries.get(key)
        if entry is None:
            return None
        remaining = entry.blocked_until - self._clock()
        return max(1, int(remaining + 0.999)) if remaining > 0 else None

    def record_failure(self, key: str) -> int:
        now = self._clock()
        entry = self.entries.pop(key, None)
        if entry is None or self._expired(entry, now):
            entry = _Failures(count=0, last_at=now, blocked_until=0.0)
        entry.count += 1
        entry.last_at = now
        beyond = entry.count - self._free_failures
        if beyond >= 0:
            delay = min(self._base_delay * 2 ** min(beyond, 32), self._max_delay)
            entry.blocked_until = now + delay
        self.entries[key] = entry
        self._trim(now)
        return entry.count

    def forget(self, key: str) -> None:
        self.entries.pop(key, None)

    def _expired(self, entry: _Failures, now: float) -> bool:
        return now >= entry.blocked_until and now - entry.last_at >= self._window

    def _trim(self, now: float) -> None:
        """Borne la mémoire : on oublie d'abord les compteurs périmés, puis les plus
        anciens."""
        if len(self.entries) <= self._max_tracked:
            return
        for key in [k for k, e in self.entries.items() if self._expired(e, now)]:
            del self.entries[key]
        while len(self.entries) > self._max_tracked:
            self.entries.popitem(last=False)


class LoginGuard:
    def __init__(
        self,
        *,
        max_verifying: int = 4,
        max_waiting: int = 32,
        wait_seconds: float = 10.0,
        free_failures: int = 5,
        ip_free_failures: int = 20,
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
        self._accounts, self._addresses = (
            _FailureCounter(
                free_failures=threshold,
                base_delay=base_delay,
                max_delay=max_delay,
                window=window,
                max_tracked=max_tracked,
                clock=clock,
            )
            for threshold in (free_failures, ip_free_failures)
        )

    @staticmethod
    def key(email: str) -> str:
        """L'adresse saisie, à la casse et aux espaces près (même règle que la connexion)."""
        return email.strip().lower()

    @staticmethod
    def client_key(client: str) -> str | None:
        """L'adresse IP du client, ou son réseau /64 en IPv6 ; None si elle est inconnue
        (rien n'est alors compté par adresse)."""
        try:
            ip = ipaddress.ip_address(client.strip())
        except ValueError:
            return None
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.ipv4_mapped is not None:
                return str(ip.ipv4_mapped)
            return str(ipaddress.ip_network(f"{ip}/64", strict=False))
        return str(ip)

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

    def retry_after(self, email: str, client: str = "") -> int | None:
        """Secondes à attendre avant un nouvel essai sur ce compte depuis cette adresse
        IP, ou None."""
        waits = [self._accounts.retry_after(self.key(email))]
        address = self.client_key(client)
        if address is not None:
            waits.append(self._addresses.retry_after(address))
        found = [w for w in waits if w is not None]
        return max(found) if found else None

    def record_failure(self, email: str, client: str = "") -> int:
        """Compte un échec ; rend le nombre d'échecs consécutifs sur ce compte."""
        address = self.client_key(client)
        if address is not None:
            self._addresses.record_failure(address)
        return self._accounts.record_failure(self.key(email))

    def record_success(self, email: str) -> None:
        self._accounts.forget(self.key(email))
