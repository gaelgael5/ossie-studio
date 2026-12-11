"""Les compteurs des identifiants générés (epic d7de066e, ticket 02199190) : ce que tire la
fonction `sequence("<nom>")` d'une règle de clé.

Décisions de Gael (10/12/2026) :

- une table en base (`key_counters`, migration 0123), une ligne par nom de compteur, créée
  au premier tirage : jamais une séquence PostgreSQL ni un autre objet de base par
  compteur (« je ne voudrais pas le retrouver avec un create séquence à chaque fois que
  l'on créé un objet ») ;
- jamais dans les fichiers de l'espace Git : deux personnes sur deux brouillons ou deux
  branches tireraient le même numéro. Les compteurs sont propres à un espace ;
- `sequence` incrémente **à chaque appel** ; un numéro tiré n'est jamais rendu, même si la
  création qui l'a demandé échoue ensuite (les trous sont admis).

Un tirage est une seule requête `INSERT … ON CONFLICT DO UPDATE … RETURNING` : la ligne est
verrouillée le temps de l'incrément, deux tirages simultanés rendent deux valeurs
différentes. Il prend sa propre connexion du pool, hors de toute transaction de la requête
qui le demande : une annulation de celle-ci ne rend pas le numéro.

**Portée** (`counters_scope`) : l'écriture d'un objet est synchrone, dans la vue de la
personne (`space.save_object`, dans un fil). Elle trouve les compteurs dans la portée posée
par la couche asynchrone qui l'appelle (`LoopCounters`, qui fait le tirage sur la boucle du
serveur et l'attend depuis le fil). Hors portée, aucun numéro n'est tiré : la création d'un
objet d'un type à règle active est refusée par un refus nommé.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol

import asyncpg

# Attente d'un tirage depuis un fil : une requête d'une ligne, sur une base disponible.
DRAW_SECONDS = 10.0


class Counters(Protocol):
    """Ce que tire `sequence` : le numéro suivant du compteur nommé (1 au premier tirage)."""

    def draw(self, name: str) -> int: ...


async def db_draw(conn: asyncpg.Connection, space_id: uuid.UUID, name: str) -> int:
    """Tire le numéro suivant du compteur `name` de l'espace : 1 au premier tirage (la
    ligne est créée), puis 2, 3… Validé dès le retour (connexion hors transaction)."""
    value = await conn.fetchval(
        """
        INSERT INTO key_counters (space_id, name, value) VALUES ($1, $2, 1)
        ON CONFLICT (space_id, name)
        DO UPDATE SET value = key_counters.value + 1, updated_at = now()
        RETURNING value
        """,
        space_id,
        name,
    )
    return int(value)


async def db_counter_values(conn: asyncpg.Connection, space_id: uuid.UUID) -> dict[str, int]:
    """Le dernier numéro tiré de chaque compteur de l'espace (aucun tirage : absent)."""
    rows = await conn.fetch(
        "SELECT name, value FROM key_counters WHERE space_id = $1 ORDER BY name", space_id
    )
    return {row["name"]: int(row["value"]) for row in rows}


class LoopCounters:
    """Les compteurs d'un espace pour du code synchrone qui tourne dans un fil : chaque
    tirage se fait sur la boucle du serveur (`loop`), avec une connexion du pool, et le fil
    l'attend. Jamais depuis le fil de la boucle elle-même : il s'y attendrait sans fin."""

    def __init__(
        self, pool: asyncpg.Pool, space_id: uuid.UUID, loop: asyncio.AbstractEventLoop
    ) -> None:
        self._pool, self._space_id, self._loop = pool, space_id, loop

    def draw(self, name: str) -> int:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            raise RuntimeError("tirage de compteur depuis la boucle du serveur : passer par un fil")
        future = asyncio.run_coroutine_threadsafe(self._draw(name), self._loop)
        return future.result(timeout=DRAW_SECONDS)

    async def _draw(self, name: str) -> int:
        async with self._pool.acquire() as conn:
            return await db_draw(conn, self._space_id, name)


def loop_counters(pool: asyncpg.Pool, space_id: uuid.UUID) -> LoopCounters:
    """Les compteurs de l'espace pour l'écriture qui suit, dans un fil (à appeler depuis la
    couche asynchrone : la boucle courante fera les tirages)."""
    return LoopCounters(pool, space_id, asyncio.get_running_loop())


class MemoryCounters:
    """Des compteurs en mémoire (outils, tests) : mêmes règles que la table."""

    def __init__(self, values: dict[str, int] | None = None) -> None:
        self.values: dict[str, int] = dict(values or {})

    def draw(self, name: str) -> int:
        self.values[name] = self.values.get(name, 0) + 1
        return self.values[name]


_SCOPE: ContextVar[Counters | None] = ContextVar("key_counters", default=None)


@contextmanager
def counters_scope(counters: Counters | None) -> Iterator[None]:
    """Pose les compteurs que trouvera l'écriture synchrone qui suit (un fil lancé par
    `asyncio.to_thread` ou `run_to_end` hérite de la portée)."""
    token = _SCOPE.set(counters)
    try:
        yield
    finally:
        _SCOPE.reset(token)


def current_counters() -> Counters | None:
    """Les compteurs de la portée courante ; None hors portée."""
    return _SCOPE.get()
