"""Qui peut choisir, et utiliser, un secret (ticket 8b109524).

Trois sortes de secrets :

- le secret **d'une personne** (`owner_id`) : elle seule le voit, le choisit, le modifie
  et le supprime ;
- le secret **sans propriétaire** : seul l'administrateur de l'instance le choisit (faille
  H11). Les capacités `secrets:read` / `secrets:write` donnent la liste et la gestion du
  coffre (créer, modifier, partager, supprimer), jamais le choix : sinon un profil délégué
  enverrait le secret vers l'adresse qu'il saisit. C'est le cas de tous les secrets d'avant
  le ticket ;
- le secret sans propriétaire **partagé** (`shared`) : toute personne connectée peut le
  choisir, jamais voir sa valeur, et seulement vers ses cibles (faille H4).

Deux familles d'usages :

- les **objets de l'application** (`usages.SECRET_USAGES` : connexions aux forges et aux
  bases, connecteurs OIDC, serveur de mail, réglage d'un compagnon, flux surveillés).
  Réglés en administration, ils servent tout le monde et tournent sans personne au nom de
  qui agir (connexion anonyme, tâche de fond, collecte). Ils n'acceptent qu'un secret
  **sans propriétaire** que l'appelant peut choisir (`db_application_secret`). Une fois
  enregistré, ce secret est celui de l'objet : `service.resolve_secret_value` le lit pour
  l'application, et retirer le partage empêche seulement de le choisir de nouveau ;
- les **usages faits au nom d'une personne** (les imports par API aujourd'hui, les
  connexions du lot 2 des compagnons demain). Ils acceptent aussi le secret de la
  personne, et le secret est vérifié **à chaque utilisation**, pour la personne qui agit
  (`db_usable_secret`, `resolve_secret_value_for`). Retirer le partage ou supprimer le
  secret donne donc une erreur explicite à l'utilisation suivante. Plus aucune tolérance
  pour un secret d'avant le ticket au partage jamais réglé (décision de Gael, ticket
  1491e6ba) : il est signalé, et l'import qui le cite le dit.

Un secret que l'appelant ne peut pas choisir répond partout comme un slug inconnu : son
existence n'est pas révélée.

Le secret d'une connexion d'espace (`space_id`, ticket bafcd5de) n'est qu'à elle : personne
ne le choisit, pas même l'administrateur de l'instance, et il ne se supprime qu'avec elle.

Choisir un secret ne suffit pas à l'envoyer n'importe où (faille H4, migration 0140) : un
secret partagé ne part que vers ses cibles autorisées, au choix comme à chaque envoi
(`secretstore/targets.py`). Les fonctions de choix prennent donc la cible de l'usage ;
le refus est nommé (`secret_target_not_allowed`), le secret étant déjà connu de qui peut
le choisir.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

import asyncpg
import structlog

from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.models import Secret, User
from ossie_studio.profiles.service import is_admin, load_capabilities
from ossie_studio.secretstore.service import (
    SecretNotFoundError,
    db_get_secret,
    decrypt_secret_to,
)
from ossie_studio.secretstore.targets import require_target
from ossie_studio.secretstore.usages import db_delete_secret_if_unused

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class SecretActor:
    """La personne au nom de qui un secret est choisi ou utilisé."""

    user_id: uuid.UUID
    # Administrateur de l'instance (profil Administrateur, personnel ou d'équipe) : lui
    # seul choisit un secret sans propriétaire non partagé (faille H11, décision de Gael du
    # 17/12/2026). `secrets:read` et `secrets:write` n'y suffisent plus.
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
    qu'un secret sans propriétaire. Le secret d'une connexion d'espace : jamais."""
    if secret.space_id is not None:
        return False
    if secret.owner_id is not None:
        return personal and secret.owner_id == actor.user_id
    return secret.shared is True or actor.admin


def can_use(secret: Secret, actor: SecretActor) -> bool:
    """`actor` peut-il utiliser ce secret, pour un usage fait à son nom ? Oui s'il peut le
    choisir, et seulement alors.

    Décision de Gael (ticket 1491e6ba, décision A) : la tolérance qui laissait un secret
    d'avant le ticket 8b109524 (partage jamais réglé, `shared` nul) servir une référence
    déjà enregistrée est retirée. Elle laissait un secret gardé par l'administrateur partir
    au nom de personnes qui ne pouvaient pas le choisir. Ces secrets sont signalés
    (`db_report_unsettled_secrets` au démarrage, marque de la page Secrets) et l'import qui
    les cite reçoit un refus nommé (`is_sharing_unsettled`), jamais un échec muet."""
    return can_select(secret, actor, personal=True)


