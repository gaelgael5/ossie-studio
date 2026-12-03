"""Annuler des modifications du brouillon (ticket 0016cb80) : un objet, une sélection
(un dossier, par exemple toute une source `sources/<slug>/`), ou tout le brouillon.

Annuler un objet, c'est **sortir sa ligne du brouillon** : il redevient la version
publiée actuelle (créé → disparaît ; modifié ou supprimé → contenu publié). La copie de
lecture n'est jamais touchée (règle « Git source de vérité », epic e5e72d1a). Un objet
créé dans le brouillon est perdu définitivement : l'appelant le reçoit à part
(`created_lost`) pour l'avoir dit avant.

Même chemin que les autres remplacements d'objets (mise de côté, publication fusionnée) :
`DraftWorkdir.replace_objects`, sous le verrou de la vue, index des documents suivi,
puis une passe de validation demandée. Refusé pendant une publication en attente (le
brouillon est figé, ticket ee6b9813) et pendant le traitement d'une publication (le
brouillon est alors celui de la publication traitée, ticket 64a91c1c).

L'index de collecte d'une source n'est pas concerné : une source supprimée dans le
brouillon garde son index jusqu'à la publication (ticket 822c2080) ; l'annulation la
retrouve donc intacte.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import asyncpg
import structlog

from ossie_studio.crypto import CryptoService
from ossie_studio.doc_index.queue import WRITE_BATCH, request_pass
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.publications import db_pending_for_user
from ossie_studio.drafts.review_store import db_review_of
from ossie_studio.drafts.settle import branch_access
from ossie_studio.drafts.store import DraftObject
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.spaces.views import DraftState, ViewContext

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Selection:
    """Ce qu'on annule : des chemins exacts, des dossiers (préfixes finissant par « / »),
    ou tout le brouillon."""

    paths: frozenset[str] = field(default_factory=frozenset)
    prefixes: tuple[str, ...] = ()
    everything: bool = False

    def __post_init__(self) -> None:
        if not (self.paths or self.prefixes or self.everything):
            raise ApiError("draft_revert_empty", status_code=400)
        if any(not p.endswith("/") for p in self.prefixes):
            raise ApiError("draft_revert_prefix_invalid", status_code=400)

    def takes(self, path: str) -> bool:
        return self.everything or path in self.paths or path.startswith(self.prefixes)


@dataclass(frozen=True)
class Reverted:
    paths: list[str]
    created_lost: list[str]

    def payload(self) -> dict[str, object]:
        return {"reverted": self.paths, "created_lost": self.created_lost}


def plan_revert(
    objects: list[DraftObject], selection: Selection
) -> tuple[Reverted, list[DraftObject]]:
    """Les objets annulés et ceux qui restent dans le brouillon (inchangés, empreinte
    de base comprise)."""
    taken = [o for o in objects if selection.takes(o.path)]
    kept = [o for o in objects if not selection.takes(o.path)]
    lost = [o.path for o in taken if o.base_blob is None]
    return Reverted(sorted(o.path for o in taken), sorted(lost)), kept


async def _refuse_if_frozen(
    conn: asyncpg.Connection, user_id: uuid.UUID, branch_id: uuid.UUID
) -> None:
    if await db_pending_for_user(conn, branch_id, user_id) is not None:
        raise ApiError("draft_revert_publication_pending", status_code=409)
    if await db_review_of(conn, user_id, branch_id) is not None:
        raise ApiError("draft_revert_reviewing", status_code=409)


async def revert(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    selection: Selection,
) -> Reverted:
    """Annule la sélection dans le brouillon de la personne (et de nul autre)."""
    await _refuse_if_frozen(conn, workdir.user_id, branch_id)
    access = await branch_access(conn, crypto, space_id, branch_id)

    async def plan(
        _ctx: ViewContext, before: DraftState, _tx: asyncpg.Connection
    ) -> tuple[Reverted, list[DraftObject] | None]:
        result, kept = plan_revert(before.objects, selection)
        return result, (kept if result.paths else None)

    result = await workdir.replace_objects(
        space_id, access.slug, access.repo_url, access.read_username, access.read_token, plan
    )
    if result.paths:
        await request_pass(conn, ViewKey(space_id, branch_id, workdir.user_id), WRITE_BATCH)
    log.info(
        "draft_reverted",
        space_id=str(space_id),
        branch_id=str(branch_id),
        objects=len(result.paths),
        created_lost=len(result.created_lost),
        everything=selection.everything,
    )
    return result
