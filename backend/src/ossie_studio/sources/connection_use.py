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

import asyncpg

from ossie_studio.connections.space_connections import (
    db_space_connection_by_slug,
    db_space_db_connection_by_slug,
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
    if db is None or db.engine != engine:
        raise not_in_space(slug)
    return db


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
    restauration les refuse d'emblée, avec la même règle que l'écran."""
    outside: list[str] = []
    for slug, manifest in sorted(brought.items()):
        try:
            if manifest.type == GIT_TYPE:
                await forge_for_source(conn, space_id, manifest)
            else:
                await database_for_source(conn, space_id, manifest)
        except SourceError:
            outside.append(slug)
    return outside
