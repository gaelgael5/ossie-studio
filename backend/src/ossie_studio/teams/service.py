"""Référentiel des équipes et rattachements personne↔équipe.

**Appartenance multiple** (décision de Gael, 20 novembre 2026) : une personne peut
appartenir à plusieurs équipes ; les rattachements vivent dans `user_teams`, chacun
avec son **origine** (`oidc` ou `manual`). Un rattachement manuel ne doit jamais
être retiré par une synchronisation OIDC.

Ce module gère le **rattachement** et sa synchro OIDC ; il ne lit ni n'écrit aucune
capacité (`profile_id`, `capabilities`). L'effet des équipes sur les droits — une
équipe qui porte un profil — est un ticket suivant et vit ailleurs (contrôle
d'accès), pas ici.
"""

from __future__ import annotations

import re
import uuid

import asyncpg
import structlog

from ossie_studio.models import Team
from ossie_studio.oidc.roles import memberships_from_claims
from ossie_studio.users.service import UserNotFoundError, fold

log = structlog.get_logger(__name__)


class TeamNotFoundError(Exception):
    """Équipe cible absente du référentiel."""


class TeamNameTakenError(Exception):
    """Nom d'équipe déjà pris (le nom est unique dans le référentiel)."""


def slugify(name: str) -> str:
    """Slug d'affichage (replié, tirets). Non unique : l'identité d'une équipe est
    son **nom** (valeur exacte du claim), pas son slug."""
    base = re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")
    return base


async def db_set_team_claim(
    conn: asyncpg.Connection, connector_id: uuid.UUID, team_claim: str
) -> None:
    await conn.execute(
        "UPDATE oidc_connectors SET team_claim = $2 WHERE id = $1", connector_id, team_claim
    )


async def db_list_teams(conn: asyncpg.Connection) -> list[Team]:
    rows = await conn.fetch("SELECT * FROM teams ORDER BY name")
    return [Team.from_row(row) for row in rows]


async def db_list_teams_for_connector(
    conn: asyncpg.Connection, connector_id: uuid.UUID
) -> list[Team]:
    """Équipes venues de CE connecteur (origin 'oidc', rattachées au connecteur)."""
    rows = await conn.fetch(
        "SELECT * FROM teams WHERE source_connector_id = $1 ORDER BY name", connector_id
    )
    return [Team.from_row(row) for row in rows]


async def db_get_or_create_team_by_name(
    conn: asyncpg.Connection,
    name: str,
    *,
    origin: str,
    source_connector_id: uuid.UUID | None,
    slug: str | None = None,
) -> uuid.UUID:
    """Trouve l'équipe par son **nom exact** (casse et espaces), ou la crée.

    `ON CONFLICT (name) DO UPDATE` est un no-op qui permet au RETURNING de rendre
    l'id d'une équipe déjà connue sans toucher son origine ni son connecteur.
    """
    team_id: uuid.UUID = await conn.fetchval(
        # Libellé initial = nom (décision de Gael, ticket 9b3c392d) ; ensuite seul le
        # libellé se renomme pour une équipe liée au claim.
        "INSERT INTO teams (name, label, slug, origin, source_connector_id) "
        "VALUES ($1, $1, $2, $3, $4) "
        "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name "
        "RETURNING id",
        name,
        slug or slugify(name),
        origin,
        source_connector_id,
    )
    return team_id


