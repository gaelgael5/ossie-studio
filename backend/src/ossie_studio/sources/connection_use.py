"""Une source ne cite qu'une connexion de son espace (epic 20eafba0, ticket d6c0e8f2).

Décision de Gael (17 et 18/12/2026) : une source d'un espace ne cite qu'une connexion de
cet espace — forge pour une source Git, base ou org Salesforce du même moteur pour les
autres. Il n'y a plus d'exception « ce qui est publié fait foi » pour les connexions.

Une source cite sa connexion par son slug, dans un manifeste que plusieurs voies écrivent :
l'écran, l'agent, une sauvegarde de brouillon restaurée, ou un commit poussé directement
dans le dépôt de l'espace. Le contrôle à l'écriture ne suffit donc pas : chaque usage
(collecte, recherches dans le dépôt, surveillance de branche) passe par les fonctions de
ce module, **avant** de lire le secret. Elles cherchent la connexion dans l'espace de la
source, et nulle part ailleurs (`space_connections.serves_space`) : une connexion d'un
autre espace, ou une connexion personnelle, n'est pas trouvée — pour personne,
administrateur global compris.

Une source écrite avant ce ticket, qui cite une connexion personnelle, est refusée à
l'usage avec le même message : il dit de choisir une connexion de l'espace.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

import asyncpg

from ossie_studio.connections.space_connections import (
    db_list_space_connections,
    db_list_space_db_connections,
    db_space_connection_by_slug,
    db_space_db_connection_by_slug,
    serves_space,
)
from ossie_studio.models import Connection, DbConnection
from ossie_studio.sources.manifest import GIT_TYPE, SourceManifest
from ossie_studio.sources.source_error import SourceError

# Refus nommé, à l'écriture comme à l'usage : la connexion citée n'est pas une connexion
# de l'espace de la source (ou pas du moteur de la source).
NOT_IN_SPACE = "source_connection_not_in_space"


def connection_table(source_type: str) -> str:
    """La table qui porte la connexion d'une source de ce type : forges pour Git, bases
    et orgs Salesforce pour les autres."""
    return "connections" if source_type == GIT_TYPE else "db_connections"


def not_in_space(connection: str) -> SourceError:
    return SourceError(NOT_IN_SPACE, 400, connection=connection)


def usable_database(found: DbConnection, space_id: uuid.UUID, engine: str) -> bool:
    """La règle d'une source de base ou Salesforce : la connexion sert dans l'espace de la
    source (`serves_space`) et a le moteur de la source. Commune à la garde d'usage
    (`space_database`) et aux listes (`SpaceConnectionIndex`) ; pour une forge, la règle
    est `serves_space` seule."""
    return serves_space(found, space_id) and found.engine == engine


async def space_forge(conn: asyncpg.Connection, space_id: uuid.UUID, slug: str) -> Connection:
    """La forge `slug` de l'espace `space_id`, ou le refus `NOT_IN_SPACE`."""
    forge = await db_space_connection_by_slug(conn, space_id, slug)
    if forge is None:
        raise not_in_space(slug)
    return forge


async def space_database(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, engine: str
) -> DbConnection:
    """La connexion de base ou Salesforce `slug` de l'espace `space_id`, du moteur
    `engine`, ou le refus `NOT_IN_SPACE`. Un autre moteur est refusé de même : la source
    ne peut pas s'en servir."""
    db = await db_space_db_connection_by_slug(conn, space_id, slug)
    if db is None or not usable_database(db, space_id, engine):
        raise not_in_space(slug)
    return db


