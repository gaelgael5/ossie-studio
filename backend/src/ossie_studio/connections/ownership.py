"""Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
secrets et mes connexions, et moi je vois sa connexion Snowflake »).

Une connexion personnelle — forge (`connections`) ou base et org Salesforce
(`db_connections`) — a un **propriétaire** :

- son propriétaire la voit, la modifie, la teste, la supprime ; elle ne sert qu'à lui :
  tester, explorer une base, créer un espace. Elle ne se partage pas (Gael, 18/12/2026 :
  « Un utilisateur garde ses connexions pour lui seul. ») ;
- **sans propriétaire** : une connexion de l'application (créateur inconnu à la reprise) ;
  seuls les administrateurs la voient et la gèrent.

Ce qui sert à plusieurs personnes est une connexion d'espace
(`connections/space_connections.py`), et une source ne cite qu'une connexion de son
espace (`sources/connection_use.py`).

Un administrateur ne voit pas les connexions personnelles des autres : la règle protège
justement ce que chacun déclare pour lui. Une connexion qu'on ne voit pas répond comme
une connexion inconnue : son existence n'est pas révélée.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from ossie_studio.models import Secret, User
from ossie_studio.profiles.service import is_admin
from ossie_studio.secretstore.access import can_select, secret_actor
from ossie_studio.secretstore.service import db_get_secret
from ossie_studio.secretstore.targets import require_target


@dataclass(frozen=True)
class Viewer:
    user_id: uuid.UUID
    admin: bool


async def viewer(conn: asyncpg.Connection, user: User) -> Viewer:
    return Viewer(user.id, await is_admin(conn, user))


def can_see(owner_id: uuid.UUID | None, who: Viewer) -> bool:
    return owner_id == who.user_id or (owner_id is None and who.admin)


def can_manage(owner_id: uuid.UUID | None, who: Viewer) -> bool:
    return can_see(owner_id, who)


def kind(owner_id: uuid.UUID | None, who: Viewer) -> dict[str, object]:
    """Ce que l'écran montre de la propriété d'une connexion qu'il liste (une connexion
    vue est à la personne, ou à l'application pour un administrateur)."""
    return {
        "owner": "me" if owner_id == who.user_id else "application",
        "can_manage": can_manage(owner_id, who),
    }


async def db_connection_secret(
    conn: asyncpg.Connection,
    user: User,
    slug: str,
    *,
    saved: str | None = None,
    target: str | None,
) -> Secret | None:
    """Le secret qu'une connexion peut enregistrer : celui de la personne, un secret
    partagé, ou, pour l'administrateur des secrets, un secret sans propriétaire. Le secret
    déjà enregistré (`saved`) reste accepté. None sinon, comme un slug inconnu.

    `target` : où la connexion enverra le secret (l'origine de la forge, `hôte:port` de
    la base). Un secret partagé ne part que vers ses cibles (faille H4,
    `secretstore/targets.py`) : hors d'elles, refus nommé `secret_target_not_allowed`,
    même pour le secret déjà enregistré."""
    secret = await db_get_secret(conn, slug)
    if secret is None:
        return None
    if slug != saved and not can_select(secret, await secret_actor(conn, user), personal=True):
        return None
    require_target(secret, target)
    return secret
