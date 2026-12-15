"""Export de la fenêtre « Relations … de <objet> » de la fiche (ticket 3109d5f0) : le
voisinage affiché, mis en modèle passager (`cartographie/neighbourhood.py`), puis servi
comme un modèle enregistré — hydraté pour le composant `urban-archimate`, ou exporté par
les générateurs Mermaid et PlantUML. Lecture seule, `cartographie:read` : rien n'est
écrit ; les formats proposés sont ceux des modèles (`/modeles/export/formats`)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie_model_export import FORMAT_MERMAID, FORMATS, build_export
from ossie_studio.api.cartographie_models import _read_with_space
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie import export_theme
from ossie_studio.cartographie.diagram import Diagram, hydrate
from ossie_studio.cartographie.export_mermaid import ExportError
from ossie_studio.cartographie.neighbourhood import neighbourhood
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.slugs import slugify

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/voisinage")

# Une fiche a rarement plus de quelques centaines de relations d'un type ; la borne évite
# qu'une requête démesurée fasse construire un modèle géant.
MAX_RELATIONS = 2000


class NeighbourhoodBody(BaseModel):
    """L'objet du centre (`type/CLÉ`) et les relations cochées dans la fenêtre."""

    model_config = ConfigDict(extra="forbid")
    objet: str = Field(min_length=1)
    relations: list[str] = Field(default_factory=list, max_length=MAX_RELATIONS)
    # Le titre de la fenêtre, repris comme nom de la vue (sous-titre des exports).
    nom: str = ""


class NeighbourhoodExportBody(NeighbourhoodBody):
    format: str = FORMAT_MERMAID
    genre: str = ""
    version: str = ""


@router.post("/hydrate")
async def hydrated_neighbourhood(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: NeighbourhoodBody,
) -> dict[str, Any]:
    """Le voisinage en modèle hydraté, pour les exports produits par le composant."""

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        model, _skipped = neighbourhood(root, space, body.objet, body.relations, body.nom.strip())
        return hydrate(model, space)

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)


@router.post("/export")
async def export_neighbourhood(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: NeighbourhoodExportBody,
) -> dict[str, Any]:
    """Le voisinage en Mermaid ou en PlantUML, comme l'export d'un modèle ; les relations
    qui ne se dessinent pas sont comptées dans `skipped.connections`."""
    offer = FORMATS.get(body.format)
    if offer is None:
        raise ApiError("export_format_unknown", status_code=422, detail=body.format)
    if body.genre and body.genre not in offer["genres"]:
        raise ApiError("export_genre_unknown", status_code=422, detail=body.genre)
    theme = await export_theme.db_theme(conn) if body.format == FORMAT_MERMAID else None
    version = body.version or offer["versions"][0]

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        model, skipped = neighbourhood(root, space, body.objet, body.relations, body.nom.strip())
        # Construit, jamais lu d'un fichier : le document est toujours là.
        diagram = cast(Diagram, model.diagram)
        try:
            result = build_export(diagram, space, body.format, "", version, theme)
        except ExportError as exc:
            raise ApiError(exc.code, status_code=422, detail=exc.detail) from None
        missed = dict(result.skipped)
        if skipped:
            missed["connections"] = missed.get("connections", 0) + skipped
        center = body.objet.rsplit("/", 1)[-1]
        return {
            "text": result.text,
            "filename": f"{slugify(center, fallback='objet')}-relations.{offer['ext']}",
            "view": result.view,
            "views": [],
            "nodes": result.nodes,
            "connections": result.connections,
            "skipped": missed,
            "generics": result.generics,
        }

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)
