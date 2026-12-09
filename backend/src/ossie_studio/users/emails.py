"""Une adresse désigne le même compte quelle que soit la casse saisie (ticket 75931cee).

Une seule règle pour la connexion, l'analyse de l'adresse, l'inscription, le mot de passe
oublié et le rattachement OIDC : la comparaison se fait en base, `lower(email) = lower($1)`
des deux côtés — la même expression que l'index unique `uq_users_email_lower` (migration
0093), pour que la lecture et la contrainte ne divergent jamais.

L'adresse rangée garde la casse saisie, volontairement : c'est elle qui s'affiche et qui
signe les publications, et le ticket réserve à Gael tout changement de l'une ou de l'autre.
"""

from __future__ import annotations

import asyncpg
import structlog

log = structlog.get_logger(__name__)

EMAIL_UNIQUE_INDEX = "uq_users_email_lower"
# Le journal nomme les doublons ; borné, pour une base qui en porterait beaucoup.
_MAX_LOGGED_GROUPS = 20


async def db_find_users_by_email(conn: asyncpg.Connection, email: str) -> list[asyncpg.Record]:
    """Les comptes que désigne `email` : un seul, sauf doublons à la casse près."""
    rows = await conn.fetch(
        "SELECT * FROM users WHERE lower(email) = lower($1) ORDER BY created_at, id", email
    )
    # Doublons antérieurs à l'index unique : la saisie exacte désigne son compte, comme
    # avant. Sinon tous sont rendus et c'est à l'appelant de refuser de choisir — jamais
    # un compte pris au hasard, jamais une fusion (droits, brouillons, secrets, identités).
    exact = [row for row in rows if row["email"] == email]
    return exact or list(rows)


async def db_email_case_duplicates(conn: asyncpg.Connection) -> list[list[str]]:
    """Les groupes d'adresses qui ne diffèrent que par la casse."""
    rows = await conn.fetch(
        "SELECT array_agg(email) AS emails FROM users GROUP BY lower(email) "
        "HAVING count(*) > 1 ORDER BY lower(email)"
    )
    return [sorted(row["emails"]) for row in rows]


async def db_ensure_email_unique_index(conn: asyncpg.Connection) -> bool:
    """Au démarrage : crée l'index unique s'il manque et que plus rien ne s'y oppose.

    La migration 0093 ne le crée pas quand des comptes ne diffèrent que par la casse
    (elle n'échoue pas, et ne fusionne rien : le sort de ces comptes revient à Gael).
    Une migration ne se rejoue pas : sans cette reprise, l'index ne viendrait jamais,
    même une fois les doublons résolus. Rend False tant qu'il manque.
    """
    if await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", EMAIL_UNIQUE_INDEX):
        return True
    duplicates = await db_email_case_duplicates(conn)
    if not duplicates:
        try:
            # Même définition que la migration 0093.
            await conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower ON users (lower(email))"
            )
        except asyncpg.UniqueViolationError:
            # Un doublon est né entre la lecture et la création : nommé ci-dessous.
            duplicates = await db_email_case_duplicates(conn)
        else:
            log.info("users_email_unique_index_created", index=EMAIL_UNIQUE_INDEX)
            return True
    # Pas d'arrêt du démarrage : l'application marche sans l'index (la lecture refuse de
    # choisir entre deux comptes). Sans lui, seule la lecture avant l'écriture empêche un
    # nouveau doublon : deux créations concurrentes passeraient encore.
    log.warning(
        "users_email_case_duplicates",
        index=EMAIL_UNIQUE_INDEX,
        groups=len(duplicates),
        emails=duplicates[:_MAX_LOGGED_GROUPS],
    )
    return False
