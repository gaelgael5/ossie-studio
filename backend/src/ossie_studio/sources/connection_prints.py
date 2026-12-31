"""Empreinte des paramètres d'une source qui cite une connexion personnelle (epic deaa6d1c,
ticket 7ed258bb ; décision de Gael du 25/12/2026).

Le manifeste d'une source est un fichier Git : il s'écrit aussi hors d'Ossie. Une source qui
cite la connexion personnelle d'une personne se collecte par tout le monde, avec le jeton de
cette personne. La règle : **aucun usage ne lit ce jeton avec des paramètres que ni elle, ni
un administrateur, n'ont enregistrés par Ossie**.

- quand le propriétaire, un administrateur global ou un administrateur de l'espace enregistre
  la source par Ossie (écran ou agent), Ossie garde une empreinte de ce qu'elle lit ;
- à chaque usage (collecte, recherches dans le dépôt), avant de lire le secret, l'empreinte
  du manifeste doit être l'une de celles enregistrées pour cet espace, cette branche de
  l'espace et cette source. Sinon l'usage est refusé (`PRINT_MISMATCH`).

L'empreinte couvre ce qui désigne ce qui est lu : la connexion (son identifiant et sa table,
en plus du slug cité), le type de la source, puis pour Git le dépôt, la
branche, les répertoires parcourus et exclus, pour une base la base, les schémas et les
exclusions, pour dbt Cloud l'environnement. Une org Salesforce se lit en entier, mais
la réserve de quota et la lecture des valeurs par record type règlent combien d'appels
d'API la collecte consomme sur l'org du propriétaire : elles en font partie. Le reste du
manifeste (libellé, parseurs, propriétaire et domaine des
contrats, tri, nommage) n'en fait pas partie : le changer hors d'Ossie ne bloque rien.

L'empreinte est un hachage SHA-256 d'une forme canonique de ces paramètres : l'ordre des
listes et des clés n'y change rien.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any

import asyncpg

from ossie_studio.models import Connection, DbConnection
from ossie_studio.sources.manifest import DB_TYPES, DBT_CLOUD_TYPE, GIT_TYPE, SALESFORCE_TYPE

# Les paramètres qui désignent ce que lit une source, par type.
ACCESS_KEYS: Mapping[str, tuple[str, ...]] = {
    GIT_TYPE: ("repository", "branch", "directories", "exclusions"),
    **{engine: ("database", "schemas", "exclusions") for engine in DB_TYPES},
    # Ce que la collecte consomme du quota d'API quotidien de l'org du propriétaire.
    SALESFORCE_TYPE: ("quota_reserve_percent", "record_type_values"),
    DBT_CLOUD_TYPE: ("environment_id",),
}


def _canonical(value: Any) -> Any:
    """Une liste de textes compte comme un ensemble ; le reste est pris tel quel (et
    comparé tel quel)."""
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return sorted(set(value))
    return value


def access_digest(
    source_type: str,
    connection_slug: str,
    parameters: Mapping[str, Any],
    connection: Connection | DbConnection,
) -> str:
    """L'empreinte de ce que lit une source de ce type, avec ces paramètres, par cette
    connexion. Un type inconnu prend tous ses paramètres : rien ne lui échappe."""
    keys = ACCESS_KEYS.get(source_type)
    chosen = parameters if keys is None else {k: parameters.get(k) for k in keys}
    payload = {
        "type": source_type,
        "connection": connection_slug,
        "table": "connections" if isinstance(connection, Connection) else "db_connections",
        # L'identifiant, pas le propriétaire : une connexion reprise par le successeur de
        # son propriétaire (`users/departure.py`) garde les empreintes de ses sources.
        "connection_id": str(connection.id),
        "parameters": {k: _canonical(v) for k, v in chosen.items()},
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def db_record_print(
    conn: asyncpg.Connection,
    *,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source_slug: str,
    digest: str,
    recorded_by: uuid.UUID,
) -> None:
    """Garde l'empreinte d'un enregistrement fait par Ossie, par une personne autorisée
    (l'appelant l'a vérifié). Rejouable."""
    await conn.execute(
        "INSERT INTO source_connection_prints "
        "(space_id, branch_id, source_slug, digest, recorded_by) VALUES ($1, $2, $3, $4, $5) "
        "ON CONFLICT (space_id, branch_id, source_slug, digest) "
        "DO UPDATE SET recorded_by = EXCLUDED.recorded_by, recorded_at = now()",
        space_id,
        branch_id,
        source_slug,
        digest,
        recorded_by,
    )


async def db_print_known(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    source_slug: str,
    digest: str,
) -> bool:
    """L'empreinte vaut sur la branche : enregistrée sur elle, ou sur la branche de base de
    l'espace (décision de Gael, 28/12/2026). Celle d'une branche de travail ne vaut que sur
    elle ; celle d'un autre espace, jamais : la base est cherchée dans l'espace `space_id`,
    qui n'en a qu'une (`uq_one_base_per_space`)."""
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM source_connection_prints "
            "WHERE space_id = $1 AND source_slug = $3 AND digest = $4 AND "
            "(branch_id = $2 OR branch_id = "
            "(SELECT b.id FROM space_branches b WHERE b.space_id = $1 AND b.kind = 'base'))",
            space_id,
            branch_id,
            source_slug,
            digest,
        )
    )


async def db_branch_prints(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID
) -> dict[str, frozenset[str]]:
    """Les empreintes qui valent sur une branche (les siennes et celles de la base de
    l'espace), par source : lues une fois pour toute une liste de sources."""
    rows = await conn.fetch(
        "SELECT source_slug, digest FROM source_connection_prints "
        "WHERE space_id = $1 AND "
        "(branch_id = $2 OR branch_id = "
        "(SELECT b.id FROM space_branches b WHERE b.space_id = $1 AND b.kind = 'base'))",
        space_id,
        branch_id,
    )
    out: dict[str, set[str]] = {}
    for row in rows:
        out.setdefault(str(row["source_slug"]), set()).add(str(row["digest"]))
    return {slug: frozenset(digests) for slug, digests in out.items()}