async def db_claim_team(
    conn: asyncpg.Connection, name: str, connector_id: uuid.UUID
) -> uuid.UUID | None:
    """L'équipe que le claim d'équipe de ce connecteur désigne par `name` : créée si le nom
    est libre, rendue si elle vient déjà de **ce** connecteur (origine `oidc`, même
    `source_connector_id`), None sinon (ticket 81798eaa, décision de Gael du 11/12/2026) :
    une équipe créée à la main, ou venue d'un autre connecteur, ne se remplit qu'à la main.
    Sans cela, qui règle un connecteur ferait rattacher n'importe quel compte de son
    fournisseur d'identité à une équipe et à ses droits, en écrivant son nom."""
    row = await conn.fetchrow(
        # Libellé initial = nom (décision de Gael, ticket 9b3c392d).
        "INSERT INTO teams (name, label, slug, origin, source_connector_id) "
        "VALUES ($1, $1, $2, 'oidc', $3) "
        "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name "
        "RETURNING id, origin, source_connector_id",
        name,
        slugify(name),
        connector_id,
    )
    assert row is not None
    if row["origin"] == "oidc" and row["source_connector_id"] == connector_id:
        team_id: uuid.UUID = row["id"]
        return team_id
    return None


async def db_create_team_manual(
    conn: asyncpg.Connection, name: str, slug: str | None = None
) -> Team:
    """Crée une équipe à la main (origine « créée à la main »). Idempotent sur le
    nom exact : si le nom existe déjà (même venu de l'OIDC), on rend l'équipe
    existante — elle est dans le référentiel, c'est ce qu'on veut."""
    team_id = await db_get_or_create_team_by_name(
        conn, name, origin="manual", source_connector_id=None, slug=slug
    )
    row = await conn.fetchrow("SELECT * FROM teams WHERE id = $1", team_id)
    assert row is not None
    return Team.from_row(row)


async def db_insert_team_manual(
    conn: asyncpg.Connection, name: str, slug: str | None = None
) -> tuple[Team, bool]:
    """Comme `db_create_team_manual`, et dit si l'équipe vient d'être créée (ticket acf2b3cc :
    la route n'écrit sa ligne d'audit « créée » que pour une vraie création). La base tranche
    par `xmax = 0` (ligne insérée, pas reprise par ON CONFLICT) : une lecture préalable
    laisserait deux créations simultanées du même nom se croire toutes deux nouvelles."""
    row = await conn.fetchrow(
        "INSERT INTO teams (name, slug, origin, source_connector_id) "
        "VALUES ($1, $2, 'manual', NULL) "
        "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name "
        "RETURNING *, (xmax = 0) AS inserted",
        name,
        slug or slugify(name),
    )
    assert row is not None
    return Team.from_row(row), bool(row["inserted"])


async def db_list_teams_detail(conn: asyncpg.Connection) -> list[dict[str, str | None]]:
    """Équipes avec leur profil (pour l'écran de gestion) : id, name (valeur du claim),
    label (libellé affiché), slug, origin, profile_id, profile_name. Lecture seule."""
    rows = await conn.fetch(
        "SELECT t.id, t.name, COALESCE(NULLIF(t.label, ''), t.name) AS label, t.slug, "
        "t.origin, t.profile_id, p.name AS profile_name "
        "FROM teams t LEFT JOIN profiles p ON p.id = t.profile_id "
        "ORDER BY lower(COALESCE(NULLIF(t.label, ''), t.name)), t.name"
    )
    return [
        {
            "id": str(r["id"]),
            "name": r["name"],
            "label": r["label"],
            "slug": r["slug"],
            "origin": r["origin"],
            "profile_id": str(r["profile_id"]) if r["profile_id"] else None,
            "profile_name": r["profile_name"],
        }
        for r in rows
    ]


async def db_set_team_profile(
    conn: asyncpg.Connection, team_id: uuid.UUID, profile_id: uuid.UUID | None
) -> None:
    """Associe un profil à une équipe, ou le retire (`profile_id` None). Lève
    TeamNotFoundError si l'équipe n'existe pas. L'existence du profil cible est
    vérifiée en amont (API)."""
    if await conn.fetchval("SELECT 1 FROM teams WHERE id = $1", team_id) is None:
        raise TeamNotFoundError
    await conn.execute("UPDATE teams SET profile_id = $2 WHERE id = $1", team_id, profile_id)


