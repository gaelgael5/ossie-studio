"""Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
secrets et mes connexions, et moi je vois sa connexion Snowflake »), déclarées dans un
espace (epic deaa6d1c, ticket 88bc0595).

Une connexion personnelle — forge (`connections`) ou base et org Salesforce
(`db_connections`) — a un **propriétaire** et l'**espace** où il l'a déclarée
(`connections/personal.py`). Les connexions d'avant ce ticket n'ont pas d'espace : leur
propriétaire en choisit un, une fois.

- **la voir et la gérer** (`can_see`) : son propriétaire, et les administrateurs globaux
  (décision de Gael, 24/12/2026 : « il faut un droit admin global »). Être administrateur
  d'un espace ne suffit pas. Ils la modifient, la testent, remplacent son jeton (sans
  jamais voir sa valeur) et la suppriment ;
- **s'en servir** (`can_use`) : son propriétaire seul — explorer les dépôts ou les schémas
  qu'elle lit, la choisir à la création d'un espace. L'administrateur global gère la
  connexion d'une autre personne, il ne se sert pas de son jeton ;
- **sans propriétaire ni espace** : une connexion de l'application (créateur inconnu à la
  reprise) ; seuls les administrateurs la voient, la gèrent et s'en servent.

Ce qui sert à plusieurs personnes est une connexion d'espace
(`connections/space_connections.py`) : elle n'a pas de propriétaire.

Une connexion qu'on ne voit pas répond comme une connexion inconnue : son existence n'est
pas révélée.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from ossie_studio.models import Secret, User
from ossie_studio.profiles.service import is_admin
from ossie_studio.secretstore.access import can_select, secret_actor
from ossie_studio.secretstore.service import db_get_secret


@dataclass(frozen=True)
class Viewer:
    user_id: uuid.UUID
    # Administrateur global (profil Administrateur, personnel ou d'équipe).
    admin: bool


async def viewer(conn: asyncpg.Connection, user: User) -> Viewer:
    return Viewer(user.id, await is_admin(conn, user))


def can_see(owner_id: uuid.UUID | None, who: Viewer) -> bool:
    """Voir et gérer : le propriétaire, ou un administrateur global (toute connexion
    personnelle, et les connexions de l'application)."""
    return owner_id == who.user_id or who.admin


def can_use(owner_id: uuid.UUID | None, who: Viewer) -> bool:
    """Se servir du jeton : le propriétaire, ou un administrateur pour une connexion de
    l'application. Jamais la connexion personnelle d'un autre."""
    return owner_id == who.user_id or (owner_id is None and who.admin)


def kind(
    owner_id: uuid.UUID | None,
    who: Viewer,
    *,
    space_id: uuid.UUID | None = None,
    owners: dict[uuid.UUID, str] | None = None,
    spaces: dict[uuid.UUID, str] | None = None,
) -> dict[str, object]:
    """Ce que l'écran montre de la propriété d'une connexion qu'il liste : à la personne,
    à une autre personne (vue par un administrateur global, avec son propriétaire), ou à
    l'application ; et l'espace où elle est déclarée, ou `needs_space` pour une connexion
    personnelle qui n'en a pas encore."""
    if owner_id is None:
        owner = "application"
    elif owner_id == who.user_id:
        owner = "me"
    else:
        owner = "person"
    shown: dict[str, object] = {
        "owner": owner,
        "space_id": str(space_id) if space_id is not None else None,
        "space_name": (spaces or {}).get(space_id, "") if space_id is not None else "",
        "needs_space": owner_id is not None and space_id is None,
    }
    if owner == "person" and owner_id is not None:
        shown["owner_id"] = str(owner_id)
        shown["owner_label"] = (owners or {}).get(owner_id, "")
    return shown


async def db_connection_secret(
    conn: asyncpg.Connection,
    user: User,
    slug: str,
    *,
    saved: str | None = None,
) -> Secret | None:
    """Le secret qu'une connexion personnelle peut enregistrer : celui de la personne ou,
    pour l'administrateur de l'instance, un secret de l'application (`access.can_select`).
    Le secret déjà enregistré (`saved`) reste accepté. None sinon, comme un slug inconnu."""
    secret = await db_get_secret(conn, slug)
    if secret is None:
        return None
    if slug != saved and not can_select(secret, await secret_actor(conn, user), personal=True):
        return None
    return secret