@dataclass(frozen=True)
class SpaceConnectionIndex:
    """Les connexions d'un espace, lues une fois pour toute une liste de sources
    (ticket 1744d1c0) : la liste des sources de l'écran et celle de l'agent
    (`list_documents`, type `source`) disent avec elles, sans une requête par source,
    quelle source cite une connexion qui n'est pas de l'espace. Même règle que la garde
    d'usage (`serves_space`, `usable_database`) ; la garde, elle, relit la base à chaque
    usage."""

    space_id: uuid.UUID
    forges: Mapping[str, Connection]
    databases: Mapping[str, DbConnection]

    def forge(self, slug: str) -> Connection | None:
        found = self.forges.get(slug)
        return found if found is not None and serves_space(found, self.space_id) else None

    def database(self, slug: str, engine: str) -> DbConnection | None:
        found = self.databases.get(slug)
        return (
            found if found is not None and usable_database(found, self.space_id, engine) else None
        )

    def cited(self, source_type: str, slug: str) -> Connection | DbConnection | None:
        """La connexion que peut citer une source de ce type sous ce slug : une forge de
        l'espace pour Git, une base ou une org Salesforce de l'espace du même moteur pour
        les autres ; None sinon (connexion personnelle, d'un autre espace, d'un autre
        moteur, ou inconnue)."""
        if source_type == GIT_TYPE:
            return self.forge(slug)
        return self.database(slug, source_type)


async def db_space_connection_index(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> SpaceConnectionIndex:
    """Les forges et les bases de l'espace `space_id`, en deux requêtes quel que soit le
    nombre de sources à résoudre."""
    forges = await db_list_space_connections(conn, space_id)
    databases = await db_list_space_db_connections(conn, space_id)
    return SpaceConnectionIndex(
        space_id,
        {c.slug: c for c in forges},
        {d.slug: d for d in databases},
    )


def connection_payload(found: Connection | DbConnection) -> dict[str, object]:
    """De quoi afficher la connexion d'une source. Jamais de valeur secrète."""
    if isinstance(found, Connection):
        return {"slug": found.slug, "label": found.label, "kind": "forge", "forge": found.forge}
    return {"slug": found.slug, "label": found.label, "kind": "db", "engine": found.engine}


def connection_shown(
    index: SpaceConnectionIndex, source_type: str, connection: str
) -> dict[str, object] | None:
    """De quoi afficher, dans une liste, la connexion que cite une source ; None si ce n'est
    pas une connexion de l'espace du bon genre (`connection_problem` le dit alors)."""
    found = index.cited(source_type, connection)
    return connection_payload(found) if found is not None else None


def connection_problem(shown: dict[str, object] | None) -> str | None:
    """Ce qui ne va pas avec la connexion d'une source lisible (ticket 1744d1c0) :
    `NOT_IN_SPACE` quand `connection_shown` ne la trouve pas, sinon None. Le même champ,
    calculé de la même façon, dans la liste des sources de l'écran (`entry_payload`) et
    dans celle de l'agent (`list_documents`, type `source`). Ce n'est pas une erreur de
    lecture : `ok` reste vrai ; la source est seulement inutilisable tant qu'elle ne cite
    pas une connexion de l'espace (la collecte la refuse avec ce même code)."""
    return None if shown is not None else NOT_IN_SPACE


async def forge_for_source(
    conn: asyncpg.Connection, space_id: uuid.UUID, manifest: SourceManifest
) -> Connection:
    """Garde d'usage d'une source Git : sa forge, prise dans l'espace de la source. À
    appeler avant de lire le jeton, quelle que soit la voie (collecte, recherche dans le
    dépôt, surveillance), et quel que soit l'état du manifeste (brouillon ou publié)."""
    return await space_forge(conn, space_id, manifest.connection)


async def database_for_source(
    conn: asyncpg.Connection, space_id: uuid.UUID, manifest: SourceManifest
) -> DbConnection:
    """Garde d'usage d'une source de base ou Salesforce, comme `forge_for_source`."""
    return await space_database(conn, space_id, manifest.connection, manifest.type)


async def manifests_outside_space(
    conn: asyncpg.Connection, space_id: uuid.UUID, brought: Mapping[str, SourceManifest]
) -> list[str]:
    """Parmi des manifestes apportés dans un brouillon sans passer par l'écran (slug du
    répertoire → manifeste : une sauvegarde restaurée), les slugs de ceux qui citent une
    connexion qui n'est pas une connexion de l'espace `space_id` du bon genre (connexion
    personnelle, d'un autre espace, ou absente). Ils seraient refusés à l'usage : la
    restauration les refuse d'emblée, avec la même règle que l'écran et en une lecture
    des connexions de l'espace."""
    index = await db_space_connection_index(conn, space_id)
    return [
        slug
        for slug, manifest in sorted(brought.items())
        if index.cited(manifest.type, manifest.connection) is None
    ]
