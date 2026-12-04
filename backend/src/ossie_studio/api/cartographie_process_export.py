"""Export d'un processus BPMN (epic fcb186f5, ticket 9a7e6794) : flowchart Mermaid et
diagramme d'activité PlantUML par le serveur, SVG par l'écran (`exportSvg` du composant
`urban-bpmn`, le dessin du fichier). Lecture seule, `cartographie:read`. Même réponse que
l'export d'un modèle, pour la même fenêtre."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter

from ossie_studio.api.cartographie import api_error, cartographie_target
from ossie_studio.api.common import CartographieRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.export_bpmn_mermaid import (
    BPMN_MERMAID_VERSIONS,
    GENRE_FLOWCHART,
    BpmnExport,
    process_to_mermaid,
)
from ossie_studio.cartographie.export_bpmn_plantuml import GENRE_ACTIVITY, process_to_plantuml
from ossie_studio.cartographie.export_mermaid import ExportError
from ossie_studio.cartographie.export_plantuml import PLANTUML_VERSIONS
from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.cartographie.process import parse_process, process_path
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie/processus")


def _mermaid(text: str, _name: str, version: str) -> BpmnExport:
    return process_to_mermaid(text, version)


FORMATS: dict[str, dict[str, Any]] = {
    "mermaid": {
        "genres": [GENRE_FLOWCHART],
        "versions": list(BPMN_MERMAID_VERSIONS),
        "ext": "mmd",
        "build": _mermaid,
    },
    "plantuml": {
        "genres": [GENRE_ACTIVITY],
        "versions": list(PLANTUML_VERSIONS),
        "ext": "puml",
        "build": process_to_plantuml,
    },
}
# Le dessin du fichier (`bpmndi`), que seul le composant sait produire : annoncé pour la
# fenêtre, jamais servi par `/export`.
CLIENT_FORMATS: dict[str, dict[str, Any]] = {
    "svg": {"genres": ["bpmn"], "versions": ["1.1"], "client": True},
}


def _export(root: Path, key: str, fmt: str, version: str) -> dict[str, Any]:
    # La clé vient de l'URL : validée avant d'en faire un chemin.
    if not is_valid_key(key) or not (root / process_path(key)).is_file():
        raise CartographieError("process_not_found", status=404, key=key)
    text = (root / process_path(key)).read_text(encoding="utf-8", errors="replace")
    build: Callable[[str, str, str], BpmnExport] = FORMATS[fmt]["build"]
    result = build(text, parse_process(text).name, version)
    return {
        "text": result.text,
        "filename": f"{key.lower()}.{FORMATS[fmt]['ext']}",
        # Les compteurs de la fenêtre : tâches et passerelles, flux de séquence.
        "nodes": result.tasks,
        "connections": result.flows,
        "skipped": result.losses,
    }


@router.get("/export/formats")
async def process_export_formats(_user: CartographieRead) -> dict[str, Any]:
    """Les formats d'export proposés pour un processus, avec leurs genres et versions."""
    return {
        "formats": {
            **{k: {"genres": v["genres"], "versions": v["versions"]} for k, v in FORMATS.items()},
            **CLIENT_FORMATS,
        }
    }


@router.get("/{key}/export")
async def export_process(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    format: str = "mermaid",
    genre: str = "",
    version: str = "",
) -> dict[str, Any]:
    """Le texte du processus dans le format, le genre et la version demandés, avec ce qui a
    été rendu au plus proche ou laissé de côté."""
    offer = FORMATS.get(format)
    if offer is None:
        raise ApiError("export_format_unknown", status_code=422, detail=format)
    if genre and genre not in offer["genres"]:
        raise ApiError("export_genre_unknown", status_code=422, detail=genre)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(
            lambda root: _export(root, key, format, version or offer["versions"][0])
        )
    except ExportError as exc:
        raise ApiError(exc.code, status_code=422, detail=exc.detail) from None
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
