"""Refuser une action sur un genre (tickets e33f145d et 6aee9bd6) : le pendant, pour les
routes, de la fonction de contrôle unique `KindRights.allows`.

Une route qui écrit un domaine, un dataset, un asset ou un diagramme entre avec la
capacité de lecture **ou** d'écriture de son domaine, puis appelle `require_kind` en
premier : le réglage par genre peut donner une action à un profil qui n'a que la lecture,
et sans réglage le repli du genre est la capacité qui gardait la route avant (refus
`forbidden` identique). Contrôler en tête de route, avant toute validation du corps, garde
l'ordre des réponses d'avant (403 avant 400/404).
"""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.authz.kind_rights import KindRights
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.kind_rights import load_kind_rights


def kind_refusal(rights: KindRights, kind: str, action: str) -> ApiError:
    """Refus nommé (`kind_forbidden`) quand un profil règle cette clé ; sinon le refus
    d'avant (`forbidden`), pour qu'un profil sans réglage se comporte exactement comme
    avant. Un seul code pour tous les genres."""
    if rights.names(kind):
        return ApiError("kind_forbidden", status_code=403, kind=kind, action=action)
    return ApiError("forbidden", status_code=403)


async def require_kind(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, kind: str, action: str
) -> KindRights:
    """Refuse (403) si la personne ne peut pas faire `action` sur `kind` dans l'espace ;
    rend ses droits pour les contrôles suivants de la même requête. Relu à chaque requête
    et contrôlé ici, au serveur : le masquage des boutons n'est jamais la protection."""
    rights = await load_kind_rights(conn, user, space_id)
    if not rights.allows(kind, action):
        raise kind_refusal(rights, kind, action)
    return rights
