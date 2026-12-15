"""Page « Exploration des contrats » (menu Collecte, ticket docflow 5f34499f).

Un seul appel pour toute la page (critère du ticket) : les contrats trouvés et
reconstruits de toutes les sources lisibles (`sources/contract_catalog.py`) et, pour qui
a `contrats:read`, ce que l'espace Contrats en expose. La page ne lance ni une requête
par source, ni une requête d'exposition par ligne.

Accès : `sources:read`, comme l'Explorateur raw dont la page est une vue. Les badges ne
sont joints qu'avec `contrats:read` (sans ce droit, `exposures` vaut None : l'écran ne
montre rien, plutôt qu'un « non exposé » qui mentirait).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import SourcesRead
from ossie_studio.api.contrats import read_exposures
from ossie_studio.contrats.format import Exposure
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_draft_workdir
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.read_timing import measured_read
from ossie_studio.sources.contract_catalog import CatalogContract, db_contract_catalog
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/raw-explorer")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
WorkdirDep = Annotated[DraftWorkdir, Depends(get_draft_workdir)]


def _row(
    item: CatalogContract, exposed: dict[tuple[str, str], list[Exposure]] | None
) -> dict[str, object]:
    contract = item.contract
    return {
        "source": item.source,
        "source_label": item.source_label,
        # Le chemin qui ouvre le contrat dans l'Explorateur (`open=`).
        "path": contract.path,
        # Le chemin montré et celui sous lequel l'espace Contrats l'expose.
        "exposure_path": item.exposure_path,
        "origin_file": contract.source,
        "name": item.name,
        "origin": "code" if item.code else "found",
        "format": contract.format,
        "module_title": contract.module_title,
        "exposures": (
            None
            if exposed is None
            else [e.payload() for e in exposed.get((item.source, item.exposure_path), [])]
        ),
    }


@router.get("/contracts")
async def list_all_contracts(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: WorkdirDep,
    user: SourcesRead,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Tous les contrats trouvés (`raw/contracts/`) et reconstruits depuis le code, de
    toutes les sources lisibles, avec leur exposition dans l'espace Contrats."""
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    async with measured_read("contract_catalog", space_id=str(space_id)):
        try:
            found = await db_contract_catalog(conn, workdir, space, branch.git_ref, username, token)
        except WorkdirError as exc:
            raise ApiError(exc.code, status_code=502) from None
    exposed: dict[tuple[str, str], list[Exposure]] | None = None
    # Règle de sécurité : recalculée ici, dans le contexte de l'espace, comme le ferait la
    # garde de `/contrats/expositions` ; la route ne demande que `sources:read`.
    if "contrats:read" in await load_capabilities(conn, user, space_id):
        exposed = {}
        for e in await read_exposures(conn, crypto, workdir, space_id, branch_id, user):
            exposed.setdefault((e.source, e.path), []).append(e)
    return {
        "contracts": [_row(item, exposed) for item in found],
        "exposures_visible": exposed is not None,
    }
