"""Ouverture d'une session et révocation de toutes les sessions d'un compte (epic
« Inscription », ticket cdd479c6 : réinitialiser le mot de passe ferme les sessions
ouvertes).

Les sessions sont des cookies signés : on ne peut pas les effacer côté serveur. Chaque
session porte donc l'instant de son ouverture, et un compte peut déclarer qu'aucune
session ouverte avant tel instant n'est plus valable (`users.sessions_valid_after`).
"""

from __future__ import annotations

import time
import uuid

from starlette.requests import Request

from ossie_studio.models import User

ISSUED_AT = "issued_at"


def open_session(request: Request, user_id: uuid.UUID) -> None:
    """Ouvre la session d'un compte : seul endroit qui pose `user_id` en session."""
    request.session["user_id"] = str(user_id)
    request.session[ISSUED_AT] = time.time()


def session_still_valid(request: Request, user: User) -> bool:
    """Une session ouverte avant la dernière révocation du compte n'est plus reconnue.
    Une session sans instant d'ouverture (antérieure à ce mécanisme) vaut 0."""
    if user.sessions_valid_after is None:
        return True
    issued = request.session.get(ISSUED_AT, 0)
    return isinstance(issued, int | float) and issued >= user.sessions_valid_after.timestamp()
