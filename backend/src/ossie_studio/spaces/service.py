from __future__ import annotations

import uuid
from datetime import UTC, datetime

import asyncpg
import structlog

from ossie_studio.models import GitSpace, User
from ossie_studio.profiles.service import load_capabilities, load_capabilities_by_space
from ossie_studio.spaces.forms import repo_identity

log = structlog.get_logger(__name__)

# Clé du verrou qui sérialise la règle « un dépôt, un espace » (ticket 2636e3cf).
_SPACE_REPO_LOCK = "git_spaces_repo_identity"


class SpaceNameTakenError(Exception):
    pass


class SpaceSlugTakenError(Exception):
    """Le slug désigne déjà un autre espace."""


class SpaceRepoTakenError(Exception):
    def __init__(self, existing_name: str) -> None:
        super().__init__(existing_name)
        self.existing_name = existing_name


async def db_list_spaces(conn: asyncpg.Connection) -> list[GitSpace]:
    rows = await conn.fetch("SELECT * FROM git_spaces ORDER BY name")
    return [GitSpace.from_row(row) for row in rows]


async def list_visible_spaces(conn: asyncpg.Connection, user: User) -> list[GitSpace]:
    """Espaces qu'une personne voit : tous si son profil de base a `spaces:read`,
    sinon seulement ceux où une de ses équipes est rattachée avec ce droit."""
    return await visible_among(conn, user, await db_list_spaces(conn))


async def visible_among(
    conn: asyncpg.Connection, user: User, spaces: list[GitSpace]
) -> list[GitSpace]:
    """Ceux des `spaces` que la personne voit (même règle que `list_visible_spaces`)."""
    if "spaces:read" in await load_capabilities(conn, user):
        return spaces
    by_space = await load_capabilities_by_space(conn, user.id)
    return [s for s in spaces if "spaces:read" in by_space.get(s.id, set())]


async def db_get_space(conn: asyncpg.Connection, space_id: uuid.UUID) -> GitSpace | None:
    row = await conn.fetchrow("SELECT * FROM git_spaces WHERE id = $1", space_id)
    return GitSpace.from_row(row) if row is not None else None


async def db_spaces_using_connection(
    conn: asyncpg.Connection, connection_id: uuid.UUID
) -> list[GitSpace]:
    rows = await conn.fetch(
        "SELECT * FROM git_spaces WHERE connection_id = $1 ORDER BY name", connection_id
    )
    return [GitSpace.from_row(row) for row in rows]


async def db_create_space(
    conn: asyncpg.Connection,
    *,
    name: str,
    connection_id: uuid.UUID,
    repo_url: str,
    probe_status: str,
    slug: str,
) -> GitSpace:
    """Enregistre l'espace — appelé seulement APRÈS les cinq droits éprouvés.

    Nom déjà pris → refus ; même dépôt déjà rattaché → refus nommant l'espace.
    """
    # Ticket 2636e3cf : deux formes d'une même adresse échappent à l'unicité de texte de
    # la colonne ; la comparaison par identité du dépôt se fait donc ici, vérification
    # et insertion sérialisées par un verrou de transaction (deux créations simultanées
    # du même dépôt sous deux formes : une seule passe). Pas de colonne normalisée ni
    # d'index : une migration est réservée à Gael (latitude du ticket).
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", _SPACE_REPO_LOCK)
        existing = await db_space_on_same_repo(conn, connection_id, repo_url)
        if existing is not None:
            raise SpaceRepoTakenError(existing)
        try:
            row = await conn.fetchrow(
                "INSERT INTO git_spaces (name, connection_id, repo_url, last_probe_status, "
                "last_probe_at, slug) VALUES ($1, $2, $3, $4, $5, $6) RETURNING *",
                name,
                connection_id,
                repo_url,
                probe_status,
                datetime.now(UTC),
                slug,
            )
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name == "uq_space_slug":
                raise SpaceSlugTakenError from exc
            # L'unicité du dépôt a été vérifiée ci-dessus : ici, c'est le nom.
            raise SpaceNameTakenError from exc
    log.info("git_space_created", name=name)
    return GitSpace.from_row(row)


async def db_space_on_same_repo(
    conn: asyncpg.Connection, connection_id: uuid.UUID, repo_url: str
) -> str | None:
    """Le nom d'un espace déjà rattaché au même dépôt : même adresse à la lettre, ou
    même identité de dépôt (`repo_identity`), chacune lue sous sa propre connexion."""
    chosen = await conn.fetchrow("SELECT url, forge FROM connections WHERE id = $1", connection_id)
    wanted = repo_identity(repo_url, chosen["url"], chosen["forge"]) if chosen else None
    rows = await conn.fetch(
        "SELECT s.name, s.repo_url, c.url, c.forge FROM git_spaces s "
        "JOIN connections c ON c.id = s.connection_id ORDER BY s.name"
    )
    for row in rows:
        same_text = row["repo_url"] == repo_url
        identity = repo_identity(row["repo_url"], row["url"], row["forge"])
        if same_text or (wanted is not None and identity == wanted):
            return str(row["name"])
    return None


async def db_update_space_probe(conn: asyncpg.Connection, space_id: uuid.UUID, status: str) -> None:
    await conn.execute(
        "UPDATE git_spaces SET last_probe_status = $2, last_probe_at = $3 WHERE id = $1",
        space_id,
        status,
        datetime.now(UTC),
    )


async def db_delete_space(conn: asyncpg.Connection, space_id: uuid.UUID) -> bool:
    """Supprime l'espace. Ne touche pas au dépôt."""
    result: str = await conn.execute("DELETE FROM git_spaces WHERE id = $1", space_id)
    return result != "DELETE 0"
