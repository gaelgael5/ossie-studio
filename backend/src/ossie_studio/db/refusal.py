"""Une écriture que PostgreSQL refuse à cause de la valeur écrite (ticket bdc43b2a).

Les gardes « par fichier » entourent un calcul ; la base peut encore refuser ce qu'il
rend, et un seul refus emportait le lot, donc tout l'espace. Un texte refusé se prévoit
et se remplace avant l'écriture (`db/text.py`). Le reste ne se voit qu'à l'écriture : un
nombre qui n'est pas fini dans une valeur `jsonb`, une valeur trop grande. Ce module dit
à quoi ce refus se reconnaît, et comment tenter une écriture sans perdre la transaction
qui l'entoure. Qui écrit par fichier s'en sert pour mettre de côté le seul fichier
refusé, avec sa trace, et écrire les autres.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg

# La valeur est en cause, pas la base : erreur de données (classe 22 de PostgreSQL, et
# ce qu'asyncpg ne sait pas encoder) ou limite dépassée (classe 54). Une connexion
# perdue, un verrou, une requête annulée ne désignent aucune ligne : elles remontent,
# au lieu de faire passer un fichier sain pour fautif.
VALUE_REFUSED: tuple[type[Exception], ...] = (
    asyncpg.DataError,
    asyncpg.ProgramLimitExceededError,
)


@asynccontextmanager
async def undoable(conn: asyncpg.Connection) -> AsyncIterator[None]:
    """Une écriture qui peut être refusée sans emporter ce qui l'entoure : dans une
    transaction, un refus la rendrait inutilisable ; un point de reprise n'annule que
    cette écriture. Hors transaction, la requête refusée n'a rien écrit."""
    if conn.is_in_transaction():
        async with conn.transaction():
            yield
    else:
        yield
