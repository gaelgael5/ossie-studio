"""« Fusionner maintenant » : Ossie-studio repropose à la forge la fusion de MA
publication en attente (Gael, 07/12/2026 : « fais en sorte que Ossie repropose la
publication »).

Cas d'origine : une publication faite avant que la fusion Azure sache réclamer le
contournement des politiques (`forges/azure.py`) restait en attente ; « Traiter » est
interdit à son auteur, et la retirer pour la republier faisait un aller-retour inutile.
Ici l'auteur, s'il a le droit de fusion, relance la fusion de SA PR telle qu'elle est :
la forge applique ses règles (politiques, contournement autorisé ou non, conflits).
Fusionnée, la publication se règle comme une fusion faite à la publication ; refusée,
elle reste en attente avec la raison de la forge.
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import structlog

from ossie_studio.credentials.service import resolve_personal_token
from ossie_studio.crypto import CryptoService
from ossie_studio.drafts.publications import CLOSED, OUTCOME_PR, db_pending_for_user
from ossie_studio.drafts.settle import (
    _delete_personal_branch,
    _forge_error,
    branch_access,
    settle_merged_or_defer,
    settle_returned,
)
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import PR_CLOSED, PR_MERGED, ForgeError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities

log = structlog.get_logger(__name__)

MERGED = "merged"
REFUSED = "refused"


def _title(comment: str) -> str:
    """Le message de fusion : la première ligne du commentaire, comme à la publication."""
    first = comment.strip().splitlines()[0] if comment.strip() else ""
    return first[:120]


async def merge_pending(
    state: Any,
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Rend {"result": "merged"} ou {"result": "refused", "reason": …} ; la PR fermée
    entre-temps sur la forge rend le contenu au brouillon (comme la réconciliation)."""
    publication = await db_pending_for_user(conn, branch_id, user.id)
    if publication is None:
        raise ApiError("publication_not_pending", status_code=409)
    if publication.outcome != OUTCOME_PR or not publication.pr_id:
        # « Prête pour la fusion » : aucune PR à fusionner, faute du droit d'en ouvrir.
        raise ApiError("publication_not_pending", status_code=409)
    if "spaces:pr_merge" not in await load_capabilities(conn, user, space_id):
        raise ApiError("review_not_allowed", status_code=403, reasons=["no_merge_right"])
    access = await branch_access(conn, crypto, space_id, branch_id)
    token = await resolve_personal_token(conn, crypto, user.id, access.connection_id)
    if token is None:
        raise ApiError("publication_credential_missing", status_code=409)
    secret = token.reveal()
    strategy = get_strategy(access.forge)
    try:
        async with state.http_client_factory() as client:
            pr = await strategy.get_pull_request(
                client, access.forge_url, secret, access.repo, publication.pr_id
            )
            if pr.state == PR_CLOSED:
                await settle_returned(state, conn, access, publication, CLOSED)
                raise ApiError("publication_not_pending", status_code=409)
            if pr.state != PR_MERGED:
                await strategy.merge_pull_request(
                    client,
                    access.forge_url,
                    secret,
                    access.repo,
                    publication.pr_id,
                    _title(publication.comment),
                )
    except ForgeError as exc:
        if exc.code != "forge_merge_refused":
            raise _forge_error(exc) from None
        log.info("publication_remerge_refused", publication=str(publication.id))
        return {"result": REFUSED, "reason": exc.reason or exc.code}
    # Ticket d0fb2bec : fusionnée sur la forge, la réponse le dit, même si la copie ne se
    # réaligne pas tout de suite (la relecture suivante de la forge règle la publication).
    await settle_merged_or_defer(state, conn, access, publication)
    await _delete_personal_branch(state, access, secret, publication)
    log.info("publication_remerged", publication=str(publication.id))
    return {"result": MERGED}