async def db_team_bound_to_claim(conn: asyncpg.Connection, team_id: uuid.UUID) -> bool:
    """L'équipe est-elle désignée par un claim OIDC : créée par une connexion, ou suivie
    par au moins un rattachement d'origine OIDC ? False pour une équipe inconnue."""
    bound = await conn.fetchval(
        "SELECT origin = 'oidc' OR EXISTS (SELECT 1 FROM user_teams "
        "WHERE team_id = t.id AND origin = 'oidc') FROM teams t WHERE t.id = $1",
        team_id,
    )
    return bool(bound)


async def db_rename_team(
    conn: asyncpg.Connection, team_id: uuid.UUID, label: str, *, keep_name: bool
) -> None:
    """Renomme une équipe : son libellé toujours, son nom seulement si `keep_name` est
    faux. Lève TeamNotFoundError / TeamNameTakenError.

    Décision de Gael (ticket 9b3c392d) : une équipe liée au claim garde son nom (la
    valeur du claim retrouve l'équipe, donc ses droits, à chaque connexion) ; seul son
    libellé change. Une équipe à la main sans membre OIDC change de nom comme avant, et
    son libellé suit. Deux équipes ne s'affichent jamais sous le même libellé : on ne
    saurait plus laquelle porte quels droits."""
    async with conn.transaction():
        if await conn.fetchval("SELECT 1 FROM teams WHERE id = $1", team_id) is None:
            raise TeamNotFoundError
        taken = await conn.fetchval(
            "SELECT 1 FROM teams WHERE id <> $1 AND COALESCE(NULLIF(label, ''), name) = $2",
            team_id,
            label,
        )
        if taken:
            raise TeamNameTakenError
        try:
            # Le slug ne suit pas le renommage : il est fixé à la création (règle
            # libellé → slug, « non modifiable ensuite »).
            await conn.execute(
                "UPDATE teams SET label = $2, name = CASE WHEN $3 THEN name ELSE $2 END "
                "WHERE id = $1",
                team_id,
                label,
                keep_name,
            )
        except asyncpg.UniqueViolationError:
            raise TeamNameTakenError from None


async def db_delete_team(conn: asyncpg.Connection, team_id: uuid.UUID) -> bool:
    """Supprime une équipe (les rattachements partent en cascade). Rend True si une
    équipe a été supprimée."""
    result: str = await conn.execute("DELETE FROM teams WHERE id = $1", team_id)
    return result != "DELETE 0"


async def db_add_user_team(
    conn: asyncpg.Connection, user_id: uuid.UUID, team_id: uuid.UUID
) -> None:
    """Ajoute un rattachement **manuel** d'une personne à une équipe (surcharge :
    un rattachement manuel n'est jamais retiré par la synchro OIDC). Idempotent ; un
    rattachement déjà présent (même venu de l'OIDC) devient manuel. Lève
    UserNotFoundError / TeamNotFoundError si la personne ou l'équipe n'existe pas."""
    async with conn.transaction():
        if await conn.fetchval("SELECT 1 FROM users WHERE id = $1", user_id) is None:
            raise UserNotFoundError
        if await conn.fetchval("SELECT 1 FROM teams WHERE id = $1", team_id) is None:
            raise TeamNotFoundError
        await conn.execute(
            "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'manual') "
            "ON CONFLICT (user_id, team_id) DO UPDATE SET origin = 'manual'",
            user_id,
            team_id,
        )


async def db_remove_user_team(
    conn: asyncpg.Connection, user_id: uuid.UUID, team_id: uuid.UUID
) -> bool:
    """Retire un rattachement d'une personne à une équipe (décision humaine, quelle
    que soit son origine). Rend True si un rattachement a été retiré, False sinon."""
    result: str = await conn.execute(
        "DELETE FROM user_teams WHERE user_id = $1 AND team_id = $2", user_id, team_id
    )
    return result != "DELETE 0"


