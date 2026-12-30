"""Supprimer un compte, avec un successeur pour son travail non publié (ticket 5f912462).

Décisions de Gael :

- 18/12/2026 : « On supprime le compte » (pas de désactivation) ; un **successeur** reprend
  les brouillons ; les connexions et secrets **personnels** partent avec la personne, jamais
  transmis ; un espace garde toujours un administrateur nommé (ticket 3e06da82).
- 19/12/2026 : seul l'administrateur de l'instance supprime un compte ; une publication en
  attente de la personne est reprise par le successeur, comme ses brouillons ; « On ne
  touche pas à l'historique des publications. c'est un sujet git » : les publications déjà
  réglées n'ont aucun traitement à part (l'historique qui fait foi est celui de Git).

Le travail non publié repris par le successeur : les **brouillons** qui contiennent des
modifications, les **mises de côté** (modifications rangées de côté, ticket e1825225) et
les **publications en attente**. Chacun est unique par personne et par branche : si le
successeur en a déjà un du même genre sur la même branche, c'est un **conflit**, que
l'administrateur règle en abandonnant explicitement celui de la personne qui part (ou en
choisissant un autre successeur). Rien n'est perdu sans ce choix.

Une **relecture en cours** de la personne s'arrête comme quand elle la relâche
(`drafts/settle.end_review`) : son brouillon de traitement, qui porte la publication d'une
autre personne, est vidé et la publication revient dans la file. Il n'est pas repris.

Les **connexions personnelles** de la personne (forges, bases, orgs Salesforce) passent à
son successeur, avec les secrets qu'elles citent (epic deaa6d1c, décision 8 de Gael du
24/12/2026, qui remplace celle du 18/12/2026) : il peut ensuite remplacer leur jeton. Sans
successeur, elles sont supprimées avec elle. Ses autres secrets personnels partent avec
le compte.

La base est la seule source : les vues sur disque (`spaces/views.py`) se reconstruisent
d'elles-mêmes (leur témoin porte l'identifiant du brouillon), et l'index de chaque vue
reprise est recalculé par une passe demandée ici.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg
import structlog

from ossie_studio.api_keys.service import db_revoke_keys_issued_by
from ossie_studio.authz.catalog import SPACE_ADMIN
from ossie_studio.connections.usage import DATABASES, FORGES, db_citing_sources
from ossie_studio.databases.salesforce_service import db_delete_token_secret
from ossie_studio.doc_index.queue import WRITE_BATCH, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities, load_capabilities_by_space
from ossie_studio.spaces.user_rights import db_ensure_not_last_space_admin
from ossie_studio.users.service import db_ensure_active_admin_remains

log = structlog.get_logger(__name__)

DRAFT = "draft"
SHELF = "shelf"
PUBLICATION = "publication"
WORK_KINDS = (DRAFT, SHELF, PUBLICATION)
REVIEW = "review"


class SuccessorRequiredError(Exception):
    """La personne laisse du travail non publié : il faut un successeur."""


class SuccessorConflictError(Exception):
    """Le successeur a déjà, sur une branche, un travail du même genre que la personne qui
    part, et l'administrateur n'a pas dit de l'abandonner (ou a abandonné un travail qui
    n'est plus en conflit : l'état a changé depuis le bilan)."""

    def __init__(self, conflicts: list[WorkItem]) -> None:
        super().__init__(f"{len(conflicts)} conflit(s) avec le successeur")
        self.conflicts = conflicts


class SuccessorConnectionConflictError(Exception):
    """Le successeur a déjà, dans le même espace, une connexion personnelle vers le même
    compte (même forge et adresse, ou même base, et même identité) qu'une connexion de la
    personne qui part : la reprise ferait un doublon."""


class SecretInUseError(Exception):
    """Un secret personnel de la personne est encore cité par un objet qui ne part pas
    avec elle (un réglage de l'application, par exemple)."""


@dataclass(frozen=True)
class WorkItem:
    """Un travail de la personne sur une branche : brouillon, mise de côté, publication en
    attente, ou relecture en cours (`row_id` : l'identifiant de la ligne ; pour une
    relecture, celui de la publication relue)."""

    kind: str
    row_id: uuid.UUID
    space_id: uuid.UUID
    space_name: str
    branch_id: uuid.UUID
    branch_label: str

    @property
    def key(self) -> tuple[str, uuid.UUID]:
        return (self.kind, self.branch_id)


@dataclass(frozen=True)
class Departure:
    """Ce que la personne laisse : le bilan montré avant de confirmer."""

    work: list[WorkItem]
    reviews: list[WorkItem]
    conflicts: list[WorkItem]
    last_admin_spaces: list[tuple[uuid.UUID, str]]
    # (genre, libellé, nombre de sources publiées qui la citent dans son espace).
    connections: list[tuple[str, str, int]]
    secrets: list[tuple[str, str]]
    # Les connexions personnelles passent au successeur (avec les secrets qu'elles citent,
    # absents alors de `secrets`) ; sans successeur, elles sont supprimées.
    connections_follow: bool
    # Espaces du travail repris que le successeur ne voit pas : il le verra quand on lui en
    # donnera l'accès (avertissement, pas un refus).
    successor_hidden_spaces: list[tuple[uuid.UUID, str]]

    @property
    def cited_connections(self) -> bool:
        """Une connexion de la personne sert à des sources publiées de son espace."""
        return any(sources for _kind, _label, sources in self.connections)

    @property
    def successor_required(self) -> bool:
        # Une connexion citée ne part pas sans successeur : ses sources ne se collecteraient
        # plus, et son slug, redevenu libre, les ferait pointer sans bruit vers la connexion
        # créée ensuite sous ce nom (même règle que `connections.usage.refuse_if_cited`).
        return bool(self.work) or self.cited_connections


@dataclass(frozen=True)
class Withdrawn:
    """Une publication en attente abandonnée : retirée de la file d'Ossie. Sa branche
    personnelle et sa PR restent sur la forge ; le journal les garde pour les retrouver."""

    item: WorkItem
    personal_branch: str
    pr_url: str | None


@dataclass(frozen=True)
class Outcome:
    """Ce que la suppression a fait, pour le journal d'audit."""

    transferred: list[WorkItem]
    abandoned: list[WorkItem]
    withdrawn: list[Withdrawn]
    reviews: list[WorkItem]
    connections: int
    secrets: int
    connections_transferred: int = 0


_PLACE = "s.id AS space_id, s.name AS space_name, b.id AS branch_id, b.label AS branch_label "

# Le travail non publié d'une personne. `$2` : exclure son brouillon de traitement d'une
# relecture (vrai pour la personne qui part : il n'est pas repris ; faux pour le successeur :
# il occupe la branche).
_WORK = (  # `_PLACE` est une constante du module : rien ne vient de l'extérieur.
    f"SELECT 'draft' AS kind, d.id AS row_id, {_PLACE}FROM drafts d "  # noqa: S608
    "JOIN git_spaces s ON s.id = d.space_id JOIN space_branches b ON b.id = d.branch_id "
    "WHERE d.user_id = $1 AND EXISTS (SELECT 1 FROM draft_objects o WHERE o.draft_id = d.id) "
    "AND NOT ($2 AND EXISTS (SELECT 1 FROM publication_reviews r "
    "WHERE r.reviewer_id = $1 AND r.draft_id = d.id)) "
    f"UNION ALL SELECT 'shelf', h.id, {_PLACE}FROM shelves h "
    "JOIN git_spaces s ON s.id = h.space_id JOIN space_branches b ON b.id = h.branch_id "
    "WHERE h.user_id = $1 AND EXISTS (SELECT 1 FROM shelf_objects o WHERE o.shelf_id = h.id) "
    f"UNION ALL SELECT 'publication', p.id, {_PLACE}FROM publications p "
    "JOIN git_spaces s ON s.id = p.space_id JOIN space_branches b ON b.id = p.branch_id "
    "WHERE p.user_id = $1 AND p.status = 'pending' "
    "ORDER BY space_name, branch_label, kind"
)

_REVIEWS = (
    f"SELECT 'review' AS kind, p.id AS row_id, {_PLACE}FROM publication_reviews r "
    "JOIN publications p ON p.id = r.publication_id "
    "JOIN git_spaces s ON s.id = p.space_id JOIN space_branches b ON b.id = p.branch_id "
    "WHERE r.reviewer_id = $1 ORDER BY space_name, branch_label"
)


def _items(rows: list[asyncpg.Record]) -> list[WorkItem]:
    return [
        WorkItem(
            kind=r["kind"],
            row_id=r["row_id"],
            space_id=r["space_id"],
            space_name=r["space_name"],
            branch_id=r["branch_id"],
            branch_label=r["branch_label"],
        )
        for r in rows
    ]


async def _work(conn: asyncpg.Connection, user_id: uuid.UUID, *, leaving: bool) -> list[WorkItem]:
    return _items(await conn.fetch(_WORK, user_id, leaving))


async def _reviews(conn: asyncpg.Connection, user_id: uuid.UUID) -> list[WorkItem]:
    return _items(await conn.fetch(_REVIEWS, user_id))


async def _hidden_from(
    conn: asyncpg.Connection, successor: User, work: list[WorkItem]
) -> list[tuple[uuid.UUID, str]]:
    spaces = {item.space_id: item.space_name for item in work}
    if not spaces or "spaces:read" in await load_capabilities(conn, successor):
        return []
    by_space = await load_capabilities_by_space(conn, successor.id)
    return sorted(
        (
            (sid, name)
            for sid, name in spaces.items()
            if "spaces:read" not in by_space.get(sid, set())
        ),
        key=lambda pair: pair[1],
    )


async def db_departure(
    conn: asyncpg.Connection, user_id: uuid.UUID, successor: User | None
) -> Departure:
    """Le bilan de ce que la personne laisse, et des conflits avec ce successeur."""
    work = await _work(conn, user_id, leaving=True)
    conflicts: list[WorkItem] = []
    hidden: list[tuple[uuid.UUID, str]] = []
    if successor is not None:
        taken = {item.key for item in await _work(conn, successor.id, leaving=False)}
        # Une relecture en cours du successeur tient la branche : le brouillon qu'il y a
        # (ou qu'il y créera) est son brouillon de traitement, vidé à la fin de la relecture
        # (`end_review`). Un brouillon repris là s'y perdrait.
        taken |= {(DRAFT, item.branch_id) for item in await _reviews(conn, successor.id)}
        conflicts = [item for item in work if item.key in taken]
        hidden = await _hidden_from(conn, successor, work)
    last_admin = await conn.fetch(
        "SELECT s.id, s.name FROM space_user_rights r JOIN git_spaces s ON s.id = r.space_id "
        "WHERE r.user_id = $1 AND r.right_key = $2 AND NOT EXISTS (SELECT 1 FROM "
        "space_user_rights o WHERE o.space_id = r.space_id AND o.right_key = $2 "
        "AND o.user_id <> $1) ORDER BY s.name",
        user_id,
        SPACE_ADMIN,
    )
    # Une connexion d'espace n'a pas de propriétaire : seules les connexions personnelles,
    # avec ou sans espace, sont ici.
    connections = await conn.fetch(
        "SELECT 'forge' AS kind, label, slug, space_id FROM connections WHERE owner_id = $1 "
        "UNION ALL SELECT 'database', label, slug, space_id FROM db_connections "
        "WHERE owner_id = $1 ORDER BY kind, label",
        user_id,
    )
    secrets = await conn.fetch(
        f"SELECT slug, label FROM secrets WHERE owner_id = $1 "  # noqa: S608 — requête fixe
        f"AND NOT ($2 AND slug IN ({_CITED})) ORDER BY label, slug",
        user_id,
        successor is not None,
    )
    return Departure(
        work=work,
        reviews=await _reviews(conn, user_id),
        conflicts=conflicts,
        last_admin_spaces=[(r["id"], r["name"]) for r in last_admin],
        connections=[(r["kind"], r["label"], await _citing_count(conn, r)) for r in connections],
        secrets=[(r["slug"], r["label"]) for r in secrets],
        connections_follow=successor is not None,
        successor_hidden_spaces=hidden,
    )


async def _stop_review(conn: asyncpg.Connection, publication_id: uuid.UUID) -> None:
    """Arrête la relecture d'une publication, comme `end_review` : le brouillon de
    traitement du relecteur est vidé (s'il est encore celui qui a été chargé), la
    publication revient dans la file, et la vue du relecteur est recalculée."""
    review = await conn.fetchrow(
        "DELETE FROM publication_reviews WHERE publication_id = $1 RETURNING reviewer_id, draft_id",
        publication_id,
    )
    if review is None or review["draft_id"] is None:
        return
    emptied = await conn.fetchrow(
        "DELETE FROM drafts WHERE id = $1 AND user_id = $2 RETURNING space_id, branch_id",
        review["draft_id"],
        review["reviewer_id"],
    )
    if emptied is not None:
        await request_pass(
            conn,
            ViewKey(emptied["space_id"], emptied["branch_id"], review["reviewer_id"]),
            WRITE_BATCH,
        )


async def _abandon(conn: asyncpg.Connection, item: WorkItem) -> Withdrawn | None:
    if item.kind == DRAFT:
        await conn.execute("DELETE FROM drafts WHERE id = $1", item.row_id)
        return None
    if item.kind == SHELF:
        await conn.execute("DELETE FROM shelves WHERE id = $1", item.row_id)
        return None
    # Retirée de la file d'Ossie. Son contenu reste sur la branche personnelle Git, et une
    # PR ouverte reste sur la forge (le journal garde l'adresse pour la fermer).
    await _stop_review(conn, item.row_id)
    row = await conn.fetchrow(
        "UPDATE publications SET status = 'withdrawn', updated_at = now() WHERE id = $1 "
        "RETURNING personal_branch, pr_url",
        item.row_id,
    )
    await conn.execute("DELETE FROM publication_objects WHERE publication_id = $1", item.row_id)
    return Withdrawn(item, row["personal_branch"], row["pr_url"])


async def _transfer(conn: asyncpg.Connection, user_id: uuid.UUID, successor_id: uuid.UUID) -> None:
    """Le reste du travail passe au successeur. Ses lignes vides (brouillon ou mise de côté
    sans objet, qui comptent comme absentes) sur ces branches s'effacent d'abord : la
    contrainte « un par personne et par branche » ne doit pas refuser la reprise."""
    await conn.execute(
        "DELETE FROM drafts d WHERE d.user_id = $1 "
        "AND NOT EXISTS (SELECT 1 FROM draft_objects o WHERE o.draft_id = d.id)",
        user_id,
    )
    await conn.execute(
        "DELETE FROM shelves h WHERE h.user_id = $1 "
        "AND NOT EXISTS (SELECT 1 FROM shelf_objects o WHERE o.shelf_id = h.id)",
        user_id,
    )
    await conn.execute(
        "DELETE FROM drafts d WHERE d.user_id = $2 "
        "AND NOT EXISTS (SELECT 1 FROM draft_objects o WHERE o.draft_id = d.id) "
        "AND d.branch_id IN (SELECT branch_id FROM drafts WHERE user_id = $1)",
        user_id,
        successor_id,
    )
    await conn.execute(
        "DELETE FROM shelves h WHERE h.user_id = $2 "
        "AND NOT EXISTS (SELECT 1 FROM shelf_objects o WHERE o.shelf_id = h.id) "
        "AND h.branch_id IN (SELECT branch_id FROM shelves WHERE user_id = $1)",
        user_id,
        successor_id,
    )
    await conn.execute(
        "UPDATE drafts SET user_id = $2, updated_at = now() WHERE user_id = $1",
        user_id,
        successor_id,
    )
    await conn.execute(
        "UPDATE shelves SET user_id = $2, updated_at = now() WHERE user_id = $1",
        user_id,
        successor_id,
    )
    await conn.execute(
        "UPDATE publications SET user_id = $2, updated_at = now() "
        "WHERE user_id = $1 AND status = 'pending'",
        user_id,
        successor_id,
    )


async def _citing_count(conn: asyncpg.Connection, row: asyncpg.Record) -> int:
    """Le nombre de sources publiées de son espace qui citent cette connexion personnelle ;
    0 pour une connexion sans espace, qu'aucune source ne peut citer."""
    if row["space_id"] is None:
        return 0
    table = FORGES if row["kind"] == "forge" else DATABASES
    return len(await db_citing_sources(conn, table, str(row["slug"]), row["space_id"]))


# Les secrets que citent les connexions personnelles de `$1` : ils les suivent.
_CITED = (
    "SELECT secret_slug FROM connections WHERE owner_id = $1 "
    "UNION SELECT secret_slug FROM db_connections WHERE owner_id = $1"
)


async def _transfer_personal_connections(
    conn: asyncpg.Connection, user_id: uuid.UUID, successor_id: uuid.UUID
) -> int:
    """Les connexions personnelles passent au successeur, dans leur espace, avec les
    secrets personnels qu'elles citent ; le jeton Salesforce d'une connexion utilisateur,
    secret du serveur, suit la connexion. Lève `SuccessorConnectionConflictError` si le
    successeur a déjà la même connexion dans le même espace."""
    await conn.execute(
        f"UPDATE secrets SET owner_id = $2, updated_at = now() "  # noqa: S608 — requête fixe
        f"WHERE owner_id = $1 AND slug IN ({_CITED})",
        user_id,
        successor_id,
    )
    try:
        forges = await conn.execute(
            "UPDATE connections SET owner_id = $2 WHERE owner_id = $1", user_id, successor_id
        )
        bases = await conn.execute(
            "UPDATE db_connections SET owner_id = $2 WHERE owner_id = $1", user_id, successor_id
        )
    except asyncpg.UniqueViolationError as exc:
        raise SuccessorConnectionConflictError from exc
    return int(forges.split()[-1]) + int(bases.split()[-1])


async def _remove_personal_connections(conn: asyncpg.Connection, user_id: uuid.UUID) -> int:
    """Les connexions personnelles partent avec la personne (elles passaient sinon « sans
    propriétaire », donc aux administrateurs). Leurs secrets personnels partent ensuite
    avec le compte ; le jeton Salesforce d'une connexion utilisateur, secret du serveur, est
    supprimé ici."""
    forges = await conn.fetchval(
        "WITH gone AS (DELETE FROM connections WHERE owner_id = $1 RETURNING 1) "
        "SELECT count(*) FROM gone",
        user_id,
    )
    tokens = await conn.fetch(
        "DELETE FROM db_connections WHERE owner_id = $1 RETURNING token_secret_slug",
        user_id,
    )
    for row in tokens:
        await db_delete_token_secret(conn, row["token_secret_slug"])
    return int(forges) + len(tokens)


async def db_delete_account(
    conn: asyncpg.Connection,
    author: User,
    user_id: uuid.UUID,
    successor: User | None,
    abandon: set[tuple[str, uuid.UUID]],
) -> Outcome:
    """Supprime le compte. À appeler **dans une transaction** (celle de la ligne d'audit),
    avant toute autre écriture : tout ou rien. Lève `AdminLockoutError`,
    `LastSpaceAdminError`, `SuccessorRequiredError`, `SuccessorConflictError` ou
    `SecretInUseError` sans rien avoir écrit de durable.

    Lève aussi `SuccessorConnectionConflictError` (connexion personnelle en doublon chez
    le successeur).

    `abandon` : les travaux de la personne, désignés par (genre, branche), que
    l'administrateur a choisi d'abandonner ; il doit couvrir exactement les conflits."""
    await db_ensure_active_admin_remains(conn, user_id)
    ids = [user_id] if successor is None else [user_id, successor.id]
    # Ni la personne ni le successeur ne disparaissent pendant la reprise.
    await conn.execute("SELECT 1 FROM users WHERE id = ANY($1::uuid[]) FOR UPDATE", ids)
    await db_ensure_not_last_space_admin(conn, user_id)
    departure = await db_departure(conn, user_id, successor)
    if departure.successor_required and successor is None:
        raise SuccessorRequiredError
    if abandon != {item.key for item in departure.conflicts}:
        raise SuccessorConflictError(departure.conflicts)

    # Décision de Gael (ticket M1) : les clés d'API émises par la personne sont révoquées avec
    # son compte (révoquées par l'administrateur qui le supprime).
    await db_revoke_keys_issued_by(conn, user_id, author.id)
    for review in departure.reviews:
        await _stop_review(conn, review.row_id)
    withdrawn = [w for item in departure.conflicts if (w := await _abandon(conn, item))]
    transferred = [item for item in departure.work if item.key not in abandon]
    if successor is not None:
        await _transfer(conn, user_id, successor.id)
        for space_id, branch_id in sorted({(i.space_id, i.branch_id) for i in transferred}):
            await request_pass(conn, ViewKey(space_id, branch_id, successor.id), WRITE_BATCH)

    transferred_connections = 0
    if successor is not None:
        transferred_connections = await _transfer_personal_connections(conn, user_id, successor.id)
    connections = await _remove_personal_connections(conn, user_id)
    try:
        await conn.execute("DELETE FROM users WHERE id = $1", user_id)
    except asyncpg.ForeignKeyViolationError:
        raise SecretInUseError from None
    log.info(
        "account_deleted",
        transferred=len(transferred),
        abandoned=len(departure.conflicts),
        reviews=len(departure.reviews),
        connections=connections,
        connections_transferred=transferred_connections,
    )
    return Outcome(
        transferred=transferred,
        abandoned=departure.conflicts,
        withdrawn=withdrawn,
        reviews=departure.reviews,
        connections=connections,
        secrets=len(departure.secrets),
        connections_transferred=transferred_connections,
    )
