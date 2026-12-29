"""L'entretien des empreintes de connexion (epic deaa6d1c, ticket 7ed258bb), quand la
version publiée d'une branche prend une nouvelle tête (`doc_index.service.compare_published`).

Deux travaux, dans cet ordre :

1. **Fusion d'une branche de travail dans la base.** Une empreinte posée sur une branche de
   travail ne vaut que sur elle (décision de Gael, 28/12/2026). Quand cette branche est
   fusionnée dans la base, la base publie le manifeste qu'une personne autorisée a
   enregistré sur la branche de travail, mais sans son empreinte : la source était
   refusée sur la base jusqu'à un nouvel enregistrement. L'empreinte est donc recopiée sur
   la base, et seulement si la base contient la tête publiée de cette branche de travail
   (`git merge-base --is-ancestor`) et publie le même manifeste qu'elle. Un manifeste
   poussé sur la base hors d'Ossie, sans fusion, reste refusé.

2. **Les empreintes périmées.** Une empreinte reste tant qu'un manifeste qu'elle couvre
   peut encore servir : la version publiée, un brouillon, une publication en attente ou
   une mise de côté. Les autres sont retirées. Sinon, un manifeste remis hors d'Ossie à un
   état ancien (une exclusion retirée, un répertoire rajouté) retrouvait l'empreinte de
   cet état et repassait sans contrôle. L'empreinte de la base vaut sur toutes les
   branches de l'espace : elle reste si une seule l'utilise encore.

Prudence : une empreinte enregistrée depuis moins de `_GRACE` n'est jamais retirée : la
transaction qui écrit son brouillon peut ne pas être encore visible ici. Et la base n'est
pas élaguée tant qu'une branche de l'espace n'a pas de version publiée comparée : ce
qu'elle publie n'est pas connu.

Comme le suivi des remarques, l'entretien ne fait jamais échouer la comparaison."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import structlog

from ossie_studio.models import Connection, DbConnection
from ossie_studio.sources.connection_prints import access_digest
from ossie_studio.sources.connection_use import db_cited_connection
from ossie_studio.sources.manifest import ManifestError, parse_manifest
from ossie_studio.spaces.gitcli import run_git

log = structlog.get_logger()

# Bien plus long qu'aucune transaction d'enregistrement d'une source.
_GRACE = timedelta(minutes=10)

_MANIFEST_PATH = "sources/%/manifest.yaml"

# Les manifestes publiés des vues de ces branches (facts du manifeste, lu strictement).
_PUBLISHED = """
    SELECT v.branch_id, c.facts -> 'manifest' AS manifest
    FROM doc_index_view v
    JOIN doc_index_file f ON f.view_id = v.id
    JOIN doc_index_content c ON c.id = f.content_id
    WHERE v.space_id = $1 AND v.branch_id = ANY($2::uuid[]) AND v.user_id IS NULL
      AND f.path LIKE $3
      AND c.facts -> 'manifest' ->> 'ok' = 'true'
      AND c.facts -> 'manifest' ->> 'slug' = split_part(f.path, '/', 2)
"""

# Les manifestes qui peuvent encore être publiés : brouillons, publications en attente et
# mises de côté de ces branches.
_PENDING = """
    SELECT d.branch_id, o.content FROM drafts d JOIN draft_objects o ON o.draft_id = d.id
    WHERE d.space_id = $1 AND d.branch_id = ANY($2::uuid[])
      AND o.path LIKE $3 AND o.content IS NOT NULL
    UNION ALL
    SELECT p.branch_id, o.content FROM publications p
    JOIN publication_objects o ON o.publication_id = p.id
    WHERE p.space_id = $1 AND p.branch_id = ANY($2::uuid[]) AND p.status = 'pending'
      AND o.path LIKE $3 AND o.content IS NOT NULL
    UNION ALL
    SELECT s.branch_id, o.content FROM shelves s JOIN shelf_objects o ON o.shelf_id = s.id
    WHERE s.space_id = $1 AND s.branch_id = ANY($2::uuid[])
      AND o.path LIKE $3 AND o.content IS NOT NULL
