"""Connexions par personne (Gael, 08/12/2026 : « quand [un collègue] se connecte il voit mes
secrets et mes connexions, et moi je vois sa connexion Snowflake »).

Une connexion — forge (`connections`) ou base et org Salesforce (`db_connections`) — a un
**propriétaire** :

- son propriétaire la voit, la choisit, la modifie, la teste, la supprime et la partage ;
- **partagée** (`shared`), toute personne qui lit les connexions la voit et la choisit
  (pour un espace, une source), sans pouvoir la modifier ;
- **sans propriétaire** : une connexion de l'application (créateur inconnu à la reprise) ;
  seuls les administrateurs la voient et la gèrent, sauf partage.

Un administrateur ne voit pas les connexions personnelles des autres : la règle protège
justement ce que chacun déclare pour lui. Une connexion qu'on ne voit pas répond comme
une connexion inconnue : son existence n'est pas révélée.

Ce qui est déjà en place n'est pas cassé : un espace ou une source qui cite une connexion
continue de s'en servir côté serveur (collecte, sonde), même pour une personne qui ne la
voit pas ; seuls la liste, le choix et la gestion suivent la règle.

Le choix comprend ce que la connexion lit (ticket 3bd09538) : une personne qui ne voit pas
la connexion d'une source ne change ni son dépôt, ni sa branche, ni sa base, ni ses
schémas, et ne s'en sert que pour la cible publiée (`sources/connection_use.py`).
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

TABLES = ("connections", "db_connections")


@dataclass(frozen=True)
class Viewer:
    user_id: uuid.UUID
    admin: bool


async def viewer(conn: asyncpg.Connection, user: User) -> Viewer:
    return Viewer(user.id, await is_admin(conn, user))


def can_see(owner_id: uuid.UUID | None, shared: bool, who: Viewer) -> bool:
    return owner_id == who.user_id or shared or (owner_id is None and who.admin)


def can_manage(owner_id: uuid.UUID | None, who: Viewer) -> bool:
    return owner_id == who.user_id or (owner_id is None and who.admin)


def kind(owner_id: uuid.UUID | None, shared: bool, who: Viewer) -> dict[str, object]:
    """Ce que l'écran montre de la propriété d'une connexion."""
    return {
        "owner": "me"
        if owner_id == who.user_id
        else "application"
        if owner_id is None
        else "other",
        "shared": shared,
        "can_manage": can_manage(owner_id, who),
    }


async def db_set_shared(
    conn: asyncpg.Connection, table: str, connection_id: uuid.UUID, shared: bool
) -> None:
    assert table in TABLES
    await conn.execute(
        f"UPDATE {table} SET shared = $2 WHERE id = $1",  # noqa: S608 — table fixe
        connection_id,
        shared,
    )


async def db_visible_slug(conn: asyncpg.Connection, table: str, slug: str, who: Viewer) -> bool:
    """La connexion de ce slug existe-t-elle et `who` la voit-il ?"""
    assert table in TABLES
    row = await conn.fetchrow(
        f"SELECT owner_id, shared FROM {table} WHERE slug = $1",  # noqa: S608 — table fixe
        slug,
    )
    return row is not None and can_see(row["owner_id"], bool(row["shared"]), who)


async def db_hidden_slug(conn: asyncpg.Connection, table: str, slug: str, who: Viewer) -> bool:
    """La connexion de ce slug existe-t-elle **sans** que `who` la voie ? Une connexion
    absente n'est pas cachée : elle garde son refus à elle (`connection_invalid`)."""
    assert table in TABLES
    row = await conn.fetchrow(
        f"SELECT owner_id, shared FROM {table} WHERE slug = $1",  # noqa: S608 — table fixe
        slug,
    )
    return row is not None and not can_see(row["owner_id"], bool(row["shared"]), who)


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
