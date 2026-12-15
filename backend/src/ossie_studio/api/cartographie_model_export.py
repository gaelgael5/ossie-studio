"""Export d'un modèle de cartographie (epic fcb186f5, ticket db06b8e6) : Mermaid d'abord,
PlantUML et SVG dans les tickets suivants. Lecture seule, `cartographie:read` : l'export
n'écrit rien dans le dépôt ; l'écran le télécharge ou le copie."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter

from ossie_studio.api.cartographie_models import _read_with_space
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie import export_theme, model_cultures
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.diagram import Diagram, read_diagram
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.export_mermaid import (
    GENRE_FLOWCHART,
    MERMAID_VERSIONS,
    ExportError,
    ExportResult,
    model_to_mermaid,
)
from ossie_studio.cartographie.export_plantuml import (
    GENRE_ARCHIMATE,
    PLANTUML_VERSIONS,
    model_to_plantuml,
)
from ossie_studio.cartographie.space import Cartographie
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.slugs import slugify

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/modeles")

FORMAT_MERMAID = "mermaid"
FORMAT_PLANTUML = "plantuml"
# Ce que la fenêtre propose, par format : genres et versions (le premier est le défaut), et
# le générateur (ticket 410c205e : PlantUML avec la bibliothèque ArchiMate).
FORMATS: dict[str, dict[str, Any]] = {
    FORMAT_MERMAID: {
        "genres": [GENRE_FLOWCHART],
        "versions": list(MERMAID_VERSIONS),
        "ext": "mmd",
        "build": model_to_mermaid,
    },
    FORMAT_PLANTUML: {
        "genres": [GENRE_ARCHIMATE],
        "versions": list(PLANTUML_VERSIONS),
        "ext": "puml",
        "build": model_to_plantuml,
    },
}
_STATUS = {"export_view_unknown": 404}
# Formats rendus par le navigateur (ticket aa46a2bf) : le SVG est le dessin du composant
# `urban-archimate`, que seul l'écran sait produire ; annoncés ici pour que la fenêtre les
# propose (`client`), jamais servis par `/export` (« export_format_unknown »).
FORMAT_SVG = "svg"
GENRE_VIEW = "view"
CLIENT_FORMATS: dict[str, dict[str, Any]] = {
    FORMAT_SVG: {"genres": [GENRE_VIEW], "versions": ["1.1"], "client": True},
}


def build_export(
    diagram: Diagram,
    space: Cartographie,
    fmt: str,
    view: str,
    version: str,
    theme: dict[str, str] | None = None,
) -> ExportResult:
    """Le texte d'une vue d'un modèle déjà lu, enregistré ou passager (le voisinage d'un
    objet, ticket 3109d5f0) : un seul chemin vers les générateurs."""
    by_path = {path: obj for path, obj in space.objects.values()}
    objects = {by_path[d].key: by_path[d] for d in diagram.documents if d in by_path}
    # La culture affichée du modèle (ticket cde9907e) : l'export montre ses libellés.
    objects = model_cultures.shown_objects(diagram, objects)
    archimate_of = {s: t.archimate for s, t in space.types.items()}
    if fmt == FORMAT_MERMAID:
        # Le type nommé par l'espace et les couleurs réglées (Gael, 08/12/2026).
        titles = {s: t.title for s, t in space.types.items() if t.title}
        return model_to_mermaid(
            diagram,
            objects,
            archimate_of,
            catalog(),
            view or None,
            version,
            titles=titles,
            theme=theme,
            labels=space.labels,
        )
    build = FORMATS[fmt]["build"]
    # Les étiquettes des types de relation : la flèche porte ce que montre le dessin ;
    # le titre des types : le nom d'un élément générique sans nom (ticket 4a43e2d2).
    titles = {s: t.title for s, t in space.types.items() if t.title}
    result: ExportResult = build(
        diagram,
        objects,
        archimate_of,
        catalog(),
        view or None,
        version,
        labels=space.labels,
        titles=titles,
    )
    return result


def _export(
    root: Path,
    space: Cartographie,
    slug: str,
    fmt: str,
    view: str,
    version: str,
    theme: dict[str, str] | None = None,
) -> dict[str, Any]:
    read = read_diagram(root, slug, space)
    if read.diagram is None:
        # Un modèle illisible n'a rien à exporter : ses problèmes sont ceux de la lecture.
        raise CartographieError("model_invalid", status=409, problems=read.errors, slug=slug)
    diagram = read.diagram
    result = build_export(diagram, space, fmt, view, version, theme)
    chosen = next(v for v in diagram.views if v.id == result.view)
    suffix = f"-{slugify(chosen.name or chosen.id)}" if len(diagram.views) > 1 else ""
    return {
        "text": result.text,
        "filename": f"{slug}{suffix}.{FORMATS[fmt]['ext']}",
        "view": result.view,
        "views": [{"id": v.id, "name": v.name} for v in diagram.views],
        "nodes": result.nodes,
        "connections": result.connections,
        "skipped": result.skipped,
        # Éléments et liens de maquette exportés (ticket 4a43e2d2), marqués « maquette ».
        "generics": result.generics,
    }


@router.get("/{slug}/export")
async def export_model(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    format: str = FORMAT_MERMAID,
    genre: str = "",
    version: str = "",
    vue: str = "",
) -> dict[str, Any]:
    """Le texte d'une vue du modèle dans le format, le genre et la version demandés, avec
    ce qui a été sauté (notes, éléments ou relations qui ne se résolvent pas)."""
    offer = FORMATS.get(format)
    if offer is None:
        raise ApiError("export_format_unknown", status_code=422, detail=format)
    # Sans genre ni version : ceux par défaut du format.
    if genre and genre not in offer["genres"]:
        raise ApiError("export_genre_unknown", status_code=422, detail=genre)
    theme = await export_theme.db_theme(conn) if format == FORMAT_MERMAID else None

    def read(root: Path, space: Cartographie) -> dict[str, Any]:
        try:
            return _export(root, space, slug, format, vue, version or offer["versions"][0], theme)
        except ExportError as exc:
            raise ApiError(
                exc.code, status_code=_STATUS.get(exc.code, 422), detail=exc.detail
            ) from None

    return await _read_with_space(conn, crypto, workdir, space_id, branch_id, user, read)


@router.get("/export/formats")
async def export_formats(_user: CartographieRead) -> dict[str, Any]:
    """Les formats d'export proposés, avec leurs genres et leurs versions."""
    return {
        "formats": {
            **{k: {"genres": v["genres"], "versions": v["versions"]} for k, v in FORMATS.items()},
            **CLIENT_FORMATS,
        }
    }
