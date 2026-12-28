"""La connexion qu'une source cite (epic 20eafba0, ticket d6c0e8f2 ; epic deaa6d1c, ticket
7ed258bb).

Une source de l'espace S cite sa connexion par son slug, dans un manifeste que plusieurs
voies écrivent : l'écran, l'agent, une sauvegarde de brouillon restaurée, ou un commit
poussé directement dans le dépôt de l'espace. La connexion trouvée est l'une des deux
suivantes, et jamais une autre (connexion d'un autre espace, connexion personnelle sans
espace) — forge pour une source Git, base ou org Salesforce du même moteur pour les autres :

- **la connexion d'espace** de ce slug dans S (`space_connections`, lectures scellées par
  l'absence de propriétaire) : sa règle est inchangée ;
- **la connexion personnelle** de ce slug déclarée dans S (décisions de Gael, 24 et
  25/12/2026, qui remplacent la décision 4 de l'epic 20eafba0).

Une connexion personnelle citée :

- **se choisit** par son propriétaire seul. Un administrateur global ou de l'espace garde
  celle qu'une source cite déjà, ou la remplace ; il ne choisit pas celle d'une troisième
  personne (`chosen_connection`) ;
- **la source se modifie ou se supprime** par son propriétaire, un administrateur global ou
  un administrateur de l'espace (`check_may_modify`, 403 `PERSONAL_LOCKED`) ;
- **se collecte par tout le monde**, avec le jeton du propriétaire, à deux conditions
  contrôlées à **chaque usage**, avant de lire le secret (`forge_for_source`,
  `database_for_source`) : le propriétaire peut encore déclarer des sources dans S
  (`OWNER_LOST` sinon), et les paramètres du manifeste ont une empreinte enregistrée par
  Ossie (`connection_prints.py`, `PRINT_MISMATCH` sinon).

La surveillance automatique de branche ne suit qu'une connexion d'espace (`space_forge`).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import structlog

from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.connections.personal import (
    can_declare_in,
    db_list_personal_dbs_in_space,
    db_list_personal_forges_in_space,
    db_owner_labels,
    db_personal_db_in_space,
    db_personal_forge_in_space,
)
from ossie_studio.connections.space_connections import (
    db_list_space_connections,
    db_list_space_db_connections,
    db_space_connection_by_slug,
    db_space_db_connection_by_slug,
    serves_space,
)
from ossie_studio.models import Connection, DbConnection, User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources.connection_prints import (
    access_digest,
    db_branch_prints,
    db_print_known,
    db_record_print,
)
from ossie_studio.sources.manifest import GIT_TYPE, SourceManifest
from ossie_studio.sources.source_error import SourceError

log = structlog.get_logger(__name__)

# Refus nommé, à l'écriture comme à l'usage : la connexion citée n'est ni une connexion de
# l'espace de la source, ni une connexion personnelle déclarée dans cet espace (ou pas du
# moteur de la source).
NOT_IN_SPACE = "source_connection_not_in_space"
# Les paramètres de la source n'ont pas d'empreinte enregistrée par Ossie : le propriétaire
# ou un administrateur doit les valider en enregistrant la source.
PRINT_MISMATCH = "source_connection_print_mismatch"
# Le propriétaire de la connexion personnelle ne peut plus déclarer de sources dans
# l'espace : un administrateur doit choisir une autre connexion.
OWNER_LOST = "source_connection_owner_lost_rights"
# La source cite la connexion personnelle d'une autre personne : seuls elle et les
# administrateurs la modifient.
PERSONAL_LOCKED = "source_personal_connection_locked"
# Le droit qui permet de modifier la source d'une autre personne (l'administrateur global
# le tient sur tout espace).
SPACE_ADMIN = "spaces:admin"

Cited = Connection | DbConnection


def connection_table(source_type: str) -> str:
    """La table qui porte la connexion d'une source de ce type : forges pour Git, bases
    et orgs Salesforce pour les autres."""
    return "connections" if source_type == GIT_TYPE else "db_connections"


def not_in_space(connection: str) -> SourceError:
    return SourceError(NOT_IN_SPACE, 400, connection=connection)


def usable_database(found: DbConnection, space_id: uuid.UUID, engine: str) -> bool:
    """La règle d'une connexion d'espace pour une source de base ou Salesforce : elle sert
    dans l'espace de la source (`serves_space`) et a le moteur de la source."""
    return serves_space(found, space_id) and found.engine == engine