"""

# Un manifeste lu : sa branche, sa source, son type, la connexion citée, ses paramètres.
type _Read = tuple[uuid.UUID, str, str, str, Mapping[str, Any]]


async def follow_published_prints(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID, cwd: Path,
    env: dict[str, str], head: str,
) -> None:  # fmt: skip
    """L'entretien des empreintes après la comparaison de la version publiée de la branche
    `branch_id` sur `head`. Ne lève jamais."""
    try:
        if not await conn.fetchval(
            "SELECT 1 FROM source_connection_prints WHERE space_id = $1 LIMIT 1", space_id
        ):
            return
        # Point de sauvegarde : la comparaison tourne dans une transaction, qu'une erreur
        # ici ne doit pas interrompre.
        async with conn.transaction():
            cutoff: datetime = await conn.fetchval("SELECT clock_timestamp()") - _GRACE
            base_id = await conn.fetchval(
                "SELECT id FROM space_branches WHERE space_id = $1 AND kind = 'base'", space_id
            )
            digests = _Digests(conn, space_id)
            if branch_id == base_id:
                await _adopt_merged(conn, digests, space_id, base_id, cwd, env, head)
            await _prune(conn, digests, space_id, branch_id, base_id, cutoff)
    except Exception:
        log.exception("connection_prints_upkeep_failed", space_id=str(space_id))


class _Digests:
    """L'empreinte d'un manifeste, sa connexion lue une fois par (type, slug)."""

    def __init__(self, conn: asyncpg.Connection, space_id: uuid.UUID) -> None:
        self._conn = conn
        self._space_id = space_id
        self._cited: dict[tuple[str, str], Connection | DbConnection | None] = {}

    async def of(self, source_type: str, slug: str, parameters: Mapping[str, Any]) -> str | None:
        """None quand la connexion n'est pas une connexion personnelle de l'espace : une
        connexion d'espace n'a pas d'empreinte."""
        key = (source_type, slug)
        if key not in self._cited:
            self._cited[key] = await db_cited_connection(
                self._conn, self._space_id, source_type, slug
            )
        found = self._cited[key]
        if found is None or found.owner_id is None:
            return None
        return access_digest(source_type, slug, parameters, found)


async def _published(
    conn: asyncpg.Connection, space_id: uuid.UUID, branches: list[uuid.UUID]
) -> list[_Read]:
    rows = await conn.fetch(_PUBLISHED, space_id, branches, _MANIFEST_PATH)
    out: list[_Read] = []
    for row in rows:
        m = row["manifest"]
        out.append(
            (row["branch_id"], m["slug"], m["type"], m["connection"], m.get("parameters") or {})
        )
    return out


async def _pending(
    conn: asyncpg.Connection, space_id: uuid.UUID, branches: list[uuid.UUID]
) -> list[_Read]:
    out: list[_Read] = []
    for row in await conn.fetch(_PENDING, space_id, branches, _MANIFEST_PATH):
        try:
            manifest = parse_manifest(bytes(row["content"]).decode("utf-8"))
        except (ManifestError, UnicodeDecodeError):
            continue
        out.append(
            (row["branch_id"], manifest.slug, manifest.type, manifest.connection,
             manifest.parameters)
        )  # fmt: skip
    return out


async def _in_use(digests: _Digests, manifests: Iterable[_Read]) -> set[tuple[uuid.UUID, str, str]]:
    """(branche, source, empreinte) des manifestes donnés qui citent une connexion
    personnelle."""
    used: set[tuple[uuid.UUID, str, str]] = set()
    for branch, source, source_type, slug, parameters in manifests:
        digest = await digests.of(source_type, slug, parameters)
        if digest is not None:
            used.add((branch, source, digest))
    return used


def _pairs(used: set[tuple[uuid.UUID, str, str]]) -> set[tuple[str, str]]:
    return {(source, digest) for _branch, source, digest in used}


