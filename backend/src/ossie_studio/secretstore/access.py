"""Qui peut choisir, et utiliser, un secret (tickets 8b109524 et b8e6820c).

Trois sortes de secrets, et aucun ne se partage (ticket b8e6820c, décision de Gael du
18/12/2026 : un secret ne part plus que vers l'adresse de la connexion qui le contient) :

- le secret **d'une personne** (`owner_id`) : elle seule le voit, le choisit, le modifie
  et le supprime (ses connexions personnelles, ses clés personnelles de compagnon) ;
- le secret **d'une connexion d'espace** (`space_id`, ticket bafcd5de) : il n'est qu'à
  elle. Personne ne le choisit, pas même l'administrateur de l'instance, et il ne se
  supprime qu'avec elle ;
- le secret **de l'application** (ni l'un ni l'autre) : seul l'administrateur de
  l'instance le choisit, pour les réglages de l'application (connecteurs OIDC, serveur de
  mail, compagnons). Les capacités `secrets:read` / `secrets:write` donnent la liste et
  la gestion du coffre (créer, modifier, supprimer), jamais le choix (faille H11) : sinon
  un profil délégué enverrait le secret vers l'adresse qu'il saisit.

Deux familles d'usages :

- les **objets de l'application** (`usages.SECRET_USAGES`). Réglés en administration,
  ils servent tout le monde et tournent sans personne au nom de qui agir (connexion
  anonyme, tâche de fond, collecte). Ils n'acceptent qu'un secret de l'application
  (`db_application_secret`). Une fois enregistré, ce secret est celui de l'objet :
  `service.resolve_secret_value` le lit pour l'application ;
- les **usages faits au nom d'une personne** (ses connexions personnelles, les serveurs
  MCP de ses compagnons). Ils acceptent aussi le secret de la personne, et le secret est
  vérifié à chaque utilisation, pour la personne qui agit (`db_usable_secret`).

Un secret que l'appelant ne peut pas choisir répond partout comme un slug inconnu : son
existence n'est pas révélée.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

import asyncpg

from ossie_studio.models import Secret, User
from ossie_studio.profiles.service import is_admin, load_capabilities
from ossie_studio.secretstore.service import db_get_secret
from ossie_studio.secretstore.usages import db_delete_secret_if_unused


@dataclass(frozen=True)
class SecretActor:
    """La personne au nom de qui un secret est choisi ou utilisé."""

    user_id: uuid.UUID
    # Administrateur de l'instance (profil Administrateur, personnel ou d'équipe) : lui
    # seul choisit un secret de l'application (faille H11, décision de Gael du 17/12/2026).
    # `secrets:read` et `secrets:write` n'y suffisent pas.
    admin: bool
    # Peut modifier et supprimer un secret sans propriétaire (`secrets:write`).
    admin_write: bool


async def secret_actor(conn: asyncpg.Connection, user: User) -> SecretActor:
    """Les droits de la personne sur les secrets, relus à chaque requête. Les capacités
    `secrets:*` sont globales : l'espace de la route n'y change rien."""
    held = await load_capabilities(conn, user)
    return SecretActor(
        user.id, admin=await is_admin(conn, user), admin_write="secrets:write" in held
    )


def can_select(secret: Secret, actor: SecretActor, *, personal: bool) -> bool:
    """`actor` peut-il choisir ce secret ? `personal` : pour un usage fait à son nom (il
    accepte alors son propre secret) ; faux : pour un objet de l'application, qui ne prend
    qu'un secret de l'application. Le secret d'une connexion d'espace : jamais."""
    if secret.space_id is not None:
        return False
    if secret.owner_id is not None:
        return personal and secret.owner_id == actor.user_id
    return actor.admin


async def db_list_selectable_secrets(
    conn: asyncpg.Connection, actor: SecretActor, category: str = "", *, personal: bool
) -> list[Secret]:
    """Les secrets que `actor` peut choisir (`can_select`), d'une catégorie ou de toutes."""
    rows = await conn.fetch(
        "SELECT * FROM secrets WHERE ($1 = '' OR category = $1) AND space_id IS NULL AND ("
        "(owner_id IS NULL AND $2) OR ($3 AND owner_id = $4)"
        ") ORDER BY slug",
        category,
        actor.admin,
        personal,
        actor.user_id,
    )
    return [Secret.from_row(row) for row in rows]


async def db_application_secret(
    conn: asyncpg.Connection, user: User, slug: str, *, saved: str | None = None
) -> Secret | None:
    """Le secret qu'un objet de l'application peut enregistrer : un secret de
    l'application que `user` peut choisir. `saved` : le slug déjà enregistré sur l'objet ;
    inchangé, il n'est pas choisi de nouveau et reste accepté. None sinon, comme pour un
    slug inconnu."""
    secret = await db_get_secret(conn, slug)
    if secret is None or secret.owner_id is not None or secret.space_id is not None:
        return None
    if slug != saved and not can_select(secret, await secret_actor(conn, user), personal=False):
        return None
    return secret


async def db_application_choices(
    conn: asyncpg.Connection, user: User, category: str, *, saved: Iterable[str | None] = ()
) -> list[dict[str, str]]:
    """Les secrets d'une catégorie qu'un écran d'administration propose pour un objet de
    l'application : slug et libellé, jamais de valeur. Les secrets déjà enregistrés
    (`saved`) restent dans la liste, pour que l'écran montre le réglage en place ; si
    `user` ne peut pas les choisir, leur libellé n'est pas donné (le slug, déjà connu de
    l'écran, en tient lieu)."""
    secrets = await db_list_selectable_secrets(
        conn, await secret_actor(conn, user), category, personal=False
    )
    choices = [{"slug": s.slug, "label": s.label} for s in secrets]
    listed = {choice["slug"] for choice in choices}
    for slug in dict.fromkeys(s for s in saved if s and s not in listed):
        choices.append({"slug": slug, "label": slug})
    return choices


async def db_usable_secret(
    conn: asyncpg.Connection, actor: SecretActor, slug: str
) -> Secret | None:
    """Le secret d'un usage fait au nom de `actor` : un secret qu'il peut choisir
    (`can_select`) ; None s'il n'existe pas ou ne lui est pas (ou plus) accessible."""
    secret = await db_get_secret(conn, slug)
    return secret if secret is not None and can_select(secret, actor, personal=True) else None


def can_remove_with_object(secret: Secret, actor: SecretActor) -> bool:
    """`actor` peut-il supprimer ce secret avec l'objet qui le désigne ? Son propre secret,
    oui (ticket 0c59c37d : les connexions par personne citent le secret de la personne) ;
    celui d'une autre personne, jamais ; un secret de l'application, seulement par la
    main de l'administrateur des secrets (`secrets:write`, ticket 8b109524). Le secret
    d'une connexion d'espace part avec elle, jamais par ce chemin."""
    if secret.space_id is not None:
        return False
    if secret.owner_id is not None:
        return secret.owner_id == actor.user_id
    return actor.admin_write


async def db_remove_secret_with_object(conn: asyncpg.Connection, user: User, slug: str) -> str:
    """Suppression d'un secret demandée avec celle de l'objet qui le désignait (connexion,
    connecteur OIDC) : « deleted », « in_use », « not_found », ou « kept » si `user` n'a
    pas le droit de supprimer ce secret (`can_remove_with_object`)."""
    secret = await db_get_secret(conn, slug)
    if secret is None:
        return "not_found"
    if not can_remove_with_object(secret, await secret_actor(conn, user)):
        return "kept"
    return await db_delete_secret_if_unused(conn, slug, owner_id=secret.owner_id)