def _personal_of(found: Cited | None, space_id: uuid.UUID, source_type: str) -> bool:
    """`found` est-elle une connexion personnelle déclarée dans `space_id`, du bon genre
    pour une source de ce type ?"""
    if found is None or found.owner_id is None or found.space_id != space_id:
        return False
    if source_type == GIT_TYPE:
        return isinstance(found, Connection)
    return isinstance(found, DbConnection) and found.engine == source_type


# --- Connexions d'espace seules (surveillance de branche) ----------------------------------


async def space_forge(conn: asyncpg.Connection, space_id: uuid.UUID, slug: str) -> Connection:
    """La forge d'espace `slug` de l'espace `space_id`, ou le refus `NOT_IN_SPACE`. Une
    connexion personnelle n'est pas trouvée ici : la surveillance de branche n'en suit
    aucune."""
    forge = await db_space_connection_by_slug(conn, space_id, slug)
    if forge is None:
        raise not_in_space(slug)
    return forge


async def space_database(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, engine: str
) -> DbConnection:
    """La connexion de base ou Salesforce d'espace `slug`, du moteur `engine`, ou le refus
    `NOT_IN_SPACE`."""
    db = await db_space_db_connection_by_slug(conn, space_id, slug)
    if db is None or not usable_database(db, space_id, engine):
        raise not_in_space(slug)
    return db


# --- La connexion citée : d'espace, ou personnelle de l'espace ----------------------------


async def db_cited_connection(
    conn: asyncpg.Connection, space_id: uuid.UUID, source_type: str, slug: str
) -> Cited | None:
    """La connexion que cite le slug `slug` pour une source de ce type dans l'espace
    `space_id` : celle de l'espace, sinon la connexion personnelle déclarée dans l'espace ;
    None sinon. Le slug est unique dans l'espace, toutes connexions confondues."""
    if source_type == GIT_TYPE:
        forge = await db_space_connection_by_slug(conn, space_id, slug)
        if forge is not None:
            return forge
        personal: Cited | None = await db_personal_forge_in_space(conn, space_id, slug)
    else:
        db = await db_space_db_connection_by_slug(conn, space_id, slug)
        if db is not None:
            return db if usable_database(db, space_id, source_type) else None
        personal = await db_personal_db_in_space(conn, space_id, slug)
    return personal if _personal_of(personal, space_id, source_type) else None


async def owner_serves(conn: asyncpg.Connection, owner_id: uuid.UUID, space_id: uuid.UUID) -> bool:
    """Le propriétaire d'une connexion personnelle peut-il encore la faire servir dans cet
    espace ? Il faut qu'il puisse y déclarer des sources (`personal.can_declare_in`), et que
    son compte ne soit pas désactivé. Relu à chaque usage."""
    owner = await db_get_user_by_id(conn, owner_id)
    if owner is None or owner.disabled_at is not None:
        return False
    return await can_declare_in(conn, owner, space_id)


async def _owner_label(conn: asyncpg.Connection, owner_id: uuid.UUID) -> str:
    return (await db_owner_labels(conn, {owner_id})).get(owner_id, "")


async def _personal_refusal(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    manifest: SourceManifest,
    found: Cited,
) -> str | None:
    """Le refus qu'oppose une connexion personnelle à son usage par cette source (son
    propriétaire n'a plus les droits, ou l'empreinte manque), None si elle sert. None aussi
    pour une connexion d'espace, qui n'a ni propriétaire ni empreinte."""
    if found.owner_id is None:
        return None
    if not await owner_serves(conn, found.owner_id, space_id):
        return OWNER_LOST
    digest = access_digest(manifest.type, manifest.connection, manifest.parameters, found)
    if not await db_print_known(conn, space_id, branch_id, manifest.slug, digest):
        return PRINT_MISMATCH
    return None


