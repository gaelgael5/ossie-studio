"""Ouverture, fermeture et révocation des sessions d'un compte (epic « Inscription »,
ticket cdd479c6 : réinitialiser le mot de passe ferme les sessions ouvertes ; ticket M2 :
la déconnexion révoque la session côté serveur, un compte peut être désactivé).

Les sessions sont des cookies signés : on ne peut pas les effacer chez qui en garde une
copie. Deux mécanismes, relus à chaque requête (`deps.get_current_user`) :

- chaque session porte l'instant de son ouverture, et un compte peut déclarer qu'aucune
  session ouverte avant tel instant n'est plus valable (`users.sessions_valid_after`) :
  c'est « couper toutes les sessions » ;
- chaque session porte un identifiant tiré au hasard ; « Se déconnecter » le range dans
  `revoked_sessions`, et une copie du cookie n'est plus reconnue : c'est « fermer cette
  session », sans toucher aux autres appareils de la personne.
"""

from __future__ import annotations

import secrets
import time
import uuid
from datetime import timedelta

import asyncpg
from starlette.requests import Request

from ossie_studio.models import User

ISSUED_AT = "issued_at"
SESSION_ID = "sid"
# Durée de vie du cookie de session, passée au `SessionMiddleware` : un cookie signé depuis
# plus longtemps est refusé par la signature même. Starlette signe de nouveau le cookie à
# chaque réponse ; une session révoquée n'est plus jamais servie, donc sa dernière signature
# date au plus de la révocation : passé ce délai, sa ligne de révocation ne sert plus.
SESSION_MAX_AGE = timedelta(days=14)


def open_session(request: Request, user_id: uuid.UUID) -> None:
    """Ouvre la session d'un compte : seul endroit qui pose `user_id` en session."""
    request.session["user_id"] = str(user_id)
    request.session[ISSUED_AT] = time.time()
    request.session[SESSION_ID] = secrets.token_urlsafe(24)


def session_id(request: Request) -> str | None:
    value = request.session.get(SESSION_ID)
    return value if isinstance(value, str) and value else None


def session_still_valid(request: Request, user: User) -> bool:
    """Une session ouverte avant la dernière révocation du compte n'est plus reconnue.
    Une session sans instant d'ouverture (antérieure à ce mécanisme) vaut 0."""
    if user.sessions_valid_after is None:
        return True
    issued = request.session.get(ISSUED_AT, 0)
    return isinstance(issued, int | float) and issued >= user.sessions_valid_after.timestamp()


async def close_session(request: Request, conn: asyncpg.Connection) -> None:
    """« Se déconnecter » : la session est révoquée côté serveur, puis effacée du navigateur.

    Une session ouverte avant ce mécanisme n'a pas d'identifiant : on ne peut pas la viser
    seule, toutes les sessions du compte sont alors coupées (une seule fois par personne :
    les suivantes en ont un)."""
    raw_user = request.session.get("user_id")
    try:
        user_id = uuid.UUID(str(raw_user)) if raw_user is not None else None
    except ValueError:
        user_id = None
    sid = session_id(request)
    if user_id is not None:
        if sid is not None:
            await conn.execute(
                "INSERT INTO revoked_sessions (session_id, user_id) "
                "SELECT $1, id FROM users WHERE id = $2 ON CONFLICT DO NOTHING",
                sid,
                user_id,
            )
        else:
            await db_revoke_all_sessions(conn, user_id)
    request.session.clear()


async def db_revoke_all_sessions(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    """Plus aucune session ouverte jusqu'ici n'est reconnue pour ce compte."""
    await conn.execute("UPDATE users SET sessions_valid_after = now() WHERE id = $1", user_id)


async def db_revoke_user_access(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    """Coupe tout ce qui agit au nom du compte (ticket M2) : sessions web, connexions OAuth
    et leurs jetons, demandes et codes d'autorisation en cours, jetons MCP des compagnons.

    Appelé quand le mot de passe est réinitialisé et quand le compte est désactivé : un
    accès volé ne survit pas à la réaction de la personne ou de l'administrateur. À appeler
    dans une transaction. Les conversations des compagnons tenues en mémoire sont fermées à
    part (`companion_sessions.close_user`), par l'appelant qui tient l'application."""
    await db_revoke_all_sessions(conn, user_id)
    await conn.execute(
        "UPDATE oauth_tokens SET revoked_at = now() WHERE revoked_at IS NULL "
        "AND connection_id IN (SELECT id FROM oauth_connections WHERE user_id = $1)",
        user_id,
    )
    await conn.execute(
        "UPDATE oauth_connections SET revoked_at = now() WHERE user_id = $1 AND revoked_at IS NULL",
        user_id,
    )
    await conn.execute("DELETE FROM oauth_codes WHERE user_id = $1", user_id)
    await conn.execute("DELETE FROM oauth_authorization_requests WHERE user_id = $1", user_id)
    await conn.execute(
        "UPDATE companion_mcp_tokens SET revoked_at = now() "
        "WHERE user_id = $1 AND revoked_at IS NULL",
        user_id,
    )


async def db_purge_revoked_sessions(conn: asyncpg.Connection) -> int:
    """Révocations dont le cookie visé a de toute façon expiré ; rend le nombre supprimé."""
    rows = await conn.fetch(
        "DELETE FROM revoked_sessions WHERE revoked_at < now() - $1::interval RETURNING session_id",
        SESSION_MAX_AGE,
    )
    return len(rows)