async def db_teams_for_users(
    conn: asyncpg.Connection, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Rattachements de plusieurs personnes : `{user_id: [{id, name, label, origin}]}`,
    trié par libellé. `origin` est l'origine du **rattachement** (`oidc` | `manual`), à
    ne pas confondre avec l'origine de l'équipe elle-même. `label` est ce qu'on affiche
    (ticket 9b3c392d), `name` la valeur du claim."""
    out: dict[uuid.UUID, list[dict[str, str]]] = {}
    if not user_ids:
        return out
    rows = await conn.fetch(
        "SELECT ut.user_id, t.id, t.name, COALESCE(NULLIF(t.label, ''), t.name) AS label, "
        "ut.origin FROM user_teams ut JOIN teams t ON t.id = ut.team_id "
        "WHERE ut.user_id = ANY($1::uuid[]) ORDER BY lower(COALESCE(NULLIF(t.label, ''), t.name))",
        list(user_ids),
    )
    for row in rows:
        out.setdefault(row["user_id"], []).append(
            {
                "id": str(row["id"]),
                "name": row["name"],
                "label": row["label"],
                "origin": row["origin"],
            }
        )
    return out


async def apply_team_mapping(
    conn: asyncpg.Connection,
    connector_id: uuid.UUID,
    team_claim: str,
    claims: object,
    user_id: uuid.UUID,
) -> None:
    """À la connexion, le claim de groupe (**multi-valué**) définit l'ensemble des
    équipes d'**origine OIDC** de la personne.

    - **Chaque valeur** du claim = une équipe (créée si jamais vue, origine OIDC,
      rattachée au connecteur) ; une valeur déjà connue réutilise l'équipe existante
      **seulement si elle vient de ce connecteur** (`db_claim_team`, ticket 81798eaa).
      Une valeur qui nomme une équipe créée à la main ou venue d'un autre connecteur est
      ignorée, et le journal le dit : le rattachement à cette équipe se fait à la main.
    - Synchro de l'ensemble : les rattachements OIDC manquants sont **ajoutés**, ceux
      qui ont disparu du claim sont **retirés**. Les rattachements **manuels** ne sont
      **jamais** touchés (ni ajoutés, ni retirés, ni rétrogradés).
    - Claim **absent, vide ou de forme inattendue** : rattachements **conservés**.
    - **Idempotent** : deux connexions de suite avec le même claim ne changent rien.
    """
    values = memberships_from_claims(claims, team_claim)
    if not values:
        return  # claim absent / vide / forme inattendue → rattachements conservés
    if await conn.fetchval("SELECT 1 FROM users WHERE id = $1", user_id) is None:
        return
    # Équipes cibles (chaque valeur = une équipe OIDC de ce connecteur ; créée si jamais vue).
    target_ids: list[uuid.UUID] = []
    for value in values:
        team_id = await db_claim_team(conn, value, connector_id)
        if team_id is None:
            log.warning(
                "oidc_team_claim_ignored",
                user_id=str(user_id),
                connector_id=str(connector_id),
                team=value,
            )
            continue
        if team_id not in target_ids:
            target_ids.append(team_id)
    async with conn.transaction():
        # Ajoute les rattachements OIDC manquants (un rattachement manuel existant
        # reste manuel : ON CONFLICT DO NOTHING ne le rétrograde pas).
        for team_id in target_ids:
            await conn.execute(
                "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, 'oidc') "
                "ON CONFLICT (user_id, team_id) DO NOTHING",
                user_id,
                team_id,
            )
        # Retire les rattachements OIDC qui ne sont plus dans le claim ; ne touche
        # jamais un rattachement manuel.
        await conn.execute(
            "DELETE FROM user_teams WHERE user_id = $1 AND origin = 'oidc' "
            "AND team_id <> ALL($2::uuid[])",
            user_id,
            target_ids,
        )
    log.info("oidc_teams_synced", user_id=str(user_id), count=len(target_ids))