async def _guard_personal(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    manifest: SourceManifest,
    found: Cited,
) -> None:
    """Les contrôles d'une connexion personnelle à l'usage : propriétaire, puis empreinte."""
    if found.owner_id is None:
        return
    refusal = await _personal_refusal(conn, space_id, branch_id, manifest, found)
    if refusal == OWNER_LOST:
        raise SourceError(OWNER_LOST, 409, connection=manifest.connection)
    if refusal == PRINT_MISMATCH:
        log.info(
            "source_connection_print_refused",
            space_id=str(space_id),
            branch_id=str(branch_id),
            source=manifest.slug,
            connection=manifest.connection,
        )
        raise SourceError(
            PRINT_MISMATCH,
            409,
            connection=manifest.connection,
            owner=await _owner_label(conn, found.owner_id),
        )
    # Le journal dit quelle connexion a servi, et à qui elle est.
    log.info(
        "source_personal_connection_used",
        space_id=str(space_id),
        source=manifest.slug,
        connection=manifest.connection,
        owner_id=str(found.owner_id),
    )


async def _for_source(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID, manifest: SourceManifest
) -> Cited:
    found = await db_cited_connection(conn, space_id, manifest.type, manifest.connection)
    if found is None:
        raise not_in_space(manifest.connection)
    await _guard_personal(conn, space_id, branch_id, manifest, found)
    return found


async def forge_for_source(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID, manifest: SourceManifest
) -> Connection:
    """Garde d'usage d'une source Git : sa forge, prise dans l'espace de la source, avec
    les contrôles d'une connexion personnelle (propriétaire, empreinte sur la branche
    `branch_id`). À appeler avant de lire le jeton, quelle que soit la voie (collecte,
    recherche dans le dépôt) et quel que soit l'état du manifeste (brouillon ou publié)."""
    found = await _for_source(conn, space_id, branch_id, manifest)
    assert isinstance(found, Connection)
    return found


async def db_linkable_forge(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID, manifest: SourceManifest
) -> Connection | None:
    """La forge d'une source Git pour bâtir ses liens « Ouvrir dans la forge », ou None.
    Mêmes règles que `forge_for_source` (connexion de l'espace, ou personnelle déclarée
    dans l'espace avec son propriétaire en droits et l'empreinte sur la branche), mais sans
    refus ni journal d'usage : un lien ne lit aucun jeton, et l'absence de lien suffit
    (« pas de lien plutôt qu'un lien faux », ticket d6c0e8f2). Le lien se montre à toute
    personne qui explore la source (décision de Gael, 28/12/2026)."""
    found = await db_cited_connection(conn, space_id, manifest.type, manifest.connection)
    if not isinstance(found, Connection):
        return None
    if await _personal_refusal(conn, space_id, branch_id, manifest, found) is not None:
        return None
    return found


async def database_for_source(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID, manifest: SourceManifest
) -> DbConnection:
    """Garde d'usage d'une source de base ou Salesforce, comme `forge_for_source`."""
    found = await _for_source(conn, space_id, branch_id, manifest)
    assert isinstance(found, DbConnection)
    return found


# --- À l'écriture --------------------------------------------------------------------------


async def administers(conn: asyncpg.Connection, user: User, space_id: uuid.UUID) -> bool:
    """Administrateur global ou administrateur de l'espace."""
    return SPACE_ADMIN in await load_capabilities(conn, user, space_id)


async def chosen_connection(
    conn: asyncpg.Connection,
    user: User,
    space_id: uuid.UUID,
    source_type: str,
    slug: str,
    *,
    kept: str | None = None,
) -> Cited:
    """La connexion que `user` peut faire citer à une source qu'il enregistre : une
    connexion de l'espace ; l'une de ses connexions personnelles de l'espace ; ou, s'il
    administre l'espace, la connexion personnelle que la source citait déjà (`kept`). La
    connexion personnelle d'une autre personne répond comme une inconnue. Contrôlé avant
    toute lecture de jeton (la sonde de branche en lit un)."""
    found = await db_cited_connection(conn, space_id, source_type, slug)
    if found is None:
        raise not_in_space(slug)
    if found.owner_id is None:
        return found
    if found.owner_id != user.id and not (slug == kept and await administers(conn, user, space_id)):
        raise not_in_space(slug)
    if not await owner_serves(conn, found.owner_id, space_id):
        raise SourceError(OWNER_LOST, 409, connection=slug)
    return found