def is_sharing_unsettled(secret: Secret) -> bool:
    """Secret sans propriétaire dont l'administrateur n'a jamais réglé le partage (`shared`
    nul) : tous ceux d'avant le ticket 8b109524. Partager puis retirer le partage le règle
    (`shared` faux)."""
    return secret.owner_id is None and secret.shared is None


async def db_list_selectable_secrets(
    conn: asyncpg.Connection, actor: SecretActor, category: str = "", *, personal: bool
) -> list[Secret]:
    """Les secrets que `actor` peut choisir (`can_select`), d'une catégorie ou de toutes."""
    rows = await conn.fetch(
        "SELECT * FROM secrets WHERE ($1 = '' OR category = $1) AND space_id IS NULL AND ("
        "(owner_id IS NULL AND (shared IS TRUE OR $2)) OR ($3 AND owner_id = $4)"
        ") ORDER BY slug",
        category,
        actor.admin,
        personal,
        actor.user_id,
    )
    return [Secret.from_row(row) for row in rows]


async def db_application_secret(
    conn: asyncpg.Connection,
    user: User,
    slug: str,
    *,
    saved: str | None = None,
    target: str | None,
) -> Secret | None:
    """Le secret qu'un objet de l'application peut enregistrer : un secret sans
    propriétaire que `user` peut choisir. `saved` : le slug déjà enregistré sur l'objet ;
    inchangé, il n'est pas choisi de nouveau et reste accepté. None sinon, comme pour un
    slug inconnu. `target` : où l'objet enverra le secret ; un secret partagé hors de ses
    cibles est refusé (`SecretTargetRefusedError`), même déjà enregistré."""
    secret = await db_get_secret(conn, slug)
    if secret is None or secret.owner_id is not None:
        return None
    if slug != saved and not can_select(secret, await secret_actor(conn, user), personal=False):
        return None
    require_target(secret, target)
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
    """Le secret d'un usage fait au nom de `actor` (`can_use`) ; None s'il n'existe pas ou
    ne lui est pas (ou plus) accessible."""
    secret = await db_get_secret(conn, slug)
    return secret if secret is not None and can_use(secret, actor) else None


async def db_report_unsettled_secrets(
    conn: asyncpg.Connection, categories: tuple[str, ...]
) -> list[str]:
    """Signale aux administrateurs, au démarrage, les secrets de ces catégories (celles des
    imports par API) dont le partage n'a jamais été réglé : depuis le retrait de la
    tolérance (décision de Gael, ticket 1491e6ba), les imports qui les citent sont refusés
    à qui n'administre pas les secrets, tant que le partage n'est pas réglé. Les slugs
    seulement, jamais une valeur. Les imports eux-mêmes vivent dans les fichiers des
    branches : ils sont nommés au journal à chaque refus (`import_secret_sharing_unsettled`)
    et, avant tout refus, sur la page Secrets d'après l'index des documents (ticket
    666d7d9a, `imports/secret_citations.py`)."""
    slugs: list[str] = [
        row["slug"]
        for row in await conn.fetch(
            "SELECT slug FROM secrets WHERE owner_id IS NULL AND shared IS NULL "
            "AND category = ANY($1::text[]) ORDER BY slug",
            list(categories),
        )
    ]
    if slugs:
        log.warning("secrets_sharing_unsettled", count=len(slugs), slugs=slugs)
    return slugs


async def resolve_secret_value_for(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    slug: str,
    actor: SecretActor,
    *,
    target: str | None,
) -> SecretValue:
    """La valeur d'un secret pour un usage fait au nom de `actor`, sous le type opaque,
    à envoyer vers `target`. Secret inconnu, secret d'un autre, partage retiré :
    `SecretNotFoundError`, la même erreur explicite dans les trois cas (jamais une valeur
    vide) ; secret partagé hors de ses cibles : `SecretTargetRefusedError`."""
    secret = await db_usable_secret(conn, actor, slug)
    if secret is None:
        raise SecretNotFoundError(slug)
    return decrypt_secret_to(crypto, secret, target)


def can_remove_with_object(secret: Secret, actor: SecretActor) -> bool:
    """`actor` peut-il supprimer ce secret avec l'objet qui le désigne ? Son propre secret,
    oui (ticket 0c59c37d : les connexions par personne citent le secret de la personne) ;
    celui d'une autre personne, jamais ; un secret sans propriétaire, partagé ou non,
    seulement par la main de l'administrateur (`secrets:write`, ticket 8b109524). Le secret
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