async def _prune(
    conn: asyncpg.Connection,
    digests: _Digests,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    base_id: uuid.UUID | None,
    cutoff: datetime,
) -> None:
    """Retire les empreintes de la branche qu'aucun manifeste en usage ne couvre plus."""
    if branch_id == base_id:
        branches = [
            r["id"]
            for r in await conn.fetch("SELECT id FROM space_branches WHERE space_id = $1", space_id)
        ]
    else:
        branches = [branch_id]
    unknown = await conn.fetchval(
        "SELECT count(*) FROM unnest($2::uuid[]) b(id) WHERE NOT EXISTS (SELECT 1 FROM "
        "doc_index_view v WHERE v.space_id = $1 AND v.branch_id = b.id AND v.user_id IS NULL "
        "AND v.compared_at IS NOT NULL)",
        space_id,
        branches,
    )
    if unknown:
        return
    used = _pairs(
        await _in_use(
            digests,
            [
                *await _published(conn, space_id, branches),
                *await _pending(conn, space_id, branches),
            ],
        )
    )
    rows = await conn.fetch(
        "SELECT source_slug, digest FROM source_connection_prints "
        "WHERE space_id = $1 AND branch_id = $2 AND recorded_at < $3",
        space_id,
        branch_id,
        cutoff,
    )
    stale = [
        (str(r["source_slug"]), str(r["digest"]))
        for r in rows
        if (str(r["source_slug"]), str(r["digest"])) not in used
    ]
    if not stale:
        return
    await conn.execute(
        "DELETE FROM source_connection_prints p USING unnest($3::text[], $4::text[]) "
        "AS s(source_slug, digest) WHERE p.space_id = $1 AND p.branch_id = $2 "
        "AND p.source_slug = s.source_slug AND p.digest = s.digest AND p.recorded_at < $5",
        space_id,
        branch_id,
        [s for s, _d in stale],
        [d for _s, d in stale],
        cutoff,
    )
    log.info(
        "connection_prints_pruned",
        space_id=str(space_id),
        branch_id=str(branch_id),
        count=len(stale),
    )


async def _adopt_merged(
    conn: asyncpg.Connection,
    digests: _Digests,
    space_id: uuid.UUID,
    base_id: uuid.UUID,
    cwd: Path,
    env: dict[str, str],
    head: str,
) -> None:
    """Recopie sur la base l'empreinte d'une branche de travail fusionnée, pour le
    manifeste que la base publie maintenant (voir l'en-tête du module)."""
    published = await _published(conn, space_id, [base_id])
    known = {
        (str(r["source_slug"]), str(r["digest"]))
        for r in await conn.fetch(
            "SELECT source_slug, digest FROM source_connection_prints "
            "WHERE space_id = $1 AND branch_id = $2",
            space_id,
            base_id,
        )
    }
    missing = _pairs(await _in_use(digests, published)) - known
    if not missing:
        return
    # Les empreintes des branches de travail pour ces manifestes, avec la tête publiée de
    # leur branche et le manifeste qu'elle publie.
    candidates = await conn.fetch(
        "SELECT p.branch_id, p.source_slug, p.digest, p.recorded_by, v.head "
        "FROM source_connection_prints p "
        "JOIN unnest($3::text[], $4::text[]) AS m(source_slug, digest) "
        "ON m.source_slug = p.source_slug AND m.digest = p.digest "
        "JOIN doc_index_view v ON v.space_id = p.space_id AND v.branch_id = p.branch_id "
        "AND v.user_id IS NULL AND v.head IS NOT NULL "
        "WHERE p.space_id = $1 AND p.branch_id <> $2",
        space_id,
        base_id,
        [s for s, _d in missing],
        [d for _s, d in missing],
    )
    if not candidates:
        return
    child_published = await _in_use(
        digests, await _published(conn, space_id, list({r["branch_id"] for r in candidates}))
    )
    merged: dict[str, bool] = {}
    for row in candidates:
        pair = (str(row["source_slug"]), str(row["digest"]))
        if pair not in missing or (row["branch_id"], *pair) not in child_published:
            continue
        child_head = str(row["head"])
        if child_head not in merged:
            code, _out, _err = await run_git(
                ["merge-base", "--is-ancestor", child_head, head], cwd, env
            )
            merged[child_head] = code == 0
        if not merged[child_head]:
            continue
        await conn.execute(
            "INSERT INTO source_connection_prints "
            "(space_id, branch_id, source_slug, digest, recorded_by) VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (space_id, branch_id, source_slug, digest) DO NOTHING",
            space_id,
            base_id,
            pair[0],
            pair[1],
            row["recorded_by"],
        )
        missing.discard(pair)
        log.info(
            "connection_print_adopted_on_merge",
            space_id=str(space_id),
            source=pair[0],
            from_branch=str(row["branch_id"]),
        )