async def check_may_modify(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, manifest: SourceManifest
) -> None:
    """Modifier ou supprimer une source qui cite la connexion personnelle d'une autre
    personne : réservé à un administrateur global ou de l'espace (403 sinon)."""
    found = await db_cited_connection(conn, space_id, manifest.type, manifest.connection)
    if found is None or found.owner_id is None or found.owner_id == user.id:
        return
    if await administers(conn, user, space_id):
        return
    raise SourceError(
        PERSONAL_LOCKED,
        403,
        connection=manifest.connection,
        owner=await _owner_label(conn, found.owner_id),
    )


async def record_access_print(
    conn: asyncpg.Connection,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    manifest: SourceManifest,
) -> None:
    """Après l'enregistrement d'une source par Ossie, par une personne que
    `chosen_connection` a autorisée : l'empreinte de ce qu'elle lit, si elle cite une
    connexion personnelle (une connexion d'espace n'en a pas besoin)."""
    found = await db_cited_connection(conn, space_id, manifest.type, manifest.connection)
    if found is None or found.owner_id is None:
        return
    await db_record_print(
        conn,
        space_id=space_id,
        branch_id=branch_id,
        source_slug=manifest.slug,
        digest=access_digest(manifest.type, manifest.connection, manifest.parameters, found),
        recorded_by=user.id,
    )


# --- Les listes de sources : une lecture pour toutes -------------------------------------


@dataclass(frozen=True)
class SpaceConnectionIndex:
    """Les connexions qu'une source de l'espace peut citer, lues une fois pour toute une
    liste de sources (ticket 1744d1c0) : la liste des sources de l'écran et celle de l'agent
    (`list_documents`, type `source`) disent avec elles, sans une requête par source, quelle
    source ne peut pas servir et pourquoi. Même règle que la garde d'usage ; la garde, elle,
    relit la base à chaque usage."""

    space_id: uuid.UUID
    forges: Mapping[str, Connection]
    databases: Mapping[str, DbConnection]
    personal_forges: Mapping[str, Connection] = field(default_factory=dict)
    personal_databases: Mapping[str, DbConnection] = field(default_factory=dict)
    # Empreintes enregistrées sur la branche listée, par source ; vide sans branche.
    prints: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # Les propriétaires qui peuvent encore faire servir leurs connexions dans l'espace.
    serving_owners: frozenset[uuid.UUID] = frozenset()
    owner_labels: Mapping[uuid.UUID, str] = field(default_factory=dict)

    def forge(self, slug: str) -> Connection | None:
        found = self.forges.get(slug)
        if found is not None and serves_space(found, self.space_id):
            return found
        personal = self.personal_forges.get(slug)
        return personal if _personal_of(personal, self.space_id, GIT_TYPE) else None

    def database(self, slug: str, engine: str) -> DbConnection | None:
        found = self.databases.get(slug)
        if found is not None:
            return found if usable_database(found, self.space_id, engine) else None
        personal = self.personal_databases.get(slug)
        return personal if _personal_of(personal, self.space_id, engine) else None

    def cited(self, source_type: str, slug: str) -> Cited | None:
        """La connexion que cite une source de ce type sous ce slug : d'espace ou
        personnelle de l'espace, du bon genre ; None sinon."""
        if source_type == GIT_TYPE:
            return self.forge(slug)
        return self.database(slug, source_type)

    def problem(
        self, source_type: str, slug: str, source_slug: str, parameters: Mapping[str, Any]
    ) -> str | None:
        """Ce qui empêche la source de servir, avec le même code que la garde d'usage ;
        None si rien."""
        found = self.cited(source_type, slug)
        if found is None:
            return NOT_IN_SPACE
        if found.owner_id is None:
            return None
        if found.owner_id not in self.serving_owners:
            return OWNER_LOST
        digest = access_digest(source_type, slug, parameters, found)
        return None if digest in self.prints.get(source_slug, frozenset()) else PRINT_MISMATCH

    def owner_label(self, found: Cited) -> str:
        return self.owner_labels.get(found.owner_id, "") if found.owner_id else ""


