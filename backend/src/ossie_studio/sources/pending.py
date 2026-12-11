"""Sources « en attente de publication » (ticket docflow 15183a72, décision de Gael du
11/12/2026).

Raw vit en base, par espace : une source déclarée dans le brouillon d'une autre personne
et collectée y a déjà son raw, alors que la vue de la personne ne la déclare pas (son
manifeste n'est que dans l'autre brouillon). Gael : dans son brouillon, la personne peut
copier un document de cette source vers la Documentation, lire ses contrats (versions et
documents marqués depuis raw) et créer des curations, sans fausse alerte (ni « original
disparu », ni `contract_version_source_missing`, ni assets orphelins). Sa publication, elle,
attend celle de la source, avec un message qui nomme la source.

Une source est en attente pour une personne quand le brouillon d'une **autre** personne,
sur le même espace et la **même branche** (un autre brouillon de branche ne se publie jamais
dans la sienne), crée son manifeste (`sources/<slug>/manifest.yaml`, objet créé par ce
brouillon et non supprimé), et que son propre brouillon ne supprime pas ce manifeste (une
source qu'elle retire elle-même reste « disparue » pour elle). Les appelants la combinent
avec la vue : une source que la vue déclare n'est pas « en attente ».

Le brouillon de l'autre supprimé sans publier (source abandonnée), la source n'est plus en
attente : les règles d'avant reprennent (original disparu, assets orphelins, erreur de
contrat). La branche publiée (`user_id` None) n'a jamais de source en attente.

L'identité de l'autre personne n'est jamais rendue : seulement le slug de la source.
"""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR, is_valid_source_slug

# Code des constats et de la condition de publication (journal, page Publier, refus).
SOURCE_PENDING = "source_pending_publication"

_MANIFEST_RE = rf"^{SOURCES_DIR}/[^/]+/{MANIFEST_FILENAME.replace('.', '[.]')}$"


async def db_pending_sources(
    conn: asyncpg.Connection,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> frozenset[str]:
    """Les slugs des sources créées dans le brouillon d'une autre personne sur cette
    branche, que le brouillon de `user_id` ne supprime pas (voir le module)."""
    if user_id is None:
        return frozenset()
    rows = await conn.fetch(
        """
        SELECT DISTINCT o.path FROM draft_objects o JOIN drafts d ON d.id = o.draft_id
        WHERE d.space_id = $1 AND d.branch_id = $2 AND d.user_id <> $3
          AND o.base_blob IS NULL AND o.content IS NOT NULL AND o.path ~ $4
          AND NOT EXISTS (
              SELECT 1 FROM draft_objects m JOIN drafts md ON md.id = m.draft_id
              WHERE md.user_id = $3 AND md.branch_id = $2 AND m.path = o.path
                AND m.content IS NULL
          )
        """,
        space_id,
        branch_id,
        user_id,
        _MANIFEST_RE,
    )
    slugs = (row["path"].split("/")[1] for row in rows)
    return frozenset(s for s in slugs if is_valid_source_slug(s))


async def db_waited_sources(
    conn: asyncpg.Connection, space_id: uuid.UUID, branch_id: uuid.UUID, user_id: uuid.UUID
) -> list[str]:
    """Les sources en attente dont le brouillon de la personne dépend : celles que
    nomment les constats `source_pending_publication` de la dernière passe de validation
    de sa vue (copie de document, contrat, assets). La publication les attend ; une passe
    à jour précède toujours la publication (`ensure_validated`)."""
    rows = await conn.fetch(
        """
        SELECT DISTINCT p.value->'args'->>'source' AS source
        FROM doc_index_view v
        JOIN doc_index_file f ON f.view_id = v.id
        CROSS JOIN LATERAL jsonb_array_elements(f.problems) AS p(value)
        WHERE v.space_id = $1 AND v.branch_id = $2 AND v.user_id = $3
          AND p.value->>'code' = $4
        ORDER BY 1
        """,
        space_id,
        branch_id,
        user_id,
        SOURCE_PENDING,
    )
    return [row["source"] for row in rows if row["source"]]
