"""Arrivée d'un nouveau compte (epic 0b93ce3a, ticket 572f1c2e) : quelle configuration
d'inscription s'applique, ou refus. Une seule définition pour l'inscription
(`signup/service.py`) et pour la première connexion OIDC (`oidc/service.py`).

Gael, 05/12/2026 : « ossie refuse uniquement si on a mis des contraintes ». Le choix :
1. la configuration dont un domaine est exactement celui de l'adresse ;
2. sinon la configuration sans domaine (pas de restriction de population) ;
3. sinon : aucune configuration du tout → aucune contrainte (même pour une adresse OIDC
   non vérifiée, décision de Gael du 05/12/2026) ; au moins une → refus.
Ne vaut qu'à la **création** du compte : modifier une configuration ne touche aucun compte
existant (ni rattrapage, ni retrait).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg
import structlog

log = structlog.get_logger(__name__)

# Origine du rattachement posé à l'arrivée (contrainte `user_teams_origin_check`) : la
# synchro des groupes OIDC ne retire que l'origine `oidc`, jamais celle-ci.
DOMAIN_ORIGIN = "domain"


@dataclass(frozen=True)
class Arrival:
    """Ce que reçoit le nouveau compte. Tout à None : aucune configuration, ou une
    configuration sans équipe ni profil (profil global habituel, sans équipe : le compte ne
    voit rien tant qu'on ne lui donne pas accès). `by_domain` : choisie par le domaine de
    l'adresse (la page de bienvenue le cite alors)."""

    team_id: uuid.UUID | None = None
    profile_id: uuid.UUID | None = None
    by_domain: bool = False


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].strip().lower()


async def db_resolve_arrival(
    conn: asyncpg.Connection, email: str, *, verified: bool
) -> Arrival | None:
    """La configuration qui s'applique à `email`, ou None quand l'arrivée est refusée.

    `verified` : l'adresse est-elle sûre ? (l'inscription la confirme par mail avant de
    créer le compte ; l'OIDC dépend de `email_verified`)."""
    # Sécurité : une adresse non vérifiée ne matche JAMAIS une configuration à domaine —
    # n'importe qui peut se déclarer `@exemple.fr` chez un fournisseur et recevrait les
    # accès du domaine. Elle peut seulement tomber dans la configuration sans domaine.
    if verified:
        row = await conn.fetchrow(
            "SELECT c.team_id, c.profile_id FROM signup_config_domains d "
            "JOIN signup_configs c ON c.id = d.config_id WHERE d.domain = $1",
            email_domain(email),
        )
        if row is not None:
            return Arrival(row["team_id"], row["profile_id"], by_domain=True)
    # Le domaine exact a priorité ; la configuration sans domaine sert de défaut.
    row = await conn.fetchrow(
        "SELECT c.team_id, c.profile_id FROM signup_configs c WHERE NOT EXISTS "
        "(SELECT 1 FROM signup_config_domains d WHERE d.config_id = c.id) "
        "ORDER BY c.position LIMIT 1"
    )
    if row is not None:
        return Arrival(row["team_id"], row["profile_id"])
    # Sans aucune configuration, aucune contrainte — y compris pour une adresse OIDC non
    # vérifiée. Gael, 05/12/2026 : « oui on accepte s'il s'est connecté en oidc. […] s'il
    # n'y en a pas il ne voit rien. » Le compte naît sans équipe (page de bienvenue
    # « demandez l'accès »). Le rapprochement d'un compte existant reste interdit pour une
    # adresse non vérifiée : c'est `decide_link` qui refuse, avant d'arriver ici.
    if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM signup_configs)"):
        return Arrival()
    return None


async def db_join_arrival_team(
    conn: asyncpg.Connection, user_id: uuid.UUID, arrival: Arrival
) -> None:
    """Rattache un compte qui vient d'être créé à l'équipe de sa configuration. À appeler
    dans la transaction de la création (jamais avant la confirmation de l'adresse)."""
    if arrival.team_id is None:
        return
    await conn.execute(
        "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, $3) "
        "ON CONFLICT (user_id, team_id) DO NOTHING",
        user_id,
        arrival.team_id,
        DOMAIN_ORIGIN,
    )
    log.info("arrival_team_joined", user_id=str(user_id), team_id=str(arrival.team_id))


async def db_domain_has_config(conn: asyncpg.Connection, email: str) -> bool:
    found = await conn.fetchval(
        "SELECT 1 FROM signup_config_domains WHERE domain = $1", email_domain(email)
    )
    return found is not None