async def db_space_connection_index(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID | None = None
) -> SpaceConnectionIndex:
    """Les connexions de l'espace `space_id`, ses connexions personnelles et, avec
    `branch_id`, les empreintes de la branche : un nombre de requêtes fixe quel que soit le
    nombre de sources à résoudre (plus une par propriétaire distinct)."""
    forges = await db_list_space_connections(conn, space_id)
    databases = await db_list_space_db_connections(conn, space_id)
    personal_forges = await db_list_personal_forges_in_space(conn, space_id)
    personal_dbs = await db_list_personal_dbs_in_space(conn, space_id)
    personal: list[Cited] = [*personal_forges, *personal_dbs]
    owners = {c.owner_id for c in personal if c.owner_id is not None}
    serving = frozenset([o for o in owners if await owner_serves(conn, o, space_id)])
    prints = await db_branch_prints(conn, space_id, branch_id) if branch_id is not None else {}
    return SpaceConnectionIndex(
        space_id,
        {c.slug: c for c in forges},
        {d.slug: d for d in databases},
        {c.slug: c for c in personal_forges},
        {d.slug: d for d in personal_dbs},
        prints,
        serving,
        await db_owner_labels(conn, set(owners)),
    )


def connection_payload(found: Cited, owner_label: str | None = None) -> dict[str, object]:
    """De quoi afficher la connexion d'une source. Jamais de valeur secrète. Une connexion
    personnelle est marquée, avec le nom de son propriétaire."""
    if isinstance(found, Connection):
        shown: dict[str, object] = {
            "slug": found.slug, "label": found.label, "kind": "forge", "forge": found.forge
        }  # fmt: skip
    else:
        shown = {"slug": found.slug, "label": found.label, "kind": "db", "engine": found.engine}
    if found.owner_id is not None:
        shown["personal"] = True
        shown["owner_id"] = str(found.owner_id)
        shown["owner_label"] = owner_label or ""
    return shown


def connection_shown(
    index: SpaceConnectionIndex, source_type: str, connection: str
) -> dict[str, object] | None:
    """De quoi afficher, dans une liste, la connexion que cite une source ; None si ce n'est
    pas une connexion que la source peut citer (`connection_problem` le dit alors)."""
    found = index.cited(source_type, connection)
    return connection_payload(found, index.owner_label(found)) if found is not None else None


def connection_problem(
    index: SpaceConnectionIndex,
    source_type: str,
    connection: str,
    source_slug: str,
    parameters: Mapping[str, Any],
) -> str | None:
    """Ce qui ne va pas avec la connexion d'une source lisible (tickets 1744d1c0 et
    7ed258bb) : `NOT_IN_SPACE`, `OWNER_LOST` ou `PRINT_MISMATCH`, calculés comme la garde
    d'usage ; None sinon. Le même champ, calculé de la même façon, dans la liste des sources
    de l'écran et dans celle de l'agent. Ce n'est pas une erreur de lecture : `ok` reste
    vrai ; la source est seulement inutilisable (la collecte la refuse avec ce même code)."""
    return index.problem(source_type, connection, source_slug, parameters)


def edit_locked(
    index: SpaceConnectionIndex, user_id: uuid.UUID, admin: bool, source_type: str, slug: str
) -> bool:
    """La personne ne peut pas modifier la source : elle cite la connexion personnelle d'une
    autre personne, et la personne n'administre pas l'espace (`check_may_modify`)."""
    found = index.cited(source_type, slug)
    return found is not None and found.owner_id not in (None, user_id) and not admin


async def manifests_outside_space(
    conn: asyncpg.Connection, space_id: uuid.UUID, brought: Mapping[str, SourceManifest]
) -> list[str]:
    """Parmi des manifestes apportés dans un brouillon sans passer par l'écran (slug du
    répertoire → manifeste : une sauvegarde restaurée), les slugs de ceux qui citent une
    connexion que la source ne peut pas citer (d'un autre espace, personnelle sans espace
    ou d'un autre espace, ou absente). La restauration les refuse d'emblée. Une source qui
    cite une connexion personnelle de l'espace passe : comme tout manifeste écrit hors
    d'Ossie, elle ne sert qu'avec une empreinte enregistrée (garde d'usage)."""
    index = await db_space_connection_index(conn, space_id)
    return [
        slug
        for slug, manifest in sorted(brought.items())
        if index.cited(manifest.type, manifest.connection) is None
    ]
